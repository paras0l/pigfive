from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.materials.personalized_reading_content import (
    grammar_challenge as personalized_grammar_challenge,
)
from pigfive.materials.personalized_reading_content import (
    learner_item as personalized_learner_item,
)
from pigfive.materials.personalized_reading_content import material_row_for_task
from pigfive.materials.personalized_reading_content import (
    reading_question as personalized_reading_question,
)
from pigfive.persistence import tables
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenges import (
    grammar_challenge_view,
    load_grammar_challenge_state,
    project_reading_paragraphs,
)
from pigfive.reading.repository import VerticalSliceRepository
from pigfive.reading.route_support import learner_task_view
from pigfive.reading.run import VerticalSliceRun
from pigfive.reading.schemas import (
    ImportedExercise,
    LearnerImportedReadingView,
    LearnerParagraphView,
    LearnerQuestionOptionView,
    LearnerReadingMaterialView,
    LearnerReadingQuestionView,
    LearnerRunView,
    LearnerWorkspaceView,
    MatchDecisionView,
    RunTaskRefView,
)


async def workspace_view(
    connection: AsyncConnection,
    run: VerticalSliceRun,
    task_repository: VerticalSliceRepository,
    content_catalog: LocalContentCatalog,
) -> LearnerWorkspaceView:
    current = run.current_task
    if current is None:
        return LearnerWorkspaceView(run=run_view(run), task=None, material=None)
    task = await task_repository.load(connection, current.task_id)
    if task.workflow_run_id != run.workflow_run_id:
        raise DomainError(
            PublicErrorCode.SESSION_CONFLICT,
            "workspace_task_run_mismatch",
            run.version,
        )
    return LearnerWorkspaceView(
        run=run_view(run),
        task=learner_task_view(task),
        material=await _material_view(connection, task, content_catalog),
    )


def run_view(run: VerticalSliceRun, *, replayed: bool = False) -> LearnerRunView:
    current = run.current_task
    return LearnerRunView(
        workflow_run_id=run.workflow_run_id,
        run_kind="practice",
        predecessor_run_id=run.predecessor_run_id,
        lifecycle=run.lifecycle.value,
        stage=run.stage.learner_stage.value,
        version=run.version,
        current_task_id=current.task_id if current is not None else None,
        task_refs=[
            RunTaskRefView(
                task_id=item.task_id,
                role=item.role.learner_stage.value,
                task_type=item.task_type.learner_type.value,
                content_version_id=item.content_version_id,
                completed=item.completed_at is not None,
                completed_task_version=item.completed_task_version,
                highest_hint_level=item.highest_hint_level,
                ended_early=item.ended_early,
            )
            for item in run.task_refs
        ],
        match_decisions=[
            MatchDecisionView(
                decision_id=item.decision_id,
                selected_content_version_id=item.selected_content_version_id,
                policy_version=item.policy_version,
                conservative=item.conservative,
                reason_codes=[
                    code for code in item.reason_codes if code != "exam_track_compatible"
                ],
            )
            for item in run.match_decisions
        ],
        difficulty_feedback_status=run.difficulty_feedback_status.value,
        difficulty_rating=(
            run.difficulty_rating.value if run.difficulty_rating is not None else None
        ),
        next_task_placeholder_id=(
            run.next_task_placeholder.placeholder_id
            if run.next_task_placeholder is not None
            else None
        ),
        completion_gaps=list(run.completion_gaps()),
        created_at=run.created_at,
        updated_at=run.updated_at,
        replayed=replayed,
    )


async def _material_view(
    connection: AsyncConnection,
    task: LearningTask,
    content_catalog: LocalContentCatalog,
) -> LearnerReadingMaterialView | LearnerImportedReadingView:
    personalized_row = await material_row_for_task(connection, task)
    item = (
        personalized_learner_item(personalized_row)
        if personalized_row is not None
        else content_catalog.learner_item(task.current_material.content_version_id)
    )
    paragraphs = item.get("paragraphs")
    annotations = item.get("allowed_annotations")
    if not isinstance(paragraphs, list) or not isinstance(annotations, list):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "learner_reading_projection_missing",
        )
    allowed_annotations = [str(value) for value in annotations]
    material_feedback = await connection.scalar(
        select(tables.material_feedback_events.c.sentiment).where(
            tables.material_feedback_events.c.task_id == task.task_id
        )
    )
    if item["content_type"] == "imported_reading":
        return LearnerImportedReadingView(
            content_type="imported_reading",
            content_version_id=task.current_material.content_version_id,
            title=str(item.get("title", "")),
            paragraphs=[LearnerParagraphView.model_validate(paragraph) for paragraph in paragraphs],
            allowed_annotations=allowed_annotations,
            exercises=[
                ImportedExercise.model_validate(exercise) for exercise in item["question_bank"]
            ],
            material_feedback=material_feedback,
        )
    question = (
        personalized_reading_question(personalized_row)
        if personalized_row is not None
        else content_catalog.reading_question_for(
            task.current_material.content_version_id,
            task.task_id,
            task.learner_profile,
        )
    )
    options = question.get("options") if isinstance(question, dict) else None
    if not isinstance(question, dict) or not isinstance(options, list):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "learner_reading_projection_missing",
        )
    challenge = (
        personalized_grammar_challenge(personalized_row)
        if personalized_row is not None
        else content_catalog.grammar_challenge_for(
            task.task_id,
            task.current_material.content_version_id,
        )
    )
    challenge_state = await load_grammar_challenge_state(
        connection,
        task.task_id,
        task.current_material.content_version_id,
        challenge.challenge_id,
    )
    return LearnerReadingMaterialView(
        content_type="matched_reading",
        content_version_id=task.current_material.content_version_id,
        title=str(item.get("title", "")),
        paragraphs=[
            LearnerParagraphView(paragraph_id=paragraph_id, text=text)
            for paragraph_id, text in project_reading_paragraphs(
                paragraphs,
                challenge,
                challenge_state,
            )
        ],
        allowed_annotations=allowed_annotations,
        question=LearnerReadingQuestionView(
            question_id=str(question.get("question_id", "")),
            question_type=str(question.get("question_type", "main_idea")),
            difficulty_tier=str(question.get("difficulty_tier", "standard")),
            prompt=str(question.get("prompt", "")),
            options=[
                LearnerQuestionOptionView(
                    option_id=str(option.get("option_id", "")),
                    text=str(option.get("text", "")),
                )
                for option in options
                if isinstance(option, dict)
            ],
        ),
        question_count=(
            len(item["question_bank"]) if isinstance(item.get("question_bank"), list) else 1
        ),
        grammar_challenge=grammar_challenge_view(challenge, challenge_state),
        material_feedback=material_feedback,
    )
