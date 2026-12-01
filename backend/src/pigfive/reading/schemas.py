from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pigfive.agent.contracts.teaching import (
    IntensiveDetailKind,
    IntensiveDetailMode,
    IntensiveReadingAgentPlanView,
    IntensiveReadingEvidence,
    IntensiveTeachingStepView,
    IntensiveUIComponentPlanView,
)
from pigfive.agent.workflows.intensive_reading_react import build_intensive_reading_agent_plan
from pigfive.reading.models import (
    AnnotationKind,
    AttemptIndependence,
    RevisionResult,
    TaskType,
)
from pigfive.reading.run import DifficultyRating
from pigfive.reading.sentence_notes import SentenceNotesView

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{7,127}$")]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ExerciseNumberKey = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,3}$")]
ExerciseOptionId = Annotated[str, Field(pattern=r"^[A-Z]$")]


class SpanInput(BaseModel):
    paragraph_id: Identifier
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]
    text_quote: Annotated[str, Field(min_length=1, max_length=1000)]
    text_hash: Sha256


class AnnotationRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]
    kind: AnnotationKind
    span: SpanInput
    user_explanation: Annotated[str, Field(min_length=1, max_length=2000)]
    analysis: dict[str, object] | None = None


class RemoveAnnotationRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]


class IntensiveFollowUpInput(BaseModel):
    target_kind: Literal[
        "translation_issue",
        "knowledge_card",
        "component_comparison",
        "explanation",
        "self_check",
        "sentence",
    ]
    target_label: Annotated[str, Field(min_length=1, max_length=120)]
    target_content: Annotated[str, Field(min_length=1, max_length=1200)]
    question: Annotated[str, Field(min_length=1, max_length=600)]


class IntensiveDetailInput(BaseModel):
    analysis_id: Identifier
    kind: IntensiveDetailKind


class AnnotationAnalysisRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]
    span: SpanInput
    learner_question: Annotated[str, Field(min_length=1, max_length=1200)]
    analysis_mode: Literal["standard", "intensive_reading"] = "standard"
    learner_translation: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    learner_component_marks: Annotated[
        list["LearnerComponentMarkInput"], Field(default_factory=list, max_length=16)
    ]
    follow_up: IntensiveFollowUpInput | None = None
    intensive_detail: IntensiveDetailInput | None = None
    delivery: Literal["modules"] | None = Field(default=None, exclude=True)


SentenceComponentRole = Literal[
    "subject",
    "predicate",
    "object",
    "predicative",
    "attributive",
    "adverbial",
    "complement",
    "appositive",
    "connector",
]


class LearnerComponentMarkInput(BaseModel):
    role: SentenceComponentRole
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]
    text_quote: Annotated[str, Field(min_length=1, max_length=1000)]


class AnchoredSentenceInsightView(BaseModel):
    text_quote: str
    explanation: str


class SentenceComponentAnalysisView(AnchoredSentenceInsightView):
    role: SentenceComponentRole
    start: int
    end: int


class TranslationReviewIssueView(BaseModel):
    kind: Literal["word_meaning", "scope", "logic", "omission", "tone", "structure"]
    source_quote: str
    learner_excerpt: str | None
    explanation: str
    suggestion: str


class TranslationReviewView(BaseModel):
    summary: str
    strengths: list[str]
    issues: list[TranslationReviewIssueView]


class KnowledgeCardView(BaseModel):
    category: Literal["grammar", "collocation", "vocabulary", "translation"]
    title: str
    source_quote: str
    rule: str
    explanation: str
    check_question: str


class FollowUpAnswerView(BaseModel):
    answer: str
    evidence_quotes: list[str]
    next_questions: list[str]


