"""Validated output contracts for personalized reading generation."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from pigfive.materials.content_quality import ReadingQuestionTier, ReadingQuestionType
from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_ontology import (
    GrammarFacet,
    load_grammar_catalog,
    resolve_construction_id,
)

FRESH_QUESTION_OUTPUT_CONTEXT = {"fresh_question_output": True}
_LEGACY_FOURTH_HINT = (
    "Use the quoted evidence to eliminate options that make a stronger claim than the passage."
)


class PersonalizedReadingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    paragraphs: list[str] = Field(min_length=3, max_length=6)
    focus_points: list[str] = Field(min_length=1, max_length=5)
    source_titles: list[str] = Field(default_factory=list, max_length=6)


class PersonalizedSentenceRewriteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement: str = Field(min_length=6, max_length=600)


class PersonalizedQuestionOptionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(pattern=r"^[A-E]$")
    text: str = Field(min_length=2, max_length=500)
    error_mechanism: str | None = Field(default=None, max_length=300)


class PersonalizedQuestionContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_type: ReadingQuestionType
    difficulty_tier: ReadingQuestionTier
    stem: str = Field(min_length=10, max_length=800)
    options: list[PersonalizedQuestionOptionOutput] = Field(min_length=3, max_length=5)
    answer_option_id: str = Field(pattern=r"^[A-E]$")
    hints: list[str] = Field(min_length=4, max_length=4)
    public_explanation: str = Field(min_length=20, max_length=1000)

    @field_validator("hints")
    @classmethod
    def distinct_fresh_hints(cls, hints: list[str], info: ValidationInfo) -> list[str]:
        if info.context and info.context.get("fresh_question_output"):
            normalized = {" ".join(hint.casefold().split()) for hint in hints}
            if "" in normalized or len(normalized) != len(hints):
                raise ValueError("question_hints_must_be_nonempty_and_distinct")
            if _LEGACY_FOURTH_HINT.casefold() in normalized:
                raise ValueError("question_hints_must_use_question_specific_evidence")
        return hints


class PersonalizedQuestionOutput(PersonalizedQuestionContent):
    evidence_paragraph_index: int = Field(ge=0, le=5)
    evidence_quote: str = Field(min_length=6, max_length=600)

    @model_validator(mode="before")
    @classmethod
    def complete_legacy_three_hint_output(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, dict):
            return value
        migrated = dict(value)
        legacy_question_type = migrated.pop("question_type_type", None)
        if "question_type" not in migrated and isinstance(legacy_question_type, str):
            migrated["question_type"] = legacy_question_type
        hints = migrated.get("hints")
        if (
            isinstance(hints, list)
            and len(hints) == 3
            and not (info.context and info.context.get("fresh_question_output"))
        ):
            migrated["hints"] = [*hints, _LEGACY_FOURTH_HINT]
        return migrated


class PersonalizedQuestionRepair(PersonalizedQuestionContent):
    question_index: int = Field(ge=0, le=4)


class PersonalizedQuestionRepairsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[PersonalizedQuestionRepair] = Field(min_length=1, max_length=5)


class BlindQuestionReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_index: int = Field(ge=0, le=4)
    supported_option_ids: list[Literal["A", "B", "C", "D", "E"]] = Field(max_length=5)
    reason: str = Field(min_length=8, max_length=500)


class BlindQuestionReviewsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[BlindQuestionReview] = Field(min_length=1, max_length=5)


class PersonalizedGrammarOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paragraph_index: int = Field(ge=0, le=5)
    construction_id: str = Field(pattern=r"^[a-z][a-z0-9_.]+\.v[1-9][0-9]*$")
    target_facets: list[GrammarFacet] = Field(min_length=1, max_length=1)
    correct_text: str = Field(min_length=2, max_length=600)
    incorrect_text: str = Field(min_length=2, max_length=600)
    error_type: str = Field(min_length=2, max_length=80)
    hint: str = Field(min_length=4, max_length=200)
    explanation: str = Field(min_length=12, max_length=1000)
    task_kind: GrammarTaskKind = GrammarTaskKind.CORRECT_FORM
    prompt: str = Field(
        default="Find the grammar error and enter the correct replacement.",
        min_length=8,
        max_length=500,
    )
    options: list[PersonalizedQuestionOptionOutput] = Field(default_factory=list, max_length=5)
    expected_answer: str | None = Field(default=None, min_length=1, max_length=600)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_structure_key(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        migrated = dict(value)
        error_type = migrated.get("error_type")
        if isinstance(error_type, str):
            migrated["error_type"] = error_type[:80]
        legacy = migrated.pop("structure_key", None)
        construction_value = migrated.get("construction_id", legacy)
        if isinstance(construction_value, str):
            migrated["construction_id"] = resolve_construction_id(construction_value)
        migrated.setdefault("target_facets", [GrammarFacet.FORM])
        migrated.setdefault("task_kind", GrammarTaskKind.CORRECT_FORM)
        return migrated

    @model_validator(mode="after")
    def construction_exists(self) -> "PersonalizedGrammarOutput":
        load_grammar_catalog().by_id(self.construction_id)
        if self.task_kind is GrammarTaskKind.CORRECT_FORM:
            if len(self.correct_text) != len(self.incorrect_text):
                raise ValueError("grammar_correction_replacement_length_mismatch")
        elif self.incorrect_text != self.correct_text:
            raise ValueError("non_correction_grammar_task_must_preserve_article")
        if self.task_kind is GrammarTaskKind.RELATION_CHOICE:
            option_ids = [option.option_id for option in self.options]
            if len(option_ids) < 2 or len(option_ids) != len(set(option_ids)):
                raise ValueError("grammar_relation_choice_options_invalid")
            if self.expected_answer not in option_ids:
                raise ValueError("grammar_relation_choice_answer_missing")
        elif self.options:
            raise ValueError("grammar_options_only_supported_for_relation_choice")
        return self


class PersonalizedQuestionBankOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[PersonalizedQuestionOutput] = Field(min_length=3, max_length=5)


class PersonalizedAssessmentOutput(PersonalizedQuestionBankOutput):
    grammar_annotations: list[PersonalizedGrammarOutput] = Field(max_length=3)


__all__ = [
    "FRESH_QUESTION_OUTPUT_CONTEXT",
    "BlindQuestionReviewsOutput",
    "PersonalizedAssessmentOutput",
    "PersonalizedGrammarOutput",
    "PersonalizedQuestionBankOutput",
    "PersonalizedQuestionOptionOutput",
    "PersonalizedQuestionOutput",
    "PersonalizedQuestionRepairsOutput",
    "PersonalizedReadingOutput",
    "PersonalizedSentenceRewriteOutput",
]
