"""Stable contract shared by reviewed grammar generation policy groups."""

from dataclasses import dataclass

from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_ontology import GrammarFacet


@dataclass(frozen=True, slots=True)
class GrammarGenerationPolicy:
    construction_id: str
    canonical_anchor: str
    replacement_anchor: str
    discourse_target: str
    target_facets: tuple[GrammarFacet, ...]
    task_strategies: tuple[GrammarTaskKind, ...]
    learner_gap: str
    fallback_sentence: str
    priority: int
    imported_article_safe: bool = True
