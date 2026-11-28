# ruff: noqa: RUF001
"""Deterministic quality gate for model-authored sentence component maps."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import Protocol


class SentenceComponentCandidate(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...

    @property
    def text_quote(self) -> str: ...

    @property
    def explanation(self) -> str: ...


ComponentTuple = tuple[str, int, int, str, str]


class ComponentMapStatus(StrEnum):
    NOT_REQUESTED = "not_requested"
    COMPLETE = "complete"
    OMITTED = "omitted"


@dataclass(frozen=True, slots=True)
class ClauseWindow:
    index: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ConnectorExpectation:
    text: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class SentenceComponentAssessment:
    status: ComponentMapStatus
    components: tuple[ComponentTuple, ...]
    reason_codes: tuple[str, ...]

    @property
    def should_repair(self) -> bool:
        return self.status is ComponentMapStatus.OMITTED

    def repair_instruction(self) -> str:
        reasons = ", ".join(self.reason_codes) or "component_map_incomplete"
        return (
            "上一个 JSON 的 sentence_components 未通过完整性校验"
            f"（{reasons}）。请保留其他正确字段，重新生成完整且互不重叠的句子成分数组："
            "每个清晰分句都必须至少包含 subject 和 predicate；and/but/or/yet/so 以及 "
            "if/because/although/though/unless/whereas 等显式分句连接词必须标为 connector；"
            "start/end 必须是 selected_text 的精确字符偏移，text_quote 必须逐字匹配。"
            "完整重发一个符合既定 Schema 的 JSON 对象；不要解释，不要 Markdown。"
        )


_CONNECTOR_PATTERN = re.compile(
    r"\b(?:and|but|or|yet|so|if|because|although|though|unless|whereas)\b",
    re.IGNORECASE,
)
_COORDINATING_CONNECTORS = frozenset({"and", "but", "or", "yet", "so"})
_INTRODUCTORY_MARKERS = frozenset(
    {
        "as a result",
        "for example",
        "however",
        "in addition",
        "in fact",
        "in practice",
        "instead",
        "moreover",
        "nevertheless",
        "of course",
        "otherwise",
        "therefore",
    }
)
_EXPLICIT_SUBJECT_START = re.compile(
    r"(?:then\s+)?(?:i|you|he|she|it|we|they|there)\b", re.IGNORECASE
)
_TRIMMABLE = " \t\r\n,;:.!?—–-()[]{}\"'“”‘’"


def requires_complete_component_map(
    *,
    analysis_mode: str,
    selection_scope: str,
    focus: str,
    translation_issue_kinds: tuple[str, ...] = (),
    raw_component_count: int = 0,
) -> bool:
    """Decide whether a response is promising a learner-visible structure map."""

    if analysis_mode != "intensive_reading" or selection_scope != "sentence_or_paragraph":
        return False
    return (
        focus == "syntax"
        or bool({"structure", "scope", "logic"} & set(translation_issue_kinds))
        or raw_component_count > 0
    )


def assess_sentence_component_map(
    selected_text: str,
    candidates: Sequence[SentenceComponentCandidate],
    *,
    require_complete: bool,
) -> SentenceComponentAssessment:
    """Return all-or-nothing component evidence suitable for learner display."""

    if not candidates:
        if require_complete:
            return _omitted("component_map_missing")
        return SentenceComponentAssessment(ComponentMapStatus.NOT_REQUESTED, (), ())

    normalized: list[ComponentTuple] = []
    reasons: list[str] = []
    for item in candidates:
        if item.start < 0 or item.end <= item.start or item.end > len(selected_text):
            reasons.append("component_span_out_of_bounds")
            continue
        if selected_text[item.start : item.end] != item.text_quote:
            reasons.append("component_quote_offset_mismatch")
            continue
        normalized.append((item.role, item.start, item.end, item.text_quote, item.explanation))

    normalized.sort(key=lambda item: (item[1], item[2], item[0]))
    if len(normalized) != len(candidates):
        return _omitted(*reasons)
    if any(right[1] < left[2] for left, right in pairwise(normalized)):
        return _omitted("component_spans_overlap")

    clauses, connectors = component_map_requirements(selected_text, candidates=candidates)
    for connector in connectors:
        if not any(
            role == "connector" and start == connector.start and end == connector.end
            for role, start, end, _quote, _explanation in normalized
        ):
            reasons.append(f"connector_missing:{connector.text.lower()}@{connector.start}")

    for clause in clauses:
        clause_roles = {
            role
            for role, start, end, _quote, _explanation in normalized
            if start >= clause.start and end <= clause.end
        }
        if "subject" not in clause_roles:
            reasons.append(f"clause_subject_missing:{clause.index}")
        if "predicate" not in clause_roles:
            reasons.append(f"clause_predicate_missing:{clause.index}")

    if reasons:
        return _omitted(*reasons)
    return SentenceComponentAssessment(
        ComponentMapStatus.COMPLETE,
        tuple(normalized),
        (),
    )


def component_map_requirements(
    selected_text: str,
    *,
    candidates: Sequence[SentenceComponentCandidate] = (),
) -> tuple[tuple[ClauseWindow, ...], tuple[ConnectorExpectation, ...]]:
    """Return source windows and connector anchors required by the map validator."""
    connectors = tuple(
        connector
        for connector in _expected_connectors(selected_text)
        if not _inside_coordinated_phrase(selected_text, connector, candidates)
    )
    return _clause_windows(selected_text, connectors), connectors


def infer_missing_clause_connectors(
    selected_text: str,
    candidates: Sequence[SentenceComponentCandidate],
) -> tuple[ConnectorExpectation, ...]:
    """Recover exact connector anchors already supported by adjacent model evidence."""
    clauses, connectors = component_map_requirements(selected_text, candidates=candidates)
    complete_windows = [
        clause
        for clause in clauses
        if {"subject", "predicate"}
        <= {
            item.role
            for item in candidates
            if clause.start <= item.start < item.end <= clause.end
            and selected_text[item.start : item.end] == item.text_quote
        }
    ]
    result: list[ConnectorExpectation] = []
    for connector in connectors:
        if any(item.start < connector.end and connector.start < item.end for item in candidates):
            continue
        left = next((clause for clause in reversed(clauses) if clause.end <= connector.start), None)
        right = next((clause for clause in clauses if clause.start >= connector.end), None)
        if right in complete_windows and (
            left in complete_windows or _is_initial_subordinator(selected_text, connector)
        ):
            result.append(connector)
    return tuple(result)


def _inside_coordinated_phrase(
    selected_text: str,
    connector: ConnectorExpectation,
    candidates: Sequence[SentenceComponentCandidate],
) -> bool:
    if connector.text.lower() not in {"and", "or"}:
        return False
    for item in candidates:
        if (
            item.role in {"subject", "object", "predicative"}
            and 0 <= item.start < connector.start < connector.end < item.end <= len(selected_text)
            and selected_text[item.start : item.end] == item.text_quote
            and selected_text[item.start : connector.start].count(",") >= 2
        ):
            return True
    return False


def _expected_connectors(selected_text: str) -> tuple[ConnectorExpectation, ...]:
    expectations: list[ConnectorExpectation] = []
    matches = tuple(_CONNECTOR_PATTERN.finditer(selected_text))
    for index, match in enumerate(matches):
        token = match.group(0)
        next_boundary = (
            matches[index + 1].start() if index + 1 < len(matches) else len(selected_text)
        )
        right_context = selected_text[match.end() : next_boundary]
        if token.lower() in _COORDINATING_CONNECTORS:
            prefix = selected_text[: match.start()].rstrip()
            if (
                not prefix
                or prefix[-1] not in ",;"
                or not _looks_like_explicit_clause(right_context, minimum_words=3)
            ):
                continue
        elif not _looks_like_explicit_clause(right_context, minimum_words=2):
            continue
        expectations.append(ConnectorExpectation(token, match.start(), match.end()))
    return tuple(expectations)


def _looks_like_explicit_clause(text: str, *, minimum_words: int) -> bool:
    before_terminal_punctuation = re.split(r"[.;!?]", text, maxsplit=1)[0]
    words = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", before_terminal_punctuation)
    return len(words) >= minimum_words


def _clause_windows(
    selected_text: str,
    connectors: tuple[ConnectorExpectation, ...],
) -> tuple[ClauseWindow, ...]:
    boundaries = [0, *(connector.end for connector in connectors)]
    ends = [*(connector.start for connector in connectors), len(selected_text)]
    windows: list[ClauseWindow] = []
    for index, (raw_start, raw_end) in enumerate(zip(boundaries, ends, strict=True)):
        start, end = _trim_window(selected_text, raw_start, raw_end)
        if start >= end:
            continue
        if index == 0 and connectors and _is_initial_subordinator(selected_text, connectors[0]):
            continue
        if index == 1 and _is_initial_subordinator(selected_text, connectors[0]):
            comma = _initial_subordinate_clause_boundary(selected_text, start, end)
            if comma is not None:
                _, subordinate_end = _trim_window(selected_text, start, comma)
                windows.append(ClauseWindow(len(windows), start, subordinate_end))
                start, _ = _trim_window(selected_text, comma + 1, end)
        windows.append(ClauseWindow(len(windows), start, end))
    return tuple(windows)


def _is_initial_subordinator(selected_text: str, connector: ConnectorExpectation) -> bool:
    if connector.text.lower() in _COORDINATING_CONNECTORS:
        return False
    prefix = selected_text[: connector.start].strip()
    return not prefix or (
        prefix.endswith(",") and prefix[:-1].strip().lower() in _INTRODUCTORY_MARKERS
    )


def _initial_subordinate_clause_boundary(text: str, start: int, end: int) -> int | None:
    if text.count(",", start, end) != 1:
        return None
    comma = text.index(",", start, end)
    left, right = text[start:comma], text[comma + 1 : end].strip()
    if (
        _EXPLICIT_SUBJECT_START.match(right)
        and _looks_like_explicit_clause(left, minimum_words=2)
        and _looks_like_explicit_clause(right, minimum_words=2)
    ):
        return comma
    return None


def _trim_window(selected_text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and selected_text[start] in _TRIMMABLE:
        start += 1
    while end > start and selected_text[end - 1] in _TRIMMABLE:
        end -= 1
    return start, end


def _omitted(*reason_codes: str) -> SentenceComponentAssessment:
    return SentenceComponentAssessment(
        ComponentMapStatus.OMITTED,
        (),
        tuple(dict.fromkeys(reason_codes or ("component_map_incomplete",))),
    )
