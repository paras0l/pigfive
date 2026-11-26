import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.materials.personalized_operations import new_material_job
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.materials.personalized_reading_content import (
    grammar_challenge as personalized_grammar_challenge,
)
from pigfive.materials.personalized_reading_content import (
    learner_item as personalized_learner_item,
)
from pigfive.materials.personalized_reading_content import owned_material_row
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.progress.learner_level_service import process_next_level_assessment
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.settings import get_settings

pytestmark = pytest.mark.integration

LEARNER = "/learner/v1"
CATALOG = LocalContentCatalog()


@pytest_asyncio.fixture
async def isolated_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[httpx2.AsyncClient, httpx2.AsyncClient]]:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL") or os.environ.get("PIGFIVE_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_LEARNER_IDENTITY_ADAPTER", "session")
    monkeypatch.setenv("PIGFIVE_MODEL_ADAPTER", "deterministic_fixture")
    monkeypatch.setenv("PIGFIVE_ENABLE_REMOTE_MODEL_CALLS", "false")
    monkeypatch.setenv("PIGFIVE_LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("PIGFIVE_LEVEL_ASSESSMENT_EXECUTION_MODE", "explicit_state_machine")
    await dispose_engine()
    get_settings.cache_clear()
    from pigfive.entrypoints.api.main import create_app

    app = create_app()
    try:
        async with (
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://test"
            ) as learner,
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://test"
            ) as other,
        ):
            yield learner, other
    finally:
        await dispose_engine()
        get_settings.cache_clear()


