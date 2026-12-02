# ruff: noqa: RUF001
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

import httpx2
from pydantic import BaseModel, Field

from pigfive.agent.agents.structured_output import load_model_json, ollama_grammar_schema
from pigfive.agent.runtime.observability import observe
from pigfive.agent.runtime.provider_admission import NoopProviderAdmission, ProviderAdmissionPort
from pigfive.agent.runtime.provider_usage import ProviderAttempt, measure_provider_attempt
from pigfive.agent.runtime.usage_context import check_model_input_in_worker_thread
from pigfive.agent.skills.prompts import DEFAULT_PROMPT_REGISTRY
from pigfive.materials.content_quality import ReadingQuestionType

ProviderName = Literal["ollama", "deepseek", "longcat"]
ContentType = Literal["calibration_reading", "matched_reading"]
CONTENT_REVIEW_PROMPT_VERSION = "prompt_content_judge_v11"
_COMPACT_REPORT_STYLE = (
    "summary 用一句话概括结论。每条 issue 用一句 explanation 指明证据，"
    "再用一句 required_fix 给出可执行的修法。只列实际缺陷，"
    "limitations 只说明一条最相关的审核边界，避免在多个字段重复同一句判断。"
)


class ContentQualityScores(BaseModel):
    factual_coherence: int = Field(ge=1, le=5)
    answerability: int = Field(ge=1, le=5)
    evidence_grounding: int = Field(ge=1, le=5)
    difficulty_alignment: int = Field(ge=1, le=5)
    question_diversity: int = Field(ge=1, le=5)
    hint_progression: int = Field(ge=1, le=5)
    language_quality: int = Field(ge=1, le=5)


class ContentReviewIssue(BaseModel):
    severity: Literal["critical", "high", "medium", "low"]
    field_path: str = Field(min_length=1, max_length=200)
    explanation: str = Field(min_length=8, max_length=600)
    required_fix: str = Field(min_length=8, max_length=600)


class ReadingQuestionOperation(BaseModel):
    question_index: int = Field(ge=0, le=4)
    operation: ReadingQuestionType
    reason: str = Field(min_length=8, max_length=300)


class ContentReviewResult(BaseModel):
    verdict: Literal["approve", "revise", "reject"]
    scores: ContentQualityScores
    issues: list[ContentReviewIssue] = Field(default_factory=list, max_length=8)
    summary: str = Field(min_length=20, max_length=800)
    limitations: list[str] = Field(min_length=1, max_length=6)
    question_operations: list[ReadingQuestionOperation] | None = Field(
        default=None, max_length=5, exclude_if=lambda value: value is None
    )

    def passes_release_gate(self, minimum_score: int = 4) -> bool:
        scores = self.scores.model_dump().values()
        blocking_issue = any(item.severity in {"critical", "high"} for item in self.issues)
        return (
            self.verdict == "approve"
            and not blocking_issue
            and all(int(value) >= minimum_score for value in scores)
        )

    def revision_feedback(self) -> tuple[str, ...]:
        feedback = [
            f"{item.field_path}: {item.required_fix}"
            for item in self.issues
            if item.severity in {"critical", "high", "medium"}
        ]
        if not feedback:
            feedback.append(self.summary)
        return tuple(feedback[:6])


@dataclass(frozen=True, slots=True)
class ContentReviewRequest:
    content_type: ContentType
    source_item: dict[str, Any]
    candidate_item: dict[str, Any]


class ContentReviewerAdapter(Protocol):
    name: str
    is_remote: bool
    estimated_cost_usd: Decimal

    def review(self, request: ContentReviewRequest) -> ContentReviewResult: ...


