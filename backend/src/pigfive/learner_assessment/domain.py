"""Deterministic projection of scored knowledge evidence within one scene."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

Scene = Literal["reading", "quiz"]
Outcome = Literal["exposure", "missed", "supported", "independent"]
Phase = Literal["untested", "exposed", "check", "weak", "independent", "delayed"]
RULE_VERSION = "1"
DELAYED_INTERVAL = timedelta(days=7)


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    context_id: str
    difficulty: str
    outcome: Outcome
    observed_at: datetime
    error_key: str | None = None


class Projection(BaseModel):
    rule_version: str = RULE_VERSION
    phase: Phase = "untested"
    measured: bool = False
    latest_at: datetime | None = None
    first_independent_at: datetime | None = None
    delayed_at: datetime | None = None
    next_review_at: datetime | None = None
    independent_contexts: int = 0
    error_key: str | None = None


@dataclass
class ProjectionReplay:
    """Evaluate different contexts at their declared difficulty, in occurrence order."""

    projection: Projection = field(default_factory=Projection)
    seen: set[str] = field(default_factory=set)
    successes: dict[str, datetime] = field(default_factory=dict)
    independent_contexts: set[str] = field(default_factory=set)
    errors: dict[tuple[str, str], int] = field(default_factory=dict)

    def offers_delayed_validation(self, item: Evidence) -> bool:
        previous = self.successes.get(item.difficulty)
        return bool(
            item.outcome != "exposure"
            and item.context_id not in self.seen
            and previous is not None
            and item.observed_at - previous >= DELAYED_INTERVAL
        )

    def apply(self, item: Evidence) -> None:
        result = self.projection
        result.measured |= item.outcome != "exposure"
        if item.outcome == "exposure":
            if result.phase == "untested":
                result.phase = "exposed"
                result.latest_at = item.observed_at
            return
        if item.context_id in self.seen:
            return
        delayed = self.offers_delayed_validation(item)
        self.seen.add(item.context_id)

        result.latest_at = item.observed_at
        if item.outcome == "independent":
            self.independent_contexts.add(item.context_id)
            result.independent_contexts = len(self.independent_contexts)
            result.first_independent_at = result.first_independent_at or item.observed_at
            self.successes.setdefault(item.difficulty, item.observed_at)
            self.errors = {
                key: count for key, count in self.errors.items() if key[0] != item.difficulty
            }
            result.phase = "delayed" if delayed else "independent"
            result.error_key = None
            if delayed:
                result.delayed_at = item.observed_at
            result.next_review_at = item.observed_at + (
                timedelta(days=30) if delayed else DELAYED_INTERVAL
            )
            return

        result.phase = "check"
        recurring_errors = {
            key: count
            for key, count in self.errors.items()
            if key[0] == item.difficulty and count >= 2
        }
        if item.error_key:
            key = (item.difficulty, item.error_key)
            self.errors[key] = self.errors.get(key, 0) + 1
            if self.errors[key] >= 2:
                recurring_errors[key] = self.errors[key]
        if recurring_errors:
            result.phase = "weak"
            result.error_key = max(recurring_errors, key=lambda key: recurring_errors[key])[1]
        else:
            result.error_key = item.error_key
        result.next_review_at = item.observed_at + timedelta(days=2)


def project(evidence: list[Evidence]) -> Projection:
    replay = ProjectionReplay()
    for item in sorted(evidence, key=lambda entry: (entry.observed_at, entry.evidence_id)):
        replay.apply(item)
    return replay.projection
