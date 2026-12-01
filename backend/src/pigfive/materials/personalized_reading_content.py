"""Adapt learner-owned reading materials to the reading lab."""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenge import (
    GrammarChallenge,
    GrammarChallengeOption,
    GrammarTaskKind,
)
from pigfive.reading.grammar_ontology import (
    GrammarFacet,
    load_grammar_catalog,
    resolve_construction_id,
)
from pigfive.reading.models import (
    DifficultyStatus,
    MaterialRef,
    RightsStatus,
    TextSpan,
)

_CONTENT_PREFIX = "training_material_"
_EXPRESSION_MARKER = "__expression_v1"
ARTICLE_IMPORT_VERSION = "learner_article_import_v1"
_ALLOWED_ANNOTATIONS = [
    "vocabulary",
    "grammar",
    "claim",
    "evidence",
    "logic",
    "uncertain",
    "reusable_expression",
]


def is_personalized_content(content_version_id: str) -> bool:
    return content_version_id.startswith(_CONTENT_PREFIX)


def is_personalized_expression(content_version_id: str) -> bool:
    return _EXPRESSION_MARKER in content_version_id


def parent_material_id(content_version_id: str) -> str:
    if is_personalized_expression(content_version_id):
        return content_version_id.split(_EXPRESSION_MARKER, maxsplit=1)[0]
    return content_version_id


async def owned_material_row(
    connection: AsyncConnection, learner_id: str, material_id: str
) -> RowMapping | None:
    return (
        (
            await connection.execute(
                sa.select(tables.personalized_training_materials).where(
                    tables.personalized_training_materials.c.material_id == material_id,
                    tables.personalized_training_materials.c.learner_id == learner_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )


async def material_row_for_task(
    connection: AsyncConnection, task: LearningTask
) -> RowMapping | None:
    content_version_id = task.current_material.content_version_id
    if not is_personalized_content(content_version_id):
        return None
    material_id = parent_material_id(content_version_id)
    row = (
        (
            await connection.execute(
                sa.select(tables.personalized_training_materials)
                .join(
                    tables.workflow_runs,
                    tables.workflow_runs.c.learner_id
                    == tables.personalized_training_materials.c.learner_id,
                )
                .where(
                    tables.personalized_training_materials.c.material_id == material_id,
                    tables.workflow_runs.c.workflow_run_id == task.workflow_run_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_not_owned_by_task_learner",
        )
    return row


def material_ref(row: RowMapping | Mapping[str, Any]) -> MaterialRef:
    payload = _hash_payload(row)
    return MaterialRef(
        content_id=str(row["material_id"]),
        content_version_id=str(row["material_id"]),
        content_hash=sha256(payload.encode("utf-8")).hexdigest(),
        rights_status=RightsStatus.ELIGIBLE_RELEASE,
        difficulty_status=DifficultyStatus.UNCALIBRATED,
    )


def has_reviewed_reading_package(row: RowMapping | Mapping[str, Any]) -> bool:
    question_bank = row["question_bank"]
    grammar = row["grammar_annotations"]
    objective = row["objective_bundle"]
    return (
        row["quality_status"] == "semantic_reviewed"
        and isinstance(question_bank, list)
        and bool(question_bank)
        and isinstance(question_bank[0], dict)
        and isinstance(grammar, list)
        and bool(grammar)
        and isinstance(grammar[0], dict)
        and isinstance(objective, dict)
        and isinstance(objective.get("objective_bundle_id"), str)
        and bool(objective["objective_bundle_id"])
    )


def is_direct_article_import(row: RowMapping | Mapping[str, Any]) -> bool:
    return row["source_kind"] == "imported" and row.get("graph_version") == ARTICLE_IMPORT_VERSION


def is_reading_material_validated(row: RowMapping | Mapping[str, Any]) -> bool:
    if is_direct_article_import(row):
        return row["quality_status"] == "structurally_validated" and isinstance(
            row["question_bank"], list
        )
    return has_reviewed_reading_package(row)


def learner_item(
    row: RowMapping | Mapping[str, Any],
) -> dict[str, Any]:
    direct_import = is_direct_article_import(row)
    required_status = "structurally_validated" if direct_import else "semantic_reviewed"
    if row["quality_status"] != required_status:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "imported_reading_validation_required"
            if direct_import
            else "personalized_reading_semantic_review_required",
        )
    question_bank = row["question_bank"]
    grammar_annotations = row["grammar_annotations"]
    if not isinstance(question_bank, list) or (not direct_import and not question_bank):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_question_bank_missing",
        )
    if not isinstance(grammar_annotations, list) or (not direct_import and not grammar_annotations):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_grammar_annotation_missing",
        )
    material_id = str(row["material_id"])
    paragraphs = [
        {"paragraph_id": f"personalized_p_{index:02d}", "text": str(text)}
        for index, text in enumerate(row["paragraphs"], start=1)
    ]
    return {
        "content_type": "imported_reading" if direct_import else "matched_reading",
        "content_version_id": material_id,
        "title": str(row["title"]),
        "paragraphs": paragraphs,
        "allowed_annotations": list(_ALLOWED_ANNOTATIONS),
        "question_bank": question_bank,
        "grammar_challenges": grammar_annotations,
    }


def reading_question(row: RowMapping | Mapping[str, Any]) -> dict[str, Any]:
    question_bank = row["question_bank"]
    if is_direct_article_import(row) or not isinstance(question_bank, list) or not question_bank:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_question_bank_missing",
        )
    question = question_bank[0]
    if not isinstance(question, dict):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_question_invalid",
        )
    return dict(question)


def grammar_challenge(row: RowMapping | Mapping[str, Any]) -> GrammarChallenge:
    annotations = row["grammar_annotations"]
    if not isinstance(annotations, list) or not annotations:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_grammar_annotation_missing",
        )
    annotation = annotations[0]
    if not isinstance(annotation, dict):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_grammar_annotation_invalid",
        )
    try:
        construction_id = resolve_construction_id(
            str(annotation.get("construction_id", annotation["error_type"]))
        )
        construction = load_grammar_catalog().by_id(construction_id)
        return GrammarChallenge(
            challenge_id=str(annotation["challenge_id"]),
            paragraph_id=str(annotation["paragraph_id"]),
            correct_text=str(annotation["correct_text"]),
            incorrect_text=str(annotation["incorrect_text"]),
            construction_id=construction_id,
            construction_version=int(annotation.get("construction_version", construction.version)),
            tested_facet=GrammarFacet(str(annotation.get("tested_facet", "form"))),
            error_type=str(annotation["error_type"]),
            hint=str(annotation["hint"]),
            task_kind=GrammarTaskKind(str(annotation.get("task_kind", "correct_form"))),
            prompt=str(
                annotation.get(
                    "prompt",
                    "Find the grammar error and enter the correct replacement.",
                )
            ),
            options=tuple(
                GrammarChallengeOption(
                    option_id=str(option["option_id"]),
                    text=str(option["text"]),
                )
                for option in annotation.get("options", [])
                if isinstance(option, dict)
            ),
            expected_answer=(
                str(annotation["expected_answer"])
                if annotation.get("expected_answer") is not None
                else None
            ),
            selection_reason_codes=tuple(
                str(value) for value in annotation.get("selection_reason_codes", [])
            ),
        )
    except (KeyError, ValueError) as exc:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "personalized_reading_grammar_annotation_invalid",
        ) from exc


