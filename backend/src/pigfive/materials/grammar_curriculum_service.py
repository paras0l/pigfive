"""Infrastructure adapter for the grammar curriculum Agent."""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.agents.grammar_curriculum import (
    GrammarCurriculumAgent,
    GrammarCurriculumRequest,
    GrammarTargetPlan,
    LearnerGrammarState,
)
from pigfive.persistence import tables
from pigfive.reading.grammar_ontology import GrammarFacet, GrammarModality


async def plan_next_grammar_target(
    connection: AsyncConnection,
    *,
    learner_id: str,
    goal: str,
    adaptation_level: str,
    now: datetime | None = None,
) -> GrammarTargetPlan:
    rows = (
        (
            await connection.execute(
                sa.select(
                    tables.learner_grammar_states.c.construction_id,
                    tables.learner_grammar_states.c.facet,
                    tables.learner_grammar_states.c.modality,
                    tables.learner_grammar_states.c.status,
                    tables.learner_grammar_states.c.evidence_count,
                    tables.learner_grammar_states.c.next_review_at,
                ).where(tables.learner_grammar_states.c.learner_id == learner_id)
            )
        )
        .mappings()
        .all()
    )
    states = tuple(
        LearnerGrammarState(
            construction_id=str(row["construction_id"]),
            facet=GrammarFacet(str(row["facet"])),
            modality=GrammarModality(str(row["modality"])),
            status=str(row["status"]),
            evidence_count=int(row["evidence_count"]),
            next_review_at=row["next_review_at"],
        )
        for row in rows
    )
    return GrammarCurriculumAgent().plan(
        GrammarCurriculumRequest(
            learner_id=learner_id,
            goal=goal,
            adaptation_level=adaptation_level,
            states=states,
            now=now or datetime.now(UTC),
        )
    )


__all__ = ["plan_next_grammar_target"]
