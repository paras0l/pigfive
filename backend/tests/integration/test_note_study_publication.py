"""Synthetic notes only. Run on a migrated database with a name ending in _test."""

import asyncio
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.agent.memory.factual_memory_retrieval import load_and_revalidate_selection
from pigfive.agent.memory.study_retrieval import evidence_rows
from pigfive.agent.workflows import personalized_generation
from pigfive.agent.workflows.personalized_evidence import complete_sentence_spans
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.integrations.obsidian import study_topics
from pigfive.integrations.obsidian.source_revision_service import set_source_grant
from pigfive.integrations.obsidian.study_publication import publish_next_revision
from pigfive.integrations.obsidian.study_topics import process_next_study_topic, topic_pages
from pigfive.materials.personalized_operations import material_memory_invocation_key
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


def note(key: str, body: str, previous: str | None = None) -> dict[str, object]:
    return dict(
        document_id=f"document-{key}",
        source_key=f"Grammar/{key}.md",
        title=key,
        kind="grammar",
        tags=["topic/让步与主旨"],
        content_hash=sha256(body.encode()).hexdigest(),
        base_content_hash=previous,
        excerpt=body[:900],
        study_body=body,
        study_full=True,
        modified_at=datetime.now(UTC).isoformat(),
    )


@dataclass
class NoteFlow:
    client: httpx2.AsyncClient
    owner: str
    url: str
    auth: dict[str, str]

    async def sync(self, entries: list[dict[str, object]], sequence: int) -> dict:
        resp = await self.client.post(
            self.url,
            headers=self.auth,
            json=dict(
                schema_version="learning-context/v1",
                vault_name="Study",
                entries=entries,
                scope_version=sequence,
            ),
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def publish(self) -> None:
        async with get_engine().begin() as conn:
            while await publish_next_revision(conn, learner_id=self.owner):
                pass

    async def generate(self, goal: str = "练习让步从句") -> tuple[str, list[str]]:
        result = await self.client.post("/v1/training-materials/personalized", json={"goal": goal})
        assert result.status_code == 202, result.text
        mid = result.json()["material_id"]
        async with get_engine().connect() as conn:
            ids = await conn.scalar(
                sa.select(tables.personalized_training_materials.c.source_context_ids).where(
                    tables.personalized_training_materials.c.material_id == mid
                )
            )
        return mid, ids

    async def selected(self, mid: str, ids: list[str]) -> list[str]:
        async with get_engine().connect() as conn:
            result = await load_and_revalidate_selection(
                conn,
                learner_id=self.owner,
                invocation_key=material_memory_invocation_key(mid, automatic_due=False),
                assertion_version_ids=ids,
            )
        assert result is not None
        return [c.claim for c in result[1]]

    async def material(self, mid: str):
        table = tables.personalized_training_materials
        async with get_engine().connect() as conn:
            return (
                (await conn.execute(sa.select(table).where(table.c.material_id == mid)))
                .mappings()
                .one()
            )

    async def grant(self, document_id: str, enabled: bool) -> None:
        streams = tables.memory_source_streams
        async with get_engine().begin() as conn:
            stream = await conn.scalar(
                sa.select(streams.c.source_stream_id).where(
                    streams.c.learner_id == self.owner,
                    streams.c.stable_document_id == f"document-{document_id}",
                )
            )
            assert stream is not None
            await set_source_grant(
                conn,
                learner_id=self.owner,
                source_stream_id=stream,
                purpose="recall_to_agent",
                active=enabled,
            )


@pytest_asyncio.fixture
async def flow(monkeypatch):
    db = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not db:
        pytest.skip("PIGFIVE_TEST_DATABASE_URL is unset")
    assert (sa.make_url(db).database or "").endswith("_test")
    for name, value in {
        "DATABASE_URL": db,
        "ENV": "test",
        "MODEL_ADAPTER": "deterministic_fixture",
        "ENABLE_REMOTE_MODEL_CALLS": "false",
        "LANGFUSE_ENABLED": "false",
    }.items():
        monkeypatch.setenv(f"PIGFIVE_{name}", value)
    await dispose_engine()
    get_settings.cache_clear()
    unique = uuid4().hex
    learner = LearnerIdentity(
        f"study_{unique}", "Study", f"{unique}@pigfive.invalid", unique[:8], "registered"
    )
    owner = learner.learner_id

    async def identity(_: object) -> LearnerIdentity:
        return learner

    monkeypatch.setattr(apps, "resolve_request_identity", identity)
    async with get_engine().begin() as c:
        await ensure_identity_learner(c, learner, datetime.now(UTC))
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=apps.create_learner_app()), base_url="http://test"
        ) as client:
            link = (await client.post("/v1/assets/obsidian-plugin-connections")).json()
            url = f"/v1/obsidian-sync/{link['connection_id']}/import"
            auth = {"Authorization": f"Bearer {link['sync_secret']}"}

            yield NoteFlow(client, owner, url, auth)
    finally:
        await dispose_engine()
        get_settings.cache_clear()


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_topic_review_restores_a_valid_anchor_and_keeps_learner_records_distinct(flow):
    run = await flow.client.post("/v1/runs", headers={"Idempotency-Key": uuid4().hex}, json={})
    assert run.status_code == 201, run.text
    workspace = await flow.client.get(f"/v1/runs/{run.json()['workflow_run_id']}/workspace")
    assert workspace.status_code == 200, workspace.text
    task, material = (workspace.json()[key] for key in ("task", "material"))
    paragraph = material["paragraphs"][0]
    left, right = complete_sentence_spans(paragraph["text"])[0]
    sentence = paragraph["text"][left:right]
    word = next(re.finditer(r"[A-Za-z]{4,}", sentence))
    selection = word.group()
    annotation = await flow.client.post(
        f"/v1/tasks/{task['task_id']}/annotations",
        headers={"Idempotency-Key": uuid4().hex},
        json={
            "expected_version": task["version"],
            "kind": "vocabulary",
            "span": {
                "paragraph_id": paragraph["paragraph_id"],
                "start": left + word.start(),
                "end": left + word.end(),
                "text_quote": selection,
                "text_hash": sha256(selection.encode()).hexdigest(),
            },
            "user_explanation": "第一次理解",
        },
    )
    assert annotation.status_code == 200, annotation.text
    annotation_id = annotation.json()["annotations"][-1]["annotation_id"]
    title = f"生词 / 短语：{selection}"  # noqa: RUF001
    entries = []
    for key, interpretation in [("first", "第一次理解"), ("second", "后来记下的解释")]:
        capture = await flow.client.post(
            "/v1/assets",
            json={
                "kind": "vocabulary",
                "title": title,
                "source_type": "annotation",
                "source_task_id": task["task_id"],
                "source_annotation_id": annotation_id,
            },
        )
        assert capture.status_code == 201, capture.text
        body = (
            f"## 原文证据\n> {selection}\n## 我的解释\n{interpretation}\n"
            "## 学习提示 · H1\n这是一条阅读时的提示。\n## 下次自查\n再定位一次。"
        )
        entry = note(key, body)
        entry.update(
            title=title,
            kind="vocabulary",
            tags=[],
            source_key=f"Words/{key}.md",
            asset_id=capture.json()["asset_id"],
        )
        entries.append(entry)
    await flow.sync(entries, 0)
    await flow.publish()

    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["summary_kind"] == "updating"
    (item,) = page["review_items"]
    assert item["title"] == selection
    (example,) = item["examples"]
    assert example["quote"] == sentence
    assert sentence[example["selection_start"] : example["selection_end"]] == selection
    assert {record["text"] for record in example["records"]} == {"第一次理解", "后来记下的解释"}
    assert all(record["label"] == "我的记录" for record in example["records"])
    assert {source["heading"] for source in page["sources"]} == {"原文证据", "我的解释"}
    assert set(example["refs"]) == {source["ref"] for source in page["sources"]}
    assert example["review"]["state"] == "new"

    await flow.grant("first", False)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["review_items"][0]["examples"][0]["records"] == [
        {"label": "我的记录", "text": "后来记下的解释"}
    ]


