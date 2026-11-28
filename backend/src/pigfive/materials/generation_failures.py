"""Stable reporting codes for current and legacy material generation events."""

import re

_EXCEPTION_REASONS = {
    "ValidationError": "schema_invalid",
    "ValueError": "contract_invalid",
    "PermissionError": "source_permission_denied",
    "TimeoutError": "operation_timeout",
    "ReadTimeout": "provider_timeout",
    "ConnectTimeout": "provider_timeout",
    "ConnectError": "provider_transport_error",
    "HTTPStatusError": "provider_http_error",
    "WorkflowTokenBudgetExceededError": "workflow_token_budget_exhausted",
    "RuntimeError": "generation_runtime_error",
}


def material_failure_code(value: str | None) -> str:
    if not value:
        return "unknown"
    # Older workers saved "ExceptionType:reason:context". Never group by the
    # diagnostic text, provider message, construction ID, or question index.
    parts = value.split(":")
    exception_type = parts[0]
    if exception_type == "ModelProviderRequestError" and len(parts) >= 4:
        code = parts[3]
    elif exception_type in {"ValueError", "PermissionError", "RuntimeError"} and len(parts) > 1:
        code = parts[1]
    else:
        code = parts[0]
    if re.fullmatch(r"[A-Za-z]+(?:_[A-Za-z0-9]+)+", code) and len(code) <= 96:
        return code.lower()
    return _EXCEPTION_REASONS.get(exception_type, "unknown")
