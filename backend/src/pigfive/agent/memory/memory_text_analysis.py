"""Deterministic bilingual analyzer shared by factual indexing and queries."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

ANALYZER_VERSION = "bilingual-lexical-v2"
READABLE_ANALYZER_VERSIONS = ("bilingual-lexical-v1", ANALYZER_VERSION)

_ENGLISH_TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?")
_CHINESE_SEQUENCE = re.compile(r"[\u3400-\u9fff]+")
_DOMAIN_TERMS = (
    "主句",
    "从句",
    "让步",
    "转折",
    "论点",
    "证据",
    "条件",
    "时态",
    "语法",
    "词汇",
    "搭配",
    "阅读",
    "写作",
)
_ALIASES = {
    "让步": "concession",
    "concessive": "concession",
    "although": "concession",
    "though": "concession",
    "主旨": "论点",
    "观点": "论点",
    "依据": "证据",
}


@dataclass(frozen=True, slots=True)
class AnalyzedText:
    version: str
    normalized: str
    tokens: tuple[str, ...]

    @property
    def search_text(self) -> str:
        return " ".join(self.tokens)


def curriculum_token(construction_id: str) -> str:
    return "course" + re.sub(r"[^a-z0-9]", "", construction_id.casefold())


def analyze_memory_text(value: str, *, construction_id: str | None = None) -> AnalyzedText:
    normalized = _normalize(value)
    tokens: list[str] = []
    english = _ENGLISH_TOKEN.findall(normalized)
    tokens.extend(english)
    tokens.extend(_english_composites(english))
    for sequence in _CHINESE_SEQUENCE.findall(normalized):
        tokens.extend(_chinese_tokens(sequence))
    expanded = [*_ordered_unique(tokens)]
    for token in tuple(expanded):
        alias = _ALIASES.get(token)
        if alias is not None:
            expanded.append(alias)
    if construction_id:
        expanded.append(curriculum_token(construction_id))
    if "concession" in expanded:
        expanded.append("让步")
    return AnalyzedText(
        version=ANALYZER_VERSION,
        normalized=normalized,
        tokens=tuple(_ordered_unique(expanded)),
    )


def lexical_overlap(query: AnalyzedText, document_tokens: tuple[str, ...]) -> float:
    """Exact-token relevance; no substring matching is permitted."""
    if not query.tokens or not document_tokens:
        return 0.0
    query_set = set(query.tokens)
    document_set = set(document_tokens)
    matched = query_set & document_set
    if not matched:
        return 0.0
    coverage = len(matched) / len(query_set)
    specificity = sum(max(1, len(token)) for token in matched) / sum(
        max(1, len(token)) for token in query_set
    )
    return round(coverage * 0.7 + specificity * 0.3, 6)


def _normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", folded).strip()


def _english_composites(tokens: list[str]) -> tuple[str, ...]:
    composites: list[str] = []
    for index, token in enumerate(tokens):
        if token == "hardly" and "when" in tokens[index + 1 : index + 8]:
            composites.append("hardly_when")
        if (
            token == "no"
            and index + 1 < len(tokens)
            and tokens[index + 1] == "sooner"
            and "than" in tokens[index + 2 : index + 10]
        ):
            composites.append("no_sooner_than")
        if token in {"although", "though", "even"}:
            composites.append("concession_clause")
    return tuple(composites)


def _chinese_tokens(sequence: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for term in _DOMAIN_TERMS:
        if term in sequence:
            tokens.append(term)
    if len(sequence) == 1:
        tokens.append(sequence)
    else:
        tokens.extend(sequence[index : index + 2] for index in range(len(sequence) - 1))
    return tuple(_ordered_unique(tokens))


def _ordered_unique(values: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        unique.append(value)
    return unique


__all__ = [
    "ANALYZER_VERSION",
    "AnalyzedText",
    "analyze_memory_text",
    "lexical_overlap",
]
