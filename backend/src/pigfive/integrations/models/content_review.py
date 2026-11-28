from pigfive.agent.agents.content_reviewer import RemoteContentReviewerAdapter
from pigfive.integrations.models.provider_admission import provider_admission_from_settings
from pigfive.settings import Settings


def build_content_reviewer_adapter(settings: Settings) -> RemoteContentReviewerAdapter | None:
    if not settings.enable_remote_model_calls or settings.model_adapter == "deterministic_fixture":
        return None
    admission = provider_admission_from_settings(settings)
    model_override = settings.model_operation_overrides.get("personalized_content_review")
    if settings.model_adapter == "ollama":
        return RemoteContentReviewerAdapter(
            provider="ollama",
            base_url=settings.ollama_base_url,
            model=model_override or settings.ollama_chat_model,
            api_key=None,
            estimated_cost_usd=settings.model_estimated_cost_usd,
            max_tokens=settings.content_review_max_tokens,
            timeout_seconds=settings.content_review_timeout_seconds,
            provider_admission=admission,
            ollama_context_tokens=settings.ollama_context_tokens,
            compact_report=settings.personalized_compact_prompts_enabled,
        )
    if settings.model_adapter == "deepseek":
        return RemoteContentReviewerAdapter(
            provider="deepseek",
            base_url=settings.deepseek_base_url,
            model=model_override or settings.deepseek_chat_model,
            api_key=(
                settings.deepseek_api_key.get_secret_value() if settings.deepseek_api_key else None
            ),
            estimated_cost_usd=settings.model_estimated_cost_usd,
            max_tokens=settings.content_review_max_tokens,
            timeout_seconds=settings.content_review_timeout_seconds,
            provider_admission=admission,
            compact_report=settings.personalized_compact_prompts_enabled,
        )
    if settings.model_adapter == "longcat":
        return RemoteContentReviewerAdapter(
            provider="longcat",
            base_url=settings.longcat_base_url,
            model=model_override or settings.longcat_chat_model,
            api_key=(
                settings.longcat_api_key.get_secret_value() if settings.longcat_api_key else None
            ),
            estimated_cost_usd=settings.model_estimated_cost_usd,
            max_tokens=settings.content_review_max_tokens,
            timeout_seconds=settings.content_review_timeout_seconds,
            provider_admission=admission,
            compact_report=settings.personalized_compact_prompts_enabled,
        )
    return None
