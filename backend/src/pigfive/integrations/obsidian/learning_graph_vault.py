"""Render and publish a reproducible graph inside a paired Obsidian vault."""

# ruff: noqa: RUF001

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pigfive.integrations.obsidian.learning_graph import (
    ENDPOINTS,
    PRACTICE_ORIGIN,
    SCHEMA,
    Evidence,
    Kind,
    LearningGraph,
    RawRecord,
    Relation,
    SourceKind,
    causal_expressions,
)
from pigfive.integrations.obsidian.learning_graph_extract import Compilation
from pigfive.integrations.obsidian.learning_graph_sources import History
from pigfive.integrations.obsidian.wiki_paths import WIKI_INDEX, WIKI_ROOT

GRAPH_FOLDER = "PigFive 学习图谱"
PRACTICE_FOLDER = "PigFive 两个月练习包"
INDEX = "开始.md"
STATE = "graph.json"
_FRONTMATTER = f'---\npigfive_sync: false\npigfive_schema: "{SCHEMA}"\n---\n\n'
_RELATION_LABELS = {
    Relation.CONTAINS: ("文章中的表达", "出现于"),
    Relation.COLLOCATES_WITH: ("搭配", "搭配核心词"),
    Relation.DERIVED_FROM: ("派生自", "派生词"),
    Relation.CONFUSABLE_WITH: ("易混词", "易混词"),
    Relation.BELONGS_TO_CLAUSE: ("所属从句", "从句标记"),
    Relation.MARKS_FUNCTION: ("语篇功能", "相关表达与从句"),
    Relation.ERROR_ON: ("所在文章", "已记录错题"),
    Relation.ERROR_ABOUT: ("涉及从句", "已记录错题"),
}
_SOURCE_LABELS = {
    SourceKind.ARTICLE: "阅读原文",
    SourceKind.ERROR: "错题",
    SourceKind.VOCABULARY: "词汇学习状态",
    SourceKind.ANNOTATION: "阅读批注",
    SourceKind.CAPTURE: "主动保存原稿",
    SourceKind.NOTE: "已同步本地笔记",
    SourceKind.REVIEW: "间隔复习",
}


def _slug(text: str) -> str:
    return re.sub(r"[^\w-]+", "-", text.lower()).strip("-")[:55] or "record"


def _plain(text: str) -> str:
    return re.sub(r"([\\\[\]<>\x60*_~])", r"\\\1", " ".join(text.split()))


def _link(folder: str, path: str, label: str) -> str:
    alias = re.sub(r"[\[\]|]", "", " ".join(label.split()))
    return f"[[{folder}/{path.removesuffix('.md')}|{alias}]]"


def _page(title: str, lines: list[str], *, simulated: bool = False) -> str:
    frontmatter, notice = _FRONTMATTER, ""
    if simulated:
        frontmatter = frontmatter.replace(
            "pigfive_sync: false", "pigfive_sync: false\npigfive_origin: simulated_practice"
        )
        notice = "> 模拟学习记录 · 原创练习素材\n\n"
    return frontmatter + f"# {_plain(title)}\n\n" + notice + "\n".join(lines).rstrip() + "\n"


def _json(value: object) -> str:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=lambda obj: obj.isoformat() if isinstance(obj, (date, datetime)) else str(obj),
        )
        + "\n"
    )


def _literal(content: str) -> str:
    marker = chr(96)
    fence = marker * max(3, 1 + max((len(run) for run in re.findall(r"\x60+", content)), default=0))
    return fence + "\n" + content + "\n" + fence


