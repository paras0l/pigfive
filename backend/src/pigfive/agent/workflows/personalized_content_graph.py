"""Durable personalized-content graph with component review and targeted repair."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Hashable
from typing import Any, Literal, NotRequired, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from pigfive.agent.runtime.langgraph_runtime import (
    GRAPH_VERSION,
    require_graph_version,
)
from pigfive.agent.workflows.personalized_question_repair import QuestionRepairUnavailable
from pigfive.materials.content_quality import (
    ContentArtifact,
    GrammarAnalysisArtifact,
    LearningObjectiveBundle,
    QualityIssueCode,
    QualityReport,
    QualityResult,
    ReadingQuestionArtifact,
    stable_content_hash,
)

type MaybeAwaitable[T] = T | Awaitable[T]


class RepairInstruction(TypedDict):
    attempt: int
    scope: str
    issue_code: str
    reviewer_verdict: str
    summary: str
    required_fixes: list[str]
    source_report_id: str
    question_findings: NotRequired[list[str]]
    invalid_candidate_fields: NotRequired[list[dict[str, str]]]
    grammar_fixes: NotRequired[list[str]]
    article_content_hash: NotRequired[str]


ArticleGenerator = Callable[..., MaybeAwaitable[dict[str, Any]]]
QuestionGenerator = Callable[
    ...,
    MaybeAwaitable[ReadingQuestionArtifact | tuple[ReadingQuestionArtifact, ...]],
]
QualityValidator = Callable[
    [LearningObjectiveBundle, dict[str, Any], tuple[ReadingQuestionArtifact, ...]],
    MaybeAwaitable[tuple[QualityReport, ...]],
]
LanguageGenerator = Callable[
    ...,
    MaybeAwaitable[tuple[GrammarAnalysisArtifact, ...]],
]
PackageQualityValidator = Callable[
    ["PersonalizedContentState"],
    MaybeAwaitable[tuple[QualityReport, ...] | dict[str, Any]],
]
ReviewDecider = Callable[
    ["PersonalizedContentState", tuple[QualityReport, ...]],
    MaybeAwaitable[dict[str, Any]],
]
ContentPublisher = Callable[["PersonalizedContentState", str], MaybeAwaitable[str]]
FaultInjector = Callable[[str, str], None]
StepPhase = Literal["started", "finished", "reused"]
StepObserver = Callable[[str, StepPhase, str | None], Awaitable[None]]

PERSONALIZED_CONTENT_STEPS = ("article", "question", "language", "quality")


class PersonalizedContentState(TypedDict, total=False):
    objective_bundle: dict[str, Any]
    article: dict[str, Any]
    questions: list[dict[str, Any]]
    grammar_annotations: list[dict[str, Any]]
    question_revision: int
    repaired_question_indices: list[int]
    invalid_candidate_fields: list[dict[str, str]]
    grammar_revision: int
    quality_reports: list[dict[str, Any]]
    review_decision: dict[str, Any]
    repair_attempts: int
    repair_instruction: RepairInstruction
    repair_history: list[RepairInstruction]
    review_evidence: dict[str, Any]
    workflow_status: str
    published_content_id: str
    graph_version: str


def personalized_publish_key(state: PersonalizedContentState) -> str:
    objective_id = state["objective_bundle"]["objective_bundle_id"]
    content_hash = stable_content_hash(
        {
            "article": state["article"],
            "questions": state["questions"],
            "grammar_annotations": state.get("grammar_annotations", []),
            "quality_reports": state["quality_reports"],
        }
    )
    return f"publish:{objective_id}:{content_hash}"


def published_checkpoint_update(material_id: str, graph_version: str) -> PersonalizedContentState:
    return {
        "published_content_id": material_id,
        "workflow_status": "completed",
        "graph_version": graph_version,
    }


class _ContentNode(Protocol):
    async def __call__(self, state: PersonalizedContentState) -> dict[str, Any]: ...


def build_personalized_content_graph(
    *,
    article_generator: ArticleGenerator,
    question_generator: QuestionGenerator,
    quality_validator: QualityValidator,
    publisher: ContentPublisher,
    checkpointer: Any,
    language_generator: LanguageGenerator | None = None,
    package_quality_validator: PackageQualityValidator | None = None,
    review_decider: ReviewDecider | None = None,
    fault_injector: FaultInjector | None = None,
    observe_step: StepObserver | None = None,
    graph_version: str = GRAPH_VERSION,
    compatible_graph_versions: frozenset[str] = frozenset(),
) -> Any:
    """Compile the personalized-content workflow against a supplied checkpointer."""

    def fault(node: str, phase: str) -> None:
        if fault_injector is not None:
            fault_injector(node, phase)

    def validate_version(state: PersonalizedContentState) -> None:
        require_graph_version(
            state,
            graph_version=graph_version,
            compatible_graph_versions=compatible_graph_versions,
        )

    available_repair_scopes = {
        "article",
        "question_bank",
        *({"grammar_annotations"} if language_generator is not None else set()),
    }

    async def article_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("article", "before")
        objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
        repair_attempt = int(state.get("repair_attempts", 0))
        key = f"article:{objective.objective_bundle_id}:{objective.version}:r{repair_attempt}"
        instruction = _repair_for_scope(state, "article")
        article = await _invoke_generator(
            article_generator,
            objective,
            key,
            repair_instruction=instruction,
            previous_article=(
                state.get("article")
                if instruction and instruction.get("article_content_hash")
                else None
            ),
        )
        ContentArtifact.model_validate(article["artifact"])
        fault("article", "after")
        return {
            "article": article,
            "workflow_status": "article_generated",
            "graph_version": graph_version,
        }

    async def question_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("question", "before")
        if "question_revision" in state and _article_unchanged_after_repair(state):
            fault("question", "after")
            return {}
        objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
        article = dict(state["article"])
        article_id = ContentArtifact.model_validate(article["artifact"]).artifact_id
        repair_attempt = int(state.get("repair_attempts", 0))
        key = f"question:{objective.objective_bundle_id}:{article_id}:r{repair_attempt}"
        instruction = _repair_for_assessment(state)
        if instruction is not None:
            instruction.pop("grammar_fixes", None)
        try:
            generated = await _invoke_generator(
                question_generator,
                objective,
                article,
                key,
                repair_instruction=instruction,
                previous_question_revision=state.get("question_revision"),
            )
        except QuestionRepairUnavailable as exc:
            if instruction is None or instruction["scope"] != "question_bank":
                raise
            fault("question", "after")
            return {
                "workflow_status": "question_repair_unavailable",
                "invalid_candidate_fields": exc.invalid_fields,
            }
        questions = generated if isinstance(generated, tuple) else (generated,)
        if not questions:
            raise ValueError("question_generator_must_return_questions")
        values = [question.model_dump(mode="json") for question in questions]
        previous = state.get("questions", [])
        repaired_indices = (
            [
                index
                for index, value in enumerate(values)
                if index >= len(previous) or value != previous[index]
            ]
            if instruction is not None and instruction["scope"] == "question_bank"
            else []
        )
        fault("question", "after")
        return {
            "questions": values,
            "question_revision": repair_attempt,
            "repaired_question_indices": repaired_indices,
            "invalid_candidate_fields": [],
            "workflow_status": "question_generated",
            "graph_version": graph_version,
        }

    async def language_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("language", "before")
        if "grammar_revision" in state and _article_unchanged_after_repair(state):
            fault("language", "after")
            return {}
        instruction = _repair_for_assessment(state)
        if instruction is not None and instruction["scope"] == "question_bank":
            grammar_fixes = instruction.pop("grammar_fixes", [])
            if state.get("workflow_status") == "question_repair_unavailable" or (
                "grammar_revision" in state and not grammar_fixes
            ):
                fault("language", "after")
                return {}
            if grammar_fixes:
                instruction["scope"] = "grammar_annotations"
                instruction["issue_code"] = QualityIssueCode.GRAMMAR_PARSE_LOW_CONFIDENCE.value
                instruction["required_fixes"] = grammar_fixes
        objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
        article = dict(state["article"])
        article_id = ContentArtifact.model_validate(article["artifact"]).artifact_id
        repair_attempt = int(state.get("repair_attempts", 0))
        key = f"language:{objective.objective_bundle_id}:{article_id}:r{repair_attempt}"
        assert language_generator is not None
        annotations = await _invoke_generator(
            language_generator,
            objective,
            article,
            key,
            repair_instruction=instruction,
        )
        fault("language", "after")
        return {
            "grammar_annotations": [
                annotation.model_dump(mode="json") for annotation in annotations
            ],
            "grammar_revision": repair_attempt,
            "workflow_status": "language_generated",
            "graph_version": graph_version,
        }

    async def quality_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("quality", "before")
        if state.get("workflow_status") == "question_repair_unavailable":
            fault("quality", "after")
            return {}
        objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
        questions = tuple(
            ReadingQuestionArtifact.model_validate(item) for item in state["questions"]
        )
        if package_quality_validator is None:
            reports = await _resolve(
                quality_validator(objective, dict(state["article"]), questions)
            )
            review_evidence = None
        else:
            validation = await _resolve(package_quality_validator(state))
            if isinstance(validation, dict):
                raw_reports = validation.get("reports")
                reports = _parse_quality_reports(raw_reports)
                raw_evidence = validation.get("review_evidence")
                review_evidence = dict(raw_evidence) if isinstance(raw_evidence, dict) else None
            else:
                reports = _parse_quality_reports(validation)
                review_evidence = None
        if not reports:
            raise ValueError("quality_validator_must_return_reports")
        fault("quality", "after")
        update: dict[str, Any] = {
            "quality_reports": [report.model_dump(mode="json") for report in reports],
            "workflow_status": "quality_evaluated",
            "graph_version": graph_version,
        }
        if review_evidence is not None:
            update["review_evidence"] = review_evidence
        return update

    def quality_route(state: PersonalizedContentState) -> str:
        reports = tuple(QualityReport.model_validate(item) for item in state["quality_reports"])
        return (
            "publish"
            if all(report.result is QualityResult.PASS for report in reports)
            else "review"
        )

    async def review_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("review", "before")
        reports = tuple(QualityReport.model_validate(item) for item in state["quality_reports"])
        decision = (
            await _resolve(review_decider(state, reports))
            if review_decider is not None
            else interrupt(
                {
                    "kind": "personalized_content_quality_review",
                    "objective_bundle_id": state["objective_bundle"]["objective_bundle_id"],
                    "quality_reports": [report.model_dump(mode="json") for report in reports],
                    "allowed_actions": ["approve", "reject", "revise"],
                    "allowed_repair_scopes": sorted(available_repair_scopes),
                    "repair_attempts": int(state.get("repair_attempts", 0)),
                }
            )
        )
        if not isinstance(decision, dict):
            raise ValueError("review_resume_payload_must_be_object")
        action = decision.get("action")
        reviewer_id = decision.get("reviewer_id")
        repair_scope = decision.get("repair_scope")
        repair_attempts = int(state.get("repair_attempts", 0))
        if (
            action == "reject"
            and decision.get("repairable") is True
            and repair_scope in available_repair_scopes
            and repair_attempts < 2
        ):
            action = "revise"
            decision = {**decision, "action": action}
        if (
            action not in {"approve", "reject", "revise"}
            or not isinstance(reviewer_id, str)
            or (action == "revise" and repair_scope not in available_repair_scopes)
        ):
            raise ValueError("review_resume_payload_invalid")
        instruction: RepairInstruction | None = None
        if action == "revise":
            repair_attempts += 1
            if repair_attempts > 2:
                action = "reject"
                decision = {
                    **decision,
                    "action": "reject",
                    "reason": "personalized_content_repair_budget_exhausted",
                }
            else:
                instruction = _build_repair_instruction(
                    decision=decision,
                    reports=reports,
                    attempt=repair_attempts,
                    scope=str(repair_scope),
                )
                if repair_scope == "article" and (article := state.get("article")):
                    instruction["article_content_hash"] = article["artifact"]["content_hash"]
                if (
                    repair_scope == "question_bank"
                    and state.get("workflow_status") == "question_repair_unavailable"
                    and (invalid_fields := state.get("invalid_candidate_fields"))
                ):
                    instruction["invalid_candidate_fields"] = invalid_fields
        fault("review", "after")
        update: dict[str, Any] = {
            "review_decision": dict(decision),
            "repair_attempts": repair_attempts,
            "workflow_status": (
                "review_approved"
                if action == "approve"
                else "repair_requested"
                if action == "revise"
                else "rejected"
            ),
            "graph_version": graph_version,
        }
        if instruction is not None:
            update["repair_instruction"] = instruction
            update["repair_history"] = [
                *list(state.get("repair_history", [])),
                dict(instruction),
            ]
        return update

    def review_route(state: PersonalizedContentState) -> str:
        action = state["review_decision"]["action"]
        if action == "approve":
            return "publish"
        if action == "reject":
            return "end"
        scope = state["review_decision"]["repair_scope"]
        return {
            "article": "article",
            "question_bank": "question",
            "grammar_annotations": "language",
        }[scope]

    async def publish_node(state: PersonalizedContentState) -> dict[str, Any]:
        validate_version(state)
        fault("publish", "before")
        published_id = await _resolve(publisher(state, personalized_publish_key(state)))
        fault("publish", "after")
        return dict(published_checkpoint_update(published_id, graph_version))

    def with_progress(
        name: str,
        node: _ContentNode,
        route: Callable[[PersonalizedContentState], str] | None = None,
    ) -> _ContentNode:
        if observe_step is None:
            return node
        observe = observe_step

        async def run(state: PersonalizedContentState) -> dict[str, Any]:
            await observe(name, "started", None)
            update = await node(state)
            phase: StepPhase = (
                "reused"
                if not update or update.get("workflow_status") == "question_repair_unavailable"
                else "finished"
            )
            next_step = route(cast(PersonalizedContentState, state | update)) if route else None
            await observe(name, phase, next_step)
            return update

        return run

    graph = StateGraph(PersonalizedContentState)
    nodes = {
        "article": article_node,
        "question": question_node,
        "language": language_node,
        "quality": quality_node,
    }
    sequence = (
        step
        for step in PERSONALIZED_CONTENT_STEPS
        if step != "language" or language_generator is not None
    )
    previous = START
    for step in sequence:
        graph.add_node(
            step, with_progress(step, nodes[step], quality_route if step == "quality" else None)
        )
        graph.add_edge(previous, step)
        previous = step
    graph.add_node("review", with_progress("review", review_node, review_route))
    graph.add_node("publish", with_progress("publish", publish_node))
    graph.add_conditional_edges(
        "quality",
        quality_route,
        {"publish": "publish", "review": "review"},
    )
    review_routes: dict[Hashable, str] = {
        "publish": "publish",
        "end": END,
        "article": "article",
        "question": "question",
    }
    if language_generator is not None:
        review_routes["language"] = "language"
    graph.add_conditional_edges(
        "review",
        review_route,
        review_routes,
    )
    graph.add_edge("publish", END)
    return graph.compile(
        checkpointer=checkpointer,
        name=f"personalized-content-{graph_version}",
    )


async def _resolve[T](value: MaybeAwaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value


def _parse_quality_reports(value: object) -> tuple[QualityReport, ...]:
    if not isinstance(value, list | tuple):
        raise ValueError("package_quality_validator_reports_invalid")
    return tuple(QualityReport.model_validate(item) for item in value)


async def _invoke_generator[T](
    generator: Callable[..., MaybeAwaitable[T]],
    *args: Any,
    repair_instruction: RepairInstruction | None,
    **optional_kwargs: Any,
) -> T:
    """Pass repair control data to upgraded generators while preserving old checkpoints/tests."""

    signature = inspect.signature(generator)
    accepts_kwargs = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    )
    kwargs = {"repair_instruction": repair_instruction, **optional_kwargs}
    return await _resolve(
        generator(
            *args,
            **{
                name: value
                for name, value in kwargs.items()
                if accepts_kwargs or name in signature.parameters
            },
        )
    )


def _repair_for_scope(
    state: PersonalizedContentState,
    scope: str,
) -> RepairInstruction | None:
    instruction = state.get("repair_instruction")
    if not isinstance(instruction, dict) or instruction.get("scope") != scope:
        return None
    repair = RepairInstruction(
        attempt=int(instruction.get("attempt", state.get("repair_attempts", 0))),
        scope=scope,
        issue_code=str(instruction.get("issue_code", "SEMANTIC_REVIEW_NOT_RUN")),
        reviewer_verdict=str(instruction.get("reviewer_verdict", "revise")),
        summary=str(instruction.get("summary", ""))[:800],
        required_fixes=_repair_feedback(instruction.get("required_fixes")),
        source_report_id=str(instruction.get("source_report_id", "")),
    )
    if grammar_fixes := _repair_feedback(instruction.get("grammar_fixes")):
        repair["grammar_fixes"] = grammar_fixes
    if question_findings := _repair_feedback(instruction.get("question_findings")):
        repair["question_findings"] = question_findings
    if invalid_fields := instruction.get("invalid_candidate_fields"):
        repair["invalid_candidate_fields"] = invalid_fields
    if isinstance(article_hash := instruction.get("article_content_hash"), str):
        repair["article_content_hash"] = article_hash
    return repair


def _article_unchanged_after_repair(state: PersonalizedContentState) -> bool:
    instruction = state.get("repair_instruction")
    if instruction is None or instruction.get("scope") != "article":
        return False
    previous_hash = instruction.get("article_content_hash")
    content_hash: object = state["article"]["artifact"]["content_hash"]
    return previous_hash is not None and previous_hash == content_hash


def _repair_feedback(raw_fixes: object) -> list[str]:
    return [str(item)[:600] for item in raw_fixes[:6]] if isinstance(raw_fixes, list) else []


def _repair_for_assessment(
    state: PersonalizedContentState,
) -> RepairInstruction | None:
    """Load the assessment repair instruction for the current revision."""

    instruction = state.get("repair_instruction")
    if not isinstance(instruction, dict) or instruction.get("scope") not in {
        "question_bank",
        "grammar_annotations",
    }:
        return None
    return _repair_for_scope(state, str(instruction["scope"]))


def _build_repair_instruction(
    *,
    decision: dict[str, Any],
    reports: tuple[QualityReport, ...],
    attempt: int,
    scope: str,
) -> RepairInstruction:
    report = next(
        (item for item in reports if scope in item.repair_scope),
        reports[0],
    )
    required_fixes = _repair_feedback(decision.get("required_fixes"))
    summary = str(decision.get("reason", ""))[:800]
    if not required_fixes and summary:
        required_fixes = [summary[:600]]
    repair = RepairInstruction(
        attempt=attempt,
        scope=scope,
        issue_code=str(
            decision.get("issue_code")
            or (
                report.issue_code.value
                if report.issue_code is not None
                else "SEMANTIC_REVIEW_NOT_RUN"
            )
        ),
        reviewer_verdict=str(decision.get("reviewer_verdict") or decision.get("action")),
        summary=summary,
        required_fixes=required_fixes,
        source_report_id=str(decision.get("source_report_id") or report.report_id),
    )
    if scope == "question_bank":
        if grammar_fixes := _repair_feedback(decision.get("grammar_fixes")):
            repair["grammar_fixes"] = grammar_fixes
        if question_findings := _repair_feedback(decision.get("question_findings")):
            repair["question_findings"] = question_findings
    return repair
