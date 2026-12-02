import json
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from jsonschema import Draft202012Validator
from pigfive.agent import (
    AnnotationAnalysisGateway,
    AnnotationAnalysisRequest,
    DeterministicAnnotationAnalysisAdapter,
    GatewayOutcome,
    ModelAdapterResponse,
    ModelBudget,
)
from pigfive.agent.contracts.teaching import CorrectionTone, IntensiveDetailKind
from pigfive.agent.runtime.model_errors import ModelProviderRequestError
from pigfive.agent.skills.runtime import ActiveLearningSkill, learning_skill_scope
from pigfive.agent.tools.contracts import ModelTool, ToolPayload, ToolResult, ToolStatus
from pigfive.integrations.models.model_adapters import (
    RemoteAnnotationAnalysisAdapter,
    _annotation_schema,
)
from pigfive.integrations.models.model_prompting import (
    annotation_analysis_user_prompt,
    intensive_module_user_prompt,
)
from pigfive.reading.annotation_analysis_view import annotation_analysis_view
from pigfive.reading.schemas import AnnotationAnalysisView


def request() -> AnnotationAnalysisRequest:
    return AnnotationAnalysisRequest(
        workflow_run_id="workflow_run_annotation",
        task_id="task_annotation",
        content_version_id="content_version_annotation",
        selected_text="the effort needed to understand sentence structure",
        paragraph_context=(
            "Complete translations can replace the effort needed to understand sentence "
            "structure, so learners should reason before relying on them."
        ),
        selection_scope="sentence_or_paragraph",
        learner_question="我还没理清这个长句的主干和修饰关系。",
        fallback_focus="syntax",
        fallback_diagnosis="这个卡点更像是主干和修饰层级混在了一起。",
        fallback_breakdown=("先找谓语和主语。", "暂时拿掉修饰语。", "再逐层放回原句。"),
        fallback_next_check="去掉修饰后, 谁做了什么?",
        fallback_translation="理解句子结构所需要付出的努力",
        fallback_grammar_structure=("主干: effort 是中心名词。", "needed to... 是后置修饰。"),
    )


def vocabulary_request() -> AnnotationAnalysisRequest:
    return AnnotationAnalysisRequest(
        workflow_run_id="workflow_run_annotation",
        task_id="task_annotation",
        content_version_id="content_version_annotation",
        selected_text="capacity",
        paragraph_context="The new rule did not add capacity.",
        selection_scope="word_or_phrase",
        learner_question="这个词在这里是什么意思?",
        fallback_focus="vocabulary",
        fallback_diagnosis="这是词级卡点, 应先确认当前语境义。",
        fallback_breakdown=("先判断词性。", "再用前后搭配验证。"),
        fallback_next_check="把暂定词义放回原句后是否通顺?",
        fallback_vocabulary_note="这里需要结合 add 的宾语搭配判断语境义。",
    )


def budget() -> ModelBudget:
    return ModelBudget(
        call_count=0,
        cost_usd=Decimal("0"),
        max_calls=3,
        max_cost_usd=Decimal("0.20"),
    )


class StubRemoteAnalysisAdapter:
    name = "stub_remote"
    is_remote = True
    estimated_cost_usd = Decimal("0.05")

    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.calls = 0

    async def generate(self, _: AnnotationAnalysisRequest) -> ModelAdapterResponse:
        self.calls += 1
        return ModelAdapterResponse(payload=self.payload, actual_cost_usd=Decimal("0.04"))


def valid_payload() -> dict[str, object]:
    return {
        "schema_version": "1.1.0",
        "selection_scope": "sentence_or_paragraph",
        "focus": "syntax",
        "translation": "理解句子结构所需要付出的努力",
        "vocabulary_note": None,
        "grammar_structure": [
            "主干中心是 effort。",
            "needed to understand sentence structure 后置修饰 effort。",
        ],
        "diagnosis": "The learner is mixing the sentence core with its modifying phrase.",
        "breakdown": [
            "Locate the finite verb and its subject.",
            "Temporarily remove the modifying phrase.",
        ],
        "next_check": "Can you state who does what after removing the modifier?",
        "evidence_quote": "effort needed to understand sentence structure",
        "answer_text": None,
    }


def test_intensive_model_wire_schema_requires_the_requested_scope_and_translation_review() -> None:
    intensive = replace(request(), analysis_mode="intensive_reading")
    validator = Draft202012Validator(_annotation_schema(intensive))
    payload = {
        **valid_payload(),
        "sentence_outline": [],
        "translation_review": {
            "summary": "核对译文中后置修饰语的逻辑关系。",
            "strengths": [],
            "issues": [],
        },
    }

    assert validator.is_valid(payload)
    assert not validator.is_valid({**payload, "selection_scope": "word_or_phrase"})
    assert not validator.is_valid({**payload, "translation": None})
    assert not validator.is_valid({**payload, "translation_review": None})


def test_component_retry_prompt_targets_the_previous_validation_failure() -> None:
    components = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="components",
        selected_text="Birds fly because the wind carries them.",
        paragraph_context="Birds fly because the wind carries them. The sky opens up.",
        learner_component_marks=(("object", 0, 5, "Birds"),),
    )
    retry = replace(
        components,
        intensive_component_repair_codes=(
            "clause_predicate_missing:0",
            "connector_missing:because@10",
            "component_span_out_of_bounds",
        ),
    )

    initial_prompt = intensive_module_user_prompt(components)
    assert "clause_predicate_missing" not in initial_prompt
    assert '"0": "Birds fly"' in initial_prompt
    assert '"1": "the wind carries them"' in initial_prompt
    assert '["because"]' in initial_prompt
    assert "The sky opens up." not in initial_prompt
    assert "learner_component_marks" not in initial_prompt
    prompt = intensive_module_user_prompt(retry)
    assert "clause_predicate_missing:0" in prompt
    assert '对应原句区段\N{FULLWIDTH COLON}"Birds fly"' in prompt
    assert "connector_missing:because@10" in prompt
    assert "occurrence" in prompt
    assert "逐字核对原句" in prompt
    assert "connector_missing" not in intensive_module_user_prompt(
        replace(retry, intensive_module="translation")
    )


