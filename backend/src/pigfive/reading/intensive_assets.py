"""Archive a completed intensive reading submission as a learning asset."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pigfive.integrations.obsidian.learning_asset_service import save_task_asset_snapshot
from pigfive.reading.sentence_notes import (
    SENTENCE_ROLE_LABELS,
    restore_sentence_notes,
    sentence_structure_markdown,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection

    from pigfive.agent.runtime.model import AnnotationAnalysisRequest
    from pigfive.reading.schemas import AnnotationAnalysisView


async def archive_intensive_reading(
    connection: AsyncConnection,
    *,
    learner_id: str,
    source_title: str | None,
    request: AnnotationAnalysisRequest,
    result: AnnotationAnalysisView,
) -> None:
    original = request.selected_text
    lines = ["## 原句", "", *(f"> {line}" for line in original.splitlines())]
    if request.learner_translation:
        lines.extend(("", "## 我的译文", "", request.learner_translation))
    if request.learner_component_marks:
        lines.extend(("", "## 我的句子成分标注"))
        lines.extend(
            f"- {SENTENCE_ROLE_LABELS[role]} **{quote}**"
            for role, _, _, quote in request.learner_component_marks
        )
    if result.translation:
        lines.extend(("", "## 参考译文", "", result.translation))
    notes = result.sentence_notes or restore_sentence_notes(original, result)
    if notes is not None:
        lines.extend(("", *sentence_structure_markdown(notes)))
    else:
        _add_list(lines, "结构拆解", result.grammar_structure)
    for title, insights in (
        ("相关语法", result.grammar_points if notes is None or not notes.grammar_points else []),
        ("常用搭配", result.collocations),
        ("熟词生义", result.familiar_word_senses),
    ):
        _add_list(lines, title, [f"**{item.text_quote}** {item.explanation}" for item in insights])
    if review := result.translation_review:
        lines.extend(("", "## 译文反馈", "", review.summary))
        lines.extend(f"- {strength}" for strength in review.strengths)
        for issue in review.issues:
            lines.extend(("", f"### {issue.source_quote}", "", issue.explanation))
            if issue.learner_excerpt:
                lines.append(f"- **我的译文** {issue.learner_excerpt}")
            lines.append(f"- **修改建议** {issue.suggestion}")
    if result.knowledge_cards:
        lines.extend(("", "## 知识卡片"))
        for card in result.knowledge_cards:
            lines.extend(
                (
                    "",
                    f"### {card.title}",
                    "",
                    f"> {card.source_quote}",
                    "",
                    card.rule,
                    "",
                    card.explanation,
                    "",
                    f"- **自查** {card.check_question}",
                )
            )
    if result.next_check:
        lines.extend(("", "## 下一步自查", "", result.next_check))
    await save_task_asset_snapshot(
        connection,
        learner_id=learner_id,
        task_id=request.task_id,
        snapshot_key=f"intensive:{result.analysis_id}",
        label="整句精读",
        source_title=source_title,
        title_detail=original,
        content="\n".join(lines),
        now=datetime.now(UTC),
    )


def _add_list(lines: list[str], title: str, items: list[str]) -> None:
    if items:
        lines.extend(("", f"## {title}", *(f"- {item}" for item in items)))
