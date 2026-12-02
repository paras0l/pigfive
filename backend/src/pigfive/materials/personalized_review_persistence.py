from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

import sqlalchemy as sa

from pigfive.agent.workflows import GRAPH_VERSION
from pigfive.agent.workflows.personalized_generation import (
    _load_cached_assessment,
    _model_invocation_key,
)
from pigfive.agent.workflows.personalized_package import (
    persisted_grammar,
    persisted_question,
)
from pigfive.agent.workflows.personalized_runtime import GENERATION_LEASE, MaterialLeaseLostError
from pigfive.materials.content_quality import (
    ContentArtifact,
    GrammarAnalysisArtifact,
    LearningObjectiveBundle,
    QualityReport,
    QualityResult,
    QualitySeverity,
    ReadingQuestionArtifact,
)
from pigfive.materials.personalized_operations import (
    MaterialSourcesChanged,
    _insert_event,
    _selection,
    check_sources_for_publish,
    latest_manual_material_retry_at,
    material_adaptation_profile,
    material_context_rows,
    restart_with_available_sources,
)
from pigfive.materials.published_material_checkpoint import material_publish_receipt
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine


def _grammar_selection_reason_codes(
    objective: LearningObjectiveBundle,
    construction_id: str,
) -> tuple[str, ...]:
    return next(
        (
            target.selection_reason_codes
            for target in objective.target_grammar_structures
            if target.construction_id == construction_id
        ),
        (),
    )


async def _claim_personalized_review(
    *,
    row: dict[str, Any],
    review_claim: str,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        claimed = (
            (
                await connection.execute(
                    tables.personalized_training_materials.update()
                    .where(
                        tables.personalized_training_materials.c.material_id == row["material_id"],
                        tables.personalized_training_materials.c.status == "awaiting_review",
                        sa.or_(
                            tables.personalized_training_materials.c.claimed_by.is_(None),
                            tables.personalized_training_materials.c.lease_expires_at <= now,
                        ),
                    )
                    .values(
                        claimed_by=review_claim,
                        lease_expires_at=now + GENERATION_LEASE,
                        updated_at=now,
                    )
                    .returning(tables.personalized_training_materials)
                )
            )
            .mappings()
            .one_or_none()
        )
        if claimed is None:
            raise ValueError("personalized_material_review_in_progress")
        return {
            **claimed,
            "workflow_budget_started_at": await latest_manual_material_retry_at(
                connection, str(claimed["material_id"])
            ),
        }


async def _release_personalized_review_claim(
    *,
    material_id: str,
    review_claim: str,
) -> None:
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == material_id,
                tables.personalized_training_materials.c.status == "awaiting_review",
                tables.personalized_training_materials.c.claimed_by == review_claim,
            )
            .values(
                claimed_by=None,
                lease_expires_at=None,
                updated_at=datetime.now(UTC),
            )
        )


