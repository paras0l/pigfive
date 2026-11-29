"""Offline fixed-budget A2 note-packing contrast (prototype filter, not app code)."""

import json
import re
from pathlib import Path

from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    generated_article_grammar_requirements,
)
from pigfive.agent.workflows.personalized_generation import _validate_reading_candidate
from pigfive.agent.workflows.personalized_model_outputs import PersonalizedReadingOutput
from pigfive.integrations.models.model_prompting import personalized_note_context

ROOT = Path(__file__).resolve().parents[3]
VAULT = ROOT / "evals/english-ii"
TRACE = VAULT / "测试记录/qwen_20261127/A2-轨迹.json"
PLACEHOLDER = re.compile(r"(?<!\w)_{3,}(?!\w)")


def main() -> None:
    data = json.loads(TRACE.read_text())
    note = next(VAULT.glob("*/BinnAgentX/02-Grammar/G01*.md"))
    complete = note.read_text().split("## 原句拆解", 1)[1].split("> ", 1)[1].splitlines()[0]
    exercise = next(item["quote"] for item in data["sources"]
                    if item["heading"].endswith("换句自测") and PLACEHOLDER.search(item["quote"]))
    common = {"kind": "grammar", "title": note.stem.removeprefix("G01 "), "evidence_kind": "learner_note"}
    inputs = (
        dict(common, excerpt=exercise, heading="换句自测"),
        dict(common, excerpt=complete, heading="原句拆解"),
    )
    objective = build_objective_bundle(
        material_id="archived-a2-fixture", learner_id="fixture", source_asset_ids=["g01"],
        goal="Read with a concession target", adaptation_profile={},
        construction_id="clause.adverbial.concession.although.v1",
    )
    params = {"required_grammar_targets": generated_article_grammar_requirements(objective)}
    budget = max(len(personalized_note_context((item,), byte_budget=10000, **params)[0].encode())
                 for item in inputs)
    old, _ = personalized_note_context(inputs, byte_budget=budget, **params)
    candidate_input = tuple(item for item in inputs if not PLACEHOLDER.search(item["excerpt"]))
    new, new_titles = personalized_note_context(candidate_input, byte_budget=budget, **params)
    assert [item["excerpt"] for item in json.loads(old)] == [exercise]
    assert [item["excerpt"] for item in json.loads(new)] == [complete]
    assert not any("heading" in item for item in json.loads(old))
    assert new_titles == {common["title"]} and len(inputs) == 2
    empty, empty_titles = personalized_note_context((), byte_budget=budget, **params)
    assert json.loads(empty) == [] and not empty_titles
    print(f"G01: same {budget}-byte cap; current admits cloze, prototype admits full example; cloze-only input contributes no source title.")

    archived = data["graph_article"]
    prose = PersonalizedReadingOutput.model_validate(
        {key: value for key, value in archived.items() if key in PersonalizedReadingOutput.model_fields}
    )
    admitted_sources = tuple({"title": title} for title in prose.source_titles)
    assert any(PLACEHOLDER.search(paragraph) for paragraph in prose.paragraphs)
    _validate_reading_candidate(prose, admitted_sources, objective)
    # Narrow prospective generated-prose guard; does not apply to stored notes or exercises.
    assert PLACEHOLDER.search("___ The reader needed a connector.")
    assert not PLACEHOLDER.search("Well-known punctuation, including the identifier part_number, remains valid.")
    print("A2: archived cloze-leaked prose passes the existing structural gate; prototype marker recognizes the leak only in the prose check.")


if __name__ == "__main__":
    main()
