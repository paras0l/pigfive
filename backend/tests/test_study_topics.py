import json

import pytest
from pigfive.integrations.obsidian import study_topics
from pigfive.integrations.obsidian.library_folders import library_asset_kind
from pigfive.integrations.obsidian.study_excerpts import study_blocks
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


def test_study_blocks_keep_note_text_and_skip_flashcard_scaffolding():
    source = (
        "# organic\n"
        "## 核心含义\n"
        "- 有机的\n"
        "## 我的例句\n"
        "> [!binn-example] 我的例句\n"
        "> The farmer grows organic vegetables.\n"
        "## 闪卡\n"
        "> [!binn-prompt] 单词回忆\n"
        "> # organic\n"
        "> 先说出核心含义，再回忆一个搭配或例句。\n"  # noqa: RUF001
        "?\n---\n"
        "> ![[#发音]]\n"
        "organic 的核心含义是什么？::![[#核心含义]]\n"  # noqa: RUF001
        "## 关联\n"
        "- [[Notes/Review guide|使用指南]]\n"
        "%% Obsidian-only comment %%\n"
    )
    blocks = study_blocks(source)
    assert [(heading, quote) for _, heading, quote in blocks] == [
        ("核心含义", "有机的"),
        ("我的例句", "The farmer grows organic vegetables."),
    ]
    assert all(source[start : start + len(quote)] == quote for start, _, quote in blocks)


@pytest.mark.parametrize(
    ("path", "kind", "expected"),
    [
        ("BinnAgentX/02-Grammar/虚拟语气.md", "reading_skill", "grammar"),
        ("BinnAgentX/02-Grammar/子目录/笔记.md", "writing_skill", "grammar"),
        ("BinnAgentX/03-Reading/练习.md", "exam_skill", "exam_skill"),
        ("BinnAgentX/04-Writing/复习.md", "reading_skill", "writing_expression"),
        ("BinnAgentX/02-Grammar-backup/笔记.md", "reading_skill", "reading_skill"),
        ("My Notes/笔记.md", "vocabulary", "vocabulary"),
    ],
)
def test_managed_directories_define_asset_categories(path, kind, expected):
    assert library_asset_kind(path, kind) == expected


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