@pytest.mark.asyncio
async def test_intensive_component_module_validates_the_map_independently() -> None:
    module_request = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="components",
        selected_text="Birds fly.",
        paragraph_context="Birds fly. The garden looks calm.",
    )
    components: list[dict[str, str | int]] = [
        {
            "text_quote": "Birds",
            "role": "subject",
            "explanation": "Birds carry out the action.",
        },
        {
            "text_quote": "fly",
            "role": "predicate",
            "start": 9,
            "end": 12,
            "explanation": "Fly describes the action.",
        },
    ]
    payload = {
        "evidence_quote": "Birds fly",
        "next_check": "What action does the subject perform?",
        "sentence_outline": [],
        "sentence_components": components,
        "grammar_points": [],
        "knowledge_cards": [],
    }
    validator = Draft202012Validator(_annotation_schema(module_request))
    assert validator.is_valid(
        {
            **payload,
            "sentence_components": [
                {key: value for key, value in component.items() if key not in {"start", "end"}}
                for component in components
            ],
        }
    )
    assert not validator.is_valid(payload)
    assert not validator.is_valid({**payload, "translation": "Birds can fly."})

    adapter = StubRemoteAnalysisAdapter(payload)
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())
    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.component_map_status == "complete"
    assert [(start, end) for _, start, end, _, _ in result.sentence_components] == [(0, 5), (6, 9)]
    assert result.translation is None

    adapter.payload = {
        **payload,
        "sentence_outline": [
            {
                "label": "谓语",
                "text_quote": "fly",
                "end_quote": None,
                "explanation": "说明鸟的动作是飞。",
            },
            {
                "label": "主句",
                "text_quote": "Birds",
                "end_quote": "fly",
                "explanation": "主干由主语和谓语构成。",
            },
            {
                "label": "不在原句中",
                "text_quote": "Birds swim",
                "end_quote": None,
                "explanation": "这个说法缺少原句证据。",
            },
        ],
    }
    with_outline = await gateway.generate(module_request, budget())
    notes = annotation_analysis_view(
        with_outline, analysis_id="analysis_outlined", sentence_text=module_request.selected_text
    ).sentence_notes
    assert notes is not None
    labels = [
        (branch.label, [child.label for child in branch.children]) for branch in notes.structure
    ]
    assert labels == [("主句", ["谓语"])]

    adapter.payload = {**adapter.payload, "sentence_components": components[:1]}
    invalid = await gateway.generate(module_request, budget())
    assert invalid.used_fallback
    assert invalid.sentence_components == ()
    assert invalid.component_map_reason_codes == ("clause_predicate_missing:0",)
    assert invalid.sentence_outline == with_outline.sentence_outline

    adapter.payload = {
        **adapter.payload,
        "sentence_components": [*components[:1], {**components[1], "text_quote": "fly " * 80}],
    }
    invalid_candidate = await gateway.generate(module_request, budget())
    assert invalid_candidate.sentence_components == ()
    assert invalid_candidate.component_map_reason_codes == ("component_map_missing",)
    assert invalid_candidate.sentence_outline == with_outline.sentence_outline

    adapter.payload = {
        **payload,
        "sentence_components": [{**components[0], "text_quote": "animals"}, components[1]],
    }
    missing = await gateway.generate(module_request, budget())
    assert missing.used_fallback
    assert missing.component_map_reason_codes == ("component_span_out_of_bounds",)

    adapter.payload = payload
    ambiguous = await gateway.generate(
        replace(
            module_request,
            selected_text="Birds fly, and Birds swim.",
            paragraph_context="Birds fly, and Birds swim.",
        ),
        budget(),
    )
    assert ambiguous.used_fallback
    assert ambiguous.component_map_reason_codes == ("component_span_out_of_bounds",)

    adapter.payload = {**payload, "sentence_components": []}
    omitted = await gateway.generate(module_request, budget())
    assert omitted.used_fallback
    assert omitted.component_map_status == "omitted"
    assert omitted.component_map_reason_codes == ("component_map_missing",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("point_quote", "card_quote", "grammar_selected"),
    [
        ("was repaired", "was repaired", True),
        (None, "was repaired", True),
        ("was repaired", "was replaced", False),
        (None, "was replaced", False),
    ],
)
async def test_intensive_grammar_focus_delivers_both_anchored_artifacts(
    point_quote: str | None, card_quote: str, grammar_selected: bool
) -> None:
    sentence = "The window was repaired yesterday."
    module_request = replace(
        request(),
        selected_text=sentence,
        paragraph_context=sentence,
        analysis_mode="intensive_reading",
        intensive_module="components",
    )
    explanation = "窗户是修理这个动作的承受者。"
    adapter = StubRemoteAnalysisAdapter(
        {
            "evidence_quote": sentence,
            "sentence_components": [
                {"role": "subject", "text_quote": "The window", "explanation": explanation},
                {
                    "role": "predicate",
                    "text_quote": "was repaired",
                    "explanation": "谓语使用过去时的被动语态。",
                },
            ],
            "grammar_points": [{"text_quote": point_quote, "explanation": explanation}]
            if point_quote
            else [],
            "knowledge_cards": [
                {
                    "category": "grammar",
                    "title": "被动语态",
                    "source_quote": card_quote,
                    "rule": "be 与过去分词可以构成被动语态。",
                    "explanation": explanation,
                    "check_question": "原句里谁承受了修理这个动作?",
                }
            ],
            "next_check": "哪一个词标出了过去时?",
        }
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())
    view = annotation_analysis_view(result, analysis_id="grammar-test")

    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert view.component_map_status == "complete"
    assert view.agent_plan is not None
    assert (view.agent_plan.variant_id == "grammar_depth") is grammar_selected
    if grammar_selected:
        assert [point.text_quote for point in view.grammar_points] == ["was repaired"]
        assert [card.source_quote for card in view.knowledge_cards] == ["was repaired"]
        widgets = {item.component: item.artifact_refs for item in view.agent_plan.ui_components}
        assert widgets["compatible_insights"] == ["grammar_points"]
        assert widgets["knowledge_cards"] == ["knowledge_cards"]
        if point_quote is None:
            # Legacy grammar snapshots stored only the card and its widget.
            previous = view.model_dump(mode="json")
            previous["grammar_points"] = []
            previous["agent_plan"]["ui_components"] = [
                item
                for item in previous["agent_plan"]["ui_components"]
                if item["component"] != "compatible_insights"
            ]
            assert AnnotationAnalysisView.model_validate(previous) == view
    else:
        assert not view.knowledge_cards
        assert [point.text_quote for point in view.grammar_points] == (
            [point_quote] if point_quote else []
        )


