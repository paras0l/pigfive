import json

import pytest
from pigfive.integrations.obsidian import study_topics
from pigfive.integrations.obsidian.study_publication import study_blocks
from pydantic_ai.models.test import TestModel as PydanticTestModel


def test_offsets_recover_exact_quotes_after_markdown_and_inline_review_metadata():
    source = (
        "---\r\ntitle: private\r\n---\r\n# 用法\n```txt\ninternal\n```\n"
        "  左侧 <!--SR:!2026-09-01,3,235--> right\n" + "词" * 980
    )
    blocks = study_blocks(source)
    assert [s for _, _, s in blocks[:2]] == ["左侧", "right"]
    assert all(
        heading == "用法" and source[start : start + len(quote)] == quote and len(quote) <= 700
        for start, heading, quote in blocks
    )
    assert "".join(quote for _, _, quote in blocks[2:]) == "词" * 980


@pytest.mark.asyncio
@pytest.mark.parametrize("ref", ["r1", "unknown"])
async def test_topic_structured_model_requires_citations_from_its_own_input(monkeypatch, ref):
    source = study_topics.TopicSource(
        ref="r1",
        title="订正",
        quote="Although signals concession.",
        source_revision_id="v1",
        source_key="Notes/a.md",
        uri=None,
        start_offset=0,
        grant_version=1,
    )
    reply = json.dumps({"points": [{"text": "Although 引出让步。", "refs": [ref]}]})
    model = PydanticTestModel(custom_output_text=reply)
    monkeypatch.setattr(study_topics, "model_from_settings", lambda _: model)

    async def no_usage(**kwargs):
        return None

    monkeypatch.setattr(study_topics, "ensure_model_usage_available", no_usage)
    monkeypatch.setattr(study_topics, "record_model_usage", no_usage)
    if ref == "unknown":
        with pytest.raises(ValueError, match="topic_citation_unknown"):
            await study_topics.synthesize_topic("让步", [source])
    else:
        points, mode = await study_topics.synthesize_topic("让步", [source])
        assert mode == "synthesis" and points[0].refs == ["r1"]
