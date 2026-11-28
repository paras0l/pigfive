# ruff: noqa: RUF001
"""Start the local corpus evaluation site, or read its dedicated development mailbox."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx2
from pigfive.settings import get_settings
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".run/note-eval"
DATABASE = "pigfive_note_eval"
EMAIL = "notes-eval@pigfive.test"
API = "http://127.0.0.1:8115/learner"


def eval_env() -> dict[str, str]:
    url = make_url(get_settings().database_url.get_secret_value())
    if url.host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("This evaluation site requires PostgreSQL on loopback.")
    return {
        **os.environ,
        "PIGFIVE_ENV": "development",
        "PIGFIVE_DATABASE_URL": url.set(database=DATABASE).render_as_string(hide_password=False),
        "PIGFIVE_EMAIL_DELIVERY_MODE": "console",
        "PIGFIVE_SESSION_COOKIE_NAME": "pigfive_note_eval_session",
        "PIGFIVE_MODEL_ADAPTER": "deterministic_fixture",
        "PIGFIVE_ENABLE_REMOTE_MODEL_CALLS": "false",
        "PIGFIVE_LANGFUSE_ENABLED": "false",
        "PIGFIVE_LEARNER_API_URL": API,
        "NEXT_TELEMETRY_DISABLED": "1",
    }


def latest_code() -> str:
    path = STATE / "api.log"
    if path.is_file():
        pattern = re.compile(
            r"pigfive email verification code for " + re.escape(EMAIL) + r": ([0-9]{6})\b"
        )
        for line in reversed(path.read_text(errors="replace").splitlines()):
            if match := pattern.search(line):
                return match.group(1)
    raise SystemExit("先在评测站向专用测试邮箱请求验证码。")


def write_private(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
    tmp.chmod(0o600)
    tmp.replace(path)


def login(*, create: bool = False) -> None:
    os.umask(0o077)
    with httpx2.Client(base_url=API, trust_env=False, timeout=15) as client:
        session_path = STATE / "session.json"
        if session_path.is_file():
            saved = json.loads(session_path.read_text())
            client.cookies.set(
                "pigfive_note_eval_session", saved["session"], domain="127.0.0.1", path="/"
            )
            me = client.get("/v1/auth/session")
            if me.is_success and me.json().get("email") == EMAIL:
                print("评测账号已登录")
                return
            client.cookies.clear()
        sent = client.post("/v1/auth/email-verifications", json={"email": EMAIL})
        if sent.status_code != 429:
            sent.raise_for_status()
        verified = client.post(
            "/v1/auth/email-verifications/confirm", json={"email": EMAIL, "code": latest_code()}
        )
        verified.raise_for_status()
        identity = {"email": EMAIL, "verification_token": verified.json()["verification_token"]}
        lookup = client.post("/v1/auth/lookup", json=identity)
        lookup.raise_for_status()
        accounts = [a for a in lookup.json()["accounts"] if a["nickname"] == "笔记评测员"]
        if len(accounts) == 1:
            result = client.post(
                "/v1/auth/login", json={**identity, "learner_id": accounts[0]["learner_id"]}
            )
        elif not accounts and create:
            result = client.post(
                "/v1/auth/register",
                json={
                    **identity,
                    "nickname": "笔记评测员",
                    "invite_code": get_settings().bootstrap_invite_code.get_secret_value(),
                },
            )
        else:
            raise SystemExit("无法唯一识别专用评测账号。")
        result.raise_for_status()
        me = client.get("/v1/auth/session")
        me.raise_for_status()
        user = me.json()
        assert user["email"] == EMAIL and user["account_type"] == "registered"
        write_private(
            session_path,
            {
                "learner_id": user["learner_id"],
                "session": client.cookies["pigfive_note_eval_session"],
            },
        )
        print(f"已登录 {user['nickname']} ({user['email']})")


def pair() -> None:
    login(create=True)
    plugin = ROOT / "evals/obsidian/PigFive-Note-Eval/.obsidian/plugins/pigfive-learning-sync"
    config = plugin / "data.json"
    if config.exists():
        raise SystemExit("插件已有配对配置。")
    cookie = json.loads((STATE / "session.json").read_text())["session"]
    with httpx2.Client(
        base_url=API, trust_env=False, cookies={"pigfive_note_eval_session": cookie}
    ) as client:
        response = client.post("/v1/assets/obsidian-plugin-connections")
        response.raise_for_status()
        link = response.json()
        write_private(
            config,
            {
                "apiBaseUrl": API,
                "connectionId": link["connection_id"],
                "syncSecret": link["sync_secret"],
                "allowedFolders": "Corpus",
                "allowedTags": "",
                "maxNotes": 80,
                "maxExcerptCharacters": 900,
                "autoSync": True,
                "sourceHeads": {},
                "scopeVersion": 0,
                "studyFullHeads": {},
            },
        )
    print("插件配对已保存，共享范围为 Corpus")


def start() -> None:
    import socket
    from urllib.parse import urlsplit

    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = eval_env()
    api_python = str(ROOT / ".venv/bin/python")
    web_dir = STATE.parent / "note-eval-web"
    if not (web_dir / ".next/BUILD_ID").is_file():
        web_dir = ROOT / "apps/web"
    processes = {
        "api": (
            [
                api_python,
                "-m",
                "uvicorn",
                "pigfive.entrypoints.api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8115",
            ],
            ROOT,
        ),
        "worker": ([str(ROOT / ".venv/bin/pigfive-worker")], ROOT),
        "web": (
            [
                str(ROOT / "apps/web/node_modules/.bin/next"),
                "start",
                "--hostname",
                "127.0.0.1",
                "--port",
                "3115",
            ],
            web_dir,
        ),
    }
    for name, (command, cwd) in processes.items():
        pidfile = STATE / f"{name}.pid"
        if pidfile.exists():
            pid = int(pidfile.read_text())
            info = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="], text=True, capture_output=True
            )
            match = {
                "api": "pigfive.entrypoints.api.main:app",
                "worker": "pigfive-worker",
                "web": "next-server",
            }[name]
            if info.returncode == 0 and (match in info.stdout or command[0] in info.stdout):
                continue
        if name in {"api", "web"}:
            port = urlsplit(API).port if name == "api" else 3115
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    raise SystemExit(f"{port} 已被其他进程使用。")
        with (STATE / f"{name}.log").open("ab") as logfile:
            proc = subprocess.Popen(
                command,
                env=env,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=logfile,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        pidfile.write_text(str(proc.pid))
    print("评测站 http://127.0.0.1:3115")


if __name__ == "__main__":
    if sys.argv[1:] == ["start"]:
        start()
    elif sys.argv[1:] == ["migrate"]:
        subprocess.run([str(ROOT / ".venv/bin/pigfive-db")], env=eval_env(), cwd=ROOT, check=True)
    elif sys.argv[1:] == ["login"]:
        login()
    elif sys.argv[1:] == ["pair"]:
        pair()
    elif sys.argv[1:] == ["code"]:
        print(latest_code())
    else:
        raise SystemExit(
            "Usage: .venv/bin/python evals/obsidian/local.py {migrate|start|pair|login|code}"
        )
