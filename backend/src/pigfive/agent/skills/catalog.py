"""Discover structured teaching skill resources and load details only when selected."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pigfive.agent.skills.runtime import ActiveLearningSkill
from pigfive.agent.tools import ToolActorType, ToolRegistry


class SkillEvidenceStatus(StrEnum):
    ENGINEERING_VALIDATED = "engineering_validated"
    HUMAN_EFFECT_UNVERIFIED = "human_effect_unverified"


class LearningSkill(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    skill_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,79}$")
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    family_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.-]{2,79}$")
    variant_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    name: str = Field(min_length=1, max_length=80)
    learner_facing_purpose: str = Field(min_length=1, max_length=240)
    applicable_stages: frozenset[str]
    task_kinds: frozenset[str]
    trigger_conditions: tuple[str, ...]
    prerequisites: tuple[str, ...]
    cognitive_steps: tuple[str, ...] = Field(min_length=2, max_length=7)
    allowed_tools: frozenset[str] = Field(default_factory=frozenset)
    prohibited_actions: tuple[str, ...] = Field(min_length=1)
    scaffold_ladder: tuple[str, ...] = Field(min_length=2, max_length=7)
    required_learner_artifacts: tuple[str, ...] = Field(min_length=1)
    success_rubric: tuple[str, ...] = Field(min_length=1)
    fade_policy: tuple[str, ...] = Field(min_length=1)
    transfer_plan: tuple[str, ...] = Field(min_length=1)
    source_lineage: tuple[str, ...] = Field(min_length=1)
    evidence_status: SkillEvidenceStatus = SkillEvidenceStatus.HUMAN_EFFECT_UNVERIFIED

    @model_validator(mode="after")
    def validate_scope(self) -> LearningSkill:
        if not self.applicable_stages or not self.task_kinds:
            raise ValueError("learning_skill_scope_required")
        _validate_variant_identity(self.skill_id, self.family_id, self.variant_id)
        return self


class LearningSkillSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    skill_id: str
    version: str
    family_id: str | None
    variant_id: str | None
    name: str
    learner_facing_purpose: str
    trigger_reason: str
    available_tools: tuple[str, ...]
    evidence_status: SkillEvidenceStatus
    detail_path: str


class LearningSkillCatalogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    skill_id: str
    version: str
    family_id: str | None
    variant_id: str | None
    name: str
    description: str
    learner_facing_purpose: str
    applicable_stages: tuple[str, ...]
    task_kinds: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    evidence_status: SkillEvidenceStatus
    source_files: tuple[str, ...]


class LearningSkillContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_kind: str
    stage: str
    annotation_kinds: tuple[str, ...] = ()
    attempt_count: int = Field(default=0, ge=0)
    intervention_count: int = Field(default=0, ge=0)
    revision_count: int = Field(default=0, ge=0)
    highest_hint_level: int = Field(default=0, ge=0, le=4)
    annotation_guidance_requested: bool = False
    intensive_reading_requested: bool = False
    word_analysis_requested: bool = False


@dataclass(frozen=True)
class _SkillManifest:
    folder_name: str
    skill_id: str
    version: str
    family_id: str | None
    variant_id: str | None
    display_name: str
    description: str
    learner_facing_purpose: str
    applicable_stages: frozenset[str]
    task_kinds: frozenset[str]
    allowed_tools: frozenset[str]
    evidence_status: SkillEvidenceStatus
    source_path: Path | None = None


class LearningSkillRegistry:
    """Keep metadata ready and load teaching instructions when a skill is selected."""

    def __init__(self, skills: tuple[LearningSkill, ...], tool_registry: ToolRegistry) -> None:
        self._tool_registry = tool_registry
        self._manifests: dict[tuple[str, str], _SkillManifest] = {}
        self._details: dict[tuple[str, str], LearningSkill] = {}
        self._bodies: dict[tuple[str, str], str] = {}
        for skill in skills:
            manifest = _manifest_from_skill(skill)
            self._register(manifest)
            key = (skill.skill_id, skill.version)
            self._details[key] = skill
            self._bodies[key] = _body_from_skill(skill)
        self._latest = _latest_versions(self._manifests.values())

    @classmethod
    def from_directory(cls, root: Path, tool_registry: ToolRegistry) -> LearningSkillRegistry:
        registry = cls((), tool_registry)
        for path in sorted(root.glob("*/skill.json")):
            registry._register(_read_manifest(path))
        if not registry._manifests:
            raise ValueError("learning_skill_catalog_empty")
        registry._latest = _latest_versions(registry._manifests.values())
        return registry

    def _register(self, manifest: _SkillManifest) -> None:
        key = (manifest.skill_id, manifest.version)
        if key in self._manifests:
            raise ValueError("duplicate_learning_skill_version")
        _validate_variant_identity(manifest.skill_id, manifest.family_id, manifest.variant_id)
        self._validate_tools(manifest)
        self._manifests[key] = manifest

    def published(self, skill_id: str, version: str) -> LearningSkill:
        key = (skill_id, version)
        if key not in self._details:
            manifest = self._manifests[key]
            if manifest.source_path is None:
                raise KeyError(key)
            detail, body = _read_detail(manifest)
            self._details[key] = detail
            self._bodies[key] = body
        return self._details[key]

    def latest(self, skill_id: str) -> LearningSkill:
        return self.published(skill_id, self._latest[skill_id])

    def latest_family_variant(self, family_id: str, variant_id: str) -> LearningSkill:
        return self.latest(f"{family_id}.{variant_id}")

    def family_variants(self, family_id: str) -> tuple[LearningSkillCatalogEntry, ...]:
        return tuple(entry for entry in self.catalog() if entry.family_id == family_id)

    def list(self) -> tuple[LearningSkill, ...]:
        return tuple(self.published(*key) for key in sorted(self._manifests))

    def loaded_versions(self) -> tuple[tuple[str, str], ...]:
        """Diagnostics used to prove progressive disclosure in tests."""
        return tuple(sorted(self._details))

    def catalog(self) -> tuple[LearningSkillCatalogEntry, ...]:
        return tuple(
            LearningSkillCatalogEntry(
                skill_id=manifest.skill_id,
                version=manifest.version,
                family_id=manifest.family_id,
                variant_id=manifest.variant_id,
                name=manifest.display_name,
                description=manifest.description,
                learner_facing_purpose=manifest.learner_facing_purpose,
                applicable_stages=tuple(sorted(manifest.applicable_stages)),
                task_kinds=tuple(sorted(manifest.task_kinds)),
                allowed_tools=tuple(sorted(manifest.allowed_tools)),
                evidence_status=manifest.evidence_status,
                source_files=(f"agent/skills/resources/{manifest.folder_name}/skill.json",),
            )
            for manifest in sorted(
                self._manifests.values(), key=lambda item: (item.skill_id, item.version)
            )
        )

    def runtime_instructions(self, skill_id: str, version: str) -> str:
        self.published(skill_id, version)
        return self._bodies[(skill_id, version)]

    def recommend(self, context: LearningSkillContext) -> LearningSkillSummary | None:
        match = _recommendation(context)
        if match is None:
            return None
        skill_id, reason = match
        manifest = self._manifests[(skill_id, self._latest[skill_id])]
        if (
            context.task_kind not in manifest.task_kinds
            or context.stage not in manifest.applicable_stages
        ):
            return None
        available = self._tool_registry.allowed_for(
            actor_type=ToolActorType.LEARNER,
            run_stage=context.stage,
            task_type=context.task_kind,
            permission_scopes=frozenset(),
        )
        allowed_names = {spec.name for spec in available}
        return LearningSkillSummary(
            skill_id=manifest.skill_id,
            version=manifest.version,
            family_id=manifest.family_id,
            variant_id=manifest.variant_id,
            name=manifest.display_name,
            learner_facing_purpose=manifest.learner_facing_purpose,
            trigger_reason=reason,
            available_tools=tuple(sorted(manifest.allowed_tools & allowed_names)),
            evidence_status=manifest.evidence_status,
            detail_path=f"/v1/learning-skills/{manifest.skill_id}/versions/{manifest.version}",
        )

    def runtime_for(
        self, context: LearningSkillContext, tool_name: str
    ) -> ActiveLearningSkill | None:
        summary = self.recommend(context)
        if summary is None:
            return None
        manifest = self._manifests[(summary.skill_id, summary.version)]
        if tool_name not in manifest.allowed_tools:
            return None
        detail = self.published(summary.skill_id, summary.version)
        return self._active_skill(detail)

    def runtime_family_variant(
        self, family_id: str, variant_id: str, tool_name: str
    ) -> ActiveLearningSkill | None:
        detail = self.latest_family_variant(family_id, variant_id)
        if tool_name not in detail.allowed_tools:
            return None
        return self._active_skill(detail)

    def _active_skill(self, detail: LearningSkill) -> ActiveLearningSkill:
        return ActiveLearningSkill(
            skill_id=detail.skill_id,
            version=detail.version,
            family_id=detail.family_id,
            variant_id=detail.variant_id,
            instructions_markdown=self._bodies[(detail.skill_id, detail.version)],
            allowed_tools=detail.allowed_tools,
        )

    def _validate_tools(self, manifest: _SkillManifest) -> None:
        registered = {spec.name: spec for spec in self._tool_registry.list()}
        for name in manifest.allowed_tools:
            if name not in registered:
                raise ValueError(f"learning_skill_unknown_tool:{name}")
            tool = registered[name]
            if tool.allowed_task_types and not manifest.task_kinds.issubset(
                tool.allowed_task_types
            ):
                raise ValueError(f"learning_skill_tool_scope_mismatch:{name}")


def _read_manifest(path: Path) -> _SkillManifest:
    frontmatter = _mapping(_read_definition(path), "frontmatter")
    metadata = _mapping(frontmatter, "metadata")
    folder_name = path.parent.name
    if frontmatter.get("name") != folder_name:
        raise ValueError(f"learning_skill_folder_name_mismatch:{path}")
    return _SkillManifest(
        folder_name=folder_name,
        skill_id=_text(metadata, "skill-id"),
        version=_text(metadata, "version"),
        family_id=_optional_text(metadata, "family-id"),
        variant_id=_optional_text(metadata, "variant-id"),
        display_name=_text(metadata, "display-name"),
        description=_text(frontmatter, "description"),
        learner_facing_purpose=_text(metadata, "learner-facing-purpose"),
        applicable_stages=frozenset(_strings(metadata, "applicable-stages")),
        task_kinds=frozenset(_strings(metadata, "task-kinds")),
        allowed_tools=frozenset(_strings(metadata, "allowed-tools", allow_empty=True)),
        evidence_status=SkillEvidenceStatus(_text(metadata, "evidence-status")),
        source_path=path,
    )


def _read_definition(path: Path) -> dict[str, Any]:
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"learning_skill_definition_invalid:{path}")
    return parsed


def _read_detail(manifest: _SkillManifest) -> tuple[LearningSkill, str]:
    assert manifest.source_path is not None
    definition = _read_definition(manifest.source_path)
    body = _text(definition, "instructions")
    sections = _markdown_lists(body)
    detail = LearningSkill(
        skill_id=manifest.skill_id,
        version=manifest.version,
        family_id=manifest.family_id,
        variant_id=manifest.variant_id,
        name=manifest.display_name,
        learner_facing_purpose=manifest.learner_facing_purpose,
        applicable_stages=manifest.applicable_stages,
        task_kinds=manifest.task_kinds,
        allowed_tools=manifest.allowed_tools,
        trigger_conditions=sections["Trigger conditions"],
        prerequisites=sections["Prerequisites"],
        cognitive_steps=sections["Cognitive steps"],
        prohibited_actions=sections["Prohibited actions"],
        scaffold_ladder=sections["Scaffold ladder"],
        required_learner_artifacts=sections["Required learner artifacts"],
        success_rubric=sections["Success rubric"],
        fade_policy=sections["Fade policy"],
        transfer_plan=sections["Transfer plan"],
        source_lineage=sections["Source lineage"],
        evidence_status=manifest.evidence_status,
    )
    references = _mapping(definition, "references")
    instructions = (
        f"# Runtime reference: {name}\n\n{_text(references, name)}" for name in references
    )
    return detail, "\n\n".join((body, *instructions))


def _markdown_lists(body: str) -> dict[str, tuple[str, ...]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
            continue
        match = re.match(r"^(?:- |\d+\. )(.*\S)\s*$", line)
        if current is not None and match:
            sections[current].append(match.group(1))
    required = {
        "Trigger conditions",
        "Prerequisites",
        "Cognitive steps",
        "Prohibited actions",
        "Scaffold ladder",
        "Required learner artifacts",
        "Success rubric",
        "Fade policy",
        "Transfer plan",
        "Source lineage",
    }
    missing = sorted(name for name in required if not sections.get(name))
    if missing:
        raise ValueError(f"learning_skill_sections_missing:{','.join(missing)}")
    return {name: tuple(values) for name, values in sections.items()}


def _manifest_from_skill(skill: LearningSkill) -> _SkillManifest:
    return _SkillManifest(
        folder_name=skill.skill_id.replace(".", "-").replace("_", "-"),
        skill_id=skill.skill_id,
        version=skill.version,
        family_id=skill.family_id,
        variant_id=skill.variant_id,
        display_name=skill.name,
        description=skill.learner_facing_purpose,
        learner_facing_purpose=skill.learner_facing_purpose,
        applicable_stages=skill.applicable_stages,
        task_kinds=skill.task_kinds,
        allowed_tools=skill.allowed_tools,
        evidence_status=skill.evidence_status,
    )


def _body_from_skill(skill: LearningSkill) -> str:
    steps = "\n".join(f"{index}. {step}" for index, step in enumerate(skill.cognitive_steps, 1))
    prohibited = "\n".join(f"- {item}" for item in skill.prohibited_actions)
    return f"## Cognitive steps\n\n{steps}\n\n## Prohibited actions\n\n{prohibited}"


def _latest_versions(manifests: Iterable[_SkillManifest]) -> dict[str, str]:
    latest: dict[str, str] = {}
    for manifest in manifests:
        current = latest.get(manifest.skill_id)
        if current is None or _semver(manifest.version) > _semver(current):
            latest[manifest.skill_id] = manifest.version
    return latest


def _semver(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


def _recommendation(context: LearningSkillContext) -> tuple[str, str] | None:
    annotations = set(context.annotation_kinds)
    if context.task_kind in {"calibration_reading", "matched_reading"}:
        if context.intensive_reading_requested:
            return "reading.sentence_skeleton", "intensive_reading_attempt_available"
        if context.annotation_guidance_requested:
            return "reading.annotation_guidance", "learner_requests_annotation_guidance"
        if context.word_analysis_requested:
            return "reading.word_analysis", "word_selected_for_analysis"
        if {"grammar", "uncertain"} & annotations:
            return "reading.sentence_skeleton", "syntax_or_uncertainty_annotation_present"
        if "claim" in annotations and "evidence" not in annotations:
            return "reading.claim_evidence", "claim_needs_minimum_evidence"
        if context.intervention_count or context.highest_hint_level:
            return "reading.overreach_check", "reading_help_already_requested"
        return "reading.claim_evidence", "reading_task_start"
    if context.task_kind == "micro_expression":
        if context.attempt_count == 0:
            return "expression.claim_reason_example", "expression_v1_not_started"
        if context.intervention_count > context.revision_count:
            return "expression.single_priority_revision", "intervention_requires_revision"
        return "expression.single_priority_revision", "expression_v1_available"
    return None


def _mapping(value: dict[str, Any], key: str) -> dict[str, Any]:
    item = value.get(key)
    if not isinstance(item, dict):
        raise ValueError(f"learning_skill_metadata_invalid:{key}")
    return item


def _text(value: dict[str, Any], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise ValueError(f"learning_skill_text_invalid:{key}")
    return item.strip()


def _optional_text(value: dict[str, Any], key: str) -> str | None:
    if key not in value:
        return None
    return _text(value, key)


def _validate_variant_identity(
    skill_id: str, family_id: str | None, variant_id: str | None
) -> None:
    if (family_id is None) != (variant_id is None):
        raise ValueError("learning_skill_variant_identity_incomplete")
    if family_id is not None and skill_id != f"{family_id}.{variant_id}":
        raise ValueError("learning_skill_variant_identity_mismatch")


def _strings(value: dict[str, Any], key: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    item = value.get(key)
    if (
        not isinstance(item, list)
        or (not item and not allow_empty)
        or not all(isinstance(entry, str) for entry in item)
    ):
        raise ValueError(f"learning_skill_list_invalid:{key}")
    return tuple(entry for entry in item if entry)


def build_learning_skill_registry(tool_registry: ToolRegistry) -> LearningSkillRegistry:
    return LearningSkillRegistry.from_directory(
        Path(__file__).with_name("resources"), tool_registry
    )


__all__ = [
    "LearningSkill",
    "LearningSkillCatalogEntry",
    "LearningSkillContext",
    "LearningSkillRegistry",
    "LearningSkillSummary",
    "SkillEvidenceStatus",
    "build_learning_skill_registry",
]