class RemoteContentReviewerAdapter:
    is_remote = True
    prompt_version = CONTENT_REVIEW_PROMPT_VERSION

    def __init__(
        self,
        *,
        provider: ProviderName,
        base_url: str,
        model: str,
        api_key: str | None,
        estimated_cost_usd: Decimal,
        max_tokens: int,
        timeout_seconds: float,
        transport: httpx2.BaseTransport | None = None,
        provider_admission: ProviderAdmissionPort | None = None,
        ollama_context_tokens: int | None = None,
        compact_report: bool = False,
    ) -> None:
        self.name: str = provider
        self.estimated_cost_usd = estimated_cost_usd
        self._provider = provider
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._max_tokens = max_tokens
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._provider_admission = provider_admission or NoopProviderAdmission()
        self._ollama_context_tokens = ollama_context_tokens
        self._compact_report = compact_report

    def review(self, request: ContentReviewRequest) -> ContentReviewResult:
        self._provider_admission.admit(provider=self._provider, model=self._model)
        schema = ContentReviewResult.model_json_schema()
        question_bank = (
            request.candidate_item.get("question_bank")
            if request.content_type == "matched_reading"
            else None
        )
        if question_bank:
            operations = schema["properties"]["question_operations"]["anyOf"][0]
            count = len(question_bank)
            schema["properties"]["question_operations"] = {
                **operations,
                "minItems": count,
                "maxItems": count,
            }
            schema["required"].append("question_operations")
            scores = schema["$defs"]["ContentQualityScores"]
            scores["properties"].pop("question_diversity")
            scores["required"].remove("question_diversity")
        else:
            schema["properties"].pop("question_operations")
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": self._system_prompt(schema)},
                {"role": "user", "content": self._user_prompt(request)},
            ],
            "stream": False,
            "temperature": 0.1,
            "max_tokens": self._max_tokens,
        }
        if self._provider == "ollama":
            payload["format"] = ollama_grammar_schema(schema)
            payload["think"] = False
            payload["options"] = {"temperature": 0.1, "num_predict": self._max_tokens}
            if self._ollama_context_tokens is not None:
                payload["options"]["num_ctx"] = self._ollama_context_tokens
        elif self._provider == "longcat":
            payload["thinking"] = {"type": "disabled"}
        elif self._provider == "deepseek":
            payload["thinking"] = {"type": "disabled"}
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if self._provider != "ollama" and not self._api_key:
            raise RuntimeError(f"{self._provider}_api_key_not_configured")
        with observe(
            "content.reviewer",
            as_type="generation",
            input=payload.get("messages"),
            metadata={
                "provider": self._provider,
                "agent_role": "review_agent",
                "compact_report": self._compact_report,
            },
            model=self._model,
            model_parameters={
                "temperature": payload.get("temperature"),
                "max_tokens": payload.get("max_tokens"),
            },
        ) as observation:
            with httpx2.Client(
                base_url=self._base_url,
                timeout=self._timeout_seconds,
                headers=headers,
                transport=self._transport,
            ) as client:
                check_model_input_in_worker_thread()
                attempt = ProviderAttempt(
                    self._provider, self._model, "personalized_content_review"
                )
                with measure_provider_attempt(attempt):
                    response = client.post(self._path(), json=payload)
                    try:
                        response.raise_for_status()
                    except httpx2.HTTPStatusError:
                        reason = (
                            "provider_rate_limited"
                            if response.status_code == 429
                            else "provider_server_error"
                            if response.status_code >= 500
                            else "provider_request_rejected"
                        )
                        self._provider_admission.record_failure(
                            provider=self._provider,
                            model=self._model,
                            reason_code=reason,
                        )
                        raise
                    response_payload = response.json()
                    attempt.read_response(response_payload)
                    content = self._final_content(response_payload)
                    result = _parse_review_result(content, question_bank=question_bank)
            if observation is not None:
                observation.update(output=content)
        return result

    def _system_prompt(self, schema: dict[str, Any]) -> str:
        return DEFAULT_PROMPT_REGISTRY.render(
            "content_reviewer.system",
            {
                "report_style": _COMPACT_REPORT_STYLE if self._compact_report else "",
                "output_schema": json.dumps(schema, ensure_ascii=False, separators=(",", ":")),
            },
        ).text

    @staticmethod
    def _user_prompt(request: ContentReviewRequest) -> str:
        source_reference = {
            "title": request.source_item.get("title"),
            "difficulty": request.source_item.get("difficulty"),
            "target_argument_move": request.source_item.get("target_argument_move"),
            "generation_boundary": request.source_item.get("generation_boundary")
            or (
                "The candidate must be an original replacement, not a rewrite of the "
                "source topic or facts. Originality was checked before this review."
            ),
        }
        if request.content_type == "matched_reading":
            source_reference["reading_question_guidance"] = request.source_item.get(
                "reading_question_guidance"
            )
            source_reference["grammar_targets"] = request.source_item.get("grammar_targets", [])
        candidate = dict(request.candidate_item)
        candidate.pop("review", None)
        return DEFAULT_PROMPT_REGISTRY.render(
            "content_reviewer.user",
            {
                "content_type": request.content_type,
                "source_reference": json.dumps(source_reference, ensure_ascii=False),
                "candidate": json.dumps(candidate, ensure_ascii=False),
            },
        ).text

    def _path(self) -> str:
        if self._provider == "ollama":
            return "/api/chat"
        if self._provider == "longcat":
            return "/v1/chat/completions"
        return "/chat/completions"

    @staticmethod
    def _final_content(payload: object) -> str:
        if not isinstance(payload, dict):
            raise ValueError("model_response_must_be_an_object")
        message = payload.get("message")
        if not isinstance(message, dict):
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ValueError("model_response_choices_missing")
            message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("model_response_content_missing")
        return content


