"""Durably delivers learning-asset export requests to the Obsidian bridge."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import sqlalchemy as sa

from pigfive.integrations.obsidian.asset_capture_service import (
    backfill_learning_asset_sources,
    refine_pending_asset_capture,
)
from pigfive.integrations.obsidian.vault_delivery_service import (
    backfill_pending_delivery_commands,
    cancel_delivery,
    claim_next_bridge_delivery,
    record_bridge_result,
)
from pigfive.integrations.obsidian.vault_write_adapter import apply_bridge_delivery
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

logger = logging.getLogger("binnagent.asset_exporter")


async def requeue_interrupted_asset_exports() -> None:
    async with get_engine().begin() as connection:
        backfilled = await backfill_learning_asset_sources(connection)
        if backfilled:
            logger.info("backfilled governed learning-asset sources: %s", backfilled)
        await backfill_pending_delivery_commands(connection)
        await connection.execute(
            tables.outbox_messages.update()
            .where(
                tables.outbox_messages.c.topic == "asset_export_requested",
                tables.outbox_messages.c.status == "dispatching",
                sa.exists(
                    sa.select(tables.vault_delivery_commands.c.message_id).where(
                        tables.vault_delivery_commands.c.message_id
                        == tables.outbox_messages.c.message_id
                    )
                ),
            )
            .values(status="pending", available_at=_utc_now())
        )
        await connection.execute(
            tables.outbox_messages.update()
            .where(
                tables.outbox_messages.c.topic == "asset_export_requested",
                tables.outbox_messages.c.status == "dispatching",
            )
            .values(status="denoising", available_at=_utc_now())
        )
        await connection.execute(
            tables.vault_delivery_commands.update()
            .where(
                tables.vault_delivery_commands.c.target_channel == "bridge",
                tables.vault_delivery_commands.c.status == "LEASED",
            )
            .values(
                status="PENDING",
                lease_owner=None,
                lease_expires_at=None,
                updated_at=_utc_now(),
            )
        )


async def process_next_asset_export() -> bool:
    if await _refine_next_capture():
        return True
    async with get_engine().begin() as connection:
        await backfill_pending_delivery_commands(connection)
        delivery = await claim_next_bridge_delivery(connection, owner="asset-export-worker")
        if delivery is None:
            return False
        await connection.execute(
            tables.outbox_messages.update()
            .where(tables.outbox_messages.c.message_id == delivery.message_id)
            .values(status="dispatching", attempt_count=delivery.attempt_number)
        )

    try:
        refinement = await refine_pending_asset_capture(
            message_id=delivery.message_id,
            asset_id=delivery.asset_id,
            payload=delivery.payload,
        )
        if refinement == "filtered":
            async with get_engine().begin() as connection:
                await cancel_delivery(connection, delivery=delivery, reason="filtered")
            return True
        applied = await apply_bridge_delivery(delivery)
    except Exception:  # keep the outbox recoverable even when a bridge is unavailable
        logger.exception("asset export crashed: %s", delivery.asset_id)
        async with get_engine().begin() as connection:
            await record_bridge_result(
                connection,
                delivery=delivery,
                result="error",
            )
        return True
    async with get_engine().begin() as connection:
        await record_bridge_result(
            connection,
            delivery=delivery,
            result=applied.result,
            source_key=applied.source_key,
            content_hash=applied.content_hash,
            modified_at=applied.modified_at,
            vault_name=applied.vault_name,
        )
    return True


async def _refine_next_capture() -> bool:
    now = _utc_now()
    async with get_engine().begin() as connection:
        message = (
            (
                await connection.execute(
                    tables.outbox_messages.select()
                    .where(
                        tables.outbox_messages.c.topic == "asset_export_requested",
                        tables.outbox_messages.c.status == "denoising",
                        tables.outbox_messages.c.available_at <= now,
                    )
                    .order_by(tables.outbox_messages.c.occurred_at)
                    .with_for_update(skip_locked=True)
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if message is None:
            return False
        await connection.execute(
            tables.outbox_messages.update()
            .where(tables.outbox_messages.c.message_id == message["message_id"])
            .values(status="dispatching", attempt_count=int(message["attempt_count"]) + 1)
        )
    try:
        result = await refine_pending_asset_capture(
            message_id=message["message_id"],
            asset_id=str(message["aggregate_id"]),
            payload=dict(message["payload"]),
        )
    except Exception:
        logger.exception("asset capture refinement crashed: %s", message["aggregate_id"])
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.outbox_messages.update()
                .where(tables.outbox_messages.c.message_id == message["message_id"])
                .values(status="denoising", available_at=_utc_now())
            )
        return True
    async with get_engine().begin() as connection:
        values = (
            {"status": "processed", "processed_at": _utc_now()}
            if result == "filtered"
            else {"status": "pending", "available_at": _utc_now()}
        )
        await connection.execute(
            tables.outbox_messages.update()
            .where(tables.outbox_messages.c.message_id == message["message_id"])
            .values(**values)
        )
    return True


def _utc_now() -> datetime:
    return datetime.now(UTC)