async def test_recall_schedule_and_new_reading_use_the_current_card(flow, monkeypatch):
    correction = note(
        "reading",
        "## 阅读订正\nWhich detail explains why the council voted again?\n"
        "- 模拟误选 A · The chair was absent.\n"
        "- 正确选项 B · New data arrived.\n"
        "- 第二次表决是因为新数据。\n"
        "## 原文证据\n> The council voted again after new data arrived.\n"
        "## 阅读原文\nThe council voted again after new data arrived.\n"
        "## 复习安排\n2026-11-30\n",
    )
    correction.update(title="练习包订正 · The council vote")
    unrelated = note("unrelated", "## 用法\nLearn to separate a concession from its main claim.")
    await flow.sync([correction, unrelated], 0)
    await flow.publish()

    async def card():
        pages = (await flow.client.get("/v1/assets/study-topics")).json()
        return next(
            (page["topic_key"], example)
            for page in pages
            for item in page["review_items"]
            for example in item["examples"]
            if item["title"] == "The council vote"
        )

    topic, example = await card()
    assert example["question"] == "Which detail explains why the council voted again?"
    assert example["quote"] == "The council voted again after new data arrived."
    assert {record["label"] for record in example["records"]} == {
        "模拟误选",
        "正确选项",
        "订正记录",
    }
    review = example["review"]
    assert review["state"] == "new"
    select = dict(topic_key=topic, card_id=review["card_id"], content_hash=review["content_hash"])
    rate_path = "/v1/assets/study-topics/review"
    command = dict(**select, rating="remembered", version=0, request_id=uuid4().hex)
    first, replay = await asyncio.gather(
        flow.client.post(rate_path, json=command), flow.client.post(rate_path, json=command)
    )
    assert first.status_code == replay.status_code == 200
    saved = first.json()
    assert saved == replay.json()
    assert saved["version"] == 1 and saved["state"] == "scheduled"
    assert (await card())[1]["review"] == saved
    assert (
        await flow.client.post(rate_path, json=command | {"request_id": uuid4().hex})
    ).status_code == 409

    early = await flow.client.post(
        rate_path, json=command | {"request_id": uuid4().hex, "version": 1}
    )
    assert early.status_code == 200
    assert early.json()["version"] == 2 and early.json()["due_at"] == saved["due_at"]
    reviews = tables.note_topic_reviews
    async with get_engine().begin() as conn:
        await conn.execute(
            reviews.update()
            .where(reviews.c.learner_id == flow.owner, reviews.c.card_id == review["card_id"])
            .values(due_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert (await card())[1]["review"]["state"] == "due"
    second = await flow.client.post(
        rate_path, json=command | {"request_id": uuid4().hex, "version": 2}
    )
    assert second.status_code == 200
    assert datetime.fromisoformat(second.json()["due_at"]) > datetime.now(UTC) + timedelta(days=2)
    again = await flow.client.post(
        rate_path, json=command | {"request_id": uuid4().hex, "version": 3, "rating": "again"}
    )
    assert again.status_code == 200
    assert datetime.fromisoformat(again.json()["due_at"]) < datetime.now(UTC) + timedelta(
        minutes=11
    )

    generate_path = "/v1/training-materials/personalized/study-card"
    practice = dict(**select, request_id=uuid4().hex)
    requested = await flow.client.post(generate_path, json=practice)
    assert requested.status_code == 202, requested.text
    mid = requested.json()["material_id"]
    assert (await flow.client.post(generate_path, json=practice)).json()["material_id"] == mid
    ids = (await flow.material(mid))["source_context_ids"]
    selected = await flow.selected(mid, ids)
    assert set(selected) == {
        example["question"],
        example["quote"],
        "模拟误选 A · The chair was absent.",
        "正确选项 B · New data arrived.",
        "第二次表决是因为新数据。",
    }
    injected: list[str] = []
    original = personalized_generation.generate_personalized_reading

    async def observe_card_contexts(contexts, **kwargs):
        injected.extend(context["excerpt"] for context in contexts)
        return await original(contexts, **kwargs)

    monkeypatch.setattr(
        personalized_generation, "generate_personalized_reading", observe_card_contexts
    )
    assert await process_personalized_material(mid) == "ready"
    assert set(injected) == set(selected)

    revision = note(
        "reading",
        str(correction["study_body"]).replace("第二次表决是因为新数据。", "新数据促成第二次表决。"),
        str(correction["content_hash"]),
    )
    revision.update(title=correction["title"])
    await flow.sync([revision, unrelated], 1)
    await flow.publish()
    revised = (await card())[1]["review"]
    assert revised["card_id"] == review["card_id"]
    assert revised["content_hash"] != review["content_hash"] and revised["state"] == "new"
    assert (await flow.client.post(rate_path, json=command)).status_code == 404

    await flow.grant("reading", False)
    assert await flow.selected(mid, ids) == []
    assert (await flow.client.post(rate_path, json=command)).status_code == 404
    assert (
        await flow.client.post(generate_path, json=practice | {"request_id": uuid4().hex})
    ).status_code == 404


async def test_import_and_existing_topics_follow_the_managed_folder_and_keep_real_quotes(flow):
    example = "She bought fresh vegetables."
    template_line = "> [!binn-example] 我的例句"
    body = f"# 句型笔记\n> {example}\n{template_line}\n"
    entry = note("句型笔记", body)
    entry.update(
        source_key="BinnAgentX/02-Grammar/子目录/句型笔记.md", kind="reading_skill", tags=[]
    )
    await flow.sync([entry], 0)
    asset = (await flow.client.get("/v1/assets")).json()[0]
    assert asset["kind"] == "grammar"
    await flow.publish()
    p, a, t = (
        tables.note_study_passages,
        tables.learning_asset_index,
        tables.note_study_topics,
    )
    old_template_id = f"old_template_{flow.owner}"
    async with get_engine().begin() as conn:
        current = (await conn.execute(sa.select(p).where(p.c.learner_id == flow.owner))).mappings()
        passage = dict(current.one())
        assert passage["topic_key"] == "grammar" and passage["quote"] == example

        # Reproduce the metadata and quotes already stored by the earlier importer.
        await conn.execute(
            a.update()
            .where(a.c.learner_id == flow.owner)
            .values(
                asset_kind="reading_skill", document_uri="obsidian://open?vault=Study&file=old.md"
            )
        )
        await conn.execute(
            p.update()
            .where(p.c.learner_id == flow.owner)
            .values(
                topic_key="reading_skill",
                topic_title="阅读技巧",
                quote=f"> {example}",
                start_offset=body.index(f"> {example}"),
            )
        )
        await conn.execute(
            p.insert().values(
                {
                    **passage,
                    "passage_id": old_template_id,
                    "topic_key": "reading_skill",
                    "topic_title": "阅读技巧",
                    "quote": template_line,
                    "start_offset": body.index(template_line),
                }
            )
        )
        await conn.execute(t.delete().where(t.c.learner_id == flow.owner))
        candidates = await evidence_rows(conn, flow.owner, kinds=frozenset({"grammar"}))
        assert [row["memory_id"] for row in candidates] == [passage["passage_id"]]
        pinned = await evidence_rows(conn, flow.owner, pinned_ids=[old_template_id])
        assert [row["claim"] for row in pinned] == [template_line]

    old_asset = (await flow.client.get("/v1/assets")).json()[0]
    assert old_asset["kind"] == "grammar" and old_asset["asset_id"] == asset["asset_id"]
    assert parse_qs(urlsplit(old_asset["document_uri"]).query)["file"] == [entry["source_key"]]
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert (page["topic_key"], page["title"], page["source_count"]) == ("grammar", "语法", 1)
    source = page["sources"][0]
    assert source["quote"] == example and source["start_offset"] == body.index(example)
    assert await process_next_study_topic(learner_id=flow.owner)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["summary_kind"] == "extractive"
    assert (await flow.sync([entry], 1))["conflicts"] == []


async def test_full_content_scope_must_match_a_directory_boundary(flow):
    entry = note("scope", "Only the chosen path is in scope.")
    entry["source_key"] = "Notes-backup/scope.md"
    entry["authorized_content"] = {
        "scope_prefix": "Notes",
        "content": entry["study_body"],
        "content_hash": entry["content_hash"],
    }
    response = await flow.client.post(
        flow.url,
        headers=flow.auth,
        json={
            "schema_version": "learning-context/v1",
            "vault_name": "Study",
            "entries": [entry],
            "scope_version": 0,
        },
    )
    assert response.status_code == 422
    assert "authorized_content_scope_mismatch" in response.text
    entry["source_key"] = "Notes/nested/scope.md"
    assert (await flow.sync([entry], 0))["imported"] == 1


async def test_sync_publication_pinned_worker_and_topic_withdrawal(flow):
    old = "Although introduces a concessive clause."
    latest = "Although introduces a concession. Locate the main assertion."
    a, b = (
        note("student-notebook", old),
        note("second-notebook", "Although the road was steep, the team arrived."),
    )
    await flow.sync([a, b], 0)
    assert (await flow.generate())[1] == []
    await flow.publish()
    first, ids = await flow.generate()
    assert len(ids) == 2 and old in await flow.selected(first, ids)
    assert await process_next_study_topic(learner_id=flow.owner)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["source_count"] == 2 and page["summary_kind"] == "extractive"
    a2 = note("student-notebook", "x" * 1100 + "\n# 订正\n" + latest, str(a["content_hash"]))
    await flow.sync([a2, b], 1)
    queued, queued_ids = await flow.generate()
    assert old in await flow.selected(queued, queued_ids)
    await flow.publish()
    new, new_ids = await flow.generate()
    assert latest in await flow.selected(new, new_ids)
    assert old in await flow.selected(first, ids)
    assert await process_personalized_material(first) == "ready"
    assert await process_next_study_topic(learner_id=flow.owner)
    fresh = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert any(s["quote"] == latest and s["start_offset"] > 900 for s in fresh["sources"])
    async with get_engine().connect() as conn:
        assert await topic_pages(conn, f"other_{flow.owner}") == []

    # Scope withdrawal is explicit and versioned. A delayed inventory cannot restore it.
    await flow.sync([b], 2)
    stale = await flow.client.post(
        flow.url,
        headers=flow.auth,
        json=dict(
            schema_version="learning-context/v1",
            vault_name="Study",
            entries=[a2, b],
            scope_version=1,
        ),
    )
    assert stale.status_code == 409
    visible = (await flow.client.get("/v1/assets/study-topics")).json()
    assert latest not in str(visible) and old not in str(visible)
    assert await process_personalized_material(new) == "ready"
    assert await flow.selected(queued, queued_ids) == [str(b["excerpt"])]
    await flow.sync([a2, b], 3)
    assert old not in await flow.selected(queued, queued_ids)
    most_recent, active = await flow.generate()
    assert latest in await flow.selected(most_recent, active)

    for enabled in (False, True):
        await flow.grant("student-notebook", enabled)
    assert latest not in await flow.selected(most_recent, active)


async def test_due_learning_evidence_selects_a_note_and_preserves_its_asset(flow):
    a = note("one", "Although it rained, the event continued.")
    b = note("two", "Although the trail was narrow, she continued.")
    await flow.sync([a, b], 0)
    await flow.publish()
    assets = tables.learning_asset_index
    async with get_engine().begin() as conn:
        asset_id = await conn.scalar(
            assets.update()
            .where(
                assets.c.learner_id == flow.owner,
                assets.c.display_title == "two",
            )
            .values(
                evidence_count=3, evidence_status="hinted_usable", next_review_at=datetime.now(UTC)
            )
            .returning(assets.c.asset_id)
        )
    mid, ids = await flow.generate("巩固阅读理解")
    assert (await flow.selected(mid, ids))[0] == b["study_body"]
    assert asset_id in str((await flow.material(mid))["objective_bundle"])
    items = tables.memory_retrieval_items
    async with get_engine().connect() as conn:
        reasons = await conn.scalar(
            sa.select(items.c.reason_codes).where(
                items.c.assertion_version_id == ids[0],
                items.c.stage == "SELECTED",
                items.c.rank == 1,
            )
        )
    assert {"review_due", "learning_evidence"} <= set(reasons)
    assert (await flow.generate("photosynthesis"))[1] == []
    assert (await flow.generate("今天复习 photosynthesis"))[1] == []


async def test_scheduling_only_edit_reuses_citations_and_stale_branch_cannot_publish(flow):
    a = note("student", "# Patterns\nAlthough the road was steep, we arrived.")
    await flow.sync([a], 0)
    await flow.publish()
    assert await process_next_study_topic(learner_id=flow.owner)
    first = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    a2 = note("student", a["study_body"] + " <!--SR:!2026-12-20,12,249-->", a["content_hash"])
    await flow.sync([a2], 1)
    await flow.publish()
    assert not await process_next_study_topic(learner_id=flow.owner)
    second = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert second["summary_kind"] == first["summary_kind"] == "extractive"
    assert second["sources"][0]["ref"] == first["sources"][0]["ref"]
    assert second["sources"][0]["source_revision_id"] != first["sources"][0]["source_revision_id"]
    assert second["sources"][0]["quote"] == "Although the road was steep, we arrived."
    branch = note("student", "Outdated conflicting edition.", a["content_hash"])
    assert (await flow.sync([branch], 2))["conflicts"]
    a3 = note("student", "The final corrected version.", a2["content_hash"])
    assert not (await flow.sync([a3], 3))["conflicts"]
    await flow.publish()
    assert (await flow.client.get("/v1/assets/study-topics")).json()[0]["sources"][0][
        "quote"
    ] == a3["study_body"]


async def test_full_text_withdrawal_survives_an_out_of_date_edit(flow):
    a = note("student", "x" * 950 + "\nAlthough the hidden example matters, keep it private.")
    await flow.sync([a], 0)
    await flow.publish()
    mid, ids = await flow.generate("hidden")
    assert len(ids) == 1
    smaller = note("student", "A conflicting update.", "0" * 64)
    smaller.pop("study_body")
    smaller["study_full"] = False
    assert (await flow.sync([smaller], 1))["conflicts"]
    assert await flow.selected(mid, ids) == []
    assert await process_personalized_material(mid) == "ready"
    assert (await flow.material(mid))["source_context_ids"] == []
    assert (await flow.client.get("/v1/assets/study-topics")).json() == []
    await flow.publish()
    assert (await flow.generate("hidden"))[1] == []
    assert "keep it private" not in (await flow.client.get("/v1/assets/study-topics")).text


async def test_withdrawal_after_article_discards_checkpoint_and_rebuilds(flow, monkeypatch):
    a = note("withdrawn", "Although it was cold, she arrived.")
    b = note("remaining", "Although the bus was late, she arrived.")
    await flow.sync([a, b], 0)
    await flow.publish()
    mid, ids = await flow.generate()
    first_thread = (await flow.material(mid))["graph_thread_id"]
    original = personalized_generation.generate_personalized_reading
    sent = []

    async def revoke_after_article(contexts, **kwargs):
        sent.append([c["title"] for c in contexts])
        article = await original(contexts, **kwargs)
        if len(sent) == 1:
            await flow.grant("withdrawn", False)
        return article

    monkeypatch.setattr(
        personalized_generation, "generate_personalized_reading", revoke_after_article
    )
    assert await process_personalized_material(mid) == "requested"
    new = await flow.material(mid)
    assert first_thread != new["graph_thread_id"] and new["paragraphs"] == []
    assert len(new["source_context_ids"]) == 1
    assert await flow.selected(mid, ids) == [b["study_body"]]
    assert await process_personalized_material(mid) == "ready"
    assert set(sent[0]) == {"withdrawn", "remaining"} and sent[1] == ["remaining"]


async def test_topic_worker_cannot_publish_after_a_source_is_removed(flow, monkeypatch):
    a, b = note("one", "Old clue."), note("two", "Remaining clue.")
    await flow.sync([a, b], 0)
    await flow.publish()

    async def late_model(title, sources):
        await flow.grant("one", False)
        return [
            study_topics.TopicPoint(text="Summary from a withdrawn note.", refs=[sources[0].ref])
        ], "synthesis"

    with monkeypatch.context() as patch:
        patch.setattr(study_topics, "synthesize_topic", late_model)
        assert await process_next_study_topic(learner_id=flow.owner)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["summary_kind"] == "updating" and not page["points"]
    assert [s["quote"] for s in page["sources"]] == [b["study_body"]]
    assert await process_next_study_topic(learner_id=flow.owner)
    assert (await flow.client.get("/v1/assets/study-topics")).json()[0][
        "summary_kind"
    ] == "extractive"


async def test_excerpt_page_upgrades_after_model_enabled_without_a_note_edit(flow, monkeypatch):
    from pydantic_ai.models.test import TestModel

    a = note("student", "Although it rained, we left.")
    await flow.sync([a], 0)
    await flow.publish()
    assert await process_next_study_topic(learner_id=flow.owner)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["summary_kind"] == "extractive"
    ref = page["sources"][0]["ref"]
    summary = study_topics.TopicSummary(
        points=[study_topics.TopicPoint(text="让步关系。", refs=[ref])]
    )
    model = TestModel(custom_output_text=summary.model_dump_json())
    monkeypatch.setattr(
        study_topics, "extraction_model_config", lambda _: ("local", "test", "test")
    )
    monkeypatch.setattr(study_topics, "model_from_settings", lambda _: model)
    assert await process_next_study_topic(learner_id=flow.owner)
    updated = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert (
        updated["points"] == summary.model_dump()["points"]
        and updated["summary_kind"] == "synthesis"
    )
    assert not await process_next_study_topic(learner_id=flow.owner)


async def test_topic_timeout_keeps_cited_excerpts_visible(flow, monkeypatch):
    source = note("cause", "We stayed because the road was flooded.")
    await flow.sync([source], 0)
    await flow.publish()

    async def time_out(title, sources):
        raise TimeoutError

    monkeypatch.setattr(study_topics, "synthesize_topic", time_out)
    assert await process_next_study_topic(learner_id=flow.owner)
    page = (await flow.client.get("/v1/assets/study-topics")).json()[0]
    assert page["summary_kind"] == "extractive"
    assert page["points"] == [{"text": source["study_body"], "refs": [page["sources"][0]["ref"]]}]
    assert not await process_next_study_topic(learner_id=flow.owner)


async def test_a_burst_of_edits_only_indexes_the_latest_pending_revision(flow):
    a1 = note("burst", "First approved example.")
    await flow.sync([a1], 0)
    await flow.publish()
    a2 = note("burst", "Second interim example.", a1["content_hash"])
    a3 = note("burst", "Third corrected example.", a2["content_hash"])
    await flow.sync([a2], 1)
    await flow.sync([a3], 2)
    assert (await flow.client.get("/v1/assets/study-topics")).json()[0]["sources"][0][
        "quote"
    ] == a1["study_body"]
    await flow.publish()
    revs = tables.memory_source_revisions
    async with get_engine().connect() as conn:
        states = (
            (
                await conn.execute(
                    sa.select(revs.c.server_revision, revs.c.study_indexed_at.is_not(None))
                    .where(revs.c.learner_id == flow.owner)
                    .order_by(revs.c.server_revision)
                )
            )
            .tuples()
            .all()
        )
    assert states == [(1, True), (2, False), (3, True)]
    mid, ids = await flow.generate("corrected")
    assert await flow.selected(mid, ids) == [a3["study_body"]]