def _raw_page(record: RawRecord, local_time: datetime, article_link: str | None) -> str:
    lines = [
        f"- 记录时间 {local_time.isoformat()}",
        f"- 来源：{record.origin}",
        f"- 原始 ID：{record.source_id}",
    ]
    if article_link:
        lines.append(f"- 阅读 Wiki　{article_link}")
    detail = record.payload
    if record.kind is SourceKind.ARTICLE:
        snapshot = detail.get("snapshot")
        lines.append(
            f"- 材料版本：{record.article_key or detail['snapshot']['content_version_id']}"
        )
        if snapshot is not None:
            lines.append(f"- 作答记录：{len(snapshot.get('answer_events', []))} 条")
        else:
            lines.append("- 归档依据：该版本上的阅读批注或错题")
    elif record.kind is SourceKind.VOCABULARY:
        lines.append(f"- 记录学习次数：{detail['learning_count']}")
        if meaning := detail.get("meaning"):
            lines.append(f"- 本篇义：{_plain(meaning)}")
    elif record.kind is SourceKind.ANNOTATION:
        lines.extend(["", "## 学习者批注", "", _literal(detail["user_explanation"])])
    elif record.kind is SourceKind.NOTE:
        lines.append(f"- Vault 来源路径：{_plain(detail['source_key'])}")
        if visibility := detail.get("visibility"):
            lines.append(f"- 记录范围：{visibility}")
    elif record.kind is SourceKind.ERROR:
        if "question" in detail:
            lines.extend(["", "## 原题选项", ""])
            for option in detail["question"]["options"]:
                lines.append(f"- {option['option_id']}. {_plain(option['text'])}")
            lines.append(f"- 正确项：{detail['question']['correct_answer']}")
            lines.append(f"- 所选项：{detail['answer_event']['selected_option_id']}")
            if correction := detail.get("correction"):
                lines.extend(["", "## 订正", "", _plain(correction)])
        else:
            mistake = detail["payload"]
            lines.extend(
                ["", "## 题目提供的文本", "", _literal(mistake["challenge"]["incorrect_text"])]
            )
            if mistake["challenge"]["options"]:
                lines.extend(
                    f"- {item['option_id']}. {_plain(item['text'])}"
                    for item in mistake["challenge"]["options"]
                )
            lines.extend(["", "## 参考答案", "", _literal(mistake["answer_text"])])
    rendered = record.text if record.kind is SourceKind.ARTICLE else _literal(record.text)
    lines.extend(["", "## 原文", "", rendered or "原版本未能还原，请查看同名 JSON 的证据快照。"])
    return _page(record.title, lines, simulated=record.origin == PRACTICE_ORIGIN)


def _coverage(records: list[RawRecord], zone: ZoneInfo) -> dict[str, Any]:
    days = {record.occurred_at.astimezone(zone).date() for record in records if record.activity}
    days.update(
        record.payload["last_learned_at"].astimezone(zone).date()
        for record in records
        if record.kind is SourceKind.VOCABULARY and record.activity
    )
    start, end = (min(days), max(days)) if days else (None, None)
    weeks = len({day.isocalendar()[:2] for day in days})
    span = (end - start).days + 1 if start is not None and end is not None else 0
    return {
        "from": start.isoformat() if start else None,
        "to": end.isoformat() if end else None,
        "active_days": len(days),
        "active_weeks": weeks,
        "span_days": span,
        "two_month_target_met": span >= 60 and weeks >= 8,
    }


