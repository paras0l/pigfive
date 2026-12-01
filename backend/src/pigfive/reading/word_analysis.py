"""Combine a frozen dictionary entry with evidence at the selected word's position."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pigfive.reading.vocabulary_dictionary import (
    VocabularyDictionaryEntry,
    dictionary_word,
    netem_vocabulary_dictionary,
)

# The frozen notes use parentheses, colons or a space between a phrase and its gloss.
_COLLOCATION = re.compile(
    r"(?:^|[;；])\s*(?P<phrase>[a-zA-Z][a-zA-Z '’\-]*?)"
    r"(?:\s*[（(](?P<bracket>[^()（）]+)[)）]|\s*[:：]\s*(?P<colon>[^;；]+)"
    r"|\s+(?P<plain>[\u3400-\u9fff][^;；]*))\s*(?=[;；]|$)"
)
# A bare verb and preposition often need an object to distinguish the sense.
# "Appear before a judge" and "appear before a reader notices" share the same prefix.
_OPEN_COMPLEMENT = re.compile(
    r"(?:about|after|against|as|at|before|by|for|from|in|into|of|on|over|that|to|under|with)$",
    re.IGNORECASE,
)
_POS_TAG = r"(?:n|v[ti]?|adj|adv|prep|pron|conj|det|num|aux|art|interj)\."
_POS_SECTION = re.compile(rf"\b({_POS_TAG}(?:\s*/\s*{_POS_TAG})*)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ContextualSense:
    source: Literal["reviewed_sense", "dictionary_collocation"]
    quote: str
    meaning: str
    word_gloss: str | None = None
    part_of_speech: str | None = None

    @property
    def explanation(self) -> str:
        if self.word_gloss:
            gloss = f"在这里取“{self.word_gloss}”义（{self.part_of_speech}）。"
            if self.word_gloss == self.meaning:
                return f"{gloss}依据是原文的“{self.quote}”。"
            return f"{gloss}原文“{self.quote}”整体可译为“{self.meaning}”。"
        if self.source == "dictionary_collocation":
            return f"原文搭配“{self.quote}”在这里可译为“{self.meaning}”。"
        return f"{self.meaning} 原文依据是“{self.quote}”。"


@dataclass(frozen=True, slots=True)
class WordAnalysis:
    word: str
    start: int | None
    entry: VocabularyDictionaryEntry | None
    sense: ContextualSense | None

    @property
    def vocabulary_note(self) -> str | None:
        if self.entry is None:
            return None
        if self.sense:
            return self.sense.explanation
        return f"词典词条 {self.entry.headword}\n{self.entry.note}"


def dictionary_fields(entry: VocabularyDictionaryEntry) -> dict[str, str]:
    return dict(line.split("：", 1) for line in entry.note.splitlines() if "：" in line)


def _word_gloss(core: str, phrase_gloss: str) -> tuple[str | None, str | None]:
    """Separate a word's sense from the translation of the whole expression."""
    sections = _POS_SECTION.split(core)
    matches = set()
    for pos, senses in zip(sections[1::2], sections[2::2], strict=True):
        for part in re.split(r"[、，,；;]", senses.partition("。")[0]):
            gloss = part.strip()
            if re.fullmatch(r"[\u3400-\u9fff]{2,12}", gloss) and gloss in phrase_gloss:
                matches.add((gloss, pos))
    return matches.pop() if len(matches) == 1 else (None, None)


def _collocation_sense(
    entry: VocabularyDictionaryEntry, word: str, paragraph: str, start: int
) -> ContextualSense | None:
    fields = dictionary_fields(entry)
    collocations = fields.get("常用搭配", "")
    matches: set[ContextualSense] = set()
    for item in _COLLOCATION.finditer(collocations):
        tokens = item["phrase"].split()
        gloss = (item["bracket"] or item["colon"] or item["plain"]).strip()
        # A template or a phrase with competing translations needs further interpretation.
        if (
            len(tokens) < 2
            or (len(tokens) == 2 and _OPEN_COMPLEMENT.fullmatch(tokens[-1]))
            or {"A", "B", "sb", "sth", "doing"} & set(tokens)
            or re.search(r"[/;；]", gloss)
        ):
            continue
        for index, token in enumerate(tokens):
            if token.casefold() not in {word.casefold(), entry.headword.casefold()}:
                continue
            parts = [re.escape(part) for part in tokens]
            parts[index] = rf"(?P<word>{re.escape(word)})"
            pattern = r"(?<![\w-])" + r"\s+".join(parts) + r"(?![\w-])"
            for match in re.finditer(pattern, paragraph, re.IGNORECASE):
                if match.start("word") == start:
                    word_gloss, pos = _word_gloss(fields.get("核心义与用法", ""), gloss)
                    matches.add(
                        ContextualSense(
                            "dictionary_collocation", match.group(), gloss, word_gloss, pos
                        )
                    )
    return matches.pop() if len(matches) == 1 else None


def analyze_word(
    selected_text: str,
    paragraph: str = "",
    *,
    selection_start: int | None = None,
    require_in_context: bool = False,
) -> WordAnalysis | None:
    word = dictionary_word(selected_text)
    if word is None:
        return None
    pattern = re.compile(rf"(?<![\w-]){re.escape(word)}(?![\w-])", re.IGNORECASE)
    if selection_start is None:
        occurrences = pattern.finditer(paragraph)
        anchor = next(occurrences, None)
        if anchor is None and require_in_context:
            return None
        if next(occurrences, None) is not None:
            anchor = None
    else:
        start = selection_start + selected_text.index(word)
        anchor = pattern.match(paragraph, start) if selection_start >= 0 else None
        if anchor is None:
            return None
    if anchor:
        word = anchor.group()
    entry = netem_vocabulary_dictionary().lookup(word)
    sense = None
    if entry and anchor:
        reviewed = entry.reviewed_sense_at(word, paragraph, anchor.start())
        sense = (
            ContextualSense("reviewed_sense", *reviewed)
            if reviewed
            else _collocation_sense(entry, word, paragraph, anchor.start())
        )
    return WordAnalysis(word, anchor.start() if anchor else None, entry, sense)


# ruff: noqa: RUF001
