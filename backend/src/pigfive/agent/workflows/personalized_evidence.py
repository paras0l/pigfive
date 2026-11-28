"""Locate complete sentences without changing the source text."""

import re

_SENTENCE_END = re.compile(r"""[.!?]+["”\u2019')\]]*(?=\s|$)""")
_PERIOD_ABBREVIATION = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|No|Fig|vs)\.$|\b[A-Z]\.$|"
    r"\b(?:[A-Za-z]\.){2,}$"
)
_QUOTED_TEXT = re.compile(r"""["“”\u2018]|(?<!\w)'[^']+'""")


def has_quoted_text(sentence: str) -> bool:
    return bool(_QUOTED_TEXT.search(sentence))


def complete_sentence_spans(paragraph: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for boundary in _SENTENCE_END.finditer(paragraph):
        end = boundary.end()
        sentence = paragraph[start:end].lstrip()
        if sentence.count('"') % 2 or sentence.count("“") != sentence.count("”"):
            continue
        if _PERIOD_ABBREVIATION.search(sentence) and paragraph[end:].strip():
            continue
        spans.append((end - len(sentence), end))
        start = end
    return spans