@pytest.mark.asyncio
async def test_intensive_components_anchor_repeated_quotes_and_missing_connectors() -> None:
    sentence = "Birds fly, and Birds swim quickly."
    module_request = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="components",
        selected_text=sentence,
        paragraph_context=sentence,
    )
    components = [
        {"role": "subject", "text_quote": "Birds", "occurrence": 1},
        {"role": "predicate", "text_quote": "fly"},
        {"role": "subject", "text_quote": "Birds", "occurrence": 2},
        {"role": "predicate", "text_quote": "swim"},
    ]
    adapter = StubRemoteAnalysisAdapter(
        {
            "evidence_quote": "Birds fly",
            "next_check": "What does the subject do in each clause?",
            "sentence_components": [
                {**component, "explanation": "The quoted words anchor this role."}
                for component in components
            ],
        }
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())

    assert result.component_map_status == "complete"
    anchors = [
        (role, start, end, quote) for role, start, end, quote, _ in result.sentence_components
    ]
    assert anchors == [
        ("subject", 0, 5, "Birds"),
        ("predicate", 6, 9, "fly"),
        ("connector", 11, 14, "and"),
        ("subject", 15, 20, "Birds"),
        ("predicate", 21, 25, "swim"),
    ]


@pytest.mark.asyncio
async def test_intensive_components_preserve_the_complete_anchored_subject_phrase() -> None:
    sentence = "Digital learning tools often promise to remove friction."
    module_request = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="components",
        selected_text=sentence,
        paragraph_context=sentence,
    )
    adapter = StubRemoteAnalysisAdapter(
        {
            "evidence_quote": "Digital learning tools often promise",
            "next_check": "Locate the subject phrase and the finite verb.",
            "sentence_components": [
                {
                    "role": role,
                    "text_quote": quote,
                    "explanation": "Anchored in the original sentence.",
                }
                for role, quote in [
                    ("subject", "Digital"),
                    ("subject", "learning"),
                    ("subject", "tools"),
                    ("adverbial", "often"),
                    ("predicate", "promise"),
                ]
            ],
        }
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())

    assert result.component_map_status == "complete"
    assert [(role, quote) for role, _, _, quote, _ in result.sentence_components] == [
        ("subject", "Digital learning tools"),
        ("adverbial", "often"),
        ("predicate", "promise"),
    ]


@pytest.mark.asyncio
async def test_intensive_translation_module_requires_anchored_evidence_without_a_map() -> None:
    module_request = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="translation",
        intensive_reference_translation="鸟儿飞翔。",
        learner_translation="鸟儿飞走了。",
        selected_text="Birds fly.",
        paragraph_context="Birds fly. The garden looks calm.",
    )
    issue = {
        "kind": "logic",
        "source_quote": "fly",
        "learner_excerpt": "飞走了",
        "explanation": "The verb gives an action without a destination.",
        "suggestion": "Describe the action only.",
    }
    payload = {
        "evidence_quote": "Birds fly",
        "meaning_match": "partial",
        "translation_review": {
            "summary": "The answer conveys the main meaning of the sentence.",
            "issues": [issue, {**issue, "learner_excerpt": "不能飞"}, {**issue, "kind": "scope"}],
        },
    }
    validator = Draft202012Validator(_annotation_schema(module_request))
    assert validator.is_valid(payload)
    assert not validator.is_valid({**payload, "translation": None})
    assert not validator.is_valid({**payload, "translation": module_request.learner_translation})
    assert not validator.is_valid({**payload, "sentence_components": []})

    adapter = StubRemoteAnalysisAdapter(payload)
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())
    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.component_map_status == "not_requested"
    assert result.translation == "鸟儿飞翔。"
    assert result.translation_review is not None
    assert [item.learner_excerpt for item in result.translation_review.issues] == ["飞走了"]

    adapter.payload = {**payload, "evidence_quote": "The garden looks calm"}
    invalid = await gateway.generate(module_request, budget())
    assert invalid.outcome is GatewayOutcome.EVIDENCE_MISMATCH_FALLBACK


