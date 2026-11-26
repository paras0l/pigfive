"""Provider-wide admission port shared by synchronous and asynchronous model callers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(eq=False, slots=True)
class ProviderAdmissionRejected(RuntimeError):
    reason_code: str
    retry_after_ms: int | None = None


class ProviderAdmissionUnavailable(RuntimeError):
    pass


class ProviderAdmissionPort(Protocol):
    def admit(self, *, provider: str, model: str) -> None: ...

    def record_failure(self, *, provider: str, model: str, reason_code: str) -> None: ...


class NoopProviderAdmission:
    def admit(self, *, provider: str, model: str) -> None:
        del provider, model

    def record_failure(self, *, provider: str, model: str, reason_code: str) -> None:
        del provider, model, reason_code


__all__ = [
    "NoopProviderAdmission",
    "ProviderAdmissionPort",
    "ProviderAdmissionRejected",
    "ProviderAdmissionUnavailable",
]
