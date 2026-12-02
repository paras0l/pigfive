# ruff: noqa: RUF001
"""Project model evidence into the shared annotation analysis response."""

from pigfive.agent.runtime.model import AnnotationAnalysisResult, GatewayOutcome
from pigfive.reading.schemas import AnnotationAnalysisView
from pigfive.reading.sentence_notes import build_sentence_notes


def annotation_analysis_view(
    result: AnnotationAnalysisResult,
    *,
    analysis_id: str,
    learning_count: int | None = None,
    dictionary_ref: str | None = None,
    sentence_text: str | None = None,
) -> AnnotationAnalysisView:
    dictionary_only = result.reason_code == "annotation_analysis_dictionary_only" or (
        dictionary_ref is not None and result.used_fallback
    )
    if dictionary_only or result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE:
        source = "local_dictionary"
        analysis_status = "review_required" if dictionary_only else "resolved"
        provider_ref = f"dictionary:{dictionary_ref or result.prompt_version}"
        boundary_note = "词典释义可作参考。请结合原句的词性、搭配和逻辑判断具体含义。"
    elif result.outcome is GatewayOutcome.VALIDATED_MODEL:
        source = "model"
        analysis_status = "review_required"
        provider_ref = f"model:{result.adapter}:{result.prompt_version}"
        boundary_note = (
            "候选义来自本地英汉词典。本句用法由模型结合原文推断。"
            if dictionary_ref
            else "当前结果尚未经过已冻结词典或句法 Provider 验证, 只能作为分析建议；"
            "低置信度结果不会写成已确认知识。"
        )
    else:
        source = "local_fallback"
        analysis_status = "abstained"
        provider_ref = None
        boundary_note = "当前仅提供分析步骤, 未完成可靠词义或句法解析；不回答题目、不代读全文。"
        if result.selection_scope == "word_or_phrase" and result.used_remote_call:
            boundary_note = "已尝试模型分析，暂未得到可核对的词义解释。请用提供的步骤回原句自查。"
    return AnnotationAnalysisView(
        analysis_id=analysis_id,
        analysis_status=analysis_status,
        confidence=None,
        provider_ref=provider_ref,
        focus=result.focus,
        selection_scope=result.selection_scope,
        translation=result.translation,
        vocabulary_note=result.vocabulary_note,
        learning_count=learning_count,
        grammar_structure=list(result.grammar_structure),
        sentence_notes=build_sentence_notes(sentence_text, result) if sentence_text else None,
        sentence_components=[
            {
                "role": role,
                "start": start,
                "end": end,
                "text_quote": text_quote,
                "explanation": explanation,
            }
            for role, start, end, text_quote, explanation in result.sentence_components
        ],
        component_map_status=result.component_map_status,
        component_map_reason_codes=list(result.component_map_reason_codes),
        grammar_points=[
            {"text_quote": text_quote, "explanation": explanation}
            for text_quote, explanation in result.grammar_points
        ],
        collocations=[
            {"text_quote": text_quote, "explanation": explanation}
            for text_quote, explanation in result.collocations
        ],
        familiar_word_senses=[
            {"text_quote": text_quote, "explanation": explanation}
            for text_quote, explanation in result.familiar_word_senses
        ],
        translation_review=(
            result.translation_review.model_dump(mode="json")
            if result.translation_review is not None
            else None
        ),
        knowledge_cards=[card.model_dump(mode="json") for card in result.knowledge_cards],
        follow_up_answer=(
            result.follow_up_answer.model_dump(mode="json")
            if result.follow_up_answer is not None
            else None
        ),
        diagnosis=result.diagnosis,
        breakdown=list(result.breakdown),
        next_check=result.next_check,
        source=source,
        reason_code="annotation_analysis_dictionary_only"
        if dictionary_only
        else result.reason_code,
        boundary_note=boundary_note,
    )