@pytest.mark.asyncio
async def test_intensive_reference_can_quote_a_long_sentence_verbatim() -> None:
    sentence = "Research suggests that " + "automation changes work, " * 12 + "costs vary."
    reference = "越来越多的研究表明自动化会改变工作。"
    module_request = replace(
        request(),
        selected_text=sentence,
        paragraph_context=sentence,
        analysis_mode="intensive_reading",
        intensive_module="reference",
    )
    adapter = StubRemoteAnalysisAdapter(
        {"reference_translation": reference, "evidence_quote": sentence}
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(module_request, budget())
    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.evidence_start == 0 and result.evidence_end == 240
    assert result.translation == reference

    adapter.payload = {"reference_translation": reference, "evidence_quote": sentence + " Extra."}
    invalid = await gateway.generate(module_request, budget())
    assert invalid.used_fallback and invalid.translation != reference


@pytest.mark.asyncio
async def test_unrelated_submission_cannot_supply_its_own_reference_or_syntax_errors() -> None:
    sentence = "For that reason, a student team created a checklist for every group presentation."
    learner = "非常复古"
    reference = "因此一个学生团队为每次小组展示制作了一份核对清单。"
    source_request = replace(
        request(),
        selected_text=sentence,
        paragraph_context=sentence,
        learner_translation=learner,
        learner_question=learner,
        learner_memory=(("last answer", learner),),
        analysis_mode="intensive_reading",
        intensive_module="reference",
    )
    prompt = intensive_module_user_prompt(source_request)
    assert learner not in prompt and sentence in prompt
    adapter = StubRemoteAnalysisAdapter(
        {"reference_translation": reference, "evidence_quote": "created a checklist"}
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    source_result = await gateway.generate(source_request, budget())
    assert source_result.translation == reference and source_result.translation_review is None
    diagnosis_request = replace(
        source_request,
        intensive_module="translation",
        intensive_reference_translation=source_result.translation,
    )
    issue = {
        "source_quote": "created a checklist",
        "learner_excerpt": None,
        "explanation": "原句的核心动作是制作清单。",
        "suggestion": "先译出制作清单的动作。",
    }
    adapter.payload = {
        "evidence_quote": "created a checklist",
        "meaning_match": "unrelated",
        "translation_review": {
            "summary": "你的译文表达了风格。原句讲的是学生团队为展示制作清单。",
            "strengths": ["这是一种复古风格。"],
            "issues": [
                {**issue, "kind": kind} for kind in ("scope", "logic", "omission", "omission")
            ],
        },
    }
    diagnosis = await gateway.generate(diagnosis_request, budget())
    assert diagnosis.translation == reference
    assert diagnosis.translation_review is not None and not diagnosis.translation_review.strengths
    assert [item.kind for item in diagnosis.translation_review.issues] == ["omission"]


@pytest.mark.asyncio
async def test_intensive_module_fixture_does_not_fabricate_a_translation_or_map() -> None:
    module_request = replace(
        request(), analysis_mode="intensive_reading", fallback_translation=None
    )
    gateway = AnnotationAnalysisGateway(DeterministicAnnotationAnalysisAdapter(), timeout_seconds=1)

    translation = await gateway.generate(
        replace(module_request, intensive_module="translation"), budget()
    )
    components = await gateway.generate(
        replace(module_request, intensive_module="components"), budget()
    )

    assert translation.outcome is GatewayOutcome.VALIDATED_FIXTURE
    assert translation.translation is None
    assert translation.translation_review is not None
    assert components.outcome is GatewayOutcome.VALIDATED_FIXTURE
    assert components.component_map_status == "omitted"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "tone", "instruction"),
    [
        ("module", "gentle", "这里可以补上"),
        ("module", "encouraging", "确实传达好的一点"),
        ("module", "guided", "先问一个能从原句核对的具体问题"),
        ("module", "direct", "对句意的影响和具体改法"),
        ("combined", "encouraging", "确实传达好的一点"),
        ("follow_up", "guided", "先问一个能从原句核对的具体问题"),
    ],
)
async def test_intensive_translation_feedback_uses_the_requested_tone(
    path: str, tone: CorrectionTone, instruction: str
) -> None:
    review = {"summary": "你的译文表达了这里的主要意思。", "strengths": [], "issues": []}
    analysis_request = replace(request(), analysis_mode="intensive_reading", correction_tone=tone)
    output: dict[str, object]
    if path == "module":
        analysis_request = replace(analysis_request, intensive_module="translation")
        output = {
            "evidence_quote": analysis_request.selected_text,
            "meaning_match": "accurate",
            "translation_review": review,
        }
    elif path == "follow_up":
        analysis_request = replace(
            analysis_request,
            follow_up_target_kind="translation_issue",
            follow_up_question="这里还有什么译法?",
        )
        output = {
            "answer": "可以试着用中文直接表达努力的目的。",
            "evidence_quotes": ["needed to understand"],
        }
    else:
        output = {**valid_payload(), "translation_review": review}

    def handle(incoming: httpx2.Request) -> httpx2.Response:
        system = json.loads(incoming.content)["messages"][0]
        assert system["role"] == "system"
        assert instruction in system["content"]
        assert "避免用「学习者」称呼对方" in system["content"]
        return httpx2.Response(200, json={"message": {"content": json.dumps(output)}})

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="ollama",
        model="test-model",
        base_url="http://provider.invalid",
        api_key=None,
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=2400,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
    )

    await adapter.generate(analysis_request)


