from datetime import UTC, datetime
from os import environ
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    imported_article_target_plan,
)
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_generation import _validated_component_fallback
from pigfive.agent.workflows.personalized_package import build_imported_article
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.materials.personalized_reading_content import has_reviewed_reading_package
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.engine import make_url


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
async def test_imported_and_ai_articles_use_the_same_reading_package(
    monkeypatch: pytest.MonkeyPatch,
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
                json={"title": "A Shared Garden", "content": "\n\n".join(article)},
            )
            for response in (ai_response, imported_response):
                assert response.status_code == 202, response.text
                body = response.json()
                jobs.append(body["material_id"])
                assert body["status"] == "requested"
                assert body["source_context_count"] == 0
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
        assert len(rows) == 2
        for row in rows:
            assert has_reviewed_reading_package(row)
            assert len(row["question_bank"]) >= 3
            assert row["question_bank"][0]["reading_artifact_id"] == f"{row['material_id']}_article"
            assert row["grammar_annotations"][0]["analysis"]["status"] == "resolved"
            if row["source_kind"] == "imported":
                evidence = row["question_bank"][-1]["minimum_evidence"]
                assert evidence["paragraph_id"] == "personalized_p_04"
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
