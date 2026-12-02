import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from os import environ
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.agent.agents.content_reviewer import ContentReviewRequest, ContentReviewResult
from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    imported_article_target_plan,
)
from pigfive.agent.memory.agent_working_memory import working_memory
from pigfive.agent.workflows import personalized_generation, personalized_graph
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_generation import (
    _generation_failure_reason,
    _validated_component_fallback,
)
from pigfive.agent.workflows.personalized_model_outputs import (
    BlindQuestionReviewsOutput,
    PersonalizedAssessmentOutput,
    PersonalizedQuestionBankOutput,
    PersonalizedQuestionOutput,
    PersonalizedQuestionRepairsOutput,
    PersonalizedReadingOutput,
)
from pigfive.agent.workflows.personalized_package import build_article, build_imported_article
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.materials import personalized_operations, personalized_queue
from pigfive.materials.content_quality import LearningObjectiveBundle
from pigfive.materials.generation_progress import (
    _project_progress,
    load_material_generation_progress,
)
from pigfive.materials.personalized_operations import _insert_event, new_material_job
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.materials.personalized_reading_content import has_reviewed_reading_package
from pigfive.materials.training_material_routes import _latest_generation_events, _material_view
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

_IMPORTED_TITLE = "A Shared Garden"
_QUOTED_KEYWORD = 'The editor circled the word "although" because it had been misspelled.'
_CORRECTED_PAGES = "Volunteers collected the corrected pages on Tuesday."
_REPAIRED_GRAMMAR_HINT = "Find the contrast between the guide's cost and its benefit."


