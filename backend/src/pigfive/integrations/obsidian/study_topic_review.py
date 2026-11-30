"""Build readable review entries from the current, authorized note excerpts."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.workflows.personalized_evidence import complete_sentence_spans
from pigfive.materials.personalized_reading_content import (
    is_personalized_content,
    parent_material_id,
)
from pigfive.materials.personalized_reading_content import learner_item as personalized_item
from pigfive.persistence import tables
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.word_analysis import analyze_word

if TYPE_CHECKING:
    from pigfive.integrations.obsidian.study_topics import TopicSource

_ANNOTATION_TITLE = re.compile(r"^生词\s*/\s*短语\s*[:\uFF1A]\s*(.+)$")
_ENGLISH_TERM = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*(?:\s+[A-Za-z][A-Za-z'\u2019-]*){0,5}")
_PACK_WORD = re.compile(r"^\*\*(.+?)\*\*\s*·\s*(.+)$")
_GUIDANCE_HEADINGS = {"学习提示", "卡点诊断", "下次自查"}
_GUIDANCE_PREFIXES = ("拆解：", "卡点诊断：", "下一步自查：")  # noqa: RUF001
_QUOTE_HEADINGS = {"原文证据", "最初语境", "例句", "我的例句"}
_QUESTION_HEADINGS = {"复习问题", "自测问题", "原题", "题目"}
_RECORD_LABELS = {
    "我的解释": "我的记录",
    "我的理解": "我的记录",
    "我的学习记录": "我的记录",
    "核心含义": "笔记释义",
    "可迁移规则": "用法规则",
    "搭配": "搭配",
    "阅读订正": "订正记录",
    "订正": "订正记录",
    "参考答案": "参考答案",
    "答案": "笔记答案",
    "例句": "例句",
    "我的例句": "例句",
}

ReviewRating = Literal["again", "remembered"]


class ReviewSchedule(BaseModel):
    card_id: str
    content_hash: str
    version: int
    state: Literal["new", "due", "scheduled"]
    due_at: datetime | None = None
    last_rating: ReviewRating | None = None


class ReviewRecord(BaseModel):
    label: str
    text: str


class ReviewExample(BaseModel):
    question: str | None = None
    quote: str | None = None
    selection_start: int | None = None
    selection_end: int | None = None
    material_title: str | None = None
    sense_reference: str | None = None
    records: list[ReviewRecord] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)
    review: ReviewSchedule | None = None


class ReviewItem(BaseModel):
    key: str
    title: str
    kind: Literal["word", "note"]
    examples: list[ReviewExample] = Field(default_factory=list)


@dataclass(frozen=True)
class AnnotationContext:
    selection: str
    quote: str
    start: int
    end: int
    material_title: str | None
    sense_reference: str | None


def is_review_excerpt(source_type: str | None, heading: str, text: str) -> bool:
    if source_type not in {"annotation", "intervention"}:
        return True
    return heading.partition(" · H")[0] not in _GUIDANCE_HEADINGS and (
        heading in _RECORD_LABELS or not text.startswith(_GUIDANCE_PREFIXES)
    )


async def load_annotation_contexts(
    connection: AsyncConnection, owner: str, asset_ids: set[str]
) -> dict[str, AnnotationContext]:
    if not asset_ids:
        return {}
    a, n, t, w = (
        tables.learning_asset_index,
        tables.task_annotations,
        tables.learning_tasks,
        tables.workflow_runs,
    )
    assignments = tables.task_material_assignments
    rows = (
        (
            await connection.execute(
                sa.select(
                    a.c.asset_id,
                    n.c.content_version_id,
                    n.c.paragraph_id,
                    n.c.span_start,
                    n.c.span_end,
                    n.c.text_quote,
                    a.c.asset_kind,
                )
                .select_from(
                    a.join(
                        n,
                        sa.and_(
                            n.c.annotation_id == a.c.source_annotation_id,
                            n.c.task_id == a.c.source_task_id,
                        ),
                    )
                    .join(t, t.c.task_id == n.c.task_id)
                    .join(w, w.c.workflow_run_id == t.c.workflow_run_id)
                )
                .where(
                    a.c.learner_id == owner,
                    w.c.learner_id == owner,
                    a.c.asset_id.in_(asset_ids),
                    sa.exists().where(
                        assignments.c.task_id == n.c.task_id,
                        assignments.c.content_version_id == n.c.content_version_id,
                        assignments.c.eligible_when_assigned,
                    ),
                )
            )
        )
        .mappings()
        .all()
    )
    material_ids = {
        parent_material_id(row["content_version_id"])
        for row in rows
        if is_personalized_content(row["content_version_id"])
    }
    materials = tables.personalized_training_materials
    owned_materials = {}
    if material_ids:
        owned_materials = {
            row["material_id"]: row
            for row in (
                await connection.execute(
                    sa.select(materials).where(
                        materials.c.learner_id == owner,
                        materials.c.material_id.in_(material_ids),
                    )
                )
            ).mappings()
        }
    catalog = LocalContentCatalog()
    items: dict[str, dict[str, Any] | None] = {}
    contexts = {}
    for row in rows:
        version = row["content_version_id"]
        if version not in items:
            try:
                if is_personalized_content(version):
                    material = owned_materials.get(parent_material_id(version))
                    items[version] = personalized_item(material) if material is not None else None
                else:
                    items[version] = catalog.learner_item(version)
            except DomainError:
                items[version] = None
        item = items[version]
        if item is None:
            continue
        parts = item.get("paragraphs")
        if not isinstance(parts, list):
            continue
        paragraph = next(
            (
                part.get("text")
                for part in parts
                if isinstance(part, dict) and part.get("paragraph_id") == row["paragraph_id"]
            ),
            None,
        )
        if not isinstance(paragraph, str):
            continue
        start, end, selection = row["span_start"], row["span_end"], row["text_quote"]
        if not 0 <= start < end <= len(paragraph) or paragraph[start:end] != selection:
            continue
        left, right = next(
            (
                (left, right)
                for left, right in complete_sentence_spans(paragraph)
                if left <= start < end <= right
            ),
            (0, len(paragraph)),
        )
        if right - left > 1_000:
            continue
        sentence = paragraph[left:right]
        word = (
            analyze_word(selection, sentence, selection_start=start - left)
            if row["asset_kind"] == "vocabulary"
            else None
        )
        contexts[row["asset_id"]] = AnnotationContext(
            selection,
            sentence,
            start - left,
            end - left,
            item.get("title"),
            word.sense.explanation if word and word.sense else None,
        )
    return contexts


def build_review_items(
    sources: list[TopicSource], contexts: dict[str, AnnotationContext]
) -> list[ReviewItem]:
    files: dict[str, list[TopicSource]] = defaultdict(list)
    for source in sources:
        files[source.source_revision_id].append(source)

    items: dict[str, ReviewItem] = {}
    for file in files.values():
        for key, title, example in _review_entries(file, contexts):
            item = items.setdefault(
                key,
                ReviewItem(
                    key=key, title=title, kind="word" if key.startswith("word:") else "note"
                ),
            )
            previous = next(
                (
                    entry
                    for entry in item.examples
                    if example.quote
                    and entry.quote == example.quote
                    and entry.selection_start == example.selection_start
                    and entry.selection_end == example.selection_end
                    and entry.material_title == example.material_title
                    and entry.question == example.question
                ),
                None,
            )
            if previous is None:
                item.examples.append(example)
                continue
            previous.records.extend(
                record for record in example.records if record not in previous.records
            )
            previous.refs.extend(ref for ref in example.refs if ref not in previous.refs)
    return sorted(items.values(), key=lambda item: item.title.casefold())


def _review_entries(
    file: list[TopicSource], contexts: dict[str, AnnotationContext]
) -> list[tuple[str, str, ReviewExample]]:
    first = file[0]
    practice_words = _practice_word_entries(file)
    if practice_words:
        return practice_words

    quote_source = next((part for part in file if part.heading in _QUOTE_HEADINGS), None)
    practice_correction = first.title.startswith("练习包订正 · ")
    question = next(
        (
            part
            for part in file
            if part.heading in _QUESTION_HEADINGS
            or (practice_correction and part.heading == "阅读订正")
        ),
        None,
    )
    context = contexts.get(first.annotation_asset_id or "")
    # An edited or clipped note must still contain the linked selection before it
    # can borrow the surrounding sentence from the original reading assignment.
    if context:
        selection = context.selection.strip()
        anchor = next(
            (
                part
                for part in file
                if part.quote == selection
                and part.heading in _QUOTE_HEADINGS | {"", "原始学习记录"}
            ),
            None,
        )
        if anchor is None:
            context = None
        else:
            quote_source = anchor

    lexical_title = _ANNOTATION_TITLE.fullmatch(first.title)
    term = (
        context.selection
        if context and lexical_title
        else lexical_title[1]
        if lexical_title
        else None
    )
    if term is None and first.asset_kind == "vocabulary" and _ENGLISH_TERM.fullmatch(first.title):
        term = first.title
    title = term or first.title.removeprefix("练习包订正 · ")
    key = f"word:{term.casefold()}" if term else f"note:{first.source_stream_id}"
    quote = context.quote if context else quote_source.quote if quote_source else None
    # A bare repeated headword is a cue. A separate context is necessary to put it in a sentence.
    if not context and term and quote and term.casefold() == quote.casefold():
        quote = None
    record_sources = [
        part
        for part in file
        if part is not quote_source
        and part is not question
        and part.heading not in {"复习安排", "阅读原文"}
        and (not practice_correction or part.heading == "阅读订正")
        and (not term or part.quote.casefold() != term.casefold())
    ]
    record_sources.sort(key=lambda part: part.heading not in _RECORD_LABELS)
    records = []
    refs = [part.ref for part in (quote_source, question) if part is not None]
    for part in record_sources:
        label = _RECORD_LABELS.get(part.heading, "笔记")
        text = part.quote
        if practice_correction and part.heading == "阅读订正":
            if text.startswith("模拟误选 "):
                label, text = "模拟误选", text.removeprefix("模拟误选 ")
            elif text.startswith("正确选项 "):
                label, text = "正确选项", text.removeprefix("正确选项 ")
        record = ReviewRecord(label=label, text=text)
        if record not in records:
            records.append(record)
            refs.append(part.ref)
        if len(records) == 6:
            break
    return [
        (
            key,
            title,
            ReviewExample(
                question=question.quote if question else None,
                quote=quote,
                selection_start=context.start if context else None,
                selection_end=context.end if context else None,
                material_title=context.material_title
                if context
                else title
                if practice_correction
                else None,
                sense_reference=context.sense_reference if context else None,
                records=records,
                refs=refs or [first.ref],
            ),
        )
    ]


def _practice_word_entries(file: list[TopicSource]) -> list[tuple[str, str, ReviewExample]]:
    if not file[0].title.startswith("练习包词汇 · "):
        return []
    material_title = file[0].title.removeprefix("练习包词汇 · ")
    entries = []
    for index, part in enumerate(file):
        if part.heading != "词义与原句" or not (match := _PACK_WORD.fullmatch(part.quote)):
            continue
        term, meaning = match.groups()
        sentence = file[index + 1] if index + 1 < len(file) else None
        anchor = (
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", sentence.quote, re.IGNORECASE)
            if sentence and sentence.heading == part.heading
            else None
        )
        entries.append(
            (
                f"word:{term.casefold()}",
                term,
                ReviewExample(
                    quote=sentence.quote if sentence and anchor else None,
                    selection_start=anchor.start() if anchor else None,
                    selection_end=anchor.end() if anchor else None,
                    material_title=material_title,
                    records=[ReviewRecord(label="练习包释义", text=meaning)],
                    refs=[part.ref, sentence.ref] if sentence and anchor else [part.ref],
                ),
            )
        )
    return entries
