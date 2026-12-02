"""Versioned contracts and deterministic gates for personalized learning content."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from pigfive.reading.grammar_challenge import (
    GrammarTaskKind,
    grammar_task_supported_facets,
)
from pigfive.reading.grammar_ontology import (
    GrammarFacet,
    load_grammar_catalog,
    resolve_construction_id,
)


class StrictModel(BaseModel):
    """Forbid silent contract drift at workflow and persistence boundaries."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class QualityStatus(StrEnum):
    NOT_EVALUATED = "not_evaluated"
    STRUCTURALLY_VALIDATED = "structurally_validated"
    SEMANTIC_REVIEW_REQUIRED = "semantic_review_required"
    SEMANTIC_REVIEWED = "semantic_reviewed"
    REJECTED = "rejected"
    UNVERIFIED_LEGACY = "unverified_legacy"


class QualityResult(StrEnum):
    PASS = "pass"
    REVISE = "revise"
    REJECT = "reject"
    REVIEW_REQUIRED = "review_required"


class QualitySeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    BLOCKER = "blocker"


class QualityIssueCode(StrEnum):
    ARTICLE_COHERENCE_FAILED = "ARTICLE_COHERENCE_FAILED"
    ARTICLE_TARGET_COVERAGE_FAILED = "ARTICLE_TARGET_COVERAGE_FAILED"
    QUESTION_NOT_ANSWERABLE = "QUESTION_NOT_ANSWERABLE"
    MULTIPLE_VALID_OPTIONS = "MULTIPLE_VALID_OPTIONS"
    ANSWER_EVIDENCE_MISMATCH = "ANSWER_EVIDENCE_MISMATCH"
    DISTRACTOR_NOT_PLAUSIBLE = "DISTRACTOR_NOT_PLAUSIBLE"
    HINT_LEAKS_ANSWER = "HINT_LEAKS_ANSWER"
    GRAMMAR_SPAN_INVALID = "GRAMMAR_SPAN_INVALID"
    GRAMMAR_PARSE_LOW_CONFIDENCE = "GRAMMAR_PARSE_LOW_CONFIDENCE"
    WORD_SENSE_UNRESOLVED = "WORD_SENSE_UNRESOLVED"
    TRANSLATION_ALIGNMENT_FAILED = "TRANSLATION_ALIGNMENT_FAILED"
    TRANSFER_TASK_UNRELATED = "TRANSFER_TASK_UNRELATED"
    SOURCE_LINEAGE_MISSING = "SOURCE_LINEAGE_MISSING"
    RIGHTS_STATUS_BLOCKED = "RIGHTS_STATUS_BLOCKED"
    SEMANTIC_REVIEW_NOT_RUN = "SEMANTIC_REVIEW_NOT_RUN"


class SourceSpan(StrictModel):
    """Half-open character span in a versioned source."""

    source_id: str = Field(min_length=1, max_length=180)
    source_version: str = Field(min_length=1, max_length=80)
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(gt=0)]
    text_quote: str = Field(min_length=1)

    @model_validator(mode="after")
    def valid_range(self) -> SourceSpan:
        if self.end <= self.start:
            raise ValueError("source_span_end_must_follow_start")
        return self


class TargetWordSense(StrictModel):
    target_id: str = Field(min_length=1, max_length=128)
    lemma: str = Field(min_length=1, max_length=120)
    part_of_speech: str = Field(min_length=1, max_length=48)
    sense_id: str = Field(min_length=1, max_length=160)
    gloss: str = Field(min_length=1, max_length=500)
    collocations: tuple[str, ...] = ()
    evidence: tuple[SourceSpan, ...] = Field(min_length=1)


