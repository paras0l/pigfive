"""Diagnostic replay from the Dec 1 research archive; all semantic model calls are scripted."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest
import sqlalchemy as sa
from pigfive.agent.agents.content_reviewer import ContentReviewResult
from pigfive.agent.workflows import personalized_generation as generation
from pigfive.agent.workflows import personalized_graph as graph
from pigfive.agent.workflows.personalized_model_outputs import (
    BlindQuestionReviewsOutput,
    PersonalizedQuestionRepairsOutput,
)
from pigfive.persistence import tables
from test_personalized_repairs import (
    _ALTERNATIVE, _CLOSING, _CONCESSION, _OPENING, _QUOTED,
    imported_fixture, repaired_detail_question,
)
from test_reading_progress_journey import (
    LEARNER, _command, _finish_reading, _json, _snapshots, get_engine,
    isolated_clients, owned_material_row, personalized_grammar_challenge,
    personalized_learner_item, process_personalized_material,
)

PARAGRAPHS = [_OPENING, f"{_QUOTED} {_ALTERNATIVE}", f"{_CONCESSION} {_CLOSING}"]

@pytest.mark.asyncio
@pytest.mark.parametrize("slot,case", [(0, "valid"), (0, "bad"), (1, "valid"), (1, "bad"), (1, "disputed")])
async def test_repair_workspace(isolated_clients, monkeypatch, slot, case):
    client, _ = isolated_clients
    key = f"repair-replay-{uuid4().hex}"
    owner = _json(await client.post(f"{LEARNER}/auth/guest-login"), 201)["learner_id"]
    baseline = generation.deterministic_assessment(
        article=imported_fixture(PARAGRAPHS)[1], objective=imported_fixture(PARAGRAPHS)[0]
    )
    questions = list(baseline.questions)
    if slot == 0:
        questions[0], questions[1] = questions[1], questions[0]
    q = questions[slot]
    q = type(q).model_validate({
        **q.model_dump(),
        "question_type": "detail_comprehension",
        "stem": "Which word did the editor circle?",
        "options": [
            {"option_id": "A", "text": "therefore", "error_mechanism": "names another connector"},
            {"option_id": "B", "text": "although", "error_mechanism": "identifies the quoted word"},
            {"option_id": "C", "text": "because", "error_mechanism": "mistakes the explanation for the quoted word"},
        ],
        "answer_option_id": "B" if case == "valid" else "A",
        "evidence_quote": _QUOTED,
        "evidence_paragraph_index": 1,
    })
    questions[slot] = q
    baseline = baseline.model_copy(update={"questions": questions})
    repairs = []

    class ScriptedAdapter:
        async def generate(self, **kwargs):
            return baseline

        async def repair_questions(self, *, request):
            evidence = request["evidence_by_index"][slot]["evidence_quote"]
            repairs.append(evidence)
            draft = repaired_detail_question().model_dump()
            draft["question_index"] = slot
            if case == "disputed":
                if evidence == _CONCESSION:
                    draft["stem"] = "What item did the museum keep?"
                else:
                    assert evidence == _ALTERNATIVE, request
                for option, wrong in zip(draft["options"], ("Monday", "Wednesday", "Friday"), strict=True):
                    option["text"] = wrong
            else:
                assert evidence == _ALTERNATIVE, request
            draft = type(repaired_detail_question()).model_validate(draft)
            return PersonalizedQuestionRepairsOutput(questions=[draft])

        async def blind_review_questions(self, inputs):
            return BlindQuestionReviewsOutput.model_validate({"questions": [
                {"question_index": item["question_index"],
                 "supported_option_ids": (
                    ["B"] if item["stem"] == q.stem else [] if case == "disputed" else ["C"]
                 ),
                 "reason": "Explicit scripted oracle for the fixed test sentences."}
                for item in inputs
            ]})

    class ScriptedReviewer:
        name = "local_scripted_repair_fixture"
        def review(self, request):
            checked = request.candidate_item["question_bank"][slot]
            bad = checked["prompt"] == q.stem and checked["correct_answer"] != "B"
            return ContentReviewResult.model_validate({
                "verdict": "revise" if bad else "approve",
                "scores": {name: 5 for name in (
                    "factual_coherence", "answerability", "evidence_grounding",
                    "difficulty_alignment", "question_diversity", "hint_progression",
                    "language_quality",
                )},
                "issues": [{
                    "severity": "high", "field_path": f"question_bank[{slot}].correct_answer",
                    "explanation": "The explicitly circled word is although, not therefore.",
                    "required_fix": "Use unambiguous evidence and give the supported key.",
                }] if bad else [],
                "summary": "Scripted review result for controlled workspace practice.",
                "limitations": ["No actual model is scored."],
            })

    adapter = ScriptedAdapter()
    monkeypatch.setattr(generation, "personalized_assessment_adapter", lambda _: adapter)
    monkeypatch.setattr(graph, "personalized_assessment_adapter", lambda _: adapter)
    monkeypatch.setattr(graph, "build_content_reviewer_adapter", lambda _: ScriptedReviewer())
    material = _json(await client.post(
        f"{LEARNER}/training-materials/imported",
        json={"title": "A new museum guide", "content": "\n\n".join(PARAGRAPHS)},
    ), 202)
    mid = material["material_id"]
    outcome = await process_personalized_material(mid)
    async with get_engine().connect() as conn:
        row = await owned_material_row(conn, owner, mid)
        event = tables.personalized_material_events
        events = (await conn.execute(sa.select(
            event.c.event_type, event.c.occurred_at, event.c.detail,
        ).where(event.c.material_id == mid).order_by(event.c.event_id))).all()
    assert row is not None
    approvals = [e for e in events if e.event_type == "semantic_review_approved"]
    summary = {"slot": slot + 1, "case": case, "status": outcome, "repair_evidence": repairs,
               "events": [e.event_type for e in events]}
    if case == "disputed":
        print(json.dumps(summary))
        assert outcome == "rejected" and not approvals and repairs == [_ALTERNATIVE, _CONCESSION]
        assert (await client.post(
            f"{LEARNER}/runs/personalized/{mid}", headers={"Idempotency-Key": key}, json={}
        )).status_code >= 400
        return

    assert outcome == "ready", [(e.event_type, e.detail) for e in events if e.event_type != "generation_step"]
    assert len(approvals) == 1
    seconds = (approvals[0].occurred_at - row["created_at"]).total_seconds()
    assert 0 <= seconds <= 900
    bank = row["question_bank"]
    if case == "valid":
        assert repairs == [] and bank[slot]["correct_answer"] == "B"
    else:
        assert repairs == [_ALTERNATIVE] and bank[slot]["correct_answer"] == "C"
    for i, question in enumerate(bank):
        if i != slot:
            assert question["prompt"] == baseline.questions[i].stem
            assert question["correct_answer"] == baseline.questions[i].answer_option_id
            assert question["minimum_evidence"]["text_quote"] == baseline.questions[i].evidence_quote
    workspace = await _command(client, f"/runs/personalized/{mid}", f"{key}-start", {}, 201)
    served = workspace["material"]["question"]
    assert served["question_id"] == bank[0]["question_id"]
    assert "correct_answer" not in served
    await _finish_reading(client, workspace, key, source=personalized_learner_item(row),
                          grammar_answer=personalized_grammar_challenge(row).answer)
    run = workspace["run"]
    await _command(client, f"/runs/{run['workflow_run_id']}/advance", f"{key}-advance",
                   {"expected_version": run["version"]})
    (snapshot,) = await _snapshots(owner, run["workflow_run_id"])
    assert snapshot["is_correct"] is True
    assert snapshot["question"]["question_artifact_id"] == served["question_id"]
    assert snapshot["question"]["correct_option_id"] == bank[0]["correct_answer"]
    assert snapshot["answer_events"][-1]["question_artifact_id"] == served["question_id"]
    summary.update(publication_seconds=seconds, served_suffix=served["question_id"].split("_question_")[-1],
                   served_key=bank[0]["correct_answer"], served_type=bank[0]["question_type"],
                   served_tier=bank[0]["difficulty_tier"], served_quote=bank[0]["minimum_evidence"]["text_quote"],
                   submitted_correct=snapshot["is_correct"])
    print(json.dumps(summary))
