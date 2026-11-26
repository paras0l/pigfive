from pigfive.agent.agents.structured_output import ollama_grammar_schema
from pigfive.agent.runtime.model import AnnotationAnalysisOutput


def test_ollama_schema_relaxes_only_wire_string_bounds() -> None:
    schema = AnnotationAnalysisOutput.model_json_schema()
    wire_schema = ollama_grammar_schema(schema)

    assert wire_schema["required"] == schema["required"]
    assert wire_schema["properties"]["sentence_components"]["maxItems"] == 16
    explanation = wire_schema["$defs"]["SentenceComponentOutput"]["properties"]["explanation"]
    assert "maxLength" not in explanation
    assert explanation["minLength"] == 8
    assert schema["$defs"]["SentenceComponentOutput"]["properties"]["explanation"]["maxLength"]
