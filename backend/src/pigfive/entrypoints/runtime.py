from pigfive.agent.runtime.observability import LangfuseConfiguration, configure_langfuse
from pigfive.settings import get_settings


def configure_observability() -> None:
    settings = get_settings()
    configure_langfuse(
        LangfuseConfiguration(
            enabled=settings.langfuse_enabled,
            public_key=settings.langfuse_public_key.get_secret_value()
            if settings.langfuse_public_key
            else None,
            secret_key=settings.langfuse_secret_key.get_secret_value()
            if settings.langfuse_secret_key
            else None,
            base_url=settings.langfuse_base_url,
            environment=settings.langfuse_environment,
        )
    )
