"""Deterministic allowlists for learner-runtime and control-plane tools."""

from __future__ import annotations

from pigfive.agent.tools.contracts import (
    ExpectedVersionScope,
    ToolActorType,
    ToolAuditStrategy,
    ToolKind,
    ToolRiskLevel,
    ToolSpec,
)

DICTIONARY_LOOKUP_TOOL = "reading.lookup_dictionary.v1"

_RUNTIME_SPECS = (
    ToolSpec(
        name="reading.analyze_selection.v1",
        version="1.0.0",
        kind=ToolKind.MODEL,
        risk_level=ToolRiskLevel.MODERATE,
        allowed_actor_types=frozenset({ToolActorType.LEARNER, ToolActorType.ORCHESTRATOR}),
        allowed_task_types=frozenset({"calibration_reading", "matched_reading"}),
        expected_version_scope=ExpectedVersionScope.TASK,
        requires_call_accounting=True,
        requires_audit=True,
        audit_strategy=ToolAuditStrategy.EXECUTOR,
        timeout_seconds=300,
        max_calls_per_run=8,
        fallback_policy="deterministic_selection_explanation",
        input_schema={"type": "object", "required": ["span", "learner_question"]},
        output_schema={"type": "object", "required": ["analysis_id", "analysis_status"]},
    ),
    ToolSpec(
        name=DICTIONARY_LOOKUP_TOOL,
        version="1.0.0",
        kind=ToolKind.QUERY,
        risk_level=ToolRiskLevel.LOW,
        allowed_actor_types=frozenset({ToolActorType.LEARNER}),
        allowed_task_types=frozenset({"calibration_reading", "matched_reading"}),
        expected_version_scope=ExpectedVersionScope.TASK,
        requires_call_accounting=True,
        requires_audit=True,
        audit_strategy=ToolAuditStrategy.EXECUTOR,
        timeout_seconds=5,
        max_calls_per_run=40,
        fallback_policy="reject",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["word"],
            "properties": {"word": {"type": "string", "minLength": 1, "maxLength": 64}},
        },
        output_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["word", "found"],
            "properties": {
                "word": {"type": "string"},
                "found": {"type": "boolean"},
                "headword": {"type": "string"},
                "dictionary_ref": {"type": "string"},
                "note": {"type": "string"},
                "contextual_sense": {"type": "string"},
            },
        },
    ),
    ToolSpec(
        name="workflow.advance.v1",
        version="1.0.0",
        kind=ToolKind.COMMAND,
        risk_level=ToolRiskLevel.HIGH,
        allowed_actor_types=frozenset({ToolActorType.ORCHESTRATOR, ToolActorType.SYSTEM}),
        expected_version_scope=ExpectedVersionScope.RUN,
        requires_idempotency_key=True,
        requires_call_accounting=True,
        requires_audit=True,
        audit_strategy=ToolAuditStrategy.EXECUTOR,
        timeout_seconds=20,
        max_calls_per_run=8,
        fallback_policy="reject",
        input_schema={"type": "object", "required": ["expected_version"]},
        output_schema={"type": "object", "required": ["workflow_run_id", "version"]},
    ),
    ToolSpec(
        name="obsidian.read_learning_context.v1",
        version="1.0.0",
        kind=ToolKind.QUERY,
        risk_level=ToolRiskLevel.MODERATE,
        allowed_actor_types=frozenset({ToolActorType.ORCHESTRATOR, ToolActorType.SYSTEM}),
        required_permission_scopes=frozenset({"obsidian:read"}),
        requires_call_accounting=True,
        audit_strategy=ToolAuditStrategy.DOMAIN,
        timeout_seconds=10,
        max_calls_per_run=12,
        fallback_policy="reject",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
        },
        output_schema={"type": "object", "required": ["entries"]},
    ),
    ToolSpec(
        name="obsidian.write_learning_note.v1",
        version="1.0.0",
        kind=ToolKind.COMMAND,
        risk_level=ToolRiskLevel.HIGH,
        allowed_actor_types=frozenset({ToolActorType.ORCHESTRATOR, ToolActorType.SYSTEM}),
        required_permission_scopes=frozenset({"obsidian:write"}),
        requires_idempotency_key=True,
        requires_call_accounting=True,
        audit_strategy=ToolAuditStrategy.DOMAIN,
        timeout_seconds=30,
        max_calls_per_run=8,
        fallback_policy="queue_for_plugin_sync",
        input_schema={"type": "object", "required": ["kind", "title", "content"]},
        output_schema={"type": "object", "required": ["asset_id", "sync_status"]},
    ),
)


class ToolRegistry:
    def __init__(self, specs: tuple[ToolSpec, ...]) -> None:
        names = [spec.name for spec in specs]
        if len(names) != len(set(names)):
            raise ValueError("duplicate_tool_name")
        self._specs = {spec.name: spec for spec in specs}
        self._disabled: set[str] = set()

    def get(self, name: str) -> ToolSpec:
        return self._specs[name]

    def list(self) -> tuple[ToolSpec, ...]:
        return tuple(sorted(self._specs.values(), key=lambda spec: spec.name))

    def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self._specs:
            raise KeyError(name)
        if enabled:
            self._disabled.discard(name)
        else:
            self._disabled.add(name)

    def is_enabled(self, name: str) -> bool:
        return name in self._specs and name not in self._disabled

    def allowed_for(
        self,
        *,
        actor_type: ToolActorType,
        run_stage: str | None,
        task_type: str | None,
        permission_scopes: frozenset[str],
    ) -> tuple[ToolSpec, ...]:
        return tuple(
            spec
            for spec in self._specs.values()
            if spec.name not in self._disabled
            and actor_type in spec.allowed_actor_types
            and (not spec.allowed_run_stages or run_stage in spec.allowed_run_stages)
            and (not spec.allowed_task_types or task_type in spec.allowed_task_types)
            and spec.required_permission_scopes.issubset(permission_scopes)
        )


runtime_registry = ToolRegistry(_RUNTIME_SPECS)
