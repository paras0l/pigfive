"""Normalize English words and ground extraction results in the pasted text."""

import re
from collections.abc import Iterable
from unicodedata import normalize

VOCABULARY_IMPORT_SOURCE = "vocabulary_import"
MAX_VOCABULARY_IMPORT_WORDS = 100
MAX_VOCABULARY_IMPORT_TEXT = 20_000
MAX_VOCABULARY_WORD_LENGTH = 80

_PUNCTUATION = str.maketrans({"\u2019": "'", "\u02bc": "'", "\u2010": "-", "\u2011": "-"})
_WORD = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")
_WORD_IN_TEXT = re.compile(rf"(?<![A-Za-z0-9_]){_WORD.pattern}(?![A-Za-z0-9_])")
_LIST_SEPARATOR = re.compile(r"[,;\t\r\n\u3001]+")


def _normalize_text(text: str) -> str:
    return normalize("NFKC", text).translate(_PUNCTUATION)


def normalize_vocabulary_word(raw: str) -> str | None:
    word = _normalize_text(raw).strip()
    if len(word) <= MAX_VOCABULARY_WORD_LENGTH and _WORD.fullmatch(word):
        return word
    return None


def unique_vocabulary_words(words: Iterable[str]) -> list[str]:
    by_key: dict[str, str] = {}
    for word in words:
        by_key.setdefault(word.casefold(), word)
    return list(by_key.values())


def parse_vocabulary_list(text: str) -> list[str] | None:
    """Accept an explicit list. Sentence-like or annotated input goes to extraction."""
    entries = [part for part in _LIST_SEPARATOR.split(_normalize_text(text)) if part.strip()]
    words = []
    for entry in entries:
        word = normalize_vocabulary_word(entry)
        if word is None:
            return None
        words.append(word)
    return unique_vocabulary_words(words)


def vocabulary_words_in_text(text: str) -> list[str]:
    return unique_vocabulary_words(_WORD_IN_TEXT.findall(_normalize_text(text)))


def ground_vocabulary_words(pasted_words: list[str], extracted_words: list[str]) -> list[str]:
    extracted_keys = {
        word.casefold()
        for raw in extracted_words
        if (word := normalize_vocabulary_word(raw)) is not None
    }
    return [word for word in pasted_words if word.casefold() in extracted_keys]
