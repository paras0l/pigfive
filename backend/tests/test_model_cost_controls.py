import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.agent.agents.content_reviewer import (
    ContentQualityScores,
    ContentReviewRequest,
    RemoteContentReviewerAdapter,
    _parse_review_result,
)
from pigfive.agent.runtime.provider_usage import ProviderAttempt, capture_review_attempts
from pigfive.agent.runtime.usage_context import model_usage_scope
from pigfive.integrations.models import remote_model_transport
from pigfive.integrations.models.model_adapters import PersonalizedAssessmentAdapter
from pigfive.integrations.models.model_prompting import personalized_note_context
from pigfive.integrations.models.provider_attempts import record_provider_attempt
from pigfive.integrations.models.remote_model_transport import RemoteModelAdapterBase
from pigfive.materials import personalized_queue
from pigfive.materials.personalized_operations import new_material_job
from pigfive.materials.personalized_queue import _deepseek_weekday_peak
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


def test_note_context_fits_byte_budget_and_prioritizes_frozen_target() -> None:
    contexts = (
        {"kind": "grammar", "title": "文章梳理", "excerpt": "一般的阅读语境" * 29},
        {
            "kind": "grammar",
            "title": "clause.adverbial.concession.although.v1",
            "excerpt": "让步" * 86,
        },
    )
    source, titles = personalized_note_context(
        contexts,
        required_grammar_targets=[
            "clause.adverbial.concession.although.v1; required_anchor=although"
        ],
        byte_budget=700,
    )

    assert len(source.encode()) <= 700
    assert titles == {contexts[1]["title"]}
    assert json.loads(source)[0]["excerpt"] == contexts[1]["excerpt"]


@pytest.mark.asyncio
async def test_provider_retry_records_attempts_and_uses_operation_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[ProviderAttempt] = []
    usage = []
    requested_models = []

    async def record_attempt(attempt: ProviderAttempt) -> None:
        attempts.append(attempt)

    async def record_usage(**event: object) -> None:
        usage.append(event)

    def handle(request: httpx2.Request) -> httpx2.Response:
        requested_models.append(json.loads(request.content)["model"])
        if len(requested_models) == 1:
            return httpx2.Response(503)
        return httpx2.Response(
            200,
            json={
                "model": "resolved-model",
                "message": {"content": '{"answer": 1}'},
                "prompt_eval_count": 120,
                "eval_count": 10,
                "prompt_eval_duration": 12_000_000,
                "eval_duration": 50_000_000,
            },
        )

    monkeypatch.setattr(remote_model_transport, "record_provider_attempt", record_attempt)
    monkeypatch.setattr(remote_model_transport, "record_model_usage", record_usage)
    adapter = RemoteModelAdapterBase(
        provider="ollama",
        base_url="http://provider.invalid",
        model="default-model",
        api_key=None,
        estimated_cost_usd=Decimal("0.02"),
        max_tokens=600,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
        model_operation_overrides={"repair": "small-model", "repair_retry": "stronger-model"},
    )

    response = await adapter._generate_payload(
        {"model": "default-model", "messages": []},
        trace_metadata={"operation": "repair"},
        model_route="repair_retry",
    )

    assert response.payload == {"answer": 1}
    assert requested_models == ["stronger-model", "stronger-model"]
    assert [(attempt.attempt_number, attempt.outcome) for attempt in attempts] == [
        (1, "http_error"),
        (2, "response"),
    ]
    assert attempts[0].usage.input_tokens is None
    assert attempts[1].usage.prompt_eval_duration_ns == 12_000_000
    assert attempts[1].usage.eval_duration_ns == 50_000_000
    assert usage[0]["model"] == "resolved-model"
    assert usage[0]["requested_model"] == "stronger-model"
    assert usage[0]["input_tokens"] == 120


