"""Build sentence notes and their Markmap outline from the same reading evidence."""

from __future__ import annotations

import re
from string import punctuation
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from pigfive.agent.runtime.model import AnnotationAnalysisResult, SentenceOutlineEntry
    from pigfive.reading.schemas import AnnotationAnalysisView


class SentenceNoteBranch(BaseModel):
    label: str
    text_quote: str | None = None
    explanation: str
    children: list[SentenceNoteBranch] = Field(default_factory=list)


class SentenceNotesView(BaseModel):
    original: str
    reference_translation: str | None
    structure: list[SentenceNoteBranch]
    grammar_points: list[SentenceNoteBranch] = Field(default_factory=list)


class SentenceMindMapView(BaseModel):
    notes: SentenceNotesView
    tool: str
    status: Literal["ready", "failed", "disabled"]
    html: str | None = None
    elapsed_ms: int | None = None
    reason: str | None = None


SENTENCE_ROLE_LABELS = {
    "subject": "主语",
    "predicate": "谓语",
    "object": "宾语",
    "predicative": "表语",
    "attributive": "定语",
    "adverbial": "状语",
    "complement": "补语",
    "appositive": "同位语",
    "connector": "连接词",
}
_MARKDOWN_ESCAPES = str.maketrans({character: f"\\{character}" for character in punctuation})
_FOLD = "<!-- markmap: fold -->"


def build_sentence_notes(
    original: str, result: AnnotationAnalysisResult
) -> SentenceNotesView | None:
    if result.selection_scope != "sentence_or_paragraph":
        return None
    structure = _nested_structure(original, result.sentence_outline)
    if not structure and not result.used_fallback:
        structure = [
            SentenceNoteBranch(
                label=SENTENCE_ROLE_LABELS[role], text_quote=quote, explanation=explanation
            )
            for role, _, _, quote, explanation in result.sentence_components
        ]
    if not structure:
        return None
    return SentenceNotesView(
        original=original,
        reference_translation=result.translation,
        structure=structure,
        grammar_points=[
            SentenceNoteBranch(label=quote, explanation=explanation)
            for quote, explanation in result.grammar_points
        ],
    )


def restore_sentence_notes(
    original: str, analysis: AnnotationAnalysisView
) -> SentenceNotesView | None:
    if analysis.component_map_status != "complete":
        return None
    structure = [
        SentenceNoteBranch(
            label=SENTENCE_ROLE_LABELS[component.role],
            text_quote=component.text_quote,
            explanation=component.explanation,
        )
        for component in analysis.sentence_components
        if 0 <= component.start < component.end <= len(original)
        and original[component.start : component.end] == component.text_quote
    ]
    if not structure:
        return None
    return SentenceNotesView(
        original=original,
        reference_translation=analysis.translation,
        structure=structure,
        grammar_points=[
            SentenceNoteBranch(label=point.text_quote, explanation=point.explanation)
            for point in analysis.grammar_points
            if point.text_quote in original
        ],
    )


def _nested_structure(
    original: str, entries: tuple[SentenceOutlineEntry, ...]
) -> list[SentenceNoteBranch]:
    spans: dict[tuple[int, int], SentenceOutlineEntry] = {}
    for entry in entries:
        head = _unique_quote_span(original, entry.text_quote)
        if head is None:
            continue
        end = head[1]
        if entry.end_quote is not None:
            tail = _unique_quote_span(original, entry.end_quote)
            if tail is None or tail[0] < head[0] or tail[1] < end:
                continue
            end = tail[1]
        spans.setdefault((head[0], end), entry)

    roots: list[SentenceNoteBranch] = []
    ancestors: list[tuple[int, SentenceNoteBranch]] = []
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        entry = spans[start, end]
        branch = SentenceNoteBranch(
            label=entry.label, text_quote=original[start:end], explanation=entry.explanation
        )
        while ancestors and end > ancestors[-1][0]:
            ancestors.pop()
        siblings = ancestors[-1][1].children if ancestors else roots
        siblings.append(branch)
        ancestors.append((end, branch))
    return roots


def _unique_quote_span(original: str, quote: str) -> tuple[int, int] | None:
    left = r"(?<!\w)" if quote[0].isalnum() else ""
    right = r"(?!\w)" if quote[-1].isalnum() else ""
    matches = list(re.finditer(f"{left}{re.escape(quote)}{right}", original))
    return matches[0].span() if len(matches) == 1 else None


def sentence_notes_markdown(notes: SentenceNotesView) -> str:
    lines = [
        "---",
        "markmap:",
        "  maxWidth: 280",
        "---",
        "# 句子知识笔记",
        "",
        f"## 原句 {_FOLD}",
        f"- {_plain_markdown(notes.original)}",
    ]
    if notes.reference_translation:
        translation = _plain_markdown(notes.reference_translation)
        lines.extend(("", f"## 参考译文 {_FOLD}", f"- {translation}"))
    lines.extend(("", *sentence_structure_markdown(notes, fold=_FOLD)))
    return "\n".join(lines) + "\n"


def sentence_structure_markdown(notes: SentenceNotesView, *, fold: str = "") -> list[str]:
    lines = ["## 结构拆解"]
    _append_branches(lines, notes.structure, fold=fold)
    if notes.grammar_points:
        lines.extend(("", "## 语法难点"))
        _append_branches(lines, notes.grammar_points, fold=fold)
    return lines


def _append_branches(
    lines: list[str], branches: list[SentenceNoteBranch], *, fold: str, indent: str = ""
) -> None:
    for branch in branches:
        label = f"{indent}- {_plain_markdown(branch.label)}"
        lines.append(f"{label} {fold}" if fold else label)
        if branch.text_quote:
            lines.append(f"{indent}  - {_plain_markdown(branch.text_quote)}")
        lines.append(f"{indent}  - {_plain_markdown(branch.explanation)}")
        _append_branches(lines, branch.children, fold=fold, indent=indent + "  ")


def _plain_markdown(text: str) -> str:
    return " ".join(text.split()).translate(_MARKDOWN_ESCAPES)
