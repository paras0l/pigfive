import asyncio
import json
import os
import re
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.agent.memory.study_retrieval import evidence_rows
from pigfive.agent.policies.budget import ModelBudget
from pigfive.agent.runtime.model import (
    AnnotationAnalysisGateway,
    AnnotationAnalysisRequest,
    AnnotationAnalysisResult,
    GatewayOutcome,
    SentenceOutlineEntry,
)
from pigfive.agent.runtime.model_errors import ProviderBalanceInsufficientError
from pigfive.agent.tools.registry import DICTIONARY_LOOKUP_TOOL
from pigfive.integrations.markmap_mcp import (
    MARKMAP_MCP_TOOL,
    MARKMAP_POLICY_KEY,
    MarkmapUnavailable,
)
from pigfive.integrations.obsidian.learning_graph import SourceKind
from pigfive.integrations.obsidian.learning_graph_sources import PLUGIN_DATA, read_history
from pigfive.integrations.obsidian.practice_pack_import import import_practice_pack
from pigfive.integrations.obsidian.study_publication import publish_next_revision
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
from pigfive.reading.intensive_delivery import COMPONENT_MAP_REVISION_KEY
from pigfive.reading.word_analysis import analyze_word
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


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
async def test_translation_feedback_uses_saved_tone_and_replays_by_tone(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient], stream: bool
) -> None:
    client, other = isolated_clients
    for learner in isolated_clients:
        _json(await learner.post(f"{LEARNER}/auth/guest-login"), 201)
    _json(await other.put(f"{LEARNER}/preferences", json={"correction_tone": "direct"}))

    run = await _command(client, "/runs", f"feedback-tone-{uuid4().hex}", {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    span = _first_sentence_span(CATALOG.learner_item(workspace["material"]["content_version_id"]))
    first = span["text_quote"].split()[0]
    body = {
        "expected_version": task["version"],
        "span": span,
        "analysis_mode": "intensive_reading",
        "learner_question": "请看看我的译文。",
        "learner_translation": "这是我对这句话的翻译。",
        "learner_component_marks": [
            {"role": "subject", "start": 0, "end": len(first), "text_quote": first}
        ],
    }
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"

    async def analyze() -> dict[str, Any]:
        if not stream:
            return _json(await client.post(endpoint, json=body))
        response = await client.post(
            endpoint, headers={"Accept": "text/event-stream"}, json={**body, "delivery": "modules"}
        )
        assert response.status_code == 200, response.text
        events = [
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        ]
        assert events[-1]["type"] == "RUN_FINISHED", events
        result: dict[str, Any] = next(
            event["snapshot"]["result"] for event in events if event["type"] == "STATE_SNAPSHOT"
        )
        return result

    default = await analyze()
    assert "你可以先对照原句" in default["translation_review"]["summary"]

    saved = _json(await client.put(f"{LEARNER}/preferences", json={"correction_tone": "guided"}))
    assert saved["preferences"]["correction_tone"] == "guided"
    guided = await analyze()
    assert not guided["replayed"]
    assert "原句的核心意思在你的译文里找得到吗" in guided["translation_review"]["summary"]
    replay = await analyze()
    assert replay["replayed"]
    assert replay["analysis_id"] == guided["analysis_id"] != default["analysis_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
async def test_intensive_reading_and_anytime_note_reach_obsidian_once(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    stream: bool,
) -> None:
    client, other = isolated_clients
    for learner in (client, other):
        _json(await learner.post(f"{LEARNER}/auth/guest-login"), 201)
    pair = _json(await client.post(f"{LEARNER}/assets/obsidian-plugin-connections"))
    run = await _command(client, "/runs", f"saved-assets-{uuid4().hex}", {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    source = CATALOG.learner_item(workspace["material"]["content_version_id"])
    span = _first_sentence_span(source)
    first = span["text_quote"].split()[0]
    translation = "这是我独立完成的整句译文。"
    body = {
        "expected_version": task["version"],
        "span": span,
        "analysis_mode": "intensive_reading",
        "learner_question": "请检查我的翻译和句子结构。",
        "learner_translation": translation,
        "learner_component_marks": [
            {"role": "subject", "start": 0, "end": len(first), "text_quote": first}
        ],
    }
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"
    for replayed in (False, True):
        if stream:
            response = await client.post(
                endpoint,
                headers={"Accept": "text/event-stream"},
                json={**body, "delivery": "modules"},
            )
            assert response.status_code == 200, response.text
            events = [
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            assert events[-1]["type"] == "RUN_FINISHED", events
            result = next(
                event["snapshot"]["result"] for event in events if event["type"] == "STATE_SNAPSHOT"
            )
        else:
            result = _json(await client.post(endpoint, json=body))
        assert result["replayed"] is replayed

    assets_path = f"{LEARNER}/assets"
    note = "## 随时记\n\n思路\n\n- 主干\n  - 省略的部分"
    note_body = {
        "kind": "reading_skill",
        "title": "随时记",
        "source_type": "task",
        "source_title": workspace["material"]["title"],
        "source_task_id": task["task_id"],
        "task_note_id": "note-example",
        "initial_content": note,
    }
    blank = await client.post(assets_path, json={**note_body, "initial_content": " \n "})
    assert blank.status_code == 422
    assert (await other.post(assets_path, json=note_body)).status_code == 404
    first_save, second_save = await asyncio.gather(
        client.post(assets_path, json=note_body), client.post(assets_path, json=note_body)
    )
    saved = _json(first_save, 201)
    assert _json(second_save, 201)["asset_id"] == saved["asset_id"]
    assets = (await client.get(assets_path)).json()
    assert len(assets) == 2
    assert {asset["source_task_id"] for asset in assets} == {task["task_id"]}

    sync_path = f"{LEARNER}/obsidian-sync/{pair['connection_id']}"
    exports_path = f"{sync_path}/exports?wiki_managed=true"
    authorization = {"Authorization": f"Bearer {pair['sync_secret']}"}
    response = await client.get(exports_path, headers=authorization)
    assert response.status_code == 200, response.text
    exports = response.json()
    assert len(exports) == 2
    by_tag = {item["tags"][0]: item["initial_content"] for item in exports}
    sentence = by_tag["整句精读"]
    assert span["text_quote"] in sentence
    assert translation in sentence
    assert f"主语 **{first}**" in sentence
    if result["translation"]:
        assert result["translation"] in sentence
    if result["translation_review"]:
        assert result["translation_review"]["summary"] in sentence
    assert by_tag["随时记"] == note

    _json(await client.post(f"{assets_path}/{saved['asset_id']}/sync"))
    retried = await client.get(exports_path, headers=authorization)
    assert retried.status_code == 200, retried.text
    [reexport] = retried.json()
    assert reexport["asset_id"] == saved["asset_id"]
    assert reexport["initial_content"] == note

    (intensive_export,) = [item for item in exports if item["asset_id"] != saved["asset_id"]]
    inventory = []
    for item in (intensive_export, reexport):
        asset_id = item["asset_id"]
        content = item["initial_content"]
        observed = {
            "source_key": f"PigFive Wiki/raw/inbox/{asset_id}.md",
            "content_hash": sha256(content.encode()).hexdigest(),
            "modified_at": datetime.now(UTC).isoformat(),
        }
        _json(
            await client.post(
                f"{sync_path}/exports/{asset_id}/ack",
                headers=authorization,
                json={
                    **observed,
                    "vault_name": "Test Vault",
                    "export_id": item["export_id"],
                    "delivery_generation": item["delivery_generation"],
                },
            )
        )
        inventory.append(
            {
                **observed,
                "document_id": asset_id,
                "asset_id": asset_id,
                "title": item["title"],
                "kind": item["kind"],
                "tags": item["tags"],
                "excerpt": content[:1200],
            }
        )
    _json(
        await client.post(
            f"{sync_path}/import",
            headers=authorization,
            json={
                "schema_version": "learning-context/v1",
                "vault_name": "Test Vault",
                "scope_version": 0,
                "wiki_managed": True,
                "entries": inventory,
            },
        )
    )
    assets = (await client.get(assets_path)).json()
    assert {asset["sync_status"] for asset in assets} == {"synced"}


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["eager", "deferred"])
async def test_intensive_optional_detail_is_bound_to_its_analysis_and_opened_once(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    client, other = isolated_clients
    control_token = uuid4().hex
    headers = {"Authorization": f"Bearer {control_token}"}
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", control_token)
    monkeypatch.setenv(
        "PIGFIVE_ANNOTATION_ANALYSIS_DEFER_INTENSIVE_DETAILS", str(mode == "deferred").lower()
    )
    get_settings.cache_clear()
    for learner in (client, other):
        assert (await learner.post(f"{LEARNER}/auth/guest-login")).status_code == 201
    run = await _command(client, "/runs", f"details-{uuid4().hex}", {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    source = CATALOG.learner_item(workspace["material"]["content_version_id"])
    span = _first_sentence_span(source)
    first = span["text_quote"].split()[0]
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"
    started = {
        "expected_version": task["version"],
        "span": span,
        "analysis_mode": "intensive_reading",
        "learner_question": "Compare the sentence and my translation.",
    }
    calls: Counter[str] = Counter()
    original = AnnotationAnalysisGateway.generate

    async def generate(
        self: AnnotationAnalysisGateway, request: AnnotationAnalysisRequest, budget: ModelBudget
    ) -> AnnotationAnalysisResult:
        result = await original(self, request, budget)
        outcomes = replace(result, outcome=GatewayOutcome.VALIDATED_MODEL)
        if request.intensive_detail:
            calls[request.intensive_detail] += 1
            assert not request.learner_memory and request.learner_translation is None
            return replace(outcomes, grammar_points=((first, "Evidence for this construction."),))
        if request.intensive_module == "components":
            calls["components"] += 1
            assert request.defer_intensive_details == (mode == "deferred")
            return replace(
                outcomes,
                sentence_components=(("subject", 0, len(first), first, "Component evidence."),),
                component_map_status="complete",
                grammar_points=() if mode == "deferred" else ((first, "Existing grammar detail."),),
            )
        return outcomes

    monkeypatch.setattr(AnnotationAnalysisGateway, "generate", generate)
    response = await client.post(
        endpoint,
        headers={"Accept": "text/event-stream"},
        json={
            **started,
            "delivery": "modules",
            "learner_translation": "我的译文草稿。",
            "learner_component_marks": [
                {"role": "subject", "start": 0, "end": len(first), "text_quote": first}
            ],
        },
    )
    assert response.status_code == 200
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert events[-1]["type"] == "RUN_FINISHED", events[-1]
    analysis = next(
        event["snapshot"]["result"] for event in events if event["type"] == "STATE_SNAPSHOT"
    )
    assert analysis["translation_review"] is not None
    assert analysis["component_map_status"] == "complete"
    assert analysis["intensive_details"]["grammar_points"] == mode
    assert bool(analysis["grammar_points"]) == (mode == "eager")
    assert calls == {"components": 1}

    notes = analysis["sentence_notes"]
    assert notes["original"] == span["text_quote"]
    assert notes["reference_translation"] == analysis["translation"]
    assert notes["structure"][0]["text_quote"] == first
    conversions: list[str] = []
    preview = '<html><svg id="mindmap"></svg></html>'

    async def render(markdown: str, *, entrypoint: Path) -> str:
        assert entrypoint.name == "index.js"
        conversions.append(markdown)
        if len(conversions) == 1:
            raise MarkmapUnavailable("test_server_unavailable")
        return preview

    monkeypatch.setattr("pigfive.reading.annotation_routes.render_markmap", render)
    map_endpoint = endpoint.removesuffix("analyze") + f"{analysis['analysis_id']}/mind-map"
    assert (await other.post(map_endpoint)).status_code == 404
    assert not conversions
    failed = _json(await client.post(map_endpoint))
    assert (failed["status"], failed["reason"]) == ("failed", "test_server_unavailable")
    assert failed["notes"] == notes and failed["html"] is None
    ready = _json(await client.post(map_endpoint, json=span))
    assert (ready["status"], ready["tool"], ready["html"]) == ("ready", MARKMAP_MCP_TOOL, preview)
    assert ready["elapsed_ms"] >= 0 and ready["notes"] == notes
    assert conversions[0] == conversions[1]
    assert "结构拆解" in conversions[0] and "Component evidence" in conversions[0]
    assert calls == {"components": 1}

    detail_body = {
        **started,
        "intensive_detail": {"kind": "grammar_points", "analysis_id": analysis["analysis_id"]},
    }
    assert (await other.post(endpoint, json=detail_body)).status_code == 404
    wrong_span = {
        **span,
        "end": len(first),
        "text_quote": first,
        "text_hash": sha256(first.encode()).hexdigest(),
    }
    if mode == "eager":
        ledger = tables.model_invocation_ledger
        async with get_engine().begin() as connection:
            await connection.execute(
                ledger.update()
                .where(ledger.c.response_payload["analysis_id"].astext == analysis["analysis_id"])
                .values(response_payload=ledger.c.response_payload.delete_path(["sentence_notes"]))
            )
        assert (await client.post(map_endpoint)).status_code == 404
        assert (await client.post(map_endpoint, json=wrong_span)).status_code == 404
        assert len(conversions) == 2
        restored = _json(await client.post(map_endpoint, json=span))
        assert restored["status"] == "ready"
        assert restored["notes"] == notes
        assert len(conversions) == 3
        assert calls == {"components": 1}

        assert (await other.get("/control/v1/mcp")).status_code == 401
        assert (await other.post("/control/v1/mcp/markmap/test")).status_code == 401
        server_list = await client.get("/control/v1/mcp", headers=headers)
        assert server_list.status_code == 200
        [server] = server_list.json()
        assert server["tool"] == MARKMAP_MCP_TOOL and server["enabled"]
        assert [entry["reason"] for entry in server["recent_invocations"][:3]] == [
            "succeeded", "succeeded", "test_server_unavailable",
        ]
        probes: list[str] = []

        async def probe(markdown: str, *, entrypoint: Path) -> str:
            assert entrypoint.name == "index.js"
            probes.append(markdown)
            return preview

        monkeypatch.setattr("pigfive.control.mcp.render_markmap", probe)
        tested = _json(await client.post("/control/v1/mcp/markmap/test", headers=headers))
        assert tested["ok"] and len(probes) == 1 and "Markdown" in probes[0]
        with monkeypatch.context() as policy:
            project = f"mcp_test_{uuid4().hex}"
            policy.setattr("pigfive.control.agent._PROJECT_KEY", project)
            policy.setattr("pigfive.agent.tools.tool_policy._PROJECT_KEY", project)
            updated = _json(await client.put(
                f"/control/v1/tools/{MARKMAP_POLICY_KEY}/policy",
                headers=headers,
                json={"enabled": False, "expected_version": 0},
            ))
            assert updated == {"enabled": False, "policy_version": 1}
            disabled = _json(await client.post(map_endpoint, json=span))
            assert disabled["status"] == "disabled" and disabled["notes"] == notes
            assert len(conversions) == 3
        async with get_engine().begin() as connection:
            policies = tables.control_tool_policies
            await connection.execute(policies.delete().where(policies.c.project_key == project))

    rejected = await client.post(endpoint, json={**detail_body, "span": wrong_span})
    assert rejected.status_code >= 400
    first_open = _json(await client.post(endpoint, json=detail_body))
    replay = _json(await client.post(endpoint, json={**detail_body, "learner_question": "Other"}))
    assert first_open["grammar_points"][0]["text_quote"] == first
    assert replay["grammar_points"] == first_open["grammar_points"]
    assert calls["grammar_points"] == (1 if mode == "deferred" else 0)

    usage = tables.intensive_detail_usage.c
    answers = tables.intensive_answer_events.c
    async with get_engine().connect() as connection:
        rows = (
            (
                await connection.execute(
                    sa.select(usage).where(
                        usage.task_id == task["task_id"],
                    )
                )
            )
            .mappings()
            .all()
        )
        counts = await connection.execute(
            sa.select(answers.answer_kind).where(
                answers.task_id == task["task_id"],
            )
        )
    assert {row["detail_kind"] for row in rows if row["first_opened_at"]} == {"grammar_points"}
    assert len(rows) == (2 if mode == "deferred" else 1)
    assert counts.scalars().all() == ["initial"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "translation_timeout",
        "component_map_invalid",
        "repair_timeout",
        "old_component_map",
        "balance",
    ],
)
async def test_intensive_stream_retries_only_the_failed_module(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    client, _ = isolated_clients
    assert (await client.post(f"{LEARNER}/auth/guest-login")).status_code == 201
    run = await _command(client, "/runs", f"intensive-{uuid4().hex}", {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    span = _first_sentence_span(CATALOG.learner_item(workspace["material"]["content_version_id"]))
    mark = span["text_quote"].split()[0]
    body = {
        "delivery": "modules",
        "expected_version": task["version"],
        "span": span,
        "learner_question": "Compare my translation and sentence components.",
        "analysis_mode": "intensive_reading",
        "learner_translation": "我的原句译文。",
        "learner_component_marks": [
            {"role": "subject", "start": 0, "end": len(mark), "text_quote": mark}
        ],
    }
    calls: Counter[str | None] = Counter()
    original_generate = AnnotationAnalysisGateway.generate
    recovery_started = asyncio.Event()
    release_recovery = asyncio.Event()

    async def timeout_once(
        self: AnnotationAnalysisGateway, request: AnnotationAnalysisRequest, budget: ModelBudget
    ) -> AnnotationAnalysisResult:
        module = request.intensive_module
        calls[module] += 1
        if failure == "balance":
            raise ProviderBalanceInsufficientError("fixture")
        result = await original_generate(self, request, budget)
        if failure == "translation_timeout" and module == "translation" and calls[module] == 1:
            return replace(
                result, outcome=GatewayOutcome.TIMEOUT_FALLBACK, reason_code="model_timeout"
            )
        if module == "components" and failure in {
            "component_map_invalid",
            "repair_timeout",
            "old_component_map",
        }:
            reasons = ("clause_subject_missing:0",)
            if calls[module] == 2:
                assert request.intensive_component_repair_codes == reasons
                if failure == "repair_timeout":
                    return replace(
                        result, outcome=GatewayOutcome.TIMEOUT_FALLBACK, reason_code="model_timeout"
                    )
            if failure == "repair_timeout":
                result = replace(
                    result,
                    sentence_outline=(
                        SentenceOutlineEntry(
                            label="主句",
                            text_quote=request.selected_text,
                            end_quote=None,
                            explanation="主语和谓语构成这个分句的骨架。",
                        ),
                    ),
                )
            if failure == "old_component_map" and calls[module] == 3:
                recovery_started.set()
                await release_recovery.wait()
                subject = request.selected_text.split()[0]
                predicate = request.selected_text.split()[1]
                start = request.selected_text.index(predicate, len(subject))
                return replace(
                    result,
                    outcome=GatewayOutcome.VALIDATED_MODEL,
                    component_map_status="complete",
                    component_map_reason_codes=(),
                    sentence_components=(
                        ("subject", 0, len(subject), subject, "Anchored model subject."),
                        (
                            "predicate",
                            start,
                            start + len(predicate),
                            predicate,
                            "Anchored predicate.",
                        ),
                    ),
                )
            return replace(
                result,
                outcome=GatewayOutcome.INVALID_OUTPUT_FALLBACK,
                rejection_code="component_map_invalid",
                component_map_reason_codes=reasons,
            )
        if failure == "old_component_map" and module == "translation":
            return replace(result, outcome=GatewayOutcome.VALIDATED_MODEL)
        return result

    monkeypatch.setattr(AnnotationAnalysisGateway, "generate", timeout_once)

    async def submit() -> list[dict[str, Any]]:
        response = await client.post(
            f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze",
            headers={"Accept": "text/event-stream, application/json"},
            json=body,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        return [
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        ]

    if failure == "balance":
        error = (await submit())[-1]
        assert error["type"] == "RUN_ERROR"
        assert error["metadata"]["publicError"]["reason"] == "provider_balance_insufficient"
        telemetry = tables.intensive_answer_events.c
        async with get_engine().connect() as connection:
            assert (
                await connection.execute(
                    sa.select(telemetry.skill_id, telemetry.failure_reason).where(
                        telemetry.task_id == task["task_id"]
                    )
                )
            ).one() == (None, "provider_balance_insufficient")
        return
    if failure == "translation_timeout":
        partial = await submit()
        assert partial[0]["type"] == "RUN_STARTED"
        assert partial[-1]["type"] == "RUN_ERROR"
        assert {event["value"]["module"]: event["value"]["status"] for event in partial[1:-1]} == {
            "components": "omitted",
            "translation": "failed",
        }
        complete = await submit()
        assert complete[0] == partial[0]
    else:
        complete = await submit()
        assert {event["value"]["module"]: event["value"]["status"] for event in complete[1:-2]} == {
            "components": "omitted",
            "translation": "ready",
            "teaching": "ready",
        }
    assert complete[-3]["value"]["module"] == "teaching"
    result = complete[-2]["snapshot"]["result"]
    assert result["analysis_id"] == complete[0]["runId"]
    assert result["agent_plan"]["protocol_version"] == "1.0.0"
    assert result["component_map_status"] == "omitted"
    assert complete[-1]["type"] == "RUN_FINISHED"
    replay = await submit()
    assert [event["type"] for event in replay] == ["RUN_STARTED", "STATE_SNAPSHOT", "RUN_FINISHED"]
    assert replay[1]["snapshot"]["result"] == {**result, "replayed": True}
    if failure == "translation_timeout":
        assert calls == {"components": 1, "reference": 1, "translation": 2}
    else:
        assert calls == {"components": 2, "reference": 1, "translation": 1}
    if failure == "repair_timeout":
        assert result["sentence_notes"]["structure"][0]["label"] == "主句"
        assert result["sentence_notes"]["reference_translation"] == result["translation"]
    if failure == "old_component_map":
        assert result["source"] == "model"
        assert result["component_map_reason_codes"]
        assert COMPONENT_MAP_REVISION_KEY not in result
        ledger = tables.model_invocation_ledger
        async with get_engine().begin() as connection:
            await connection.execute(
                ledger.update()
                .where(
                    ledger.c.invocation_key
                    == result["analysis_id"].removeprefix("annotation_analysis_")
                )
                .values(response_payload=result)
            )

        pending = asyncio.create_task(submit())
        try:
            await asyncio.wait_for(recovery_started.wait(), timeout=5)
            concurrent = await submit()
            assert concurrent[1]["snapshot"]["result"]["component_retry_available"] is True
        finally:
            release_recovery.set()
        recovered = await pending
        assert recovered[0] == complete[0]
        assert recovered[1]["value"]["module"] == "translation"
        recovered_result = recovered[-2]["snapshot"]["result"]
        assert recovered_result["component_map_status"] == "complete"
        assert recovered_result["component_retry_available"] is False
        assert recovered_result["translation"] == result["translation"]
        assert (await submit())[1]["snapshot"]["result"] == {**recovered_result, "replayed": True}
        assert calls == {"components": 3, "reference": 1, "translation": 1}

    telemetry = tables.intensive_answer_events.c
    async with get_engine().connect() as connection:
        attempts = (
            await connection.execute(
                sa.select(telemetry.skill_id, telemetry.failure_reason)
                .where(telemetry.task_id == task["task_id"])
                .order_by(telemetry.occurred_at)
            )
        ).all()
    if failure == "translation_timeout":
        assert attempts[0] == (None, "model_timeout")
        assert len(attempts) == 2
    elif failure == "old_component_map":
        assert [item.skill_id for item in attempts] == [
            result["agent_plan"]["skill_id"],
            recovered_result["agent_plan"]["skill_id"],
        ]
    else:
        assert len(attempts) == 1
    assert attempts[-1].skill_id is not None


@pytest.mark.asyncio
async def test_answer_statistics_counts_json_answers_and_skips_standard_analysis_and_replays(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = isolated_clients
    token = "intensive-answer-statistics-integration-test"
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", token)
    get_settings.cache_clear()

    async def statistics() -> dict[str, Any]:
        return dict(
            _json(
                await client.get(
                    "/control/v1/statistics", headers={"Authorization": f"Bearer {token}"}
                )
            )["intensive_reading"]
        )

    baseline = await statistics()
    await client.post(f"{LEARNER}/auth/guest-login")
    run = await _command(client, "/runs", uuid4().hex, {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"
    span = _first_sentence_span(CATALOG.learner_item(workspace["material"]["content_version_id"]))
    word = span["text_quote"].split()[0]
    body = {"expected_version": task["version"], "span": span, "learner_question": "核对我的译文"}
    _json(await client.post(endpoint, json=body))
    body.update(
        analysis_mode="intensive_reading",
        learner_translation="我的译文",
        learner_component_marks=[
            {"role": "subject", "start": 0, "end": len(word), "text_quote": word}
        ],
    )
    generate = AnnotationAnalysisGateway.generate

    async def answer(
        self: AnnotationAnalysisGateway, req: AnnotationAnalysisRequest, budget: ModelBudget
    ) -> AnnotationAnalysisResult:
        result = await generate(self, req, budget)
        return replace(result, outcome=GatewayOutcome.VALIDATED_MODEL, translation="参考译文")

    monkeypatch.setattr(AnnotationAnalysisGateway, "generate", answer)
    initial = _json(await client.post(endpoint, json=body))
    assert _json(await client.post(endpoint, json=body))["replayed"] is True
    follow_up = {
        **body,
        "follow_up": {
            "target_kind": "sentence",
            "target_label": "原句",
            "target_content": span["text_quote"],
            "question": "请解释这处判断",
        },
    }
    follow = _json(await client.post(endpoint, json=follow_up))
    assert follow["follow_up_answer"]
    assert _json(await client.post(endpoint, json=follow_up))["replayed"] is True
    invalid = await client.post(endpoint, json={**body, "expected_version": task["version"] + 1})
    assert invalid.status_code == 409
    current = await statistics()
    assert current["succeeded"] == baseline["succeeded"] + 2
    assert current["failed"] == baseline["failed"] + 1
    assert current["initial"]["failed"] == baseline["initial"]["failed"] + 1
    for kind in ("initial", "follow_up"):
        assert current[kind]["succeeded"] == baseline[kind]["succeeded"] + 1
    counts = Counter({row["skill_id"]: row["count"] for row in current["skills"]})
    counts.subtract({row["skill_id"]: row["count"] for row in baseline["skills"]})
    assert +counts == Counter(
        [initial["agent_plan"]["skill_id"], follow["agent_plan"]["skill_id"], None]
    )
    reasons = Counter({row["reason"]: row["count"] for row in current["failures"]})
    reasons.subtract({row["reason"]: row["count"] for row in baseline["failures"]})
    assert +reasons == {"expected_version_mismatch": 1}
    assert current["success_rate"] == current["succeeded"] / (
        current["succeeded"] + current["failed"]
    )


@pytest.mark.asyncio
async def test_intensive_follow_up_calls_dictionary_and_records_both_model_turns(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = isolated_clients
    token = uuid4().hex
    for key, value in {
        "PIGFIVE_CONTROL_TOKEN": token,
        "PIGFIVE_MODEL_ADAPTER": "deepseek",
        "PIGFIVE_ENABLE_REMOTE_MODEL_CALLS": "true",
        "PIGFIVE_DEEPSEEK_API_KEY": "test-key",
        "PIGFIVE_DEEPSEEK_BASE_URL": "https://model.example.test",
        "PIGFIVE_DEEPSEEK_CHAT_MODEL": "deepseek-flash",
        "PIGFIVE_MODEL_OPERATION_OVERRIDES": "{}",
        "PIGFIVE_PROVIDER_RATE_LIMIT_ENABLED": "false",
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()

    await client.post(f"{LEARNER}/auth/guest-login")
    run = (await _command(client, "/runs", uuid4().hex, {}, 201))["workflow_run_id"]
    workspace = _json(await client.get(f"{LEARNER}/runs/{run}/workspace"))
    task = workspace["task"]
    item = CATALOG.learner_item(workspace["material"]["content_version_id"])
    span = _first_sentence_span(item)
    sentence = span["text_quote"]
    analysis = next(
        word
        for match in re.finditer(r"\b[A-Za-z]{4,}\b", sentence)
        if (word := analyze_word(match.group(), sentence, require_in_context=True))
        and word.entry is not None
    )
    mark = sentence.split()[0]
    body: dict[str, Any] = {
        "expected_version": task["version"],
        "span": span,
        "analysis_mode": "intensive_reading",
        "learner_question": "核对我的译文",
        "learner_translation": "这是学习者的译文。",
        "learner_component_marks": [
            {"role": "subject", "start": 0, "end": len(mark), "text_quote": mark}
        ],
        "follow_up": {
            "target_kind": "sentence",
            "target_label": "原句",
            "target_content": sentence,
            "question": f"用考研词典查一下 {analysis.word}。",
        },
    }
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"
    control = {"Authorization": f"Bearer {token}"}
    config = _json(await client.get("/control/v1/agent", headers=control))
    tool = next(tool for tool in config["tools"] if tool["name"] == DICTIONARY_LOOKUP_TOOL)
    assert tool["enabled"] is True
    tool_calls = [
        {
            "id": call_id,
            "type": "function",
            "function": {"name": "lookup_dictionary", "arguments": json.dumps({"word": word})},
        }
        for call_id, word in [("call_hit", analysis.word), ("call_outside", "unrelatedword")]
    ]
    answer = {"answer": "这是词条对应的语境解释。", "evidence_quotes": [analysis.word]}
    requests: list[dict[str, Any]] = []

    async def fake_provider(_: object, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://model.example.test/chat/completions"
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["thinking"] == {"type": "disabled"}
        message: dict[str, Any] = {"content": json.dumps(answer)}
        finish = "stop"
        if len(requests) == 1:
            assert payload["tool_choice"] == "auto"
            assert [spec["function"]["name"] for spec in payload["tools"]] == ["lookup_dictionary"]
            message = {"role": "assistant", "content": None, "tool_calls": tool_calls}
            finish = "tool_calls"
        elif len(requests) == 2:
            assert payload["tool_choice"] == "none"
            assistant, hit, outside = payload["messages"][-3:]
            assert assistant["tool_calls"] == tool_calls
            assert hit["role"] == outside["role"] == "tool"
            assert (hit["tool_call_id"], outside["tool_call_id"]) == ("call_hit", "call_outside")
            assert analysis.entry is not None
            assert json.loads(hit["content"])["dictionary_ref"] == analysis.entry.provider_ref
            assert json.loads(outside["content"]) == {"error": "dictionary_word_outside_selection"}
        else:
            assert "tools" not in payload
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_provider)
    result = _json(await client.post(endpoint, json=body))
    assert result["source"] == "model"
    assert result["follow_up_answer"]["evidence_quotes"] == [analysis.word]
    assert _json(await client.post(endpoint, json=body))["analysis_id"] == result["analysis_id"]
    assert len(requests) == 2

    policy_endpoint = f"/control/v1/tools/{DICTIONARY_LOOKUP_TOOL}/policy"
    policy_version = tool["policy_version"]
    disabled = _json(
        await client.put(
            policy_endpoint,
            headers=control,
            json={"enabled": False, "expected_version": policy_version},
        )
    )
    try:
        body["follow_up"]["question"] += " 请解释它在句中的用法。"
        assert _json(await client.post(endpoint, json=body))["source"] == "model"
        assert len(requests) == 3
    finally:
        _json(
            await client.put(
                policy_endpoint,
                headers=control,
                json={"enabled": True, "expected_version": disabled["policy_version"]},
            )
        )

    records = _json(await client.get("/control/v1/invocations?kind=audit", headers=control))
    assert sorted(
        row["status"]
        for row in records["items"]
        if row["workflow_run_id"] == run and row["name"] == f"tool.{DICTIONARY_LOOKUP_TOOL}"
    ) == ["dictionary_word_outside_selection", "succeeded"]
    records = _json(await client.get("/control/v1/invocations?kind=model", headers=control))
    assert [
        row["total_tokens"]
        for row in records["items"]
        if row["workflow_run_id"] == run and row["name"] == "intensive_reading_follow_up"
    ] == [120, 120, 120]


@pytest.mark.asyncio
@pytest.mark.parametrize("same_meaning_and_wording", [False, True])
async def test_cached_contradiction_rechecks_only_translation_and_streams_the_reference(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    same_meaning_and_wording: bool,
) -> None:
    client, _ = isolated_clients
    await client.post(f"{LEARNER}/auth/guest-login")
    run = await _command(client, "/runs", f"echo-{uuid4().hex}", {}, 201)
    workspace = _json(await client.get(f"{LEARNER}/runs/{run['workflow_run_id']}/workspace"))
    task = workspace["task"]
    span = _first_sentence_span(CATALOG.learner_item(workspace["material"]["content_version_id"]))
    mark = span["text_quote"].split()[0]
    reference = "这是依据英语原句独立生成的译文。"
    learner = reference[:-1] if same_meaning_and_wording else "非常复古"
    body = {
        "delivery": "modules",
        "analysis_mode": "intensive_reading",
        "expected_version": task["version"],
        "span": span,
        "learner_question": "请核对这一次的译文。",
        "learner_translation": learner,
        "learner_component_marks": [
            {"role": "subject", "start": 0, "end": len(mark), "text_quote": mark}
        ],
    }

    async def submit() -> list[dict[str, Any]]:
        response = await client.post(
            f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze",
            headers={"Accept": "text/event-stream"},
            json=body,
        )
        return [
            json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
        ]

    fixture = (await submit())[-2]["snapshot"]["result"]
    old = {
        **fixture,
        "source": "model",
        "component_map_status": "complete",
        "component_map_reason_codes": [],
        "sentence_components": [
            {
                "role": "subject",
                "text_quote": mark,
                "start": 0,
                "end": len(mark),
                "explanation": "原句主语。",
            }
        ],
        "translation": learner,
        "translation_review": {
            "summary": "译文与原文所表达的意思完全无关。",
            "strengths": [],
            "issues": [
                {
                    "kind": "logic",
                    "source_quote": mark,
                    "learner_excerpt": None,
                    "explanation": "译文与原文所表达的意思无关。",
                    "suggestion": "先译出原句核心动作。",
                }
            ],
        },
    }
    del old["translation_retry_available"]
    ledger = tables.model_invocation_ledger
    # Simulate a persisted pre-upgrade run with no independent reference/diagnosis stages.
    async with get_engine().begin() as connection:
        await connection.execute(
            ledger.delete().where(
                ledger.c.task_id == task["task_id"],
                ledger.c.tool_name == "reading.analyze_selection.module.v1",
            )
        )
        await connection.execute(
            ledger.update()
            .where(
                ledger.c.invocation_key == old["analysis_id"].removeprefix("annotation_analysis_")
            )
            .values(response_payload=old)
        )
    calls: list[str | None] = []
    generate = AnnotationAnalysisGateway.generate

    async def answer(
        self: AnnotationAnalysisGateway, req: AnnotationAnalysisRequest, budget: ModelBudget
    ) -> AnnotationAnalysisResult:
        calls.append(req.intensive_module)
        result = await generate(self, req, budget)
        if req.intensive_module == "reference":
            return replace(result, outcome=GatewayOutcome.VALIDATED_MODEL, translation=reference)
        assert (
            req.intensive_module == "translation"
            and req.intensive_reference_translation == reference
        )
        return replace(result, outcome=GatewayOutcome.VALIDATED_MODEL)

    monkeypatch.setattr(AnnotationAnalysisGateway, "generate", answer)
    events = await submit()
    assert [event["value"]["module"] for event in events if event["type"] == "CUSTOM"] == [
        "components",
        "reference",
        "translation",
        "teaching",
    ]
    assert events[2]["value"]["result"] == {"translation": reference}
    final = events[-2]["snapshot"]["result"]
    assert final["translation"] == reference and final["translation_retry_available"] is False
    assert final["sentence_components"] == old["sentence_components"]
    assert (await submit())[1]["snapshot"]["result"] == {**final, "replayed": True}
    assert calls == (["reference"] if same_meaning_and_wording else ["reference", "translation"])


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


async def _practice_with_legacy_imported_material(
    client: httpx2.AsyncClient, learner_id: str, key: str
) -> None:
    material_id = f"training_material_{uuid4().hex}"
    job = new_material_job(
        material_id=material_id,
        learner_id=learner_id,
        title="A Shared Garden",
        paragraphs=[
            "The town started a shared garden on an empty piece of public land.",
            "Although the soil was poor, volunteers improved it over several seasons.",
            "The garden now gives neighbors a reason to spend time outdoors together.",
        ],
        focus_points=[],
        goal="Read for evidence",
        origin="learner_imported",
        now=datetime.now(UTC),
    )
    async with get_engine().begin() as connection:
        await connection.execute(tables.personalized_training_materials.insert().values(**job))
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
async def test_obsidian_archives_original_wrong_grammar_submission_once(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    tmp_path: Path,
) -> None:
    client, _ = isolated_clients
    learner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    pair = _json(await client.post(f"{LEARNER}/assets/obsidian-plugin-connections"))
    plugin_data = tmp_path / PLUGIN_DATA
    plugin_data.parent.mkdir(parents=True)
    plugin_data.write_text(
        json.dumps(
            {
                "connectionId": pair["connection_id"],
                "syncSecret": pair["sync_secret"],
            }
        ),
        encoding="utf-8",
    )

    run = await _command(client, "/runs", f"wrong-grammar-{uuid4().hex}", {}, 201)
    task = run["current_task_id"]
    endpoint = f"{LEARNER}/tasks/{task}/grammar-challenge/verify"
    original_answer = "  my unedited answer  "
    for attempt in (original_answer, original_answer.strip()):
        checked = _json(await client.post(endpoint, json={"correction": attempt}))
        assert checked["verification_correct"] is False

    history = await read_history(tmp_path, learner["nickname"])
    [error] = [record for record in history.records if record.kind is SourceKind.ERROR]
    [article] = [record for record in history.records if record.kind is SourceKind.ARTICLE]
    assert error.text == original_answer
    assert error.payload["aggregate_id"] == task
    assert error.article_key == article.article_key
    assert article.text
    with pytest.raises(ValueError, match="Vault"):
        await read_history(tmp_path, "another learner")


@pytest.mark.asyncio
async def test_practice_pack_uses_reading_and_bound_plugin_flows(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient], tmp_path: Path
) -> None:
    client, other = isolated_clients
    learner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    owner = learner["learner_id"]
    pair = _json(await client.post(f"{LEARNER}/assets/obsidian-plugin-connections"))
    second = _json(await client.post(f"{LEARNER}/assets/obsidian-plugin-connections"))
    second_import = await client.post(
        f"{LEARNER}/obsidian-sync/{second['connection_id']}/import",
        headers={"Authorization": f"Bearer {second['sync_secret']}"},
        json={"schema_version": "learning-context/v1", "vault_name": "Other Vault", "entries": []},
    )
    assert second_import.status_code == 200
    plugin_data = tmp_path / PLUGIN_DATA
    plugin_data.parent.mkdir(parents=True)
    config = {
        "connectionId": pair["connection_id"],
        "syncSecret": pair["sync_secret"],
        "allowedFolders": "PigFive Wiki/raw/inbox",
        "wikiMigrated": True,
    }
    options = {
        "vault": tmp_path,
        "nickname": learner["nickname"],
        "start": date(2026, 9, 28),
        "zone": ZoneInfo("America/Los_Angeles"),
    }
    plugin_data.write_text(json.dumps({**config, "maxNotes": 47}), encoding="utf-8")
    with pytest.raises(ValueError, match="剩余容量"):
        async with get_engine().begin() as conn:
            await import_practice_pack(conn, **options)
    plugin_data.write_text(json.dumps(config), encoding="utf-8")
    async with get_engine().begin() as conn:
        seeded = await import_practice_pack(conn, **options)
        assert (seeded.raw_count, seeded.materials_added, seeded.assets_added) == (159, 24, 48)
    async with get_engine().begin() as conn:
        again = await import_practice_pack(conn, **options)
        assert (again.materials_added, again.assets_added) == (0, 0)

    queue = await client.get(f"{LEARNER}/training-materials")
    assert queue.status_code == 200
    assert len(queue.json()) == 24 and all(item["training_eligible"] for item in queue.json())
    assert _json(await client.get(f"{LEARNER}/training-history"))["items"] == []
    reading = next(item for item in queue.json() if item["title"].endswith("at Number Twelve"))
    mid = reading["material_id"]
    _json(await other.post(f"{LEARNER}/auth/guest-login"), 201)
    assert (await other.get(f"{LEARNER}/training-materials")).json() == []

    key = f"practice-{uuid4().hex}"
    workspace = await _command(client, f"/runs/personalized/{mid}", key, {}, 201)
    run = workspace["run"]
    async with get_engine().connect() as conn:
        source_row = await owned_material_row(conn, owner, mid)
        assert source_row is not None
    material = personalized_learner_item(source_row)
    assert [para["text"] for para in material["paragraphs"]] == reading["paragraphs"]
    assert workspace["material"]["question"]["options"] == [
        {"option_id": item["option_id"], "text": item["text"]}
        for item in material["question_bank"][0]["options"]
    ]
    await _finish_reading(
        client,
        workspace,
        key,
        source=material,
        grammar_answer=personalized_grammar_challenge(source_row).answer,
    )
    run_id = run["workflow_run_id"]
    run = await _command(
        client, f"/runs/{run_id}/advance", f"{key}-advance", {"expected_version": run["version"]}
    )
    await _wrap_up(client, run, key)
    (snapshot,) = await _snapshots(owner, run_id)
    assert snapshot["content_version_id"] == mid and snapshot["is_correct"] is True

    other_exports = await client.get(
        f"{LEARNER}/obsidian-sync/{second['connection_id']}/exports",
        headers={"Authorization": f"Bearer {second['sync_secret']}"},
    )
    assert other_exports.status_code == 200 and other_exports.json() == []
    sync_path = f"{LEARNER}/obsidian-sync/{pair['connection_id']}"
    auth = {"Authorization": f"Bearer {pair['sync_secret']}"}
    exports = await client.get(f"{sync_path}/exports?wiki_managed=true", headers=auth)
    assert exports.status_code == 200 and len(exports.json()) == 48
    exported = next(
        item
        for item in exports.json()
        if item["kind"] == "vocabulary" and item["title"].endswith("at Number Twelve")
    )
    asset_id = exported["asset_id"]
    assert asset_id in source_row["objective_bundle"]["source_asset_ids"]
    body = exported["initial_content"]
    assert "runoff" in body
    correction = next(
        item
        for item in exports.json()
        if item["kind"] == "exam_skill" and item["title"].endswith("at Number Twelve")
    )
    assert "\n\n".join(reading["paragraphs"]) in correction["initial_content"]
    source_key = "PigFive Wiki/raw/inbox/rain-garden-vocabulary.md"
    observed = {
        "source_key": source_key,
        "content_hash": sha256(body.encode()).hexdigest(),
        "modified_at": datetime.now(UTC).isoformat(),
    }
    ack_data = {
        **observed,
        "vault_name": "Study",
        "export_id": exported["export_id"],
        "delivery_generation": exported["delivery_generation"],
    }
    wrong_ack = await client.post(
        f"{sync_path}/exports/{correction['asset_id']}/ack", headers=auth, json=ack_data
    )
    assert wrong_ack.status_code == 409
    ack = await client.post(
        f"{sync_path}/exports/{asset_id}/ack",
        headers=auth,
        json=ack_data,
    )
    assert ack.status_code == 200, ack.text
    entry = {
        **observed,
        "document_id": asset_id,
        "asset_id": asset_id,
        "title": exported["title"],
        "kind": exported["kind"],
        "tags": exported["tags"],
        "excerpt": body,
        "study_excerpt": body,
    }
    inventory = {
        "schema_version": "learning-context/v1",
        "vault_name": "Study",
        "scope_version": 0,
        "wiki_managed": True,
        "entries": [entry],
    }
    synced = await client.post(
        f"{sync_path}/import",
        headers=auth,
        json=inventory,
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["organization"] is None
    _json(await client.post(f"{sync_path}/exports/{asset_id}/ack", headers=auth, json=ack_data))
    asset = _json(await client.get(f"{LEARNER}/assets/{asset_id}"))
    assert asset["sync_status"] == "synced"
    stars = await asyncio.gather(
        *(
            client.post(
                f"{LEARNER}/assets/{asset_id}/star",
                json={"starred": True, "expected_version": asset["version"]},
            )
            for _ in range(2)
        )
    )
    assert sorted(response.status_code for response in stars) == [200, 409]
    assert (await other.get(f"{LEARNER}/assets/{asset_id}")).status_code == 404
    async with get_engine().begin() as conn:
        assert await publish_next_revision(conn, learner_id=owner)
        recalls = await evidence_rows(
            conn, owner, search_terms=("runoff",), eligible_assets=frozenset({asset_id})
        )
        assert recalls

    second_path = f"{LEARNER}/obsidian-sync/{second['connection_id']}"
    second_auth = {"Authorization": f"Bearer {second['sync_secret']}"}
    conflict = _json(
        await client.post(
            f"{second_path}/import",
            headers=second_auth,
            json={**inventory, "vault_name": "Other Vault"},
        )
    )
    assert conflict["conflicts"][0]["reason"] == "source_bound_to_another_vault"
    wiki_options = {"timezone": "America/Los_Angeles"}
    assert (
        await client.post(f"{sync_path}/wiki", headers=second_auth, json=wiki_options)
    ).status_code == 401
    wiki = _json(await client.post(f"{sync_path}/wiki", headers=auth, json=wiki_options))
    assert "159 条练习记录" in wiki["files"]["index.md"]
    assert "COLLOCATES_WITH" in wiki["files"]["schema.md"]
    graph = json.loads(wiki["files"]["graph.json"])
    assert graph["counts"]["note"] == 1
    assert graph["coverage"]["span_days"] == 1
    garden = next(path for path in graph["node_paths"].values() if "number-twelve" in path)
    assert "because" in wiki["files"][garden] and "therefore" in wiki["files"][garden]
    unchanged = _json(
        await client.post(
            f"{sync_path}/wiki",
            headers=auth,
            json={**wiki_options, "known_source_digest": wiki["source_digest"]},
        )
    )
    assert unchanged["files"] is None
    isolated = _json(
        await client.post(f"{second_path}/wiki", headers=second_auth, json=wiki_options)
    )
    assert "note" not in json.loads(isolated["files"]["graph.json"])["counts"]

    _json(
        await client.post(
            f"{sync_path}/import",
            headers=auth,
            json={
                **inventory,
                "scope_version": synced.json()["scope_version"],
                "entries": [],
            },
        )
    )
    narrowed = _json(
        await client.post(
            f"{sync_path}/wiki",
            headers=auth,
            json={**wiki_options, "known_source_digest": wiki["source_digest"]},
        )
    )
    assert "note" not in json.loads(narrowed["files"]["graph.json"])["counts"]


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
    assert history["items"][0]["material_title"] == workspace["material"]["title"]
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
    await _practice_with_legacy_imported_material(client, learner["learner_id"], f"{key}-imported")


@pytest.mark.asyncio
async def test_word_analysis_uses_selected_occurrence_and_replays_the_lookup(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
) -> None:
    client, _ = isolated_clients
    _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    paragraph = "The town opened a bank account to fund a garden on the river bank."
    article = "\n\n".join(
        [
            paragraph,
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
    assert material["status"] == "ready"
    workspace = await _command(
        client, f"/runs/personalized/{material_id}", f"word-{uuid4().hex}", {}, 201
    )
    task = workspace["task"]
    task_path = f"/tasks/{task['task_id']}"
    paragraph_id = workspace["material"]["paragraphs"][0]["paragraph_id"]
    for index, meaning, count in (
        (paragraph.index("bank"), "银行账户", 1),
        (paragraph.rindex("bank"), "河岸", 2),
    ):
        span = {
            "paragraph_id": paragraph_id,
            "start": index,
            "end": index + 4,
            "text_quote": "bank",
            "text_hash": sha256(b"bank").hexdigest(),
        }
        query = {
            "expected_version": task["version"],
            "span": span,
            "learner_question": "请解释这个词。",
        }
        endpoint = f"{LEARNER}{task_path}/annotations/analyze"
        result = _json(await client.post(endpoint, json=query))
        assert result["source"] == "local_dictionary" and result["analysis_status"] == "resolved"
        assert meaning in result["vocabulary_note"] and result["learning_count"] == count
        replay = _json(await client.post(endpoint, json=query))
        assert replay["replayed"] and replay["learning_count"] == count
    await _command(
        client,
        f"{task_path}/annotations",
        f"word-note-{uuid4().hex}",
        {
            "expected_version": task["version"],
            "kind": "vocabulary",
            "span": span,
            "user_explanation": "river 说明这里是河岸。",
            "analysis": result,
        },
    )
    recommendation = _json(await client.get(f"{LEARNER}{task_path}/learning-skill"))
    assert recommendation["skill_id"] == "reading.word_analysis"


@pytest.mark.asyncio
async def test_word_miss_repairs_model_evidence_and_replays_the_validated_answer(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = isolated_clients
    _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    paragraph = "Mia ran her fastest lap. Ava was still the fastest runner at school."
    article = "\n\n".join(
        [
            paragraph,
            "Although the track was wet, the race continued until the end.",
            "The students encouraged one another and planned to run again on Friday.",
        ]
    )
    material = _json(
        await client.post(
            f"{LEARNER}/training-materials/imported",
            json={"title": "A School Race", "content": article},
        ),
        202,
    )
    workspace = await _command(
        client, f"/runs/personalized/{material['material_id']}", uuid4().hex, {}, 201
    )
    task = workspace["task"]
    word = "fastest"
    start = paragraph.rindex(word)
    selection = analyze_word(word, paragraph, selection_start=start)
    assert selection is not None and selection.entry is None
    body = {
        "expected_version": task["version"],
        "span": {
            "paragraph_id": workspace["material"]["paragraphs"][0]["paragraph_id"],
            "start": start,
            "end": start + len(word),
            "text_quote": word,
            "text_hash": sha256(word.encode()).hexdigest(),
        },
        "learner_question": "请解释这个词在原句中的含义。",
    }
    for key, value in {
        "PIGFIVE_MODEL_ADAPTER": "deepseek",
        "PIGFIVE_ENABLE_REMOTE_MODEL_CALLS": "true",
        "PIGFIVE_DEEPSEEK_API_KEY": "test-key",
        "PIGFIVE_DEEPSEEK_BASE_URL": "https://model.example.test",
        "PIGFIVE_PROVIDER_RATE_LIMIT_ENABLED": "false",
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()

    quotes = iter(["her fastest lap", "the fastest runner at school"])

    async def fake_provider(_: object, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://model.example.test/chat/completions"
        payload = {
            "schema_version": "1.1.0",
            "selection_scope": "word_or_phrase",
            "focus": "vocabulary",
            "translation": None,
            "vocabulary_note": "fastest 是 fast 的最高级。修饰 runner。表示跑得最快。",
            "grammar_structure": [],
            "diagnosis": "这个选区考查形容词最高级及其修饰对象。",
            "breakdown": ["核对选词右侧的 runner。"],
            "next_check": "判断原句比较的是人的速度还是比赛时长。",
            "evidence_quote": next(quotes),
        }
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(payload)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_provider)
    endpoint = f"{LEARNER}/tasks/{task['task_id']}/annotations/analyze"
    result = _json(await client.post(endpoint, json=body))
    assert result["source"] == "model", result
    assert "跑得最快" in result["vocabulary_note"]
    assert result["learning_count"] is None and result["analysis_status"] == "review_required"
    replay = _json(await client.post(endpoint, json=body))
    assert replay["replayed"] and replay["analysis_id"] == result["analysis_id"]
    usage = tables.learner_model_usage_events
    async with get_engine().connect() as connection:
        billed = (
            await connection.scalars(
                sa.select(usage.c.total_tokens).where(
                    usage.c.workflow_run_id == task["workflow_run_id"]
                )
            )
        ).all()
    assert billed == [120, 120]


@pytest.mark.asyncio
@pytest.mark.parametrize("include_exercises", [False, True])
async def test_imported_article_can_be_the_first_reading_session(
    isolated_clients: tuple[httpx2.AsyncClient, httpx2.AsyncClient],
    include_exercises: bool,
) -> None:
    client, _ = isolated_clients
    learner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)
    assert _json(await client.get(f"{LEARNER}/training-history"))["items"] == []

    paragraphs = [
        "A shared garden opened in town.",
        "Volunteers improved the soil over time.",
        "The garden gives neighbors a reason to meet.",
    ]
    exercises = (
        [
            {
                "number": 21,
                "prompt": "Where did the garden open?",
                "options": [
                    {"option_id": "A", "text": "In town."},
                    {"option_id": "B", "text": "At sea."},
                ],
            },
            {
                "number": 22,
                "prompt": "Who improved the soil?",
                "options": [
                    {"option_id": "A", "text": "Farmers."},
                    {"option_id": "B", "text": "Volunteers."},
                ],
            },
        ]
        if include_exercises
        else []
    )
    body: dict[str, Any] = {"title": "A Shared Garden", "content": "\n\n".join(paragraphs)}
    if include_exercises:
        body["exercises"] = exercises
    material = _json(await client.post(f"{LEARNER}/training-materials/imported", json=body), 202)
    assert material["status"] == "ready" and material["training_eligible"]
    assert material["imported_exercise_count"] == len(exercises)
    material_id = material["material_id"]
    async with get_engine().connect() as connection:
        row = await owned_material_row(connection, learner["learner_id"], material_id)
    assert row is not None and row["generation_attempt_count"] == 0
    assert row["graph_thread_id"] is None and row["grammar_annotations"] == []

    key = f"first-imported-{uuid4().hex}"
    workspace = await _command(client, f"/runs/personalized/{material_id}", f"{key}-start", {}, 201)
    run, task, article = workspace["run"], workspace["task"], workspace["material"]
    assert article["content_type"] == "imported_reading"
    assert article["exercises"] == exercises
    assert [part["text"] for part in article["paragraphs"]] == paragraphs
    assert task["completion_gaps"] == []

    run_path = f"/runs/{run['workflow_run_id']}"
    resumed = _json(await client.get(f"{LEARNER}{run_path}/workspace"))
    assert resumed["material"] == article
    task_path = f"/tasks/{task['task_id']}"
    complete_body = {"expected_version": task["version"]}
    imported_answers = {"22": "B"} if include_exercises else {}
    if include_exercises:
        for index, invalid in enumerate(({"21": "C"}, {"23": "B"})):
            rejected = await _command(
                client,
                f"{task_path}/complete",
                f"{key}-invalid-{index}",
                complete_body | {"imported_answers": invalid},
                422,
            )
            assert rejected["reason"] == "invalid_imported_exercise_answer"
        complete_body["imported_answers"] = imported_answers

    completed_task = await _command(client, f"{task_path}/complete", f"{key}-read", complete_body)
    assert completed_task["state"] == "completed"
    assert completed_task["attempts"] == []
    assert completed_task["imported_answers"] == imported_answers
    replay = await _command(client, f"{task_path}/complete", f"{key}-read", complete_body)
    assert replay == completed_task | {"replayed": True}
    resumed = _json(await client.get(f"{LEARNER}{run_path}/workspace"))
    assert resumed["task"]["imported_answers"] == imported_answers
    wrapped = await _command(
        client, f"{run_path}/advance", f"{key}-advance", {"expected_version": run["version"]}
    )
    assert await _snapshots(learner["learner_id"], run["workflow_run_id"]) == []
    completed = await _wrap_up(client, wrapped, key)
    assert completed["stage"] == "completed"
    assert _json(await client.get(f"{LEARNER}{task_path}"))["imported_answers"] == imported_answers

    history = _json(await client.get(f"{LEARNER}/training-history"))
    assert history["summary"]["completed_sessions"] == 1
    assert history["items"][0]["material_title"] == "A Shared Garden"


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

        page_url = f"{url}/page"
        paged_ids = []
        for number in range(1, 5):
            page = _json(await client.get(page_url, params={"page": number}))
            assert (page["page"], page["total_items"], page["total_pages"]) == (number, 31, 4)
            paged_ids.extend(item["material_id"] for item in page["items"])
        assert len(paged_ids) == len(set(paged_ids)) == 31
        assert paged_ids[-1] == tracked
        found = _json(await client.get(page_url, params={"q": " queue ITEM 30 ", "page": 9}))
        assert found["page"] == found["total_items"] == 1
        assert [row["material_id"] for row in found["items"]] == [tracked]
        assert _json(await client.get(page_url, params={"q": "%"}))["total_items"] == 0
        located = _json(await client.get(page_url, params={"locate_material_id": tracked}))
        assert located["page"] == 4
        assert [row["material_id"] for row in located["items"]] == [tracked]
        assert _json(await other.get(page_url, params={"q": "Queue item 30"}))["items"] == []
        scoped = await other.get(page_url, params={"locate_material_id": tracked})
        assert scoped.status_code == 404
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(table.delete().where(table.c.material_id.in_(material_ids)))
