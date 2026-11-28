# ruff: noqa: RUF001
"""Run matched material jobs against local Ollama and a disposable PostgreSQL database."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any, TypedDict, cast
from unittest.mock import patch
from uuid import uuid4

import psycopg
import sqlalchemy as sa
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.integrations.models import model_adapters
from pigfive.materials import personalized_queue
from pigfive.materials.personalized_operations import new_material_job
from pigfive.materials.personalized_reading_content import has_reviewed_reading_package
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import Settings, get_settings
from psycopg import sql
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[2]


class MaterialCase(TypedDict):
    goal: str
    title: str
    paragraphs: list[str]


CASES: dict[str, MaterialCase] = {
    "generated": {
        "goal": "练习 although 引导的让步状语从句，主题为社区共享空间",
        "title": "正在生成个性化阅读",
        "paragraphs": [],
    },
    "imported": {
        "goal": "阅读导入的英文文章并完成证据定位",
        "title": "A Tool Library With Longer Hours",
        "paragraphs": [
            "A neighborhood tool library decided to stay open on Thursday evenings. "
            "The managers wanted residents with daytime jobs to have a chance to borrow tools.",
            "The volunteers tested the longer hours for four weeks because several residents "
            "had asked for a time after work. They kept a count of visits during the test.",
            "Most evening visitors came after six. The volunteers noticed that people often "
            "stopped to ask for advice before choosing what to borrow.",
            "After the test, the managers kept the later Thursday closing time and prepared "
            "a short guide to help new visitors choose a tool.",
        ],
    },
}


def fixture_notes() -> list[dict[str, str]]:
    return cast(
        list[dict[str, str]],
        json.loads(Path(__file__).with_name("selected_notes.json").read_text(encoding="utf-8")),
    )


@contextmanager
def prompt_variant(baseline: bool, notes: list[dict[str, str]]) -> Iterator[None]:
    """Use fixed, already-selected notes and exercise the actual prompt configuration."""

    async def selected_notes(*_: Any, **__: Any) -> list[dict[str, str]]:
        return notes

    def legacy_notes(contexts: tuple[dict[str, Any], ...], **_: Any) -> tuple[str, set[str]]:
        picked = [
            {key: item[key] for key in ("kind", "title", "excerpt", "evidence_kind")}
            for item in contexts[:12]
        ]
        return json.dumps(picked, ensure_ascii=False), {item["title"] for item in picked}

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(personalized_queue, "material_context_rows", selected_notes)
        )
        stack.enter_context(
            patch.object(get_settings(), "personalized_compact_prompts_enabled", not baseline)
        )
        if baseline:
            stack.enter_context(
                patch.object(model_adapters, "personalized_note_context", legacy_notes)
            )
        yield


async def process_until_settled(material_id: str) -> str:
    materials = tables.personalized_training_materials.c
    while True:
        status = await personalized_queue.process_personalized_material(material_id)
        if status != "requested":
            return status
        async with get_engine().connect() as connection:
            retry_at = await connection.scalar(
                sa.select(materials.next_generation_attempt_at).where(
                    materials.material_id == material_id
                )
            )
        if retry_at is None:
            raise RuntimeError("requested material has no scheduled attempt")
        await asyncio.sleep(min(60, max(0.05, (retry_at - datetime.now(UTC)).total_seconds())))


async def compare(case: str, variant: str, notes: list[dict[str, str]]) -> dict[str, Any]:
    identity = LearnerIdentity(
        learner_id=f"eval_{case}_{variant}",
        nickname="Material evaluation",
        email=f"{case}.{variant}@pigfive.invalid",
        invite_code=uuid4().hex[:8],
        account_type="registered",
    )
    material_id = f"eval_{case}_{variant}"
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await ensure_identity_learner(connection, identity, now)
        await connection.execute(
            tables.personalized_training_materials.insert().values(
                new_material_job(
                    **CASES[case],
                    material_id=material_id,
                    learner_id=identity.learner_id,
                    origin="learner_imported" if case == "imported" else "learner_generated",
                    now=now,
                    focus_points=[],
                )
            )
        )
    started = perf_counter()
    status = "15_minute_timeout"
    with prompt_variant(variant == "baseline", notes if case == "generated" else []):
        try:
            async with asyncio.timeout(900):
                status = await process_until_settled(material_id)
        except TimeoutError:
            pass
    elapsed_ms = round((perf_counter() - started) * 1000)
    attempts = tables.model_provider_attempts.c
    materials = tables.personalized_training_materials.c
    events = tables.personalized_material_events.c
    async with get_engine().connect() as connection:
        row = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        materials.material_id == material_id
                    )
                )
            )
            .mappings()
            .one()
        )
        calls = (
            await connection.execute(
                sa.select(
                    attempts.operation,
                    attempts.outcome,
                    attempts.requested_model,
                    attempts.wall_ms,
                    attempts.usage,
                )
                .where(attempts.workflow_run_id == material_id)
                .order_by(attempts.occurred_at)
            )
        ).mappings()
        timeline = (
            await connection.execute(
                sa.select(events.event_type, events.detail)
                .where(events.material_id == material_id)
                .order_by(events.occurred_at)
            )
        ).all()
    return {
        "case": case,
        "variant": variant,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "source_candidates_supplied": len(notes) if case == "generated" else 0,
        "target": [
            item["construction_id"]
            for item in row["objective_bundle"].get("target_grammar_structures", [])
        ],
        "training_eligible": status == "ready" and has_reviewed_reading_package(row),
        "error_code": row["generation_error_code"],
        "events": [event.event_type for event in timeline],
        "repair_events": [
            event.detail
            for event in timeline
            if event.event_type
            in {
                "reading_candidate_retried",
                "semantic_repair_requested",
                "generation_retry_scheduled",
            }
        ],
        "calls": [dict(call) for call in calls],
        "quality_reports": row["quality_reports"],
        "package_for_manual_review": {
            key: row[key]
            for key in (
                "title",
                "paragraphs",
                "question_bank",
                "grammar_annotations",
            )
        },
    }


@contextmanager
def local_database(base: URL) -> Iterator[str]:
    if base.host != "127.0.0.1" or base.port != 5545:
        raise ValueError("evaluation requires the local Compose PostgreSQL on 127.0.0.1:5545")
    name = f"pigfive_cost_{uuid4().hex[:12]}_test"
    connect_url = base.set(drivername="postgresql", database="postgres")
    with psycopg.connect(
        connect_url.render_as_string(hide_password=False), autocommit=True
    ) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield base.set(database=name).render_as_string(hide_password=False)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def run(args: argparse.Namespace) -> None:
    notes = fixture_notes()
    pairs = (
        ("generated", "baseline"),
        ("generated", "candidate"),
        ("imported", "candidate"),
        ("imported", "baseline"),
    )
    try:
        with args.output.open("x", encoding="utf-8") as report:
            for case, variant in pairs:
                if args.case != "all" and case != args.case:
                    continue
                if args.variant != "all" and variant != args.variant:
                    continue
                print(f"Starting {case} {variant}", flush=True)
                result = await compare(case, variant, notes)
                report.write(json.dumps(result, ensure_ascii=False) + "\n")
                report.flush()
                print(
                    f"Finished {case} {variant}: {result['status']} ({len(result['calls'])} calls)",
                    flush=True,
                )
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["all", *CASES], default="all")
    parser.add_argument("--variant", choices=["all", "baseline", "candidate"], default="all")
    parser.add_argument("--model", default="qwen3.5:4b-q4_K_M")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = make_url(Settings.model_fields["database_url"].default.get_secret_value())
    with local_database(base) as database_url:
        os.environ.update(
            {
                "PIGFIVE_ENV": "test",
                "PIGFIVE_DATABASE_URL": database_url,
                "PIGFIVE_MODEL_ADAPTER": "ollama",
                "PIGFIVE_OLLAMA_BASE_URL": "http://127.0.0.1:11434",
                "PIGFIVE_OLLAMA_CHAT_MODEL": args.model,
                "PIGFIVE_MODEL_OPERATION_OVERRIDES": "{}",
                "PIGFIVE_ENABLE_REMOTE_MODEL_CALLS": "true",
                "PIGFIVE_PROVIDER_RATE_LIMIT_ENABLED": "false",
                "PIGFIVE_LANGFUSE_ENABLED": "false",
                "NO_PROXY": "127.0.0.1",
                "no_proxy": "127.0.0.1",
                "PIGFIVE_CONTENT_GENERATION_TIMEOUT_SECONDS": "180",
                "PIGFIVE_CONTENT_REVIEW_TIMEOUT_SECONDS": "180",
            }
        )
        get_settings.cache_clear()
        subprocess.run([str(Path(sys.executable).with_name("pigfive-db"))], cwd=ROOT, check=True)
        asyncio.run(run(args))


if __name__ == "__main__":
    main()