class TargetGrammarStructure(StrictModel):
    target_id: str = Field(min_length=1, max_length=128)
    construction_id: str = Field(pattern=r"^[a-z][a-z0-9_.]+\.v[1-9][0-9]*$")
    construction_version: Annotated[int, Field(ge=1)]
    target_facets: tuple[GrammarFacet, ...] = Field(min_length=1)
    task_strategies: tuple[GrammarTaskKind, ...] = (GrammarTaskKind.CORRECT_FORM,)
    selection_reason_codes: tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")], ...] = (
        Field(default=(), max_length=12)
    )
    transfer_requirement: str | None = Field(default=None, min_length=8, max_length=500)
    learner_gap: str = Field(min_length=1, max_length=500)
    evidence: tuple[SourceSpan, ...] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_structure_key(cls, value: Any) -> Any:
        migrated = _migrate_construction_reference(value)
        if isinstance(migrated, dict):
            migrated.setdefault("target_facets", [GrammarFacet.FORM, GrammarFacet.MEANING])
        return migrated

    @model_validator(mode="after")
    def construction_exists(self) -> TargetGrammarStructure:
        construction = load_grammar_catalog().by_id(self.construction_id)
        if construction.version != self.construction_version:
            raise ValueError("target_grammar_construction_version_mismatch")
        if len(self.target_facets) != len(set(self.target_facets)):
            raise ValueError("target_grammar_facets_must_be_unique")
        if not self.task_strategies:
            raise ValueError("target_grammar_task_strategies_required")
        if len(self.task_strategies) != len(set(self.task_strategies)):
            raise ValueError("target_grammar_task_strategies_must_be_unique")
        if any(
            not set(self.target_facets).intersection(grammar_task_supported_facets(task_kind))
            for task_kind in self.task_strategies
        ):
            raise ValueError("target_grammar_task_facets_incompatible")
        if len(self.selection_reason_codes) != len(set(self.selection_reason_codes)):
            raise ValueError("target_grammar_selection_reasons_must_be_unique")
        return self


class DifficultyConstraints(StrictModel):
    lexical_band: str = Field(min_length=1, max_length=80)
    syntax_band: str = Field(min_length=1, max_length=80)
    discourse_band: str = Field(min_length=1, max_length=80)
    estimated_minutes: Annotated[int, Field(ge=1, le=180)]


class RequiredEvidence(StrictModel):
    target_id: str = Field(min_length=1, max_length=128)
    evidence_kind: Literal["word_sense", "grammar", "discourse", "reading_skill"]
    minimum_occurrences: Annotated[int, Field(ge=1, le=20)] = 1


class ObjectiveUncertainty(StrictModel):
    statement: str = Field(min_length=1, max_length=500)
    confidence: Annotated[float, Field(ge=0, le=1)]
    forbidden_inference: str | None = Field(default=None, max_length=500)


ReadingQuestionType = Literal[
    "main_idea", "detail_comprehension", "vocabulary_in_context", "inference", "evidence_reasoning"
]
ReadingQuestionTier = Literal["foundation", "standard", "advanced"]


class ReadingQuestionGuidance(StrictModel):
    allowed_difficulty_tiers: tuple[ReadingQuestionTier, ...] = Field(min_length=1)
    preferred_question_types: tuple[ReadingQuestionType, ...] = ()


