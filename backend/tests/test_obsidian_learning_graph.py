from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pigfive.integrations.obsidian import learning_graph_extract as extraction
from pigfive.integrations.obsidian.learning_graph import (
    Evidence,
    GraphBuilder,
    Kind,
    RawRecord,
    Relation,
    SourceKind,
    causal_expressions,
)
from pigfive.integrations.obsidian.learning_graph_practice import practice_history
from pigfive.integrations.obsidian.learning_graph_sources import _reading_errors
from pigfive.integrations.obsidian.learning_graph_vault import (
    INDEX,
    PRACTICE_FOLDER,
    lock_vault,
    publish,
    read_state,
    render_vault,
)


def _article(key: str, text: str) -> RawRecord:
    return RawRecord(
        SourceKind.ARTICLE,
        key,
        key,
        text,
        datetime(2026, 11, 30, tzinfo=UTC),
        "test",
        {"paragraphs": [{"text": text}], "snapshot": {"content_version_id": key}},
        article_key=key,
    )


def test_query_requires_the_same_anchored_occurrence_at_each_hop() -> None:
    temporal = _article("time", "Since Tuesday, the store has been closed.")
    causal = _article("cause", "The store was closed, since a pipe had burst.")
    builder = GraphBuilder([temporal, causal])
    word = builder.node(Kind.WORD, "since", "since")
    function = builder.node(Kind.FUNCTION, "cause", "Cause")
    for record in [temporal, causal]:
        evidence = Evidence(record=record.id, start=0, quote=record.text, method="model")
        article = builder.node(Kind.ARTICLE, record.source_id, record.title)
        builder.edge(Relation.CONTAINS, article, word, evidence)
        if record is causal:
            builder.edge(Relation.MARKS_FUNCTION, word, function, evidence)
    with pytest.raises(ValueError, match="Invalid endpoints"):
        builder.edge(Relation.COLLOCATES_WITH, word, function, evidence)
    with pytest.raises(ValueError, match="does not match"):
        builder.edge(
            Relation.MARKS_FUNCTION, word, function, evidence.model_copy(update={"start": 1})
        )
    graph = builder.build()
    assert not causal_expressions(graph, graph.for_article("time"))
    [match] = causal_expressions(graph, graph.for_article("cause"))
    assert match.evidence.quote == causal.text
    assert [step.relation for step in match.path] == [Relation.CONTAINS, Relation.MARKS_FUNCTION]


@pytest.mark.asyncio
async def test_invalid_model_spans_are_discarded_and_valid_suggestions_reused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = _article("decision", "They made a decision because the shop closed.")
    calls = []

    async def fake_extract(*args: object) -> extraction.Extraction:
        calls.append(args)
        return extraction.Extraction(
            mentions=(
                extraction.Mention(
                    block=0, form="made a decision", quote=article.text, head="made"
                ),
                extraction.Mention(block=0, form="unicorn", quote=article.text),
                extraction.Mention(block=1, form="shop", quote=article.text),
                extraction.Mention(block=0, form="closed", quote="Invented source quote."),
            )
        )

    monkeypatch.setattr(extraction, "_extract", fake_extract)
    first = await extraction.compile_graph(
        [article], cache={}, ollama_url="http://localhost:11434", model="test", timeout=10,
    )
    second = await extraction.compile_graph(
        [article], cache=first.cache, ollama_url="http://localhost:11434", model="test", timeout=10,
    )
    assert len(calls) == 1
    assert second.graph == first.graph
    assert set(first.graph.nodes) == {
        "Article:decision",
        "Word:make",
        "Phrase:make a decision",
        "Word:because",
        "Clause:clause.adverbial.cause.because.v1",
        "Function:cause",
    }


def test_reading_errors_preserve_wrong_answer_even_if_later_corrected() -> None:
    question = {
        "question_id": "q1",
        "prompt": "What caused the flood?",
        "correct_answer": "B",
        "options": [{"option_id": "A", "text": "A rock."}, {"option_id": "B", "text": "Rain."}],
    }
    selected = datetime(2026, 11, 30, tzinfo=UTC)
    events = [
        {
            "attempt_version_id": f"attempt_{option}",
            "selected_option_id": option,
            "occurred_at": selected.isoformat(),
        }
        for option in ["A", "B", "not-a-valid-option"]
    ]
    snapshot = {
        "question": {"question_artifact_id": "q1", "correct_option_id": "B"},
        "answer_events": events,
        "task_id": "task",
        "content_version_id": "v1",
        "snapshot_id": "snapshot",
    }
    answer = {"task_id": "task", "text": " A. My original answer. \n"}
    [error] = _reading_errors({"main_question": question}, snapshot, {"attempt_A": answer})
    assert error.kind is SourceKind.ERROR
    assert error.text == answer["text"]
    assert error.occurred_at == selected
    assert error.payload["question"] == question
    assert _reading_errors({"main_question": question}, {**snapshot, "answer_events": []}, {}) == []


@pytest.mark.asyncio
async def test_practice_pack_publishes_verified_pages_and_preserves_edits(tmp_path: Path) -> None:
    zone = ZoneInfo("America/Los_Angeles")
    history = practice_history("learner_test", "Test", date(2026, 9, 28), zone)
    compiled = await extraction.compile_graph(
        history.records, cache={}, ollama_url=None, model="", timeout=1
    )
    graph = compiled.graph
    files, report = render_vault(history, compiled, zone, None)
    assert report["simulated"] is True
    assert report["coverage"]["active_days"] == 63
    assert report["coverage"]["active_weeks"] == 9
    assert report["counts"] == {"article": 24, "error": 24, "vocabulary": 72, "review": 39}
    records = {record.id: record for record in history.records}
    for edge in graph.edges:
        for evidence in edge.evidence:
            assert records[evidence.record].text[evidence.start : evidence.end] == evidence.quote

    article = graph.for_article("The Rain Garden at Number Twelve")
    assert [(hit.expression.key, len(hit.path)) for hit in causal_expressions(graph, article)] == [
        ("because", 3),
        ("therefore", 2),
    ]
    rehearsal = graph.for_article("practice-reading-04")
    assert any(
        hit.expression.key == "so ... that" and len(hit.path) == 3
        for hit in causal_expressions(graph, rehearsal)
    )
    assert {"Word:pollutant", "Word:pollute", "Word:pollution"} <= set(
        next(group for group in compiled.communities if "Word:pollution" in group)
    )
    assert (
        len(
            [
                edge
                for edge in graph.edges
                if edge.source == "Word:make" and edge.relation is Relation.COLLOCATES_WITH
            ]
        )
        == 6
    )
    assert "wiki/Word/effect|effect" in files["wiki/Word/affect.md"]
    assert "wiki/Word/affect|affect" in files["wiki/Word/effect.md"]
    for path, body in files.items():
        if path.endswith(".md"):
            assert "pigfive_origin: simulated_practice" in body
            assert "pigfive_sync: false" in body

    (tmp_path / ".obsidian").mkdir()
    with lock_vault(tmp_path, PRACTICE_FOLDER) as root:
        assert publish(tmp_path, root, {}, files)
        state = read_state(root)
        assert state["files"][INDEX] == sha256((root / INDEX).read_bytes()).hexdigest()
        assert not publish(tmp_path, root, state, files)
        (root / INDEX).write_text("My own notes", encoding="utf-8")
        with pytest.raises(ValueError, match=INDEX):
            publish(tmp_path, root, state, files)
        assert (root / INDEX).read_text(encoding="utf-8") == "My own notes"