class ScriptedQuestionRepair:
    def __init__(self) -> None:
        self.blind_requests: list[list[dict[str, Any]]] = []
        self.repair_requests: list[dict[str, Any]] = []
        self.bank_requests: list[dict[str, Any]] = []
        self.grammar_requests: list[dict[str, Any]] = []

    async def generate(
        self,
        *,
        title: str,
        paragraphs: list[str],
        objective_bundle: dict[str, Any],
        repair_instruction: dict[str, Any] | None = None,
        compact_objective: bool = False,
    ) -> PersonalizedAssessmentOutput:
        objective = LearningObjectiveBundle.model_validate(objective_bundle)
        material_id = objective.objective_bundle_id.removeprefix("objective_")
        imported = title == _IMPORTED_TITLE
        article = (
            build_imported_article(
                material_id=material_id,
                objective=objective,
                title=title,
                paragraphs=paragraphs,
                focus_points=[],
            )
            if imported
            else build_article(
                material_id=material_id,
                objective=objective,
                output=PersonalizedReadingOutput(
                    title=title, paragraphs=paragraphs, focus_points=["Reading practice"]
                ),
            )
        )
        draft = deterministic_assessment(article=article, objective=objective)
        if repair_instruction is not None:
            self.grammar_requests.append(repair_instruction)
            assert repair_instruction["scope"] == "grammar_annotations"
            assert repair_instruction["required_fixes"] == [
                "grammar_annotations[0].hint: Direct the learner to the specific contrast."
            ]
            draft.grammar_annotations[0] = draft.grammar_annotations[0].model_copy(
                update={"hint": _REPAIRED_GRAMMAR_HINT}
            )
        if imported:
            original = draft.questions[1].model_dump(mode="json")
            draft.questions[1] = PersonalizedQuestionOutput.model_validate(
                {
                    **original,
                    "stem": "What relationship does the sentence about the spelling express?",
                    "options": [
                        {
                            "option_id": "A",
                            "text": "A cause",
                            "error_mechanism": "reads as a reason",
                        },
                        {"option_id": "B", "text": "A concession"},
                        {
                            "option_id": "C",
                            "text": "A condition",
                            "error_mechanism": "reads as a possible condition",
                        },
                    ],
                    "answer_option_id": "B",
                    "evidence_quote": _QUOTED_KEYWORD,
                    "public_explanation": "The word in quotation marks signals a concession.",
                }
            )
        return draft

    async def repair_questions(
        self, *, request: dict[str, Any]
    ) -> PersonalizedQuestionRepairsOutput:
        self.repair_requests.append(request)
        assert set(request) == {
            "previous_question_shapes",
            "review_feedback",
            "indexed_feedback",
            "evidence_by_index",
        }
        assert request["evidence_by_index"][1]["evidence_quote"] == _CORRECTED_PAGES
        return self._replacement_detail_question()

    def _replacement_detail_question(self) -> PersonalizedQuestionRepairsOutput:
        return PersonalizedQuestionRepairsOutput.model_validate(
            {
                "questions": [
                    {
                        "question_index": 1,
                        "question_type": "detail_comprehension",
                        "difficulty_tier": "standard",
                        "stem": "On which day did the volunteers collect the corrected pages?",
                        "options": [
                            {
                                "option_id": "A",
                                "text": "Monday",
                                "error_mechanism": "moves the date earlier",
                            },
                            {
                                "option_id": "B",
                                "text": "Wednesday",
                                "error_mechanism": "moves the date later",
                            },
                            {"option_id": "C", "text": "Tuesday"},
                        ],
                        "answer_option_id": "C",
                        "hints": [
                            "Find the sentence about the volunteers.",
                            "Locate the action they performed.",
                            "Look for the time expression next to that action.",
                            "Eliminate dates that do not match the time expression.",
                        ],
                        "public_explanation": "The sentence gives the day of the collection.",
                    }
                ]
            }
        )

    async def rebuild_question_bank(
        self, *, request: dict[str, Any]
    ) -> PersonalizedQuestionBankOutput:
        self.bank_requests.append(request)
        paragraphs = request["paragraphs"]
        feedback = request["review_feedback"]
        assert feedback["scope"] == "question_bank"
        assert not any("grammar_annotations" in issue for issue in feedback["question_findings"])
        assert len(request["previous_question_shapes"]) == 3
        baseline = await self.generate(
            title=_IMPORTED_TITLE, paragraphs=paragraphs, objective_bundle=request["objective"]
        )
        (detail,) = self._replacement_detail_question().questions
        return PersonalizedQuestionBankOutput.model_validate(
            {
                "questions": [
                    baseline.questions[0].model_dump()
                    | {
                        "question_type": "main_idea",
                        "stem": "Which choice best describes what the passage follows?",
                        "options": [
                            {
                                "option_id": "A",
                                "text": "The early history of several towns.",
                                "error_mechanism": "treats the towns as the subject",
                            },
                            {"option_id": "B", "text": "A shared garden and its influence."},
                            {
                                "option_id": "C",
                                "text": "A failed attempt to find public land.",
                                "error_mechanism": "reverses the opening event",
                            },
                        ],
                    },
                    detail.model_dump(exclude={"question_index"})
                    | {"evidence_paragraph_index": 1, "evidence_quote": _CORRECTED_PAGES},
                    baseline.questions[2].model_dump()
                    | {
                        "stem": "What does the last paragraph suggest about other towns?",
                        "options": [
                            {"option_id": "A", "text": "They are open to trying the same idea."},
                            {
                                "option_id": "B",
                                "text": "They oppose shared gardens.",
                                "error_mechanism": "reverses their interest",
                            },
                            {
                                "option_id": "C",
                                "text": "They gave up after a previous trial.",
                                "error_mechanism": "invents an earlier attempt",
                            },
                        ],
                    },
                ]
            }
        )

    async def blind_review_questions(
        self, questions: list[dict[str, Any]]
    ) -> BlindQuestionReviewsOutput:
        self.blind_requests.append(questions)
        if self.bank_requests:
            assert [item["question_index"] for item in questions] == [0, 1, 2]
            assert questions[0]["evidence"] == "\n\n".join(self.bank_requests[0]["paragraphs"])
            assert questions[1]["evidence"] == _CORRECTED_PAGES
            return BlindQuestionReviewsOutput.model_validate(
                {
                    "questions": [
                        {
                            "question_index": index,
                            "supported_option_ids": [answer],
                            "reason": "The evidence independently supports exactly this option.",
                        }
                        for index, answer in enumerate(("B", "C", "A"))
                    ]
                }
            )
        (question,) = questions
        assert question["question_index"] == 1
        assert set(question) == {"question_index", "options", "stem", "evidence"}
        assert all(set(item) == {"option_id", "text"} for item in question["options"])
        after_repair = question["evidence"] == _CORRECTED_PAGES
        return BlindQuestionReviewsOutput.model_validate(
            {
                "questions": [
                    {
                        "question_index": 1,
                        "supported_option_ids": ["C" if after_repair else "A"],
                        "reason": "The evidence independently supports exactly this option.",
                    }
                ]
            }
        )


class ApprovingPackageReviewer:
    name = "ollama"
    estimated_cost_usd = Decimal("0")

    def __init__(self, *, mixed_repair: bool = False) -> None:
        self.mixed_repair = mixed_repair
        self.candidates: list[dict[str, Any]] = []

    def review(self, request: ContentReviewRequest) -> ContentReviewResult:
        self.candidates.append(request.candidate_item)
        (target,) = request.source_item["grammar_targets"]
        (grammar,) = request.candidate_item["grammar_annotations"]
        assert grammar["tested_facet"] in target["target_facets"]
        assert grammar["task_kind"] in target["task_strategies"]
        result = ContentReviewResult.model_validate(
            {
                "verdict": "approve",
                "scores": dict.fromkeys(
                    [
                        "factual_coherence",
                        "answerability",
                        "evidence_grounding",
                        "difficulty_alignment",
                        "question_diversity",
                        "hint_progression",
                        "language_quality",
                    ],
                    5,
                ),
                "summary": "The review script approved the generated assessment.",
                "limitations": ["Local scripted reviewer"],
            }
        )
        if (
            not self.mixed_repair
            or request.candidate_item["title"] != _IMPORTED_TITLE
            or request.candidate_item["question_bank"][1]["correct_answer"] == "C"
        ):
            return result
        return ContentReviewResult.model_validate(
            result.model_dump()
            | {
                "verdict": "revise",
                "summary": "The questions and a grammar hint require independent revisions.",
                "scores": result.scores.model_dump() | {"answerability": 2},
                "issues": [
                    {
                        "severity": "high",
                        "field_path": path,
                        "explanation": "The candidate does not meet the learning objective.",
                        "required_fix": fix,
                    }
                    for path, fix in [
                        *[
                            (f"question_bank[{index}].correct_answer", "Rewrite the weak question.")
                            for index in range(3)
                        ],
                        (
                            "grammar_annotations[0].hint",
                            "Direct the learner to the specific contrast.",
                        ),
                    ]
                ],
            }
        )


