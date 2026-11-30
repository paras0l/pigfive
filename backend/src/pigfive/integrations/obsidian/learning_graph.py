"""The versioned, source-anchored schema for the local learning Wiki."""

# ruff: noqa: RUF001

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA = "pigfive-learning-graph/v1"
PRACTICE_ORIGIN = "pigfive-practice-pack/v1"
PRACTICE_TAG = "pigfive-practice-pack"


class SourceKind(StrEnum):
    ARTICLE = "article"
    ERROR = "error"
    VOCABULARY = "vocabulary"
    ANNOTATION = "annotation"
    CAPTURE = "capture"
    NOTE = "note"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class RawRecord:
    kind: SourceKind
    source_id: str
    title: str
    text: str
    occurred_at: datetime
    origin: str
    payload: dict[str, Any]
    article_key: str | None = None
    activity: bool = True

    @property
    def id(self) -> str:
        return sha256(f"{self.kind}:{self.source_id}".encode()).hexdigest()[:20]


class Kind(StrEnum):
    ARTICLE = "Article"
    WORD = "Word"
    PHRASE = "Phrase"
    CLAUSE = "Clause"
    ERROR = "Error"
    FUNCTION = "Function"


class Relation(StrEnum):
    CONTAINS = "CONTAINS"
    COLLOCATES_WITH = "COLLOCATES_WITH"
    DERIVED_FROM = "DERIVED_FROM"
    CONFUSABLE_WITH = "CONFUSABLE_WITH"
    BELONGS_TO_CLAUSE = "BELONGS_TO_CLAUSE"
    MARKS_FUNCTION = "MARKS_FUNCTION"
    ERROR_ON = "ERROR_ON"
    ERROR_ABOUT = "ERROR_ABOUT"


LEXICAL = frozenset({Kind.WORD, Kind.PHRASE})
ENDPOINTS = {
    Relation.CONTAINS: ({Kind.ARTICLE}, LEXICAL),
    Relation.COLLOCATES_WITH: ({Kind.WORD}, {Kind.PHRASE}),
    Relation.DERIVED_FROM: ({Kind.WORD}, {Kind.WORD}),
    Relation.CONFUSABLE_WITH: ({Kind.WORD}, {Kind.WORD}),
    Relation.BELONGS_TO_CLAUSE: (LEXICAL, {Kind.CLAUSE}),
    Relation.MARKS_FUNCTION: (LEXICAL | {Kind.CLAUSE}, {Kind.FUNCTION}),
    Relation.ERROR_ON: ({Kind.ERROR}, {Kind.ARTICLE}),
    Relation.ERROR_ABOUT: ({Kind.ERROR}, {Kind.CLAUSE}),
}


class GraphValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(GraphValue):
    record: str
    start: int = Field(ge=0)
    quote: str = Field(min_length=1)
    method: Literal["record", "rules", "model", "practice"]

    @property
    def end(self) -> int:
        return self.start + len(self.quote)


class Node(GraphValue):
    kind: Kind
    key: str
    label: str
    evidence: tuple[Evidence, ...] = ()

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.key}"


class Edge(GraphValue):
    relation: Relation
    source: str
    target: str
    evidence: tuple[Evidence, ...] = Field(min_length=1)


class LearningGraph(GraphValue):
    nodes: dict[str, Node]
    edges: tuple[Edge, ...]

    def for_article(self, selector: str) -> Node:
        value = selector.strip().casefold()
        matches = [
            node
            for node in self.nodes.values()
            if node.kind is Kind.ARTICLE
            and value in {node.id.casefold(), node.key.casefold(), node.label.casefold()}
        ]
        if len(matches) != 1:
            raise ValueError("请指定唯一的文章标题或内容版本 ID，可在 Wiki 首页查看。")
        return matches[0]


class GraphBuilder:
    def __init__(self, records: list[RawRecord]) -> None:
        self.records = {item.id: item for item in records}
        self.nodes: dict[str, Node] = {}
        self.node_evidence: dict[str, set[Evidence]] = defaultdict(set)
        self.edge_evidence: dict[tuple[Relation, str, str], set[Evidence]] = defaultdict(set)

    def node(self, kind: Kind, key: str, label: str, evidence: Evidence | None = None) -> str:
        node = Node(kind=kind, key=key, label=label)
        self.nodes.setdefault(node.id, node)
        if evidence is not None:
            self._validate(evidence)
            self.node_evidence[node.id].add(evidence)
        return node.id

    def edge(self, relation: Relation, source: str, target: str, evidence: Evidence) -> None:
        allowed_source, allowed_target = ENDPOINTS[relation]
        if (
            source == target
            or self.nodes[source].kind not in allowed_source
            or self.nodes[target].kind not in allowed_target
        ):
            raise ValueError(f"Invalid endpoints for {relation}")
        self._validate(evidence)
        if relation is Relation.CONFUSABLE_WITH:
            source, target = sorted((source, target))
        self.edge_evidence[(relation, source, target)].add(evidence)

    def _validate(self, evidence: Evidence) -> None:
        if self.records[evidence.record].text[evidence.start : evidence.end] != evidence.quote:
            raise ValueError("Graph evidence does not match its raw record")

    def build(self) -> LearningGraph:
        return LearningGraph(
            nodes={
                key: node.model_copy(update={"evidence": _ordered(self.node_evidence[key])})
                for key, node in sorted(self.nodes.items())
            },
            edges=tuple(
                Edge(relation=rel, source=source, target=target, evidence=_ordered(evidence))
                for (rel, source, target), evidence in sorted(self.edge_evidence.items())
            ),
        )


def _ordered(evidence: set[Evidence]) -> tuple[Evidence, ...]:
    return tuple(
        sorted(evidence, key=lambda item: (item.record, item.start, item.end, item.method))
    )


@dataclass(frozen=True, slots=True)
class CausalHit:
    expression: Node
    function: Node
    path: tuple[Edge, ...]
    evidence: Evidence


def causal_expressions(graph: LearningGraph, article: Node) -> list[CausalHit]:
    """Follow typed two- or three-hop paths that share the same source occurrence."""
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    for edge in graph.edges:
        outgoing[edge.source].append(edge)
    found: dict[tuple[str, str, int, str], CausalHit] = {}
    for mention in outgoing[article.id]:
        if mention.relation is not Relation.CONTAINS:
            continue
        for edge in outgoing[mention.target]:
            paths: list[tuple[Edge, ...]]
            if edge.relation is Relation.MARKS_FUNCTION:
                paths = [(mention, edge)]
            elif edge.relation is Relation.BELONGS_TO_CLAUSE:
                paths = [
                    (mention, edge, next_edge)
                    for next_edge in outgoing[edge.target]
                    if next_edge.relation is Relation.MARKS_FUNCTION
                ]
            else:
                continue
            for path in paths:
                function = graph.nodes[path[-1].target]
                if function.key not in {"cause", "result"}:
                    continue
                # Each hop must cite this very use, including its exact raw record and span.
                for evidence in set.intersection(*(set(step.evidence) for step in path)):
                    key = (mention.target, function.key, evidence.start, evidence.quote)
                    previous = found.get(key)
                    rank = (-len(path), evidence.method != "rules", evidence.record)
                    if previous is not None and rank >= (
                        -len(previous.path),
                        previous.evidence.method != "rules",
                        previous.evidence.record,
                    ):
                        continue
                    found[key] = CausalHit(graph.nodes[mention.target], function, path, evidence)
    return [found[key] for key in sorted(found, key=lambda key: (key[2], key[0], key[1], key[3]))]
