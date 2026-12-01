import asyncio
import hashlib
import hmac
import secrets
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence.tables import learner_email_passwords

# Limit the memory occupied by concurrent scrypt operations in each process.
_password_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="learner-password")
_dummy_hash = f"scrypt-v1${'0' * 32}${'0' * 64}"
_failure_limit = 5
_cooldown = timedelta(minutes=5)


def password_bytes(value: str) -> bytes | None:
    normalized = unicodedata.normalize("NFC", value)
    if not 15 <= len(normalized) <= 128:
        return None
    try:
        return normalized.encode()
    except UnicodeEncodeError:
        return None


def _derive_password(password: bytes, salt: bytes) -> bytes:
    return hashlib.scrypt(password, salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32)


async def hash_password(password: bytes) -> str:
    salt = secrets.token_bytes(16)
    digest = await asyncio.get_running_loop().run_in_executor(
        _password_workers, _derive_password, password, salt
    )
    return f"scrypt-v1${salt.hex()}${digest.hex()}"


async def lock_email_password(connection: AsyncConnection, email: str) -> sa.RowMapping | None:
    # Serialize credential creation, replacement, and login attempts for this email.
    await connection.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"email-password:{email}"},
    )
    result = await connection.execute(
        learner_email_passwords.select().where(learner_email_passwords.c.email == email)
    )
    return result.mappings().one_or_none()


async def save_email_password(
    connection: AsyncConnection, *, email: str, password_hash: str
) -> None:
    await connection.execute(
        insert(learner_email_passwords)
        .values(email=email, password_hash=password_hash)
        .on_conflict_do_update(
            index_elements=[learner_email_passwords.c.email],
            set_={"password_hash": password_hash, "failed_attempts": 0, "blocked_until": None},
        )
    )


async def check_password_attempt(
    connection: AsyncConnection,
    *,
    credential: sa.RowMapping | None,
    password: bytes,
    now: datetime,
) -> bool:
    blocked_until = credential["blocked_until"] if credential is not None else None
    if blocked_until is not None and blocked_until > now:
        return False
    stored = credential["password_hash"] if credential is not None else _dummy_hash
    version, salt, expected = stored.split("$")
    if version != "scrypt-v1":
        return False
    digest = await asyncio.get_running_loop().run_in_executor(
        _password_workers, _derive_password, password, bytes.fromhex(salt)
    )
    if credential is None:
        return False
    matched = hmac.compare_digest(digest, bytes.fromhex(expected))
    previous_failures = credential["failed_attempts"] if blocked_until is None else 0
    failures = 0 if matched else previous_failures + 1
    if not matched or previous_failures or blocked_until is not None:
        await connection.execute(
            learner_email_passwords.update()
            .where(learner_email_passwords.c.email == credential["email"])
            .values(
                failed_attempts=failures,
                blocked_until=now + _cooldown if failures >= _failure_limit else None,
            )
        )
    return matched