def _parse_review_result(
    content: str, *, question_bank: list[dict[str, Any]] | None = None
) -> ContentReviewResult:
    payload = load_model_json(content)
    if not isinstance(payload, dict):
        raise ValueError("review_response_must_be_an_object")
    summary = payload.get("summary")
    if isinstance(summary, str):
        payload["summary"] = summary[:800]
    limitations = payload.get("limitations")
    if isinstance(limitations, list):
        payload["limitations"] = [str(value)[:600] for value in limitations[:6]]
    issues = payload.get("issues")
    if isinstance(issues, list):
        normalized_issues: list[object] = []
        for raw_issue in issues[:8]:
            if not isinstance(raw_issue, dict):
                normalized_issues.append(raw_issue)
                continue
            issue = dict(raw_issue)
            for field, maximum in (
                ("field_path", 200),
                ("explanation", 600),
                ("required_fix", 600),
            ):
                value = issue.get(field)
                if isinstance(value, str):
                    issue[field] = value[:maximum]
            normalized_issues.append(issue)
        payload["issues"] = normalized_issues
    if question_bank and isinstance(payload.get("scores"), dict):
        payload["scores"]["question_diversity"] = 4
    result = ContentReviewResult.model_validate(payload)
    return _score_question_diversity(result, question_bank) if question_bank else result


def _score_question_diversity(
    result: ContentReviewResult, question_bank: list[dict[str, Any]]
) -> ContentReviewResult:
    operations = sorted(result.question_operations or [], key=lambda item: item.question_index)
    if [operation.question_index for operation in operations] != list(range(len(question_bank))):
        raise ValueError("content_review_question_operations_incomplete")
    operation_evidence_pairs = {
        (operation.operation, question["evidence_quote"])
        for question, operation in zip(question_bank, operations, strict=True)
    }
    distinct_operations = {item.operation for item in operations}
    false_inferences = [
        item
        for question, item in zip(question_bank, operations, strict=True)
        if question["question_type"] in {"inference", "evidence_reasoning"}
        and item.operation not in {"inference", "evidence_reasoning"}
    ]
    if false_inferences:
        reasons = " ".join(
            f"Question {item.question_index + 1}: {item.reason}" for item in false_inferences
        )
        finding = f"Some questions marked as reasoning can be answered without reasoning. {reasons}"
    elif len(distinct_operations) < 2:
        finding = "All questions ask the reader to perform the same operation."
    elif len(operation_evidence_pairs) != len(operations):
        finding = "Multiple questions repeat the same operation using the same evidence."
    else:
        score = 5 if len(distinct_operations) == len(operations) else 4
        return result.model_copy(
            update={"scores": result.scores.model_copy(update={"question_diversity": score})}
        )
    issue = ContentReviewIssue(
        severity="medium",
        field_path="question_diversity",
        explanation=finding[:600],
        required_fix="Replace repeated operations with distinct work supported by the passage.",
    )
    return result.model_copy(
        update={
            "verdict": "revise" if result.verdict == "approve" else result.verdict,
            "scores": result.scores.model_copy(update={"question_diversity": 3}),
            "issues": [*result.issues[:7], issue],
            "summary": finding[:800] if result.verdict == "approve" else result.summary,
        }
    )
