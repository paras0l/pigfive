"""Refresh a paired Vault and query its local learning graph."""

# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from pigfive.integrations.obsidian.learning_graph import causal_expressions
from pigfive.integrations.obsidian.learning_graph_extract import Extraction, compile_graph
from pigfive.integrations.obsidian.learning_graph_practice import practice_history
from pigfive.integrations.obsidian.learning_graph_sources import read_history, require_pairing
from pigfive.integrations.obsidian.learning_graph_vault import (
    GRAPH_FOLDER,
    INDEX,
    PRACTICE_FOLDER,
    graph_from_state,
    lock_vault,
    publish,
    read_state,
    render_vault,
)
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


async def _refresh(args: argparse.Namespace, vault: Path) -> None:
    settings = get_settings()
    zone = ZoneInfo(args.timezone or settings.timezone)
    simulated = args.command == "practice"
    folder = PRACTICE_FOLDER if simulated else GRAPH_FOLDER
    with lock_vault(vault, folder) as root:
        state = read_state(root)
        try:
            if simulated:
                async with get_engine().connect() as connection:
                    learner_id, _ = await require_pairing(connection, vault, args.learner)
                history = practice_history(learner_id, args.learner, args.start, zone)
            else:
                history = await read_history(vault, args.learner)
        finally:
            await dispose_engine()
        if state and (
            state["learner_id"] != history.learner_id or state.get("simulated", False) != simulated
        ):
            raise ValueError("这个图谱已有所属学习者，无法替换为当前配对账号。")
        model = None if simulated or args.rules_only else args.model or settings.ollama_chat_model
        compiled = await compile_graph(
            history.records,
            cache={
                key: Extraction.model_validate(value)
                for key, value in state.get("cache", {}).items()
            },
            ollama_url=settings.ollama_base_url if model else None,
            model=model or "",
            timeout=max(90, settings.model_timeout_seconds),
        )
        files, report = render_vault(history, compiled, zone, model)
        changed = publish(vault, root, state, files)
    print(root / INDEX)
    print(f"学习者 {history.nickname} · {'已刷新' if changed else '内容一致'}")
    print(
        f"Raw {len(history.records)} 条 · {len(compiled.graph.nodes)} 个实体 · "
        f"{len(compiled.graph.edges)} 条关系 · {len(compiled.communities)} 个 Louvain 社区"
    )
    if model:
        print(f"本地模型批次 {report['model_batches']} · 待重试 {compiled.failed}")
    print("记录数量 " + " · ".join(f"{kind} {count}" for kind, count in report["counts"].items()))
    print(f"{'模拟排程' if simulated else '真实活动'} {report['coverage']}")
    for warning in history.warnings:
        print(warning)


def _query(args: argparse.Namespace, vault: Path) -> None:
    if not any(word in args.question.casefold() for word in ("因果", "causal", "cause and effect")):
        raise ValueError("目前支持对指定文章询问因果表达。")
    root = vault / (PRACTICE_FOLDER if args.practice else GRAPH_FOLDER)
    state = read_state(root)
    graph = graph_from_state(state)
    article = graph.for_article(args.article)
    print(f"{article.label} [{article.key}]")
    hits = causal_expressions(graph, article)
    if not hits:
        print("当前图谱没有找到带本篇原文证据的因果路径。")
    for hit in hits:
        chain = " ".join(f"—{edge.relation}→ {graph.nodes[edge.target].label}" for edge in hit.path)
        print(f"- {article.label} {chain}")
        print(f"  {hit.evidence.quote}")
        print(
            f"  {root / state['raw_paths'][hit.evidence.record]} "
            f"[{hit.evidence.start}:{hit.evidence.end}]"
        )


async def _seed(args: argparse.Namespace, vault: Path) -> None:
    from pigfive.integrations.obsidian.practice_pack_import import import_practice_pack

    zone = ZoneInfo(args.timezone or get_settings().timezone)
    try:
        async with get_engine().begin() as connection:
            result = await import_practice_pack(
                connection, vault=vault, nickname=args.learner, start=args.start, zone=zone
            )
    finally:
        await dispose_engine()
    print(
        f"{args.learner} · {result.raw_count} 条练习资料 · "
        f"{result.material_count} 篇阅读（本次新增 {result.materials_added}） · "
        f"{result.asset_count} 份同步资产（本次新增 {result.assets_added}）"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True, help="已配对的本地 Vault 路径")
    commands = parser.add_subparsers(dest="command", required=True)
    refresh = commands.add_parser("refresh", help="回补学习历史并刷新 Wiki")
    refresh.add_argument("--learner", required=True, help="校对 Vault 绑定账号的昵称")
    refresh.add_argument("--timezone", help="用于活动日期统计的 IANA 时区")
    refresh.add_argument("--model", help="本机 Ollama 模型名称")
    refresh.add_argument("--rules-only", action="store_true", help="只退回确定性规则")
    practice = commands.add_parser("practice", help="生成独立的两个月模拟练习包")
    practice.add_argument("--learner", required=True, help="校对 Vault 绑定账号的昵称")
    practice.add_argument("--start", required=True, type=date.fromisoformat, help="模拟排程起始日")
    practice.add_argument("--timezone", help="用于模拟排程的 IANA 时区")
    seed = commands.add_parser("seed", help="导入配对学习者的阅读材料并提交插件同步")
    seed.add_argument("--learner", required=True, help="校对 Vault 绑定账号的昵称")
    seed.add_argument("--start", required=True, type=date.fromisoformat, help="模拟排程起始日")
    seed.add_argument("--timezone", help="用于模拟排程的 IANA 时区")
    lookup = commands.add_parser("query", help="遍历指定文章的因果关系")
    lookup.add_argument("--practice", action="store_true", help="查询模拟练习包")
    lookup.add_argument("--article", required=True, help="文章标题或材料版本 ID")
    lookup.add_argument("question", nargs="?", default="这篇阅读里有哪些因果表达？")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    vault = args.vault.expanduser().resolve()
    try:
        if args.command in {"refresh", "practice"}:
            asyncio.run(_refresh(args, vault))
        elif args.command == "seed":
            asyncio.run(_seed(args, vault))
        else:
            _query(args, vault)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