def render_vault(
    history: History,
    compiled: Compilation,
    zone: ZoneInfo,
    model: str | None,
    *,
    plugin: bool = False,
) -> tuple[dict[str, str], dict[str, Any]]:
    graph = compiled.graph
    folder = PRACTICE_FOLDER if history.simulated else GRAPH_FOLDER
    if plugin:
        folder = WIKI_ROOT
    files: dict[str, str] = {}
    records = {record.id: record for record in history.records}
    raw_paths: dict[str, str] = {}
    article_records: dict[str, list[RawRecord]] = defaultdict(list)
    paths = {
        key: f"wiki/{node.kind}/{node.key}.md"
        if node.kind not in {Kind.ARTICLE, Kind.ERROR}
        else f"wiki/{node.kind}/{_slug(node.label)}-{sha256(key.encode()).hexdigest()[:12]}.md"
        for key, node in graph.nodes.items()
    }

    def nodelink(node_id: str) -> str:
        return _link(folder, paths[node_id], graph.nodes[node_id].label)

    for record in history.records:
        when = record.occurred_at.astimezone(zone)
        stem = f"raw/{record.kind}/{when.date()}-{_slug(record.title)}-{record.id}"
        path = stem + ".md"
        raw_paths[record.id] = path
        article_id = f"{Kind.ARTICLE}:{record.article_key}"
        files[path] = _raw_page(record, when, nodelink(article_id) if article_id in paths else None)
        files[stem + ".json"] = _json(
            {
                "source_id": record.source_id,
                "title": record.title,
                "kind": record.kind,
                "occurred_at": record.occurred_at,
                "origin": record.origin,
                "text": record.text,
                "text_sha256": sha256(record.text.encode()).hexdigest(),
                "payload": record.payload,
            }
        )
        if record.kind is SourceKind.ARTICLE and record.article_key:
            article_records[record.article_key].append(record)

    def rawlink(record_id: str) -> str:
        record = records[record_id]
        day = record.occurred_at.astimezone(zone).date()
        return _link(folder, raw_paths[record_id], f"{day} {_SOURCE_LABELS[record.kind]}")

    def citation(evidence: Evidence) -> str:
        return f"{rawlink(evidence.record)} · {evidence.start}–{evidence.end}"

    adjacency: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for edge in graph.edges:
        outward, inward = _RELATION_LABELS[edge.relation]
        adjacency[edge.source][outward].append(edge.target)
        adjacency[edge.target][inward].append(edge.source)

    community_links = []
    for members in compiled.communities:
        term_labels = [graph.nodes[node_id].label for node_id in members]
        title = " · ".join(term_labels[:4])
        key = sha256("\n".join(members).encode()).hexdigest()[:12]
        path = f"wiki/communities/{key}.md"
        files[path] = _page(
            title, [f"- {nodelink(member)}" for member in members], simulated=history.simulated
        )
        community_links.append(_link(folder, path, title))
        for member in members:
            adjacency[member]["Louvain 社区"].append(path)

    for node_id, node in graph.nodes.items():
        lines = [f"- 类型：{node.kind}", f"- 实体键：{_plain(node.key)}"]
        if node.kind is Kind.ARTICLE:
            lines.extend(["", "## 原始阅读记录", ""])
            lines.extend(f"- {rawlink(record.id)}" for record in article_records[node.key])
            lines.extend(["", "## 这篇阅读里有哪些因果表达？", ""])
            hits = causal_expressions(graph, node)
            if not hits:
                lines.append("当前图谱没有找到带本篇原文证据的因果路径。")
            for hit in hits:
                chain = " → ".join(nodelink(edge.target) for edge in hit.path)
                lines.extend(
                    [
                        f"- {chain} · {citation(hit.evidence)}",
                        f"  > {_plain(hit.evidence.quote)}",
                    ]
                )
        for section, neighbors in sorted(adjacency[node_id].items()):
            lines.extend(["", f"## {section}", ""])
            for neighbor in sorted(set(neighbors), key=str.casefold):
                link = (
                    _link(folder, neighbor, "同组词汇")
                    if section == "Louvain 社区"
                    else nodelink(neighbor)
                )
                lines.append(f"- {link}")
        if node.evidence:
            lines.extend(["", "## 原文证据", ""])
            seen: set[tuple[str, int, str]] = set()
            for evidence in node.evidence:
                evidence_key = (evidence.record, evidence.start, evidence.quote)
                if evidence_key not in seen:
                    lines.extend([f"- {citation(evidence)}", f"  > {_plain(evidence.quote)}"])
                    seen.add(evidence_key)
        files[paths[node_id]] = _page(node.label, lines, simulated=history.simulated)

    counts = Counter(record.kind for record in history.records)
    coverage = _coverage(history.records, zone)
    lines = [f"学习者 **{_plain(history.nickname)}**"]
    if plugin:
        lines.extend(
            [
                "",
                f"{_link(folder, 'schema.md', 'Schema')} · {_link(folder, 'log.md', '更新日志')}",
            ]
        )
    lines.extend(
        [
            "",
            "## 模拟排程与练习量" if history.simulated else "## 学习历史",
            "",
            f"- 活动日期 {coverage['from'] or '—'} 至 {coverage['to'] or '—'}（{zone.key}）",
            f"- {coverage['active_days']} 个活动日，{coverage['active_weeks']} 个有活动的周，"
            f"首末相隔 {coverage['span_days']} 个自然日（含首尾）",
            f"- 两个月目标：{'已达成' if coverage['two_month_target_met'] else '待补齐'}",
            "",
        ]
    )
    if plugin:
        calendar = [
            record
            for record in history.records
            if record.origin == PRACTICE_ORIGIN and record.kind is not SourceKind.NOTE
        ]
        if calendar:
            start = min(r.occurred_at for r in calendar).astimezone(zone).date()
            end = max(r.occurred_at for r in calendar).astimezone(zone).date()
            span = (end - start).days + 1
            lines.extend(
                [
                    "## 模拟练习",
                    "",
                    f"- {len(calendar)} 条练习记录，{start} 至 {end}，共 {span} 个自然日。",
                    "",
                ]
            )
    lines.extend(["## 原始记录", ""])
    for kind, label in _SOURCE_LABELS.items():
        if kind is SourceKind.REVIEW and not (history.simulated or plugin):
            continue
        lines.append(f"- {label} {counts[kind]} 条")
        for record in reversed(history.records):
            if record.kind is kind:
                lines.append(f"  - {rawlink(record.id)}　{_plain(record.title)}")
    if history.simulated:
        weeks: dict[str, list[RawRecord]] = defaultdict(list)
        for record in history.records:
            calendar = record.occurred_at.astimezone(zone).date().isocalendar()
            weeks[f"{calendar.year}-W{calendar.week:02}"].append(record)
        lines.extend(["", "## 按周练习", ""])
        for number, (week, items) in enumerate(weeks.items(), start=1):
            path = f"wiki/weeks/{week}.md"
            title = f"第 {number} 周 · {week}"
            files[path] = _page(
                title,
                [f"- {rawlink(item.id)}　{_plain(item.title)}" for item in items],
                simulated=True,
            )
            lines.append(f"- {_link(folder, path, title)}")
    lines.extend(["", "## 阅读与因果查询", ""])
    lines.extend(
        f"- {nodelink(node.id)} · {node.key}"
        for node in graph.nodes.values()
        if node.kind is Kind.ARTICLE
    )
    lines.extend(["", "## 词条与从句", ""])
    lines.extend(
        f"- {nodelink(node.id)}"
        for node in sorted(graph.nodes.values(), key=lambda item: (item.kind, item.label))
        if node.kind in {Kind.WORD, Kind.PHRASE, Kind.CLAUSE, Kind.ERROR}
    )
    lines.extend(["", "## Louvain 社区", ""])
    lines.extend(f"- {link}" for link in community_links)
    if not community_links:
        lines.append("目前没有可聚类的词汇关系。")
    if history.warnings or compiled.failed or compiled.pending:
        lines.extend(["", "## 待同步或处理", ""])
        lines.extend(f"- {_plain(warning)}" for warning in history.warnings)
        if compiled.failed:
            lines.append(f"- 本地模型有 {compiled.failed} 批待重试，规则抽取可用。")
        if compiled.pending:
            lines.append(f"- {compiled.pending} 批可继续通过本地模型提取。")
    files[WIKI_INDEX if plugin else INDEX] = _page(folder, lines, simulated=history.simulated)
    if plugin:
        files["schema.md"] = _wiki_schema()

    state = {
        "schema": SCHEMA,
        "learner_id": history.learner_id,
        "nickname": history.nickname,
        "simulated": history.simulated,
        "timezone": zone.key,
        "coverage": coverage,
        "counts": dict(counts),
        "model": model,
        "model_batches": len(compiled.cache),
        "failed_batches": compiled.failed,
        "pending_batches": compiled.pending,
        "warnings": history.warnings,
        "communities": compiled.communities,
        "raw_paths": raw_paths,
        "node_paths": paths,
        "graph": graph.model_dump(mode="json"),
        "cache": {}
        if plugin
        else {key: value.model_dump(mode="json") for key, value in compiled.cache.items()},
        "files": {path: sha256(text.encode()).hexdigest() for path, text in files.items()},
    }
    files[STATE] = _json(state)
    return files, state