@pytest.mark.asyncio
async def test_intensive_module_provider_failure_consumes_a_single_call() -> None:
    calls = 0

    def handle(incoming: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        assert b"<learning_skill" not in incoming.content
        return httpx2.Response(503)

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="deepseek",
        model="test-model",
        base_url="https://provider.invalid",
        api_key="test-key",
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=2400,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
    )
    module_request = replace(
        request(), analysis_mode="intensive_reading", intensive_module="components"
    )
    skill = ActiveLearningSkill(
        skill_id="reading.sentence_skeleton",
        version="1.1.0",
        instructions_markdown="Generate the full translation and component output.",
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    with learning_skill_scope(skill):
        result = await gateway.generate(module_request, budget())

    assert result.used_fallback
    assert result.rejection_code == "provider_server_error"
    assert calls == 1


@pytest.mark.asyncio
async def test_intensive_module_provider_admission_does_not_charge_a_call() -> None:
    class RejectedBeforeRequest(StubRemoteAnalysisAdapter):
        async def generate(self, _: AnnotationAnalysisRequest) -> ModelAdapterResponse:
            raise ModelProviderRequestError("deepseek", "provider_cooldown_active", attempts=0)

    module_request = replace(
        request(), analysis_mode="intensive_reading", intensive_module="components"
    )
    gateway = AnnotationAnalysisGateway(
        RejectedBeforeRequest(None), timeout_seconds=1, allow_remote=True
    )
    result = await gateway.generate(module_request, budget())

    assert result.used_fallback
    assert not result.used_remote_call
    assert result.actual_cost_usd == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("deferred", [False, True])
async def test_ollama_intensive_module_sends_the_requested_depth(deferred: bool) -> None:
    requests: list[dict[str, Any]] = []

    def handle(incoming: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(incoming.content))
        return httpx2.Response(503)

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="ollama",
        model="test-model",
        base_url="http://provider.invalid",
        api_key=None,
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=2400,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
    )
    module_request = replace(
        request(),
        analysis_mode="intensive_reading",
        intensive_module="components",
        defer_intensive_details=deferred,
        learner_memory=(("optional notes", "Retained for eager explanations."),),
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    await gateway.generate(module_request, budget())

    assert len(requests) == 1
    sent = requests[0]
    assert "sentence_components" in sent["format"]["properties"]
    details = {"grammar_points", "knowledge_cards"}
    assert details.intersection(sent["format"]["required"]) == (set() if deferred else details)
    content = sent["messages"][0]["content"]
    assert ("grammar_points" in content) is not deferred
    assert "text_quote" in content
    assert ("check_question" in content) is not deferred
    assert ("optional notes" in sent["messages"][1]["content"]) is not deferred
    assert "$defs" not in content
    assert '"properties"' not in content


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["knowledge_cards", "grammar_points"])
@pytest.mark.parametrize("quote", ["needed to understand", "Complete translations"])
async def test_intensive_optional_detail_only_uses_the_selected_sentence(
    kind: IntensiveDetailKind, quote: str,
) -> None:
    def handle(incoming: httpx2.Request) -> httpx2.Response:
        payload = json.loads(incoming.content)
        assert set(payload["format"]["properties"]) == {"evidence_quote", kind}
        assert json.loads(payload["messages"][1]["content"]) == {
            "selected_span": request().selected_text,
        }
        detail = (
            {
                "category": "grammar", "title": "后置修饰", "source_quote": quote,
                "rule": "将分词与它修饰的中心名词放在一起。",
                "explanation": "这个结构说明读懂句子需要付出的努力。",
                "check_question": "试着指出哪一部分修饰前面的名词。",
            }
            if kind == "knowledge_cards"
            else {"text_quote": quote, "explanation": "这部分在句中修饰前面的中心名词。"}
        )
        return httpx2.Response(200, json={"message": {"content": json.dumps({
            "evidence_quote": "effort",
            kind: [detail],
        })}})

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="ollama", model="test-model", base_url="http://provider.invalid", api_key=None,
        estimated_cost_usd=Decimal("0.05"), max_tokens=2400, timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(replace(
        request(), analysis_mode="intensive_reading", intensive_detail=kind,
    ), budget())

    expected = quote in request().selected_text
    assert (result.outcome is GatewayOutcome.VALIDATED_MODEL) == expected
    assert bool(result.knowledge_cards) == (expected and kind == "knowledge_cards")
    assert bool(result.grammar_points) == (expected and kind == "grammar_points")
    if expected:
        assert result.translation is None
    else:
        assert result.rejection_code == "model_evidence_not_in_context"


