from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.materials.personalized_reading_content import material_row_for_task
from pigfive.materials.personalized_reading_content import (
    reading_question as personalized_reading_question,
)
from pigfive.progress.assessment_domain import EvidenceContractLevel
from pigfive.progress.learning_evidence_service import (
    StructuredReadingAnswer,
    freeze_reading_evidence_snapshot,
    legacy_text_parser_v1,
    load_structured_reading_answers,
)
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.models import TaskState
from pigfive.reading.run import VerticalSliceRun


async def freeze_task_reading_evidence(
    connection: AsyncConnection,
    run: VerticalSliceRun,
    current_task: LearningTask,
    content_catalog: LocalContentCatalog,
    now: datetime,
) -> None:
    """Score the same question shown in the workspace and freeze the raw evidence."""
    if current_task.is_imported_reading:
        return
    material = current_task.current_material
    personalized_row = await material_row_for_task(connection, current_task)
    if personalized_row is None:
        question = content_catalog.reading_question_for(
            material.content_version_id, current_task.task_id, current_task.learner_profile
        )
        objective_bundle_id = f"catalog:{material.content_id}"
        reading_artifact_id = material.content_id
        artifact_version = 1
    else:
        question = personalized_reading_question(personalized_row)
        objective = personalized_row["objective_bundle"]
        if not isinstance(objective, dict) or not objective.get("objective_bundle_id"):
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_objective_bundle_missing",
            )
        objective_bundle_id = str(objective["objective_bundle_id"])
        reading_artifact_id = str(question.get("reading_artifact_id") or material.content_id)
        artifact_version = int(objective.get("version", 1))

    answers, contract_level = await _reading_answers(connection, current_task, question)
    await freeze_reading_evidence_snapshot(
        connection,
        learner_id=run.learner_id,
        workflow_run_id=run.workflow_run_id,
        task_id=current_task.task_id,
        objective_bundle_id=objective_bundle_id,
        reading_artifact_id=reading_artifact_id,
        reading_artifact_version=artifact_version,
        content_version_id=current_task.current_material.content_version_id,
        content_hash=current_task.current_material.content_hash,
        question=question,
        answers=answers,
        contract_level=contract_level,
        completed_independently=(
            current_task.state is TaskState.COMPLETED and current_task.highest_hint_level == 0
        ),
        used_hint_ids=tuple(
            intervention.intervention_id for intervention in current_task.interventions
        ),
        selected_spans=tuple(
            {
                "annotation_id": annotation.annotation_id,
                "kind": annotation.kind.value,
                "paragraph_id": annotation.span.paragraph_id,
                "start": annotation.span.start,
                "end": annotation.span.end,
                "text_quote": annotation.span.text_quote,
            }
            for annotation in current_task.annotations
        ),
        difficulty_target_ids=tuple(
            annotation.annotation_id
            for annotation in current_task.annotations
            if annotation.kind.value in {"vocabulary", "grammar", "logic", "uncertain"}
        ),
        captured_at=now,
    )


async def _reading_answers(
    connection: AsyncConnection,
    current_task: LearningTask,
    question: dict[str, object],
) -> tuple[tuple[StructuredReadingAnswer, ...], EvidenceContractLevel]:
    structured = await load_structured_reading_answers(
        connection,
        task_id=current_task.task_id,
        question_artifact_id=str(question.get("question_id", "")),
    )
    if structured and len(structured) == len(current_task.current_attempts):
        return structured, EvidenceContractLevel.STRUCTURED_V1
    return (
        legacy_text_parser_v1(current_task.current_attempts),
        EvidenceContractLevel.LEGACY_TEXT_PARSER_V1,
    )
