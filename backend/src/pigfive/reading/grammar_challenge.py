from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from unicodedata import normalize

from pigfive.reading.grammar_ontology import (
    GrammarFacet,
    load_grammar_catalog,
)


class GrammarTaskKind(StrEnum):
    CORRECT_FORM = "correct_form"
    IDENTIFY_SPAN = "identify_span"
    RELATION_CHOICE = "relation_choice"
    RECONSTRUCT = "reconstruct"


def grammar_task_supported_facets(task_kind: GrammarTaskKind) -> frozenset[GrammarFacet]:
    return {
        GrammarTaskKind.CORRECT_FORM: frozenset({GrammarFacet.FORM}),
        GrammarTaskKind.IDENTIFY_SPAN: frozenset({GrammarFacet.FORM}),
        GrammarTaskKind.RELATION_CHOICE: frozenset({GrammarFacet.MEANING, GrammarFacet.USE}),
        GrammarTaskKind.RECONSTRUCT: frozenset(
            {GrammarFacet.FORM, GrammarFacet.MEANING, GrammarFacet.USE}
        ),
    }[GrammarTaskKind(task_kind)]


@dataclass(frozen=True)
class GrammarChallengeOption:
    option_id: str
    text: str


@dataclass(frozen=True)
class GrammarChallenge:
    challenge_id: str
    paragraph_id: str
    correct_text: str
    incorrect_text: str
    construction_id: str
    construction_version: int
    tested_facet: GrammarFacet
    error_type: str
    hint: str
    task_kind: GrammarTaskKind = GrammarTaskKind.CORRECT_FORM
    prompt: str = "Find the grammar error and enter the correct replacement."
    options: tuple[GrammarChallengeOption, ...] = ()
    expected_answer: str | None = None
    selection_reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "tested_facet", GrammarFacet(self.tested_facet))
        object.__setattr__(self, "task_kind", GrammarTaskKind(self.task_kind))
        if self.tested_facet not in grammar_task_supported_facets(self.task_kind):
            raise ValueError("grammar_challenge_task_facet_incompatible")
        construction = load_grammar_catalog().by_id(self.construction_id)
        if construction.version != self.construction_version:
            raise ValueError("grammar_challenge_construction_version_mismatch")
        option_ids = [option.option_id for option in self.options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError("grammar_challenge_option_ids_must_be_unique")
        if self.task_kind is GrammarTaskKind.CORRECT_FORM:
            if len(self.correct_text) != len(self.incorrect_text):
                raise ValueError("grammar_challenge_replacement_length_mismatch")
        elif self.incorrect_text != self.correct_text:
            raise ValueError("non_correction_grammar_task_must_preserve_article")
        if self.task_kind is GrammarTaskKind.RELATION_CHOICE:
            if len(self.options) < 2:
                raise ValueError("grammar_relation_choice_requires_options")
            if self.answer not in option_ids:
                raise ValueError("grammar_relation_choice_answer_missing")
        elif self.options:
            raise ValueError("grammar_options_only_supported_for_relation_choice")

    @property
    def answer(self) -> str:
        return self.expected_answer or self.correct_text

    @property
    def answer_text(self) -> str:
        for option in self.options:
            if option.option_id == self.answer:
                return option.text
        return self.answer


def select_grammar_challenge(
    task_id: str,
    content_version_id: str,
    candidates: tuple[GrammarChallenge, ...],
) -> GrammarChallenge:
    if not candidates:
        raise ValueError("grammar_challenge_candidates_missing")
    digest = sha256(f"{task_id}:{content_version_id}".encode()).digest()
    return candidates[int.from_bytes(digest[:8], "big") % len(candidates)]


def project_grammar_error(paragraph: str, challenge: GrammarChallenge) -> str:
    if challenge.task_kind is not GrammarTaskKind.CORRECT_FORM:
        return paragraph
    if len(challenge.correct_text) != len(challenge.incorrect_text):
        raise ValueError("grammar_challenge_replacement_length_mismatch")
    if paragraph.count(challenge.correct_text) != 1:
        raise ValueError("grammar_challenge_correct_text_not_unique")
    return paragraph.replace(challenge.correct_text, challenge.incorrect_text, 1)


def is_correct_grammar_correction(correction: str, challenge: GrammarChallenge) -> bool:
    return _normalized(correction) == _normalized(challenge.answer)


def _normalized(value: str) -> str:
    return " ".join(normalize("NFKC", value).strip().split())
