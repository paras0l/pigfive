"""Redis adapter for cross-process model-provider rate admission and cooldown."""

from __future__ import annotations

from hashlib import sha256
from threading import Lock
from typing import Any

from pigfive.agent.runtime.provider_admission import (
    NoopProviderAdmission,
    ProviderAdmissionPort,
    ProviderAdmissionRejected,
    ProviderAdmissionUnavailable,
)
from pigfive.settings import Settings

_ADMIT_SCRIPT = """
local cooldown_ttl = redis.call('PTTL', KEYS[2])
if cooldown_ttl > 0 then
  return {-1, cooldown_ttl}
end
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
local window_ttl = redis.call('PTTL', KEYS[1])
if count > tonumber(ARGV[1]) then
  return {0, window_ttl}
end
return {1, window_ttl}
"""


class RedisProviderAdmission:
    def __init__(
        self,
        client: Any,
        *,
        requests_per_minute: int,
        cooldown_seconds: int,
        fail_closed: bool,
    ) -> None:
        self._client = client
        self._requests_per_minute = requests_per_minute
        self._cooldown_ms = cooldown_seconds * 1000
        self._fail_closed = fail_closed

    def admit(self, *, provider: str, model: str) -> None:
        window_key, cooldown_key = _keys(provider, model)
        try:
            raw = self._client.eval(
                _ADMIT_SCRIPT,
                2,
                window_key,
                cooldown_key,
                self._requests_per_minute,
                60_000,
            )
            result = list(raw)
            decision = int(result[0])
            retry_after_ms = max(0, int(result[1]))
        except Exception as exc:
            if self._fail_closed:
                raise ProviderAdmissionUnavailable("provider_admission_store_unavailable") from exc
            return
        if decision == -1:
            raise ProviderAdmissionRejected("provider_cooldown_active", retry_after_ms)
        if decision == 0:
            raise ProviderAdmissionRejected("provider_rate_limited", retry_after_ms)

    def record_failure(self, *, provider: str, model: str, reason_code: str) -> None:
        if reason_code not in {"provider_rate_limited", "provider_server_error"}:
            return
        _, cooldown_key = _keys(provider, model)
        try:
            self._client.set(cooldown_key, "1", px=self._cooldown_ms, nx=True)
        except Exception as exc:
            if self._fail_closed:
                raise ProviderAdmissionUnavailable("provider_admission_store_unavailable") from exc

    def close(self) -> None:
        self._client.close()


_lock = Lock()
_cached_key: tuple[str, int, int, bool] | None = None
_cached_admission: ProviderAdmissionPort = NoopProviderAdmission()


def provider_admission_from_settings(settings: Settings) -> ProviderAdmissionPort:
    if not settings.provider_rate_limit_enabled:
        return NoopProviderAdmission()
    redis_url = settings.redis_url.get_secret_value()
    key = (
        redis_url,
        settings.provider_requests_per_minute,
        settings.provider_cooldown_seconds,
        settings.provider_admission_fail_closed,
    )
    global _cached_key, _cached_admission
    with _lock:
        if key == _cached_key:
            return _cached_admission
        _close(_cached_admission)
        from redis import Redis

        _cached_admission = RedisProviderAdmission(
            Redis.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            ),
            requests_per_minute=settings.provider_requests_per_minute,
            cooldown_seconds=settings.provider_cooldown_seconds,
            fail_closed=settings.provider_admission_fail_closed,
        )
        _cached_key = key
        return _cached_admission


def shutdown_provider_admission() -> None:
    global _cached_key, _cached_admission
    with _lock:
        _close(_cached_admission)
        _cached_key = None
        _cached_admission = NoopProviderAdmission()


def _keys(provider: str, model: str) -> tuple[str, str]:
    digest = sha256(f"{provider}:{model}".encode()).hexdigest()[:24]
    prefix = f"pigfive:model-admission:v1:{digest}"
    return f"{prefix}:minute", f"{prefix}:cooldown"


def _close(admission: ProviderAdmissionPort) -> None:
    close = getattr(admission, "close", None)
    if callable(close):
        close()


__all__ = [
    "RedisProviderAdmission",
    "provider_admission_from_settings",
    "shutdown_provider_admission",
]
