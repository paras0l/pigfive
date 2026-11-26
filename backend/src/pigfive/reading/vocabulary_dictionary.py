"""NETEM dictionary lookup and learner-specific explanation-view counts."""

# ruff: noqa: RUF001

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables

_DEFAULT_INDEX_PATH = Path(__file__).with_name("data") / "netem-vocabulary-v1.json"
_HEADWORD_PATTERN = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")


@dataclass(frozen=True, slots=True)
class _ContextualFamiliarSenseRule:
    selected_forms: tuple[str, ...]
    context_pattern: re.Pattern[str]
    explanation: str


# These are reviewed, deliberately narrow sense rules backed by the frozen entry notes.
# A dictionary hit alone is not enough: the paragraph must also contain the disambiguating
# construction.  Keep this list small until another sense has equivalent evidence.
_CONTEXTUAL_FAMILIAR_SENSE_RULES: dict[str, tuple[_ContextualFamiliarSenseRule, ...]] = {
    "rule": (
        _ContextualFamiliarSenseRule(
            selected_forms=("rule", "rules"),
            context_pattern=re.compile(
                r"\b(?:remembered|learned)\s+rules?\b"
                r"(?=.{0,120}\b(?:reading|knowledge|skills?|learning)\b)",
                re.IGNORECASE,
            ),
            explanation=("这里不是必须遵守的规章命令, 而是能够迁移到新语境的原则或规律。"),
        ),
    ),
    "transfer": (
        _ContextualFamiliarSenseRule(
            selected_forms=("transfer", "transfers", "transferred", "transferring"),
            context_pattern=re.compile(
                r"\btransfer(?:s|red|ring)?\s+"
                r"(?:(?:that|this|the|their|his|her|our|existing|prior|previous|new)\s+){0,2}"
                r"(?:knowledge|skills?|learning)\b"
                r"(?=.{0,180}\b(?:new|different|unfamiliar)\s+"
                r"(?:context|contexts|situation|situations|setting|settings)\b)",
                re.IGNORECASE,
            ),
            explanation=("这里不是把实体搬到别处, 而是把已有知识迁移应用到新的情境中。"),
        ),
    ),
    "condition": (
        _ContextualFamiliarSenseRule(
            selected_forms=("condition", "conditions"),
            context_pattern=re.compile(
                r"\bconditions?\s+that\b.{0,120}"
                r"\b(?:ignored|overlooked|missed|must|needs?|required|applies?|holds?)\b",
                re.IGNORECASE,
            ),
            explanation=("这里不是身体状况, 而是某个解释成立时不能忽略的前提或限制条件。"),
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class VocabularyDictionaryEntry:
    sequence: int
    headword: str
    note: str
    dictionary_version: str
    provider_ref: str
    familiar_sense_rules: tuple[_ContextualFamiliarSenseRule, ...] = ()

    def contextual_familiar_senses(
        self,
        selected_text: str,
        paragraph_context: str,
    ) -> tuple[tuple[str, str], ...]:
        quote = _normalize_headword(selected_text)
        folded_quote = quote.casefold()
        if not quote or quote not in paragraph_context:
            return ()
        return tuple(
            (quote, rule.explanation)
            for rule in self.familiar_sense_rules
            if folded_quote in rule.selected_forms
            and rule.context_pattern.search(paragraph_context)
        )


def _normalize_headword(selected_text: str) -> str:
    return " ".join(selected_text.split()).strip('"“”‘’()[]{}.,;:!? ')


class VocabularyDictionary:
    def __init__(self, payload: dict[str, Any]) -> None:
        version = payload.get("version")
        entries = payload.get("entries")
        if not isinstance(version, str) or not version:
            raise ValueError("vocabulary_dictionary_version_missing")
        if not isinstance(entries, list) or len(entries) != 5530:
            raise ValueError("vocabulary_dictionary_must_contain_5530_entries")

        exact: dict[str, VocabularyDictionaryEntry] = {}
        folded: dict[str, list[VocabularyDictionaryEntry]] = {}
        contextual_aliases: dict[str, VocabularyDictionaryEntry] = {}
        for value in entries:
            if not isinstance(value, dict):
                raise ValueError("vocabulary_dictionary_entry_invalid")
            sequence = value.get("sequence")
            headword = value.get("headword")
            note = value.get("note")
            if (
                not isinstance(sequence, int)
                or not isinstance(headword, str)
                or not headword
                or not isinstance(note, str)
                or not 8 <= len(note) <= 800
            ):
                raise ValueError("vocabulary_dictionary_entry_invalid")
            entry = VocabularyDictionaryEntry(
                sequence=sequence,
                headword=headword,
                note=note.replace("核心义与考研用法：", "核心义与用法：").replace(
                    "应试提示：", "用法提示："
                ),
                dictionary_version=version,
                provider_ref=f"{version}:{sequence}",
                familiar_sense_rules=_CONTEXTUAL_FAMILIAR_SENSE_RULES.get(headword, ()),
            )
            if headword in exact:
                raise ValueError("vocabulary_dictionary_duplicate_headword")
            exact[headword] = entry
            folded.setdefault(headword.casefold(), []).append(entry)
            for rule in entry.familiar_sense_rules:
                for alias in rule.selected_forms:
                    existing_alias = contextual_aliases.get(alias)
                    if existing_alias is not None and existing_alias != entry:
                        raise ValueError("vocabulary_dictionary_ambiguous_contextual_alias")
                    contextual_aliases[alias] = entry
        if sorted(entry.sequence for entry in exact.values()) != list(range(1, 5531)):
            raise ValueError("vocabulary_dictionary_sequence_invalid")
        self._exact = exact
        self._folded = folded
        self._contextual_aliases = contextual_aliases

    def lookup(self, selected_text: str) -> VocabularyDictionaryEntry | None:
        normalized = _normalize_headword(selected_text)
        if _HEADWORD_PATTERN.fullmatch(normalized) is None:
            return None
        exact = self._exact.get(normalized)
        if exact is not None:
            return exact
        candidates = self._folded.get(normalized.casefold(), [])
        if len(candidates) == 1:
            return candidates[0]
        return self._contextual_aliases.get(normalized.casefold())


@lru_cache(maxsize=1)
def netem_vocabulary_dictionary() -> VocabularyDictionary:
    payload = json.loads(_DEFAULT_INDEX_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("vocabulary_dictionary_payload_invalid")
    return VocabularyDictionary(payload)


async def record_vocabulary_learning(
    connection: AsyncConnection,
    *,
    learner_id: str,
    entry: VocabularyDictionaryEntry,
    increment: bool,
) -> int:
    """Record one distinct explanation view, or refresh a replay's current count."""

    now = datetime.now(UTC)
    values = {
        "learner_id": learner_id,
        "dictionary_version": entry.dictionary_version,
        "word_sequence": entry.sequence,
        "headword": entry.headword,
        "learning_count": 1,
        "first_learned_at": now,
        "last_learned_at": now,
        "updated_at": now,
    }
    statement = pg_insert(tables.learner_vocabulary_states).values(**values)
    if increment:
        count = await connection.scalar(
            statement.on_conflict_do_update(
                index_elements=["learner_id", "dictionary_version", "word_sequence"],
                set_={
                    "headword": entry.headword,
                    "learning_count": tables.learner_vocabulary_states.c.learning_count + 1,
                    "last_learned_at": now,
                    "updated_at": now,
                },
            ).returning(tables.learner_vocabulary_states.c.learning_count)
        )
    else:
        await connection.execute(
            statement.on_conflict_do_nothing(
                index_elements=["learner_id", "dictionary_version", "word_sequence"]
            )
        )
        count = await connection.scalar(
            sa.select(tables.learner_vocabulary_states.c.learning_count).where(
                tables.learner_vocabulary_states.c.learner_id == learner_id,
                tables.learner_vocabulary_states.c.dictionary_version == entry.dictionary_version,
                tables.learner_vocabulary_states.c.word_sequence == entry.sequence,
            )
        )
    if not isinstance(count, int) or count < 1:
        raise RuntimeError("vocabulary_learning_count_missing")
    return count
