"""Infrastructure adapter that applies a claimed delivery through the managed Vault port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa

from pigfive.integrations.obsidian.knowledge_vault import (
    KnowledgeVaultError,
    knowledge_vault_from_settings,
)
from pigfive.integrations.obsidian.vault_delivery_service import ClaimedDelivery, DeliveryOperation
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings


@dataclass(frozen=True, slots=True)
class AppliedVaultWrite:
    result: str
    source_key: str | None = None
    content_hash: str | None = None
    modified_at: datetime | None = None
    vault_name: str | None = None


async def apply_bridge_delivery(delivery: ClaimedDelivery) -> AppliedVaultWrite:
    """Apply only the CREATE operation supported by the managed Bridge/CLI port."""
    if delivery.operation is not DeliveryOperation.CREATE:
        return AppliedVaultWrite(result="vault_delivery_operation_unsupported")
    async with get_engine().connect() as connection:
        asset = (
            (
                await connection.execute(
                    sa.select(tables.learning_asset_index).where(
                        tables.learning_asset_index.c.asset_id == delivery.asset_id,
                        tables.learning_asset_index.c.learner_id == delivery.learner_id,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
    if asset is None:
        return AppliedVaultWrite(result="missing")
    settings = get_settings()
    try:
        created = await knowledge_vault_from_settings(settings).create_note_skeleton(
            asset_id=delivery.asset_id,
            kind=str(asset["asset_kind"]),
            title=str(asset["display_title"]),
            tags=tuple(str(tag) for tag in asset["tag_index"]),
            source_type=str(asset["source_type"]),
            source_task_id=asset["source_task_id"],
            initial_content=delivery.payload.get("initial_content"),
        )
    except KnowledgeVaultError as exc:
        return AppliedVaultWrite(result=exc.code)
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.learning_asset_index.update()
            .where(
                tables.learning_asset_index.c.asset_id == delivery.asset_id,
                tables.learning_asset_index.c.learner_id == delivery.learner_id,
            )
            .values(
                sync_status="applied_reported",
                sync_error_code=None,
                updated_at=now,
            )
        )
    return AppliedVaultWrite(
        result="synced",
        source_key=created.relative_path,
        content_hash=created.content_hash,
        modified_at=now,
        vault_name=settings.obsidian_vault_name or "managed-vault",
    )


__all__ = ["AppliedVaultWrite", "apply_bridge_delivery"]
