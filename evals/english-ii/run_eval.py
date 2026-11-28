# ruff: noqa: RUF001
"""Replay a learner's Obsidian inventory and submit live material requests from the web UI."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg
import sqlalchemy as sa
import yaml
from pigfive.agent.runtime.langgraph_runtime import open_postgres_checkpointer
from pigfive.integrations.obsidian.study_publication import publish_next_revision
from pigfive.materials.personalized_queue import (
    process_next_personalized_material,
    requeue_interrupted_personalized_materials,
)
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from psycopg import sql

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VAULT = HERE / "许言的英语二手记"
EMAIL = "xuyan-english2@pigfive.test"
GOAL = (
    "考研英语二。围绕图书馆晚间开放（library hours），练习 although 让步从句，"
    "判断作者的主张与证据。请写一篇新的英文阅读。"
)
CASES = [
    ("A1", GOAL, ["语法", "阅读"]),
    ("A2", GOAL, ["语法", "阅读"]),
    ("A3", GOAL, ["语法", "阅读"]),
    (
        "B",
        "考研英语二。参考公交笔记（bus delay, average, commuter），"
        "在新语境里练习用上下文判断词义，区分平均数和个人经历。",
        ["词汇", "阅读"],
    ),
    (
        "C",
        "考研英语二。我容易把推断当成事实。请结合邻里投票（ballot, attendance, inference）"
        "写一篇新阅读，训练识别证据支持的结论。",
        ["阅读"],
    ),
]
LABELS = {"词汇": "vocabulary", "语法": "grammar", "阅读": "reading_skill"}
TERMINAL = {"ready", "rejected", "generation_failed", "awaiting_review", "in_progress", "completed"}


def save(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")
    tmp.replace(path)


def prep_db(batch, fixture):
    original = get_settings()
    base = sa.make_url(original.database_url.get_secret_value())
    if base.host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("A local PostgreSQL instance is required")
    if not fixture and (
        original.model_adapter != "ollama"
        or urlsplit(original.ollama_base_url).hostname not in {"127.0.0.1", "localhost", "::1"}
    ):
        raise ValueError("The live experiment uses the configured local Ollama model")
    name = "pigfive_en2_" + batch + "_test"
    with psycopg.connect(
        base.set(drivername="postgresql", database="postgres").render_as_string(
            hide_password=False
        ),
        autocommit=True,
    ) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    os.environ.update(
        PIGFIVE_DATABASE_URL=base.set(database=name).render_as_string(hide_password=False),
        PIGFIVE_ENV="test",
        PIGFIVE_EMAIL_DELIVERY_MODE="console",
        PIGFIVE_LANGFUSE_ENABLED="false",
        PIGFIVE_SESSION_COOKIE_NAME="pigfive_en2_eval",
        PIGFIVE_LEARNER_IDENTITY_ADAPTER="session",
        PIGFIVE_MODEL_ADAPTER="deterministic_fixture" if fixture else "ollama",
        PIGFIVE_ENABLE_REMOTE_MODEL_CALLS="false" if fixture else "true",
        NEXT_TELEMETRY_DISABLED="1",
    )
    get_settings.cache_clear()
    subprocess.run([sys.executable, "-m", "pigfive.entrypoints.setup_database"], check=True)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def web_checkout(batch):
    source = ROOT / "apps/web"
    build = ROOT / ".run" / ("en2-web-" + batch)
    build.mkdir(exist_ok=True)
    for name in ("app", "src"):
        if not (build / name).is_dir():
            shutil.copytree(source / name, build / name)
    for name in ("next.config.ts", "package.json", "tsconfig.json"):
        if not (build / name).is_file():
            shutil.copy2(source / name, build / name)
    for name in ("node_modules", "public"):
        if not (build / name).exists():
            (build / name).symlink_to(source / name, target_is_directory=True)
    digest = hashlib.sha256()
    for directory in ("app", "src"):
        for path in sorted((build / directory).rglob("*")):
            if path.is_file():
                digest.update(
                    path.relative_to(build).as_posix().encode() + b"\0" + path.read_bytes()
                )
    return build, digest.hexdigest()


def service(stack, args, folder, log, ready):
    output = stack.enter_context(log.open("wb"))
    proc = subprocess.Popen(
        args, cwd=folder, stdout=output, stderr=output, stdin=subprocess.DEVNULL
    )

    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    stack.callback(stop)
    with httpx.Client(trust_env=False, timeout=2) as client:
        for _ in range(90):
            if proc.poll() is not None:
                break
            try:
                if client.get(ready).is_success:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.5)
    raise RuntimeError("Service unavailable, see " + str(log))


async def queue_worker():
    await requeue_interrupted_personalized_materials()
    last_recovery = time.monotonic()
    while True:
        if time.monotonic() - last_recovery > 30:
            await requeue_interrupted_personalized_materials()
            last_recovery = time.monotonic()
        if not await process_next_personalized_material():
            await asyncio.sleep(0.5)


def authenticate(client, logfile):
    def post(path, data):
        res = client.post("/v1/auth/" + path, json=data)
        res.raise_for_status()
        return res.json()

    sent = client.post("/v1/auth/email-verifications", json={"email": EMAIL})
    if sent.status_code == 429:
        time.sleep(int(sent.headers["Retry-After"]) + 1)
        sent = client.post("/v1/auth/email-verifications", json={"email": EMAIL})
    sent.raise_for_status()
    pattern = "pigfive email verification code for " + re.escape(EMAIL) + r": (\d{6})"
    codes = re.findall(pattern, logfile.read_text())
    if not codes:
        raise RuntimeError("No fresh development verification code in the test service log")
    confirm = post("email-verifications/confirm", {"email": EMAIL, "code": codes[-1]})
    identity = {"email": EMAIL, "verification_token": confirm["verification_token"]}
    accounts = post("lookup", identity)["accounts"]
    if accounts:
        return post("login", {**identity, "learner_id": accounts[0]["learner_id"]})["learner_id"]
    return post(
        "register",
        {
            **identity,
            "nickname": "许言",
            "invite_code": get_settings().bootstrap_invite_code.get_secret_value(),
        },
    )["learner_id"]


def inventory():
    entries = []
    for path in sorted((VAULT / "BinnAgentX").rglob("*.md")):
        raw = path.read_text()
        _, header, body = raw.split("---\n", 2)
        meta = yaml.safe_load(header)
        brief = re.sub(r"[#>*_`]", " ", body)
        entries.append(
            dict(
                document_id=meta["binnagent_document_id"],
                title=meta["title"],
                kind=meta["binnagent_kind"],
                source_key=path.relative_to(VAULT).as_posix(),
                tags=meta["tags"],
                content_hash=hashlib.sha256(raw.encode()).hexdigest(),
                excerpt=" ".join(brief.split())[:900],
                study_excerpt=body[:900],
                study_full=True,
                study_body=raw,
                modified_at=datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
            )
        )
    if len(entries) != 70 or len({e["document_id"] for e in entries}) != len(entries):
        raise ValueError("Expected 70 distinct study notes")
    return entries


async def sync(client, owner, state, out, *, periodic=False):
    entries = inventory()
    before = client.get("/v1/assets/obsidian-plugin-status")
    before.raise_for_status()
    if not state.exists():
        link = client.post("/v1/assets/obsidian-plugin-connections")
        link.raise_for_status()
        save(state, {**link.json(), "scope_version": 0})
    link = json.loads(state.read_text())
    body = dict(
        schema_version="learning-context/v1",
        scope_version=link["scope_version"],
        vault_name=VAULT.name,
        entries=entries,
    )
    full_bodies = {entry["document_id"]: entry["study_body"] for entry in entries}
    for entry in entries:
        if previous := link.get("source_heads", {}).get(entry["document_id"]):
            entry["base_content_hash"] = previous
            if previous == entry["content_hash"]:
                entry.pop("study_body")
    url = f"/v1/obsidian-sync/{link['connection_id']}/import"
    headers = {"Authorization": "Bearer " + link["sync_secret"]}
    response = client.post(url, json=body, headers=headers)
    if response.status_code == 409 and "scope_version" in response.json()["detail"]:
        body["scope_version"] = response.json()["detail"]["scope_version"]
        response = client.post(url, json=body, headers=headers)
    while response.status_code == 409 and "study_body_required" in response.json()["detail"]:
        required = response.json()["detail"]["study_body_required"]
        entry = next(e for e in entries if e["document_id"] == required)
        if "study_body" in entry:
            break
        entry["study_body"] = full_bodies[required]
        response = client.post(url, json=body, headers=headers)
    response.raise_for_status()
    data = response.json()
    link.update(scope_version=data["scope_version"], source_heads=data["source_heads"])
    save(state, link)
    if data["conflicts"] or len(data["source_heads"]) != len(entries):
        raise ValueError("Incomplete or conflicted inventory")
    while True:
        async with get_engine().begin() as conn:
            if not await publish_next_revision(conn, learner_id=owner):
                break
    p = tables.note_study_passages
    async with get_engine().connect() as conn:
        passages, assets = (
            await conn.execute(
                sa.select(sa.func.count(), sa.func.count(sa.distinct(p.c.asset_id))).where(
                    p.c.learner_id == owner
                )
            )
        ).one()
    status = client.get("/v1/assets/obsidian-plugin-status")
    status.raise_for_status()
    if assets != len(entries) or status.json()["synced_context_count"] != len(entries):
        raise ValueError("Mismatch between Vault, plugin inventory and searchable notes")
    save(
        out / "同步.json",
        {
            "vault": VAULT.name,
            "learner_id": owner,
            "notes": assets,
            "searchable_passages": passages,
            "plugin_status": status.json(),
            "sha256_by_path": {e["source_key"]: e["content_hash"] for e in entries},
        },
    )
    with (out / "插件同步.jsonl").open("a") as log:
        log.write(
            json.dumps(
                {
                    "at": status.json()["last_synced_at"],
                    "before": before.json(),
                    "after": status.json()["connection_state"],
                    "notes": assets,
                    "scope_version": data["scope_version"],
                    "full_bodies_sent": sum("study_body" in e for e in entries),
                }
            )
            + "\n"
        )
    if not periodic:
        print(f"Indexed {assets} notes, {passages} passages", flush=True)


def submit(web_url, client, goal, kinds, screenshot):
    data = {
        "cookie": client.cookies[get_settings().session_cookie_name],
        "cookieName": get_settings().session_cookie_name,
        "url": web_url,
        "goal": goal,
        "kinds": kinds,
        "screenshot": str(screenshot) if screenshot else None,
    }
    result = subprocess.run(
        ["node", str(HERE / "submit.cjs")],
        input=json.dumps(data),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    obj = json.loads(result.stdout)
    if (
        obj["request"] != {"goal": goal or "巩固阅读理解", "kinds": [LABELS[k] for k in kinds]}
        or obj["material"]["request_origin"] != "learner_generated"
    ):
        raise ValueError("Unexpected browser submission")
    return obj


def review_draft(channels):
    """Keep the last questions and target sentences available for inspecting a rejection."""
    return {
        "questions": [
            {
                key: question[key]
                for key in ("stem", "options", "answer_option_id", "answer_evidence")
            }
            for question in channels.get("questions", [])
        ],
        "grammar": [
            {"construction_id": item["construction_id"], "span": item["span"]}
            for item in channels.get("grammar_annotations", [])
        ],
    }


async def record(client, mid, owner, path):
    """Read outputs and the actual graph checkpoints without altering their state."""
    previous = json.loads(path.read_text()) if path.exists() else None
    if previous and "review_draft" in previous:
        return previous["view"]
    m, e, invocations, p, r = (
        tables.personalized_training_materials,
        tables.personalized_material_events,
        tables.model_invocation_ledger,
        tables.note_study_passages,
        tables.memory_source_revisions,
    )
    async with get_engine().connect() as conn:
        mat = (
            (
                await conn.execute(
                    sa.select(m).where(m.c.material_id == mid, m.c.learner_id == owner)
                )
            )
            .mappings()
            .one()
        )
        events = (
            (
                await conn.execute(
                    sa.select(e.c.event_type, e.c.stage, e.c.attempt, e.c.occurred_at, e.c.detail)
                    .where(e.c.material_id == mid)
                    .order_by(e.c.event_id)
                )
            )
            .mappings()
            .all()
        )
        ledger = (
            (
                await conn.execute(
                    sa.select(
                        invocations.c.tool_name, invocations.c.status, invocations.c.output_hash
                    )
                    .where(invocations.c.workflow_run_id == mid)
                    .order_by(invocations.c.created_at)
                )
            )
            .mappings()
            .all()
        )
        u = tables.learner_model_usage_events
        usage = (
            (
                await conn.execute(
                    sa.select(
                        u.c.provider,
                        u.c.model,
                        u.c.operation,
                        u.c.input_tokens,
                        u.c.output_tokens,
                        u.c.counting_method,
                    )
                    .where(u.c.learner_id == owner, u.c.workflow_run_id == mid)
                    .order_by(u.c.occurred_at)
                )
            )
            .mappings()
            .all()
        )
        sources = (
            (
                await conn.execute(
                    sa.select(
                        p.c.passage_id, r.c.source_key, p.c.heading, p.c.quote, p.c.start_offset
                    )
                    .join(r, p.c.source_revision_id == r.c.source_revision_id)
                    .where(p.c.learner_id == owner, p.c.passage_id.in_(mat["source_context_ids"]))
                )
            )
            .mappings()
            .all()
        )
    trace = []
    article = {}
    reviews = []
    draft = {}
    async with open_postgres_checkpointer(get_settings().database_url.get_secret_value()) as cp:
        async for item in cp.alist({"configurable": {"thread_id": mat["graph_thread_id"]}}):
            channels = item.checkpoint.get("channel_values", {})
            if not draft and channels.get("questions"):
                draft = review_draft(channels)
            if not article and channels.get("article"):
                article = {
                    key: channels["article"].get(key)
                    for key in (
                        "title",
                        "paragraphs",
                        "focus_points",
                        "source_titles",
                        "source_asset_ids",
                    )
                }
            if channels.get("workflow_status") == "quality_evaluated" and channels.get(
                "review_evidence"
            ):
                reviews.append(
                    {"revision": channels.get("repair_attempts", 0), **channels["review_evidence"]}
                )
            trace.append(
                {
                    "step": item.metadata.get("step"),
                    "updated_channels": item.checkpoint.get("updated_channels", []),
                    "state": channels.get("workflow_status"),
                    "repairs": channels.get("repair_attempts"),
                    "review": (channels.get("review_evidence") or {}).get("verdict"),
                }
            )
    listed = client.get("/v1/training-materials", params={"include_material_id": mid})
    listed.raise_for_status()
    view = next(v for v in listed.json() if v["material_id"] == mid)
    save(
        path,
        dict(
            material=previous["material"]
            if previous
            else {
                k: mat[k]
                for k in (
                    "material_id",
                    "title",
                    "status",
                    "quality_status",
                    "requested_goal",
                    "requested_kinds",
                    "source_kind",
                    "request_origin",
                    "source_context_ids",
                    "generation_attempt_count",
                    "generation_error_code",
                    "runtime_kind",
                    "graph_thread_id",
                    "graph_version",
                    "created_at",
                    "updated_at",
                    "paragraphs",
                    "question_bank",
                    "grammar_annotations",
                    "quality_reports",
                )
            },
            view=previous["view"] if previous else view,
            events=[dict(x) for x in events],
            ledger=[dict(x) for x in ledger],
            sources=[dict(x) for x in sources],
            usage=[dict(x) for x in usage],
            checkpoints=list(reversed(trace)),
            graph_article=article,
            semantic_reviews=list(reversed(reviews)),
            review_draft=draft,
        ),
    )
    return previous["view"] if previous else view


async def experiment(client, web_url, state, out, owner, cases, worker):
    await sync(client, owner, state / "pair.json", out)
    last_sync = time.monotonic()
    ready_ids = []
    blocked_ids = []
    for name, goal, kinds in cases:
        submission = out / (name + "-请求.json")
        if not submission.exists():
            queued = submit(
                web_url,
                client,
                goal,
                kinds,
                out / "生成对话框.png" if name in {"A1", "D"} else None,
            )
            save(submission, queued)
        mid = json.loads(submission.read_text())["material"]["material_id"]
        print(f"{name} {mid} submitted", flush=True)
        while True:
            if worker.poll() is not None:
                raise RuntimeError("Material worker exited; see its local log")
            if time.monotonic() - last_sync >= 60:
                await sync(client, owner, state / "pair.json", out, periodic=True)
                last_sync = time.monotonic()
            results = client.get("/v1/training-materials", params={"include_material_id": mid})
            results.raise_for_status()
            status = next(row["status"] for row in results.json() if row["material_id"] == mid)
            if status in TERMINAL:
                break
            await asyncio.sleep(3)
        view = await record(client, mid, owner, out / (name + "-轨迹.json"))
        print(
            name, view["status"], view["quality_status"], view["generation_elapsed_ms"], flush=True
        )
        if view["status"] in {"ready", "in_progress"}:
            ready_ids.append(mid)
        elif view["status"] in {"rejected", "generation_failed", "awaiting_review"}:
            blocked_ids.append(mid)
    blocked_path = out / "拒绝材料开训.json"
    if blocked_ids and not blocked_path.exists():
        mid = blocked_ids[0]
        attempt = client.post(
            "/v1/runs/personalized/" + mid, headers={"Idempotency-Key": "en2-gate-" + mid}
        )
        save(
            blocked_path,
            {"material_id": mid, "status": attempt.status_code, "response": attempt.json()},
        )
    workspace_path = out / "开始训练.json"
    previous_workspace = json.loads(workspace_path.read_text()) if workspace_path.exists() else {}
    if ready_ids and not previous_workspace.get("trial_answer", {}).get("persisted"):
        mid = ready_ids[0]
        start = client.post(
            "/v1/runs/personalized/" + mid, headers={"Idempotency-Key": "en2-read-" + mid}
        )
        result = {"status": start.status_code, "material_id": mid}
        if start.is_success:
            workspace = start.json()
            check = client.get("/v1/runs/" + workspace["run"]["workflow_run_id"] + "/workspace")
            result.update(
                run=workspace["run"],
                task_id=(workspace.get("task") or {}).get("task_id"),
                material=workspace.get("material"),
                workspace_http=check.status_code,
                same_workspace=check.is_success
                and check.json()["run"]["workflow_run_id"] == workspace["run"]["workflow_run_id"],
            )
            # A fixed first choice exercises persistence independently of the answer key.
            task = workspace["task"]
            question = workspace["material"]["question"]
            choice = question["options"][0]
            reply = client.post(
                "/v1/tasks/" + task["task_id"] + "/attempts",
                headers={"Idempotency-Key": "en2-answer-" + mid},
                json={
                    "expected_version": task["version"],
                    "text": "我的第一次选择是 " + choice["text"],
                    "independence": "independent",
                    "selected_option_id": choice["option_id"],
                },
            )
            result["trial_answer"] = {
                "http": reply.status_code,
                "question_id": question["question_id"],
                "option_id": choice["option_id"],
            }
            if reply.is_success and reply.json()["attempts"]:
                attempt_id = reply.json()["attempts"][-1]["attempt_version_id"]
                reread = client.get(
                    "/v1/runs/" + workspace["run"]["workflow_run_id"] + "/workspace"
                )
                result["trial_answer"]["persisted"] = reread.is_success and any(
                    a["attempt_version_id"] == attempt_id for a in reread.json()["task"]["attempts"]
                )
        else:
            result["error"] = start.json()
        save(workspace_path, result)
    await dispose_engine()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", help="new short batch ID, e.g. live_20261127")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fixture", action="store_true", help="one separate deterministic control run"
    )
    mode.add_argument(
        "--default-only",
        action="store_true",
        help="one fresh learner using the unedited generation dialog",
    )
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9_]{1,32}", args.batch):
        parser.error("Use letters a-z, digits, or underscores")
    os.umask(0o077)
    state = ROOT / ".run/english-ii" / args.batch
    out = HERE / "测试记录" / args.batch
    for folder in (state, out):
        folder.mkdir(parents=True, exist_ok=True)
    prep_db(args.batch, args.fixture)
    api_url = f"http://127.0.0.1:{port()}"
    os.environ["PIGFIVE_LEARNER_API_URL"] = api_url + "/learner"
    with ExitStack() as stack:
        api_log = state / "api.log"
        service(
            stack,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "pigfive.entrypoints.api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(urlsplit(api_url).port),
            ],
            ROOT,
            api_log,
            api_url + "/health/ready",
        )
        web_url = f"http://127.0.0.1:{port()}"
        build, source_hash = web_checkout(args.batch)
        next_cli = str(ROOT / "apps/web/node_modules/.bin/next")
        if not (build / ".next/BUILD_ID").exists():
            subprocess.run([next_cli, "build", "--webpack"], cwd=build, check=True)
        service(
            stack,
            [
                next_cli,
                "start",
                "--hostname",
                "127.0.0.1",
                "--port",
                str(urlsplit(web_url).port),
            ],
            build,
            state / "web.log",
            web_url + "/health",
        )
        client = stack.enter_context(
            httpx.Client(base_url=api_url + "/learner", trust_env=False, timeout=90)
        )
        owner = authenticate(client, api_log)
        settings = get_settings()
        backend_digest = hashlib.sha256()
        for file in sorted((ROOT / "backend/src/pigfive").rglob("*.py")):
            backend_digest.update(
                file.relative_to(ROOT).as_posix().encode() + b"\0" + file.read_bytes()
            )
        model_info = {}
        if not args.fixture:
            with httpx.Client(
                base_url=settings.ollama_base_url, timeout=8, trust_env=False
            ) as local:
                tags = local.get("/api/tags")
                tags.raise_for_status()
                model_info = next(
                    (
                        {"digest": m["digest"], "details": m["details"]}
                        for m in tags.json()["models"]
                        if m["name"] == settings.ollama_chat_model
                    ),
                    {},
                )
                model_info["ollama_version"] = local.get("/api/version").json().get("version")
        environment_file = out / "环境.json"
        batch_history = []
        if environment_file.exists():
            prior = json.loads(environment_file.read_text())
            batch_history = prior.get("web_runtime_history", [])
            if prior.get("web_runtime") != "Next.js start":
                batch_history.append(
                    {
                        "runtime": prior.get("web_runtime"),
                        "completed_submissions": sorted(p.name for p in out.glob("*-请求.json")),
                    }
                )
        save(
            environment_file,
            {
                "database": "pigfive_en2_" + args.batch + "_test",
                "model_adapter": settings.model_adapter,
                "model": None if args.fixture else settings.ollama_chat_model,
                "scenario": "default"
                if args.default_only
                else "control"
                if args.fixture
                else "five_goals",
                "generation_timeout_s": settings.content_generation_timeout_seconds,
                "review_timeout_s": settings.content_review_timeout_seconds,
                "web_runtime": "Next.js start",
                "web_runtime_history": batch_history,
                "web_build_id": (build / ".next/BUILD_ID").read_text().strip(),
                "web_source_sha256": source_hash,
                "backend_source_sha256": backend_digest.hexdigest(),
                "git_head": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                ).strip(),
                "python": sys.version.split()[0],
                "langgraph": version("langgraph"),
                "model_details": model_info,
                "learner_id": owner,
            },
        )
        worker_log = stack.enter_context((state / "worker.log").open("ab"))
        with subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--queue-worker"],
            stdout=worker_log,
            stderr=worker_log,
        ) as worker:
            try:
                cases = (
                    [("D", "", [])] if args.default_only else CASES[:1] if args.fixture else CASES
                )
                asyncio.run(experiment(client, web_url, state, out, owner, cases, worker))
            finally:
                worker.terminate()


if __name__ == "__main__":
    if sys.argv[1:] == ["--queue-worker"]:
        if not (
            sa.make_url(get_settings().database_url.get_secret_value()).database or ""
        ).startswith("pigfive_en2_"):
            raise SystemExit("The evaluation worker requires its own database")
        asyncio.run(queue_worker())
    else:
        main()