@pytest.mark.parametrize("compact_report", [False, True])
def test_review_records_provider_usage_for_a_rejected_response(compact_report: bool) -> None:
    reading_question_guidance = {
        "allowed_question_types": ["detail_comprehension", "vocabulary_in_context"],
        "allowed_difficulty_tiers": ["foundation", "standard"],
        "preferred_question_types": ["vocabulary_in_context"],
    }
    grammar_targets = [
        {
            "construction_id": "clause.nominal.whether_if.v1",
            "target_facets": ["form"],
            "task_strategies": ["identify_span", "reconstruct"],
        }
    ]

    def handle(request: httpx2.Request) -> httpx2.Response:
        messages = json.loads(request.content)["messages"]
        system_prompt = messages[0]["content"]
        assert ("summary 用一句话" in system_prompt) is compact_report
        assert "approve 仅用于所有分数至少4" in system_prompt
        user_prompt = messages[1]["content"]
        assert json.dumps(reading_question_guidance) in user_prompt
        assert json.dumps(grammar_targets) in user_prompt
        assert "只有 relation_choice 需要选项" in user_prompt
        return httpx2.Response(
            200,
            json={
                "model": "review-model-id",
                "choices": [{"message": {"content": '{"bad": true}'}}],
                "usage": {"prompt_tokens": 701, "completion_tokens": 30},
            },
        )

    adapter = RemoteContentReviewerAdapter(
        provider="deepseek",
        base_url="https://provider.invalid",
        model="review-model",
        api_key="fake-key",
        estimated_cost_usd=Decimal("0.02"),
        max_tokens=1800,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
        compact_report=compact_report,
    )

    request = ContentReviewRequest(
        "matched_reading",
        {
            "grammar_targets": grammar_targets,
            "reading_question_guidance": reading_question_guidance,
        },
        {},
    )
    with capture_review_attempts() as attempts, pytest.raises(ValueError):
        adapter.review(request)

    assert len(attempts) == 1
    assert attempts[0].outcome == "invalid_response"
    assert attempts[0].usage.input_tokens == 701
    assert attempts[0].usage.output_tokens == 30
    assert attempts[0].usage.model == "review-model-id"


@pytest.mark.parametrize(
    ("last_type", "evidence_score", "diversity_score", "may_publish"),
    [
        ("vocabulary_in_context", 4, 5, True),
        ("inference", 4, 3, False),
        ("vocabulary_in_context", 3, 5, False),
    ],
)
def test_reading_review_uses_operations_without_requiring_a_fixed_question_mix(
    last_type: str, evidence_score: int, diversity_score: int, may_publish: bool
) -> None:
    question_bank = [
        {"question_type": "main_idea", "evidence_quote": "The story returns to saving energy."},
        {"question_type": "detail_comprehension", "evidence_quote": "They arrived on Tuesday."},
        {"question_type": last_type, "evidence_quote": "The reservoir was nearly empty."},
    ]
    scores = dict.fromkeys(ContentQualityScores.model_fields, 4)
    scores.pop("question_diversity")
    scores["evidence_grounding"] = evidence_score
    result = _parse_review_result(
        json.dumps(
            {
                "verdict": "approve",
                "scores": scores,
                "summary": "The remaining dimensions have been reviewed.",
                "limitations": ["Evidence refers to the supplied article."],
                "question_operations": [
                    {
                        "question_index": 0,
                        "operation": "main_idea",
                        "reason": "Synthesize the text.",
                    },
                    {
                        "question_index": 1,
                        "operation": "detail_comprehension",
                        "reason": "Read the day they arrived.",
                    },
                    {
                        "question_index": 2,
                        "operation": "vocabulary_in_context",
                        "reason": "Use the sentence to interpret the word.",
                    },
                ],
            }
        ),
        question_bank=question_bank,
    )
    assert result.scores.question_diversity == diversity_score
    assert result.passes_release_gate() is may_publish


@pytest.mark.asyncio
async def test_assessment_objective_compaction_is_opt_in() -> None:
    seen = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        payload = json.loads(request.content)
        assert next(iter(payload["format"]["properties"])) == "grammar_annotations"
        question = payload["format"]["$defs"]["PersonalizedQuestionOutput"]["properties"]
        assert list(question)[:2] == ["evidence_paragraph_index", "evidence_quote"]
        assert question["difficulty_tier"]["enum"] == ["foundation", "standard"]
        assert "vocabulary_in_context" in question["question_type"]["enum"]
        option = payload["format"]["$defs"]["PersonalizedQuestionOptionOutput"]
        assert "error_mechanism" in option["required"]
        grammar = payload["format"]["$defs"]["PersonalizedGrammarOutput"]
        assert "task_kind" in grammar["required"]
        properties = grammar["properties"]
        assert properties["task_kind"]["enum"] == ["identify_span", "reconstruct"]
        assert properties["target_facets"]["items"]["enum"] == ["form"]
        assert properties["options"]["maxItems"] == 0
        prompt = payload["messages"][-1]["content"]
        after_opening_tag = prompt.partition("<objective_bundle>")[2]
        seen.append(json.loads(after_opening_tag.partition("</objective_bundle>")[0]))
        return httpx2.Response(200, json={"message": {"content": "{}"}})

    objective = {
        "objective_bundle_id": "bundle-test",
        "learner_id": "learner-test",
        "reading_question_guidance": {
            "allowed_difficulty_tiers": ["foundation", "standard"],
            "preferred_question_types": ["vocabulary_in_context"],
        },
        "target_grammar_structures": [
            {
                "construction_id": "clause.nominal.whether_if.v1",
                "target_facets": ["form"],
                "task_strategies": ["identify_span", "reconstruct"],
            }
        ],
    }
    adapter = PersonalizedAssessmentAdapter(
        provider="ollama",
        base_url="http://provider.invalid",
        model="fixture-model",
        api_key=None,
        estimated_cost_usd=Decimal(0),
        max_tokens=2600,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
    )
    arguments = {
        "title": "Test article",
        "paragraphs": ["A library opened later."],
        "objective_bundle": objective,
    }
    await adapter.generate(**arguments)
    await adapter.generate(**arguments, compact_objective=True)

    assert seen == [
        objective,
        {
            "target_grammar_structures": objective["target_grammar_structures"],
            "reading_question_guidance": objective["reading_question_guidance"],
        },
    ]


