from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pigfive.learner_assessment.catalog import BOUNDARY, CAUSE, CONCESSION, MAIN_CLAUSE, articles
from pigfive.learner_assessment.domain import Evidence, project
from pigfive.learner_assessment.storage import process_next_knowledge_event
from pigfive.materials.personalized_reading_content import learner_item, owned_material_row
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings
from test_reading_progress_journey import (
    LEARNER,
    _answer_body,
    _command,
    _first_sentence_span,
    _json,
    _wrap_up,
)
from test_reading_progress_journey import isolated_clients as isolated_clients

ASSESSMENT = f"{LEARNER}/learner-assessment"
CONTROL = "/control/v1/assessment-pilot"


async def _read_article(
    client: httpx2.AsyncClient, learner_id: str, article: str, *, supported: bool
) -> str:
    key = f"pilot-{article}-{uuid4().hex}"
    material_id = _json(await client.post(f"{ASSESSMENT}/readings/{article}"))["material_id"]
    workspace = await _command(client, f"/runs/personalized/{material_id}", key, {}, 201)
    run, task = workspace["run"], workspace["task"]
    async with get_engine().connect() as connection:
        source = await owned_material_row(connection, learner_id, material_id)
    assert source is not None
    task_path = f"/tasks/{task['task_id']}"
    task = await _command(
        client,
        f"{task_path}/annotations",
        f"{key}-annotation",
        {
            "expected_version": task["version"],
            "kind": "claim",
            "span": _first_sentence_span(learner_item(source)),
            "user_explanation": "This sentence introduces the topic.",
        },
    )
    wrong_scope = "B" if article == "ballot" else "A"
    task = await _command(
        client, f"{task_path}/attempts", f"{key}-first", _answer_body(task, wrong_scope)
    )
    grammar = f"{task_path}/grammar-challenge"
    if supported:
        missed = await _command(
            client, f"{grammar}/verify", f"{key}-grammar-first", {"correction": "A"}
        )
        assert missed["verification_correct"] is False
        await _command(client, f"{grammar}/hint", f"{key}-hint", {})
    passed = await _command(client, f"{grammar}/verify", f"{key}-grammar-pass", {"correction": "B"})
    assert passed["verification_correct"] is True
    await _command(
        client, f"{task_path}/complete", f"{key}-task", {"expected_version": task["version"]}
    )
    run_id = run["workflow_run_id"]
    wrapped = await _command(
        client, f"/runs/{run_id}/advance", f"{key}-advance", {"expected_version": run["version"]}
    )
    assert (await _wrap_up(client, wrapped, key))["stage"] == "completed"
    return str(run_id)


async def _drain_evidence() -> None:
    for _ in range(30):
        if not await process_next_knowledge_event():
            return
    pytest.fail("assessment events did not drain")


