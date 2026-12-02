"""Choose the repair scope and lock evidence for individual replacements."""

import re
from collections.abc import ValuesView
from dataclasses import dataclass

from pigfive.agent.workflows.personalized_evidence import (
    complete_sentence_spans,
    has_quoted_text,
)
from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedQuestionOutput,
    PersonalizedQuestionRepairsOutput,
)

_QUESTION_PATH = re.compile(r"^(?:question_bank|questions)(?:\[(\d+)\]|\.(\d+))(?=[.\[]|$)")
_BANK_WIDE_PATHS = {"question_bank", "questions", "question_diversity"}
_CONNECTOR = re.compile(
    r"\b(?:although|though|even though|because|since|while|when|if|unless|so that)\b",
    re.IGNORECASE,
)


class QuestionRepairUnavailable(ValueError):
    """A reviewed question could not be replaced by a grounded candidate."""

    def __init__(
        self, reason_code: str, *, invalid_fields: list[dict[str, str]] | None = None
    ) -> None:
        super().__init__(reason_code)
        self.invalid_fields = invalid_fields or []


@dataclass(frozen=True)
class QuestionRepairEvidence:
    evidence_paragraph_index: int
    evidence_quote: str
    detail_only: bool


@dataclass(frozen=True)
class QuestionRepairPlan:
    evidence_by_index: dict[int, QuestionRepairEvidence]
    indexed_feedback: bool
    rebuild_bank: bool = False


def evidence_has_ambiguous_relationship(quote: str) -> bool:
    connectors = _CONNECTOR.findall(quote)
    return len(connectors) > 1 or (bool(connectors) and has_quoted_text(quote))


def plan_question_repair(
    paragraphs: list[str],
    questions: list[PersonalizedQuestionOutput],
    *,
    required_fixes: list[str],
    attempt: int,
) -> QuestionRepairPlan:
    paths_by_index: dict[int, list[str]] = {}
    bank_wide_feedback = False
    for fix in required_fixes:
        path = fix.partition(":")[0].strip().lstrip("$.")
        if path in _BANK_WIDE_PATHS:
            bank_wide_feedback = True
        if match := _QUESTION_PATH.match(path):
            index = int(match[1] or match[2])
            if index >= len(questions):
                raise QuestionRepairUnavailable("question_repair_index_invalid")
            paths_by_index.setdefault(index, []).append(path)
    if bank_wide_feedback or len(paths_by_index) == len(questions):
        return QuestionRepairPlan(evidence_by_index={}, indexed_feedback=False, rebuild_bank=True)

    candidates: list[QuestionRepairEvidence] = []
    for paragraph_index, paragraph in enumerate(paragraphs):
        for start, end in complete_sentence_spans(paragraph):
            quote = paragraph[start:end]
            if 6 <= len(quote) <= 600 and paragraph.count(quote) == 1:
                candidates.append(
                    QuestionRepairEvidence(
                        evidence_paragraph_index=paragraph_index,
                        evidence_quote=quote,
                        detail_only=evidence_has_ambiguous_relationship(quote),
                    )
                )
    if not candidates:
        raise QuestionRepairUnavailable("question_repair_no_complete_evidence")

    plan: dict[int, QuestionRepairEvidence] = {}
    for index in sorted(paths_by_index) if paths_by_index else range(len(questions)):
        question = questions[index]
        prefer_new = attempt > 1 or any(
            "evidence" in path for path in paths_by_index.get(index, [])
        )
        protected_evidence = [
            (other.evidence_paragraph_index, other.evidence_quote)
            for other_index, other in enumerate(questions)
            if other_index != index and other_index not in paths_by_index
        ]

        plan[index] = _choose_evidence(
            candidates, question, protected_evidence, plan.values(), prefer_new=prefer_new
        )
    return QuestionRepairPlan(evidence_by_index=plan, indexed_feedback=bool(paths_by_index))


def _choose_evidence(
    candidates: list[QuestionRepairEvidence],
    question: PersonalizedQuestionOutput,
    protected_evidence: list[tuple[int, str]],
    selected_evidence: ValuesView[QuestionRepairEvidence],
    *,
    prefer_new: bool,
) -> QuestionRepairEvidence:
    def priority(evidence: QuestionRepairEvidence) -> tuple[bool, bool, bool, bool, bool]:
        used_elsewhere = (
            any(
                evidence.evidence_paragraph_index == paragraph_index
                and quote in evidence.evidence_quote
                for paragraph_index, quote in protected_evidence
            )
            or evidence in selected_evidence
        )
        same_paragraph = evidence.evidence_paragraph_index == question.evidence_paragraph_index
        same_evidence = same_paragraph and question.evidence_quote in evidence.evidence_quote
        return (
            used_elsewhere,
            evidence.detail_only,
            prefer_new and same_evidence,
            not same_paragraph,
            not prefer_new and not same_evidence,
        )

    return min(candidates, key=priority)


def apply_question_repairs(
    original: list[PersonalizedQuestionOutput],
    plan: QuestionRepairPlan,
    output: PersonalizedQuestionRepairsOutput,
) -> list[PersonalizedQuestionOutput]:
    indices = {draft.question_index for draft in output.questions}
    allowed = set(plan.evidence_by_index)
    expected_count = len(allowed) if plan.indexed_feedback else 1
    if (
        len(output.questions) != expected_count
        or len(indices) != expected_count
        or not indices <= allowed
    ):
        raise QuestionRepairUnavailable("question_repair_scope_mismatch")

    questions = list(original)
    for draft in output.questions:
        evidence = plan.evidence_by_index[draft.question_index]
        if draft.question_type == "main_idea":
            raise QuestionRepairUnavailable("question_repair_requires_local_question")
        if evidence.detail_only and draft.question_type != "detail_comprehension":
            raise QuestionRepairUnavailable("question_repair_ambiguous_relationship")
        options = {" ".join(option.text.casefold().split()) for option in draft.options}
        if len(options) != len(draft.options):
            raise QuestionRepairUnavailable("question_repair_duplicate_options")
        question = PersonalizedQuestionOutput.model_validate(
            {
                **draft.model_dump(exclude={"question_index"}),
                "evidence_paragraph_index": evidence.evidence_paragraph_index,
                "evidence_quote": evidence.evidence_quote,
            }
        )
        if question == original[draft.question_index]:
            raise QuestionRepairUnavailable("question_repair_unchanged")
        questions[draft.question_index] = question
    return questions