def _wiki_schema() -> str:
    lines = [
        f"版本 `{SCHEMA}`",
        "",
        "## 存放规则",
        "",
        "- `raw/inbox/` 保存同步来的学习笔记，可在 Obsidian 编辑。",
        "- `raw/` 的其他子目录保存按来源生成的证据快照，JSON 保留原始文本。",
        "- `wiki/` 由 PigFive 生成，按实体记录关系和原文引用。",
        "- 本地笔记默认同步摘录。使用 `pigfive_study_full: true` 可为单篇启用正文。",
        "- 新关系必须符合下表，并能定位到记录编号和原文区间。",
        "",
        "## 实体和关系",
        "",
        "实体可为 " + "、".join(f"`{kind}`" for kind in Kind) + "。",
        "",
        "| 关系 | 起点 | 终点 |",
        "| --- | --- | --- |",
    ]
    for relation, (sources, targets) in ENDPOINTS.items():
        lines.append(
            f"| `{relation}` | {', '.join(sorted(sources))} | {', '.join(sorted(targets))} |"
        )
    lines.extend(
        [
            "",
            "## 查询",
            "",
            "因果表达沿文章、表达、从句和语篇功能关系遍历。每条结果使用本篇同一处原文作证。",
            "词汇社区按当前关系使用 Louvain 聚类。",
        ]
    )
    return _page("PigFive Wiki Schema", lines)