async def _personalized_graph_context(
    material_id: str,
) -> tuple[sa.RowMapping, tuple[dict[str, Any], ...], dict[str, Any], bool]:
    async with get_engine().begin() as connection:
        row = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        tables.personalized_training_materials.c.material_id == material_id
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise LookupError("personalized_material_not_found")
        requeued = False
        context_rows = []
        if row["status"] not in {"ready", "completed", "in_progress"}:
            try:
                context_rows = await material_context_rows(connection, row, record_injection=False)
            except MaterialSourcesChanged:
                if row["status"] not in {"awaiting_review", "generation_failed"}:
                    raise
                _, valid = await _selection(connection, row)
                await restart_with_available_sources(
                    connection, row, [c.assertion_version_id for c in valid], keep_claim=False
                )
                row = (
                    (
                        await connection.execute(
                            sa.select(tables.personalized_training_materials).where(
                                tables.personalized_training_materials.c.material_id == material_id
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                requeued = True
        adaptation_profile = await material_adaptation_profile(
            connection,
            learner_id=str(row["learner_id"]),
            objective_bundle=row["objective_bundle"],
        )
    return row, tuple(context_rows), adaptation_profile, requeued


async def _persist_objective(
    row: dict[str, Any],
    objective: LearningObjectiveBundle,
) -> None:
    async with get_engine().begin() as connection:
        result = await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == row["material_id"],
                tables.personalized_training_materials.c.claimed_by == row["claimed_by"],
            )
            .values(
                objective_bundle=objective.model_dump(mode="json"),
                graph_thread_id=row["graph_thread_id"],
                graph_version=GRAPH_VERSION,
                updated_at=datetime.now(UTC),
            )
        )
        if not result.rowcount:
            raise MaterialLeaseLostError(str(row["material_id"]))


def _evidence_asset_ids(objective: LearningObjectiveBundle, article: dict[str, Any]) -> list[str]:
    return [
        asset_id
        for asset_id in article.get("source_asset_ids", [])
        if asset_id in objective.source_asset_ids
    ]


async def _persisted_reading_components(
    material_id: str,
    state: dict[str, Any],
    objective: LearningObjectiveBundle,
    reading_artifact_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    question_revision = int(state["question_revision"])
    grammar_revision = int(state["grammar_revision"])
    question_draft = await _load_cached_assessment(
        material_id=material_id, revision=question_revision
    )
    grammar_draft = await _load_cached_assessment(
        material_id=material_id, revision=grammar_revision, component="grammar_annotations"
    )
    questions = [
        persisted_question(
            ReadingQuestionArtifact.model_validate(value),
            difficulty_tier=draft.difficulty_tier,
            public_explanation=draft.public_explanation,
            reading_artifact_id=reading_artifact_id,
        )
        for value, draft in zip(state["questions"], question_draft.questions, strict=True)
    ]
    annotations = []
    for value, draft in zip(
        state["grammar_annotations"], grammar_draft.grammar_annotations, strict=True
    ):
        annotation = GrammarAnalysisArtifact.model_validate(value)
        annotations.append(
            persisted_grammar(
                annotation,
                draft,
                selection_reason_codes=_grammar_selection_reason_codes(
                    objective, annotation.construction_id
                ),
            )
        )
    return questions, annotations


async def _persist_review_candidate(
    row: dict[str, Any],
    state: dict[str, Any],
) -> None:
    material_id = str(row["material_id"])
    objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
    article = dict(state["article"])
    revision = int(state.get("repair_attempts", 0))
    reading_artifact_id = ContentArtifact.model_validate(article["artifact"]).artifact_id
    persisted_questions, persisted_annotations = await _persisted_reading_components(
        material_id, state, objective, reading_artifact_id
    )
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await check_sources_for_publish(connection, row)
        updated = await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == material_id,
                tables.personalized_training_materials.c.claimed_by == row["claimed_by"],
            )
            .values(
                title=str(article["title"]),
                paragraphs=list(article["paragraphs"]),
                focus_points=list(article.get("focus_points", [])),
                status="awaiting_review",
                quality_status="semantic_review_required",
                quality_reports=list(state["quality_reports"]),
                objective_bundle=objective.model_dump(mode="json"),
                question_bank=persisted_questions,
                grammar_annotations=persisted_annotations,
                evidence_target_asset_ids=_evidence_asset_ids(objective, article),
                generation_error_code=None,
                claimed_by=None,
                lease_expires_at=None,
                next_generation_attempt_at=None,
                graph_version=str(state["graph_version"]),
                updated_at=now,
            )
        )
        if not updated.rowcount:
            raise MaterialLeaseLostError(material_id)
        await _insert_event(
            connection,
            material_id=material_id,
            event_type=("semantic_revision_ready" if revision else "semantic_review_requested"),
            stage="awaiting_review",
            attempt=int(row.get("generation_attempt_count", 1)),
            message="完整材料包已通过确定性门, 等待人工语义审核",
            detail={
                "article_artifact_id": reading_artifact_id,
                "question_count": len(persisted_questions),
                "grammar_count": len(persisted_annotations),
                "repair_attempts": revision,
            },
            occurred_at=now,
        )


async def _publish_reviewed_material(
    *,
    material_id: str,
    claimed_by: str,
    state: dict[str, Any],
    publish_key: str,
    graph_thread_id: str,
) -> str:
    decision = dict(state.get("review_decision", {}))
    reviewer_id = str(decision.get("reviewer_id", "personalized_content_review_agent"))
    automated = reviewer_id == "personalized_content_review_agent"
    review_evidence = state.get("review_evidence")
    reason = (
        str(review_evidence["summary"])
        if automated
        and isinstance(review_evidence, dict)
        and review_evidence.get("verdict") == "approve"
        else str(decision.get("reason", "automated_semantic_review_passed"))
    )
    objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
    article = dict(state["article"])
    revision = int(state.get("repair_attempts", 0))
    reading_artifact_id = ContentArtifact.model_validate(article["artifact"]).artifact_id
    persisted_questions, persisted_annotations = await _persisted_reading_components(
        material_id, state, objective, reading_artifact_id
    )
    existing_reports = [QualityReport.model_validate(value) for value in state["quality_reports"]]
    final_reports = (
        existing_reports
        if automated
        else [
            *existing_reports,
            QualityReport(
                report_id=f"{material_id}_human_{sha256(publish_key.encode()).hexdigest()[:16]}",
                artifact_id=ContentArtifact.model_validate(
                    state["article"]["artifact"]
                ).artifact_id,
                validator_id=reviewer_id,
                validator_version="human-v1",
                result=QualityResult.PASS,
                severity=QualitySeverity.INFO,
                confidence=1.0,
            ),
        ]
    )
    review_report = next(
        (
            report
            for report in final_reports
            if report.validator_id
            in {
                "personalized_content_review_agent",
                "personalized_content_review_agent_fixture",
            }
            and report.result is QualityResult.PASS
        ),
        None,
    )
    review_version = (
        review_report.validator_version if automated and review_report is not None else "human-v1"
    )
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        material = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        tables.personalized_training_materials.c.material_id == material_id
                    )
                )
            )
            .mappings()
            .one()
        )
        if material["graph_thread_id"] != graph_thread_id:
            raise MaterialLeaseLostError(material_id)
        await check_sources_for_publish(connection, material)
        reviewed_annotations = _human_reviewed_grammar_annotations(
            persisted_annotations,
            reviewer_id=reviewer_id,
            reviewed_at=now,
            automated=automated,
            review_version=review_version,
            require_annotations=bool(objective.target_grammar_structures),
        )
        updated = await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == material_id,
                tables.personalized_training_materials.c.claimed_by == claimed_by,
            )
            .values(
                title=str(article["title"]),
                paragraphs=list(article["paragraphs"]),
                focus_points=list(article.get("focus_points", [])),
                status="ready",
                quality_status="semantic_reviewed",
                objective_bundle=objective.model_dump(mode="json"),
                question_bank=persisted_questions,
                grammar_annotations=reviewed_annotations,
                evidence_target_asset_ids=_evidence_asset_ids(objective, article),
                quality_reports=[report.model_dump(mode="json") for report in final_reports],
                generation_error_code=None,
                claimed_by=None,
                lease_expires_at=None,
                next_generation_attempt_at=None,
                graph_version=str(state["graph_version"]),
                publish_checkpoint_due_at=now + GENERATION_LEASE,
                completed_at=now,
                updated_at=now,
            )
        )
        if not updated.rowcount:
            published = await connection.scalar(
                sa.select(tables.personalized_training_materials.c.material_id).where(
                    tables.personalized_training_materials.c.material_id == material_id,
                    tables.personalized_training_materials.c.graph_thread_id == graph_thread_id,
                    tables.personalized_training_materials.c.quality_status == "semantic_reviewed",
                    tables.personalized_training_materials.c.status.in_(
                        ("ready", "in_progress", "completed")
                    ),
                )
            )
            if published is None or (
                await material_publish_receipt(connection, material_id, graph_thread_id)
                != publish_key
            ):
                raise MaterialLeaseLostError(material_id)
            return material_id
        already_recorded = await connection.scalar(
            sa.select(tables.personalized_material_events.c.event_id).where(
                tables.personalized_material_events.c.material_id == material_id,
                tables.personalized_material_events.c.event_type == "semantic_review_approved",
            )
        )
        await _record_semantic_repair_events(
            connection,
            material_id=material_id,
            repair_history=list(state.get("repair_history", [])),
            occurred_at=now,
            graph_thread_id=graph_thread_id,
        )
        if already_recorded is None:
            await _insert_event(
                connection,
                material_id=material_id,
                event_type="semantic_review_approved",
                stage="ready",
                message=(
                    "独立审核 Agent 已批准完整材料包, 允许进入用户训练链路"
                    if automated
                    else "人工异常审核已批准完整材料包, 允许进入用户训练链路"
                ),
                detail={
                    "reviewer_id": reviewer_id,
                    "reason": reason,
                    "publish_key": publish_key,
                    "graph_thread_id": graph_thread_id,
                    "repair_attempts": revision,
                    "repair_history": list(state.get("repair_history", [])),
                },
                occurred_at=now,
            )
    return material_id


