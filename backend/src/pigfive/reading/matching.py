from dataclasses import dataclass
from datetime import datetime

from pigfive.reading.models import LearnerProfileSnapshot


@dataclass(frozen=True, slots=True)
class MaterialCandidate:
    content_id: str
    content_version_id: str
    topic_familiarity: str
    word_count: int
    vocabulary_load: str
    syntax_load: str
    evidence_distance: str
    estimated_minutes: int


def least_recent_material_candidates(
    candidates: tuple[MaterialCandidate, ...],
    recent_content_version_ids: tuple[str, ...],
) -> tuple[MaterialCandidate, ...]:
    """Prefer unseen material, then the material used least recently.

    ``recent_content_version_ids`` must be ordered newest first. The matcher still
    decides among equally novel candidates, so exposure control does not replace
    the existing reading-level policy.
    """
    if not candidates:
        return ()
    recency = {
        content_version_id: index
        for index, content_version_id in enumerate(recent_content_version_ids)
    }
    unseen = tuple(
        candidate for candidate in candidates if candidate.content_version_id not in recency
    )
    if unseen:
        return unseen
    oldest_index = max(recency[candidate.content_version_id] for candidate in candidates)
    return tuple(
        candidate
        for candidate in candidates
        if recency[candidate.content_version_id] == oldest_index
    )


@dataclass(frozen=True, slots=True)
class ExpressionMaterialCandidate:
    content_id: str
    content_version_id: str
    source_reading_content_ids: tuple[str, ...]
    vocabulary_load: str
    syntax_load: str
    estimated_minutes: int


@dataclass(frozen=True, slots=True)
class MatchDecision:
    decision_id: str
    learner_snapshot_id: str
    candidate_version_ids: tuple[str, ...]
    selected_content_version_id: str
    policy_version: str
    conservative: bool
    reason_codes: tuple[str, ...]
    created_at: datetime


class ConservativeMaterialMatcher:
    """Choose a reading load supported by the learner's reading evidence."""

    policy_version = "reading_practice_match_v2"

    def select(
        self,
        *,
        decision_id: str,
        profile: LearnerProfileSnapshot,
        candidates: tuple[MaterialCandidate, ...],
        now: datetime,
        previous_hint_level: int | None = None,
    ) -> MatchDecision:
        if not candidates:
            raise ValueError("no reading material candidates")

        high_support = previous_hint_level is not None and previous_hint_level >= 3
        low_confidence_profile = (
            profile.confidence_band == "low"
            or profile.current_level == "foundation"
            or profile.evidence_count < 2
        )
        conservative = high_support or low_confidence_profile
        independently_steady = (
            profile.current_level in {"independent", "advanced"} and previous_hint_level == 0
        )

        ranked = sorted(
            candidates,
            key=lambda item: self._rank(
                item,
                conservative=conservative,
                independently_steady=independently_steady,
            ),
        )
        selected = ranked[0]
        reasons = ["reading_load_compatible"]
        if high_support:
            reasons.append("high_hint_dependency_observed")
        if low_confidence_profile:
            reasons.append("profile_evidence_still_low")
        if conservative:
            reasons.append("familiar_topic_preferred")
        elif independently_steady:
            reasons.append("moderate_topic_novelty_allowed")
        else:
            reasons.append("moderate_load_preserved")
        return MatchDecision(
            decision_id=decision_id,
            learner_snapshot_id=profile.learner_snapshot_id,
            candidate_version_ids=tuple(item.content_version_id for item in candidates),
            selected_content_version_id=selected.content_version_id,
            policy_version=self.policy_version,
            conservative=conservative,
            reason_codes=tuple(reasons),
            created_at=now,
        )

    @staticmethod
    def _rank(
        candidate: MaterialCandidate,
        *,
        conservative: bool,
        independently_steady: bool,
    ) -> tuple[int, int, int, str]:
        familiarity_rank = {"high": 0, "medium": 1, "low": 2}
        novelty = familiarity_rank.get(candidate.topic_familiarity, 3)
        topic_penalty = abs(novelty - 1) if independently_steady and not conservative else novelty
        load_rank = {"light": 1, "moderate": 2, "heavy": 3}
        complexity = (
            load_rank.get(candidate.vocabulary_load, 4)
            + load_rank.get(candidate.syntax_load, 4)
            + {"same_sentence": 0, "same_paragraph": 1, "cross_paragraph": 2}.get(
                candidate.evidence_distance, 3
            )
        )
        target = 4 if conservative else 6
        complexity_distance = abs(complexity - target)
        return (
            topic_penalty,
            complexity_distance,
            candidate.estimated_minutes,
            candidate.content_version_id,
        )


class ExpressionMaterialMatcher:
    """Choose a transfer task linked to the reading while respecting current support load."""

    policy_version = "expression_transfer_match_v1"

    def select(
        self,
        *,
        decision_id: str,
        profile: LearnerProfileSnapshot,
        reading_content_id: str,
        reading_highest_hint_level: int,
        candidates: tuple[ExpressionMaterialCandidate, ...],
        now: datetime,
    ) -> MatchDecision:
        if not candidates:
            raise ValueError("no expression material candidates")
        lineage_id = reading_content_id.split("_ai_", maxsplit=1)[0]
        linked = tuple(item for item in candidates if lineage_id in item.source_reading_content_ids)
        pool = linked or candidates
        high_support = reading_highest_hint_level >= 3
        selected = sorted(
            pool,
            key=lambda item: self._rank(
                item,
                high_support=high_support,
            ),
        )[0]
        reasons = ["expression_transfer_selected"]
        reasons.append("source_reading_linked" if linked else "source_link_unavailable_fallback")
        reasons.append(
            "lighter_expression_load_after_high_support"
            if high_support
            else "moderate_expression_transfer_preserved"
        )
        return MatchDecision(
            decision_id=decision_id,
            learner_snapshot_id=profile.learner_snapshot_id,
            candidate_version_ids=tuple(item.content_version_id for item in candidates),
            selected_content_version_id=selected.content_version_id,
            policy_version=self.policy_version,
            conservative=high_support,
            reason_codes=tuple(reasons),
            created_at=now,
        )

    @staticmethod
    def _rank(
        candidate: ExpressionMaterialCandidate,
        *,
        high_support: bool,
    ) -> tuple[int, int, str]:
        load_rank = {"light": 1, "moderate": 2, "heavy": 3}
        complexity = load_rank.get(candidate.vocabulary_load, 4) + load_rank.get(
            candidate.syntax_load, 4
        )
        target = 2 if high_support else 4
        return abs(complexity - target), candidate.estimated_minutes, candidate.content_version_id
