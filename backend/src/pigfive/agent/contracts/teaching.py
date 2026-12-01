"""Bounded plans for teaching based on verified reading evidence."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field

type IntensiveDetailKind = Literal["knowledge_cards", "grammar_points"]
type IntensiveDetailMode = Literal["eager", "deferred"]
type CorrectionTone = Literal["gentle", "encouraging", "guided", "direct"]
DEFAULT_CORRECTION_TONE: CorrectionTone = "gentle"


class TeachingAction(StrEnum):
    COMPARE_LEARNER_ATTEMPT = "compare_learner_attempt"
    INSPECT_SENTENCE_STRUCTURE = "inspect_sentence_structure"
    INSPECT_GRAMMAR_DEPTH = "inspect_grammar_depth"
    INSPECT_COLLOCATION = "inspect_collocation"
    INSPECT_TRANSLATION_RECONSTRUCTION = "inspect_translation_reconstruction"
    CONFIRM_COMPACT_MASTERY = "confirm_compact_mastery"
    SELECT_LEARNING_SKILL = "select_learning_skill"
    COMPOSE_UI_PLAN = "compose_ui_plan"
    ABSTAIN = "abstain"


class TeachingComponent(StrEnum):
    SENTENCE_STRUCTURE_MAP = "sentence_structure_map"
    TRANSLATION_REVIEW = "translation_review"
    KNOWLEDGE_CARDS = "knowledge_cards"
    COMPATIBLE_INSIGHTS = "compatible_insights"
    SELF_CHECK = "self_check"
    DEGRADATION_NOTICE = "degradation_notice"


@dataclass(frozen=True, slots=True)
class IntensiveReadingEvidence:
    analysis_status: str
    focus: str
    component_count: int
    component_map_status: str
    component_map_reason_codes: tuple[str, ...]
    grammar_structure_count: int
    grammar_point_count: int
    collocation_count: int
    vocabulary_count: int
    knowledge_categories: tuple[str, ...]
    translation_issue_kinds: tuple[str, ...]
    has_translation: bool
    has_translation_review: bool


@dataclass(frozen=True, slots=True)
class TeachingStep:
    index: int
    action: TeachingAction
    reason_code: str
    observation_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UIComponentPlan:
    component: TeachingComponent
    priority: int
    reason_code: str
    artifact_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IntensiveReadingAgentPlan:
    protocol_version: str
    status: str
    skill_id: str
    skill_version: str
    family_id: str | None
    variant_id: str | None
    trigger_reason: str
    steps: tuple[TeachingStep, ...]
    ui_components: tuple[UIComponentPlan, ...]


class IntensiveTeachingStepView(BaseModel):
    index: Annotated[int, Field(ge=1, le=4)]
    action: TeachingAction
    reason_code: str
    observation_codes: list[str]


class IntensiveUIComponentPlanView(BaseModel):
    component: TeachingComponent
    priority: Annotated[int, Field(ge=1, le=6)]
    reason_code: str
    artifact_refs: list[str]


class IntensiveReadingAgentPlanView(BaseModel):
    protocol_version: Literal["1.0.0"]
    status: Literal["resolved", "abstained"]
    skill_id: str
    skill_version: str
    family_id: str | None
    variant_id: str | None
    trigger_reason: str
    steps: Annotated[list[IntensiveTeachingStepView], Field(max_length=4)]
    ui_components: Annotated[list[IntensiveUIComponentPlanView], Field(max_length=6)]
