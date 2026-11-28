from dataclasses import dataclass

from pigfive.agent.language.sentence_component_quality import (
    ComponentMapStatus,
    assess_sentence_component_map,
    component_map_requirements,
    infer_missing_clause_connectors,
)


@dataclass(frozen=True)
class Candidate:
    role: str
    start: int
    end: int
    text_quote: str
    explanation: str = "用于验证句子成分边界。"


SENTENCE = (
    "During the busiest evening hour, small rooms could be booked for only thirty minutes, "
    "and a reservation disappeared if nobody arrived within ten minutes."
)


def candidate(role: str, quote: str, *, occurrence: int = 0, text: str = SENTENCE) -> Candidate:
    start = -1
    for _index in range(occurrence + 1):
        start = text.index(quote, start + 1)
    return Candidate(role, start, start + len(quote), quote)


def complete_candidates() -> list[Candidate]:
    return [
        candidate("adverbial", "During the busiest evening hour"),
        candidate("subject", "small rooms"),
        candidate("predicate", "could be booked"),
        candidate("adverbial", "for only thirty minutes"),
        candidate("connector", "and"),
        candidate("subject", "a reservation"),
        candidate("predicate", "disappeared"),
        candidate("connector", "if"),
        candidate("subject", "nobody"),
        candidate("predicate", "arrived"),
        candidate("adverbial", "within ten minutes"),
    ]


def test_complete_multi_clause_map_is_accepted_deterministically() -> None:
    expected = assess_sentence_component_map(SENTENCE, complete_candidates(), require_complete=True)

    assert expected.status is ComponentMapStatus.COMPLETE
    assert len(expected.components) == 11
    for _ in range(20):
        assert (
            assess_sentence_component_map(SENTENCE, complete_candidates(), require_complete=True)
            == expected
        )


def test_screenshot_style_partial_map_is_omitted_instead_of_exposed() -> None:
    assessment = assess_sentence_component_map(
        SENTENCE,
        [
            candidate("adverbial", "During the busiest evening hour"),
            candidate("subject", "small rooms"),
            candidate("predicate", "could be booked"),
        ],
        require_complete=True,
    )

    assert assessment.status is ComponentMapStatus.OMITTED
    assert assessment.components == ()
    assert "connector_missing:and@86" in assessment.reason_codes
    assert "clause_subject_missing:1" in assessment.reason_codes
    assert "clause_predicate_missing:2" in assessment.reason_codes


def test_offset_mismatch_and_overlap_fail_closed() -> None:
    invalid_offset = Candidate("subject", 1, 8, "Readers")
    assert assess_sentence_component_map(
        "Readers examine evidence.", [invalid_offset], require_complete=True
    ).reason_codes == ("component_quote_offset_mismatch",)

    overlapping = [
        Candidate("subject", 0, 7, "Readers"),
        Candidate("predicate", 0, 15, "Readers examine"),
    ]
    assessment = assess_sentence_component_map(
        "Readers examine evidence.", overlapping, require_complete=True
    )
    assert assessment.status is ComponentMapStatus.OMITTED
    assert assessment.reason_codes == ("component_spans_overlap",)


def test_coordinated_noun_list_does_not_trigger_a_false_clause_degradation() -> None:
    sentence = "They booked red, blue, and small rooms."
    candidates = [
        Candidate("subject", 0, 4, "They"),
        Candidate("predicate", 5, 11, "booked"),
    ]

    assessment = assess_sentence_component_map(sentence, candidates, require_complete=True)

    assert assessment.status is ComponentMapStatus.COMPLETE
    assert assessment.reason_codes == ()


def test_oxford_coordination_inside_an_anchored_object_is_a_phrase() -> None:
    sentence = "They rented quiet desks, study areas, and small meeting rooms."
    candidates = [
        candidate("subject", "They", text=sentence),
        candidate("predicate", "rented", text=sentence),
        candidate("object", "quiet desks, study areas, and small meeting rooms", text=sentence),
    ]

    result = assess_sentence_component_map(sentence, candidates, require_complete=True)

    assert result.status is ComponentMapStatus.COMPLETE
    assert not infer_missing_clause_connectors(sentence, candidates)


def test_introductory_marker_is_excluded_and_both_conditional_clauses_are_checked() -> None:
    sentence = "In practice, if readers slow down, they notice errors."
    candidates = [
        candidate("adverbial", "In practice", text=sentence),
        candidate("connector", "if", text=sentence),
        candidate("subject", "readers", text=sentence),
        candidate("predicate", "slow down", text=sentence),
        candidate("subject", "they", text=sentence),
        candidate("predicate", "notice", text=sentence),
    ]

    clauses, _ = component_map_requirements(sentence)

    assert [sentence[clause.start : clause.end] for clause in clauses] == [
        "readers slow down",
        "they notice errors",
    ]
    assert (
        assess_sentence_component_map(sentence, candidates, require_complete=True).status
        is ComponentMapStatus.COMPLETE
    )
    assert assess_sentence_component_map(
        sentence, candidates[:-1], require_complete=True
    ).reason_codes == ("clause_predicate_missing:1",)


def test_exact_connector_is_inferred_only_between_anchored_clause_cores() -> None:
    candidates = complete_candidates()
    and_connector = candidates[4]
    missing_and = [item for item in candidates if item != and_connector]

    assert [item.text for item in infer_missing_clause_connectors(SENTENCE, missing_and)] == [
        "and",
    ]
    assert not infer_missing_clause_connectors(
        SENTENCE, [item for item in missing_and if item.text_quote != "disappeared"]
    )
    overlapping = [*missing_and, candidate("adverbial", "minutes, and a reservation")]
    assert not infer_missing_clause_connectors(SENTENCE, overlapping)