@pytest.mark.asyncio
@pytest.mark.parametrize("quote", ["needed to understand", "a fabricated quote"])
async def test_intensive_follow_up_uses_a_short_contract_and_requires_local_evidence(
    quote: str,
) -> None:
    def handle(incoming: httpx2.Request) -> httpx2.Response:
        payload = json.loads(incoming.content)
        assert payload["model"] == "small-follow-up"
        assert set(payload["format"]["properties"]) == {
            "answer",
            "evidence_quotes",
            "next_questions",
        }
        facts = json.loads(payload["messages"][1]["content"])
        assert facts["target_kind"] == "component_comparison"
        assert "before" not in facts and "after" not in facts and "learner_translation" not in facts
        assert b"irrelevant memory" not in incoming.content
        return httpx2.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {"answer": "这里是对 effort 的后置限定。", "evidence_quotes": [quote]}
                    )
                }
            },
        )

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="ollama",
        model="default-model",
        base_url="http://provider.invalid",
        api_key=None,
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=2400,
        timeout_seconds=1,
        transport=httpx2.MockTransport(handle),
        model_operation_overrides={"intensive_reading_follow_up": "small-follow-up"},
    )
    follow_up = replace(
        request(),
        analysis_mode="intensive_reading",
        learner_memory=(("irrelevant memory", "This should stay out of the request."),),
        learner_translation="理解句子结构所需要付出的努力",
        follow_up_target_kind="component_comparison",
        follow_up_target_label="后置修饰",
        follow_up_target_content="needed to understand sentence structure",
        follow_up_question="为什么这里修饰 effort?",
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(follow_up, budget())

    if quote in follow_up.selected_text:
        assert result.outcome is GatewayOutcome.VALIDATED_MODEL
        assert result.follow_up_answer is not None
        assert result.follow_up_answer.evidence_quotes == [quote]
        assert result.translation is None
    else:
        assert result.used_fallback
        assert result.follow_up_answer is not None
        assert quote not in result.follow_up_answer.evidence_quotes


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_budget_available", [False, True])
async def test_follow_up_checks_tool_turn_budget_and_refuses_additional_tool_rounds(
    tool_budget_available: bool,
) -> None:
    requests = 0
    lookups: list[ToolPayload] = []
    tool_call = {
        "type": "function",
        "id": "call_effort",
        "function": {"name": "lookup_dictionary", "arguments": '{"word":"effort"}'},
    }

    async def lookup(arguments: ToolPayload) -> ToolResult[ToolPayload]:
        lookups.append(arguments)
        return ToolResult(status=ToolStatus.SUCCEEDED, data={"word": "effort"})

    def provider(incoming: httpx2.Request) -> httpx2.Response:
        nonlocal requests
        requests += 1
        payload = json.loads(incoming.content)
        if tool_budget_available:
            assert payload["tool_choice"] == ("auto" if requests == 1 else "none")
            message = {"content": None, "tool_calls": [tool_call]}
        else:
            assert "tools" not in payload
            content = {"answer": "请结合修饰语理解。", "evidence_quotes": ["effort"]}
            message = {"content": json.dumps(content)}
        return httpx2.Response(200, json={"choices": [{"message": message}]})

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="deepseek",
        model="deepseek-flash",
        base_url="https://provider.invalid",
        api_key="test-key",
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=1200,
        timeout_seconds=1,
        transport=httpx2.MockTransport(provider),
    )
    follow_up = replace(
        request(),
        analysis_mode="intensive_reading",
        follow_up_target_kind="sentence",
        follow_up_question="effort 在这里是什么意思?",
        model_tools=(ModelTool("lookup_dictionary", "Look up a word", {"type": "object"}, lookup),),
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(
        follow_up,
        budget() if tool_budget_available else replace(budget(), max_cost_usd=Decimal("0.075")),
    )

    if tool_budget_available:
        assert requests == 2
        assert lookups == [{"word": "effort"}]
        assert result.rejection_code == "model_tool_calls_unexpected"
    else:
        assert requests == 1
        assert not lookups
        assert result.outcome is GatewayOutcome.VALIDATED_MODEL


@pytest.mark.asyncio
async def test_deterministic_analysis_is_structured_and_answer_free() -> None:
    result = await AnnotationAnalysisGateway(
        DeterministicAnnotationAnalysisAdapter(), timeout_seconds=1
    ).generate(request(), budget())

    assert result.outcome is GatewayOutcome.VALIDATED_FIXTURE
    assert result.focus == "syntax"
    assert result.translation == "理解句子结构所需要付出的努力"
    assert len(result.grammar_structure) == 2
    assert len(result.breakdown) == 3
    assert not hasattr(result, "answer_text")


@pytest.mark.asyncio
async def test_valid_remote_analysis_requires_evidence_from_paragraph() -> None:
    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(valid_payload()), timeout_seconds=1, allow_remote=True
    ).generate(request(), budget())

    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.evidence_hash is not None
    assert result.reason_code == "annotation_analysis_model_validated"


@pytest.mark.asyncio
async def test_intensive_analysis_omits_the_whole_map_when_any_component_is_unreliable() -> None:
    payload = valid_payload()
    payload.update(
        {
            "schema_version": "1.2.0",
            "grammar_structure": [],
            "sentence_components": [
                {
                    "role": "subject",
                    "start": 4,
                    "end": 10,
                    "text_quote": "effort",
                    "explanation": "The head noun of the selected phrase.",
                },
                {
                    "role": "object",
                    "start": 0,
                    "end": 3,
                    "text_quote": "not",
                    "explanation": "This quote does not match the selected sentence.",
                },
            ],
            "grammar_points": [
                {
                    "text_quote": "needed to understand sentence structure",
                    "explanation": "A reduced relative clause modifying effort.",
                }
            ],
            "collocations": [
                {
                    "text_quote": "invented collocation",
                    "explanation": "This is not anchored in the sentence.",
                }
            ],
            "familiar_word_senses": [],
            "translation_review": {
                "summary": (
                    "The learner found the head noun and now needs to retain the modifier scope."
                ),
                "strengths": ["The semantic center is present in the translation."],
                "issues": [],
            },
        }
    )
    intensive_request = replace(
        request(),
        analysis_mode="intensive_reading",
        learner_translation="理解句子结构所需要付出的努力",
        learner_component_marks=(("subject", 4, 10, "effort"),),
    )

    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(payload), timeout_seconds=1, allow_remote=True
    ).generate(intensive_request, budget())

    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.grammar_structure == ()
    assert result.sentence_components == ()
    assert result.component_map_status == "omitted"
    assert "component_quote_offset_mismatch" in result.component_map_reason_codes
    assert result.grammar_points == (
        (
            "needed to understand sentence structure",
            "A reduced relative clause modifying effort.",
        ),
    )
    assert result.collocations == ()
    assert result.familiar_word_senses == ()


