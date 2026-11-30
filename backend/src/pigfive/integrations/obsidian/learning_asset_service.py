"""Create an asset index entry before its first Vault observation."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables
from pigfive.settings import get_settings


async def insert_pending_asset(
    connection: AsyncConnection,
    *,
    learner_id: str,
    asset_id: str,
    kind: str,
    title: str,
    tags: list[str],
    source_type: str,
    source_title: str | None,
    now: datetime,
    source_task_id: str | None = None,
    source_annotation_id: str | None = None,
    source_intervention_id: str | None = None,
    next_review_at: datetime | None = None,
) -> None:
    await connection.execute(
        tables.learning_asset_index.insert().values(
            asset_id=asset_id,
            learner_id=learner_id,
            asset_kind=kind,
            display_title=title,
            tag_index=tags,
            source_type=source_type,
            source_title=source_title,
            source_task_id=source_task_id,
            source_annotation_id=source_annotation_id,
            source_intervention_id=source_intervention_id,
            vault_provider="obsidian",
            vault_id=get_settings().obsidian_vault_name,
            evidence_status="pending_validation",
            evidence_count=0,
            next_review_at=next_review_at,
            starred=False,
            sync_status="pending_export",
            created_at=now,
            updated_at=now,
            version=1,
        )
    )
