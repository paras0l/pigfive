import os
import socket
from datetime import timedelta

from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    ProviderBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)

MAX_GENERATION_ATTEMPTS = 3

GENERATION_LEASE = timedelta(minutes=3)


class MaterialLeaseLostError(RuntimeError):
    pass


def _model_balance_failure(exc: Exception) -> tuple[str, str] | None:
    if isinstance(exc, WorkflowTokenBudgetExceededError):
        return (
            "WORKFLOW_TOKEN_BUDGET_EXHAUSTED",
            "这轮材料生成已达到用量上限。你可以手动重新生成。",
        )
    if isinstance(exc, ProviderBalanceInsufficientError):
        return (
            "MODEL_PROVIDER_BALANCE_INSUFFICIENT",
            "当前模型供应商余额不足, 请切换模型或恢复额度后重试。",
        )
    if isinstance(exc, LearnerBalanceInsufficientError):
        return (
            "LEARNER_MODEL_BALANCE_INSUFFICIENT",
            "你的模型词元额度已用完, 请等待额度重置或联系管理员。",
        )
    return None


def _worker_identity() -> str:
    return f"personalized:{socket.gethostname()}:{os.getpid()}"
