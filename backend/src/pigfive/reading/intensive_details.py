"""Bind optional teaching details to the completed analysis and its validated span."""

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.contracts.teaching import IntensiveDetailKind, IntensiveDetailMode
from pigfive.persistence import tables
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.errors import DomainError
from pigfive.reading.schemas import AnnotationAnalysisView, IntensiveDetailInput


async def offer_intensive_details(
    connection: AsyncConnection,
    analysis: AnnotationAnalysisView,
    *,
    task_id: str,
    task_version: int,
    span_digest: str,
    parent_invocation_key: str,
    deferred: bool,
) -> None:
    if analysis.source != "model" or analysis.agent_plan is None:
        return
    offered: dict[IntensiveDetailKind, IntensiveDetailMode] = {}
    if deferred:
        if analysis.component_map_status == "complete" and analysis.sentence_components:
            offered = {"knowledge_cards": "deferred", "grammar_points": "deferred"}
    else:
        displayed = {
            ref for part in analysis.agent_plan.ui_components for ref in part.artifact_refs
        }
        if analysis.knowledge_cards and "knowledge_cards" in displayed:
            offered["knowledge_cards"] = "eager"
        if analysis.grammar_points and "grammar_points" in displayed:
            offered["grammar_points"] = "eager"
    analysis.intensive_details = offered
    if not offered:
        return
    now = datetime.now(UTC)
    await connection.execute(
        insert(tables.intensive_detail_usage)
        .values(
            [
                dict(
                    analysis_id=analysis.analysis_id,
                    detail_kind=kind,
                    task_id=task_id,
                    task_version=task_version,
                    span_digest=span_digest,
                    parent_invocation_key=parent_invocation_key,
                    delivery_mode=mode,
                    offered_at=now,
                )
                for kind, mode in offered.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=["analysis_id", "detail_kind"])
    )


async def open_intensive_detail(
    connection: AsyncConnection,
    detail: IntensiveDetailInput,
    *,
    task_id: str,
    task_version: int,
    span_digest: str,
) -> AnnotationAnalysisView | None:
    usage = tables.intensive_detail_usage
    ledger = tables.model_invocation_ledger.c
    selection = (
        usage.c.analysis_id == detail.analysis_id,
        usage.c.detail_kind == detail.kind,
        usage.c.task_id == task_id,
        usage.c.task_version == task_version,
        usage.c.span_digest == span_digest,
    )
    offer = (
        await connection.execute(
            sa.select(usage.c.delivery_mode, usage.c.first_opened_at, ledger.response_payload)
            .join_from(
                usage,
                tables.model_invocation_ledger,
                usage.c.parent_invocation_key == ledger.invocation_key,
            )
            .where(*selection, ledger.task_id == task_id, ledger.status == "completed")
        )
    ).one_or_none()
    if (
        offer is None
        or not offer.response_payload
        or (offer.response_payload.get("analysis_id") != detail.analysis_id)
    ):
        raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, "intensive_detail_not_available")
    if offer.first_opened_at is None:
        await connection.execute(
            usage.update()
            .where(*selection, usage.c.first_opened_at.is_(None))
            .values(first_opened_at=datetime.now(UTC))
        )
    if offer.delivery_mode == "eager":
        return AnnotationAnalysisView.model_validate(offer.response_payload)
    return None
