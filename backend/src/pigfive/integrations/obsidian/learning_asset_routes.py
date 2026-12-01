"""Metadata-only learner asset index endpoints.

The browser never receives Obsidian note bodies. It only owns BinnAgent product
preferences and evidence metadata, while the vault bridge owns note creation
and opening behind a restricted adapter.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.runtime.model_errors import ModelProviderRequestError
from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.integrations.models.model_adapters import vocabulary_extraction_adapter
from pigfive.integrations.models.runtime_settings import load_model_settings
from pigfive.integrations.obsidian.asset_capture_service import (
    capture_from_learner_content,
    deserialize_asset_capture_source,
    enqueue_asset_capture_organization,
)
from pigfive.integrations.obsidian.asset_content_denoiser import (
    LearningAssetCapture,
    denoise_asset_content,
    project_asset_capture,
    render_raw_asset_capture,
)
from pigfive.integrations.obsidian.knowledge_vault import (
    KnowledgeVaultError,
    KnowledgeVaultStatus,
    knowledge_vault_from_settings,
)
from pigfive.integrations.obsidian.learning_asset_service import (
    import_vocabulary_assets,
    insert_pending_asset,
    save_task_asset_snapshot,
)
from pigfive.integrations.obsidian.library_folders import library_asset_kind
from pigfive.integrations.obsidian.obsidian_organizer import (
    complete_organization,
    enqueue_manual_organization,
    plan_pending_organization,
)
from pigfive.integrations.obsidian.source_revision_service import (
    SourceBindingMismatch,
    StudyBodyRequired,
    observe_source_revision,
    security_generation,
)
from pigfive.integrations.obsidian.study_publication import reconcile_plugin_scope
from pigfive.integrations.obsidian.study_topic_review import ReviewSchedule
from pigfive.integrations.obsidian.study_topic_schedule import (
    ReviewVersionConflict,
    StudyCardRating,
    record_review_rating,
)
from pigfive.integrations.obsidian.study_topics import TopicPage, resolve_study_card, topic_pages
from pigfive.integrations.obsidian.vault_delivery_service import (
    DeliveryOperation,
    backfill_pending_delivery_commands,
    claim_plugin_deliveries,
    enqueue_vault_delivery,
    reconcile_observed_asset,
    report_applied,
)
from pigfive.integrations.obsidian.wiki_service import (
    WikiEdition,
    WikiRequest,
    compile_wiki_edition,
    read_wiki_history,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.errors import DomainError
from pigfive.reading.vocabulary_import import (
    MAX_VOCABULARY_IMPORT_TEXT,
    MAX_VOCABULARY_IMPORT_WORDS,
    ground_vocabulary_words,
    normalize_vocabulary_word,
    parse_vocabulary_list,
    vocabulary_words_in_text,
)
from pigfive.settings import get_settings

learning_asset_router = APIRouter(prefix="/v1/assets", tags=["learning-assets"])
obsidian_sync_router = APIRouter(prefix="/v1/obsidian-sync", tags=["obsidian-sync"])

# The plugin sync loop runs once per minute. Missing three consecutive cycles is
# treated as a disconnected local Vault while preserving the historical pairing.
_OBSIDIAN_PLUGIN_STALE_AFTER = timedelta(minutes=3)

_ASSET_KINDS = {
    "vocabulary",
    "grammar",
    "writing_expression",
    "reading_skill",
    "exam_skill",
    "writing_skill",
}
_EVIDENCE_STATUSES = {
    "pending_validation",
    "developing",
    "hinted_usable",
    "independently_usable",
    "awaiting_delayed_validation",
    "delayed_stable",
    "evidence_conflict",
}
_SOURCE_TYPES = {"manual", "task", "annotation", "intervention", "import"}


class CreateLearningAssetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    title: str = Field(min_length=1, max_length=240)
    tags: list[str] = Field(default_factory=list, max_length=12)
    source_type: str = Field(default="manual", min_length=1, max_length=32)
    source_title: str | None = Field(default=None, max_length=240)
    source_task_id: str | None = Field(default=None, max_length=128)
    source_annotation_id: str | None = Field(default=None, max_length=128)
    source_intervention_id: str | None = Field(default=None, max_length=128)
    initial_content: str | None = Field(default=None, max_length=12_000)
    capture: LearningAssetCapture | None = None
    task_note_id: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def content_source_is_unambiguous(self) -> CreateLearningAssetRequest:
        if self.capture is not None and self.initial_content is not None:
            raise ValueError("asset_capture_and_initial_content_are_mutually_exclusive")
        if self.task_note_id is not None and (
            self.kind != "reading_skill"
            or self.source_type != "task"
            or not self.source_task_id
            or not (self.initial_content or "").strip()
        ):
            raise ValueError("asset_task_note_requires_task_and_content")
        return self

    @field_validator("kind")
    @classmethod
    def valid_kind(cls, value: str) -> str:
        if value not in _ASSET_KINDS:
            raise ValueError("asset_kind_invalid")
        return value

    @field_validator("source_type")
    @classmethod
    def valid_source_type(cls, value: str) -> str:
        if value not in _SOURCE_TYPES:
            raise ValueError("asset_source_type_invalid")
        return value

    @field_validator("title")
    @classmethod
    def normalized_title(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("asset_title_required")
        return normalized

    @field_validator("tags")
    @classmethod
    def normalized_tags(cls, values: list[str]) -> list[str]:
        normalized = []
        for value in values:
            tag = "-".join(value.strip().split())
            if not tag or len(tag) > 48 or not all(char.isalnum() or char in "_-" for char in tag):
                raise ValueError("asset_tag_invalid")
            if tag not in normalized:
                normalized.append(tag)
        return normalized


class AssetStarRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starred: bool
    expected_version: int = Field(ge=1)


class LearningAssetView(BaseModel):
    asset_id: str
    kind: str
    title: str
    tags: list[str]
    source_type: str
    source_title: str | None
    source_task_id: str | None
    evidence_status: str
    evidence_count: int
    last_verified_at: datetime | None
    next_review_at: datetime | None
    starred: bool
    sync_status: str
    sync_error_code: str | None
    document_uri: str | None
    document_updated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class VocabularyExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_VOCABULARY_IMPORT_TEXT)


class VocabularyExtractionView(BaseModel):
    words: list[str]


class VocabularyImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    words: list[str] = Field(min_length=1, max_length=MAX_VOCABULARY_IMPORT_WORDS)


class VocabularyImportView(BaseModel):
    items: list[LearningAssetView]
    skipped_count: int


class AssetDenoiseComparisonView(BaseModel):
    asset_id: str
    status: Literal["pending", "ready"]
    raw_capture: LearningAssetCapture
    raw_content: str
    denoised_content: str | None
    decision: Literal["KEEP", "SPLIT", "NOOP", "REVIEW"] | None
    reason_codes: list[str]
    retained_segment_ids: list[str]
    removed_segment_ids: list[str]
    before_character_count: int
    after_character_count: int
    reduction_ratio: float
    projected_at: datetime | None


class KnowledgeVaultStatusView(BaseModel):
    adapter: str
    connected: bool
    detail: str


class ObsidianPluginConnectionView(BaseModel):
    connection_id: str
    sync_secret: str


class ObsidianPluginSyncStatusView(BaseModel):
    paired: bool
    connection_state: Literal["unpaired", "waiting", "active", "stale"]
    synced_context_count: int
    last_synced_at: datetime | None


class ObsidianOrganizerRunView(BaseModel):
    run_id: str
    status: str
    next_step: str


class ObsidianContextEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_key: str = Field(min_length=1, max_length=1000)
    document_id: str | None = Field(default=None, min_length=8, max_length=256)
    base_content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    asset_id: str | None = Field(default=None, max_length=128)
    title: str = Field(min_length=1, max_length=240)
    kind: str
    tags: list[str] = Field(default_factory=list, max_length=24)
    excerpt: str = Field(min_length=1, max_length=1200)
    modified_at: datetime
    authorized_content: AuthorizedNoteContent | None = None
    study_full: bool | None = None
    study_body: str | None = Field(default=None, max_length=50_000)
    study_excerpt: str | None = Field(default=None, max_length=1200)

    @model_validator(mode="after")
    def check_study_body_hash(self) -> ObsidianContextEntry:
        if self.study_body is not None and self.study_full is not True:
            raise ValueError("study_body_not_shared")
        if (
            self.study_body is not None
            and hashlib.sha256(self.study_body.encode()).hexdigest() != self.content_hash
        ):
            raise ValueError("study_body_hash_mismatch")
        return self

    @field_validator("kind")
    @classmethod
    def valid_context_kind(cls, value: str) -> str:
        if value not in _ASSET_KINDS:
            raise ValueError("asset_kind_invalid")
        return value

    @field_validator("authorized_content")
    @classmethod
    def content_scope_contains_source(
        cls,
        value: AuthorizedNoteContent | None,
        info: Any,
    ) -> AuthorizedNoteContent | None:
        if value is None:
            return None
        source_key = info.data.get("source_key")
        scope_path = value.scope_prefix.rstrip("/")
        if not isinstance(source_key, str) or not (
            source_key == scope_path or source_key.startswith(f"{scope_path}/")
        ):
            raise ValueError("authorized_content_scope_mismatch")
        return value


class AuthorizedNoteContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_prefix: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=50_000)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("content_hash")
    @classmethod
    def hash_matches_content(cls, value: str, info: Any) -> str:
        content = info.data.get("content")
        if isinstance(content, str) and hashlib.sha256(content.encode()).hexdigest() != value:
            raise ValueError("authorized_content_hash_mismatch")
        return value


class ObsidianContextImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str
    vault_name: str = Field(min_length=1, max_length=128)
    entries: list[ObsidianContextEntry] = Field(max_length=80)
    scope_version: int | None = Field(default=None, ge=0)
    wiki_managed: bool = False

    @model_validator(mode="after")
    def unique_inventory(self) -> ObsidianContextImportRequest:
        paths = {entry.source_key for entry in self.entries}
        documents = [
            entry.document_id or entry.asset_id or entry.source_key for entry in self.entries
        ]
        assets = [entry.asset_id for entry in self.entries if entry.asset_id]
        if (
            len(paths) != len(self.entries)
            or len(set(documents)) != len(documents)
            or len(set(assets)) != len(assets)
        ):
            raise ValueError("duplicate_obsidian_inventory_entry")
        if self.wiki_managed and any(entry.authorized_content for entry in self.entries):
            raise ValueError("wiki_uses_explicit_study_body_grant")
        return self


class ObsidianOrganizationAck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    completed_action_ids: list[str] = Field(max_length=80)
    completed_source_keys: dict[str, str] = Field(default_factory=dict, max_length=80)


class ObsidianAssetExportView(BaseModel):
    export_id: str
    asset_id: str
    kind: str
    title: str
    tags: list[str]
    source_type: str
    source_task_id: str | None
    initial_content: str | None
    operation: Literal["CREATE", "APPEND_PATCH"]
    source_key: str | None = None
    expected_content_hash: str | None = None
    patch_content: str | None = None
    knowledge_proposal_id: str | None = None
    delivery_generation: int = Field(ge=1)


class ObsidianAssetExportAck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_key: str = Field(min_length=1, max_length=1000)
    content_hash: str = Field(min_length=64, max_length=64)
    modified_at: datetime
    vault_name: str = Field(min_length=1, max_length=128)
    export_id: UUID | None = None
    delivery_generation: int = Field(default=1, ge=1)


def _asset_view(row: sa.RowMapping) -> LearningAssetView:
    kind = str(row["asset_kind"])
    uri = row["document_uri"]
    if row["vault_provider"] == "obsidian_plugin":
        source_path = row["relative_path"]
        kind = library_asset_kind(source_path, kind)
        if source_path and row["vault_id"]:
            uri = _obsidian_uri(row["vault_id"], source_path)
    return LearningAssetView(
        asset_id=str(row["asset_id"]),
        kind=kind,
        title=str(row["display_title"]),
        tags=list(row["tag_index"]),
        source_type=str(row["source_type"]),
        source_title=row["source_title"],
        source_task_id=row["source_task_id"],
        evidence_status=str(row["evidence_status"]),
        evidence_count=int(row["evidence_count"]),
        last_verified_at=row["last_verified_at"],
        next_review_at=row["next_review_at"],
        starred=bool(row["starred"]),
        sync_status=str(row["sync_status"]),
        sync_error_code=row["sync_error_code"],
        document_uri=uri,
        document_updated_at=row["document_updated_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        version=int(row["version"]),
    )


async def _owned_asset(
    connection: AsyncConnection, learner_id: str, asset_id: str
) -> sa.RowMapping:
    row = (
        (
            await connection.execute(
                sa.select(tables.learning_asset_index).where(
                    tables.learning_asset_index.c.asset_id == asset_id,
                    tables.learning_asset_index.c.learner_id == learner_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="asset_not_found")
    return row


async def _require_obsidian_connection(
    connection: AsyncConnection,
    connection_id: str,
    authorization: str | None,
    *,
    lock: bool = False,
) -> sa.RowMapping:
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="obsidian_sync_unauthorized")
    secret_hash = hashlib.sha256(authorization.removeprefix("Bearer ").encode()).hexdigest()
    bindings = tables.obsidian_sync_connections
    query = sa.select(bindings).where(
        bindings.c.connection_id == connection_id, bindings.c.revoked_at.is_(None)
    )
    row = (
        (await connection.execute(query.with_for_update() if lock else query))
        .mappings()
        .one_or_none()
    )
    if row is None or not hmac.compare_digest(str(row["secret_hash"]), secret_hash):
        raise HTTPException(status_code=401, detail="obsidian_sync_unauthorized")
    return row


def _obsidian_uri(vault_name: str, source_key: str) -> str:
    return f"obsidian://open?vault={quote(vault_name)}&file={quote(source_key)}"


@learning_asset_router.get("/study-topics", response_model=list[TopicPage])
async def list_study_topics(request: Request) -> list[TopicPage]:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        return await topic_pages(connection, identity.learner_id)


@learning_asset_router.post("/study-topics/review", response_model=ReviewSchedule)
async def save_study_topic_review(body: StudyCardRating, request: Request) -> ReviewSchedule:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        card = await resolve_study_card(connection, identity.learner_id, body)
        if card is None:
            raise HTTPException(status_code=404, detail="study_card_unavailable")
        try:
            return await record_review_rating(connection, identity.learner_id, card, body)
        except ReviewVersionConflict as exc:
            raise HTTPException(status_code=409, detail="study_review_changed") from exc


@learning_asset_router.get("", response_model=list[LearningAssetView])
async def list_learning_assets(request: Request) -> list[LearningAssetView]:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        rows = (
            (
                await connection.execute(
                    sa.select(tables.learning_asset_index)
                    .where(tables.learning_asset_index.c.learner_id == identity.learner_id)
                    .order_by(
                        tables.learning_asset_index.c.starred.desc(),
                        tables.learning_asset_index.c.created_at.desc(),
                    )
                )
            )
            .mappings()
            .all()
        )
    return [_asset_view(row) for row in rows]


@learning_asset_router.post("/vocabulary/extract", response_model=VocabularyExtractionView)
async def extract_learning_vocabulary(
    body: VocabularyExtractionRequest,
) -> VocabularyExtractionView:
    text = body.text.strip()
    words = parse_vocabulary_list(text)
    if words is None:
        pasted_words = vocabulary_words_in_text(text)
        if not pasted_words:
            return VocabularyExtractionView(words=[])
        adapter = vocabulary_extraction_adapter()
        if adapter is None:
            raise HTTPException(status_code=503, detail="vocabulary_extraction_unavailable")
        try:
            words = ground_vocabulary_words(pasted_words, await adapter.extract(text))
        except (ModelProviderRequestError, ValidationError) as exc:
            raise HTTPException(
                status_code=503, detail="vocabulary_extraction_unavailable"
            ) from exc
    if len(words) > MAX_VOCABULARY_IMPORT_WORDS:
        raise HTTPException(status_code=422, detail="vocabulary_import_too_many_words")
    return VocabularyExtractionView(words=words)


@learning_asset_router.post("/vocabulary/import", response_model=VocabularyImportView)
async def import_learning_vocabulary(
    body: VocabularyImportRequest, request: Request
) -> VocabularyImportView:
    words = []
    for raw in body.words:
        word = normalize_vocabulary_word(raw)
        if word is None:
            raise HTTPException(status_code=422, detail="vocabulary_import_word_invalid")
        words.append(word)
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        rows = await import_vocabulary_assets(
            connection, learner_id=identity.learner_id, words=words, now=datetime.now(UTC)
        )
    return VocabularyImportView(
        items=[_asset_view(row) for row in rows], skipped_count=len(words) - len(rows)
    )


@learning_asset_router.get("/vault-status", response_model=KnowledgeVaultStatusView)
async def knowledge_vault_status() -> KnowledgeVaultStatusView:
    try:
        vault_status: KnowledgeVaultStatus = await knowledge_vault_from_settings(
            get_settings()
        ).status()
    except ValueError as exc:
        vault_status = KnowledgeVaultStatus(
            adapter="obsidian_bridge", connected=False, detail=str(exc)
        )
    return KnowledgeVaultStatusView(
        adapter=vault_status.adapter,
        connected=vault_status.connected,
        detail=vault_status.detail,
    )


@learning_asset_router.post(
    "/obsidian-plugin-connections", response_model=ObsidianPluginConnectionView
)
async def create_obsidian_plugin_connection(request: Request) -> ObsidianPluginConnectionView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    connection_id = f"obsync_{uuid4().hex}"
    sync_secret = secrets.token_urlsafe(32)
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.obsidian_sync_connections.insert().values(
                connection_id=connection_id,
                learner_id=identity.learner_id,
                secret_hash=hashlib.sha256(sync_secret.encode()).hexdigest(),
                created_at=now,
                last_used_at=None,
                revoked_at=None,
            )
        )
    return ObsidianPluginConnectionView(connection_id=connection_id, sync_secret=sync_secret)


@learning_asset_router.get("/obsidian-plugin-status", response_model=ObsidianPluginSyncStatusView)
async def obsidian_plugin_sync_status(request: Request) -> ObsidianPluginSyncStatusView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        paired, last_synced_at, synced_context_count = (
            await connection.execute(
                sa.select(
                    sa.func.count(tables.obsidian_sync_connections.c.connection_id),
                    sa.func.max(tables.obsidian_sync_connections.c.last_used_at),
                    sa.select(sa.func.count())
                    .select_from(tables.obsidian_learning_context)
                    .where(tables.obsidian_learning_context.c.learner_id == identity.learner_id)
                    .scalar_subquery(),
                ).where(
                    tables.obsidian_sync_connections.c.learner_id == identity.learner_id,
                    tables.obsidian_sync_connections.c.revoked_at.is_(None),
                )
            )
        ).one()
    if not paired:
        connection_state = "unpaired"
    elif last_synced_at is None:
        connection_state = "waiting"
    elif last_synced_at >= datetime.now(UTC) - _OBSIDIAN_PLUGIN_STALE_AFTER:
        connection_state = "active"
    else:
        connection_state = "stale"
    return ObsidianPluginSyncStatusView(
        paired=bool(paired),
        connection_state=connection_state,
        synced_context_count=int(synced_context_count),
        last_synced_at=last_synced_at,
    )


@learning_asset_router.post(
    "/obsidian-organizer-runs",
    response_model=ObsidianOrganizerRunView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_obsidian_organization(request: Request) -> ObsidianOrganizerRunView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        paired = await connection.scalar(
            sa.select(sa.func.count(tables.obsidian_sync_connections.c.connection_id)).where(
                tables.obsidian_sync_connections.c.learner_id == identity.learner_id,
                tables.obsidian_sync_connections.c.revoked_at.is_(None),
            )
        )
        if not paired:
            raise DomainError(
                PublicErrorCode.OBSIDIAN_CONNECTION_REQUIRED,
                "obsidian_plugin_connection_required",
            )
        run_id, run_status = await enqueue_manual_organization(
            connection,
            learner_id=identity.learner_id,
        )
    return ObsidianOrganizerRunView(
        run_id=run_id,
        status=run_status,
        next_step="sync_obsidian_plugin",
    )


@obsidian_sync_router.post("/{connection_id}/import")
async def import_obsidian_context(
    connection_id: str,
    body: ObsidianContextImportRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    if body.schema_version != "learning-context/v1":
        raise HTTPException(status_code=401, detail="obsidian_sync_unauthorized")
    now = datetime.now(UTC)
    source_heads: dict[str, str] = {}
    conflicts: list[dict[str, str]] = []
    async with get_engine().begin() as connection:
        row = await _require_obsidian_connection(
            connection, connection_id, authorization, lock=True
        )
        if body.scope_version is not None:
            current_scope_version = row["scope_version"]
            if body.scope_version != current_scope_version:
                raise HTTPException(
                    status_code=409, detail={"scope_version": current_scope_version}
                )
        inventory: set[str] = set()
        for entry in body.entries:
            stable_document_id = (
                entry.document_id
                or entry.asset_id
                or hashlib.sha256(f"legacy:{connection_id}:{entry.source_key}".encode()).hexdigest()
            )
            inventory.add(stable_document_id)
            context_id = hashlib.sha256(
                f"{connection_id}:{stable_document_id}".encode()
            ).hexdigest()
            content_hash = (
                entry.content_hash
                or (
                    entry.authorized_content.content_hash
                    if entry.authorized_content is not None
                    else None
                )
                or hashlib.sha256(entry.excerpt.encode()).hexdigest()
            )
            asset_id = entry.asset_id or f"asset_obs_{context_id[:24]}"
            asset_kind = library_asset_kind(entry.source_key, entry.kind)
            asset_owner = await connection.scalar(
                sa.select(tables.learning_asset_index.c.learner_id).where(
                    tables.learning_asset_index.c.asset_id == asset_id
                )
            )
            if asset_owner is not None and asset_owner != row["learner_id"]:
                raise HTTPException(status_code=409, detail="obsidian_asset_owner_conflict")
            try:
                observation = await observe_source_revision(
                    connection,
                    learner_id=str(row["learner_id"]),
                    connection_id=connection_id,
                    stable_document_id=stable_document_id,
                    base_content_hash=entry.base_content_hash,
                    content_hash=content_hash,
                    source_key=entry.source_key,
                    title=entry.title,
                    asset_kind=entry.kind,  # Preserve the client's observation for sync retries.
                    tags=entry.tags,
                    excerpt=entry.study_excerpt
                    if entry.study_excerpt is not None
                    else entry.excerpt,
                    source_modified_at=entry.modified_at,
                    observed_at=now,
                    asset_id=asset_id,
                    study_body=entry.study_body,
                    share_full_body=entry.study_full,
                )
            except StudyBodyRequired as exc:
                raise HTTPException(
                    status_code=409, detail={"study_body_required": stable_document_id}
                ) from exc
            except SourceBindingMismatch:
                conflicts.append(
                    {
                        "document_id": stable_document_id,
                        "source_key": entry.source_key,
                        "reason": "source_bound_to_another_vault",
                    }
                )
                continue
            if observation.status == "CONFLICT":
                conflicts.append(
                    {
                        "document_id": stable_document_id,
                        "source_key": entry.source_key,
                        "reason": "base_content_hash_mismatch",
                    }
                )
                continue
            source_heads[stable_document_id] = content_hash
            values = {
                "context_id": context_id,
                "asset_id": asset_id,
                "learner_id": row["learner_id"],
                "connection_id": connection_id,
                "source_key": entry.source_key,
                "title": entry.title,
                "asset_kind": asset_kind,
                "tags": entry.tags,
                "excerpt": entry.excerpt,
                "content_hash": content_hash,
                "source_modified_at": entry.modified_at,
                "received_at": now,
            }
            insert_statement = pg_insert(tables.obsidian_learning_context).values(**values)
            statement = insert_statement.on_conflict_do_update(
                index_elements=[tables.obsidian_learning_context.c.context_id], set_=values
            )
            await connection.execute(statement)
            if entry.authorized_content is not None:
                source_record_id = (
                    "knowledge_source_"
                    + hashlib.sha256(
                        (
                            f"{row['learner_id']}:{connection_id}:{entry.source_key}:"
                            f"{entry.authorized_content.content_hash}"
                        ).encode()
                    ).hexdigest()[:40]
                )
                previous_source_record_id = await connection.scalar(
                    sa.select(tables.knowledge_source_records.c.source_record_id)
                    .where(
                        tables.knowledge_source_records.c.learner_id == row["learner_id"],
                        tables.knowledge_source_records.c.connection_id == connection_id,
                        tables.knowledge_source_records.c.source_key == entry.source_key,
                        tables.knowledge_source_records.c.content_hash
                        != entry.authorized_content.content_hash,
                    )
                    .order_by(tables.knowledge_source_records.c.captured_at.desc())
                    .limit(1)
                )
                await connection.execute(
                    pg_insert(tables.knowledge_source_records)
                    .values(
                        source_record_id=source_record_id,
                        learner_id=row["learner_id"],
                        provider="obsidian_plugin",
                        connection_id=connection_id,
                        source_key=entry.source_key,
                        content_hash=entry.authorized_content.content_hash,
                        source_modified_at=entry.modified_at,
                        authorized_scope=[entry.authorized_content.scope_prefix],
                        captured_content_ref=f"db://knowledge_source_payloads/{source_record_id}",
                        supersedes_source_record_id=previous_source_record_id,
                        captured_at=now,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[
                            "learner_id",
                            "connection_id",
                            "source_key",
                            "content_hash",
                        ]
                    )
                )
                await connection.execute(
                    pg_insert(tables.knowledge_source_payloads)
                    .values(
                        source_record_id=source_record_id,
                        content=entry.authorized_content.content,
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["source_record_id"])
                )
            existing_asset = (
                (
                    await connection.execute(
                        sa.select(tables.learning_asset_index).where(
                            tables.learning_asset_index.c.asset_id == asset_id,
                            tables.learning_asset_index.c.learner_id == row["learner_id"],
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            reconciled_delivery_ids = await reconcile_observed_asset(
                connection,
                learner_id=str(row["learner_id"]),
                connection_id=connection_id,
                asset_id=asset_id,
                source_key=entry.source_key,
                content_hash=content_hash,
                observed_at=now,
            )
            asset_values: dict[str, Any] = {
                "asset_kind": asset_kind,
                "display_title": entry.title,
                "tag_index": entry.tags,
                "vault_provider": "obsidian_plugin",
                "vault_id": body.vault_name,
                "document_id": asset_id,
                "relative_path": entry.source_key,
                "document_uri": _obsidian_uri(body.vault_name, entry.source_key),
                "content_hash": content_hash,
                "document_updated_at": entry.modified_at,
                "sync_status": "synced",
                "sync_error_code": None,
                "indexed_at": now,
                "updated_at": now,
            }
            if existing_asset is None:
                inserted = await connection.execute(
                    pg_insert(tables.learning_asset_index)
                    .values(
                        asset_id=asset_id,
                        learner_id=row["learner_id"],
                        source_type="import",
                        source_title="Obsidian",
                        source_task_id=None,
                        source_annotation_id=None,
                        source_intervention_id=None,
                        evidence_status="pending_validation",
                        evidence_count=0,
                        last_verified_at=None,
                        next_review_at=None,
                        starred=False,
                        created_at=now,
                        version=1,
                        **asset_values,
                    )
                    .on_conflict_do_nothing(index_elements=["asset_id"])
                )
                if not inserted.rowcount:
                    raise HTTPException(status_code=409, detail="obsidian_asset_owner_conflict")
            elif reconciled_delivery_ids or any(
                existing_asset[key] != value
                for key, value in asset_values.items()
                if key not in {"updated_at", "indexed_at"}
            ):
                update_values = dict(asset_values)
                if not reconciled_delivery_ids:
                    update_values["version"] = tables.learning_asset_index.c.version + 1
                await connection.execute(
                    tables.learning_asset_index.update()
                    .where(tables.learning_asset_index.c.asset_id == asset_id)
                    .values(**update_values)
                )
        if body.scope_version is not None:
            await reconcile_plugin_scope(
                connection, str(row["learner_id"]), connection_id, inventory
            )
            await connection.execute(
                tables.obsidian_sync_connections.update()
                .where(tables.obsidian_sync_connections.c.connection_id == connection_id)
                .values(scope_version=body.scope_version + 1)
            )
        await connection.execute(
            tables.obsidian_sync_connections.update()
            .where(tables.obsidian_sync_connections.c.connection_id == connection_id)
            .values(last_used_at=now)
        )
        organization = (
            None
            if body.wiki_managed
            else await plan_pending_organization(
                connection,
                learner_id=str(row["learner_id"]),
                connection_id=connection_id,
            )
        )
    return {
        "imported": len(body.entries) - len(conflicts),
        "conflicts": conflicts,
        "source_heads": source_heads,
        "scope_version": body.scope_version + 1 if body.scope_version is not None else None,
        "organization": organization,
    }


@obsidian_sync_router.post("/{connection_id}/wiki", response_model=WikiEdition)
async def obsidian_wiki(
    connection_id: str,
    request: WikiRequest,
    authorization: str | None = Header(default=None),
) -> WikiEdition:
    async with get_engine().connect() as connection:
        await connection.execute(
            sa.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        )
        binding = await _require_obsidian_connection(connection, connection_id, authorization)
        learner_id = str(binding["learner_id"])
        generation = await security_generation(connection, learner_id)
        history = await read_wiki_history(connection, learner_id, connection_id)
        settings = await load_model_settings(connection)
    with get_settings.scoped(settings):
        edition = await compile_wiki_edition(history, connection_id, request)
    async with get_engine().connect() as connection:
        current = await _require_obsidian_connection(connection, connection_id, authorization)
        if current["scope_version"] != binding["scope_version"] or (
            await security_generation(connection, learner_id) != generation
        ):
            raise HTTPException(status_code=409, detail="wiki_sources_changed")
    return edition


@obsidian_sync_router.post("/{connection_id}/organizer-runs/{run_id}/ack")
async def acknowledge_obsidian_organization(
    connection_id: str,
    run_id: str,
    body: ObsidianOrganizationAck,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    async with get_engine().begin() as connection:
        connection_row = await _require_obsidian_connection(
            connection, connection_id, authorization
        )
        completed = await complete_organization(
            connection,
            learner_id=str(connection_row["learner_id"]),
            run_id=run_id,
            completed_action_ids=set(body.completed_action_ids),
            completed_source_keys=body.completed_source_keys,
        )
        if not completed:
            raise HTTPException(status_code=409, detail="obsidian_organization_ack_mismatch")
        await connection.execute(
            tables.obsidian_sync_connections.update()
            .where(tables.obsidian_sync_connections.c.connection_id == connection_id)
            .values(last_used_at=datetime.now(UTC))
        )
    return {"status": "completed"}


@obsidian_sync_router.get("/{connection_id}/exports", response_model=list[ObsidianAssetExportView])
async def list_obsidian_asset_exports(
    connection_id: str,
    authorization: str | None = Header(default=None),
    wiki_managed: bool = False,
) -> list[ObsidianAssetExportView]:
    async with get_engine().begin() as connection:
        connection_row = await _require_obsidian_connection(
            connection, connection_id, authorization
        )
        await backfill_pending_delivery_commands(connection)
        deliveries = await claim_plugin_deliveries(
            connection,
            learner_id=str(connection_row["learner_id"]),
            connection_id=connection_id,
            sources_only=wiki_managed,
        )
        if not deliveries:
            return []
        asset_rows = (
            (
                await connection.execute(
                    sa.select(tables.learning_asset_index).where(
                        tables.learning_asset_index.c.learner_id == connection_row["learner_id"],
                        tables.learning_asset_index.c.asset_id.in_(
                            [delivery.asset_id for delivery in deliveries]
                        ),
                    )
                )
            )
            .mappings()
            .all()
        )
        assets = {str(row["asset_id"]): row for row in asset_rows}
    return [
        ObsidianAssetExportView(
            export_id=str(delivery.message_id),
            asset_id=delivery.asset_id,
            kind=str(assets[delivery.asset_id]["asset_kind"]),
            title=str(assets[delivery.asset_id]["display_title"]),
            tags=list(assets[delivery.asset_id]["tag_index"]),
            source_type=str(assets[delivery.asset_id]["source_type"]),
            source_task_id=assets[delivery.asset_id]["source_task_id"],
            initial_content=delivery.payload.get("initial_content"),
            operation=delivery.operation.value,
            source_key=delivery.payload.get("source_key"),
            expected_content_hash=delivery.payload.get("expected_content_hash"),
            patch_content=delivery.payload.get("patch_content"),
            knowledge_proposal_id=delivery.payload.get("knowledge_proposal_id"),
            delivery_generation=delivery.generation,
        )
        for delivery in deliveries
        if delivery.asset_id in assets
    ]


@obsidian_sync_router.post("/{connection_id}/exports/{asset_id}/ack")
async def acknowledge_obsidian_asset_export(
    connection_id: str,
    asset_id: str,
    body: ObsidianAssetExportAck,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        connection_row = await _require_obsidian_connection(
            connection, connection_id, authorization, lock=True
        )
        await _owned_asset(connection, str(connection_row["learner_id"]), asset_id)
        export_id = body.export_id
        if export_id is None:
            candidate_ids = list(
                (
                    await connection.scalars(
                        sa.select(tables.vault_delivery_commands.c.message_id).where(
                            tables.vault_delivery_commands.c.asset_id == asset_id,
                            tables.vault_delivery_commands.c.learner_id
                            == connection_row["learner_id"],
                            tables.vault_delivery_commands.c.target_connection_id == connection_id,
                            tables.vault_delivery_commands.c.status.in_(
                                ("LEASED", "APPLIED_REPORTED")
                            ),
                        )
                    )
                ).all()
            )
            if len(candidate_ids) != 1:
                raise HTTPException(status_code=409, detail="obsidian_export_id_required")
            export_id = UUID(str(candidate_ids[0]))
        try:
            applied = await report_applied(
                connection,
                message_id=export_id,
                generation=body.delivery_generation,
                connection_id=connection_id,
                source_key=body.source_key,
                content_hash=body.content_hash,
                modified_at=body.modified_at,
                vault_name=body.vault_name,
                asset_id=asset_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if applied:
            await connection.execute(
                tables.learning_asset_index.update()
                .where(tables.learning_asset_index.c.asset_id == asset_id)
                .values(
                    sync_status="applied_reported",
                    sync_error_code=None,
                    updated_at=now,
                )
            )
        await connection.execute(
            tables.obsidian_sync_connections.update()
            .where(tables.obsidian_sync_connections.c.connection_id == connection_id)
            .values(last_used_at=now)
        )
    return {"status": "applied_reported"}


@learning_asset_router.get(
    "/{asset_id}/denoise-comparison",
    response_model=AssetDenoiseComparisonView,
)
async def get_asset_denoise_comparison(
    asset_id: str,
    request: Request,
) -> AssetDenoiseComparisonView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        await _owned_asset(connection, identity.learner_id, asset_id)
        source = (
            (
                await connection.execute(
                    sa.select(
                        tables.knowledge_source_records,
                        tables.knowledge_source_payloads.c.content,
                    )
                    .join(
                        tables.knowledge_source_payloads,
                        tables.knowledge_source_payloads.c.source_record_id
                        == tables.knowledge_source_records.c.source_record_id,
                    )
                    .where(
                        tables.knowledge_source_records.c.learner_id == identity.learner_id,
                        tables.knowledge_source_records.c.provider == "learning_asset_capture",
                        tables.knowledge_source_records.c.source_key == f"asset:{asset_id}",
                    )
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if source is None:
            raise HTTPException(status_code=404, detail="asset_denoise_source_not_found")
        projection = (
            (
                await connection.execute(
                    sa.select(tables.learning_asset_content_projections)
                    .where(
                        tables.learning_asset_content_projections.c.asset_id == asset_id,
                        tables.learning_asset_content_projections.c.learner_id
                        == identity.learner_id,
                        tables.learning_asset_content_projections.c.source_record_id
                        == source["source_record_id"],
                    )
                    .order_by(tables.learning_asset_content_projections.c.created_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
    raw_capture = deserialize_asset_capture_source(str(source["content"]))
    raw_content = render_raw_asset_capture(raw_capture)
    retained_ids = (
        [str(item) for item in projection["retained_segment_ids"]] if projection is not None else []
    )
    all_ids = [segment.segment_id for segment in raw_capture.segments]
    denoised_content = (
        str(projection["content"])
        if projection is not None and projection["content"] is not None
        else None
    )
    after_count = len(denoised_content or "")
    before_count = len(raw_content)
    return AssetDenoiseComparisonView(
        asset_id=asset_id,
        status="ready" if projection is not None else "pending",
        raw_capture=raw_capture,
        raw_content=raw_content,
        denoised_content=denoised_content,
        decision=str(projection["decision"]) if projection is not None else None,
        reason_codes=(
            [str(item) for item in projection["reason_codes"]] if projection is not None else []
        ),
        retained_segment_ids=retained_ids,
        removed_segment_ids=[item for item in all_ids if item not in retained_ids],
        before_character_count=before_count,
        after_character_count=after_count,
        reduction_ratio=(
            round((before_count - after_count) / before_count, 4) if before_count else 0
        ),
        projected_at=projection["created_at"] if projection is not None else None,
    )


@learning_asset_router.get("/{asset_id}", response_model=LearningAssetView)
async def get_learning_asset(asset_id: str, request: Request) -> LearningAssetView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        return _asset_view(await _owned_asset(connection, identity.learner_id, asset_id))


@learning_asset_router.post(
    "", response_model=LearningAssetView, status_code=status.HTTP_201_CREATED
)
async def create_learning_asset(
    body: CreateLearningAssetRequest,
    request: Request,
) -> LearningAssetView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    if body.task_note_id is not None:
        assert body.source_task_id is not None and body.initial_content is not None
        tasks = tables.learning_tasks
        runs = tables.workflow_runs
        async with get_engine().begin() as connection:
            owned_task = await connection.scalar(
                sa.select(tasks.c.task_id)
                .join(runs, runs.c.workflow_run_id == tasks.c.workflow_run_id)
                .where(
                    tasks.c.task_id == body.source_task_id,
                    runs.c.learner_id == identity.learner_id,
                )
            )
            if owned_task is None:
                raise HTTPException(status_code=404, detail="task_not_found")
            asset_id = await save_task_asset_snapshot(
                connection,
                learner_id=identity.learner_id,
                task_id=body.source_task_id,
                snapshot_key=f"workspace-note:{body.task_note_id}",
                label="随时记",
                source_title=body.source_title,
                content=body.initial_content.strip(),
                now=now,
            )
            return _asset_view(await _owned_asset(connection, identity.learner_id, asset_id))

    asset_id = f"asset_{uuid4().hex}"
    projection = project_asset_capture(body.capture) if body.capture is not None else None
    initial_content = (
        projection.content
        if projection is not None
        else denoise_asset_content(body.initial_content)
    )
    async with get_engine().begin() as connection:
        await insert_pending_asset(
            connection,
            learner_id=identity.learner_id,
            asset_id=asset_id,
            kind=body.kind,
            title=body.title,
            tags=body.tags,
            source_type=body.source_type,
            source_title=body.source_title,
            source_task_id=body.source_task_id,
            source_annotation_id=body.source_annotation_id,
            source_intervention_id=body.source_intervention_id,
            next_review_at=now if body.capture is not None else None,
            now=now,
        )
        organization_capture = body.capture
        if organization_capture is None and initial_content:
            organization_capture = capture_from_learner_content(
                initial_content,
                asset_kind=body.kind,
            )
        capture_source_record_id: str | None = None
        if organization_capture is not None:
            capture_source_record_id, _ = await enqueue_asset_capture_organization(
                connection,
                learner_id=identity.learner_id,
                asset_id=asset_id,
                capture=organization_capture,
                captured_at=now,
                title=body.title,
                asset_kind=body.kind,
                tags=body.tags,
            )
        await enqueue_vault_delivery(
            connection,
            message_id=uuid4(),
            learner_id=identity.learner_id,
            asset_id=asset_id,
            payload={
                "asset_id": asset_id,
                "export_schema_version": "asset/v1",
                "operation": "CREATE",
                "initial_content": initial_content,
                "capture_source_record_id": (
                    capture_source_record_id if body.capture is not None else None
                ),
                "write_decision": (
                    projection.model_dump(mode="json", exclude={"content"})
                    if projection is not None
                    else None
                ),
            },
            occurred_at=now,
            outbox_status="denoising" if body.capture is not None else "pending",
        )
    if body.capture is not None:
        async with get_engine().connect() as connection:
            return _asset_view(await _owned_asset(connection, identity.learner_id, asset_id))
    async with get_engine().connect() as connection:
        return _asset_view(await _owned_asset(connection, identity.learner_id, asset_id))


@learning_asset_router.post("/{asset_id}/sync", response_model=LearningAssetView)
async def sync_learning_asset(asset_id: str, request: Request) -> LearningAssetView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await _owned_asset(connection, identity.learner_id, asset_id)
        deliveries = tables.vault_delivery_commands
        content = deliveries.c.command_payload["initial_content"].astext
        initial_content = await connection.scalar(
            sa.select(content)
            .where(
                deliveries.c.learner_id == identity.learner_id,
                deliveries.c.asset_id == asset_id,
                deliveries.c.operation == DeliveryOperation.CREATE.value,
                content.is_not(None),
            )
            .order_by(deliveries.c.created_at.desc())
            .limit(1)
        )
        message_id = uuid4()
        await enqueue_vault_delivery(
            connection,
            message_id=message_id,
            learner_id=identity.learner_id,
            asset_id=asset_id,
            payload={
                "export_id": str(message_id),
                "asset_id": asset_id,
                "export_schema_version": "asset/v1",
                "operation": "CREATE",
                "initial_content": initial_content,
            },
            occurred_at=now,
        )
        await connection.execute(
            tables.learning_asset_index.update()
            .where(tables.learning_asset_index.c.asset_id == asset_id)
            .values(sync_status="pending_export", sync_error_code=None, updated_at=now)
        )
        return _asset_view(await _owned_asset(connection, identity.learner_id, asset_id))


@learning_asset_router.post("/{asset_id}/open", status_code=status.HTTP_204_NO_CONTENT)
async def open_learning_asset(asset_id: str, request: Request) -> None:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        row = await _owned_asset(connection, identity.learner_id, asset_id)
    relative_path = row["relative_path"]
    if not relative_path:
        raise HTTPException(status_code=409, detail="asset_note_not_synced")
    try:
        await knowledge_vault_from_settings(get_settings()).open_note(str(relative_path))
    except KnowledgeVaultError as exc:
        raise HTTPException(status_code=503, detail=exc.code) from exc


@learning_asset_router.post("/{asset_id}/star", response_model=LearningAssetView)
async def star_learning_asset(
    asset_id: str,
    body: AssetStarRequest,
    request: Request,
) -> LearningAssetView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        row = await _owned_asset(connection, identity.learner_id, asset_id)
        if int(row["version"]) != body.expected_version:
            raise HTTPException(status_code=409, detail="asset_version_conflict")
        assets = tables.learning_asset_index
        changed = await connection.execute(
            assets.update()
            .where(assets.c.asset_id == asset_id, assets.c.version == body.expected_version)
            .values(starred=body.starred, version=assets.c.version + 1, updated_at=now)
        )
        if not changed.rowcount:
            raise HTTPException(status_code=409, detail="asset_version_conflict")
        updated = await _owned_asset(connection, identity.learner_id, asset_id)
    return _asset_view(updated)
