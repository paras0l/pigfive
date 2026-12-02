"""Write evidence with an outbox message and consume it transactionally."""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.learner_assessment.catalog import PILOT_VERSION
from pigfive.learner_assessment.domain import Evidence, Outcome, Scene, project
from pigfive.learner_assessment.tables import evidence, excluded_item, pilot, state
from pigfive.persistence.background_tables import outbox_messages
from pigfive.persistence.database import get_engine

TOPIC = "assessment.knowledge_evidence_changed.v1"


@dataclass(frozen=True)
class EvidenceWrite:
    learner_id: str
    point_id: str
    scene: Scene
    item_id: str
    context_id: str
    source_id: str
    outcome: Outcome
    observed_at: datetime
    error_key: str | None = None
    run_id: str | None = None
    difficulty: str = "standard"
    detail: dict[str, Any] = field(default_factory=dict)


async def pilot_setting(connection: AsyncConnection) -> tuple[bool, int]:
    row = (
        (await connection.execute(sa.select(pilot).where(pilot.c.pilot_id == PILOT_VERSION)))
        .mappings()
        .one_or_none()
    )
    return (bool(row["enabled"]), int(row["version"])) if row else (False, 0)


async def lock_key(connection: AsyncConnection, key: str) -> None:
    await connection.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(key, 0)))
    )


def in_scope() -> sa.ColumnElement[bool]:
    return ~sa.exists(
        sa.select(excluded_item.c.item_id).where(excluded_item.c.item_id == evidence.c.item_id)
    )


async def exclusions(connection: AsyncConnection) -> set[str]:
    return set((await connection.scalars(sa.select(excluded_item.c.item_id))).all())


async def enqueue_projection(
    connection: AsyncConnection,
    learner_id: str,
    point_id: str,
    scene: str,
    now: datetime,
) -> None:
    await connection.execute(
        outbox_messages.insert().values(
            message_id=uuid4(),
            topic=TOPIC,
            aggregate_id=learner_id,
            payload={"point_id": point_id, "scene": scene},
            status="pending",
            attempt_count=0,
            occurred_at=now,
            available_at=now,
        )
    )


async def record(
    connection: AsyncConnection,
    item: EvidenceWrite,
    *,
    now: datetime,
) -> bool:
    await lock_key(connection, f"assessment-item:{item.item_id}")
    if await connection.scalar(
        sa.select(excluded_item.c.item_id).where(excluded_item.c.item_id == item.item_id)
    ):
        return False
    key = f"{item.learner_id}:{item.point_id}:{item.scene}:{item.source_id}"
    evidence_id = sha256(key.encode()).hexdigest()
    inserted = await connection.scalar(
        pg_insert(evidence)
        .values(evidence_id=evidence_id, created_at=now, **asdict(item))
        .on_conflict_do_nothing(index_elements=[evidence.c.evidence_id])
        .returning(evidence.c.evidence_id)
    )
    if inserted is None:
        return False
    await enqueue_projection(connection, item.learner_id, item.point_id, item.scene, now)
    return True


def evidence_from_row(row: RowMapping) -> Evidence:
    return Evidence(
        row["evidence_id"],
        row["context_id"],
        row["difficulty"],
        row["outcome"],
        row["observed_at"],
        row["error_key"],
    )


async def _refresh(
    connection: AsyncConnection,
    learner_id: str,
    point_id: str,
    scene: str,
) -> None:
    await lock_key(connection, f"assessment-state:{learner_id}:{point_id}:{scene}")
    scope = (
        evidence.c.learner_id == learner_id,
        evidence.c.point_id == point_id,
        evidence.c.scene == scene,
    )
    rows = (
        (await connection.execute(sa.select(evidence).where(*scope, in_scope()))).mappings().all()
    )
    if not rows:
        await connection.execute(
            state.delete().where(
                state.c.learner_id == learner_id,
                state.c.point_id == point_id,
                state.c.scene == scene,
            )
        )
        return
    projection = project([evidence_from_row(row) for row in rows])
    now = datetime.now(UTC)
    upsert = pg_insert(state).values(
        learner_id=learner_id,
        point_id=point_id,
        scene=scene,
        projection=projection.model_dump(mode="json"),
        updated_at=now,
        due_at=projection.next_review_at,
    )
    await connection.execute(
        upsert.on_conflict_do_update(
            index_elements=[state.c.learner_id, state.c.point_id, state.c.scene],
            set_={
                "projection": upsert.excluded.projection,
                "updated_at": now,
                "due_at": upsert.excluded.due_at,
                "due_published_at": sa.case(
                    (
                        state.c.due_at.is_not_distinct_from(upsert.excluded.due_at),
                        state.c.due_published_at,
                    ),
                    else_=None,
                ),
            },
        )
    )
    ids = [row["evidence_id"] for row in rows if row["processed_at"] is None]
    if ids:
        await connection.execute(
            evidence.update().where(evidence.c.evidence_id.in_(ids)).values(processed_at=now)
        )


async def process_next_knowledge_event() -> bool:
    async with get_engine().begin() as connection:
        now = datetime.now(UTC)
        message = (
            (
                await connection.execute(
                    sa.select(outbox_messages)
                    .where(
                        outbox_messages.c.topic == TOPIC,
                        outbox_messages.c.status == "pending",
                        outbox_messages.c.available_at <= now,
                    )
                    .order_by(outbox_messages.c.available_at, outbox_messages.c.message_id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            )
            .mappings()
            .one_or_none()
        )
        if message is None:
            return False
        await _refresh(
            connection,
            message["aggregate_id"],
            message["payload"]["point_id"],
            message["payload"]["scene"],
        )
        await connection.execute(
            outbox_messages.update()
            .where(outbox_messages.c.message_id == message["message_id"])
            .values(
                status="processed",
                processed_at=datetime.now(UTC),
                attempt_count=outbox_messages.c.attempt_count + 1,
            )
        )
    return True


async def publish_due_knowledge_reviews() -> int:
    """Publish each dated review once. A new projection can supersede its date."""
    async with get_engine().begin() as connection:
        now = datetime.now(UTC)
        result = await connection.execute(
            state.update()
            .where(
                state.c.due_at <= now,
                state.c.due_published_at.is_(None),
            )
            .values(due_published_at=now)
            .returning(state.c.point_id)
        )
        return len(result.all())
