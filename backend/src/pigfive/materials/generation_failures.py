"""Stable codes and learner messages for material generation failures."""

import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel

from pigfive.persistence import tables

MATERIAL_ISSUE_EVENTS = {
    "requested": ("generation_retry_scheduled", "lease_recovered", "note_sources_updated"),
    "generation_failed": ("generation_failed",),
    "rejected": ("semantic_review_rejected",),
}
MATERIAL_ISSUE_EVENT_TYPES = frozenset(
    event_type for event_types in MATERIAL_ISSUE_EVENTS.values() for event_type in event_types
)


class MaterialGenerationIssue(BaseModel):
    code: str
    message: str
    retry_at: datetime | None = None


_EXCEPTION_REASONS = {
    "ValidationError": "schema_invalid",
    "ValueError": "contract_invalid",
    "PermissionError": "source_permission_denied",
    "TimeoutError": "operation_timeout",
    "ReadTimeout": "provider_timeout",
    "ConnectTimeout": "provider_timeout",
    "PoolTimeout": "provider_timeout",
    "WriteTimeout": "provider_timeout",
    "ConnectError": "provider_transport_error",
    "HTTPStatusError": "provider_http_error",
    "WorkflowTokenBudgetExceededError": "workflow_token_budget_exhausted",
    "GraphVersionMismatchError": "graph_version_mismatch",
    "ProviderAdmissionUnavailable": "provider_admission_unavailable",
    "RuntimeError": "generation_runtime_error",
}

_CAUSE_MESSAGES = {
    "learner_model_balance_insufficient": "你的 AI 模型额度不足。",
    "model_provider_balance_insufficient": "AI 模型服务余额不足。",
    "workflow_token_budget_exhausted": "这份材料的生成已达到单次任务的模型用量上限。",
    "provider_timeout": "AI 模型服务响应超时。",
    "operation_timeout": "后台处理这份材料时超时。",
    "provider_rate_limited": "AI 模型服务当前请求过多。",
    "provider_cooldown_active": "AI 模型服务暂缓接收请求。",
    "provider_transport_error": "连接 AI 模型服务时出错。",
    "provider_unavailable": "AI 模型服务当前无法处理请求。",
    "model_provider_request_failed": "AI 模型服务未能完成请求。",
    "provider_request_rejected": "AI 模型服务拒绝了请求。",
    "model_response_content_missing": "AI 模型没有返回可用内容。",
    "model_response_invalid": "AI 模型返回的数据格式不符合要求。",
    "imported_article_grammar_target_unavailable": ("这篇文章里找不到能唯一定位的语法练习目标。"),
    "personalized_memory_authority_revalidation_failed": ("所选笔记的授权已变更。"),
    "article_target_invalid": "正文未能提供符合本次要求的语法练习位置。",
    "content_validation_failed": "材料未通过结构或内容校验。",
    "graph_version_mismatch": "已保存的生成进度与当前版本不兼容。",
    "quality_review_rejected": "这份材料未通过质量复核。",
    "article_review_rejected": "正文未通过质量复核。",
    "question_review_rejected": "阅读题未通过质量复核。",
    "grammar_review_rejected": "语法练习未通过质量复核。",
    "generation_lease_expired": "后台任务的执行期限已到。",
    "note_sources_updated": "笔记来源已根据当前授权更新。",
    "unknown": "现有记录无法确认这次处理失败的具体原因。",
}

_CAUSE_GROUPS = {
    "provider_rate_limited": ("provider_rate_limit",),
    "provider_cooldown_active": ("provider_cooldown",),
    "provider_transport_error": ("provider_transport",),
    "provider_unavailable": (
        "provider_server_error",
        "provider_admission_unavailable",
        "provider_admission_store_unavailable",
        "personalized_blind_review_model_unavailable",
        "model_adapter_unavailable",
    ),
    "model_provider_request_failed": ("provider_http_error", "provider_http"),
    "model_response_invalid": (
        "model_output_json_invalid",
        "model_response_json_invalid",
        "model_response_must_be_an_object",
        "model_response_choices_missing",
    ),
    "article_target_invalid": (
        "personalized_article_grammar_target_missing",
        "personalized_article_grammar_target_not_unique",
    ),
    "content_validation_failed": (
        "schema_invalid",
        "contract_invalid",
        "personalized_paragraph_duplicate",
        "personalized_source_titles_invalid",
        "personalized_question_contract_invalid",
        "personalized_grammar_contract_invalid",
        "personalized_assessment_component_fallback_exhausted",
        "personalized_assessment_grammar_targets_mismatch",
    ),
}
_REASON_CATEGORIES = {reason: reason for reason in _CAUSE_MESSAGES if reason != "unknown"} | {
    reason: group for group, reasons in _CAUSE_GROUPS.items() for reason in reasons
}
_REVIEW_CATEGORIES = {
    "article_coherence_failed": "article_review_rejected",
    "article_target_coverage_failed": "article_review_rejected",
    "question_not_answerable": "question_review_rejected",
    "answer_evidence_mismatch": "question_review_rejected",
    "multiple_valid_options": "question_review_rejected",
    "distractor_not_plausible": "question_review_rejected",
    "hint_leaks_answer": "question_review_rejected",
    "grammar_parse_low_confidence": "grammar_review_rejected",
    "grammar_span_invalid": "grammar_review_rejected",
}
_RETRY_GUIDANCE = {
    "learner_model_balance_insufficient": "请联系管理员调整或重置额度后重试。",
    "model_provider_balance_insufficient": "请联系管理员处理后重试。",
    "workflow_token_budget_exhausted": "你可以新建一份材料或联系管理员检查额度。",
    "provider_request_rejected": "请联系管理员检查模型服务后重试。",
    "imported_article_grammar_target_unavailable": "请换一篇文章再导入。",
    "personalized_memory_authority_revalidation_failed": "请重新发起材料生成。",
}