@pytest.mark.parametrize("invalid_component", ["question_bank", "grammar_annotations"])
def test_assessment_keeps_the_independently_valid_model_component(invalid_component: str) -> None:
    material_id = "training_material_hybrid"
    paragraphs = [
        "The town started a shared garden on an empty piece of public land.",
        "Although the soil was poor, volunteers improved it over several seasons.",
        "The garden now gives neighbors a reason to spend time outdoors together.",
    ]
    plan, _, _, _ = imported_article_target_plan(paragraphs)
    objective = build_objective_bundle(
        material_id=material_id,
        learner_id="learner_hybrid_test",
        source_asset_ids=[f"{material_id}_article"],
        goal="Determine the main purpose and meaning",
        adaptation_profile={},
        plan=plan,
    )
    article = build_imported_article(
        material_id=material_id,
        objective=objective,
        title="The Shared Garden",
        paragraphs=paragraphs,
        focus_points=[],
    )
    baseline = deterministic_assessment(article=article, objective=objective)
    draft = baseline.model_dump(mode="json")
    draft["questions"][0]["stem"] = "How does the opening establish the topic?"
    draft["grammar_annotations"][0]["explanation"] = "The first clause signals a concession."
    if invalid_component == "question_bank":
        draft["questions"][0]["stem"] = "?"
    else:
        draft["grammar_annotations"][0]["target_facets"] = []

    output, error, replaced = _validated_component_fallback(
        material_id=material_id,
        objective=objective,
        article=article,
        candidate=draft,
        repair_scope=None,
        repair_attempt=0,
        repair_issue_code=None,
    )

    assert error is not None
    assert replaced == (invalid_component,)
    if invalid_component == "question_bank":
        assert output.questions == baseline.questions
        assert (
            output.grammar_annotations[0].explanation
            == draft["grammar_annotations"][0]["explanation"]
        )
    else:
        assert output.grammar_annotations == baseline.grammar_annotations
        assert output.questions[0].stem == draft["questions"][0]["stem"]


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("repair_mode", ["none", "single", "mixed"])
async def test_legacy_imported_and_ai_articles_use_the_same_reading_package(
    monkeypatch: pytest.MonkeyPatch,
    repair_mode: str,
) -> None:
    question_repair = repair_mode != "none"
    mixed_repair = repair_mode == "mixed"
    database_url = environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("PIGFIVE_TEST_DATABASE_URL is unset")
    assert (make_url(database_url).database or "").endswith("_test")
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", database_url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_MODEL_ADAPTER", "deterministic_fixture")
    monkeypatch.setenv("PIGFIVE_ENABLE_REMOTE_MODEL_CALLS", "false")
    await dispose_engine()
    get_settings.cache_clear()

    unique = uuid4().hex
    identity = LearnerIdentity(
        learner_id=f"learner_material_test_{unique}",
        nickname="Material test",
        email=f"{unique}@pigfive.invalid",
        invite_code=unique[:8],
        account_type="registered",
    )

    async def resolve_test_identity(_: object) -> LearnerIdentity:
        return identity

    monkeypatch.setattr(apps, "resolve_request_identity", resolve_test_identity)
    if not question_repair:
        load_profile = personalized_operations.generation_level_context_for_learner
        current_level = "developing"
        initial_profile = AsyncMock()

        async def load_changing_profile(connection: Any, learner_id: str) -> dict[str, Any]:
            await initial_profile(learner_id)
            profile = await load_profile(connection, learner_id)
            return {**profile, "overall_level": current_level}

        monkeypatch.setattr(
            personalized_operations, "generation_level_context_for_learner", load_changing_profile
        )
        author = AsyncMock(wraps=personalized_generation.generate_personalized_reading)
        monkeypatch.setattr(personalized_generation, "generate_personalized_reading", author)
        original_context_rows = personalized_queue.material_context_rows
        fail_context_once = True

        async def fail_selection_history(**_: Any) -> None:
            raise RuntimeError("test selection history write failure")

        async def prepare_context(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal fail_context_once
            if fail_context_once:
                fail_context_once = False
                raise TimeoutError("temporary context preparation failure")
            return await original_context_rows(*args, **kwargs)

        monkeypatch.setattr(working_memory, "remember", fail_selection_history)
        monkeypatch.setattr(personalized_queue, "material_context_rows", prepare_context)
    original_generate_article = personalized_graph._cached_personalized_reading
    article_started = asyncio.Event()
    release_article = asyncio.Event()
    retry_article = not question_repair

    async def pause_article_generation(**kwargs: Any) -> PersonalizedReadingOutput:
        nonlocal retry_article
        article_started.set()
        await release_article.wait()
        article = await original_generate_article(**kwargs)
        if retry_article:
            retry_article = False
            raise TimeoutError("interrupted after the article model invocation was saved")
        return article

    monkeypatch.setattr(
        personalized_graph, "_cached_personalized_reading", pause_article_generation
    )
    article = [
        "The town started a shared garden on an empty piece of public land.",
        "Although the soil was poor, volunteers improved it over several seasons.",
        "The garden now gives neighbors a reason to spend time outdoors together.",
        "Several neighboring towns are now testing similar community gardens.",
    ]
    if question_repair:
        article[1] = f"{_QUOTED_KEYWORD} {_CORRECTED_PAGES}"
        article[2] = "Although the guide cost more, it helped neighbors learn to grow vegetables."
        repair_adapter = ScriptedQuestionRepair()
        reviewer = ApprovingPackageReviewer(mixed_repair=mixed_repair)
        monkeypatch.setattr(
            personalized_generation, "personalized_assessment_adapter", lambda _: repair_adapter
        )
        monkeypatch.setattr(
            personalized_graph, "personalized_assessment_adapter", lambda _: repair_adapter
        )
        monkeypatch.setattr(
            personalized_graph, "build_content_reviewer_adapter", lambda _: reviewer
        )
    jobs: list[str] = []

    async def make_retry_due(material_id: str) -> None:
        async with get_engine().begin() as connection:
            material = tables.personalized_training_materials
            await connection.execute(
                material.update()
                .where(material.c.material_id == material_id)
                .values(next_generation_attempt_at=datetime.now(UTC))
            )

    try:
        async with get_engine().begin() as connection:
            await ensure_identity_learner(connection, identity, datetime.now(UTC))

        transport = httpx2.ASGITransport(app=apps.create_learner_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            ai_response = await client.post(
                "/v1/training-materials/personalized", json={"goal": "Read English in context"}
            )
            current_level = "independent"
            legacy_id = f"training_material_{uuid4().hex}"
            legacy_job = new_material_job(
                material_id=legacy_id,
                learner_id=identity.learner_id,
                title=_IMPORTED_TITLE,
                paragraphs=article,
                focus_points=[],
                goal="Understand the article",
                origin="learner_imported",
                now=datetime.now(UTC),
            )
            assert ai_response.status_code == 202, ai_response.text
            jobs.extend((ai_response.json()["material_id"], legacy_id))
            async with get_engine().begin() as connection:
                await connection.execute(
                    tables.personalized_training_materials.insert().values(**legacy_job)
                )
            listed = await client.get("/v1/training-materials")
            assert listed.status_code == 200, listed.text
            by_id = {item["material_id"]: item for item in listed.json()}
            for body in (by_id[job_id] for job_id in jobs):
                assert body["status"] == "requested"
                assert body["source_context_count"] == 0
                assert body["generation_elapsed_ms"] is None
                progress_url = f"/v1/training-materials/{body['material_id']}/progress"
                queued = await client.get(progress_url)
                assert queued.status_code == 200, queued.text
                assert queued.json()["steps"][0]["state"] == "waiting"
                if body["source_kind"] == "agent_generated":
                    if not question_repair:
                        assert (
                            await process_personalized_material(body["material_id"]) == "requested"
                        )
                        preparation = (await client.get(progress_url)).json()
                        states = {step["id"]: step["state"] for step in preparation["steps"]}
                        assert states["prepare"] == "retrying"
                        assert states["article"] == "blocked"
                        assert preparation["generation_issue"]["code"] == "operation_timeout"
                        await make_retry_due(body["material_id"])
                    generation = asyncio.create_task(
                        process_personalized_material(body["material_id"])
                    )
                    try:
                        await asyncio.wait_for(article_started.wait(), timeout=10)
                        running = (await client.get(progress_url)).json()
                        states = {step["id"]: step["state"] for step in running["steps"]}
                        assert running["status"] == "generating"
                        assert states["prepare"] == "completed"
                        assert states["article"] == "running"
                        assert states["question"] == "blocked"
                        assert await process_personalized_material(body["material_id"]) == (
                            "generating"
                        )
                    finally:
                        release_article.set()
                        processed = await generation
                    if not question_repair:
                        assert processed == "requested"
                        retrying = (await client.get(progress_url)).json()
                        states = {step["id"]: step["state"] for step in retrying["steps"]}
                        assert states["article"] == "retrying"
                        assert states["prepare"] == "completed"
                        assert retrying["generation_issue"]["code"] == "operation_timeout"
                        assert retrying["generation_issue"]["retry_at"] is not None
                        queued_cards = (await client.get("/v1/training-materials")).json()
                        retried_card = next(
                            item
                            for item in queued_cards
                            if item["material_id"] == body["material_id"]
                        )
                        assert retried_card["failure_reason"] is None
                        assert retried_card["generation_issue"] == retrying["generation_issue"]
                        await make_retry_due(body["material_id"])
                        processed = await process_personalized_material(body["material_id"])
                        author.assert_awaited_once()
                        assert author.await_args.kwargs["adaptation_profile"]["overall_level"] == (
                            "developing"
                        )
                        initial_profile.assert_awaited_once_with(identity.learner_id)
                else:
                    assert queued.json()["steps"][2]["label"] == "整理导入原文"
                    processed = await process_personalized_material(body["material_id"])
                if processed != "ready":
                    async with get_engine().connect() as connection:
                        last_event = await connection.scalar(
                            sa.select(tables.personalized_material_events.c.detail)
                            .where(
                                tables.personalized_material_events.c.material_id
                                == body["material_id"]
                            )
                            .order_by(tables.personalized_material_events.c.occurred_at.desc())
                            .limit(1)
                        )
                    pytest.fail(f"{body['source_kind']} worker returned {processed}: {last_event}")
                finished = (await client.get(progress_url)).json()
                assert finished["status"] == "ready"
                assert finished["generation_issue"] is None
                assert finished["steps"][-1]["id"] == "publish"
                states = {step["id"]: step["state"] for step in finished["steps"]}
                expected = dict.fromkeys(
                    ("queue", "prepare", "article", "question", "language", "quality", "publish"),
                    "completed",
                )
                if question_repair and body["source_kind"] == "imported":
                    expected.update(
                        language="completed" if mixed_repair else "reused", review="skipped"
                    )
                assert states == expected

            listed = await client.get("/v1/training-materials")
            assert listed.status_code == 200
            by_id = {item["material_id"]: item for item in listed.json()}
            assert by_id[jobs[0]]["source_kind"] == "agent_generated"
            assert by_id[jobs[1]]["source_kind"] == "imported"
            assert by_id[jobs[1]]["paragraphs"] == article
            for job_id in jobs:
                assert by_id[job_id]["quality_status"] == "semantic_reviewed"
                assert by_id[job_id]["training_eligible"]
                assert by_id[job_id]["start_block_reason"] is None
                assert by_id[job_id]["generation_elapsed_ms"] >= 0

        async with get_engine().connect() as connection:
            rows = (
                (
                    await connection.execute(
                        sa.select(tables.personalized_training_materials).where(
                            tables.personalized_training_materials.c.material_id.in_(jobs)
                        )
                    )
                )
                .mappings()
                .all()
            )
            events = tables.personalized_material_events.c
            approval_events = (
                await connection.execute(
                    sa.select(events.material_id, events.occurred_at).where(
                        events.material_id.in_(jobs),
                        events.event_type == "semantic_review_approved",
                    )
                )
            ).all()
            approvals = {event.material_id: event.occurred_at for event in approval_events}
        assert len(rows) == 2
        for row in rows:
            assert has_reviewed_reading_package(row)
            generation_ms = round(
                (approvals[row["material_id"]] - row["created_at"]).total_seconds() * 1000
            )
            assert by_id[row["material_id"]]["generation_elapsed_ms"] == generation_ms
            assert len(row["question_bank"]) >= 3
            assert row["question_bank"][0]["reading_artifact_id"] == f"{row['material_id']}_article"
            assert row["grammar_annotations"][0]["analysis"]["status"] == "resolved"
            if row["source_kind"] == "imported":
                evidence = row["question_bank"][-1]["minimum_evidence"]
                assert evidence["paragraph_id"] == "personalized_p_04"
                if question_repair:
                    assert row["question_bank"][1]["correct_answer"] == "C"
                    assert row["question_bank"][1]["minimum_evidence"]["text_quote"] == (
                        _CORRECTED_PAGES
                    )
        if question_repair:
            before, after = [
                candidate
                for candidate in reviewer.candidates
                if candidate["title"] == _IMPORTED_TITLE
            ]
            assert before["question_bank"][1]["correct_answer"] == "B"
            assert before["paragraphs"] == after["paragraphs"]
            if mixed_repair:
                assert len(repair_adapter.bank_requests) == 1
                assert len(repair_adapter.grammar_requests) == 1
                assert len(repair_adapter.blind_requests) == 1
                assert not repair_adapter.repair_requests
                assert after["grammar_annotations"][0]["hint"] == _REPAIRED_GRAMMAR_HINT
                imported_row = next(row for row in rows if row["source_kind"] == "imported")
                assert imported_row["grammar_annotations"][0]["hint"] == _REPAIRED_GRAMMAR_HINT
                assert all(
                    a != b
                    for a, b in zip(before["question_bank"], after["question_bank"], strict=True)
                )
            else:
                assert len(repair_adapter.repair_requests) == 1
                assert len(repair_adapter.blind_requests) == 2
                assert before["grammar_annotations"] == after["grammar_annotations"]
                assert before["question_bank"][0] == after["question_bank"][0]
                assert before["question_bank"][2] == after["question_bank"][2]
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.personalized_material_events.delete().where(
                    tables.personalized_material_events.c.material_id.in_(jobs)
                )
            )
            await connection.execute(
                tables.model_invocation_ledger.delete().where(
                    tables.model_invocation_ledger.c.workflow_run_id.in_(jobs)
                )
            )
            await connection.execute(
                tables.personalized_training_materials.delete().where(
                    tables.personalized_training_materials.c.learner_id == identity.learner_id
                )
            )
        await dispose_engine()
        get_settings.cache_clear()


def _material_with_status(status: str, now: datetime) -> dict[str, Any]:
    return new_material_job(
        material_id="training_material_issue_test",
        learner_id="test_learner",
        title="Material issue test",
        paragraphs=[],
        focus_points=[],
        goal="Reading practice",
        origin="learner_generated",
        now=now - timedelta(seconds=1),
    ) | {
        "status": status,
        "claimed_by": None,
        "next_generation_attempt_at": now + timedelta(seconds=30)
        if status == "requested"
        else None,
        "generation_error_code": None,
        "active_workflow_run_id": None,
        "started_at": None,
        "completed_at": None,
        "updated_at": now,
    }


def _steps_from_observations(
    material: dict[str, Any], observations: list[tuple[str, str, str | None]]
) -> dict[str, str]:
    records = [
        material
        | {
            "event_id": index,
            "event_type": "generation_step",
            "stage": step,
            "detail": {"phase": phase, "claim": "worker"}
            | ({"next_step": next_step} if next_step is not None else {}),
            "occurred_at": material["updated_at"],
        }
        for index, (step, phase, next_step) in enumerate(observations, 1)
    ]
    return {
        step.id: step.state
        for step in _project_progress(records or [material | {"event_type": None}]).steps
    }


@pytest.mark.parametrize(
    ("entry", "has_route"),
    [("article", True), ("question", True), ("language", True), ("question", False)],
)
def test_repair_progress_only_uses_results_valid_for_the_current_round(
    entry: str, has_route: bool
) -> None:
    now = datetime.now(UTC)
    job = _material_with_status("generating", now) | {
        "claimed_by": "worker",
        "lease_expires_at": now + timedelta(minutes=1),
    }
    content = ("article", "question", "language")
    observations: list[tuple[str, str, str | None]] = [
        (step, "finished", None) for step in ("prepare", *content)
    ] + [("quality", "finished", "review"), ("review", "finished", entry if has_route else None)]

    before = _steps_from_observations(job, observations)
    assert before["review"] == ("blocked" if has_route else "unknown")
    if has_route:
        assert before[entry] == "waiting"
        assert before["quality"] == "blocked"
    assert before["publish"] == "blocked"

    observations.append((entry, "started", None))
    started = _steps_from_observations(job, observations)
    assert started[entry] == "revising"
    assert all(started[step] == "completed" for step in content[: content.index(entry)])
    for step in content[content.index(entry) :]:
        phase = "reused" if entry == "question" and step == "language" else "finished"
        observations.append((step, phase, None))
    observations.append(("quality", "started", None))
    recheck = _steps_from_observations(job, observations)
    assert recheck["quality"] == "running"
    assert recheck["review"] == recheck["publish"] == "blocked"
    assert recheck["language"] == ("reused" if entry == "question" else "completed")

    observations.append(("quality", "finished", "publish"))
    passed = _steps_from_observations(job, observations)
    assert (passed["review"], passed["publish"]) == ("skipped", "waiting")
    observations.append(("publish", "started", None))
    released = job | {"status": "ready", "claimed_by": None, "lease_expires_at": None}
    published = _steps_from_observations(released, observations)
    assert (published["review"], published["publish"]) == ("skipped", "completed")


def test_replaying_review_supersedes_a_repair_route_that_has_not_started() -> None:
    now = datetime.now(UTC)
    waiting = _material_with_status("awaiting_review", now)
    observations = [
        ("prepare", "finished", None),
        ("article", "finished", None),
        ("question", "finished", None),
        ("language", "finished", None),
        ("quality", "finished", "review"),
        ("review", "started", None),
    ]
    assert _steps_from_observations(waiting, observations)["review"] == "review"
    resumed = waiting | {"claimed_by": "worker", "lease_expires_at": now + timedelta(minutes=1)}
    assert _steps_from_observations(resumed, observations)["review"] == "running"
    observations.extend([("review", "finished", "question"), ("review", "started", None)])
    assert _steps_from_observations(resumed, observations)["question"] == "completed"
    expired = resumed | {"lease_expires_at": now - timedelta(seconds=1)}
    assert _steps_from_observations(expired, observations)["review"] == "interrupted"
    observations.append(("review", "finished", "publish"))
    assert _steps_from_observations(resumed, observations)["publish"] == "waiting"
    observations.extend([("publish", "started", None), ("quality", "started", None)])
    recheck = _steps_from_observations(resumed, observations)
    assert (recheck["quality"], recheck["review"], recheck["publish"]) == (
        "running",
        "blocked",
        "blocked",
    )


@pytest.mark.parametrize(
    ("detail", "expected_code", "expected_text"),
    [
        (
            {"error_code": "LEARNER_MODEL_BALANCE_INSUFFICIENT"},
            "learner_model_balance_insufficient",
            "你的 AI 模型额度不足。",
        ),
        (
            {"error_code": "MODEL_PROVIDER_BALANCE_INSUFFICIENT"},
            "model_provider_balance_insufficient",
            "AI 模型服务余额不足。",
        ),
        (
            {"error_code": "WorkflowTokenBudgetExceededError:workflow_token_budget_exhausted"},
            "workflow_token_budget_exhausted",
            "单次任务的模型用量上限",
        ),
        (
            {
                "reason_code": "provider_timeout",
                "error_code": (
                    "ModelProviderRequestError:model_provider_request_failed:ollama:"
                    "provider_transport_error"
                ),
            },
            "provider_timeout",
            "模型服务响应超时",
        ),
        ({"reason_code": "provider_rate_limited"}, "provider_rate_limited", "当前请求过多"),
        ({"reason_code": "provider_cooldown_active"}, "provider_cooldown_active", "暂缓接收请求"),
        ({"reason_code": "provider_server_error"}, "provider_unavailable", "当前无法处理请求"),
        (
            {"reason_code": "provider_transport_error"},
            "provider_transport_error",
            "连接 AI 模型服务时出错",
        ),
        ({"reason_code": "provider_request_rejected"}, "provider_request_rejected", "拒绝了请求"),
        (
            {"reason_code": "model_output_json_invalid"},
            "model_response_invalid",
            "数据格式不符合要求",
        ),
        (
            {"reason_code": "model_response_content_missing"},
            "model_response_content_missing",
            "没有返回可用内容",
        ),
        (
            {"error_code": "PermissionError:personalized_memory_authority_revalidation_failed"},
            "personalized_memory_authority_revalidation_failed",
            "所选笔记的授权已变更",
        ),
        (
            {"error_code": "ValueError:imported_article_grammar_target_unavailable"},
            "imported_article_grammar_target_unavailable",
            "请换一篇文章",
        ),
        (
            {"error_code": "ValueError:personalized_article_grammar_target_not_unique:target"},
            "article_target_invalid",
            "语法练习位置",
        ),
        (
            {"error_code": "ValueError:personalized_question_contract_invalid"},
            "content_validation_failed",
            "结构或内容校验",
        ),
        (
            {"error_code": "RuntimeError:private diagnostic text"},
            "unknown",
            "无法确认这次处理失败的具体原因",
        ),
    ],
)
def test_generation_failure_uses_the_same_safe_reason_on_card_and_progress(
    detail: dict[str, str], expected_code: str, expected_text: str
) -> None:
    now = datetime.now(UTC)
    material = _material_with_status("generation_failed", now)
    event = {
        "event_type": "generation_failed",
        "detail": {**detail, "failed_node": "article", "diagnostic": "private diagnostic text"},
        "occurred_at": now,
    }
    card = _material_view(
        material, active_workflow_run_id=None, events={"generation_failed": event}
    )
    progress = _project_progress([material | event])
    assert card.generation_issue == progress.generation_issue
    assert card.generation_issue is not None
    assert card.generation_issue.code == expected_code
    assert card.generation_issue.retry_at is None
    assert card.failure_reason is not None and expected_text in card.failure_reason
    assert card.generation_elapsed_ms == 1000
    failed = next(step for step in progress.steps if step.state == "failed")
    assert failed.id == "article" and failed.detail == card.failure_reason
    assert "private diagnostic text" not in card.model_dump_json() + progress.model_dump_json()


@pytest.mark.parametrize(
    ("event_type", "detail", "expected_code", "step_id"),
    [
        (
            "generation_retry_scheduled",
            {"reason_code": "provider_timeout", "failed_node": "question"},
            "provider_timeout",
            "question",
        ),
        ("lease_recovered", {}, "generation_lease_expired", "queue"),
        ("note_sources_updated", {}, "note_sources_updated", "queue"),
        (
            "semantic_review_rejected",
            {"reason_code": "QUESTION_NOT_ANSWERABLE"},
            "question_review_rejected",
            "review",
        ),
    ],
)
def test_generation_feedback_matches_the_outcome(
    event_type: str, detail: dict[str, str], expected_code: str, step_id: str
) -> None:
    now = datetime.now(UTC)
    rejected = event_type == "semantic_review_rejected"
    material = _material_with_status("rejected" if rejected else "requested", now)
    event = {"event_type": event_type, "detail": detail, "occurred_at": now}
    card = _material_view(material, active_workflow_run_id=None, events={event_type: event})
    progress = _project_progress([material | event])
    issue = card.generation_issue
    assert issue is not None and issue == progress.generation_issue and issue.code == expected_code
    assert issue.retry_at == material["next_generation_attempt_at"]
    step = next(step for step in progress.steps if step.id == step_id)
    assert step.state == ("rejected" if rejected else "retrying") and step.detail == issue.message
    assert card.failure_reason == (issue.message if rejected else None)


def test_old_failure_does_not_appear_on_a_new_attempt() -> None:
    now = datetime.now(UTC)
    material = _material_with_status("requested", now)
    event = {
        "event_type": "generation_retry_scheduled",
        "detail": {"graph_thread_id": "older_attempt", "reason_code": "provider_timeout"},
        "occurred_at": now,
    }
    card = _material_view(
        material, active_workflow_run_id=None, events={event["event_type"]: event}
    )
    assert card.generation_issue is None
    assert _project_progress([material | event]).generation_issue is None


def test_card_and_progress_use_the_same_issue_if_events_share_a_timestamp() -> None:
    now = datetime.now(UTC)
    material = _material_with_status("requested", now)
    retry = {
        "event_id": 1,
        "event_type": "generation_retry_scheduled",
        "detail": {"reason_code": "provider_timeout"},
        "occurred_at": now,
    }
    recovery = {
        "event_id": 2,
        "event_type": "lease_recovered",
        "detail": {},
        "occurred_at": now,
    }
    card = _material_view(
        material,
        active_workflow_run_id=None,
        events={"generation_retry_scheduled": retry, "lease_recovered": recovery},
    )
    progress = _project_progress([material | retry, material | recovery])
    assert card.generation_issue is not None and card.generation_issue == progress.generation_issue
    assert card.generation_issue.code == "generation_lease_expired"


def test_legacy_failure_uses_the_saved_reason_without_guessing_a_failed_step() -> None:
    now = datetime.now(UTC)
    material = _material_with_status("generation_failed", now) | {
        "generation_error_code": "LEARNER_MODEL_BALANCE_INSUFFICIENT",
    }
    progress = _project_progress(
        [
            material
            | {
                "event_type": "generation_step",
                "stage": "article",
                "detail": {"phase": "started", "claim": "previous_claim"},
                "occurred_at": now,
            },
        ]
    )
    card = _material_view(material, active_workflow_run_id=None)
    assert card.generation_issue is not None and card.generation_issue == progress.generation_issue
    assert card.generation_issue.code == "learner_model_balance_insufficient"
    assert card.generation_elapsed_ms is None
    assert next(step for step in progress.steps if step.id == "article").state == "interrupted"
    assert next(step for step in progress.steps if step.state == "failed").id == "workflow"


@pytest.mark.parametrize(
    ("http_status", "expected"),
    [
        (429, "provider_rate_limited"),
        (502, "provider_server_error"),
        (401, "provider_request_rejected"),
    ],
)
def test_review_provider_failures_record_a_stable_reason(http_status: int, expected: str) -> None:
    request = httpx2.Request("POST", "http://test")
    response = httpx2.Response(http_status, request=request)
    error = httpx2.HTTPStatusError("upstream diagnostic", request=request, response=response)
    assert _generation_failure_reason(error, "HTTPStatusError:upstream diagnostic") == expected


@pytest.mark.asyncio
@pytest.mark.integration
async def test_failed_progress_recovers_the_latest_legacy_step() -> None:
    database_url = environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("PIGFIVE_TEST_DATABASE_URL is unset")
    assert (make_url(database_url).database or "").endswith("_test")

    unique = uuid4().hex
    identity = LearnerIdentity(
        learner_id=f"learner_material_test_{unique}",
        nickname="Material test",
        email=f"{unique}@pigfive.invalid",
        invite_code=unique[:8],
        account_type="registered",
    )
    now = datetime.now(UTC)
    material_id = f"training_material_{unique}"
    job = new_material_job(
        material_id=material_id,
        learner_id=identity.learner_id,
        title="Material progress test",
        paragraphs=[],
        focus_points=[],
        goal="Reading practice",
        origin="learner_generated",
        now=now - timedelta(minutes=1),
    )
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            await ensure_identity_learner(connection, identity, now)
            await connection.execute(
                tables.personalized_training_materials.insert().values(
                    {**job, "status": "generation_failed", "updated_at": now}
                )
            )
            for detail, occurred_at in (
                ({"failed_node": "review", "reason_code": "provider_timeout"}, now),
                ({"failed_node": "question"}, now - timedelta(seconds=10)),
                ({"failed_node": "article", "graph_thread_id": "earlier-run"}, now),
            ):
                await _insert_event(
                    connection,
                    material_id=material_id,
                    event_type="generation_failed",
                    stage="generation_failed",
                    message="Material progress test",
                    detail=detail,
                    occurred_at=occurred_at,
                )
            progress = await load_material_generation_progress(
                connection, learner_id=identity.learner_id, material_id=material_id
            )
            assert progress is not None
            assert progress.status == "generation_failed"
            assert [(step.id, step.state) for step in progress.steps] == [
                ("queue", "completed"),
                ("review", "failed"),
            ]
            assert progress.steps[-1].updated_at == now
            events = await _latest_generation_events(connection, [material_id])
            assert events[material_id]["generation_failed"]["detail"]["failed_node"] == "review"
            assert progress.generation_issue is not None
            assert progress.generation_issue.code == "provider_timeout"
    finally:
        await engine.dispose()
