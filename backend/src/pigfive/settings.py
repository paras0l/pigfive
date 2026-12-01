from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, PrivateAttr, SecretStr, StringConstraints, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RESOURCE_ROOT = Path(__file__).with_name("resources")
if not RESOURCE_ROOT.is_dir():
    RESOURCE_ROOT = PROJECT_ROOT / "backend" / "resources"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_prefix="PIGFIVE_",
        extra="ignore",
        case_sensitive=False,
    )

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    timezone: str = "Asia/Shanghai"
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://pigfive:pigfive_local_dev@127.0.0.1:5545/pigfive"
    )
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    provider_rate_limit_enabled: bool = False
    provider_requests_per_minute: int = Field(default=60, ge=1, le=10_000)
    provider_cooldown_seconds: int = Field(default=10, ge=1, le=300)
    provider_admission_fail_closed: bool = True
    learner_identity_adapter: Literal["synthetic", "session"] = "session"
    control_token: SecretStr | None = None

    session_cookie_name: str = "pigfive_session"
    session_ttl_seconds: int = 60 * 60 * 24 * 30
    bootstrap_invite_code: SecretStr = SecretStr(
        "PIGFIVE-LOCAL-FIRST",
    )
    email_delivery_mode: Literal["console", "smtp"] = "smtp"
    email_verification_secret: SecretStr = SecretStr(
        "local-email-verification-secret-change-me",
    )
    experience_code_secret: SecretStr = SecretStr(
        "local-experience-code-secret-change-me",
    )
    email_verification_code_ttl_seconds: int = 600
    email_verification_token_ttl_seconds: int = 600
    email_verification_resend_seconds: int = 60
    email_verification_max_attempts: int = 5
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_address: str | None = None
    smtp_starttls: bool = True
    smtp_use_ssl: bool | None = None

    model_adapter: Literal["auto", "deterministic_fixture", "ollama", "deepseek", "longcat"] = (
        "deterministic_fixture"
    )
    model_operation_overrides: dict[
        str, Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    ] = Field(default_factory=dict)
    enable_remote_model_calls: bool | None = None
    _remote_model_calls_blocked: bool = PrivateAttr(default=False)
    model_timeout_seconds: int = 20
    model_max_tokens_per_workflow: int = Field(default=120_000, ge=1)
    model_estimated_cost_usd: Decimal = Decimal("0.02")
    model_max_tokens: int = 900
    annotation_analysis_timeout_seconds: int = Field(default=90, ge=1, le=285)
    annotation_analysis_max_tokens: int = 2600
    annotation_analysis_module_parallelism: int | None = Field(default=None, ge=1, le=2)
    annotation_analysis_defer_intensive_details: bool = False
    markmap_mcp_entrypoint: Path = (
        PROJECT_ROOT / "node_modules" / "@jinzcdev" / "markmap-mcp-server" / "build" / "index.js"
    )
    annotation_analysis_max_calls_per_slice: int = 20
    annotation_analysis_max_cost_usd_per_slice: Decimal = Decimal("1.00")
    content_generation_timeout_seconds: int = 180
    content_generation_max_tokens: int = 16000
    content_review_timeout_seconds: int = 180
    content_review_max_tokens: int = 8000
    personalized_compact_prompts_enabled: bool = False
    content_worker_poll_seconds: float = 2.0
    level_assessment_execution_mode: Literal[
        "explicit_state_machine", "shadow", "primary_write"
    ] = "explicit_state_machine"
    level_assessment_release_report_path: str | None = None
    level_assessment_release_report_hash: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    level_assessment_agent_version: str = "level_assessment_agent.v1"
    level_assessment_graph_version: str = "level_assessment.v1"
    level_assessment_tool_version: str = "measurement_bundle.v1"
    level_assessment_policy_version: str = "anchored_heuristic_v1"
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "gemma4:e2b"
    ollama_context_tokens: int = Field(default=12288, ge=2048)
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_api_key: SecretStr | None = None
    deepseek_chat_model: str = "deepseek-flash"
    deepseek_off_peak_automatic_reviews: bool = False
    longcat_base_url: str = "https://api.longcat.chat/openai"
    longcat_api_key: SecretStr | None = None
    longcat_chat_model: str = "LongCat-2.0"
    langfuse_enabled: bool = False
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "http://localhost:3100"
    langfuse_external_url: str = "http://localhost:3100"
    langfuse_project_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]+$")
    langfuse_environment: str = "development"
    learner_usage_token_limit: int = Field(default=1_000_000, ge=1)
    guest_usage_token_limit: int = Field(default=50_000, ge=1)
    learner_usage_usd_to_cny_rate: Decimal = Field(default=Decimal("6.7928"), gt=0)
    content_manifest: str = str(RESOURCE_ROOT / "content" / "manifest.json")
    min_content_rights_status: Literal["eligible_dev", "eligible_pilot", "eligible_release"] = (
        "eligible_dev"
    )
    # Docker services use the local host bridge.  `obsidian_cli` is retained for
    # source installs where the API itself runs on the desktop host.
    knowledge_vault_adapter: Literal["disabled", "obsidian_bridge", "obsidian_cli"] = "disabled"
    obsidian_cli_command: str = "obsidian"
    obsidian_vault_name: str | None = None
    obsidian_managed_directory: str = "pigfive"
    obsidian_cli_timeout_seconds: int = 15
    obsidian_bridge_url: str = "http://host.docker.internal:8787"
    obsidian_bridge_token: SecretStr | None = None

    @property
    def langfuse_configured(self) -> bool:
        return bool(self.langfuse_enabled and self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def langfuse_dashboard_url(self) -> str | None:
        if not self.langfuse_configured:
            return None
        try:
            base = urlsplit(self.langfuse_external_url)
            port = base.port
        except ValueError:
            return None
        if (
            base.scheme not in {"http", "https"}
            or not base.hostname
            or base.username is not None
            or port == 0
            or "\\" in base.netloc
            or any(character.isspace() for character in base.netloc)
        ):
            return None
        return base._replace(query="", fragment="").geturl()

    @property
    def langfuse_traces_url(self) -> str | None:
        base = self.langfuse_dashboard_url
        if base is None or self.langfuse_project_id is None:
            return None
        return f"{base.rstrip('/')}/project/{self.langfuse_project_id}/traces"

    @property
    def remote_model_calls_blocked(self) -> bool:
        return self._remote_model_calls_blocked

    @model_validator(mode="after")
    def resolve_remote_default_and_prevent_unsafe_production(self) -> Self:
        if self.model_adapter == "auto":
            if self.deepseek_api_key:
                self.model_adapter = "deepseek"
            elif self.longcat_api_key:
                self.model_adapter = "longcat"
            else:
                self.model_adapter = "ollama"
        self._remote_model_calls_blocked = self.enable_remote_model_calls is False
        if self.enable_remote_model_calls is None:
            self.enable_remote_model_calls = self.model_adapter != "deterministic_fixture"
        if self.env != "production":
            return self
        unsafe = [
            self.learner_identity_adapter != "session",
            self.model_adapter == "deterministic_fixture",
            not self.enable_remote_model_calls,
            self.min_content_rights_status != "eligible_release",
            self.email_delivery_mode != "smtp",
            not (self.smtp_host and self.smtp_host.strip()),
            not (self.smtp_from_address and self.smtp_from_address.strip()),
            self.email_verification_secret.get_secret_value()
            == "local-email-verification-secret-change-me",
            self.experience_code_secret.get_secret_value()
            == "local-experience-code-secret-change-me",
            self.bootstrap_invite_code.get_secret_value() == "PIGFIVE-LOCAL-FIRST",
        ]
        if any(unsafe):
            raise ValueError(
                "production cannot use synthetic identities and requires a remote model, "
                "release content, SMTP, and non-default auth secrets"
            )
        return self


_settings_context: ContextVar[Settings | None] = ContextVar("settings_context", default=None)


class _SettingsProvider:
    @staticmethod
    @lru_cache(maxsize=1)
    def environment() -> Settings:
        return Settings()

    def __call__(self) -> Settings:
        return _settings_context.get() or self.environment()

    def cache_clear(self) -> None:
        self.environment.cache_clear()

    @contextmanager
    def scoped(self, settings: Settings) -> Iterator[None]:
        token = _settings_context.set(settings)
        try:
            yield
        finally:
            _settings_context.reset(token)


get_settings = _SettingsProvider()
