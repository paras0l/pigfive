export type AnnotationKind =
  "vocabulary" | "grammar" | "claim" | "evidence" | "logic" | "uncertain" | "reusable_expression";

export interface AttemptView {
  attempt_version_id: string;
  version: number;
  text: string;
  content_hash: string;
  independence: "independent" | "hinted_low" | "hinted_high";
  created_at: string;
}

export interface AnnotationView {
  annotation_id: string;
  kind: AnnotationKind;
  span: {
    paragraph_id: string;
    start: number;
    end: number;
    text_quote: string;
  };
  user_explanation: string;
  analysis: AnnotationAnalysisView | null;
  created_at: string;
}

export type IntensiveDetailKind = "knowledge_cards" | "grammar_points";

export interface SentenceNoteBranch {
  label: string;
  text_quote: string | null;
  explanation: string;
  children: SentenceNoteBranch[];
}

export interface SentenceNotesView {
  original: string;
  reference_translation: string | null;
  structure: SentenceNoteBranch[];
  grammar_points: SentenceNoteBranch[];
}

export interface SentenceMindMapResult {
  notes: SentenceNotesView;
  tool: string;
  status: "ready" | "failed" | "disabled";
  html: string | null;
  elapsed_ms: number | null;
  reason: string | null;
}

export interface AnnotationAnalysisView {
  analysis_id: string;
  replayed?: boolean;
  elapsed_ms?: number | null;
  analysis_status: "resolved" | "abstained" | "review_required";
  confidence: number | null;
  provider_ref: string | null;
  focus: "vocabulary" | "syntax" | "reference" | "logic" | "context" | "mixed";
  selection_scope: "word_or_phrase" | "sentence_or_paragraph";
  translation: string | null;
  vocabulary_note: string | null;
  learning_count: number | null;
  grammar_structure: string[];
  sentence_notes?: SentenceNotesView | null;
  sentence_components: Array<{
    role:
      | "subject"
      | "predicate"
      | "object"
      | "predicative"
      | "attributive"
      | "adverbial"
      | "complement"
      | "appositive"
      | "connector";
    start: number;
    end: number;
    text_quote: string;
    explanation: string;
  }>;
  component_map_status?: "not_requested" | "complete" | "omitted";
  component_map_reason_codes?: string[];
  component_retry_available?: boolean;
  translation_retry_available?: boolean | null;
  grammar_points: Array<{ text_quote: string; explanation: string }>;
  collocations: Array<{ text_quote: string; explanation: string }>;
  familiar_word_senses: Array<{ text_quote: string; explanation: string }>;
  translation_review?: {
    summary: string;
    strengths: string[];
    issues: Array<{
      kind: "word_meaning" | "scope" | "logic" | "omission" | "tone" | "structure";
      source_quote: string;
      learner_excerpt: string | null;
      explanation: string;
      suggestion: string;
    }>;
  } | null;
  knowledge_cards?: Array<{
    category: "grammar" | "collocation" | "vocabulary" | "translation";
    title: string;
    source_quote: string;
    rule: string;
    explanation: string;
    check_question: string;
  }>;
  intensive_details?: Partial<Record<IntensiveDetailKind, "eager" | "deferred">>;
  follow_up_answer?: {
    answer: string;
    evidence_quotes: string[];
    next_questions: string[];
  } | null;
  diagnosis: string;
  breakdown: string[];
  next_check: string;
  source: "model" | "local_dictionary" | "local_fallback";
  reason_code: string;
  boundary_note: string;
  agent_plan?: {
    protocol_version: "1.0.0";
    status: "resolved" | "abstained";
    skill_id: string;
    skill_version: string;
    family_id: string | null;
    variant_id: string | null;
    trigger_reason: string;
    steps: Array<{
      index: number;
      action:
        | "compare_learner_attempt"
        | "inspect_sentence_structure"
        | "inspect_grammar_depth"
        | "inspect_collocation"
        | "inspect_translation_reconstruction"
        | "confirm_compact_mastery"
        | "select_learning_skill"
        | "compose_ui_plan"
        | "abstain";
      reason_code: string;
      observation_codes: string[];
    }>;
    ui_components: Array<{
      component:
        | "sentence_structure_map"
        | "translation_review"
        | "knowledge_cards"
        | "compatible_insights"
        | "self_check"
        | "degradation_notice";
      priority: number;
      reason_code: string;
      artifact_refs: string[];
    }>;
  } | null;
}

