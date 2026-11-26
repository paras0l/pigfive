"""Apply staged knowledge-patch projections only after Vault observed-back reconciliation."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables
from pigfive.progress.learning_evidence_service import refresh_asset_projection


async def apply_reconciled_knowledge_patch(
    connection: AsyncConnection,
    *,
    learner_id: str,
    asset_id: str,
    content_hash: str,
    payload: dict[str, object],
    observed_at: datetime,
) -> None:
    proposal_id = payload.get("knowledge_proposal_id")
    expected_raw = payload.get("expected_asset_version")
    action = str(payload.get("knowledge_action") or "")
    if proposal_id is None or not isinstance(expected_raw, int):
        raise ValueError("reconciled_patch_metadata_missing")
    asset = (
        (
            await connection.execute(
                sa.select(tables.learning_asset_index)
                .where(
                    tables.learning_asset_index.c.asset_id == asset_id,
                    tables.learning_asset_index.c.learner_id == learner_id,
                )
                .with_for_update()
            )
        )
        .mappings()
        .one()
    )
    if int(asset["version"]) != expected_raw:
        raise ValueError("reconciled_patch_asset_version_conflict")
    await connection.execute(
        tables.learning_asset_index.update()
        .where(
            tables.learning_asset_index.c.asset_id == asset_id,
            tables.learning_asset_index.c.version == expected_raw,
        )
        .values(
            version=expected_raw + 1,
            content_hash=content_hash,
            sync_status="synced",
            evidence_status=(
                "evidence_conflict" if action == "MARK_CONFLICT" else asset["evidence_status"]
            ),
            sync_error_code=None,
            updated_at=observed_at,
        )
    )
    proposal = (
        (
            await connection.execute(
                sa.select(
                    tables.knowledge_change_proposals,
                    tables.atomic_knowledge_candidates.c.source_record_id,
                )
                .join(
                    tables.atomic_knowledge_candidates,
                    tables.atomic_knowledge_candidates.c.candidate_id
                    == tables.knowledge_change_proposals.c.candidate_id,
                )
                .where(
                    tables.knowledge_change_proposals.c.proposal_id == str(proposal_id),
                    tables.knowledge_change_proposals.c.learner_id == learner_id,
                )
            )
        )
        .mappings()
        .one()
    )
    relation_type = "CONTRADICTS" if action == "MARK_CONFLICT" else "DERIVED_FROM"
    relation_key = f"knowledge-relation:{proposal_id}:{asset_id}:{expected_raw + 1}:{relation_type}"
    await connection.execute(
        pg_insert(tables.knowledge_relations)
        .values(
            relation_id=f"knowledge_relation_{sha256(relation_key.encode()).hexdigest()[:36]}",
            learner_id=learner_id,
            relation_type=relation_type,
            from_entity_id=asset_id,
            from_version=expected_raw + 1,
            to_entity_id=proposal["source_record_id"],
            to_version=1,
            source_spans=list(proposal["source_spans"]),
            supersedes_relation_id=None,
            idempotency_key=relation_key,
            created_at=observed_at,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
    )
    if action != "MARK_CONFLICT":
        return
    await connection.execute(
        pg_insert(tables.learning_evidence)
        .values(
            evidence_id=(
                "evidence_knowledge_conflict_" + sha256(str(proposal_id).encode()).hexdigest()[:32]
            ),
            learner_id=learner_id,
            asset_id=asset_id,
            evidence_type="conflict",
            workflow_run_id=None,
            task_id=None,
            source_version=expected_raw + 1,
            observed_at=observed_at,
            detail={
                "knowledge_proposal_id": str(proposal_id),
                "candidate_id": str(proposal["candidate_id"]),
                "source_spans": list(proposal["source_spans"]),
            },
        )
        .on_conflict_do_nothing(index_elements=["evidence_id"])
    )
    await refresh_asset_projection(
        connection,
        learner_id=learner_id,
        asset_id=asset_id,
        now=observed_at,
        increment_version=False,
    )


__all__ = ["apply_reconciled_knowledge_patch"]
