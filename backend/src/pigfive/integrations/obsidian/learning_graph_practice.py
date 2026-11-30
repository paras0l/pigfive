"""Build the explicitly simulated, nine-week Obsidian practice pack."""

# ruff: noqa: RUF001

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from pigfive.integrations.obsidian.learning_graph import (
    PRACTICE_ORIGIN,
    GraphValue,
    RawRecord,
    SourceKind,
)
from pigfive.integrations.obsidian.learning_graph_sources import History
from pigfive.settings import RESOURCE_ROOT

PRACTICE_DAYS = 63


class Lesson(GraphValue):
    title: str
    paragraphs: tuple[str, ...] = Field(min_length=2)
    words: tuple[tuple[str, str], ...] = Field(min_length=3, max_length=3)
    extra_words: tuple[str, ...] = ()
    phrases: tuple[tuple[str, str], ...] = ()
    derived: tuple[tuple[str, str], ...] = ()
    question: tuple[str, str, str]
    evidence_quote: str = Field(min_length=6, max_length=600)
    correction: str


class Pack(GraphValue):
    schema_version: Literal["pigfive-practice-pack/v1"] = Field(alias="schema")
    lessons: tuple[Lesson, ...] = Field(min_length=24, max_length=24)


def practice_history(learner_id: str, nickname: str, start: date, zone: ZoneInfo) -> History:
    pack = Pack.model_validate_json(
        (RESOURCE_ROOT / "learning-graph" / "practice-pack.json").read_bytes()
    )
    lessons = {
        index * (PRACTICE_DAYS - 1) // (len(pack.lessons) - 1): (index + 1, lesson)
        for index, lesson in enumerate(pack.lessons)
    }
    records: list[RawRecord] = []
    previous: list[tuple[int, int, Lesson]] = []
    for day in range(PRACTICE_DAYS):
        when = datetime.combine(start + timedelta(days=day), time(19), tzinfo=zone)
        if day in lessons:
            index, lesson = lessons[day]
            records.extend(_study_lesson(index, lesson, when))
            previous.append((day, index, lesson))
        else:
            spaced = next((item for item in reversed(previous) if item[0] <= day - 7), None)
            _, index, lesson = spaced if day % 2 and spaced else previous[-1]
            terms = "、".join(term for term, _ in lesson.words)
            prompt = (
                f"先凭记忆说出 {terms} 在文中的意思。动笔重答原题并写出支持答案的一句英文，"
                "再打开原文和订正核对。"
            )
            records.append(
                RawRecord(
                    SourceKind.REVIEW,
                    f"practice-review-{day + 1:02}",
                    f"复习《{lesson.title}》",
                    prompt,
                    when,
                    PRACTICE_ORIGIN,
                    {
                        "reading": f"practice-reading-{index:02}",
                        "exercise_day": day + 1,
                        "prompt": lesson.question[0],
                    },
                    article_key=f"practice-reading-{index:02}",
                )
            )
    return History(learner_id, nickname, records, [], simulated=True)


def _study_lesson(index: int, lesson: Lesson, when: datetime) -> list[RawRecord]:
    version = f"practice-reading-{index:02}"
    paragraphs = [
        {"paragraph_id": f"{version}-p{number}", "text": paragraph}
        for number, paragraph in enumerate(lesson.paragraphs, start=1)
    ]
    prompt, wrong, right = lesson.question
    correct, selected = ("B", "A") if index % 2 else ("A", "B")
    options = sorted(
        [{"option_id": correct, "text": right}, {"option_id": selected, "text": wrong}],
        key=lambda option: option["option_id"],
    )
    answered_at = when + timedelta(minutes=8)
    event = {
        "attempt_version_id": f"{version}-attempt",
        "selected_option_id": selected,
        "occurred_at": answered_at.isoformat(),
        "simulated": True,
    }
    article = RawRecord(
        SourceKind.ARTICLE,
        version,
        lesson.title,
        "\n\n".join(lesson.paragraphs),
        when,
        PRACTICE_ORIGIN,
        {
            "paragraphs": paragraphs,
            "snapshot": {"content_version_id": version, "answer_events": [event]},
            "terms": [(term, None) for term, _ in lesson.words]
            + [(term, None) for term in lesson.extra_words]
            + list(lesson.phrases),
            "derived": lesson.derived,
        },
        article_key=version,
    )
    records = [
        article,
        RawRecord(
            SourceKind.ERROR,
            f"{version}-error",
            prompt,
            wrong,
            answered_at,
            PRACTICE_ORIGIN,
            {
                "question": {
                    "question_id": f"{version}-q1",
                    "prompt": prompt,
                    "options": options,
                    "correct_answer": correct,
                    "evidence_quote": lesson.evidence_quote,
                },
                "answer_event": event,
                "correction": lesson.correction,
            },
            article_key=version,
        ),
    ]
    for number, (word, meaning) in enumerate(lesson.words, start=1):
        records.append(
            RawRecord(
                SourceKind.VOCABULARY,
                f"{version}-vocab-{number}",
                word,
                word,
                answered_at,
                PRACTICE_ORIGIN,
                {
                    "headword": word,
                    "meaning": meaning,
                    "learning_count": 1,
                    "last_learned_at": answered_at,
                },
                article_key=version,
            )
        )
    return records