class AnnotationAnalysisView(BaseModel):
    analysis_id: str
    replayed: bool = False
    elapsed_ms: Annotated[int, Field(ge=0)] | None = None
    component_retry_available: bool = False
    translation_retry_available: bool | None = None
    analysis_status: Literal["resolved", "abstained", "review_required"]
    confidence: Annotated[float, Field(ge=0, le=1)] | None
    provider_ref: str | None
    focus: Literal["vocabulary", "syntax", "reference", "logic", "context", "mixed"]
    selection_scope: Literal["word_or_phrase", "sentence_or_paragraph"]
    translation: str | None
    vocabulary_note: str | None
    learning_count: Annotated[int, Field(ge=1)] | None
    grammar_structure: list[str]
    sentence_notes: SentenceNotesView | None = None
    sentence_components: list[SentenceComponentAnalysisView] = Field(default_factory=list)
    component_map_status: Literal["not_requested", "complete", "omitted"] = "not_requested"
    component_map_reason_codes: list[str] = Field(default_factory=list)
    grammar_points: list[AnchoredSentenceInsightView] = Field(default_factory=list)
    collocations: list[AnchoredSentenceInsightView] = Field(default_factory=list)
    familiar_word_senses: list[AnchoredSentenceInsightView] = Field(default_factory=list)
    translation_review: TranslationReviewView | None = None
    knowledge_cards: list[KnowledgeCardView] = Field(default_factory=list)
    intensive_details: dict[IntensiveDetailKind, IntensiveDetailMode] = Field(default_factory=dict)
    follow_up_answer: FollowUpAnswerView | None = None
    diagnosis: str
    breakdown: list[str]
    next_check: str
    source: Literal["model", "local_dictionary", "local_fallback"]
    reason_code: str
    boundary_note: str
    agent_plan: IntensiveReadingAgentPlanView | None = None

    @model_validator(mode="after")
    def derive_intensive_agent_plan(self) -> "AnnotationAnalysisView":
        if self.selection_scope != "sentence_or_paragraph":
            return self
        # Older grammar plans scheduled only one of the two teaching widgets.
        if (
            self.agent_plan is not None
            and self.agent_plan.skill_id != "reading.sentence_analysis.grammar_depth"
        ):
            return self
        if not self.grammar_points:
            self.grammar_points = [
                AnchoredSentenceInsightView(
                    text_quote=card.source_quote, explanation=card.explanation
                )
                for card in self.knowledge_cards
                if card.category == "grammar"
            ]
        plan = build_intensive_reading_agent_plan(
            IntensiveReadingEvidence(
                analysis_status=self.analysis_status,
                focus=self.focus,
                component_count=len(self.sentence_components),
                component_map_status=self.component_map_status,
                component_map_reason_codes=tuple(self.component_map_reason_codes),
                grammar_structure_count=len(self.grammar_structure),
                grammar_point_count=len(self.grammar_points),
                collocation_count=len(self.collocations),
                vocabulary_count=len(self.familiar_word_senses),
                knowledge_categories=tuple(card.category for card in self.knowledge_cards),
                translation_issue_kinds=tuple(
                    issue.kind for issue in self.translation_review.issues
                )
                if self.translation_review is not None
                else (),
                has_translation=self.translation is not None,
                has_translation_review=self.translation_review is not None,
            )
        )
        self.agent_plan = IntensiveReadingAgentPlanView(
            protocol_version=plan.protocol_version,
            status=plan.status,
            skill_id=plan.skill_id,
            skill_version=plan.skill_version,
            family_id=plan.family_id,
            variant_id=plan.variant_id,
            trigger_reason=plan.trigger_reason,
            steps=[
                IntensiveTeachingStepView(
                    index=step.index,
                    action=step.action.value,
                    reason_code=step.reason_code,
                    observation_codes=list(step.observation_codes),
                )
                for step in plan.steps
            ],
            ui_components=[
                IntensiveUIComponentPlanView(
                    component=item.component.value,
                    priority=item.priority,
                    reason_code=item.reason_code,
                    artifact_refs=list(item.artifact_refs),
                )
                for item in plan.ui_components
            ],
        )
        return self


class AttemptRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]
    text: Annotated[str, Field(min_length=1, max_length=20000)]
    independence: AttemptIndependence
    # New reading clients send the stable machine option separately from the
    # learner-facing explanation.  ``None`` keeps historical clients on the
    # explicitly downgraded legacy evidence path.
    selected_option_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class RevisionRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]
    from_attempt_version_id: Identifier
    to_attempt_version_id: Identifier
    intervention_id: Identifier | None = None
    result_status: RevisionResult


class VersionedCommandRequest(BaseModel):
    expected_version: Annotated[int, Field(ge=1)]


class CompleteTaskRequest(VersionedCommandRequest):
    imported_answers: dict[ExerciseNumberKey, ExerciseOptionId] | None = None


class MaterialFeedbackRequest(BaseModel):
    sentiment: Literal["good", "bad"]


class MaterialFeedbackView(BaseModel):
    sentiment: Literal["good", "bad"]
    created_at: datetime


class ContinueRunRequest(VersionedCommandRequest):
    pass


class HintRequest(VersionedCommandRequest):
    input_attempt_version_id: Identifier


class GrammarCorrectionRequest(BaseModel):
    correction: Annotated[str, Field(min_length=1, max_length=120)]


class AttemptView(BaseModel):
    attempt_version_id: str
    version: int
    text: str
    content_hash: str
    independence: str
    created_at: datetime


class AnnotationSpanView(BaseModel):
    paragraph_id: str
    start: int
    end: int
    text_quote: str


class AnnotationView(BaseModel):
    annotation_id: str
    kind: AnnotationKind
    span: AnnotationSpanView
    user_explanation: str
    analysis: AnnotationAnalysisView | None
    created_at: datetime


class InterventionView(BaseModel):
    intervention_id: str
    input_attempt_version_id: str
    hint_level: int
    intervention_type: str
    reason_code: str
    delivered_content: str
    content_hash: str
    result_status: str
    created_at: datetime


class RevisionView(BaseModel):
    revision_event_id: str
    from_attempt_version_id: str
    to_attempt_version_id: str
    intervention_id: str | None
    result_status: str
    created_at: datetime