def _json(response: httpx2.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


async def _command(
    client: httpx2.AsyncClient,
    endpoint: str,
    key: str,
    body: dict[str, Any],
    status: int = 200,
) -> dict[str, Any]:
    response = await client.post(
        f"{LEARNER}{endpoint}", headers={"Idempotency-Key": key}, json=body
    )
    return _json(response, status)


def _answer_body(
    task: dict[str, Any], option_id: str, *, supported: bool = False
) -> dict[str, Any]:
    return {
        "expected_version": task["version"],
        "text": f"My choice is {option_id} because it follows the author's explanation.",
        "selected_option_id": option_id,
        "independence": "hinted_low" if supported else "independent",
    }


def _first_sentence_span(source: dict[str, Any]) -> dict[str, Any]:
    paragraph = source["paragraphs"][0]
    text = paragraph["text"]
    quote = text[: text.index(".") + 1]
    return {
        "paragraph_id": paragraph["paragraph_id"],
        "start": 0,
        "end": len(quote),
        "text_quote": quote,
        "text_hash": sha256(quote.encode()).hexdigest(),
    }


async def _inspect_sentence(
    client: httpx2.AsyncClient, task: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    quote = span["text_quote"]
    mark = quote.split()[0]
    payload = _json(
        await client.post(
            f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze",
            json={
                "expected_version": task["version"],
                "span": span,
                "learner_question": "请核对我的翻译和自主成分标记。",
                "analysis_mode": "intensive_reading",
                "learner_translation": "我尝试按主谓关系翻译这句话。再核对后半句如何承接。",
                "learner_component_marks": [
                    {"role": "subject", "start": 0, "end": len(mark), "text_quote": mark}
                ],
            },
        )
    )
    assert payload["selection_scope"] == "sentence_or_paragraph"
    assert payload["agent_plan"]["protocol_version"] == "1.0.0"
    assert payload["agent_plan"]["ui_components"]
    return payload


async def _finish_reading(
    client: httpx2.AsyncClient,
    workspace: dict[str, Any],
    key: str,
    *,
    supported: bool = False,
    inspect_sentence: bool = False,
    source: dict[str, Any] | None = None,
    grammar_answer: str | None = None,
) -> dict[str, Any]:
    task = workspace["task"]
    material = workspace["material"]
    content_version_id = material["content_version_id"]
    task_path = f"/tasks/{task['task_id']}"
    if source is None:
        source = CATALOG.learner_item(content_version_id)
    question = next(
        item
        for item in (source.get("question_bank") or [source["main_question"]])
        if item["question_id"] == material["question"]["question_id"]
    )
    assert "correct_answer" not in material["question"]
    assert material["grammar_challenge"]["answer"] is None
    if task["task_type"] == "matched_reading":
        span = _first_sentence_span(source)
        analysis = await _inspect_sentence(client, task, span) if inspect_sentence else None
        task = await _command(
            client,
            f"{task_path}/annotations",
            f"{key}-annotation",
            {
                "expected_version": task["version"],
                "kind": "claim",
                "span": span,
                "user_explanation": "This opening sentence introduces the article's topic.",
                "analysis": analysis,
            },
        )
    selected_option = question["correct_answer"]
    if supported:
        selected_option = next(
            item["option_id"]
            for item in question["options"]
            if item["option_id"] != question["correct_answer"]
        )
    body = _answer_body(task, selected_option)
    task = await _command(client, f"{task_path}/attempts", f"{key}-answer", body)
    if supported:
        first_attempt = task["attempts"][-1]["attempt_version_id"]
        task = await _command(
            client,
            f"{task_path}/hints/h1",
            f"{key}-hint",
            {"expected_version": task["version"], "input_attempt_version_id": first_attempt},
        )
        hint = task["interventions"][-1]
        assert hint["hint_level"] == 1 and hint["delivered_content"]
        task = await _command(
            client,
            f"{task_path}/attempts",
            f"{key}-after-hint",
            _answer_body(task, question["correct_answer"], supported=True),
        )
        task = await _command(
            client,
            f"{task_path}/revisions",
            f"{key}-revision",
            {
                "expected_version": task["version"],
                "from_attempt_version_id": first_attempt,
                "to_attempt_version_id": task["attempts"][-1]["attempt_version_id"],
                "intervention_id": hint["intervention_id"],
                "result_status": "needs_review",
            },
        )
    if grammar_answer is None:
        grammar_answer = CATALOG.grammar_challenge_for(task["task_id"], content_version_id).answer
    verified = _json(
        await client.post(
            f"{LEARNER}{task_path}/grammar-challenge/verify",
            json={"correction": grammar_answer},
        )
    )
    assert verified["verification_correct"] is True
    completed = await _command(
        client,
        f"{task_path}/complete",
        f"{key}-complete",
        {"expected_version": task["version"]},
    )
    assert completed["state"] == "completed"
    return body


async def _latest_assessment(client: httpx2.AsyncClient) -> dict[str, Any]:
    for _ in range(12):
        history = _json(await client.get(f"{LEARNER}/profile/current-level/history"))
        latest = history["items"][0]
        assert isinstance(latest, dict)
        if latest["assessment_status"] in {"completed", "needs_more_evidence"}:
            return latest
        assert latest["assessment_status"] in {"queued", "running"}
        assert await process_next_level_assessment(runtime_kinds=("explicit_state_machine",))
    pytest.fail("the learner's queued assessment was not processed")


async def _wrap_up(client: httpx2.AsyncClient, run: dict[str, Any], key: str) -> dict[str, Any]:
    run_id = run["workflow_run_id"]
    run = await _command(
        client,
        f"/runs/{run_id}/difficulty-feedback",
        f"{key}-difficulty",
        {"expected_version": run["version"], "rating": "matched"},
    )
    run = await _command(
        client,
        f"/runs/{run_id}/next-task-placeholder",
        f"{key}-reserve",
        {
            "expected_version": run["version"],
            "planned_task_type": "matched_reading",
            "reason_code": "continue_matched_practice",
        },
    )
    return await _command(
        client, f"/runs/{run_id}/complete", f"{key}-complete", {"expected_version": run["version"]}
    )


async def _snapshots(learner_id: str, run_id: str) -> list[dict[str, Any]]:
    table = tables.reading_evidence_snapshots
    async with get_engine().connect() as connection:
        rows = await connection.scalars(
            sa.select(table.c.payload)
            .where(table.c.learner_id == learner_id, table.c.workflow_run_id == run_id)
            .order_by(table.c.created_at)
        )
        return list(rows)


async def _practice_with_imported_material(
    client: httpx2.AsyncClient, learner_id: str, key: str
) -> None:
    article = "\n\n".join(
        [
            "The town started a shared garden on an empty piece of public land.",
            "Although the soil was poor, volunteers improved it over several seasons.",
            "The garden now gives neighbors a reason to spend time outdoors together.",
        ]
    )
    material = _json(
        await client.post(
            f"{LEARNER}/training-materials/imported",
            json={"title": "A Shared Garden", "content": article},
        ),
        202,
    )
    material_id = material["material_id"]
    assert await process_personalized_material(material_id) == "ready"
    workspace = await _command(client, f"/runs/personalized/{material_id}", f"{key}-start", {}, 201)
    assert workspace["material"]["content_version_id"] == material_id
    run = workspace["run"]
    assert run["stage"] == "matched_reading"
    async with get_engine().connect() as connection:
        row = await owned_material_row(connection, learner_id, material_id)
    assert row is not None
    await _finish_reading(
        client,
        workspace,
        f"{key}-work",
        source=personalized_learner_item(row),
        grammar_answer=personalized_grammar_challenge(row).answer,
    )
    run_id = run["workflow_run_id"]
    wrapped = await _command(
        client, f"/runs/{run_id}/advance", f"{key}-advance", {"expected_version": run["version"]}
    )
    assert wrapped["stage"] == "wrap_up" and wrapped["current_task_id"] is None
    (snapshot,) = await _snapshots(learner_id, run_id)
    assert snapshot["reading_artifact_id"] == f"{material_id}_article"
    assert snapshot["objective_bundle_id"] == row["objective_bundle"]["objective_bundle_id"]
    assert snapshot["contract_level"] == "structured_v1" and snapshot["is_correct"]
    assert "expression_task" not in snapshot
    completed = await _wrap_up(client, wrapped, key)
    assert completed["stage"] == "completed"
    await _latest_assessment(client)
    async with get_engine().connect() as connection:
        finished_material = await owned_material_row(connection, learner_id, material_id)
    assert finished_material is not None and finished_material["status"] == "completed"


@pytest.mark.asyncio
async def test_guest_context_lab_to_progress_and_next_reading(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
) -> None:
    client, other = isolated_clients
    key = f"reading-{uuid4().hex}"
    learner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    assert learner["account_type"] == "guest"
    run = await _command(client, "/runs", f"{key}-create", {}, 201)
    run_id = run["workflow_run_id"]
    assert run["run_kind"] == "practice" and run["stage"] == "matched_reading"
    assert run["predecessor_run_id"] is None
    assert len(run["task_refs"]) == 1
    retry = await _command(client, "/runs", f"{key}-create", {}, 201)
    resumed = await _command(client, "/runs", f"{key}-resume-active", {}, 201)
    assert retry["workflow_run_id"] == resumed["workflow_run_id"] == run_id
    workspace = _json(await client.get(f"{LEARNER}/runs/{run_id}/workspace"))
    task_id = workspace["task"]["task_id"]
    first_answer_body = await _finish_reading(
        client,
        workspace,
        f"{key}-step-0",
        supported=True,
        inspect_sentence=True,
    )
    run = await _command(
        client,
        f"/runs/{run_id}/advance",
        f"{key}-advance-0",
        {"expected_version": run["version"]},
    )
    assert run["stage"] == "wrap_up" and run["current_task_id"] is None
    assert [item["task_id"] for item in run["task_refs"]] == [task_id]
    wrap_up = _json(await client.get(f"{LEARNER}/runs/{run_id}/resume-workspace"))
    assert wrap_up["workspace"]["material"] is None

    run = await _wrap_up(client, run, key)
    assert run["stage"] == "completed" and run["completion_gaps"] == []
    history = _json(await client.get(f"{LEARNER}/training-history"))
    assert history["items"][0]["workflow_run_id"] == run_id
    assert history["summary"] == {
        "completed_sessions": 1,
        "independent_sessions": 0,
        "completed_tasks": 1,
        "supported_tasks": 1,
        "completed_last_7_days": 1,
    }

    snapshots = await _snapshots(learner["learner_id"], run_id)
    assert [item["task_id"] for item in snapshots] == [task_id]
    assert [item["is_correct"] for item in snapshots] == [False]
    assert [item["completed_independently"] for item in snapshots] == [False]
    assert all(item["contract_level"] == "structured_v1" for item in snapshots)
    assert all("expression_task" not in item for item in snapshots)
    assert (
        snapshots[0]["scored_answer_event_id"]
        == snapshots[0]["answer_events"][0]["attempt_version_id"]
    )
    assessment = await _latest_assessment(client)
    assessment_id = assessment["assessment_id"]
    current = _json(await client.get(f"{LEARNER}/profile/current-level"))
    assert current["latest_assessment_id"] == assessment_id
    assert "written_expression" not in current["dimensions"]
    assert "written_expression" not in current["missing_dimensions"]
    evidence_path = f"{LEARNER}/profile/current-level/{assessment_id}/evidence"
    evidence = _json(await client.get(evidence_path))
    assert evidence["evidence_replayable"]
    assert {ref["reference_id"] for ref in evidence["evidence_refs"]} == {
        item["snapshot_id"] for item in snapshots
    }

    _json(await other.post(f"{LEARNER}/auth/guest-login"), 201)
    assert (await other.get(f"{LEARNER}/runs/{run_id}/workspace")).status_code == 404
    assert (await other.get(evidence_path)).status_code == 404
    assert _json(await other.get(f"{LEARNER}/training-history"))["items"] == []
    other_run = await _command(other, "/runs", f"{key}-create", {}, 201)
    assert other_run["workflow_run_id"] != run_id
    other_task_id = other_run["current_task_id"]
    assert other_task_id != task_id
    first_answer_body["expected_version"] = 1
    saved = await _command(
        other, f"/tasks/{other_task_id}/attempts", f"{key}-step-0-answer", first_answer_body
    )
    assert saved["task_id"] == other_task_id
    unfinished = await other.post(
        f"{LEARNER}/runs/{other_run['workflow_run_id']}/advance",
        headers={"Idempotency-Key": f"{key}-advance-0"},
        json={"expected_version": other_run["version"]},
    )
    assert unfinished.status_code == 422, unfinished.text

    next_run = await _command(
        client,
        f"/runs/{run_id}/continue",
        f"{key}-continue",
        {"expected_version": run["version"]},
        201,
    )
    assert next_run["run_kind"] == "practice" and next_run["stage"] == "matched_reading"
    assert next_run["predecessor_run_id"] == run_id
    assert (
        next_run["task_refs"][0]["content_version_id"] != run["task_refs"][-1]["content_version_id"]
    )

    next_run_id = next_run["workflow_run_id"]
    next_workspace = _json(await client.get(f"{LEARNER}/runs/{next_run_id}/workspace"))
    await _finish_reading(client, next_workspace, f"{key}-next-work")
    next_wrapped = await _command(
        client,
        f"/runs/{next_run_id}/advance",
        f"{key}-next-advance",
        {"expected_version": next_run["version"]},
    )
    assert next_wrapped["stage"] == "wrap_up"
    await _wrap_up(client, next_wrapped, f"{key}-next")
    await _latest_assessment(client)
    await _practice_with_imported_material(client, learner["learner_id"], f"{key}-imported")


@pytest.mark.asyncio
async def test_imported_article_can_be_the_first_reading_session(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
) -> None:
    client, _ = isolated_clients
    learner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    assert _json(await client.get(f"{LEARNER}/training-history"))["items"] == []
    await _practice_with_imported_material(
        client, learner["learner_id"], f"first-imported-{uuid4().hex}"
    )
    history = _json(await client.get(f"{LEARNER}/training-history"))
    assert history["summary"]["completed_sessions"] == 1


@pytest.mark.asyncio
async def test_training_queue_includes_tracked_materials_after_the_list_limit(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
) -> None:
    client, other = isolated_clients
    owner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    _json(await other.post(f"{LEARNER}/auth/guest-login"), 201)
    prefix = f"training_material_limit_{uuid4().hex}"
    material_ids = [f"{prefix}_{number}" for number in range(31)]
    tracked = material_ids[-1]
    now = datetime.now(UTC)
    rows = [
        new_material_job(
            material_id=material_id,
            learner_id=owner["learner_id"],
            title=f"Queue item {number}",
            paragraphs=[],
            focus_points=[],
            goal="Read in context",
            origin="learner_generated",
            now=now,
        )
        | {"status": "requested" if material_id == tracked else "ready"}
        for number, material_id in enumerate(material_ids)
    ]
    table = tables.personalized_training_materials
    async with get_engine().begin() as connection:
        await connection.execute(table.insert(), rows)
    try:
        url = f"{LEARNER}/training-materials"
        response = await client.get(url)
        assert response.status_code == 200, response.text
        page = response.json()
        assert len(page) == 30
        assert tracked not in {item["material_id"] for item in page}

        params = {"include_material_id": tracked}
        response = await client.get(url, params=params)
        assert response.status_code == 200, response.text
        listed = response.json()
        assert len(listed) == 31
        assert next(item for item in listed if item["material_id"] == tracked)["status"] == (
            "requested"
        )
        response = await other.get(url, params=params)
        assert response.status_code == 200, response.text
        assert response.json() == []
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(table.delete().where(table.c.material_id.in_(material_ids)))