@pytest.mark.asyncio
async def test_intensive_agent_validates_translation_review_cards_and_follow_up_evidence() -> None:
    payload = valid_payload()
    payload.update(
        {
            "schema_version": "1.3.0",
            "grammar_structure": [],
            "translation_review": {
                "summary": (
                    "The translation gets the head noun right but should retain the modifier scope."
                ),
                "strengths": ["The learner identified effort as the semantic center."],
                "issues": [
                    {
                        "kind": "scope",
                        "source_quote": "needed to understand sentence structure",
                        "learner_excerpt": "理解句子结构",
                        "explanation": (
                            "The reduced clause modifies effort rather than the whole sentence."
                        ),
                        "suggestion": "Keep the needed-to modifier attached to effort.",
                    },
                    {
                        "kind": "logic",
                        "source_quote": "not in sentence",
                        "learner_excerpt": None,
                        "explanation": (
                            "This item must be filtered because its quote is not anchored."
                        ),
                        "suggestion": "Do not show it.",
                    },
                ],
            },
            "knowledge_cards": [
                {
                    "category": "grammar",
                    "title": "Reduced relative clause",
                    "source_quote": "needed to understand sentence structure",
                    "rule": "A past participle phrase can postmodify a noun.",
                    "explanation": "Here needed... narrows the kind of effort.",
                    "check_question": "Which noun does needed modify here?",
                },
                {
                    "category": "collocation",
                    "title": "Invalid card",
                    "source_quote": "invented collocation",
                    "rule": "This card is not grounded.",
                    "explanation": "It must not reach the learner.",
                    "check_question": "Can this quote be found in the sentence?",
                },
            ],
            "follow_up_answer": {
                "answer": (
                    "The boundary ends after structure because the whole phrase modifies effort."
                ),
                "evidence_quotes": [
                    "needed to understand sentence structure",
                    "invented evidence",
                ],
                "next_questions": ["What is the shortest noun phrase here?"],
            },
        }
    )
    intensive_request = replace(
        request(),
        analysis_mode="intensive_reading",
        learner_translation="理解句子结构所需要付出的努力",
        learner_component_marks=(("subject", 4, 10, "effort"),),
        follow_up_target_kind="component_comparison",
        follow_up_target_label="边界不同",
        follow_up_target_content="effort / needed to understand sentence structure",
        follow_up_question="为什么候选边界到这里结束?",
    )

    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(payload), timeout_seconds=1, allow_remote=True
    ).generate(intensive_request, budget())

    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.translation_review is not None
    assert len(result.translation_review.issues) == 1
    assert [card.title for card in result.knowledge_cards] == ["Reduced relative clause"]
    assert result.follow_up_answer is not None
    assert result.follow_up_answer.evidence_quotes == ["needed to understand sentence structure"]


@pytest.mark.asyncio
async def test_word_selection_requires_vocabulary_help_instead_of_sentence_translation() -> None:
    payload = {
        "schema_version": "1.1.0",
        "selection_scope": "word_or_phrase",
        "focus": "vocabulary",
        "translation": None,
        "vocabulary_note": "capacity 在这里是名词, 表示空间或设施可容纳的总量。",
        "grammar_structure": [],
        "diagnosis": "The learner needs the contextual noun meaning rather than a sentence parse.",
        "breakdown": ["Confirm the noun role.", "Check the collocation add capacity."],
        "next_check": "Does the meaning total room fit the contrast in the sentence?",
        "evidence_quote": "capacity",
        "answer_text": None,
    }
    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(payload), timeout_seconds=1, allow_remote=True
    ).generate(vocabulary_request(), budget())

    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.selection_scope == "word_or_phrase"
    assert result.translation is None
    assert result.vocabulary_note is not None
    assert result.grammar_structure == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quotes", "accepted_quote"),
    [
        (("the fastest runner in her school",), "the fastest runner in her school"),
        (("her fastest lap", "fastest"), "fastest"),
        (("her fastest lap", "the fastest swimmer"), None),
    ],
    ids=["context-accepted", "wrong-occurrence-repaired", "invalid-repair-falls-back"],
)
async def test_word_miss_checks_context_at_selected_occurrence_before_falling_back(
    quotes: tuple[str, ...], accepted_quote: str | None
) -> None:
    paragraph = "Mia ran her fastest lap. She had never been the fastest runner in her school."
    selection = replace(
        vocabulary_request(),
        selected_text="fastest",
        paragraph_context=paragraph,
        word_selection_start=paragraph.rindex("fastest"),
    )
    messages: list[list[dict[str, str]]] = []

    def handle(http_request: httpx2.Request) -> httpx2.Response:
        quote = quotes[len(messages)]
        messages.append(json.loads(http_request.content)["messages"])
        payload = {
            **valid_payload(),
            "selection_scope": "word_or_phrase",
            "focus": "vocabulary",
            "vocabulary_note": "fastest 是 fast 的最高级。这里修饰 runner, 表示跑得最快。",
            "translation": None,
            "grammar_structure": [],
            "evidence_quote": quote,
        }
        return httpx2.Response(
            200, json={"choices": [{"message": {"content": json.dumps(payload)}}]}
        )

    adapter = RemoteAnnotationAnalysisAdapter(
        provider="deepseek",
        base_url="https://model.example.test",
        model="deepseek-flash",
        api_key="test-key",
        estimated_cost_usd=Decimal("0.05"),
        max_tokens=2400,
        timeout_seconds=5,
        transport=httpx2.MockTransport(handle),
    )
    result = await AnnotationAnalysisGateway(
        adapter, timeout_seconds=5, allow_remote=True
    ).generate(selection, budget())

    assert len(messages) == len(quotes)
    assert result.used_remote_call
    if len(quotes) == 2:
        assert "无法定位到本次选中的位置" in messages[1][-1]["content"]
    if accepted_quote is None:
        assert result.outcome is GatewayOutcome.EVIDENCE_MISMATCH_FALLBACK
        assert result.rejection_code == "model_evidence_not_in_context"
        view = annotation_analysis_view(result, analysis_id="test")
        assert view.source == "local_fallback" and "已尝试模型" in view.boundary_note
    else:
        assert result.outcome is GatewayOutcome.VALIDATED_MODEL
        assert result.vocabulary_note and "跑得最快" in result.vocabulary_note
        start = paragraph.rindex(accepted_quote)
        assert (result.evidence_start, result.evidence_end) == (start, start + len(accepted_quote))