class LearningObjectiveBundle(StrictModel):
    objective_bundle_id: str = Field(min_length=1, max_length=128)
    learner_id: str = Field(min_length=1, max_length=128)
    source_asset_ids: tuple[str, ...] = Field(min_length=1)
    target_word_senses: tuple[TargetWordSense, ...] = ()
    target_grammar_structures: tuple[TargetGrammarStructure, ...] = ()
    target_discourse_moves: tuple[str, ...] = ()
    reading_skill_targets: tuple[str, ...] = ()
    difficulty_constraints: DifficultyConstraints
    reading_question_guidance: ReadingQuestionGuidance | None = None
    generation_adaptation_profile: dict[str, Any] | None = None
    required_evidence: tuple[RequiredEvidence, ...] = Field(min_length=1)
    uncertainty: tuple[ObjectiveUncertainty, ...] = ()
    version: Annotated[int, Field(ge=1)]

    @model_serializer(mode="wrap")
    def _serialize_objective(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        value: dict[str, Any] = handler(self)
        # Existing graph threads hash the serialized objective for cached model calls.
        if self.reading_question_guidance is None:
            value.pop("reading_question_guidance", None)
        if self.generation_adaptation_profile is None:
            value.pop("generation_adaptation_profile", None)
        return value

    @model_validator(mode="after")
    def evidence_targets_exist(self) -> LearningObjectiveBundle:
        target_ids = {
            *(target.target_id for target in self.target_word_senses),
            *(target.target_id for target in self.target_grammar_structures),
            *self.target_discourse_moves,
            *self.reading_skill_targets,
        }
        missing = {
            evidence.target_id
            for evidence in self.required_evidence
            if evidence.target_id not in target_ids
        }
        if missing:
            raise ValueError(f"required_evidence_target_missing:{','.join(sorted(missing))}")
        return self


class ContentArtifact(StrictModel):
    artifact_id: str = Field(min_length=1, max_length=128)
    version: Annotated[int, Field(ge=1)]
    objective_bundle_id: str = Field(min_length=1, max_length=128)
    artifact_type: Literal["article", "question", "hint", "grammar_annotation"]
    generation_inputs_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_spans: tuple[SourceSpan, ...] = ()
    quality_status: QualityStatus = QualityStatus.NOT_EVALUATED
    quality_report_ids: tuple[str, ...] = ()
    producer_version: str = Field(min_length=1, max_length=80)
    supersedes_artifact_id: str | None = Field(default=None, max_length=128)


class QualityReport(StrictModel):
    report_id: str = Field(min_length=1, max_length=128)
    artifact_id: str = Field(min_length=1, max_length=128)
    validator_id: str = Field(min_length=1, max_length=128)
    validator_version: str = Field(min_length=1, max_length=80)
    result: QualityResult
    issue_code: QualityIssueCode | None = None
    severity: QualitySeverity
    evidence_refs: tuple[SourceSpan, ...] = ()
    repair_scope: tuple[str, ...] = ()
    confidence: Annotated[float, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def failure_has_issue(self) -> QualityReport:
        if self.result is not QualityResult.PASS and self.issue_code is None:
            raise ValueError("quality_failure_requires_issue_code")
        if self.result is QualityResult.PASS and self.issue_code is not None:
            raise ValueError("quality_pass_cannot_have_issue_code")
        return self


class ReadingAnswerEvent(StrictModel):
    question_artifact_id: str = Field(min_length=1, max_length=128)
    selected_option_id: str = Field(min_length=1, max_length=80)
    is_final: bool
    occurred_at: datetime


class ReadingEvidenceSnapshot(StrictModel):
    snapshot_id: str = Field(min_length=1, max_length=128)
    learner_id: str = Field(min_length=1, max_length=128)
    objective_bundle_id: str = Field(min_length=1, max_length=128)
    reading_artifact_id: str = Field(min_length=1, max_length=128)
    reading_artifact_version: Annotated[int, Field(ge=1)]
    answer_events: tuple[ReadingAnswerEvent, ...] = ()
    used_hint_ids: tuple[str, ...] = ()
    selected_spans: tuple[SourceSpan, ...] = ()
    analysis_request_ids: tuple[str, ...] = ()
    analysis_feedback: tuple[str, ...] = ()
    difficulty_target_ids: tuple[str, ...] = ()
    difficulty_confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    completed_independently: bool
    captured_at: datetime


class QuestionOption(StrictModel):
    option_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=1000)
    error_mechanism: str | None = Field(default=None, max_length=500)


class ReadingQuestionArtifact(StrictModel):
    artifact: ContentArtifact
    question_type: ReadingQuestionType
    stem: str = Field(min_length=1, max_length=1000)
    options: tuple[QuestionOption, ...] = Field(min_length=2, max_length=6)
    answer_option_id: str = Field(min_length=1, max_length=80)
    answer_evidence: tuple[SourceSpan, ...] = Field(min_length=1)
    solver_trace_ref: str = Field(min_length=1, max_length=180)
    hint_texts: tuple[str, ...] = ()

    @model_validator(mode="after")
    def answer_and_distractors_are_explicit(self) -> ReadingQuestionArtifact:
        option_ids = [option.option_id for option in self.options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError("question_option_ids_must_be_unique")
        if self.answer_option_id not in option_ids:
            raise ValueError("question_answer_option_missing")
        for option in self.options:
            if option.option_id != self.answer_option_id and not option.error_mechanism:
                raise ValueError("question_distractor_requires_error_mechanism")
        answer_text = next(
            option.text for option in self.options if option.option_id == self.answer_option_id
        )
        normalized_answer = _normalized(answer_text)
        if normalized_answer and any(
            normalized_answer in _normalized(hint) for hint in self.hint_texts
        ):
            raise ValueError("question_hint_leaks_answer")
        return self


class GrammarRoleSpan(StrictModel):
    role: str = Field(min_length=1, max_length=120)
    span: SourceSpan


class GrammarAnalysisArtifact(StrictModel):
    artifact: ContentArtifact
    construction_id: str = Field(pattern=r"^[a-z][a-z0-9_.]+\.v[1-9][0-9]*$")
    construction_version: Annotated[int, Field(ge=1)]
    target_facets: tuple[GrammarFacet, ...] = Field(min_length=1)
    span: SourceSpan
    role_spans: tuple[GrammarRoleSpan, ...] = ()
    form: str = Field(min_length=3, max_length=1000)
    meaning: str = Field(min_length=3, max_length=1000)
    use: str = Field(min_length=3, max_length=1000)
    explanation: str = Field(min_length=1, max_length=2000)
    parser_id: str = Field(min_length=1, max_length=128)
    parser_version: str = Field(min_length=1, max_length=80)
    parser_evidence: tuple[str, ...] = ()
    confidence: Annotated[float, Field(ge=0, le=1)]
    status: Literal["resolved", "abstained", "review_required"]
    alternatives: tuple[str, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_structure_key(cls, value: Any) -> Any:
        migrated = _migrate_construction_reference(value)
        if not isinstance(migrated, dict):
            return migrated
        construction_id = migrated.get("construction_id")
        if not isinstance(construction_id, str):
            return migrated
        construction = load_grammar_catalog().by_id(construction_id)
        migrated.setdefault("target_facets", [GrammarFacet.FORM, GrammarFacet.MEANING])
        migrated.setdefault("form", construction.form)
        migrated.setdefault("meaning", construction.meaning)
        migrated.setdefault("use", construction.use)
        migrated.setdefault("role_spans", [])
        migrated.setdefault("parser_evidence", [])
        return migrated

    @model_validator(mode="after")
    def valid_resolution_and_construction(self) -> GrammarAnalysisArtifact:
        construction = load_grammar_catalog().by_id(self.construction_id)
        if construction.version != self.construction_version:
            raise ValueError("grammar_analysis_construction_version_mismatch")
        if self.confidence < 0.7 and self.status == "resolved":
            raise ValueError("grammar_low_confidence_must_abstain")
        return self


def stable_content_hash(value: object) -> str:
    """Hash canonical JSON so retries and caches share one stable key."""

    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_source_span(span: SourceSpan, source_text: str) -> bool:
    """Verify both offsets and quoted evidence against the exact source version."""

    return span.end <= len(source_text) and source_text[span.start : span.end] == span.text_quote


def _normalized(value: str) -> str:
    return re.sub(r"\W+", "", value, flags=re.UNICODE).casefold()


def _migrate_construction_reference(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    migrated = dict(value)
    legacy = migrated.pop("structure_key", None)
    construction_value = migrated.get("construction_id", legacy)
    if not isinstance(construction_value, str):
        return migrated
    construction_id = resolve_construction_id(construction_value)
    construction = load_grammar_catalog().by_id(construction_id)
    migrated["construction_id"] = construction_id
    migrated.setdefault("construction_version", construction.version)
    return migrated
