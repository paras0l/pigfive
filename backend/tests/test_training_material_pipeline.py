from datetime import UTC, datetime
from decimal import Decimal
from os import environ
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.agent.agents.content_reviewer import ContentReviewRequest, ContentReviewResult
from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    imported_article_target_plan,
)
from pigfive.agent.workflows import personalized_generation, personalized_graph
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_generation import _validated_component_fallback
from pigfive.agent.workflows.personalized_model_outputs import (
    BlindQuestionReviewsOutput,
    PersonalizedAssessmentOutput,
    PersonalizedQuestionOutput,
    PersonalizedQuestionRepairsOutput,
    PersonalizedReadingOutput,
)
from pigfive.agent.workflows.personalized_package import build_article, build_imported_article
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.materials.content_quality import LearningObjectiveBundle
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.materials.personalized_reading_content import has_reviewed_reading_package
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.engine import make_url

_IMPORTED_TITLE = "A Shared Garden"
_QUOTED_KEYWORD = 'The editor circled the word "although" because it had been misspelled.'
_CORRECTED_PAGES = "Volunteers collected the corrected pages on Tuesday."


class ScriptedQuestionRepair:
    def __init__(self) -> None:
        self.blind_requests: list[list[dict[str, Any]]] = []
        self.repair_requests: list[dict[str, Any]] = []

    async def generate(
        self,
        *,
        title: str,
        paragraphs: list[str],
        objective_bundle: dict[str, Any],
        repair_instruction: dict[str, Any] | None = None,
        compact_objective: bool = False,
    ) -> PersonalizedAssessmentOutput:
        assert repair_instruction is None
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

    async def blind_review_questions(
        self, questions: list[dict[str, Any]]
    ) -> BlindQuestionReviewsOutput:
        self.blind_requests.append(questions)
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

    def __init__(self) -> None:
        self.candidates: list[dict[str, Any]] = []

    def review(self, request: ContentReviewRequest) -> ContentReviewResult:
        self.candidates.append(request.candidate_item)
        return ContentReviewResult.model_validate(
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
@pytest.mark.parametrize("question_repair", [False, True])
async def test_imported_and_ai_articles_use_the_same_reading_package(
    monkeypatch: pytest.MonkeyPatch,
    question_repair: bool,
) -> None:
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
        reviewer = ApprovingPackageReviewer()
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
    try:
        async with get_engine().begin() as connection:
            await ensure_identity_learner(connection, identity, datetime.now(UTC))

        transport = httpx2.ASGITransport(app=apps.create_learner_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            ai_response = await client.post(
                "/v1/training-materials/personalized", json={"goal": "Read English in context"}
            )
            imported_response = await client.post(
                "/v1/training-materials/imported",
                json={"title": _IMPORTED_TITLE, "content": "\n\n".join(article)},
            )
            for response in (ai_response, imported_response):
                assert response.status_code == 202, response.text
                body = response.json()
                jobs.append(body["material_id"])
                assert body["status"] == "requested"
                assert body["source_context_count"] == 0
                assert body["generation_elapsed_ms"] is None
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
            assert len(repair_adapter.repair_requests) == 1
            assert len(repair_adapter.blind_requests) == 2
            before, after = [
                candidate
                for candidate in reviewer.candidates
                if candidate["title"] == _IMPORTED_TITLE
            ]
            assert before["question_bank"][1]["correct_answer"] == "B"
            assert before["paragraphs"] == after["paragraphs"]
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
