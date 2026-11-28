"""Project validated annotation output into learner-safe, anchored evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unicodedata import normalize

from pigfive.agent.language.sentence_component_quality import (
    SentenceComponentAssessment,
    assess_sentence_component_map,
    requires_complete_component_map,
)


@dataclass(frozen=True, slots=True)
class AnchoredAnnotationEvidence:
    serialized: str
    component_assessment: SentenceComponentAssessment
    grammar_points: tuple[tuple[str, str], ...]
    collocations: tuple[tuple[str, str], ...]
    familiar_word_senses: tuple[tuple[str, str], ...]
    translation_review: Any | None
    knowledge_cards: tuple[Any, ...]
    follow_up_answer: Any | None


def component_map_repair_instruction(
    *,
    selected_text: str,
    analysis_mode: str,
    selection_scope: str,
    output: Any,
) -> str | None:
    """Return one deterministic semantic repair prompt, if the map needs it."""

    issue_kinds = (
        tuple(item.kind for item in output.translation_review.issues)
        if output.translation_review is not None
        else ()
    )
    assessment = assess_sentence_component_map(
        selected_text,
        output.sentence_components,
        require_complete=requires_complete_component_map(
            analysis_mode=analysis_mode,
            selection_scope=selection_scope,
            focus=output.focus,
            translation_issue_kinds=issue_kinds,
            raw_component_count=len(output.sentence_components),
        ),
    )
    return assessment.repair_instruction() if assessment.should_repair else None


def project_annotation_output_evidence(
    *,
    selected_text: str,
    analysis_mode: str,
    selection_scope: str,
    output: Any,
    require_component_map: bool | None = None,
    learner_translation: str | None = None,
) -> AnchoredAnnotationEvidence:
    """Apply all final display gates after the model payload passes its schema."""

    issue_kinds = (
        tuple(item.kind for item in output.translation_review.issues)
        if output.translation_review is not None
        else ()
    )
    component_assessment = assess_sentence_component_map(
        selected_text,
        output.sentence_components,
        require_complete=(
            requires_complete_component_map(
                analysis_mode=analysis_mode,
                selection_scope=selection_scope,
                focus=output.focus,
                translation_issue_kinds=issue_kinds,
                raw_component_count=len(output.sentence_components),
            )
            if require_component_map is None
            else require_component_map
        ),
    )
    return AnchoredAnnotationEvidence(
        serialized=_serialize_output(output),
        component_assessment=component_assessment,
        grammar_points=_anchored_insights(selected_text, output.grammar_points),
        collocations=_anchored_insights(selected_text, output.collocations),
        familiar_word_senses=_anchored_insights(selected_text, output.familiar_word_senses),
        translation_review=_anchored_translation_review(selected_text, output, learner_translation),
        knowledge_cards=tuple(
            item for item in output.knowledge_cards if item.source_quote in selected_text
        ),
        follow_up_answer=_anchored_follow_up_answer(selected_text, output),
    )


def _anchored_insights(
    selected_text: str,
    items: list[Any],
) -> tuple[tuple[str, str], ...]:
    return tuple(
        (item.text_quote, item.explanation) for item in items if item.text_quote in selected_text
    )


def translation_comparison_text(value: str | None) -> str:
    """Ignore layout and a final full stop, preserving internal punctuation and numbers."""
    return " ".join(normalize("NFC", value or "").split()).rstrip(".。").rstrip()


def _anchored_translation_review(
    selected_text: str, output: Any, learner_translation: str | None
) -> Any | None:
    review = output.translation_review
    if review is None:
        return None
    issues = []
    seen: set[tuple[str, str]] = set()
    for item in review.issues:
        if item.source_quote not in selected_text or (
            learner_translation is not None
            and item.learner_excerpt is not None
            and item.learner_excerpt not in learner_translation
        ):
            continue
        correction = (
            translation_comparison_text(item.source_quote),
            translation_comparison_text(item.suggestion),
        )
        if correction not in seen:
            seen.add(correction)
            issues.append(item)
    return review.model_copy(update={"issues": issues})


def _anchored_follow_up_answer(selected_text: str, output: Any) -> Any | None:
    answer = output.follow_up_answer
    if answer is None:
        return None
    return answer.model_copy(
        update={
            "evidence_quotes": [quote for quote in answer.evidence_quotes if quote in selected_text]
        }
    )


def _serialize_output(output: Any) -> str:
    """Create the stable hash projection before display-only filtering."""

    return "\n".join(
        [
            output.selection_scope,
            output.focus,
            output.translation or "",
            output.vocabulary_note or "",
            *output.grammar_structure,
            *(
                f"{item.role}:{item.text_quote}:{item.explanation}"
                for item in output.sentence_components
            ),
            *(f"grammar:{item.text_quote}:{item.explanation}" for item in output.grammar_points),
            *(f"collocation:{item.text_quote}:{item.explanation}" for item in output.collocations),
            *(
                f"sense:{item.text_quote}:{item.explanation}"
                for item in output.familiar_word_senses
            ),
            *(
                f"translation-issue:{item.kind}:{item.source_quote}:{item.explanation}"
                for item in (output.translation_review.issues if output.translation_review else [])
            ),
            *(
                f"knowledge:{item.category}:{item.source_quote}:{item.rule}"
                for item in output.knowledge_cards
            ),
            output.follow_up_answer.answer if output.follow_up_answer else "",
            output.diagnosis,
            *output.breakdown,
            output.next_check,
        ]
    )