@pytest.mark.asyncio
async def test_dictionary_hit_skips_remote_adapter_and_model_budget() -> None:
    adapter = StubRemoteAnalysisAdapter(valid_payload())
    result = await AnnotationAnalysisGateway(
        adapter,
        timeout_seconds=1,
        allow_remote=True,
    ).generate(
        replace(
            vocabulary_request(),
            dictionary_vocabulary_note="发音: capacity; 核心义: 容量; 搭配: add capacity。",
            dictionary_provider_ref="netem-5530-v1:1040",
            dictionary_familiar_word_senses=(("capacity", "这里指设施可以承载的总量。"),),
        ),
        ModelBudget(
            call_count=3,
            cost_usd=Decimal("0.20"),
            max_calls=3,
            max_cost_usd=Decimal("0.20"),
        ),
    )

    assert result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
    assert result.reason_code == "annotation_analysis_dictionary_hit"
    assert result.adapter == "netem_5530_dictionary"
    assert result.used_remote_call is False
    assert result.actual_cost_usd == 0
    assert result.familiar_word_senses == (("capacity", "这里指设施可以承载的总量。"),)
    assert adapter.calls == 0


@pytest.mark.asyncio
async def test_word_analysis_combines_model_inference_with_dictionary_and_keeps_offset() -> None:
    paragraph = "Capacity can vary. The new rule did not add capacity."
    note = "词典词条 capacity\n核心义与用法: n. 容量、能力。"
    selection = replace(
        vocabulary_request(),
        paragraph_context=paragraph,
        word_selection_start=paragraph.rindex("capacity"),
        dictionary_context_pending=True,
        dictionary_provider_ref="netem-5530-v1:1040",
        dictionary_vocabulary_note=note,
    )
    prompt = annotation_analysis_user_prompt(selection)
    assert "netem-5530-v1:1040" in prompt and "容量、能力" in prompt
    adapter = StubRemoteAnalysisAdapter(
        {
            **valid_payload(),
            "selection_scope": "word_or_phrase",
            "focus": "vocabulary",
            "vocabulary_note": "结合 add capacity, 这里指设施可容纳的总量。",
            "translation": None,
            "grammar_structure": [],
            "evidence_quote": "capacity",
        }
    )
    gateway = AnnotationAnalysisGateway(adapter, timeout_seconds=1, allow_remote=True)
    result = await gateway.generate(selection, budget())
    assert result.outcome is GatewayOutcome.VALIDATED_MODEL
    assert result.vocabulary_note and "可容纳的总量" in result.vocabulary_note
    assert note in result.vocabulary_note
    assert result.evidence_start == paragraph.rindex("capacity")

    offline = await gateway.generate(selection, replace(budget(), max_calls=0))
    view = annotation_analysis_view(offline, analysis_id="test")
    assert view.source == "local_dictionary" and view.analysis_status == "review_required"
    assert view.vocabulary_note and note in view.vocabulary_note
    assert adapter.calls == 1

    adapter.payload = {"invalid": True}
    failed = await gateway.generate(selection, budget())
    assert failed.outcome is GatewayOutcome.INVALID_OUTPUT_FALLBACK and failed.used_remote_call
    view = annotation_analysis_view(
        failed, analysis_id="test", dictionary_ref=selection.dictionary_provider_ref
    )
    assert view.source == "local_dictionary" and view.analysis_status == "review_required"
    assert view.vocabulary_note == note and view.provider_ref == "dictionary:netem-5530-v1:1040"


@pytest.mark.asyncio
async def test_sentence_analysis_without_translation_forces_safe_fallback() -> None:
    payload = valid_payload()
    payload["translation"] = None
    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(payload), timeout_seconds=1, allow_remote=True
    ).generate(request(), budget())

    assert result.outcome is GatewayOutcome.INVALID_OUTPUT_FALLBACK
    assert result.rejection_code == "model_selection_assistance_mismatch"
    assert result.translation == "理解句子结构所需要付出的努力"


@pytest.mark.asyncio
async def test_answer_or_unverifiable_evidence_forces_safe_fallback() -> None:
    payload = valid_payload()
    payload["answer_text"] = "Option B"
    payload["evidence_quote"] = "text that is not in the paragraph"
    result = await AnnotationAnalysisGateway(
        StubRemoteAnalysisAdapter(payload), timeout_seconds=1, allow_remote=True
    ).generate(request(), budget())

    assert result.outcome is GatewayOutcome.INVALID_OUTPUT_FALLBACK
    assert result.focus == "syntax"
    assert result.rejection_code == "model_output_schema_invalid"
