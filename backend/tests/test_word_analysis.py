import json
import subprocess
import sys
from importlib.resources import files

import pytest
from pigfive.agent.skills.catalog import LearningSkillContext, build_learning_skill_registry
from pigfive.agent.tools import runtime_registry
from pigfive.reading.word_analysis import analyze_word


def test_word_skill_is_published_and_respects_explicit_reading_modes() -> None:
    registry = build_learning_skill_registry(runtime_registry)
    context = LearningSkillContext(
        task_kind="calibration_reading",
        stage="calibration_a",
        annotation_kinds=("grammar",),
        word_analysis_requested=True,
    )
    skill = registry.runtime_for(context, "reading.analyze_selection.v1")
    assert skill is not None and skill.skill_id == "reading.word_analysis"
    assert "scripts/lookup_dictionary.py" in skill.instructions_markdown
    for field, expected in (
        ("annotation_guidance_requested", "reading.annotation_guidance"),
        ("intensive_reading_requested", "reading.sentence_skeleton"),
    ):
        summary = registry.recommend(context.model_copy(update={field: True}))
        assert summary is not None and summary.skill_id == expected


def test_contextual_gloss_belongs_to_this_occurrence_only() -> None:
    paragraph = "He left the river bank to open a bank account at another bank."
    for start, gloss in (
        (paragraph.index("bank"), "河岸"),
        (paragraph.index("bank account"), "银行账户"),
    ):
        word = analyze_word("bank", paragraph, selection_start=start)
        assert word and word.sense and word.sense.meaning == gloss
        assert word.sense.word_gloss == ("银行" if gloss == "银行账户" else "河岸")
        assert word.sense.part_of_speech == "n."
        assert word.sense.quote in paragraph
    for start in (None, paragraph.rindex("bank")):
        word = analyze_word("bank", paragraph, selection_start=start)
        assert word and word.entry and word.sense is None
    rules = "Rules apply. They learned rules for reading."
    first = analyze_word("Rules", rules, selection_start=0)
    second = analyze_word("rules", rules, selection_start=rules.rindex("rules"))
    assert first and first.sense is None
    assert second and second.sense and second.sense.source == "reviewed_sense"


@pytest.mark.parametrize(
    ("surface", "context", "headword", "gloss"),
    [
        ("banks", "The river banks flooded.", "bank", "河岸"),
        ("lead", "Please lead the way.", "lead", "带路"),
        ("appear", "It can appear before a reader notices.", "appear", None),
        ("read", "Read between the lines.", "read", "体会言外之意"),
        ("apply", "They apply to the agency.", "apply", None),
        ("bank", "Look at the embankment.", "bank", None),
        ("xylophonic", "A xylophonic note echoed.", None, None),
    ],
)
def test_lookup_handles_inflections_dictionary_formats_and_missing_evidence(
    surface: str, context: str, headword: str | None, gloss: str | None
) -> None:
    word = analyze_word(surface, context)
    assert word is not None
    assert (word.entry.headword if word.entry else None) == headword
    assert (word.sense.meaning if word.sense else None) == gloss


def test_bundled_lookup_script_returns_dictionary_and_context_as_json() -> None:
    script = files("pigfive.agent.skills").joinpath(
        "resources", "reading-word-analysis", "scripts", "lookup_dictionary.py"
    )
    context = "The bank is beside the river bank."
    completed = subprocess.run(
        [
            sys.executable,
            str(script),
            "bank",
            "--context",
            context,
            "--start",
            str(context.rindex("bank")),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout)
    assert result["status"] == "resolved"
    assert result["contextual_sense"] == {
        "source": "dictionary_collocation",
        "quote": "river bank",
        "meaning": "河岸",
        "word_gloss": "河岸",
        "part_of_speech": "n.",
    }
    assert result["dictionary"]["provider_ref"].startswith("netem-5530-v1:")
    assert "银行" in result["dictionary"]["fields"]["核心义与用法"]
