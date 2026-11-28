"""Measure the eager component answer, the deferred answer and each optional expansion."""

import argparse
import asyncio
import json
import os
from dataclasses import asdict, replace
from decimal import Decimal

from pigfive.agent.policies.budget import ModelBudget
from pigfive.agent.runtime.model import AnnotationAnalysisGateway, AnnotationAnalysisRequest
from pigfive.agent.runtime.provider_usage import capture_review_attempts
from pigfive.integrations.models.model_adapters import RemoteAnnotationAnalysisAdapter
from pigfive.settings import Settings, get_settings

SENTENCE = "Although the library was closing, Mei stayed to help a visitor."


async def compare(model: str) -> None:
    gateway = AnnotationAnalysisGateway(
        RemoteAnnotationAnalysisAdapter(
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model=model,
            api_key=None,
            estimated_cost_usd=Decimal(0),
            max_tokens=2400,
            timeout_seconds=180,
            ollama_context_tokens=Settings.model_fields["ollama_context_tokens"].default,
        ),
        timeout_seconds=180,
        allow_remote=True,
    )
    budget = ModelBudget(0, Decimal(0), 4, Decimal(1))
    request = AnnotationAnalysisRequest(
        task_id="eval_intensive",
        workflow_run_id="eval_intensive",
        content_version_id="eval_intensive",
        selected_text=SENTENCE,
        paragraph_context=SENTENCE,
        analysis_mode="intensive_reading",
        selection_scope="sentence_or_paragraph",
        learner_question="核对成分及句法。",
        fallback_focus="syntax",
        fallback_diagnosis="先分辨主句和从句各自承载的意思。",
        fallback_breakdown=("找出连接词和每个分句的谓语。",),
        fallback_next_check="核对让步从句和主句各自表达的事实。",
    )
    requests = {
        "eager_components": replace(request, intensive_module="components"),
        "deferred_components": replace(
            request,
            intensive_module="components",
            defer_intensive_details=True,
        ),
        "knowledge_cards": replace(request, intensive_detail="knowledge_cards"),
        "grammar_points": replace(request, intensive_detail="grammar_points"),
    }
    for name, trial in requests.items():
        with capture_review_attempts() as attempts:
            result = await gateway.generate(trial, budget)
        print(
            json.dumps(
                {
                    "case": name,
                    "outcome": result.outcome.value,
                    "rejection_code": result.rejection_code,
                    "map_status": result.component_map_status,
                    "card_count": len(result.knowledge_cards),
                    "grammar_point_count": len(result.grammar_points),
                    "calls": [asdict(attempt) for attempt in attempts],
                    "knowledge_cards": [
                        card.model_dump(mode="json") for card in result.knowledge_cards
                    ],
                    "grammar_points": result.grammar_points,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3.5:4b-q4_K_M")
    os.environ.update(PIGFIVE_LANGFUSE_ENABLED="false", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    get_settings.cache_clear()
    asyncio.run(compare(parser.parse_args().model))