def _human_reviewed_grammar_annotations(
    annotations: object,
    *,
    reviewer_id: str,
    reviewed_at: datetime,
    review_version: str,
    automated: bool = False,
    require_annotations: bool = True,
) -> list[dict[str, Any]]:
    if not isinstance(annotations, list):
        raise RuntimeError("personalized_grammar_annotations_invalid_during_publish")
    if not annotations and require_annotations:
        raise RuntimeError("personalized_grammar_annotations_missing_during_publish")
    reviewed: list[dict[str, Any]] = []
    for value in annotations:
        if not isinstance(value, dict) or not isinstance(value.get("analysis"), dict):
            raise RuntimeError("personalized_grammar_annotation_invalid_during_publish")
        analysis = dict(value["analysis"])
        analysis.update(
            {
                "parser_id": (
                    "personalized_content_review_agent" if automated else "human_semantic_review"
                ),
                "parser_version": review_version,
                "confidence": 0.9 if automated else 1.0,
                "status": "resolved",
            }
        )
        reviewed.append(
            {
                **value,
                "analysis": analysis,
                "review": {
                    "reviewer_id": reviewer_id,
                    "reviewed_at": reviewed_at.isoformat(),
                },
            }
        )
    return reviewed


async def _reject_reviewed_material(
    *,
    material_id: str,
    claimed_by: str,
    reviewer_id: str,
    reason: str,
    issue_code: str | None = None,
    repair_attempts: int = 0,
    repair_history: list[dict[str, Any]] | None = None,
    graph_thread_id: str | None = None,
) -> None:
    now = datetime.now(UTC)
    rejection_code = (
        "automated_quality_review_rejected"
        if reviewer_id == "personalized_content_review_agent"
        else "human_semantic_review_rejected"
    )
    async with get_engine().begin() as connection:
        updated = await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == material_id,
                tables.personalized_training_materials.c.claimed_by == claimed_by,
            )
            .values(
                status="rejected",
                quality_status="rejected",
                generation_error_code=rejection_code,
                claimed_by=None,
                lease_expires_at=None,
                completed_at=now,
                updated_at=now,
            )
        )
        if not updated.rowcount:
            raise MaterialLeaseLostError(material_id)
        await _record_semantic_repair_events(
            connection,
            material_id=material_id,
            repair_history=repair_history or [],
            occurred_at=now,
            graph_thread_id=graph_thread_id,
        )
        await _insert_event(
            connection,
            material_id=material_id,
            event_type="semantic_review_rejected",
            stage="rejected",
            message=(
                "独立审核 Agent 未通过材料包, 未进入用户训练队列"
                if reviewer_id == "personalized_content_review_agent"
                else "经用户授权的人工异常审核拒绝材料包, 未进入训练"
            ),
            detail={
                "reviewer_id": reviewer_id,
                "reason": reason,
                "reason_code": issue_code or rejection_code,
                "graph_thread_id": graph_thread_id,
                "repair_attempts": repair_attempts,
                "repair_history": repair_history or [],
                "exhausted": repair_attempts >= 2,
            },
            occurred_at=now,
        )


