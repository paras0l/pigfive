"""Single-owner delivery of immutable commands to an Obsidian destination."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables

DELIVERY_TOPIC = "asset_export_requested"
DEFAULT_LEASE_SECONDS = 90
MAX_DELIVERY_ATTEMPTS = 5


class DeliveryOperation(StrEnum):
    CREATE = "CREATE"
    APPEND_PATCH = "APPEND_PATCH"


class DeliveryChannel(StrEnum):
    PLUGIN = "plugin"
    BRIDGE = "bridge"


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"
    LEASED = "LEASED"
    APPLIED_REPORTED = "APPLIED_REPORTED"
    RECONCILED = "RECONCILED"
    CONFLICT = "CONFLICT"
    CANCELED = "CANCELED"
    DEAD_LETTER = "DEAD_LETTER"


@dataclass(frozen=True, slots=True)
class DeliveryTarget:
    channel: DeliveryChannel
    connection_id: str | None


@dataclass(frozen=True, slots=True)
class ClaimedDelivery:
    message_id: UUID
    asset_id: str
    learner_id: str
    operation: DeliveryOperation
    generation: int
    payload: dict[str, Any]
    target_connection_id: str | None
    attempt_number: int


def normalize_delivery_payload(payload: dict[str, Any]) -> tuple[DeliveryOperation, dict[str, Any]]:
    """Validate the durable command without silently defaulting unknown operations."""
    normalized = dict(payload)
    raw_operation = normalized.get("operation")
    if raw_operation is None:
        # asset/v1 is the only legacy command that predates the operation field.
        if normalized.get("export_schema_version") != "asset/v1":
            raise ValueError("vault_delivery_operation_required")
        raw_operation = DeliveryOperation.CREATE.value
        normalized["operation"] = raw_operation
    try:
        operation = DeliveryOperation(str(raw_operation))
    except ValueError as exc:
        raise ValueError("vault_delivery_operation_unknown") from exc
    required = {"asset_id", "export_schema_version"}
    if not required.issubset(normalized):
        raise ValueError("vault_delivery_payload_incomplete")
    if operation is DeliveryOperation.APPEND_PATCH and (
        not normalized.get("patch_content") or not normalized.get("expected_content_hash")
    ):
        raise ValueError("vault_delivery_patch_incomplete")
    return operation, normalized


async def enqueue_vault_delivery(
    connection: AsyncConnection,
    *,
    message_id: UUID,
    learner_id: str,
    asset_id: str,
    payload: dict[str, Any],
    occurred_at: datetime,
    outbox_status: str = "pending",
    plugin_connection_id: str | None = None,
) -> None:
    """Insert the compatibility Outbox row and its immutable delivery command atomically."""
    operation, command_payload = normalize_delivery_payload(payload)
    target = await _select_target(
        connection,
        learner_id,
        operation=operation,
        plugin_connection_id=plugin_connection_id,
    )
    await connection.execute(
        pg_insert(tables.outbox_messages)
        .values(
            message_id=message_id,
            topic=DELIVERY_TOPIC,
            aggregate_id=asset_id,
            payload=command_payload,
            status=outbox_status,
            attempt_count=0,
            occurred_at=occurred_at,
            available_at=occurred_at,
            processed_at=None,
        )
        .on_conflict_do_nothing(index_elements=["message_id"])
    )
    if outbox_status != "pending":
        return
    await connection.execute(
        pg_insert(tables.vault_delivery_commands)
        .values(
            message_id=message_id,
            learner_id=learner_id,
            asset_id=asset_id,
            operation=operation.value,
            target_channel=target.channel.value,
            target_connection_id=target.connection_id,
            generation=1,
            status=DeliveryStatus.PENDING.value,
            command_payload=command_payload,
            lease_owner=None,
            lease_expires_at=None,
            created_at=occurred_at,
            updated_at=occurred_at,
        )
        .on_conflict_do_nothing(index_elements=["message_id"])
    )


async def backfill_pending_delivery_commands(connection: AsyncConnection) -> int:
    """Classify legacy pending messages without guessing PATCH success or ownership."""
    rows = (
        (
            await connection.execute(
                sa.select(
                    tables.outbox_messages.c.message_id,
                    tables.outbox_messages.c.aggregate_id,
                    tables.outbox_messages.c.payload,
                    tables.outbox_messages.c.occurred_at,
                    tables.learning_asset_index.c.learner_id,
                )
                .join(
                    tables.learning_asset_index,
                    tables.learning_asset_index.c.asset_id == tables.outbox_messages.c.aggregate_id,
                )
                .outerjoin(
                    tables.vault_delivery_commands,
                    tables.vault_delivery_commands.c.message_id
                    == tables.outbox_messages.c.message_id,
                )
                .where(
                    tables.outbox_messages.c.topic == DELIVERY_TOPIC,
                    tables.outbox_messages.c.status == "pending",
                    tables.vault_delivery_commands.c.message_id.is_(None),
                )
                .with_for_update(of=tables.outbox_messages, skip_locked=True)
            )
        )
        .mappings()
        .all()
    )
    inserted = 0
    for row in rows:
        try:
            operation, payload = normalize_delivery_payload(dict(row["payload"] or {}))
        except ValueError:
            operation = DeliveryOperation.CREATE
            payload = dict(row["payload"] or {})
            target = DeliveryTarget(DeliveryChannel.BRIDGE, None)
            status = DeliveryStatus.DEAD_LETTER
        else:
            try:
                target = await _select_target(
                    connection, str(row["learner_id"]), operation=operation
                )
                status = DeliveryStatus.PENDING
            except ValueError:
                target = DeliveryTarget(DeliveryChannel.PLUGIN, None)
                status = DeliveryStatus.DEAD_LETTER
        result = await connection.execute(
            pg_insert(tables.vault_delivery_commands)
            .values(
                message_id=row["message_id"],
                learner_id=str(row["learner_id"]),
                asset_id=str(row["aggregate_id"]),
                operation=operation.value,
                target_channel=target.channel.value,
                target_connection_id=target.connection_id,
                generation=1,
                status=status.value,
                command_payload=payload,
                lease_owner=None,
                lease_expires_at=None,
                created_at=row["occurred_at"],
                updated_at=_utc_now(),
            )
            .on_conflict_do_nothing(index_elements=["message_id"])
        )
        inserted += int(result.rowcount or 0)
    return inserted


async def claim_plugin_deliveries(
    connection: AsyncConnection,
    *,
    learner_id: str,
    connection_id: str,
    limit: int = 80,
    sources_only: bool = False,
) -> tuple[ClaimedDelivery, ...]:
    return await _claim_deliveries(
        connection,
        channel=DeliveryChannel.PLUGIN,
        owner=f"plugin:{connection_id}",
        learner_id=learner_id,
        connection_id=connection_id,
        limit=limit,
        sources_only=sources_only,
    )


async def claim_next_bridge_delivery(
    connection: AsyncConnection, *, owner: str
) -> ClaimedDelivery | None:
    claimed = await _claim_deliveries(
        connection,
        channel=DeliveryChannel.BRIDGE,
        owner=owner,
        learner_id=None,
        connection_id=None,
        limit=1,
    )
    return claimed[0] if claimed else None


async def _claim_deliveries(
    connection: AsyncConnection,
    *,
    channel: DeliveryChannel,
    owner: str,
    learner_id: str | None,
    connection_id: str | None,
    limit: int,
    sources_only: bool = False,
) -> tuple[ClaimedDelivery, ...]:
    now = _utc_now()
    filters: list[Any] = [
        tables.vault_delivery_commands.c.target_channel == channel.value,
        sa.or_(
            tables.vault_delivery_commands.c.status == DeliveryStatus.PENDING.value,
            sa.and_(
                tables.vault_delivery_commands.c.status == DeliveryStatus.LEASED.value,
                tables.vault_delivery_commands.c.lease_expires_at < now,
            ),
        ),
    ]
    if learner_id is not None:
        filters.append(tables.vault_delivery_commands.c.learner_id == learner_id)
    if connection_id is not None:
        filters.append(tables.vault_delivery_commands.c.target_connection_id == connection_id)
    if sources_only:
        filters.append(tables.vault_delivery_commands.c.operation == DeliveryOperation.CREATE.value)
    rows = (
        (
            await connection.execute(
                sa.select(tables.vault_delivery_commands)
                .join(
                    tables.outbox_messages,
                    tables.outbox_messages.c.message_id
                    == tables.vault_delivery_commands.c.message_id,
                )
                .where(*filters)
                .where(tables.outbox_messages.c.status == "pending")
                .order_by(
                    sa.case(
                        (
                            tables.vault_delivery_commands.c.status == DeliveryStatus.LEASED.value,
                            0,
                        ),
                        else_=1,
                    ),
                    tables.vault_delivery_commands.c.created_at,
                )
                .with_for_update(skip_locked=True)
                .limit(limit)
            )
        )
        .mappings()
        .all()
    )
    claimed: list[ClaimedDelivery] = []
    for row in rows:
        generation = int(row["generation"]) + (
            1 if row["status"] == DeliveryStatus.LEASED.value else 0
        )
        message_id = UUID(str(row["message_id"]))
        attempt_number = (
            int(
                await connection.scalar(
                    sa.select(sa.func.count())
                    .select_from(tables.vault_delivery_attempts)
                    .where(tables.vault_delivery_attempts.c.message_id == message_id)
                )
                or 0
            )
            + 1
        )
        await connection.execute(
            tables.vault_delivery_commands.update()
            .where(
                tables.vault_delivery_commands.c.message_id == message_id,
                tables.vault_delivery_commands.c.generation == int(row["generation"]),
            )
            .values(
                generation=generation,
                status=DeliveryStatus.LEASED.value,
                lease_owner=owner,
                lease_expires_at=now + timedelta(seconds=DEFAULT_LEASE_SECONDS),
                updated_at=now,
            )
        )
        await connection.execute(
            tables.vault_delivery_attempts.insert().values(
                attempt_id=uuid4(),
                message_id=message_id,
                generation=generation,
                attempt_number=attempt_number,
                owner=owner,
                result="LEASED",
                error_code=None,
                occurred_at=now,
            )
        )
        claimed.append(
            ClaimedDelivery(
                message_id=message_id,
                asset_id=str(row["asset_id"]),
                learner_id=str(row["learner_id"]),
                operation=DeliveryOperation(str(row["operation"])),
                generation=generation,
                payload=dict(row["command_payload"]),
                target_connection_id=row["target_connection_id"],
                attempt_number=attempt_number,
            )
        )
    return tuple(claimed)


async def report_applied(
    connection: AsyncConnection,
    *,
    message_id: UUID,
    generation: int,
    connection_id: str | None,
    source_key: str,
    content_hash: str,
    modified_at: datetime,
    vault_name: str,
    asset_id: str | None = None,
) -> bool:
    command = await _locked_command(connection, message_id)
    _require_current_owner(command, generation=generation, connection_id=connection_id)
    if asset_id is not None and command["asset_id"] != asset_id:
        raise ValueError("vault_delivery_asset_mismatch")
    if command["status"] == DeliveryStatus.RECONCILED.value:
        return False
    if command["status"] not in {
        DeliveryStatus.LEASED.value,
        DeliveryStatus.APPLIED_REPORTED.value,
    }:
        raise ValueError("vault_delivery_not_leased")
    now = _utc_now()
    await connection.execute(
        pg_insert(tables.vault_delivery_receipts)
        .values(
            receipt_id=uuid4(),
            message_id=message_id,
            generation=generation,
            connection_id=connection_id,
            result="APPLIED_REPORTED",
            source_key=source_key,
            content_hash=content_hash,
            modified_at=modified_at,
            vault_name=vault_name,
            reported_at=now,
        )
        .on_conflict_do_nothing(index_elements=["message_id", "generation", "result"])
    )
    await connection.execute(
        tables.vault_delivery_commands.update()
        .where(
            tables.vault_delivery_commands.c.message_id == message_id,
            tables.vault_delivery_commands.c.generation == generation,
        )
        .values(
            status=DeliveryStatus.APPLIED_REPORTED.value,
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
        )
    )
    return True


async def reconcile_observed_asset(
    connection: AsyncConnection,
    *,
    learner_id: str,
    connection_id: str,
    asset_id: str,
    source_key: str,
    content_hash: str,
    observed_at: datetime,
) -> tuple[UUID, ...]:
    rows = (
        (
            await connection.execute(
                sa.select(
                    tables.vault_delivery_commands.c.message_id,
                    tables.vault_delivery_commands.c.generation,
                    tables.vault_delivery_commands.c.operation,
                    tables.vault_delivery_commands.c.command_payload,
                )
                .join(
                    tables.vault_delivery_receipts,
                    sa.and_(
                        tables.vault_delivery_receipts.c.message_id
                        == tables.vault_delivery_commands.c.message_id,
                        tables.vault_delivery_receipts.c.generation
                        == tables.vault_delivery_commands.c.generation,
                        tables.vault_delivery_receipts.c.result == "APPLIED_REPORTED",
                    ),
                )
                .where(
                    tables.vault_delivery_commands.c.learner_id == learner_id,
                    tables.vault_delivery_commands.c.asset_id == asset_id,
                    tables.vault_delivery_commands.c.target_connection_id == connection_id,
                    tables.vault_delivery_commands.c.status
                    == DeliveryStatus.APPLIED_REPORTED.value,
                    tables.vault_delivery_receipts.c.source_key == source_key,
                    tables.vault_delivery_receipts.c.content_hash == content_hash,
                )
                .with_for_update()
            )
        )
        .mappings()
        .all()
    )
    reconciled: list[UUID] = []
    for row in rows:
        message_id = UUID(str(row["message_id"]))
        generation = int(row["generation"])
        if row["operation"] == DeliveryOperation.APPEND_PATCH.value:
            from pigfive.integrations.obsidian.knowledge_patch_reconciliation import (
                apply_reconciled_knowledge_patch,
            )

            await apply_reconciled_knowledge_patch(
                connection,
                learner_id=learner_id,
                asset_id=asset_id,
                content_hash=content_hash,
                payload=dict(row["command_payload"]),
                observed_at=observed_at,
            )
        await connection.execute(
            pg_insert(tables.vault_delivery_receipts)
            .values(
                receipt_id=uuid4(),
                message_id=message_id,
                generation=generation,
                connection_id=connection_id,
                result="OBSERVED_BACK",
                source_key=source_key,
                content_hash=content_hash,
                modified_at=observed_at,
                vault_name=None,
                reported_at=observed_at,
            )
            .on_conflict_do_nothing(index_elements=["message_id", "generation", "result"])
        )
        await connection.execute(
            tables.vault_delivery_commands.update()
            .where(
                tables.vault_delivery_commands.c.message_id == message_id,
                tables.vault_delivery_commands.c.generation == generation,
            )
            .values(status=DeliveryStatus.RECONCILED.value, updated_at=observed_at)
        )
        await connection.execute(
            tables.outbox_messages.update()
            .where(tables.outbox_messages.c.message_id == message_id)
            .values(status="processed", processed_at=observed_at)
        )
        reconciled.append(message_id)
    return tuple(reconciled)


async def record_bridge_result(
    connection: AsyncConnection,
    *,
    delivery: ClaimedDelivery,
    result: str,
    source_key: str | None = None,
    content_hash: str | None = None,
    modified_at: datetime | None = None,
    vault_name: str | None = None,
) -> DeliveryStatus:
    if result == "synced" and source_key and content_hash and modified_at and vault_name:
        await report_applied(
            connection,
            message_id=delivery.message_id,
            generation=delivery.generation,
            connection_id=None,
            source_key=source_key,
            content_hash=content_hash,
            modified_at=modified_at,
            vault_name=vault_name,
        )
        return DeliveryStatus.APPLIED_REPORTED
    now = _utc_now()
    exhausted = delivery.attempt_number >= MAX_DELIVERY_ATTEMPTS
    status = DeliveryStatus.DEAD_LETTER if exhausted else DeliveryStatus.PENDING
    await connection.execute(
        tables.vault_delivery_commands.update()
        .where(
            tables.vault_delivery_commands.c.message_id == delivery.message_id,
            tables.vault_delivery_commands.c.generation == delivery.generation,
        )
        .values(
            status=status.value,
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
        )
    )
    await connection.execute(
        tables.vault_delivery_attempts.update()
        .where(
            tables.vault_delivery_attempts.c.message_id == delivery.message_id,
            tables.vault_delivery_attempts.c.generation == delivery.generation,
            tables.vault_delivery_attempts.c.attempt_number == delivery.attempt_number,
        )
        .values(result="DEAD_LETTER" if exhausted else "RETRY", error_code=result)
    )
    await connection.execute(
        tables.outbox_messages.update()
        .where(tables.outbox_messages.c.message_id == delivery.message_id)
        .values(
            status="dead_letter" if exhausted else "pending",
            available_at=now + timedelta(seconds=min(300, 5 * delivery.attempt_number)),
        )
    )
    return status


async def cancel_delivery(
    connection: AsyncConnection, *, delivery: ClaimedDelivery, reason: str
) -> None:
    now = _utc_now()
    await connection.execute(
        tables.vault_delivery_commands.update()
        .where(
            tables.vault_delivery_commands.c.message_id == delivery.message_id,
            tables.vault_delivery_commands.c.generation == delivery.generation,
        )
        .values(
            status=DeliveryStatus.CANCELED.value,
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
        )
    )
    await connection.execute(
        tables.vault_delivery_attempts.update()
        .where(
            tables.vault_delivery_attempts.c.message_id == delivery.message_id,
            tables.vault_delivery_attempts.c.generation == delivery.generation,
            tables.vault_delivery_attempts.c.attempt_number == delivery.attempt_number,
        )
        .values(result="CANCELED", error_code=reason)
    )
    await connection.execute(
        tables.outbox_messages.update()
        .where(tables.outbox_messages.c.message_id == delivery.message_id)
        .values(status="processed", processed_at=now)
    )


async def _select_target(
    connection: AsyncConnection,
    learner_id: str,
    *,
    operation: DeliveryOperation,
    plugin_connection_id: str | None = None,
) -> DeliveryTarget:
    bindings = tables.obsidian_sync_connections
    eligible = sa.select(bindings.c.connection_id).where(
        bindings.c.learner_id == learner_id,
        bindings.c.revoked_at.is_(None),
    )
    if plugin_connection_id is not None:
        eligible = eligible.where(bindings.c.connection_id == plugin_connection_id)
    connection_id = await connection.scalar(
        eligible.order_by(bindings.c.last_used_at.desc().nullslast(), bindings.c.created_at).limit(
            1
        )
    )
    if connection_id is not None:
        return DeliveryTarget(DeliveryChannel.PLUGIN, str(connection_id))
    if plugin_connection_id is not None:
        raise ValueError("vault_delivery_plugin_connection_invalid")
    if operation is DeliveryOperation.APPEND_PATCH:
        raise ValueError("vault_delivery_patch_requires_plugin_connection")
    return DeliveryTarget(DeliveryChannel.BRIDGE, None)


async def _locked_command(connection: AsyncConnection, message_id: UUID) -> sa.RowMapping:
    command = (
        (
            await connection.execute(
                sa.select(tables.vault_delivery_commands)
                .where(tables.vault_delivery_commands.c.message_id == message_id)
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    if command is None:
        raise ValueError("vault_delivery_not_found")
    return command


def _require_current_owner(
    command: sa.RowMapping, *, generation: int, connection_id: str | None
) -> None:
    if int(command["generation"]) != generation:
        raise ValueError("vault_delivery_generation_stale")
    if command["target_connection_id"] != connection_id:
        raise ValueError("vault_delivery_connection_mismatch")


def _utc_now() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "ClaimedDelivery",
    "DeliveryChannel",
    "DeliveryOperation",
    "DeliveryStatus",
    "backfill_pending_delivery_commands",
    "cancel_delivery",
    "claim_next_bridge_delivery",
    "claim_plugin_deliveries",
    "enqueue_vault_delivery",
    "normalize_delivery_payload",
    "reconcile_observed_asset",
    "record_bridge_result",
    "report_applied",
]
