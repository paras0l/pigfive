"""Persist immutable learning evidence and refresh asset review projections."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables
from pigfive.progress.assessment_domain import (
    AdaptationLevel,
    AssessmentDimension,
    AssessmentEvidenceRef,
    AssessmentEvidenceWindow,
    EvidenceAvailability,
    EvidenceContractLevel,
    EvidenceCoverage,
    EvidenceIndependence,
    EvidenceKind,
    EvidenceSourceWatermark,
    LevelEvidenceSummary,
)
from pigfive.progress.evidence_policy import (
    LearningEvidence,
    LearningEvidenceType,
    project_learning_state,
)
from pigfive.progress.grammar_evidence import (
    GrammarEvidence,
    GrammarEvidenceKind,
    project_grammar_state,
)
from pigfive.reading.grammar_ontology import GrammarFacet, GrammarModality
from pigfive.reading.models import TaskType
from pigfive.reading.run import VerticalSliceRun

READING_ANSWER_EVENT_VERSION = "reading_answer_event.v1"
READING_SCORER_VERSION = "reading_option_exact_match_v1"
READING_SNAPSHOT_SCHEMA_VERSION = "reading_evidence_snapshot.v1"
_LEGACY_READING_CHOICE = re.compile(r"^选择 ([^。\n]+)。", re.UNICODE)
_STRUCTURED_READING_EVENT_TYPE = "reading_answer_selected_v1"


@dataclass(frozen=True, slots=True)
class StructuredReadingAnswer:
    """Machine answer captured by the existing reading-attempt journey.

    The selected option is deliberately separate from the learner-facing text.
    Callers that only have historical text must use
    :func:`legacy_text_parser_v1` and retain its downgraded contract level.
    """

    attempt_version_id: str
    selected_option_id: str
    independence: str
    occurred_at: datetime
    contract_level: EvidenceContractLevel = EvidenceContractLevel.STRUCTURED_V1

    def __post_init__(self) -> None:
        if not self.attempt_version_id or not self.selected_option_id:
            raise ValueError("reading_answer_identity_required")
        if self.independence not in {"independent", "hinted_low", "hinted_high"}:
            raise ValueError("reading_answer_independence_invalid")
        if self.occurred_at.tzinfo is None:
            raise ValueError("reading_answer_occurred_at_timezone_required")


def legacy_text_parser_v1(
    attempts: Sequence[Any],
) -> tuple[StructuredReadingAnswer, ...]:
    """Adapt historical display-text attempts without upgrading their provenance."""

    parsed: list[StructuredReadingAnswer] = []
    for attempt in attempts:
        text = getattr(attempt, "text", None)
        match = _LEGACY_READING_CHOICE.match(text) if isinstance(text, str) else None
        if match is None:
            continue
        independence = getattr(attempt, "independence", "independent")
        parsed.append(
            StructuredReadingAnswer(
                attempt_version_id=str(attempt.attempt_version_id),
                selected_option_id=match.group(1).strip(),
                independence=str(getattr(independence, "value", independence)),
                occurred_at=attempt.created_at,
                contract_level=EvidenceContractLevel.LEGACY_TEXT_PARSER_V1,
            )
        )
    return tuple(parsed)


async def record_structured_reading_answer(
    connection: AsyncConnection,
    *,
    task_id: str,
    aggregate_version: int,
    attempt_version_id: str,
    question_artifact_id: str,
    selected_option_id: str,
    independence: str,
    occurred_at: datetime,
) -> StructuredReadingAnswer:
    """Append the machine answer beside the existing attempt in its transaction."""

    answer = StructuredReadingAnswer(
        attempt_version_id=attempt_version_id,
        selected_option_id=selected_option_id,
        independence=independence,
        occurred_at=occurred_at,
    )
    if not question_artifact_id:
        raise ValueError("reading_answer_question_artifact_id_required")
    event_id = f"reading_answer_{sha256(attempt_version_id.encode()).hexdigest()[:32]}"
    payload = {
        "attempt_version_id": attempt_version_id,
        "question_artifact_id": question_artifact_id,
        "selected_option_id": selected_option_id,
        "independence": independence,
        "source_version": READING_ANSWER_EVENT_VERSION,
        "contract_level": EvidenceContractLevel.STRUCTURED_V1.value,
    }
    result = await connection.execute(
        pg_insert(tables.domain_events)
        .values(
            event_id=event_id,
            event_type=_STRUCTURED_READING_EVENT_TYPE,
            aggregate_id=task_id,
            aggregate_version=aggregate_version,
            payload=payload,
            occurred_at=occurred_at,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
    )
    if not result.rowcount:
        stored_payload = await connection.scalar(
            sa.select(tables.domain_events.c.payload).where(
                tables.domain_events.c.event_id == event_id
            )
        )
        if not isinstance(stored_payload, Mapping) or dict(stored_payload) != payload:
            raise ValueError("reading_answer_idempotency_conflict")
    else:
        await connection.execute(
            tables.outbox_messages.insert().values(
                message_id=uuid4(),
                topic=f"vertical_slice.{_STRUCTURED_READING_EVENT_TYPE}",
                aggregate_id=task_id,
                payload={
                    "event_id": event_id,
                    "aggregate_version": aggregate_version,
                    "event_type": _STRUCTURED_READING_EVENT_TYPE,
                    **payload,
                },
                status="pending",
                attempt_count=0,
                occurred_at=occurred_at,
                available_at=occurred_at,
                processed_at=None,
            )
        )
    return answer


async def load_structured_reading_answers(
    connection: AsyncConnection,
    *,
    task_id: str,
    question_artifact_id: str,
) -> tuple[StructuredReadingAnswer, ...]:
    """Load only versioned machine events; never infer an option from attempt text."""

    rows = (
        (
            await connection.execute(
                sa.select(tables.domain_events)
                .where(
                    tables.domain_events.c.aggregate_id == task_id,
                    tables.domain_events.c.event_type == _STRUCTURED_READING_EVENT_TYPE,
                )
                .order_by(
                    tables.domain_events.c.aggregate_version,
                    tables.domain_events.c.occurred_at,
                    tables.domain_events.c.event_id,
                )
            )
        )
        .mappings()
        .all()
    )
    answers: list[StructuredReadingAnswer] = []
    for row in rows:
        payload = row["payload"]
        if not isinstance(payload, Mapping):
            raise ValueError("structured_reading_event_payload_invalid")
        if (
            payload.get("source_version") != READING_ANSWER_EVENT_VERSION
            or payload.get("contract_level") != EvidenceContractLevel.STRUCTURED_V1.value
        ):
            raise ValueError("structured_reading_event_version_invalid")
        if payload.get("question_artifact_id") != question_artifact_id:
            continue
        answers.append(
            StructuredReadingAnswer(
                attempt_version_id=str(payload.get("attempt_version_id", "")),
                selected_option_id=str(payload.get("selected_option_id", "")),
                independence=str(payload.get("independence", "")),
                occurred_at=row["occurred_at"],
            )
        )
    return tuple(answers)


async def freeze_reading_evidence_snapshot(
    connection: AsyncConnection,
    *,
    learner_id: str,
    workflow_run_id: str,
    task_id: str,
    objective_bundle_id: str,
    reading_artifact_id: str,
    reading_artifact_version: int,
    content_version_id: str,
    content_hash: str,
    question: Mapping[str, object],
    answers: Sequence[StructuredReadingAnswer],
    contract_level: EvidenceContractLevel,
    completed_independently: bool,
    seen_before: bool | None = None,
    used_hint_ids: Sequence[str] = (),
    selected_spans: Sequence[Mapping[str, object]] = (),
    difficulty_target_ids: Sequence[str] = (),
    expression_task: Mapping[str, object] | None = None,
    captured_at: datetime,
) -> Mapping[str, object]:
    """Freeze one immutable, replayable reading snapshot in the current transaction."""

    snapshot_id = f"reading_evidence_{sha256(task_id.encode()).hexdigest()[:32]}"
    existing = (
        (
            await connection.execute(
                sa.select(tables.reading_evidence_snapshots.c.payload).where(
                    tables.reading_evidence_snapshots.c.task_id == task_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        return replay_reading_evidence_snapshot(existing["payload"])

    normalized_answers = tuple(answers)
    if any(answer.contract_level is not contract_level for answer in normalized_answers):
        raise ValueError("reading_answer_contract_level_mismatch")
    if contract_level is EvidenceContractLevel.STRUCTURED_V1:
        _require_structured_question(question, normalized_answers)
    final_index = len(normalized_answers) - 1
    answer_events = [
        {
            "attempt_version_id": answer.attempt_version_id,
            "question_artifact_id": str(question.get("question_id", "")),
            "selected_option_id": answer.selected_option_id,
            "independence": answer.independence,
            "is_final": index == final_index,
            "occurred_at": answer.occurred_at.isoformat(),
            "contract_level": contract_level.value,
        }
        for index, answer in enumerate(normalized_answers)
    ]
    scored_answer = normalized_answers[0] if normalized_answers else None
    correct_option_id = str(question.get("correct_answer", "")).strip()
    question_id = str(question.get("question_id", "")).strip()
    question_type = str(question.get("question_type", "main_idea"))
    difficulty_tier = _normalized_reading_tier(question.get("difficulty_tier"))
    is_correct = (
        scored_answer.selected_option_id == correct_option_id
        if scored_answer is not None and correct_option_id
        else None
    )
    independence = _evidence_independence(
        scored_answer.independence if scored_answer is not None else None
    )
    availability = (
        EvidenceAvailability.AVAILABLE
        if scored_answer is not None and is_correct is not None
        else EvidenceAvailability.UNAVAILABLE
    )
    evidence_ref = AssessmentEvidenceRef(
        evidence_kind=EvidenceKind.READING_RESPONSE,
        entity_id=snapshot_id,
        observed_at=(scored_answer.occurred_at if scored_answer is not None else captured_at),
        source_version=READING_ANSWER_EVENT_VERSION,
        contract_level=contract_level,
        availability=availability,
        content_version=str(reading_artifact_version),
        scorer_version=READING_SCORER_VERSION,
        difficulty_tier=_adaptation_tier(difficulty_tier),
        independence=independence,
        seen_before=seen_before,
        content_hash=content_hash,
    )
    summary = _reading_summary(
        difficulty_tier=difficulty_tier,
        question_type=question_type,
        is_correct=is_correct if availability is EvidenceAvailability.AVAILABLE else None,
        independence=independence,
    )
    replay_payload: dict[str, object] = {
        "schema_version": READING_SNAPSHOT_SCHEMA_VERSION,
        "snapshot_id": snapshot_id,
        "learner_id": learner_id,
        "workflow_run_id": workflow_run_id,
        "task_id": task_id,
        "objective_bundle_id": objective_bundle_id,
        "reading_artifact_id": reading_artifact_id,
        "reading_artifact_version": reading_artifact_version,
        "content_version_id": content_version_id,
        "question": {
            "question_artifact_id": question_id,
            "question_type": question_type,
            "difficulty_tier": difficulty_tier,
            "correct_option_id": correct_option_id,
            "scorer_version": READING_SCORER_VERSION,
        },
        "answer_events": answer_events,
        "scored_answer_event_id": (
            scored_answer.attempt_version_id if scored_answer is not None else None
        ),
        "is_correct": is_correct,
        "contract_level": contract_level.value,
        "availability": availability.value,
        "evidence_ref": evidence_ref.model_dump(mode="json"),
        "summary": summary.model_dump(mode="json"),
        "used_hint_ids": list(used_hint_ids),
        "selected_spans": [dict(span) for span in selected_spans],
        "difficulty_target_ids": list(difficulty_target_ids),
        "completed_independently": completed_independently,
        "captured_at": captured_at.isoformat(),
    }
    if expression_task is not None:
        replay_payload["expression_task"] = dict(expression_task)
    replay_payload["snapshot_hash"] = _canonical_hash(replay_payload)
    replayed = replay_reading_evidence_snapshot(replay_payload)
    result = await connection.execute(
        pg_insert(tables.reading_evidence_snapshots)
        .values(
            snapshot_id=snapshot_id,
            learner_id=learner_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            objective_bundle_id=objective_bundle_id,
            reading_artifact_id=reading_artifact_id,
            reading_artifact_version=reading_artifact_version,
            payload=replayed,
            created_at=captured_at,
        )
        .on_conflict_do_nothing(index_elements=["task_id"])
    )
    if not result.rowcount:
        stored = await connection.scalar(
            sa.select(tables.reading_evidence_snapshots.c.payload).where(
                tables.reading_evidence_snapshots.c.task_id == task_id
            )
        )
        return replay_reading_evidence_snapshot(stored)
    return replayed


def replay_reading_evidence_snapshot(payload: object) -> Mapping[str, object]:
    """Validate a frozen payload without consulting mutable source tables."""

    if not isinstance(payload, Mapping):
        raise ValueError("reading_evidence_snapshot_payload_invalid")
    replayed = dict(payload)
    snapshot_hash = replayed.pop("snapshot_hash", None)
    if not isinstance(snapshot_hash, str) or snapshot_hash != _canonical_hash(replayed):
        raise ValueError("reading_evidence_snapshot_hash_mismatch")
    AssessmentEvidenceRef.model_validate(replayed.get("evidence_ref"))
    LevelEvidenceSummary.model_validate(replayed.get("summary"))
    contract_level = EvidenceContractLevel(str(replayed.get("contract_level")))
    events = replayed.get("answer_events")
    if not isinstance(events, list):
        raise ValueError("reading_evidence_answer_events_invalid")
    if any(event.get("contract_level") != contract_level.value for event in events):
        raise ValueError("reading_evidence_contract_level_mismatch")
    replayed["snapshot_hash"] = snapshot_hash
    return replayed


def build_assessment_evidence_window(
    *,
    assessment_id: str,
    reading_snapshots: Sequence[object],
    availability_overrides: Mapping[str, EvidenceAvailability] | None = None,
    has_user_correction: bool = False,
) -> AssessmentEvidenceWindow:
    """Compose and hash a deterministic window solely from frozen snapshots."""

    replayed = sorted(
        (_normalize_reading_evidence_snapshot(item) for item in reading_snapshots),
        key=lambda item: (str(item["captured_at"]), str(item["snapshot_id"])),
    )
    overrides = availability_overrides or {}
    refs = tuple(
        ref.model_copy(update={"availability": overrides.get(ref.entity_id, ref.availability)})
        for ref in (AssessmentEvidenceRef.model_validate(item["evidence_ref"]) for item in replayed)
    )
    summaries = [
        LevelEvidenceSummary.model_validate(item["summary"])
        for item, ref in zip(replayed, refs, strict=True)
        if ref.availability is EvidenceAvailability.AVAILABLE
    ]
    summary = _sum_level_summaries(summaries)
    observed_through = (
        max(ref.observed_at for ref in refs) if refs else datetime.min.replace(tzinfo=UTC)
    )
    watermarks = (
        EvidenceSourceWatermark(
            evidence_kind=EvidenceKind.READING_RESPONSE,
            sequence=len(refs),
            observed_through=observed_through,
        ),
    )
    measured_dimensions: list[AssessmentDimension] = []
    if any(ref.availability is EvidenceAvailability.AVAILABLE for ref in refs):
        measured_dimensions.append(AssessmentDimension.READING_COMPREHENSION)
    if summary.vocabulary_responses:
        measured_dimensions.append(AssessmentDimension.VOCABULARY)
    if summary.grammar_question_responses:
        measured_dimensions.append(AssessmentDimension.GRAMMAR)
    measured = tuple(measured_dimensions)
    coverage = EvidenceCoverage(
        measured_dimensions=measured,
        missing_dimensions=tuple(
            dimension for dimension in AssessmentDimension if dimension not in measured
        ),
    )
    hash_input = {
        "watermarks": [item.model_dump(mode="json") for item in watermarks],
        "evidence_refs": [item.model_dump(mode="json") for item in refs],
        "summary": summary.model_dump(mode="json"),
        "coverage": coverage.model_dump(mode="json"),
        "conflicts": [],
        "has_user_correction": has_user_correction,
    }
    return AssessmentEvidenceWindow(
        assessment_id=assessment_id,
        snapshot_hash=_canonical_hash(hash_input),
        watermarks=watermarks,
        evidence_refs=refs,
        summary=summary,
        coverage=coverage,
        has_user_correction=has_user_correction,
    )


def _normalize_reading_evidence_snapshot(payload: object) -> Mapping[str, object]:
    """Keep pre-contract snapshots visible but unavailable for automatic scoring."""

    if not isinstance(payload, Mapping):
        raise ValueError("reading_evidence_snapshot_payload_invalid")
    if "snapshot_hash" in payload:
        return replay_reading_evidence_snapshot(payload)
    required = {"snapshot_id", "captured_at", "reading_artifact_version", "answer_events"}
    if not required.issubset(payload):
        raise ValueError("reading_evidence_legacy_snapshot_invalid")
    snapshot_id = str(payload["snapshot_id"])
    captured_at = str(payload["captured_at"])
    reference = AssessmentEvidenceRef(
        evidence_kind=EvidenceKind.READING_RESPONSE,
        entity_id=snapshot_id,
        observed_at=captured_at,
        source_version="legacy_reading_snapshot_v0",
        contract_level=EvidenceContractLevel.LEGACY_TEXT_PARSER_V1,
        availability=EvidenceAvailability.UNAVAILABLE,
        content_version=str(payload["reading_artifact_version"]),
    )
    return {
        "snapshot_id": snapshot_id,
        "captured_at": captured_at,
        "evidence_ref": reference.model_dump(mode="json"),
        "summary": _sum_level_summaries(()).model_dump(mode="json"),
    }


def replay_assessment_evidence_window(payload: object) -> AssessmentEvidenceWindow:
    """Verify an assessment window can be replayed byte-for-byte from its payload."""

    window = AssessmentEvidenceWindow.model_validate(payload)
    hash_input = {
        "watermarks": [item.model_dump(mode="json") for item in window.watermarks],
        "evidence_refs": [item.model_dump(mode="json") for item in window.evidence_refs],
        "summary": window.summary.model_dump(mode="json"),
        "coverage": window.coverage.model_dump(mode="json"),
        "conflicts": [item.model_dump(mode="json") for item in window.conflicts],
        "has_user_correction": window.has_user_correction,
    }
    if window.snapshot_hash != _canonical_hash(hash_input):
        raise ValueError("assessment_evidence_window_hash_mismatch")
    return window


def _canonical_hash(payload: Mapping[str, object]) -> str:
    return sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _normalized_reading_tier(value: object) -> str:
    tier = str(value or "standard")
    return tier if tier in {"foundation", "standard", "advanced"} else "standard"


def _require_structured_question(
    question: Mapping[str, object], answers: Sequence[StructuredReadingAnswer]
) -> None:
    question_id = question.get("question_id")
    correct_option_id = question.get("correct_answer")
    raw_options = question.get("options")
    if not isinstance(question_id, str) or not question_id:
        raise ValueError("structured_reading_question_id_required")
    if not isinstance(correct_option_id, str) or not correct_option_id:
        raise ValueError("structured_reading_correct_option_required")
    if not answers:
        raise ValueError("structured_reading_answer_required")
    if not isinstance(raw_options, Sequence) or isinstance(raw_options, (str, bytes)):
        raise ValueError("structured_reading_options_required")
    option_ids = {
        str(option.get("option_id"))
        for option in raw_options
        if isinstance(option, Mapping) and option.get("option_id")
    }
    if correct_option_id not in option_ids or any(
        answer.selected_option_id not in option_ids for answer in answers
    ):
        raise ValueError("structured_reading_option_ref_invalid")


def _adaptation_tier(tier: str) -> AdaptationLevel:
    return {
        "foundation": AdaptationLevel.FOUNDATION,
        "standard": AdaptationLevel.DEVELOPING,
        "advanced": AdaptationLevel.ADVANCED,
    }[tier]


def _evidence_independence(value: str | None) -> EvidenceIndependence:
    if value == "independent":
        return EvidenceIndependence.INDEPENDENT
    return EvidenceIndependence.SUPPORTED


def _reading_summary(
    *,
    difficulty_tier: str,
    question_type: str,
    is_correct: bool | None,
    independence: EvidenceIndependence,
) -> LevelEvidenceSummary:
    available = is_correct is not None
    values: dict[str, Any] = {name: 0 for name in LevelEvidenceSummary.model_fields}
    values["completed_tasks"] = int(available)
    values["independent_tasks"] = int(
        available and independence is EvidenceIndependence.INDEPENDENT
    )
    values["hinted_tasks"] = int(available and independence is EvidenceIndependence.SUPPORTED)
    if available:
        values["reading_responses"] = 1
        values[f"reading_{difficulty_tier}_responses"] = 1
        values["reading_correct"] = int(bool(is_correct))
        values[f"reading_{difficulty_tier}_correct"] = int(bool(is_correct))
        if question_type == "vocabulary_in_context":
            values["vocabulary_responses"] = 1
            values["vocabulary_correct"] = int(bool(is_correct))
        if question_type == "grammar_cloze":
            values["grammar_question_responses"] = 1
            values["grammar_question_correct"] = int(bool(is_correct))
    return LevelEvidenceSummary(**values)


def _sum_level_summaries(summaries: Sequence[LevelEvidenceSummary]) -> LevelEvidenceSummary:
    return LevelEvidenceSummary(
        **{
            name: sum(getattr(summary, name) for summary in summaries)
            for name in LevelEvidenceSummary.model_fields
        }
    )


async def record_personalized_run_evidence(
    connection: AsyncConnection,
    *,
    learner_id: str,
    run: VerticalSliceRun,
) -> int:
    material = (
        (
            await connection.execute(
                sa.select(tables.personalized_training_materials).where(
                    tables.personalized_training_materials.c.active_workflow_run_id
                    == run.workflow_run_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if material is None:
        return 0
    requested_asset_ids = [str(item) for item in material["evidence_target_asset_ids"]]
    asset_ids = list(
        (
            await connection.scalars(
                sa.select(tables.learning_asset_index.c.asset_id)
                .where(
                    tables.learning_asset_index.c.learner_id == learner_id,
                    tables.learning_asset_index.c.asset_id.in_(requested_asset_ids),
                )
                .distinct()
            )
        ).all()
    )
    inserted = 0
    for task_ref in run.task_refs:
        if (
            task_ref.task_type is not TaskType.MATCHED_READING
            or task_ref.completed_at is None
            or task_ref.highest_hint_level is None
        ):
            continue
        base_evidence_type = _evidence_type(task_ref.task_type, task_ref.highest_hint_level)
        for asset_id in asset_ids:
            evidence_type = base_evidence_type
            current_last_verified = await connection.scalar(
                sa.select(tables.learning_asset_index.c.last_verified_at).where(
                    tables.learning_asset_index.c.asset_id == asset_id,
                    tables.learning_asset_index.c.learner_id == learner_id,
                )
            )
            if (
                evidence_type
                in {
                    LearningEvidenceType.INDEPENDENT_COMPREHENSION,
                    LearningEvidenceType.INDEPENDENT_OUTPUT,
                }
                and current_last_verified is not None
                and task_ref.completed_at - current_last_verified >= timedelta(days=7)
            ):
                evidence_type = LearningEvidenceType.DELAYED_TRANSFER
            result = await connection.execute(
                pg_insert(tables.learning_evidence)
                .values(
                    evidence_id=f"evidence_{uuid4().hex}",
                    learner_id=learner_id,
                    asset_id=asset_id,
                    evidence_type=evidence_type.value,
                    workflow_run_id=run.workflow_run_id,
                    task_id=task_ref.task_id,
                    source_version=task_ref.completed_task_version,
                    observed_at=task_ref.completed_at,
                    detail={
                        "task_type": task_ref.task_type.value,
                        "highest_hint_level": task_ref.highest_hint_level,
                        "content_version_id": task_ref.content_version_id,
                    },
                )
                .on_conflict_do_nothing(
                    constraint="uq_learning_evidence_source",
                )
            )
            inserted += int(result.rowcount or 0)
    for asset_id in asset_ids:
        await refresh_asset_projection(
            connection,
            learner_id=learner_id,
            asset_id=str(asset_id),
            now=run.updated_at,
        )
    inserted += await _record_grammar_run_evidence(
        connection,
        learner_id=learner_id,
        run=run,
        objective_bundle=material["objective_bundle"],
    )
    return inserted


async def _record_grammar_run_evidence(
    connection: AsyncConnection,
    *,
    learner_id: str,
    run: VerticalSliceRun,
    objective_bundle: object,
) -> int:
    task_refs = {item.task_id: item for item in run.task_refs if item.completed_at is not None}
    task_ids = list(task_refs)
    inserted = 0
    if task_ids:
        challenge_rows = (
            (
                await connection.execute(
                    sa.select(tables.task_grammar_challenges).where(
                        tables.task_grammar_challenges.c.task_id.in_(task_ids)
                    )
                )
            )
            .mappings()
            .all()
        )
        for row in challenge_rows:
            construction_id = row["construction_id"]
            version = row["construction_version"]
            facet = row["tested_facet"]
            task_ref = task_refs[str(row["task_id"])]
            completed_at = task_ref.completed_at
            if construction_id is None or version is None or facet is None or completed_at is None:
                continue
            kind = await _recognition_evidence_kind(
                connection,
                learner_id=learner_id,
                construction_id=str(construction_id),
                construction_version=int(version),
                facet=GrammarFacet(str(facet)),
                context_key=str(row["content_version_id"]),
                observed_at=completed_at,
                resolution_kind=(
                    str(row["resolution_kind"]) if row["resolution_kind"] is not None else None
                ),
                attempt_count=int(row["attempt_count"]),
            )
            if kind is None:
                continue
            inserted += await _insert_grammar_evidence(
                connection,
                evidence=GrammarEvidence(
                    evidence_id=f"grammar_evidence_{uuid4().hex}",
                    learner_id=learner_id,
                    construction_id=str(construction_id),
                    construction_version=int(version),
                    facet=GrammarFacet(str(facet)),
                    modality=GrammarModality.RECEPTIVE,
                    evidence_kind=kind,
                    observed_at=completed_at,
                    context_key=str(row["content_version_id"]),
                    workflow_run_id=run.workflow_run_id,
                    task_id=str(row["task_id"]),
                ),
                detail={
                    "challenge_id": str(row["challenge_id"]),
                    "task_kind": str(row["task_kind"]),
                    "attempt_count": int(row["attempt_count"]),
                    "hint_revealed": bool(row["hint_revealed"]),
                    "resolution_kind": row["resolution_kind"],
                },
            )

    grammar_targets = _grammar_targets(objective_bundle)
    expression_task_ids = [
        task_ref.task_id
        for task_ref in run.task_refs
        if task_ref.task_type is TaskType.MICRO_EXPRESSION and task_ref.completed_at is not None
    ]
    attempted_expression_task_ids = (
        set(
            await connection.scalars(
                sa.select(tables.attempt_versions.c.task_id)
                .where(tables.attempt_versions.c.task_id.in_(expression_task_ids))
                .distinct()
            )
        )
        if expression_task_ids
        else set()
    )
    for task_ref in run.task_refs:
        if (
            task_ref.task_type is not TaskType.MICRO_EXPRESSION
            or task_ref.completed_at is None
            or task_ref.task_id not in attempted_expression_task_ids
        ):
            continue
        for construction_id, version in grammar_targets:
            inserted += await _insert_grammar_evidence(
                connection,
                evidence=GrammarEvidence(
                    evidence_id=f"grammar_evidence_{uuid4().hex}",
                    learner_id=learner_id,
                    construction_id=construction_id,
                    construction_version=version,
                    facet=GrammarFacet.USE,
                    modality=GrammarModality.PRODUCTIVE,
                    evidence_kind=GrammarEvidenceKind.PRODUCTION_ATTEMPT_UNVERIFIED,
                    observed_at=task_ref.completed_at,
                    context_key=task_ref.content_version_id,
                    workflow_run_id=run.workflow_run_id,
                    task_id=task_ref.task_id,
                ),
                detail={
                    "task_type": task_ref.task_type.value,
                    "highest_hint_level": task_ref.highest_hint_level,
                    "validation_status": "target_use_not_verified",
                },
            )
    return inserted


async def _recognition_evidence_kind(
    connection: AsyncConnection,
    *,
    learner_id: str,
    construction_id: str,
    construction_version: int,
    facet: GrammarFacet,
    context_key: str,
    observed_at: datetime,
    resolution_kind: str | None,
    attempt_count: int,
) -> GrammarEvidenceKind | None:
    if resolution_kind in {"answer_revealed", "legacy_unverified"}:
        return GrammarEvidenceKind.EXPOSURE
    if resolution_kind in {"supported_correction", "supported_response"}:
        return GrammarEvidenceKind.SUPPORTED_RECOGNITION
    if resolution_kind not in {"independent_correction", "independent_response"}:
        return GrammarEvidenceKind.ATTEMPT_FAILED if attempt_count else None
    previous = (
        (
            await connection.execute(
                sa.select(
                    tables.grammar_learning_evidence.c.context_key,
                    tables.grammar_learning_evidence.c.observed_at,
                ).where(
                    tables.grammar_learning_evidence.c.learner_id == learner_id,
                    tables.grammar_learning_evidence.c.construction_id == construction_id,
                    tables.grammar_learning_evidence.c.construction_version == construction_version,
                    tables.grammar_learning_evidence.c.facet == facet.value,
                    tables.grammar_learning_evidence.c.modality == GrammarModality.RECEPTIVE.value,
                    tables.grammar_learning_evidence.c.evidence_kind.in_(
                        [
                            GrammarEvidenceKind.INDEPENDENT_RECOGNITION.value,
                            GrammarEvidenceKind.DELAYED_TRANSFER.value,
                        ]
                    ),
                )
            )
        )
        .mappings()
        .all()
    )
    if any(
        str(item["context_key"]) != context_key
        and observed_at - item["observed_at"] >= timedelta(days=7)
        for item in previous
    ):
        return GrammarEvidenceKind.DELAYED_TRANSFER
    return GrammarEvidenceKind.INDEPENDENT_RECOGNITION


async def _insert_grammar_evidence(
    connection: AsyncConnection,
    *,
    evidence: GrammarEvidence,
    detail: dict[str, object],
) -> int:
    result = await connection.execute(
        pg_insert(tables.grammar_learning_evidence)
        .values(
            evidence_id=evidence.evidence_id,
            learner_id=evidence.learner_id,
            construction_id=evidence.construction_id,
            construction_version=evidence.construction_version,
            facet=evidence.facet.value,
            modality=evidence.modality.value,
            evidence_kind=evidence.evidence_kind.value,
            context_key=evidence.context_key,
            workflow_run_id=evidence.workflow_run_id,
            task_id=evidence.task_id,
            observed_at=evidence.observed_at,
            detail=detail,
        )
        .on_conflict_do_nothing(constraint="uq_grammar_evidence_source")
    )
    inserted = int(result.rowcount or 0)
    await refresh_grammar_projection(
        connection,
        learner_id=evidence.learner_id,
        construction_id=evidence.construction_id,
        construction_version=evidence.construction_version,
        facet=evidence.facet,
        modality=evidence.modality,
        now=evidence.observed_at,
    )
    return inserted


async def refresh_grammar_projection(
    connection: AsyncConnection,
    *,
    learner_id: str,
    construction_id: str,
    construction_version: int,
    facet: GrammarFacet,
    modality: GrammarModality,
    now: datetime,
) -> None:
    rows = (
        (
            await connection.execute(
                sa.select(tables.grammar_learning_evidence)
                .where(
                    tables.grammar_learning_evidence.c.learner_id == learner_id,
                    tables.grammar_learning_evidence.c.construction_id == construction_id,
                    tables.grammar_learning_evidence.c.construction_version == construction_version,
                    tables.grammar_learning_evidence.c.facet == facet.value,
                    tables.grammar_learning_evidence.c.modality == modality.value,
                )
                .order_by(
                    tables.grammar_learning_evidence.c.observed_at,
                    tables.grammar_learning_evidence.c.evidence_id,
                )
            )
        )
        .mappings()
        .all()
    )
    if not rows:
        return
    projection = project_grammar_state(
        tuple(
            GrammarEvidence(
                evidence_id=str(row["evidence_id"]),
                learner_id=str(row["learner_id"]),
                construction_id=str(row["construction_id"]),
                construction_version=int(row["construction_version"]),
                facet=GrammarFacet(str(row["facet"])),
                modality=GrammarModality(str(row["modality"])),
                evidence_kind=GrammarEvidenceKind(str(row["evidence_kind"])),
                observed_at=row["observed_at"],
                context_key=str(row["context_key"]),
                workflow_run_id=row["workflow_run_id"],
                task_id=row["task_id"],
            )
            for row in rows
        ),
        now=now,
    )
    await connection.execute(
        pg_insert(tables.learner_grammar_states)
        .values(
            learner_id=projection.learner_id,
            construction_id=projection.construction_id,
            construction_version=projection.construction_version,
            facet=projection.facet.value,
            modality=projection.modality.value,
            status=projection.status.value,
            evidence_count=projection.evidence_count,
            independent_context_count=projection.independent_context_count,
            last_verified_at=projection.last_verified_at,
            next_review_at=projection.next_review_at,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[
                tables.learner_grammar_states.c.learner_id,
                tables.learner_grammar_states.c.construction_id,
                tables.learner_grammar_states.c.construction_version,
                tables.learner_grammar_states.c.facet,
                tables.learner_grammar_states.c.modality,
            ],
            set_={
                "status": projection.status.value,
                "evidence_count": projection.evidence_count,
                "independent_context_count": projection.independent_context_count,
                "last_verified_at": projection.last_verified_at,
                "next_review_at": projection.next_review_at,
                "updated_at": now,
            },
        )
    )


def _grammar_targets(value: object) -> tuple[tuple[str, int], ...]:
    if not isinstance(value, dict):
        return ()
    raw_targets = value.get("target_grammar_structures")
    if not isinstance(raw_targets, list):
        return ()
    targets: list[tuple[str, int]] = []
    for raw in raw_targets:
        if not isinstance(raw, dict):
            continue
        construction_id = raw.get("construction_id")
        version = raw.get("construction_version")
        if isinstance(construction_id, str) and isinstance(version, int):
            targets.append((construction_id, version))
    return tuple(dict.fromkeys(targets))


async def refresh_asset_projection(
    connection: AsyncConnection,
    *,
    learner_id: str,
    asset_id: str,
    now: datetime,
    increment_version: bool = True,
) -> None:
    rows = (
        (
            await connection.execute(
                sa.select(tables.learning_evidence)
                .where(
                    tables.learning_evidence.c.learner_id == learner_id,
                    tables.learning_evidence.c.asset_id == asset_id,
                )
                .order_by(tables.learning_evidence.c.observed_at)
            )
        )
        .mappings()
        .all()
    )
    projection = project_learning_state(
        tuple(
            LearningEvidence(
                evidence_id=str(row["evidence_id"]),
                evidence_type=LearningEvidenceType(str(row["evidence_type"])),
                observed_at=row["observed_at"],
                workflow_run_id=row["workflow_run_id"],
                task_id=row["task_id"],
                source_version=row["source_version"],
            )
            for row in rows
        ),
        now=now,
    )
    values: dict[str, object] = {
        "evidence_status": projection.status.value,
        "evidence_count": projection.evidence_count,
        "last_verified_at": projection.last_verified_at,
        "next_review_at": projection.next_review_at,
        "updated_at": now,
    }
    if increment_version:
        values["version"] = tables.learning_asset_index.c.version + 1
    await connection.execute(
        tables.learning_asset_index.update()
        .where(
            tables.learning_asset_index.c.asset_id == asset_id,
            tables.learning_asset_index.c.learner_id == learner_id,
        )
        .values(**values)
    )


def _evidence_type(task_type: TaskType, highest_hint_level: int) -> LearningEvidenceType:
    if task_type is TaskType.MICRO_EXPRESSION:
        return (
            LearningEvidenceType.INDEPENDENT_OUTPUT
            if highest_hint_level == 0
            else LearningEvidenceType.SUPPORTED_OUTPUT
        )
    return (
        LearningEvidenceType.INDEPENDENT_COMPREHENSION
        if highest_hint_level == 0
        else LearningEvidenceType.SUPPORTED_COMPREHENSION
    )
