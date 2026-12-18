"""Ollama response schema for the query parser (P3 spec, decision 1). Pure."""
from taxonomy.model import Taxonomy
from taxonomy.prompt import CONFIDENCE_LEVELS, axis_schema_properties  # noqa: F401 (CONFIDENCE_LEVELS re-exported)

LANGUAGES = ("en", "ru", "es", "other")


def build_response_schema(tax: Taxonomy) -> dict:
    """JSON schema for structured output, built from the taxonomy. maxLength is deliberately omitted on
    `situation` (constrained decoding does not reliably honour it, P2's finding); validate_profile enforces it."""
    properties = {"language": {"type": "string", "enum": list(LANGUAGES)}, "situation": {"type": "string"}}
    properties.update(axis_schema_properties(tax))
    return {"type": "object", "properties": properties, "required": list(properties)}