@pytest.mark.parametrize(
    ("day", "hour", "peak"),
    [
        (23, 0, False),
        (23, 1, True),
        (23, 3, True),
        (23, 4, False),
        (23, 6, True),
        (23, 9, True),
        (23, 10, False),
        (28, 7, False),
    ],
)
def test_off_peak_window_boundaries(day: int, hour: int, peak: bool) -> None:
    assert _deepseek_weekday_peak(datetime(2026, 11, day, hour, tzinfo=UTC)) is peak


@pytest.mark.integration
@pytest.mark.asyncio
async def test_deepseek_peak_delays_automatic_jobs_without_blocking_interactive_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires a migrated *_test database")
    await dispose_engine()
    get_settings.cache_clear()
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_MODEL_ADAPTER", "deepseek")
    monkeypatch.setenv("PIGFIVE_ENABLE_REMOTE_MODEL_CALLS", "true")
    monkeypatch.setenv("PIGFIVE_DEEPSEEK_OFF_PEAK_AUTOMATIC_REVIEWS", "true")
    learner = uuid4().hex
    manual_id, automatic_id = (f"training_material_{uuid4().hex}" for _ in range(2))
    now = datetime(2026, 11, 23, 3, tzinfo=UTC)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(personalized_queue, "datetime", FixedClock)
    jobs = tables.personalized_training_materials
    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.learners.insert().values(
                    learner_id=learner,
                    nickname="Scheduling test",
                    email=f"{learner}@example.invalid",
                    invite_code=learner,
                    created_at=now,
                    updated_at=now,
                )
            )
            for material_id, origin in (
                (manual_id, "learner_generated"),
                (automatic_id, "automatic_due"),
            ):
                await connection.execute(
                    jobs.insert().values(
                        **new_material_job(
                            material_id=material_id,
                            learner_id=learner,
                            title="Scheduling test",
                            paragraphs=[],
                            focus_points=[],
                            goal="Test review scheduling",
                            origin=origin,
                            now=now,
                        )
                    )
                )

        assert (
            await personalized_queue._claim_personalized_material(
                worker_id="cost-test", material_id=automatic_id
            )
            is None
        )
        claim = await personalized_queue._claim_personalized_material(
            worker_id="cost-test", material_id=manual_id
        )
        assert claim is not None and claim["material_id"] == manual_id
        now = now.replace(hour=4)
        claim = await personalized_queue._claim_personalized_material(
            worker_id="cost-test", material_id=automatic_id
        )
        assert claim is not None and claim["material_id"] == automatic_id
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(jobs.delete().where(jobs.c.learner_id == learner))
            await connection.execute(
                tables.learners.delete().where(tables.learners.c.learner_id == learner)
            )
        await dispose_engine()
        get_settings.cache_clear()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_provider_attempts_persist_retries_independently_of_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires a migrated *_test database")
    await dispose_engine()
    get_settings.cache_clear()
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    workflow = uuid4().hex
    attempts = tables.model_provider_attempts
    try:
        with model_usage_scope(workflow, invocation_key="same-invocation"):
            await record_provider_attempt(
                ProviderAttempt("ollama", "small", "questions", outcome="transport_error")
            )
            success = ProviderAttempt("ollama", "small", "questions", 2, outcome="response")
            success.read_response({"prompt_eval_count": 25, "eval_count": 10})
            await record_provider_attempt(success)
        async with get_engine().connect() as connection:
            result = await connection.execute(
                sa.select(attempts.c.outcome, attempts.c.usage)
                .where(attempts.c.workflow_run_id == workflow)
                .order_by(attempts.c.attempt_number)
            )
            assert result.all() == [
                ("transport_error", {}),
                ("response", {"input_tokens": 25, "output_tokens": 10}),
            ]
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(
                attempts.delete().where(attempts.c.workflow_run_id == workflow)
            )
        await dispose_engine()
        get_settings.cache_clear()