def validate_span(row: RowMapping | Mapping[str, Any], span: TextSpan) -> None:
    paragraph = paragraph_text(row, span.paragraph_id)
    if paragraph[span.start : span.end] != span.text_quote:
        raise DomainError(
            PublicErrorCode.SAVE_NOT_CONFIRMED,
            "annotation_span_not_in_assigned_content",
        )


def paragraph_text(row: RowMapping | Mapping[str, Any], paragraph_id: str) -> str:
    for part in learner_item(row)["paragraphs"]:
        if part["paragraph_id"] == paragraph_id:
            return str(part["text"])
    raise DomainError(
        PublicErrorCode.CONTENT_NOT_ELIGIBLE,
        "annotation_paragraph_unavailable",
    )


def approved_hint(row: RowMapping | Mapping[str, Any], hint_level: int) -> str:
    hint = reading_question(row)["hints"].get(f"h{hint_level}")
    if not isinstance(hint, str):
        raise DomainError(PublicErrorCode.CONTENT_NOT_ELIGIBLE, "approved_hint_unavailable")
    return hint


def _hash_payload(row: RowMapping | Mapping[str, Any]) -> str:
    return json.dumps(
        {
            "material_id": str(row["material_id"]),
            "title": str(row["title"]),
            "paragraphs": list(row["paragraphs"]),
            "focus_points": list(row["focus_points"]),
            "objective_bundle": row["objective_bundle"],
            "question_bank": row["question_bank"],
            "grammar_annotations": row["grammar_annotations"],
            "source_kind": row["source_kind"],
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