export interface InterventionView {
  intervention_id: string;
  input_attempt_version_id: string;
  hint_level: number;
  intervention_type: string;
  reason_code: string;
  delivered_content: string;
  content_hash: string;
  result_status: string;
  created_at: string;
}

export interface RevisionView {
  revision_event_id: string;
  from_attempt_version_id: string;
  to_attempt_version_id: string;
  intervention_id: string | null;
  result_status: string;
  created_at: string;
}

export interface LearnerTaskView {
  task_id: string;
  workflow_run_id: string;
  task_type: "matched_reading";
  state: string;
  version: number;
  highest_hint_level: number;
  current_content_version_id: string;
  annotation_count: number;
  annotations: AnnotationView[];
  attempts: AttemptView[];
  interventions: InterventionView[];
  revisions: RevisionView[];
  intervention_count: number;
  revision_count: number;
  completion_gaps: string[];
  imported_answers?: ImportedExerciseAnswers;
  replayed: boolean;
}

export interface LearnerRunView {
  workflow_run_id: string;
  run_kind: "practice";
  predecessor_run_id: string | null;
  lifecycle: string;
  stage: "matched_reading" | "wrap_up" | "completed";
  version: number;
  current_task_id: string | null;
  task_refs: Array<{
    task_id: string;
    role: string;
    task_type: string;
    content_version_id: string;
    completed: boolean;
    completed_task_version: number | null;
    highest_hint_level: number | null;
    ended_early?: boolean;
  }>;
  match_decisions: Array<{
    decision_id: string;
    selected_content_version_id: string;
    policy_version: string;
    conservative: boolean;
    reason_codes: string[];
  }>;
  difficulty_feedback_status: string;
  difficulty_rating: string | null;
  next_task_placeholder_id: string | null;
  completion_gaps: string[];
  created_at: string;
  updated_at: string;
  replayed: boolean;
}

interface ReadingArticleView {
  content_version_id: string;
  title: string;
  paragraphs: Array<{ paragraph_id: string; text: string }>;
  allowed_annotations: AnnotationKind[];
  material_feedback?: "good" | "bad" | null;
}

export interface ReviewedReadingMaterialView extends ReadingArticleView {
  content_type: "matched_reading";
  question: {
    question_id: string;
    question_type?:
      | "vocabulary_in_context"
      | "grammar_cloze"
      | "detail_comprehension"
      | "main_idea"
      | "inference"
      | "rhetorical_purpose"
      | "sentence_insertion"
      | "paragraph_logic"
      | "evidence_reasoning";
    difficulty_tier?: "foundation" | "standard" | "advanced";
    prompt: string;
    options: Array<{ option_id: string; text: string }>;
  };
  question_count?: number;
  grammar_challenge: GrammarChallengeView;
}

export interface ImportedExercise {
  number: number;
  prompt: string;
  options: Array<{ option_id: string; text: string }>;
}

export type ImportedExerciseAnswers = Partial<Record<number, string>>;

export interface ImportedReadingMaterialView extends ReadingArticleView {
  content_type: "imported_reading";
  exercises: ImportedExercise[];
}

export type ReadingMaterialView = ReviewedReadingMaterialView | ImportedReadingMaterialView;

export interface GrammarChallengeView {
  challenge_id: string;
  construction_id: string;
  construction_title: string;
  selection_reason_codes: string[];
  tested_facet: "form" | "meaning" | "use";
  status: "pending" | "resolved";
  attempt_count: number;
  hint_revealed: boolean;
  error_type: string | null;
  hint: string | null;
  answer: string | null;
  task_kind: "correct_form" | "identify_span" | "relation_choice" | "reconstruct";
  prompt: string;
  options: Array<{ option_id: string; text: string }>;
}

export interface GrammarChallengeUpdateView {
  paragraphs: Array<{ paragraph_id: string; text: string }>;
  grammar_challenge: GrammarChallengeView;
  verification_correct: boolean | null;
  feedback: string | null;
}

export interface LearnerWorkspaceView {
  run: LearnerRunView;
  task: LearnerTaskView | null;
  material: ReadingMaterialView | null;
}

export interface LearnerResumeWorkspaceView {
  available: boolean;
  workspace: LearnerWorkspaceView | null;
}

export interface TextSelection {
  paragraphId: string;
  start: number;
  end: number;
  textQuote: string;
}
