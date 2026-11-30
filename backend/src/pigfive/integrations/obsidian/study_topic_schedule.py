"""Derive recall cards from evidence and schedule self-assessed practice."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.integrations.obsidian.study_topic_review import (
    ReviewExample,
    ReviewItem,
    ReviewRating,
    ReviewSchedule,
)
from pigfive.persistence import tables

if TYPE_CHECKING:
    from pigfive.integrations.obsidian.study_topics import TopicSource

_LEARNED_INTERVALS = (1, 3, 7, 14, 30)
_RETRY_INTERVAL = timedelta(minutes=10)
_DEFINITION_LABELS = {"笔记释义", "练习包释义", "搭配", "用法规则"}


class StudyCardSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_key: str = Field(min_length=1, max_length=160)
    card_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_id: str = Field(min_length=8, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")


class StudyCardRating(StudyCardSelection):
    version: int = Field(ge=0, le=2_147_483_646)
    rating: ReviewRating


class ReviewVersionConflict(Exception):
    """The submitted review no longer matches the current saved schedule."""


@dataclass(frozen=True)
class ReviewCard:
    card_id: str
    content_hash: str
    item: ReviewItem
    example: ReviewExample
    sources: tuple[TopicSource, ...]

    def schedule(self, saved: sa.RowMapping | None, now: datetime) -> ReviewSchedule:
        if saved is None or saved["content_hash"] != self.content_hash:
            return ReviewSchedule(
                card_id=self.card_id,
                content_hash=self.content_hash,
                version=saved["version"] if saved is not None else 0,
                state="new",
            )
        return ReviewSchedule(
            card_id=self.card_id,
            content_hash=self.content_hash,
            version=saved["version"],
            state="due" if saved["due_at"] <= now else "scheduled",
            due_at=saved["due_at"],
            last_rating=saved["last_rating"],
        )


def _fingerprint(*values: object) -> str:
    return sha256(
        json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def review_cards(
    topic_key: str, items: list[ReviewItem], sources: list[TopicSource]
) -> list[ReviewCard]:
    by_ref = {source.ref: source for source in sources}
    cards = []
    for item in items:
        for example in item.examples:
            labels = {record.label for record in example.records}
            if not (example.records or example.sense_reference):
                continue
            cue = example.question or example.quote
            if not example.question:
                if item.kind == "word":
                    if not (example.quote or labels & _DEFINITION_LABELS):
                        continue
                elif not (example.quote and "用法规则" in labels):
                    continue
            evidence = tuple(by_ref[ref] for ref in example.refs)
            context = (
                (
                    example.material_title,
                    cue,
                    example.selection_start,
                    example.selection_end,
                )
                if cue
                else (evidence[0].source_stream_id,)
            )
            card_id = _fingerprint("note-topic-card", topic_key, item.key, context)
            content_hash = _fingerprint(
                "note-topic-answer-v1",
                item.title,
                example.model_dump(exclude={"review", "refs"}),
                sorted({(source.ref, source.grant_version) for source in evidence}),
            )
            cards.append(ReviewCard(card_id, content_hash, item, example, evidence))
    return cards


async def attach_review_schedules(
    connection: AsyncConnection, owner: str, cards: list[ReviewCard]
) -> None:
    if not cards:
        return
    reviews = tables.note_topic_reviews
    saved = {
        row["card_id"]: row
        for row in (
            await connection.execute(
                sa.select(reviews).where(
                    reviews.c.learner_id == owner,
                    reviews.c.card_id.in_({card.card_id for card in cards}),
                )
            )
        ).mappings()
    }
    now = datetime.now(UTC)
    for card in cards:
        card.example.review = card.schedule(saved.get(card.card_id), now)


async def record_review_rating(
    connection: AsyncConnection, owner: str, card: ReviewCard, command: StudyCardRating
) -> ReviewSchedule:
    # One writer per card, including the first attempt when no schedule row exists yet.
    await connection.execute(
        sa.select(
            sa.func.pg_advisory_xact_lock(
                sa.func.hashtextextended(f"note-review:{owner}:{card.card_id}", 0)
            )
        )
    )
    reviews = tables.note_topic_reviews
    saved = (
        (
            await connection.execute(
                sa.select(reviews).where(
                    reviews.c.learner_id == owner,
                    reviews.c.card_id == card.card_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    now = datetime.now(UTC)
    current = card.schedule(saved, now)
    if saved is not None and saved["last_request_id"] == command.request_id:
        if current.last_rating == command.rating and current.version == command.version + 1:
            return current
        raise ReviewVersionConflict
    if current.version != command.version:
        raise ReviewVersionConflict

    streak = saved["success_streak"] if saved is not None and current.last_rating else 0
    if command.rating == "again":
        streak = 0
        due_at = now + _RETRY_INTERVAL
    elif current.state == "scheduled" and current.due_at is not None:
        # An extra early look doesn't extend an existing interval.
        due_at = current.due_at
    else:
        streak = min(streak + 1, len(_LEARNED_INTERVALS))
        due_at = now + timedelta(days=_LEARNED_INTERVALS[streak - 1])

    values = {
        "content_hash": card.content_hash,
        "version": current.version + 1,
        "success_streak": streak,
        "due_at": due_at,
        "last_rating": command.rating,
        "last_request_id": command.request_id,
    }
    statement = (
        pg_insert(reviews)
        .values(learner_id=owner, card_id=card.card_id, **values)
        .on_conflict_do_update(index_elements=["learner_id", "card_id"], set_=values)
        .returning(reviews)
    )
    return card.schedule((await connection.execute(statement)).mappings().one(), now)
