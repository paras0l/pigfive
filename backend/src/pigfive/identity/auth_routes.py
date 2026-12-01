import hmac
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.identity.email_passwords import (
    check_password_attempt,
    hash_password,
    lock_email_password,
    password_bytes,
    save_email_password,
)
from pigfive.identity.learner_auth import (
    SYNTHETIC_LEARNER_ID,
    EmailDeliveryError,
    LearnerIdentity,
    create_email_verification_token,
    create_password_login_token,
    deliver_verification_code,
    email_verification_token_is_valid,
    generate_code_salt,
    generate_invite_code,
    hash_experience_code,
    hash_verification_code,
    issue_session,
    new_id,
    normalize_email,
    normalize_experience_code,
    normalize_experience_username,
    normalize_invite_code,
    password_login_token_is_valid,
    resolve_request_identity,
    revoke_session,
    utc_now,
    verification_code_matches,
)
from pigfive.identity.learner_auth import (
    generate_verification_code as _generate_verification_code,
)
from pigfive.integrations.obsidian.obsidian_organizer import enqueue_login_organization
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

auth_router = APIRouter(prefix="/v1/auth", tags=["learner-auth"])
LEARNER_ID_PATTERN = r"^learner_[a-z0-9_]{8,120}$"


class PasswordRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def without_secret_input(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=[
                        {key: error[key] for key in ("loc", "msg", "type")}
                        for error in exc.errors()
                    ],
                ) from None

        return without_secret_input


password_router = APIRouter(route_class=PasswordRoute)


def generate_verification_code() -> str:
    """Test seam around the cryptographically random production generator."""
    return _generate_verification_code()


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def normalized_email(cls, value: str) -> str:
        return normalize_email(value)


class ConfirmEmailRequest(EmailRequest):
    code: str = Field(pattern=r"^\d{6}$")


class VerifiedEmailRequest(EmailRequest):
    verification_token: str = Field(min_length=20, max_length=2048)


class LoginRequest(VerifiedEmailRequest):
    learner_id: str = Field(pattern=LEARNER_ID_PATTERN)


class PasswordLoginRequest(EmailRequest):
    password: SecretStr


class PasswordAccountLoginRequest(EmailRequest):
    login_token: str = Field(min_length=20, max_length=2048)
    learner_id: str = Field(pattern=LEARNER_ID_PATTERN)


class PasswordUpdateRequest(PasswordLoginRequest):
    current_password: SecretStr | None = None
    verification_token: str | None = Field(default=None, min_length=20, max_length=2048)


class RegisterRequest(VerifiedEmailRequest):
    nickname: str = Field(min_length=1, max_length=100)
    invite_code: str = Field(min_length=1, max_length=32)

    @field_validator("nickname")
    @classmethod
    def normalized_nickname(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("nickname_required")
        return normalized

    @field_validator("invite_code")
    @classmethod
    def normalized_invite(cls, value: str) -> str:
        return normalize_invite_code(value)


class GuestUpgradeRequest(VerifiedEmailRequest):
    invite_code: str = Field(min_length=1, max_length=32)

    @field_validator("invite_code")
    @classmethod
    def normalized_invite(cls, value: str) -> str:
        return normalize_invite_code(value)


class ExperienceLoginRequest(BaseModel):
    experience_code: str = Field(min_length=6, max_length=32)
    username: str = Field(min_length=1, max_length=100)

    @field_validator("experience_code")
    @classmethod
    def normalized_code(cls, value: str) -> str:
        return normalize_experience_code(value)

    @field_validator("username")
    @classmethod
    def normalized_username(cls, value: str) -> str:
        username, _ = normalize_experience_username(value)
        return username


class LearnerAccountView(BaseModel):
    learner_id: str
    nickname: str


class PasswordAccountSelection(BaseModel):
    accounts: list[LearnerAccountView]
    login_token: str


class LearnerIdentityView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    learner_id: str
    nickname: str
    email: str
    invite_code: str
    account_type: str
    invited_count: int = 0


def _require_verified_email(email: str, token: str) -> None:
    if not email_verification_token_is_valid(email=email, token=token, now=utc_now()):
        raise HTTPException(status_code=401, detail="email_verification_required")


def _set_session_cookie(response: Response, token: str, *, max_age: int | None = None) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=max_age or settings.session_ttl_seconds,
        httponly=True,
        secure=settings.env == "production",
        samesite="lax",
        path="/",
    )


