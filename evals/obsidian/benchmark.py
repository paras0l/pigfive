"""Evaluate the published vault with frozen labels and roll back benchmark retrieval traces."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx2
import sqlalchemy as sa
from local import EMAIL, STATE, eval_env
from pigfive.agent.memory.factual_memory_retrieval import (
    retrieve_factual_memories,
    revalidate_memory_packet,
)
from pigfive.materials.grammar_curriculum_service import plan_next_grammar_target
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.progress.learner_level_service import generation_level_context_for_learner
from pigfive.settings import get_settings

HERE = Path(__file__).resolve().parent
VAULT = HERE / "PigFive-Note-Eval"
SITE = "http://127.0.0.1:3115/api/learner"


async def recall(conn, owner, profile, goal, kinds, limit):
    plan = await plan_next_grammar_target(
        conn,
        learner_id=owner,
        goal=goal,
        adaptation_level=str(profile["overall_level"]),
    )
    packet = await retrieve_factual_memories(
        conn,
        learner_id=owner,
        invocation_key="golden-eval:" + uuid4().hex,
        query_text=goal,
        kinds=frozenset(kinds),
        recently_used_ids=frozenset(),
        preferred_construction=plan.construction_id,
        limit=limit,
    )
    return await revalidate_memory_packet(conn, packet)


async def evaluate(strict: bool) -> int:
    os.environ.update(eval_env())
    get_settings.cache_clear()
    labels = json.loads((HERE / "cases.json").read_text())
    credentials = json.loads((STATE / "session.json").read_text())
    async with httpx2.AsyncClient(
        base_url=SITE,
        trust_env=False,
        timeout=15,
        cookies={"pigfive_note_eval_session": credentials["session"]},
    ) as client:

        async def get(path):
            response = await client.get(path)
            response.raise_for_status()
            return response.json()

        user = await get("/v1/auth/session")
        assert user["email"] == EMAIL and user["learner_id"] == credentials["learner_id"]
        status = await get("/v1/assets/obsidian-plugin-status")
        pages = await get("/v1/assets/study-topics")
    documents = labels["documents"]
    codes = {d["path"]: code for code, d in documents.items()}
    wanted_paths = {d["path"] for d in documents.values() if d["shared"]}
    observed_pages = {page["title"]: page for page in pages}
    report = {
        "dataset_version": labels["version"],
        "checked_at": datetime.now(UTC).isoformat(),
        "limit": labels["limit"],
        "connection_state": status["connection_state"],
        "cases": [],
    }
    owner = user["learner_id"]
    try:
        async with get_engine().connect() as conn:
            r, s, g = (
                tables.memory_source_revisions,
                tables.memory_source_streams,
                tables.source_purpose_grants,
            )
            link = tables.obsidian_sync_connections
            published = set(
                await conn.scalars(
                    sa.select(r.c.source_key)
                    .select_from(
                        r.join(s, s.c.retrievable_head_revision_id == r.c.source_revision_id)
                        .join(g, g.c.source_stream_id == s.c.source_stream_id)
                        .join(link, link.c.connection_id == s.c.connection_id)
                    )
                    .where(
                        s.c.learner_id == owner,
                        s.c.provider == "obsidian_plugin",
                        s.c.in_scope,
                        s.c.tombstoned_at.is_(None),
                        g.c.purpose == "recall_to_agent",
                        g.c.active,
                        link.c.revoked_at.is_(None),
                    )
                )
            )
            profile = await generation_level_context_for_learner(conn, owner)
            for group in ("golden", "bad_cases"):
                for case in labels[group]:
                    kind = case.get("kind", "retrieval")
                    issues = []
                    if kind == "scope":
                        page_paths = {
                            src["source_key"] for page in pages for src in page["sources"]
                        }
                        if published != wanted_paths or page_paths != wanted_paths:
                            issues.append("发布或专题来源与授权清单不符")
                        if status["connection_state"] != "active":
                            issues.append("插件未在近期同步")
                        actual = sorted(published)
                    elif kind == "topic":
                        page = observed_pages.get(case["topic"], {})
                        sources = page.get("sources", [])
                        actual = [src["source_key"] for src in sources]
                        if set(actual) != {documents[i]["path"] for i in case["documents"]}:
                            issues.append("专题来源不符")
                        refs = {src["ref"] for src in sources}
                        for src in sources:
                            doc = codes.get(src["source_key"])
                            params = parse_qs(urlparse(src["uri"] or "").query)
                            heading = case["headings"].get(doc, "")
                            if (
                                params.get("vault") != [VAULT.name]
                                or params.get("file") != [src["source_key"] + "#" + heading]
                                or src["quote"] not in (VAULT / src["source_key"]).read_text()
                            ):
                                issues.append("引用无法核对到原文件和标题")
                        points = page.get("points", [])
                        if not points or any(
                            not p["refs"] or not set(p["refs"]) <= refs for p in points
                        ):
                            issues.append("归纳或摘录引用缺失")
                    elif kind == "learning_evidence":
                        actual = []
                        assets = tables.learning_asset_index
                        paths = [documents[i]["path"] for i in case["switch"]]
                        for doc in case["switch"]:
                            savepoint = await conn.begin_nested()
                            try:
                                member = assets.update().where(assets.c.learner_id == owner)
                                await conn.execute(
                                    member.where(assets.c.relative_path.in_(paths)).values(
                                        evidence_count=0,
                                        evidence_status="pending_validation",
                                        next_review_at=None,
                                    )
                                )
                                changed = await conn.execute(
                                    member.where(
                                        assets.c.relative_path == documents[doc]["path"]
                                    ).values(
                                        evidence_count=3,
                                        evidence_status="hinted_usable",
                                        next_review_at=datetime.now(UTC),
                                    )
                                )
                                hits = await recall(
                                    conn,
                                    owner,
                                    profile,
                                    case["query"],
                                    case["kinds"],
                                    labels["limit"],
                                )
                                first = hits[0] if hits else None
                                reasons = list(first.reason_codes) if first else []
                                actual.append(
                                    {
                                        "simulated_due": doc,
                                        "first": codes.get(first.source_key) if first else None,
                                        "reason_codes": reasons,
                                    }
                                )
                                if (
                                    changed.rowcount != 1
                                    or not first
                                    or codes.get(first.source_key) != doc
                                    or not {"learning_evidence", "review_due"} <= set(reasons)
                                ):
                                    issues.append("下列到期且需要提示的义项没有排在首位 " + doc)
                            finally:
                                await savepoint.rollback()
                    else:
                        hits = await recall(
                            conn,
                            owner,
                            profile,
                            case["query"],
                            case.get("kinds", []),
                            labels["limit"],
                        )
                        actual = [
                            {"doc": codes.get(c.source_key, c.source_key), "quote": c.claim}
                            for c in hits
                        ]
                        if case.get("empty") and hits:
                            issues.append("期望无证据")
                        if case.get("first") and (not actual or actual[0]["doc"] != case["first"]):
                            issues.append("首位词义不符")
                        for doc, quote in case.get("evidence", []):
                            match = next(
                                (
                                    c
                                    for c in hits
                                    if c.source_key == documents[doc]["path"] and quote in c.claim
                                ),
                                None,
                            )
                            if match is None:
                                issues.append("缺少来源 " + doc + " 的标注原句")
                            elif "min_offset" in case:
                                p = tables.note_study_passages
                                start = await conn.scalar(
                                    sa.select(p.c.start_offset).where(
                                        p.c.passage_id == match.assertion_version_id
                                    )
                                )
                                raw = (VAULT / match.source_key).read_text()
                                if (
                                    start is None
                                    or start <= case["min_offset"]
                                    or raw[start : start + len(match.claim)] != match.claim
                                ):
                                    issues.append("授权全文的原句偏移不符")
                    state = (
                        ("KNOWN_MISS" if case.get("known_gap") else "FAIL")
                        if issues
                        else ("RECOVERED" if case.get("known_gap") else "PASS")
                    )
                    report["cases"].append(
                        {
                            "id": case["id"],
                            "group": group,
                            "result": state,
                            "actual": actual,
                            "issues": issues,
                        }
                    )
                    print(f"{case['id']} {state}  {case['description']}", flush=True)
            await conn.rollback()  # discard retrieval traces from this benchmark
    finally:
        await dispose_engine()
    counts = {
        key: sum(row["result"] == key for row in report["cases"])
        for key in ("PASS", "KNOWN_MISS", "RECOVERED", "FAIL")
    }
    report["counts"] = counts
    (STATE / "benchmark.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(counts)
    return int(bool(counts["FAIL"] or (strict and counts["KNOWN_MISS"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="已知漏召也返回非零状态")
    raise SystemExit(asyncio.run(evaluate(parser.parse_args().strict)))
