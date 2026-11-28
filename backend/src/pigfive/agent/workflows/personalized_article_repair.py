"""Limit a duplicate-concession repair to one verified source sentence."""

import re
from dataclasses import dataclass

from pigfive.agent.workflows.personalized_evidence import (
    complete_sentence_spans,
    has_quoted_text,
)
from pigfive.agent.workflows.personalized_model_outputs import PersonalizedReadingOutput
from pigfive.materials.content_quality import LearningObjectiveBundle

_ALTHOUGH = re.compile(r"\balthough\b", re.IGNORECASE)
_INITIAL_CONCESSION = re.compile(r"^although\s+[^,]+,\s+\w", re.IGNORECASE)
_PREFERRED_PARAGRAPH_INDEX = 1


@dataclass(frozen=True)
class DuplicateConcessionRepair:
    paragraph_index: int
    start: int
    end: int
    sentence: str


def duplicate_concession_repair(
    paragraphs: list[str],
    objective: LearningObjectiveBundle,
) -> DuplicateConcessionRepair | None:
    if tuple(target.construction_id for target in objective.target_grammar_structures) != (
        "clause.adverbial.concession.although.v1",
    ):
        return None
    occurrences = [
        (index, match.start())
        for index, paragraph in enumerate(paragraphs)
        for match in _ALTHOUGH.finditer(paragraph)
    ]
    if len(occurrences) != 2:
        return None

    sentences: list[DuplicateConcessionRepair] = []
    for index, offset in occurrences:
        paragraph = paragraphs[index]
        for start, end in complete_sentence_spans(paragraph):
            sentence = paragraph[start:end]
            if (
                start == offset
                and _INITIAL_CONCESSION.match(sentence)
                and not has_quoted_text(sentence)
            ):
                sentences.append(DuplicateConcessionRepair(index, start, end, sentence))
    if len(sentences) != 2:
        return None
    # Keep the first natural target in the preferred paragraph, if present.
    first, second = sentences
    if (
        first.paragraph_index != _PREFERRED_PARAGRAPH_INDEX
        and second.paragraph_index == _PREFERRED_PARAGRAPH_INDEX
    ):
        return first
    return second


def apply_concession_repair(
    output: PersonalizedReadingOutput,
    repair: DuplicateConcessionRepair,
    replacement: str,
) -> PersonalizedReadingOutput:
    replacement = replacement.strip()
    spans = complete_sentence_spans(replacement)
    if (
        not 1 <= len(spans) <= 2
        or spans[-1][1] != len(replacement)
        or "\n" in replacement
        or "\r" in replacement
    ):
        raise ValueError("personalized_article_sentence_repair_invalid")

    paragraphs = list(output.paragraphs)
    paragraph = paragraphs[repair.paragraph_index]
    if paragraph[repair.start : repair.end] != repair.sentence:
        raise ValueError("personalized_article_sentence_repair_source_mismatch")
    paragraphs[repair.paragraph_index] = (
        paragraph[: repair.start] + replacement + paragraph[repair.end :]
    )
    return output.model_copy(update={"paragraphs": paragraphs})
