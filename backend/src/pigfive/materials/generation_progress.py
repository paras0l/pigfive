"""Learner-facing progress from the durable material workflow events."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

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
    "running",
    "completed",
    "retrying",
    "review",
    "failed",
    "rejected",
    "interrupted",
    "skipped",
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
    return _project_progress(records) if records else None


def _project_progress(records: Sequence[Mapping[str, Any]]) -> MaterialGenerationProgress:
    material = records[0]
    status = str(material["status"])
    events = {
        str(record["stage"]): record
        for record in records
        if record["event_type"] == MATERIAL_GENERATION_STEP_EVENT
    }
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
            "review" in events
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

        state: StepState = "waiting"
        prior_step = result[-1] if result else None
        detail = running_detail
        if prior_step is not None:
            detail = (
                "等待后台开始这一步。"
                if prior_step.state == "completed"
                else f"等待「{prior_step.label}」完成。"
            )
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
        elif (
            event is not None
            and phase == "started"
            and event["detail"]["claim"] == material["claimed_by"]
        ):
            state, detail = "running", running_detail
        elif step in {"review", "workflow"} and status == "awaiting_review":
            state, detail = "review", "材料正在等待质量复核。"
        elif (
            status in _READY_STATUSES
            or (step == "queue" and status != "requested")
            or phase in {"finished", "reused"}
            or (
                status in {"awaiting_review", "rejected"}
                and step in ("prepare", *PERSONALIZED_CONTENT_STEPS)
            )
        ):
            state = "completed"
            detail = "已沿用此前完成的结果。" if phase == "reused" else completed_detail
            # Publishing completes in the same transaction that releases the worker claim.
            if phase == "started":
                updated_at = None
        elif status in {"generation_failed", "rejected"}:
            if phase == "started":
                state, detail = "interrupted", "这一步已开始。任务结束时未记录完成。"
            else:
                state, detail = "skipped", "本次生成已结束。这一步未执行。"
        elif status == "requested" and phase == "started":
            detail = "等待后台从保存的进度继续。"
        elif step == "workflow" and status in {"generating", "validating"}:
            state, detail = "running", running_detail
        elif status in {"generating", "validating"} and not events:
            detail = "暂未收到这一步的执行状态。"

        result.append(
            MaterialProgressStep(
                id=step, label=label, state=state, detail=detail, updated_at=updated_at
            )
        )
    return MaterialGenerationProgress(status=status, steps=result, generation_issue=issue)
