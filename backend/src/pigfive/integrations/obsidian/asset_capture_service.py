"""Durable semantic write gate for structured learning-asset captures."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.agents.knowledge_extractor import (
    AssetWriteGateOutput,
    create_asset_write_gate,
)
from pigfive.agent.runtime.model_errors import ModelBalanceError, provider_balance_error_from
from pigfive.agent.runtime.observability import observe, stable_trace_id
from pigfive.agent.workflows import GRAPH_VERSION, stable_thread_id
from pigfive.identity.learner_usage import (
    ensure_model_usage_available,
    provider_token_usage,
    record_model_usage,
)
from pigfive.integrations.obsidian.asset_content_denoiser import (
    AssetCaptureProjection,
    AssetCaptureRole,
    AssetWriteDecision,
    LearningAssetCapture,
    project_asset_capture,
)
from pigfive.integrations.obsidian.knowledge_extraction_service import (
    model_from_settings,
)
from pigfive.integrations.obsidian.source_revision_service import observe_source_revision
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

WRITE_GATE_VERSION = "learning-asset-write-gate-v1"


def capture_from_learner_content(
    content: str,
    *,
    asset_kind: str,
) -> LearningAssetCapture:
    """Represent a learner-authored asset as governed source segments."""
    normalized = content.strip()
    role = (
        AssetCaptureRole.REUSABLE_RULE
        if asset_kind in {"reading_skill", "exam_skill", "writing_skill"}
        else AssetCaptureRole.LEARNER_INTERPRETATION
    )
    return LearningAssetCapture.model_validate(
        {
            "schema_version": "learning-asset-capture/v1",
            "segments": [
                {
                    "segment_id": f"learner-content-{offset // 4000 + 1}",
                    "role": role,
                    "content": normalized[offset : offset + 4000],
                    "origin": "learner",
                }
                for offset in range(0, len(normalized), 4000)
            ],
        }
    )


async def enqueue_asset_capture_organization(
    connection: AsyncConnection,
    *,
    learner_id: str,
    asset_id: str,
    capture: LearningAssetCapture,
    captured_at: datetime,
    title: str | None = None,
    asset_kind: str = "learning_asset_capture",
    tags: list[str] | None = None,
) -> tuple[str, str]:
    """Feed a learner capture into the existing knowledge-organization workflow."""

    content = serialize_asset_capture_source(capture)
    content_hash = sha256(content.encode()).hexdigest()
    source_record_id = f"knowledge_source_asset_{sha256(asset_id.encode()).hexdigest()[:36]}"
    run_id = f"organizer_asset_{sha256(asset_id.encode()).hexdigest()[:32]}"
    await connection.execute(
        pg_insert(tables.knowledge_source_records)
        .values(
            source_record_id=source_record_id,
            learner_id=learner_id,
            provider="learning_asset_capture",
            connection_id="internal_learning_asset_capture",
            source_key=f"asset:{asset_id}",
            content_hash=content_hash,
            source_modified_at=captured_at,
            authorized_scope=["learning_asset_capture"],
            captured_content_ref=f"db://knowledge_source_payloads/{source_record_id}",
            supersedes_source_record_id=None,
            captured_at=captured_at,
        )
        .on_conflict_do_nothing(index_elements=["source_record_id"])
    )
    await connection.execute(
        pg_insert(tables.knowledge_source_payloads)
        .values(
            source_record_id=source_record_id,
            content=content,
            created_at=captured_at,
        )
        .on_conflict_do_nothing(index_elements=["source_record_id"])
    )
    await observe_source_revision(
        connection,
        learner_id=learner_id,
        connection_id="internal_learning_asset_capture",
        stable_document_id=asset_id,
        base_content_hash=None,
        content_hash=content_hash,
        source_key=f"asset:{asset_id}",
        title=title or f"Learning asset {asset_id}",
        asset_kind=asset_kind,
        tags=tags or ["learning_asset_capture"],
        excerpt=content[:2000],
        source_modified_at=captured_at,
        observed_at=captured_at,
        provider="learning_asset_capture",
    )
    await connection.execute(
        pg_insert(tables.obsidian_organizer_runs)
        .values(
            run_id=run_id,
            learner_id=learner_id,
            trigger_type="asset_capture",
            trigger_key=f"asset_capture:{asset_id}",
            status="planned",
            prompt_id="learning_asset_write_gate",
            prompt_version=WRITE_GATE_VERSION,
            plan=[],
            error_code=None,
            knowledge_status="extracting",
            runtime_kind="langgraph",
            graph_thread_id=stable_thread_id("knowledge-organization", run_id),
            graph_version=GRAPH_VERSION,
            knowledge_claimed_by=None,
            knowledge_lease_expires_at=None,
            knowledge_attempt_count=0,
            source_record_ids=[source_record_id],
            candidate_ids=[],
            proposal_ids=[],
            created_at=captured_at,
            planned_at=captured_at,
            completed_at=None,
        )
        .on_conflict_do_nothing(index_elements=["trigger_key"])
    )
    return source_record_id, run_id


async def backfill_learning_asset_sources(
    connection: AsyncConnection,
    *,
    limit: int = 200,
) -> int:
    """Attach pre-foundation learner-authored assets to governed source history."""
    rows = (
        (
            await connection.execute(
                sa.select(
                    tables.learning_asset_index,
                    tables.outbox_messages.c.payload.label("delivery_payload"),
                )
                .join(
                    tables.outbox_messages,
                    tables.outbox_messages.c.aggregate_id
                    == tables.learning_asset_index.c.asset_id,
                )
                .where(
                    tables.outbox_messages.c.topic == "asset_export_requested",
                    sa.not_(
                        sa.exists(
                            sa.select(tables.knowledge_source_records.c.source_record_id).where(
                                tables.knowledge_source_records.c.learner_id
                                == tables.learning_asset_index.c.learner_id,
                                tables.knowledge_source_records.c.provider
                                == "learning_asset_capture",
                                tables.knowledge_source_records.c.source_key
                                == sa.literal("asset:")
                                + tables.learning_asset_index.c.asset_id,
                            )
                        )
                    ),
                )
                .order_by(tables.learning_asset_index.c.created_at)
                .limit(limit)
            )
        )
        .mappings()
        .all()
    )
    backfilled = 0
    seen_assets: set[str] = set()
    for row in rows:
        asset_id = str(row["asset_id"])
        payload = row["delivery_payload"]
        if asset_id in seen_assets or not isinstance(payload, dict):
            continue
        content = payload.get("initial_content")
        if not isinstance(content, str) or not content.strip():
            continue
        await enqueue_asset_capture_organization(
            connection,
            learner_id=str(row["learner_id"]),
            asset_id=asset_id,
            capture=capture_from_learner_content(content, asset_kind=str(row["asset_kind"])),
            captured_at=row["created_at"],
            title=str(row["display_title"]),
            asset_kind=str(row["asset_kind"]),
            tags=[str(tag) for tag in row["tag_index"]],
        )
        seen_assets.add(asset_id)
        backfilled += 1
    return backfilled


def serialize_asset_capture_source(capture: LearningAssetCapture) -> str:
    blocks: list[str] = []
    for segment in capture.segments:
        attributes = [
            f"id={segment.segment_id}",
            f"role={segment.role.value}",
            f"origin={segment.origin}",
        ]
        if segment.hint_level is not None:
            attributes.append(f"hint_level={segment.hint_level}")
        blocks.append(f"[segment {' '.join(attributes)}]\n{segment.content}")
    return "\n\n".join(blocks)


def deserialize_asset_capture_source(content: str) -> LearningAssetCapture:
    segments: list[dict[str, object]] = []
    for match in re.finditer(
        r"\[segment (?P<attrs>[^\]]+)\]\n"
        r"(?P<content>.*?)(?=\n\n\[segment |\Z)",
        content,
        re.S,
    ):
        attributes = dict(
            item.split("=", 1) for item in match.group("attrs").split() if "=" in item
        )
        segment: dict[str, object] = {
            "segment_id": attributes["id"],
            "role": attributes["role"],
            "origin": attributes["origin"],
            "content": match.group("content"),
        }
        if "hint_level" in attributes:
            segment["hint_level"] = int(attributes["hint_level"])
        segments.append(segment)
    return LearningAssetCapture.model_validate(
        {
            "schema_version": "learning-asset-capture/v1",
            "segments": segments,
        }
    )


async def refine_pending_asset_capture(
    *,
    message_id: UUID,
    asset_id: str,
    payload: dict[str, Any],
) -> str:
    """Refine one capture outbox payload before its existing export path runs."""

    source_record_id = payload.get("capture_source_record_id")
    if not isinstance(source_record_id, str):
        return "ready"
    async with get_engine().connect() as connection:
        raw_content = await connection.scalar(
            sa.select(tables.knowledge_source_payloads.c.content).where(
                tables.knowledge_source_payloads.c.source_record_id == source_record_id
            )
        )
    if not isinstance(raw_content, str):
        raise RuntimeError("asset_capture_source_payload_missing")
    capture = deserialize_asset_capture_source(raw_content)
    baseline = project_asset_capture(capture)
    output = await _write_gate_output(
        message_id=message_id,
        asset_id=asset_id,
        capture=capture,
        baseline=baseline,
    )
    projection = _guarded_projection(capture, baseline, output)
    now = datetime.now(UTC)
    updated_payload = {
        **payload,
        "initial_content": projection.content,
        "write_decision": projection.model_dump(mode="json", exclude={"content"}),
        "write_gate_version": WRITE_GATE_VERSION,
    }
    content_hash = (
        sha256(projection.content.encode()).hexdigest() if projection.content is not None else None
    )
    projection_id = (
        "asset_projection_"
        + sha256(f"{asset_id}:{source_record_id}:{WRITE_GATE_VERSION}".encode()).hexdigest()[:40]
    )
    async with get_engine().begin() as connection:
        learner_id = await connection.scalar(
            sa.select(tables.learning_asset_index.c.learner_id).where(
                tables.learning_asset_index.c.asset_id == asset_id
            )
        )
        if not isinstance(learner_id, str):
            raise RuntimeError("asset_capture_owner_missing")
        await connection.execute(
            pg_insert(tables.learning_asset_content_projections)
            .values(
                projection_id=projection_id,
                asset_id=asset_id,
                learner_id=learner_id,
                source_record_id=source_record_id,
                schema_version=WRITE_GATE_VERSION,
                decision=projection.decision.value,
                reason_codes=projection.reason_codes,
                retained_segment_ids=projection.retained_segment_ids,
                content=projection.content,
                content_hash=content_hash,
                created_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_asset_content_projection_source")
        )
    if projection.decision is AssetWriteDecision.NOOP:
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.outbox_messages.update()
                .where(tables.outbox_messages.c.message_id == message_id)
                .values(payload=updated_payload)
            )
            await connection.execute(
                tables.learning_asset_index.update()
                .where(tables.learning_asset_index.c.asset_id == asset_id)
                .values(
                    sync_status="error",
                    sync_error_code="content_filtered_noop",
                    updated_at=now,
                )
            )
        return "filtered"
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.outbox_messages.update()
            .where(tables.outbox_messages.c.message_id == message_id)
            .values(payload=updated_payload)
        )
    return "ready"


async def _write_gate_output(
    *,
    message_id: UUID,
    asset_id: str,
    capture: LearningAssetCapture,
    baseline: AssetCaptureProjection,
) -> AssetWriteGateOutput:
    settings = get_settings()
    model = model_from_settings(settings)
    if model is None:
        return AssetWriteGateOutput(
            decision=baseline.decision.value,
            retained_segment_ids=baseline.retained_segment_ids,
            reason_codes=baseline.reason_codes,
            confidence=1,
        )
    request_payload = capture.model_dump(mode="json")
    request_hash = sha256(
        f"{WRITE_GATE_VERSION}:{json.dumps(request_payload, sort_keys=True)}".encode()
    ).hexdigest()
    invocation_key = sha256(f"asset-write-gate:{message_id}:{request_hash}".encode()).hexdigest()
    cached = await _reserve_or_load(
        invocation_key=invocation_key,
        asset_id=asset_id,
        request_hash=request_hash,
    )
    if cached is not None:
        return AssetWriteGateOutput.model_validate(cached)
    await ensure_model_usage_available()
    try:
        source = (
            "<asset_capture>\n"
            + json.dumps(request_payload, ensure_ascii=False)
            + "\n</asset_capture>"
        )
        with observe(
            "knowledge.asset_write_gate",
            as_type="guardrail",
            input=source,
            metadata={
                "project_key": "pigfive",
                "operation": "learning_asset_write_gate",
                "provider": settings.model_adapter,
                "asset_id": asset_id,
                "message_id": str(message_id),
            },
            model=(
                settings.ollama_chat_model
                if settings.model_adapter == "ollama"
                else settings.deepseek_chat_model
                if settings.model_adapter == "deepseek"
                else settings.longcat_chat_model
            ),
            trace_id=stable_trace_id("asset_write_gate", invocation_key),
            version=WRITE_GATE_VERSION,
        ) as observation:
            result = await asyncio.wait_for(
                create_asset_write_gate(model).run(source),
                timeout=settings.model_timeout_seconds,
            )
            output = result.output
            if observation is not None:
                observation.update(output=output.model_dump(mode="json"))
            input_tokens, output_tokens, counting_method = provider_token_usage(
                {}, request_payload=source, output=output.model_dump_json()
            )
            await record_model_usage(
                provider=settings.model_adapter,
                model=(
                    settings.ollama_chat_model
                    if settings.model_adapter == "ollama"
                    else settings.deepseek_chat_model
                    if settings.model_adapter == "deepseek"
                    else settings.longcat_chat_model
                ),
                operation="learning_asset_write_gate",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=settings.model_estimated_cost_usd,
                counting_method=counting_method,
            )
    except ModelBalanceError:
        await _release(invocation_key)
        raise
    except Exception as exc:
        await _release(invocation_key)
        balance_error = provider_balance_error_from(exc, provider=settings.model_adapter)
        if balance_error is not None:
            raise balance_error from exc
        return AssetWriteGateOutput(
            decision=baseline.decision.value,
            retained_segment_ids=baseline.retained_segment_ids,
            reason_codes=[*baseline.reason_codes, "model_gate_fallback"],
            confidence=0,
        )
    await _complete(invocation_key, output)
    return output


def _guarded_projection(
    capture: LearningAssetCapture,
    baseline: AssetCaptureProjection,
    output: AssetWriteGateOutput,
) -> AssetCaptureProjection:
    valid_ids = {segment.segment_id for segment in capture.segments}
    retained_ids = list(dict.fromkeys(output.retained_segment_ids))
    if not retained_ids or any(segment_id not in valid_ids for segment_id in retained_ids):
        return baseline.model_copy(
            update={"reason_codes": [*baseline.reason_codes, "invalid_model_selection_ignored"]}
        )
    selected = capture.model_copy(
        update={
            "segments": [
                segment for segment in capture.segments if segment.segment_id in retained_ids
            ]
        }
    )
    selected_projection = project_asset_capture(selected)
    requested = AssetWriteDecision(output.decision)
    if (
        requested is AssetWriteDecision.KEEP
        and selected_projection.decision is AssetWriteDecision.REVIEW
    ):
        requested = AssetWriteDecision.REVIEW
    guarded_reason_codes = list(selected_projection.reason_codes)
    if (
        requested is AssetWriteDecision.NOOP
        and selected_projection.decision is not AssetWriteDecision.NOOP
    ):
        requested = AssetWriteDecision.REVIEW
        guarded_reason_codes.append("model_noop_requires_review")
    return selected_projection.model_copy(
        update={
            "decision": requested,
            "reason_codes": list(dict.fromkeys([*guarded_reason_codes, *output.reason_codes])),
        }
    )


async def _reserve_or_load(
    *,
    invocation_key: str,
    asset_id: str,
    request_hash: str,
) -> dict[str, Any] | None:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        inserted = await connection.execute(
            pg_insert(tables.model_invocation_ledger)
            .values(
                invocation_key=invocation_key,
                tool_name="learning_asset.write_gate",
                workflow_run_id=asset_id,
                task_id=asset_id,
                request_hash=request_hash,
                status="pending",
                response_payload=None,
                output_hash=None,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["invocation_key"])
        )
        if inserted.rowcount:
            return None
        row = (
            (
                await connection.execute(
                    sa.select(tables.model_invocation_ledger).where(
                        tables.model_invocation_ledger.c.invocation_key == invocation_key
                    )
                )
            )
            .mappings()
            .one()
        )
        if row["request_hash"] != request_hash:
            raise RuntimeError("asset_write_gate_invocation_hash_mismatch")
        if row["status"] == "completed" and isinstance(row["response_payload"], dict):
            return dict(row["response_payload"])
        if row["updated_at"] <= now - timedelta(minutes=5):
            await connection.execute(
                tables.model_invocation_ledger.update()
                .where(tables.model_invocation_ledger.c.invocation_key == invocation_key)
                .values(updated_at=now)
            )
            return None
    raise RuntimeError("asset_write_gate_invocation_in_progress")


async def _complete(invocation_key: str, output: AssetWriteGateOutput) -> None:
    payload = output.model_dump(mode="json")
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.model_invocation_ledger.update()
            .where(tables.model_invocation_ledger.c.invocation_key == invocation_key)
            .values(
                status="completed",
                response_payload=payload,
                output_hash=sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                updated_at=datetime.now(UTC),
            )
        )


async def _release(invocation_key: str) -> None:
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.model_invocation_ledger.delete().where(
                tables.model_invocation_ledger.c.invocation_key == invocation_key,
                tables.model_invocation_ledger.c.status == "pending",
            )
        )
