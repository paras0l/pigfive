"""Reproduce archived A2 routing and D-Q1 blind-review coverage without services."""

import asyncio
import json
import re
from pathlib import Path
from unittest.mock import patch

from pigfive.agent.agents.content_reviewer import ContentReviewResult
from pigfive.agent.workflows import personalized_graph as graph
from pigfive.agent.workflows.personalized_model_outputs import BlindQuestionReviewsOutput

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / "evals/english-ii/测试记录"


def check_a2() -> None:
    trace = json.loads((ARCHIVE / "qwen_20261127/A2-轨迹.json").read_text(encoding="utf-8"))
    first = next(item for item in trace["semantic_reviews"] if item["revision"] == 0)
    review = ContentReviewResult.model_validate({k: v for k, v in first.items() if k != "revision"})
    paths = {issue.field_path for issue in review.issues}
    assert {"paragraphs.personalized_p_02.text", "question_bank[1].evidence_quote"} <= paths
    assert graph._review_repair_scope(review) == "question_bank"
    article_only = review.model_copy(update={"issues": [i for i in review.issues if i.field_path.startswith("paragraphs.")]})
    assert graph._review_repair_scope(article_only) == "article"
    assert [
        event["detail"]["scope"] for event in trace["events"]
        if event["event_type"] == "semantic_repair_completed"
    ] == ["question_bank", "question_bank"]
    print("A2: both archived repairs and current mixed-issue router select question_bank; article-only control selects article.")


def load_d() -> tuple[ContentReviewResult, dict]:
    report = (ARCHIVE / "AI材料实录.md").read_text(encoding="utf-8")
    section = report.split("## D ·", 1)[1]
    first = section.split("### 阅读题与证据", 1)[1].split("**2.", 1)[0]
    prompt = re.search(r"\*\*1\. (.+?)\*\*", first).group(1)
    options = [{"option_id": k, "text": v} for k, v in re.findall(r"^- ([A-C])\. (.+)$", first, re.M)]
    correct = re.search(r"系统答案 ([A-C])", first).group(1)
    quote = re.search(r"^> (.+)$", first, re.M).group(1)
    assert correct == "A" and "many customers" in quote and "most customers" in options[0]["text"]
    candidate = {
        "paragraphs": [{"paragraph_id": "p1", "text": quote}],
        "question_bank": [{"evidence_paragraph": "p1", "evidence_quote": quote, "prompt": prompt,
                           "options": options, "correct_answer": correct}],
    }
    scores = dict.fromkeys(
        ["factual_coherence", "answerability", "evidence_grounding", "difficulty_alignment",
         "question_diversity", "hint_progression", "language_quality"], 4,
    )
    approved = ContentReviewResult.model_validate({
        "verdict": "approve", "scores": scores, "issues": [],
        "summary": "Controlled whole-package approval for blind-gate isolation.",
        "limitations": ["Synthetic approval scores; not historical scores."],
    })
    return approved, candidate


class FixedBlindReviewer:
    # Hand-labeled support for this single quoted-sentence minimal pair.
    def __init__(self) -> None:
        self.calls = 0

    async def blind_review_questions(self, inputs: list[dict]) -> BlindQuestionReviewsOutput:
        self.calls += 1
        (item,) = inputs
        assert "correct_answer" not in item and "answer_option_id" not in item
        first = item["options"][0]["text"]
        supported = ["A"] if "many customers" in first else []
        return BlindQuestionReviewsOutput.model_validate({"questions": [{
            "question_index": item["question_index"],
            "supported_option_ids": supported,
            "reason": "The cited wording does not assert a majority." if not supported else "The revised quantity matches the cited wording.",
        }]})


async def check_d() -> None:
    approved, candidate = load_d()
    blind = FixedBlindReviewer()
    with patch.object(graph, "personalized_assessment_adapter", return_value=blind):
        skipped = await graph._blind_check_reviewed_questions(approved, candidate, repaired_indices=[])
        assert skipped.passes_release_gate() and blind.calls == 0
        wrong = await graph._blind_check_reviewed_questions(approved, candidate, repaired_indices=[0])
        assert not wrong.passes_release_gate() and wrong.issues[0].field_path == "question_bank[0].correct_answer"
        option = candidate["question_bank"][0]["options"][0]
        option["text"] = option["text"].replace("most customers", "many customers", 1)
        corrected = await graph._blind_check_reviewed_questions(approved, candidate, repaired_indices=[0])
        assert corrected.passes_release_gate() and blind.calls == 2
    print("D Q1: unflagged case bypasses blind reviewer; when scheduled, fixed labels block 'most' and pass 'many'.")


if __name__ == "__main__":
    check_a2()
    asyncio.run(check_d())