def material_failure_code(value: str | None) -> str:
    if not isinstance(value, str) or not value:
        return "unknown"
    # Older workers saved "ExceptionType:reason:context". Never group by the
    # diagnostic text, provider message, construction ID, or question index.
    parts = value.split(":")
    exception_type = parts[0]
    if exception_type == "ModelProviderRequestError" and len(parts) >= 4:
        code = parts[3]
    elif len(parts) > 1 and exception_type in {
        "ValueError",
        "PermissionError",
        "RuntimeError",
        "ProviderAdmissionRejected",
    }:
        code = parts[1]
    else:
        code = parts[0]
    if re.fullmatch(r"[A-Za-z]+(?:_[A-Za-z0-9]+)+", code) and len(code) <= 96:
        return code.lower()
    return _EXCEPTION_REASONS.get(exception_type, "unknown")


def current_material_issue_event_filter() -> sa.ColumnElement[bool]:
    material = tables.personalized_training_materials.c
    event = tables.personalized_material_events.c
    event_thread = event.detail["graph_thread_id"].astext
    return sa.and_(
        event.event_type.in_(MATERIAL_ISSUE_EVENT_TYPES),
        event.occurred_at == material.updated_at,
        sa.or_(event_thread.is_(None), event_thread == material.graph_thread_id),
    )


def current_material_issue_event(
    material: Mapping[str, Any], events: Iterable[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """Only project events committed with the current task state, including legacy events."""
    event_types = MATERIAL_ISSUE_EVENTS.get(material["status"], ())
    return max(
        (
            event
            for event in events
            if event["event_type"] in event_types
            and event["occurred_at"] == material["updated_at"]
            and event["detail"].get("graph_thread_id") in (None, material["graph_thread_id"])
        ),
        key=lambda event: event.get("event_id", 0),
        default=None,
    )


def material_generation_issue(
    material: Mapping[str, Any], event: Mapping[str, Any] | None
) -> MaterialGenerationIssue | None:
    status = material["status"]
    if status not in MATERIAL_ISSUE_EVENTS:
        return None

    detail = event["detail"] if event is not None else {}
    event_type = event["event_type"] if event is not None else None
    error_code = detail.get("error_code") or material["generation_error_code"]
    reason = material_failure_code(detail.get("reason_code"))
    retry_at = material["next_generation_attempt_at"] if status == "requested" else None
    if status == "requested" and (retry_at is None or (event is None and not error_code)):
        return None

    if status == "rejected":
        code = _REVIEW_CATEGORIES.get(reason, "quality_review_rejected")
    elif event_type == "lease_recovered":
        code = "generation_lease_expired"
    elif event_type == "note_sources_updated":
        code = "note_sources_updated"
    else:
        code = (
            _REASON_CATEGORIES.get(reason)
            or _REASON_CATEGORIES.get(material_failure_code(error_code))
            or (
                "model_provider_request_failed"
                if isinstance(error_code, str)
                and error_code.startswith("ModelProviderRequestError:")
                else "unknown"
            )
        )
    if retry_at is not None:
        guidance = (
            "后台已重新排队。"
            if event_type in {"lease_recovered", "note_sources_updated"}
            else "后台已安排自动重试。"
        )
    else:
        guidance = _RETRY_GUIDANCE.get(code, "你可以重新准备。")

    return MaterialGenerationIssue(
        code=code, message=_CAUSE_MESSAGES[code] + guidance, retry_at=retry_at
    )