async def _record_semantic_repair_events(
    connection: Any,
    *,
    material_id: str,
    repair_history: list[dict[str, Any]],
    occurred_at: datetime,
    graph_thread_id: str | None = None,
) -> None:
    """Persist one idempotent request/completion pair for every graph repair round."""

    for instruction in repair_history:
        attempt = int(instruction.get("attempt", 0))
        scope = str(instruction.get("scope", ""))
        if attempt <= 0 or not scope:
            continue
        invocation_kind = {"article": "article", "question_bank": "question_repair"}.get(
            scope, "assessment"
        )
        invocation_key = _model_invocation_key(material_id, invocation_kind, attempt)
        invocation = (
            (
                await connection.execute(
                    sa.select(
                        tables.model_invocation_ledger.c.request_hash,
                        tables.model_invocation_ledger.c.output_hash,
                    ).where(tables.model_invocation_ledger.c.invocation_key == invocation_key)
                )
            )
            .mappings()
            .one_or_none()
        )
        common_detail = {
            "attempt": attempt,
            "scope": scope,
            "issue_code": str(instruction.get("issue_code", "")),
            "reviewer_verdict": str(instruction.get("reviewer_verdict", "")),
            "source_report_id": str(instruction.get("source_report_id", "")),
            "graph_thread_id": graph_thread_id,
        }
        requested_detail = {
            **common_detail,
            "required_fix_count": len(instruction.get("required_fixes", [])),
        }
        completed_detail = {
            **common_detail,
            "invocation_key": invocation_key,
            "request_hash": str(invocation["request_hash"]) if invocation is not None else None,
            "output_hash": str(invocation["output_hash"]) if invocation is not None else None,
        }
        for event_type, stage, message, detail in (
            (
                "semantic_repair_requested",
                "quality_repair_requested",
                "独立审核 Agent 已请求定向修复候选材料",
                requested_detail,
            ),
            (
                "semantic_repair_completed",
                "quality_repair_completed",
                "生成 Agent 已完成定向修复并重新提交审核",
                completed_detail,
            ),
        ):
            duplicate_scope = [
                tables.personalized_material_events.c.material_id == material_id,
                tables.personalized_material_events.c.event_type == event_type,
                tables.personalized_material_events.c.attempt == attempt,
            ]
            if graph_thread_id is not None:
                duplicate_scope.append(
                    tables.personalized_material_events.c.detail["graph_thread_id"].astext
                    == graph_thread_id
                )
            exists = await connection.scalar(
                sa.select(tables.personalized_material_events.c.event_id).where(*duplicate_scope)
            )
            if exists is None:
                await _insert_event(
                    connection,
                    material_id=material_id,
                    event_type=event_type,
                    stage=stage,
                    attempt=attempt,
                    message=message,
                    detail=detail,
                    occurred_at=occurred_at,
                )
