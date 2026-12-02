"""Editorially checked discourse pilot materials and question identities."""

# ruff: noqa: RUF001

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from pydantic import BaseModel

PILOT_VERSION = "discourse-pilot-v1"
CONCESSION = "clause.adverbial.concession.although.v1"
CAUSE = "clause.adverbial.cause.because.v1"
MAIN_CLAUSE = "clause.main.finite.v1"
BOUNDARY = "evidence_boundary"
SCOPE_ERROR = "scope_expanded"
RELATION_ERROR = "concession_as_cause"


@dataclass(frozen=True)
class Point:
    title: str
    can_do: str
    related: tuple[str, ...] = ()


POINTS = {
    MAIN_CLAUSE: Point("主句主张定位", "从句中找出主要陈述"),
    CAUSE: Point("原因关系", "判断 because 所引出的理由", (MAIN_CLAUSE, CONCESSION)),
    CONCESSION: Point("让步关系", "识别 although 表达的让步", (MAIN_CLAUSE, CAUSE)),
    BOUNDARY: Point("证据范围", "判断结论是否超出原文支持范围"),
}

ERROR_LABELS = {
    SCOPE_ERROR: "扩大了原文支持的范围",
    RELATION_ERROR: "把让步判断成了原因",
    "cause_as_concession": "把原因判断成了让步",
    "subordinate_as_main": "把从句判断成了主句",
    "needed_hint": "需要提示才答对",
}


class Article(BaseModel):
    key: str
    title: str
    paragraphs: list[str]
    evidence_quote: str
    grammar_sentence: str
    options: tuple[str, str]
    correct: str
    explanation: str

    @property
    def reading_item_id(self) -> str:
        return f"{PILOT_VERSION}:{self.key}:scope"

    @property
    def grammar_item_id(self) -> str:
        return f"{PILOT_VERSION}:{self.key}:concession"


@cache
def articles() -> dict[str, Article]:
    source_root = Path(__file__).resolve().parents[3] / "resources"
    packaged_root = Path(__file__).resolve().parents[1] / "resources"
    path = source_root / "learner_assessment" / "pilot-v1.json"
    if not path.is_file():
        path = packaged_root / "learner_assessment" / "pilot-v1.json"
    items = [Article.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8"))]
    return {item.key: item for item in items}


@dataclass(frozen=True)
class ShortQuestion:
    item_id: str
    point_id: str
    prompt: str
    options: tuple[str, str]
    answer: str
    error_key: str
    explanation: str


SHORT_QUESTIONS = {
    item.item_id: item
    for item in (
        ShortQuestion(
            "concession-library-v1",
            CONCESSION,
            "有人以为阅览室安静就用不上延长开放。___ the room was quiet, "
            "the later closing time helped shift workers. 选出连接词。",
            ("Although", "Because"),
            "A",
            RELATION_ERROR,
            "后句说明延时仍有帮助，推翻了前半句引出的预期。",
        ),
        ShortQuestion(
            "concession-beans-v1",
            CONCESSION,
            "园丁以为不会念本地名字的人难以选对种子。"
            "___ the newcomer could not pronounce the name, she chose a suitable packet. "
            "选出连接词。",
            ("Because", "Although"),
            "B",
            RELATION_ERROR,
            "不会念名字本来可能妨碍选种，结果仍选对了，这里有让步关系。",
        ),
        ShortQuestion(
            "main-library-v1",
            MAIN_CLAUSE,
            "___ the room was quiet, the later closing time helped shift workers. "
            "哪一部分是主要陈述？",
            ("The room was quiet.", "The later closing time helped shift workers."),
            "B",
            "subordinate_as_main",
            "Although 引出的分句提供背景，后半句是主句。",
        ),
        ShortQuestion(
            "main-map-v1",
            MAIN_CLAUSE,
            "The driver found the new stop, although the map was out of date. 哪一部分是主要陈述？",
            ("The driver found the new stop.", "The map was out of date."),
            "A",
            "subordinate_as_main",
            "主要陈述是司机找到了新车站，地图过时是让步从句。",
        ),
        ShortQuestion(
            "cause-label-v1",
            CAUSE,
            "招牌褪色，所以店主换掉它。___ the sign had faded, the owner replaced it. 选出连接词。",
            ("Because", "Although"),
            "A",
            "cause_as_concession",
            "招牌褪色是更换招牌的理由。",
        ),
        ShortQuestion(
            "cause-drain-v1",
            CAUSE,
            "排水管堵住导致花坛积水。The bed flooded ___ the drain was blocked. 选出连接词。",
            ("although", "because"),
            "B",
            "cause_as_concession",
            "排水管堵塞是积水的原因。",
        ),
        ShortQuestion(
            "boundary-tickets-v1",
            BOUNDARY,
            "A survey found that many evening riders felt safer after the lights were installed. "
            "根据这句话，哪项有依据？",
            ("大多数晚间乘客感觉更安全。", "许多晚间乘客感觉更安全。"),
            "B",
            SCOPE_ERROR,
            "Many 表示人数多，句子未给出所占比例。",
        ),
        ShortQuestion(
            "boundary-volunteers-v1",
            BOUNDARY,
            "The log showed that the four volunteers on duty had used the new checklist. "
            "根据记录，哪项有依据？",
            ("当班的四位志愿者用过清单。", "所有志愿者都用过清单。"),
            "A",
            SCOPE_ERROR,
            "记录只涉及当班的四位志愿者。",
        ),
    )
}


def item_titles() -> dict[str, str]:
    return {
        **{
            item.item_id: f"短测 · {POINTS[item.point_id].title} · {item.item_id}"
            for item in SHORT_QUESTIONS.values()
        },
        **{item.reading_item_id: f"{item.title} · 证据范围" for item in articles().values()},
        **{item.grammar_item_id: f"{item.title} · 让步关系" for item in articles().values()},
    }
