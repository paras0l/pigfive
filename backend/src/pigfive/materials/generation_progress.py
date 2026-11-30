"""Learner-facing progress from the durable material workflow events."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.workflows.personalized_content_graph import PERSONALIZED_CONTENT_STEPS
from pigfive.materials.generation_failures import (
    MaterialGenerationIssue,
    current_material_issue_event,
    current_material_issue_event_filter,
    material_generation_issue,
)
from pigfive.materials.personalized_operations import MATERIAL_GENERATION_STEP_EVENT
from pigfive.persistence import tables

StepState = Literal[
    "waiting",
    "blocked",
    "running",
    "revising",
    "completed",
    "reused",
    "retrying",
    "review",
    "failed",
    "rejected",
    "interrupted",
    "skipped",
    "unknown",
]


class MaterialProgressStep(BaseModel):
    id: str
    label: str
    state: StepState
    detail: str
    updated_at: datetime | None = None


class MaterialGenerationProgress(BaseModel):
    status: str
    steps: list[MaterialProgressStep]
    generation_issue: MaterialGenerationIssue | None = None


_STEP_COPY = {
    "queue": ("进入队列", "正在等待后台领取任务。", "后台已领取本次任务。"),
    "prepare": (
        "准备学习目标",
        "正在核对可用笔记并准备本次练习目标。",
        "已确认练习目标和可用来源。",
    ),
    "article": ("生成阅读正文", "正在根据学习目标撰写英文正文。", "正文已准备好。"),
    "question": ("生成阅读题", "正在准备阅读理解题和答案依据。", "已准备好阅读题和答案依据。"),
    "language": ("准备语法标注", "正在准备文中的语法标注和练习。", "已准备好语法标注和练习。"),
    "quality": ("校验材料", "正在检查正文、题目和语法标注。", "已检查正文和练习是否匹配。"),
    "review": ("质量复核", "正在处理审核结果及需要修订的内容。", "已处理本轮审核结论。"),
    "publish": ("保存训练材料", "正在保存通过审核的材料。", "材料已保存到训练队列。"),
    "workflow": ("处理材料", "后台正在处理这份材料。", "材料已处理完毕。"),
}
_READY_STATUSES = {"ready", "in_progress", "completed"}
_EXECUTING_STATUSES = {"generating", "validating", "awaiting_review"}
_REPAIR_ENTRIES = PERSONALIZED_CONTENT_STEPS[:-1]


async def load_material_generation_progress(
    connection: AsyncConnection, *, learner_id: str, material_id: str
) -> MaterialGenerationProgress | None:
    material = tables.personalized_training_materials
    event = tables.personalized_material_events
    event_thread = event.c.detail["graph_thread_id"].astext
    # Read the job and its current thread together so a retry cannot mix two runs.
    # Older terminal events can be identified by the timestamp written with the job status.
    records = (
        (
            await connection.execute(
                sa.select(
                    material.c.status,
                    material.c.source_kind,
                    material.c.runtime_kind,
                    material.c.claimed_by,
                    material.c.lease_expires_at,
                    material.c.updated_at,
                    material.c.graph_thread_id,
                    material.c.generation_error_code,
                    material.c.next_generation_attempt_at,
                    event.c.event_id,
                    event.c.event_type,
                    event.c.stage,
                    event.c.detail,
                    event.c.occurred_at,
                )
                .select_from(
                    material.outerjoin(
                        event,
                        sa.and_(
                            event.c.material_id == material.c.material_id,
                            sa.or_(
                                sa.and_(
                                    event.c.event_type == MATERIAL_GENERATION_STEP_EVENT,
                                    event_thread == material.c.graph_thread_id,
                                ),
                                current_material_issue_event_filter(),
                            ),
                        ),
                    )
                )
                .where(material.c.learner_id == learner_id, material.c.material_id == material_id)
                .order_by(event.c.event_id)
            )
        )
        .mappings()
        .all()
    )
    # The selected columns are keyed by their names in the projection.
    return _project_progress(cast(Sequence[Mapping[str, Any]], records)) if records else None


def _invalidate_steps_from(events: dict[str, Mapping[str, Any]], entry: str) -> None:
    for step in (
        *PERSONALIZED_CONTENT_STEPS[PERSONALIZED_CONTENT_STEPS.index(entry) :],
        "review",
        "publish",
    ):
        events.pop(step, None)


def _current_step_events(
    records: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Mapping[str, Any]], str | None, bool]:
    events: dict[str, Mapping[str, Any]] = {}
    repair_entry = None
    review_seen = False
    for record in records:
        if record["event_type"] != MATERIAL_GENERATION_STEP_EVENT:
            continue
        step = record["stage"]
        phase = record["detail"].get("phase")
        if step not in _STEP_COPY or phase not in {"started", "finished", "reused"}:
            continue
        if step == "review":
            review_seen = True
            if phase == "started":
                events.pop("publish", None)
        elif step in PERSONALIZED_CONTENT_STEPS:
            review = events.get("review")
            route = review["detail"].get("next_step") if review is not None else None
            if review is not None and (route is None or route in _REPAIR_ENTRIES):
                # Old workers only recorded the return to an earlier node.
                repair_entry = route or step
                _invalidate_steps_from(events, repair_entry)
            elif phase == "started":
                # A checkpoint replay can begin earlier than the last observed step.
                _invalidate_steps_from(events, step)
        events.pop(step, None)
        events[step] = record

    if "review" in events:
        route = events["review"]["detail"].get("next_step")
        if route in _REPAIR_ENTRIES:
            # Until the return starts, keep the earlier evidence available if the
            # review checkpoint itself has to be replayed on the next claim.
            repair_entry = route
            _invalidate_steps_from(events, repair_entry)
    return events, repair_entry, review_seen


def _project_progress(records: Sequence[Mapping[str, Any]]) -> MaterialGenerationProgress:
    material = records[0]
    status = str(material["status"])
    events, repair_entry, review_seen = _current_step_events(records)
    latest_step_event = next(reversed(events.values()), None)
    lease_expires_at = material.get("lease_expires_at")
    claim = material["claimed_by"]
    live_claim = (
        claim
        if status in _EXECUTING_STATUSES
        and lease_expires_at
        and lease_expires_at > datetime.now(UTC)
        else None
    )
    quality_route = events["quality"]["detail"].get("next_step") if "quality" in events else None
    review_event = events.get("review")
    review_bypassed = review_event is None and (quality_route == "publish" or "publish" in events)
    review_waiting = (
        status == "awaiting_review"
        and not review_bypassed
        and (
            not review_seen
            or (
                review_event is not None
                and review_event["detail"]["phase"] == "started"
                and (claim is None or review_event["detail"].get("claim") != claim)
            )
        )
    )
    issue_event = current_material_issue_event(material, records)
    issue = material_generation_issue(material, issue_event)
    affected_step = issue_event["detail"].get("failed_node") if issue_event is not None else None
    if status == "rejected":
        affected_step = "review"
    elif issue is not None and issue.code in {"generation_lease_expired", "note_sources_updated"}:
        affected_step = "queue"
    elif affected_step in ("prepare_context", "prepare_objective", "checkpoint"):
        affected_step = "prepare"

    steps = ["queue"]
    if material["runtime_kind"] == "langgraph":
        steps.extend(("prepare", *PERSONALIZED_CONTENT_STEPS))
        if (
            review_seen
            or quality_route == "review"
            or affected_step == "review"
            or status in {"awaiting_review", "rejected"}
        ):
            steps.append("review")
        steps.append("publish")
    else:
        steps.append("workflow")
    if issue is not None and affected_step not in steps:
        if "workflow" not in steps:
            steps.append("workflow")
        affected_step = "workflow"
    if status == "generation_failed" and not events:
        steps = [step for step in steps if step in ("queue", affected_step)]

    result: list[MaterialProgressStep] = []
    for step in steps:
        event = events.get(step)
        phase = event["detail"]["phase"] if event is not None else None
        updated_at = event["occurred_at"] if event is not None else None
        label, running_detail, completed_detail = _STEP_COPY[step]
        if step == "article" and material["source_kind"] == "imported":
            label, running_detail = "整理导入原文", "正在把导入的文章整理成阅读材料。"

        state: StepState
        if issue is not None and step == affected_step:
            state = (
                "retrying"
                if issue.retry_at is not None
                else "rejected"
                if status == "rejected"
                else "failed"
            )
            detail = issue.message
            updated_at = material["updated_at"]
        elif step == "queue":
            state, detail = (
                ("waiting", running_detail)
                if status == "requested"
                else ("completed", completed_detail)
            )
        elif step == "review" and review_bypassed:
            state, detail = "skipped", "本轮校验已通过。流程由校验直接转到保存。"
        elif step in {"review", "workflow"} and review_waiting:
            state, detail = "review", "材料正在等待质量复核。"
        elif phase == "reused":
            state = "reused"
            detail = (
                "本轮复核将沿用此前的校验报告。" if step == "quality" else "已沿用此前完成的结果。"
            )
        elif (
            step == "review"
            and phase == "finished"
            and status in _EXECUTING_STATUSES
            and "publish" not in events
            and event is not None
            and event["detail"].get("next_step") is None
        ):
            state, detail = "unknown", "现有记录无法确认本轮复核后的路线。"
        elif (
            status in _READY_STATUSES
            or phase == "finished"
            or (
                (review_waiting or status == "rejected")
                and step in ("prepare", *PERSONALIZED_CONTENT_STEPS)
                and phase is None
            )
        ):
            state, detail = "completed", completed_detail
            # Publishing completes in the same transaction that releases the worker claim.
            if phase == "started":
                updated_at = None
        elif phase == "started" and event is not None:
            if live_claim is None or event["detail"].get("claim") != live_claim:
                state, detail = "interrupted", "这一步已开始。上次领取结束时未记录完成。"
            elif event is latest_step_event:
                if repair_entry is not None and step in _REPAIR_ENTRIES:
                    state, detail = "revising", f"正在按复核结果返修「{label}」。"
                else:
                    state, detail = "running", running_detail
            else:
                state, detail = "unknown", "现有开始记录的执行结果待确认。"
        elif status in {"generation_failed", "rejected"}:
            state, detail = "skipped", "本次生成已结束。这一步未执行。"
        elif step == "workflow" and live_claim is not None and status in _EXECUTING_STATUSES:
            state, detail = "running", running_detail
        elif result and result[-1].state not in {"completed", "reused", "skipped"}:
            state, detail = "blocked", f"等待「{result[-1].label}」完成。"
            if step == "review":
                detail = "本轮复核安排取决于校验结果。"
        elif status in _EXECUTING_STATUSES and (not events or live_claim is None):
            state, detail = "unknown", "暂未收到这一步的执行状态。"
        else:
            state, detail = "waiting", "等待后台开始这一步。"

        result.append(
            MaterialProgressStep(
                id=step, label=label, state=state, detail=detail, updated_at=updated_at
            )
        )
    return MaterialGenerationProgress(status=status, steps=result, generation_issue=issue)