async def _resolve_registration_inviter(
    connection: AsyncConnection,
    invite_code: str,
) -> sa.RowMapping | None:
    await connection.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtext('learner-registration'))")
    )
    inviter = (
        (
            await connection.execute(
                sa.select(tables.learners).where(
                    tables.learners.c.invite_code == invite_code,
                    tables.learners.c.account_type == "registered",
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if inviter is not None:
        return inviter
    count = int(
        await connection.scalar(
            sa.select(sa.func.count())
            .select_from(tables.learners)
            .where(
                tables.learners.c.learner_id != SYNTHETIC_LEARNER_ID,
                tables.learners.c.account_type == "registered",
            )
        )
        or 0
    )
    bootstrap = normalize_invite_code(get_settings().bootstrap_invite_code.get_secret_value())
    if count != 0 or not hmac.compare_digest(invite_code, bootstrap):
        raise HTTPException(status_code=400, detail="invalid_invitation_code")
    return None


@auth_router.post("/email-verifications", status_code=status.HTTP_202_ACCEPTED)
async def request_email_verification(body: EmailRequest) -> dict[str, object]:
    settings = get_settings()
    code = generate_verification_code()
    salt = generate_code_salt()
    async with get_engine().begin() as connection:
        await _lock_email_verification(connection, body.email)
        now = utc_now()
        latest = (
            (
                await connection.execute(
                    sa.select(tables.email_verification_challenges)
                    .where(tables.email_verification_challenges.c.email == body.email)
                    .order_by(tables.email_verification_challenges.c.sent_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if latest is not None:
            elapsed = (now - latest["sent_at"]).total_seconds()
            if elapsed < settings.email_verification_resend_seconds:
                retry_after = max(1, settings.email_verification_resend_seconds - int(elapsed))
                raise HTTPException(
                    status_code=429,
                    detail="verification_resend_too_soon",
                    headers={"Retry-After": str(retry_after)},
                )
        try:
            await deliver_verification_code(email=body.email, code=code)
        except EmailDeliveryError as exc:
            raise HTTPException(status_code=503, detail="verification_email_unavailable") from exc
        sent_at = utc_now()
        await connection.execute(
            tables.email_verification_challenges.insert().values(
                challenge_id=new_id("email_challenge"),
                email=body.email,
                code_hash=hash_verification_code(email=body.email, code=code, salt=salt),
                code_salt=salt,
                attempt_count=0,
                sent_at=sent_at,
                expires_at=sent_at
                + timedelta(seconds=settings.email_verification_code_ttl_seconds),
                verified_at=None,
            )
        )
    return {
        "email": body.email,
        "expires_in_seconds": settings.email_verification_code_ttl_seconds,
        "resend_after_seconds": settings.email_verification_resend_seconds,
        "delivery_mode": settings.email_delivery_mode,
    }


async def _lock_email_verification(connection: AsyncConnection, email: str) -> None:
    await connection.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"email-verification:{email}"},
    )


@auth_router.post("/email-verifications/confirm")
async def confirm_email_verification(body: ConfirmEmailRequest) -> dict[str, object]:
    settings = get_settings()
    invalid = False
    async with get_engine().begin() as connection:
        await _lock_email_verification(connection, body.email)
        now = utc_now()
        challenge = (
            (
                await connection.execute(
                    sa.select(tables.email_verification_challenges)
                    .where(tables.email_verification_challenges.c.email == body.email)
                    .order_by(tables.email_verification_challenges.c.sent_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if (
            challenge is None
            or challenge["verified_at"] is not None
            or challenge["expires_at"] <= now
        ):
            invalid = True
        elif challenge["attempt_count"] >= settings.email_verification_max_attempts:
            raise HTTPException(status_code=429, detail="verification_attempts_exhausted")
        else:
            matches = verification_code_matches(
                email=body.email,
                code=body.code,
                salt=challenge["code_salt"],
                expected_hash=challenge["code_hash"],
            )
            await connection.execute(
                tables.email_verification_challenges.update()
                .where(
                    tables.email_verification_challenges.c.challenge_id == challenge["challenge_id"]
                )
                .values(
                    attempt_count=challenge["attempt_count"] + 1,
                    verified_at=now if matches else None,
                )
            )
            invalid = not matches
    if invalid:
        raise HTTPException(status_code=400, detail="verification_code_invalid_or_expired")
    return {
        "email": body.email,
        "verification_token": create_email_verification_token(email=body.email, now=now),
        "expires_in_seconds": settings.email_verification_token_ttl_seconds,
    }


@auth_router.post("/lookup")
async def lookup_accounts(body: VerifiedEmailRequest) -> dict[str, object]:
    _require_verified_email(body.email, body.verification_token)
    async with get_engine().connect() as connection:
        accounts = await _registered_accounts(connection, body.email)
    return {"email": body.email, "accounts": [account.model_dump() for account in accounts]}


async def _registered_accounts(connection: AsyncConnection, email: str) -> list[LearnerAccountView]:
    result = await connection.execute(
        sa.select(tables.learners.c.learner_id, tables.learners.c.nickname)
        .where(
            tables.learners.c.email == email,
            tables.learners.c.account_type == "registered",
        )
        .order_by(tables.learners.c.created_at, tables.learners.c.learner_id)
    )
    return [LearnerAccountView(**row) for row in result.mappings()]


@auth_router.post("/login", response_model=LearnerIdentityView)
async def login(body: LoginRequest, response: Response) -> LearnerIdentity:
    _require_verified_email(body.email, body.verification_token)
    async with get_engine().begin() as connection:
        identity, token = await _open_registered_session(
            connection, email=body.email, learner_id=body.learner_id, now=utc_now()
        )
    _set_session_cookie(response, token)
    return identity


async def _open_registered_session(
    connection: AsyncConnection, *, email: str, learner_id: str, now: datetime
) -> tuple[LearnerIdentity, str]:
    result = await connection.execute(
        sa.select(tables.learners).where(
            tables.learners.c.learner_id == learner_id,
            tables.learners.c.email == email,
            tables.learners.c.account_type == "registered",
        )
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="learner_not_found_for_email")
    invited_count = int(
        await connection.scalar(
            sa.select(sa.func.count())
            .select_from(tables.learners)
            .where(
                tables.learners.c.invited_by_learner_id == learner_id,
                tables.learners.c.account_type == "registered",
            )
        )
        or 0
    )
    token = await issue_session(connection, learner_id, now)
    await enqueue_login_organization(connection, learner_id=learner_id, session_token=token)
    identity = LearnerIdentity(
        learner_id=learner_id,
        nickname=row["nickname"],
        email=email,
        invite_code=row["invite_code"],
        account_type=row["account_type"],
        invited_count=invited_count,
    )
    return identity, token


@password_router.put("/password", status_code=204)
async def update_password(body: PasswordUpdateRequest, request: Request) -> None:
    email_verified = body.verification_token is not None
    if body.verification_token is not None:
        _require_verified_email(body.email, body.verification_token)
    else:
        identity = await resolve_request_identity(request)
        if (
            identity is None
            or identity.account_type != "registered"
            or identity.learner_id == SYNTHETIC_LEARNER_ID
            or identity.email != body.email
        ):
            raise HTTPException(status_code=401, detail="authentication_required")

    password = password_bytes(body.password.get_secret_value())
    if password is None:
        raise HTTPException(status_code=422, detail="invalid_password_length")
    new_hash = await hash_password(password)
    authorized = True
    async with get_engine().begin() as connection:
        credential = await lock_email_password(connection, body.email)
        if email_verified and not await _registered_accounts(connection, body.email):
            raise HTTPException(status_code=404, detail="learner_not_found_for_email")
        if not email_verified and credential is not None:
            if body.current_password is None:
                raise HTTPException(status_code=409, detail="current_password_required")
            current = password_bytes(body.current_password.get_secret_value())
            authorized = current is not None and await check_password_attempt(
                connection, credential=credential, password=current, now=utc_now()
            )
        if authorized:
            await save_email_password(connection, email=body.email, password_hash=new_hash)
    if not authorized:
        raise HTTPException(status_code=401, detail="current_password_invalid")


@password_router.post(
    "/password-login", response_model=LearnerIdentityView | PasswordAccountSelection
)
async def password_login(
    body: PasswordLoginRequest, response: Response
) -> LearnerIdentity | PasswordAccountSelection:
    password = password_bytes(body.password.get_secret_value())
    session: tuple[LearnerIdentity, str] | None = None
    if password is not None:
        async with get_engine().begin() as connection:
            credential = await lock_email_password(connection, body.email)
            now = utc_now()
            matched = await check_password_attempt(
                connection, credential=credential, password=password, now=now
            )
            if matched and credential is not None:
                accounts = await _registered_accounts(connection, body.email)
                if len(accounts) > 1:
                    return PasswordAccountSelection(
                        accounts=accounts,
                        login_token=create_password_login_token(
                            email=body.email, password_hash=credential["password_hash"], now=now
                        ),
                    )
                if accounts:
                    session = await _open_registered_session(
                        connection, email=body.email, learner_id=accounts[0].learner_id, now=now
                    )
    if session is None:
        raise HTTPException(status_code=401, detail="invalid_email_or_password")
    identity, token = session
    _set_session_cookie(response, token)
    return identity


@password_router.post("/password-login/complete", response_model=LearnerIdentityView)
async def complete_password_login(
    body: PasswordAccountLoginRequest, response: Response
) -> LearnerIdentity:
    async with get_engine().begin() as connection:
        credential = await lock_email_password(connection, body.email)
        now = utc_now()
        if credential is None or not password_login_token_is_valid(
            email=body.email,
            token=body.login_token,
            password_hash=credential["password_hash"],
            now=now,
        ):
            raise HTTPException(status_code=401, detail="password_login_expired")
        identity, token = await _open_registered_session(
            connection, email=body.email, learner_id=body.learner_id, now=now
        )
    _set_session_cookie(response, token)
    return identity


@auth_router.post("/register", response_model=LearnerIdentityView, status_code=201)
async def register(body: RegisterRequest, response: Response) -> LearnerIdentity:
    _require_verified_email(body.email, body.verification_token)
    now = utc_now()
    async with get_engine().begin() as connection:
        inviter = await _resolve_registration_inviter(connection, body.invite_code)
        learner_id = new_id("learner")
        invite_code = generate_invite_code()
        await connection.execute(
            tables.learners.insert().values(
                learner_id=learner_id,
                nickname=body.nickname,
                email=body.email,
                invite_code=invite_code,
                invited_by_learner_id=inviter["learner_id"] if inviter is not None else None,
                account_type="registered",
                created_at=now,
                updated_at=now,
            )
        )
        token = await issue_session(connection, learner_id, now)
        await enqueue_login_organization(connection, learner_id=learner_id, session_token=token)
    _set_session_cookie(response, token)
    return LearnerIdentity(
        learner_id=learner_id,
        nickname=body.nickname,
        email=body.email,
        invite_code=invite_code,
        account_type="registered",
        invited_count=0,
    )


@auth_router.post("/guest-login", response_model=LearnerIdentityView, status_code=201)
async def guest_login(response: Response) -> LearnerIdentity:
    now = utc_now()
    learner_id = new_id("learner")
    nickname = f"游客 {learner_id[-4:].upper()}"
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.learners.insert().values(
                learner_id=learner_id,
                nickname=nickname,
                email=f"guest+{learner_id}@pigfive.invalid",
                invite_code=generate_invite_code(prefix="GST"),
                invited_by_learner_id=None,
                account_type="guest",
                created_at=now,
                updated_at=now,
            )
        )
        token = await issue_session(connection, learner_id, now)
    _set_session_cookie(response, token)
    return LearnerIdentity(
        learner_id=learner_id,
        nickname=nickname,
        email="",
        invite_code="",
        account_type="guest",
        invited_count=0,
    )


@auth_router.post("/upgrade-guest", response_model=LearnerIdentityView)
async def upgrade_guest(
    body: GuestUpgradeRequest,
    request: Request,
) -> LearnerIdentity:
    _require_verified_email(body.email, body.verification_token)
    identity = await resolve_request_identity(request)
    if identity is None:
        raise HTTPException(status_code=401, detail="authentication_required")
    if identity.account_type != "guest":
        raise HTTPException(status_code=409, detail="guest_account_required")
    now = utc_now()
    invite_code = generate_invite_code()
    async with get_engine().begin() as connection:
        inviter = await _resolve_registration_inviter(connection, body.invite_code)
        updated = (
            await connection.execute(
                tables.learners.update()
                .where(
                    tables.learners.c.learner_id == identity.learner_id,
                    tables.learners.c.account_type == "guest",
                )
                .values(
                    email=body.email,
                    invite_code=invite_code,
                    invited_by_learner_id=(inviter["learner_id"] if inviter is not None else None),
                    account_type="registered",
                    updated_at=now,
                )
                .returning(tables.learners.c.learner_id)
            )
        ).scalar_one_or_none()
        if updated is None:
            raise HTTPException(status_code=409, detail="guest_account_required")
        await enqueue_login_organization(
            connection,
            learner_id=identity.learner_id,
            session_token=request.cookies[get_settings().session_cookie_name],
        )
    return LearnerIdentity(
        learner_id=identity.learner_id,
        nickname=identity.nickname,
        email=body.email,
        invite_code=invite_code,
        account_type="registered",
        invited_count=0,
    )


@auth_router.post("/experience-login", response_model=LearnerIdentityView)
async def experience_login(body: ExperienceLoginRequest, response: Response) -> LearnerIdentity:
    now = utc_now()
    username, username_key = normalize_experience_username(body.username)
    code_hash = hash_experience_code(body.experience_code)
    async with get_engine().begin() as connection:
        code = (
            (
                await connection.execute(
                    sa.select(tables.experience_codes)
                    .where(tables.experience_codes.c.code_hash == code_hash)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if code is None or code["revoked_at"] is not None or code["expires_at"] <= now:
            raise HTTPException(status_code=400, detail="experience_code_invalid_or_unavailable")

        redemption = (
            (
                await connection.execute(
                    sa.select(tables.experience_code_redemptions).where(
                        tables.experience_code_redemptions.c.code_id == code["code_id"],
                        tables.experience_code_redemptions.c.username_key == username_key,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if redemption is None:
            if code["used_count"] >= code["max_uses"]:
                raise HTTPException(
                    status_code=400,
                    detail="experience_code_invalid_or_unavailable",
                )
            learner_id = new_id("learner")
            identity_username = username
            await connection.execute(
                tables.learners.insert().values(
                    learner_id=learner_id,
                    nickname=username,
                    email=f"experience+{learner_id}@pigfive.invalid",
                    invite_code=generate_invite_code(prefix="EXP"),
                    invited_by_learner_id=None,
                    account_type="experience",
                    created_at=now,
                    updated_at=now,
                )
            )
            await connection.execute(
                tables.experience_code_redemptions.insert().values(
                    redemption_id=new_id("experience_redemption"),
                    code_id=code["code_id"],
                    learner_id=learner_id,
                    username=username,
                    username_key=username_key,
                    login_count=1,
                    redeemed_at=now,
                    last_login_at=now,
                )
            )
            await connection.execute(
                tables.experience_codes.update()
                .where(tables.experience_codes.c.code_id == code["code_id"])
                .values(used_count=code["used_count"] + 1, last_used_at=now)
            )
        else:
            learner_id = redemption["learner_id"]
            identity_username = redemption["username"]
            await connection.execute(
                tables.experience_code_redemptions.update()
                .where(
                    tables.experience_code_redemptions.c.redemption_id
                    == redemption["redemption_id"]
                )
                .values(login_count=redemption["login_count"] + 1, last_login_at=now)
            )
            await connection.execute(
                tables.experience_codes.update()
                .where(tables.experience_codes.c.code_id == code["code_id"])
                .values(last_used_at=now)
            )

        session_expires_at = min(
            code["expires_at"],
            now + timedelta(seconds=get_settings().session_ttl_seconds),
        )
        token = await issue_session(
            connection,
            learner_id,
            now,
            expires_at=session_expires_at,
        )
        await enqueue_login_organization(
            connection, learner_id=str(learner_id), session_token=token
        )
    _set_session_cookie(
        response,
        token,
        max_age=max(1, int((session_expires_at - now).total_seconds())),
    )
    return LearnerIdentity(
        learner_id=learner_id,
        nickname=identity_username,
        email="",
        invite_code="",
        account_type="experience",
        invited_count=0,
    )


@auth_router.get("/session", response_model=LearnerIdentityView)
async def current_session(request: Request) -> LearnerIdentity:
    identity = await resolve_request_identity(request)
    if identity is None:
        raise HTTPException(status_code=401, detail="authentication_required")
    return identity


@auth_router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        async with get_engine().begin() as connection:
            await revoke_session(connection, token, utc_now())
    response.delete_cookie(settings.session_cookie_name, path="/")


auth_router.include_router(password_router)