def read_state(root: Path) -> dict[str, Any]:
    if root.is_symlink() or (root / STATE).is_symlink():
        raise ValueError("图谱目录或清单不能是符号链接。")
    if not root.exists():
        return {}
    if not (root / STATE).is_file():
        raise ValueError("目录中已有文件，但缺少 PigFive 图谱清单。")
    data: dict[str, Any] = json.loads((root / STATE).read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA:
        raise ValueError("图谱清单版本不匹配。")
    return data


def _check_generated(root: Path, state: dict[str, Any]) -> None:
    known = state["files"]
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise ValueError(f"图谱目录含符号链接：{relative}")
        if path.is_dir() or relative == STATE or path.name == ".DS_Store":
            continue
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != known.get(relative):
            raise ValueError(f"图谱目录中有手动编辑或新增的文件：{relative}")


@contextmanager
def lock_vault(vault: Path, folder: str = GRAPH_FOLDER) -> Iterator[Path]:
    config = vault / ".obsidian"
    if not config.is_dir() or config.is_symlink():
        raise ValueError("请选择本机已配对的 Obsidian Vault。")
    root = vault / folder
    backup = _backup_path(vault, root)
    descriptor = os.open(
        config / ".pigfive-graph.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600
    )
    with os.fdopen(descriptor, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if backup.exists():
            _check_generated(backup, read_state(backup))
            if root.exists():
                shutil.rmtree(backup)
            else:
                backup.rename(root)
        yield root


def publish(vault: Path, root: Path, state: dict[str, Any], files: dict[str, str]) -> bool:
    if state:
        _check_generated(root, state)
        if all(
            (root / path).is_file() and (root / path).read_bytes() == body.encode()
            for path, body in files.items()
        ) and len(state["files"]) + 1 == len(files):
            return False
    backup = _backup_path(vault, root)
    with tempfile.TemporaryDirectory(prefix=".pigfive-graph-", dir=vault) as temp:
        staging = Path(temp) / "wiki-snapshot"
        for relative, text in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        if root.exists():
            root.rename(backup)
        try:
            staging.rename(root)
        except OSError:
            if backup.exists():
                backup.rename(root)
            raise
    if backup.exists():
        shutil.rmtree(backup)
    return True


def _backup_path(vault: Path, root: Path) -> Path:
    name = (
        ".pigfive-practice-previous" if root.name == PRACTICE_FOLDER else ".pigfive-graph-previous"
    )
    return vault / ".obsidian" / name


def graph_from_state(state: dict[str, Any]) -> LearningGraph:
    if not state:
        raise ValueError("请先刷新这个 Vault 的学习图谱。")
    return LearningGraph.model_validate(state["graph"])