def _points(progress: dict[str, Any]) -> dict[str, Any]:
    return {point["id"]: point for point in progress["points"]}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_read_quiz_read_and_manage_pilot(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, other = isolated_clients
    credential = uuid4().hex
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", credential)
    get_settings.cache_clear()
    headers = {"Authorization": f"Bearer {credential}"}
    assert (await client.get(CONTROL)).status_code == 401
    before = _json(await client.get(f"{CONTROL}?days=7", headers=headers))
    _json(
        await client.put(
            CONTROL, headers=headers, json={"enabled": True, "expected_version": before["version"]}
        )
    )
    login = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    _json(await other.post(f"{LEARNER}/auth/guest-login"), 201)
    initial = _json(await client.get(ASSESSMENT))
    assert initial["coverage"] == 0 and initial["next_reading"]["key"] == "ballot"

    ballot = await _read_article(client, login["learner_id"], "ballot", supported=True)
    assert _json(await client.get(f"{ASSESSMENT}/runs/{ballot}"))["status"] == "pending"
    await _drain_evidence()
    first = _json(await client.get(f"{ASSESSMENT}/runs/{ballot}"))
    assert {(row["point_id"], row["outcome"], row["after"]) for row in first["changes"]} == {
        (CONCESSION, "supported", "check"),
        (BOUNDARY, "missed", "check"),
    }
    assert _json(await other.get(f"{ASSESSMENT}/runs/{ballot}"))["changes"] == []
    assert _json(await client.get(ASSESSMENT))["coverage"] == 2

    started = _json(
        await client.post(
            f"{ASSESSMENT}/quizzes",
            json={
                "point_ids": [CONCESSION, MAIN_CLAUSE],
                "request_id": uuid4().hex,
            },
        )
    )
    assert all("feedback" not in question for question in started["questions"])
    quiz_path = f"{ASSESSMENT}/quizzes/{started['id']}/submit"
    answers = {"answers": {"concession-library-v1": "A", "main-library-v1": "B"}}
    assert (await other.post(quiz_path, json=answers)).status_code == 404
    result = _json(await client.post(quiz_path, json=answers))
    assert all(question["feedback"]["correct"] for question in result["questions"])
    assert _json(await client.post(quiz_path, json=answers)) == result
    await _drain_evidence()
    second = _json(await client.get(ASSESSMENT))
    assert second["coverage"] == 3 and second["next_reading"]["key"] == "shopkeeper"
    assert _points(second)[CONCESSION]["reading"]["phase"] == "check"
    assert _points(second)[CONCESSION]["quiz"]["phase"] == "independent"

    shopkeeper = await _read_article(client, login["learner_id"], "shopkeeper", supported=False)
    await _drain_evidence()
    final = _json(await client.get(ASSESSMENT))
    assert final["coverage"] == 3 and final["next_reading"]["key"] == "garden"
    points = _points(final)
    assert points[CONCESSION]["reading"]["phase"] == "independent"
    assert len(points[CONCESSION]["recent_evidence"]) == 3
    assert points[BOUNDARY]["reading"]["phase"] == "weak"
    assert points[MAIN_CLAUSE]["reading"]["phase"] == "untested"
    assert points[CAUSE]["reading"]["phase"] == points[CAUSE]["quiz"]["phase"] == "untested"
    changes = _json(await client.get(f"{ASSESSMENT}/runs/{shopkeeper}"))["changes"]
    assert any(row["point_id"] == CONCESSION and row["first_independent"] for row in changes)

    report = _json(await client.get(f"{CONTROL}?days=7", headers=headers))
    assert report["reading_answers"] - before["reading_answers"] == 4
    assert report["short_answers"] - before["short_answers"] == 2
    assert report["pending_events"] == 0
    item_path = f"{CONTROL}/items/{articles()['shopkeeper'].reading_item_id}"
    _json(
        await client.put(
            item_path, headers=headers, json={"enabled": False, "reason": "Calibration"}
        )
    )
    try:
        assert _json(await client.get(ASSESSMENT))["pending"] is True
        await _drain_evidence()
        assert _points(_json(await client.get(ASSESSMENT)))[BOUNDARY]["reading"]["phase"] == "check"
        assert (
            _json(await client.get(f"{CONTROL}?days=7", headers=headers))["reading_answers"]
            < report["reading_answers"]
        )
    finally:
        _json(
            await client.put(
                item_path, headers=headers, json={"enabled": True, "reason": "Calibrated"}
            )
        )
        await _drain_evidence()
    assert _points(_json(await client.get(ASSESSMENT)))[BOUNDARY]["reading"]["phase"] == "weak"
    assert (
        _json(await client.get(f"{CONTROL}?days=7", headers=headers))["reading_answers"]
        == report["reading_answers"]
    )


def test_projection_keeps_first_scored_context_and_replays_delayed_validation() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    first = Evidence("first", "article-c", "standard", "independent", start)
    same = Evidence("same", "article-c", "standard", "missed", start + timedelta(days=8), "scope")
    harder = Evidence("hard", "article-x", "hard", "independent", start + timedelta(days=8))
    fresh = Evidence("fresh", "article-d", "standard", "independent", start + timedelta(days=8))
    assert project([same, first]) == project([first])
    assert project([harder, first]).phase == "independent"
    projected = project([fresh, same, first])
    assert projected.phase == "delayed" and projected.first_independent_at == start
    assert projected.next_review_at == fresh.observed_at + timedelta(days=30)
