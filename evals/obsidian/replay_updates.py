# ruff: noqa: RUF001
"""Replay a note edit and withdrawal via the actual running Obsidian desktop plugin."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from uuid import uuid4

import sqlalchemy as sa
from local import ROOT, STATE, eval_env
from pigfive.agent.memory.factual_memory_retrieval import (
    load_and_revalidate_selection,
    retrieve_factual_memories,
)
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings

FILE = ROOT / "evals/obsidian/PigFive-Note-Eval/Corpus/Reading/Last sailing.md"
VERSION_ONE = "Mira handed the steward a folded chart as the ferry left the quay."
VERSION_TWO = "Before leaving the quay, the steward checked the sextant against the harbor chart."
TOPIC = "船上见闻"
BASELINE_HASH = "91fc35378948a97e3dc3697f5b302dc47294fa1a12024f242077a8af9bb62ffa"


def checksum(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def replace_if_unchanged(before: bytes, after: bytes) -> None:
    if FILE.read_bytes() != before:
        raise RuntimeError("笔记在回放期间被其他操作修改，已保留该修改。")
    tmp = FILE.with_name(".eval-" + uuid4().hex + ".tmp")
    tmp.write_bytes(after)
    tmp.replace(FILE)


async def main() -> None:
    os.environ.update(eval_env())
    get_settings.cache_clear()
    learner = json.loads((STATE / "session.json").read_text())["learner_id"]
    original = FILE.read_bytes()
    if checksum(original) != BASELINE_HASH:
        raise RuntimeError("当前笔记与合成样本基线不同。")
    engine = get_engine()
    r, s, t = tables.memory_source_revisions, tables.memory_source_streams, tables.note_study_topics
    stmt = (
        sa.select(s.c.in_scope, r.c.content_hash, r.c.source_revision_id)
        .join(r, r.c.source_revision_id == s.c.retrievable_head_revision_id)
        .where(s.c.learner_id == learner, s.c.stable_document_id == "eval-notebook-10")
    )

    async def wait_for(raw: bytes, *, shared: bool = True):
        deadline = time.monotonic() + 145
        while time.monotonic() < deadline:
            async with engine.connect() as conn:
                row = (await conn.execute(stmt)).mappings().one_or_none()
            if (
                row
                and bool(row["in_scope"]) == shared
                and (not shared or row["content_hash"] == checksum(raw))
            ):
                return row
            await asyncio.sleep(1)
        raise RuntimeError("等待桌面插件同步超时。打开此仓库并确认自动同步已启动。")

    async def evidence(goal: str):
        key = "note-eval-replay:" + uuid4().hex
        async with engine.begin() as conn:
            packet = await retrieve_factual_memories(
                conn,
                learner_id=learner,
                invocation_key=key,
                query_text=goal,
                kinds=frozenset(),
                recently_used_ids=frozenset(),
                limit=6,
            )
        return key, [
            c for c in packet.candidates if c.source_key == "Corpus/Reading/Last sailing.md"
        ]

    async def topic_row(conn):
        p = tables.note_study_passages
        topic_key = (
            sa.select(p.c.topic_key)
            .where(p.c.learner_id == learner, p.c.topic_title == TOPIC)
            .limit(1)
            .scalar_subquery()
        )
        return (
            await conn.execute(
                sa.select(t.c.input_hash, t.c.updated_at).where(
                    t.c.learner_id == learner, t.c.topic_key == topic_key
                )
            )
        ).first()

    from pigfive.integrations.obsidian.study_topics import topic_pages

    current = original
    events = []

    def passed(case: str, observation: str):
        events.append({"id": case, "result": "PASS", "observation": observation})
        print(f"{case} {observation}", flush=True)

    try:
        initial = await wait_for(original)
        pin_key, selected = await evidence("folded chart")
        first = next(c for c in selected if c.claim == VERSION_ONE)

        async def old_claims():
            async with engine.connect() as conn:
                result = await load_and_revalidate_selection(
                    conn,
                    learner_id=learner,
                    invocation_key=pin_key,
                    assertion_version_ids=[first.assertion_version_id],
                )
            assert result is not None
            return [c.claim for c in result[1]]

        async with engine.connect() as conn:
            compiled = await topic_row(conn)
            assert compiled and compiled.input_hash and compiled.updated_at
        metadata_only = original.rstrip() + b" <!--SR:!2027-01-07,4,250-->\n"
        replace_if_unchanged(current, metadata_only)
        current = metadata_only
        print("等待插件上传只改复习日期的版本", flush=True)
        changed = await wait_for(current)
        async with engine.connect() as conn:
            assert await topic_row(conn) == compiled
        assert changed["source_revision_id"] != initial["source_revision_id"]
        passed("T01", "复习日期更新，来源修订变化，专题签名与编译时间保持一致。")

        corrected = original.replace(VERSION_ONE.encode(), VERSION_TWO.encode())
        replace_if_unchanged(current, corrected)
        current = corrected
        await wait_for(current)
        _, updated = await evidence("sextant")
        assert any(c.claim == VERSION_TWO for c in updated) and await old_claims() == [VERSION_ONE]
        passed("T02", "新请求取到订正句，编辑前已选中的版本仍能复核。")

        restricted = corrected.replace(b"---\n", b"---\nbinnagent_sync: false\n", 1)
        replace_if_unchanged(current, restricted)
        current = restricted
        await wait_for(current, shared=False)
        assert not await old_claims() and not (await evidence("sextant"))[1]
        async with engine.connect() as conn:
            topics = {page.title for page in await topic_pages(conn, learner)}
        assert TOPIC not in topics and "渡口与桥梁" in topics
        passed("T03", "撤权后旧清单和新检索均排除该笔记，其他专题仍可读。")

        replace_if_unchanged(current, original)
        current = original
        await wait_for(original)
        assert not await old_claims() and any(
            c.claim == VERSION_ONE for c in (await evidence("folded chart"))[1]
        )
        passed("T04", "重新授权后仅新清单可用，样本原文已恢复。")
        (STATE / "lifecycle.json").write_text(
            json.dumps(events, ensure_ascii=False, indent=2) + "\n"
        )
    finally:
        try:
            if current != original:
                replace_if_unchanged(current, original)
                await wait_for(original)
        finally:
            await dispose_engine()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", help="暂时编辑并恢复本仓库的 Last sailing 样例"
    )
    if not parser.parse_args().execute:
        parser.error("需要 --execute")
    asyncio.run(main())