class LearnerTaskView(BaseModel):
    task_id: str
    workflow_run_id: str
    task_type: str
    state: str
    version: int
    highest_hint_level: int
    current_content_version_id: str
    annotation_count: int
    annotations: list[AnnotationView]
    attempts: list[AttemptView]
    interventions: list[InterventionView]
    revisions: list[RevisionView]
    intervention_count: int
    revision_count: int
    completion_gaps: list[str]
    imported_answers: dict[str, str] = Field(default_factory=dict)
    replayed: bool = False


class CreateRunRequest(BaseModel):
    pass


class AdvanceRunRequest(VersionedCommandRequest):
    pass


class DifficultyFeedbackRequest(VersionedCommandRequest):
    rating: DifficultyRating | None = None
    skipped: bool = False


class NextTaskPlaceholderRequest(VersionedCommandRequest):
    planned_task_type: Literal[TaskType.MATCHED_READING]
    reason_code: Annotated[
        str,
        Field(pattern=r"^(continue_matched_practice|review_priority_gap)$"),
    ]


class RunTaskRefView(BaseModel):
    task_id: str
    role: str
    task_type: str
    content_version_id: str
    completed: bool
    completed_task_version: int | None
    highest_hint_level: int | None
    ended_early: bool = False


class MatchDecisionView(BaseModel):
    decision_id: str
    selected_content_version_id: str
    policy_version: str
    conservative: bool
    reason_codes: list[str]


class LearnerRunView(BaseModel):
    workflow_run_id: str
    run_kind: Literal["practice"]
    predecessor_run_id: str | None
    lifecycle: str
    stage: str
    version: int
    current_task_id: str | None
    task_refs: list[RunTaskRefView]
    match_decisions: list[MatchDecisionView]
    difficulty_feedback_status: str
    difficulty_rating: str | None
    next_task_placeholder_id: str | None
    completion_gaps: list[str]
    created_at: datetime
    updated_at: datetime
    replayed: bool = False


class LearnerParagraphView(BaseModel):
    paragraph_id: str
    text: str


class LearnerQuestionOptionView(BaseModel):
    option_id: str
    text: str


IMPORTED_EXERCISE_TEXT_LIMIT = 30_000


class ImportedExerciseOption(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    option_id: ExerciseOptionId
    text: str = Field(min_length=1, max_length=IMPORTED_EXERCISE_TEXT_LIMIT)


class ImportedExercise(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    number: int = Field(strict=True, ge=1, le=9999)
    prompt: str = Field(min_length=1, max_length=IMPORTED_EXERCISE_TEXT_LIMIT)
    options: list[ImportedExerciseOption] = Field(min_length=2, max_length=26)

    @field_validator("options")
    @classmethod
    def unique_option_labels(
        cls, options: list[ImportedExerciseOption]
    ) -> list[ImportedExerciseOption]:
        if len({option.option_id for option in options}) != len(options):
            raise ValueError("imported_exercise_duplicate_option")
        return options


class LearnerReadingQuestionView(BaseModel):
    question_id: str
    question_type: Literal[
        "vocabulary_in_context",
        "grammar_cloze",
        "detail_comprehension",
        "main_idea",
        "inference",
        "rhetorical_purpose",
        "sentence_insertion",
        "paragraph_logic",
        "evidence_reasoning",
    ]
    difficulty_tier: Literal["foundation", "standard", "advanced"]
    prompt: str
    options: list[LearnerQuestionOptionView]


class GrammarChallengeView(BaseModel):
    challenge_id: str
    construction_id: str
    construction_title: str
    selection_reason_codes: list[str]
    tested_facet: Literal["form", "meaning", "use"]
    status: Literal["pending", "resolved"]
    attempt_count: int
    hint_revealed: bool
    error_type: str | None
    hint: str | None
    answer: str | None
    task_kind: Literal["correct_form", "identify_span", "relation_choice", "reconstruct"]
    prompt: str
    options: list[LearnerQuestionOptionView]


class LearnerArticleView(BaseModel):
    content_version_id: str
    title: str
    paragraphs: list[LearnerParagraphView]
    allowed_annotations: list[str]
    material_feedback: Literal["good", "bad"] | None


class LearnerReadingMaterialView(LearnerArticleView):
    content_type: Literal["matched_reading"]
    question: LearnerReadingQuestionView
    question_count: int
    grammar_challenge: GrammarChallengeView


class LearnerImportedReadingView(LearnerArticleView):
    content_type: Literal["imported_reading"]
    exercises: list[ImportedExercise]


class GrammarChallengeUpdateView(BaseModel):
    paragraphs: list[LearnerParagraphView]
    grammar_challenge: GrammarChallengeView
    verification_correct: bool | None
    feedback: str | None


class LearnerWorkspaceView(BaseModel):
    run: LearnerRunView
    task: LearnerTaskView | None
    material: (
        Annotated[
            LearnerReadingMaterialView | LearnerImportedReadingView,
            Field(discriminator="content_type"),
        ]
        | None
    )


class LearnerResumeWorkspaceView(BaseModel):
    available: bool
    workspace: LearnerWorkspaceView | None
