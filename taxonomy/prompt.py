from taxonomy.loader import load
from taxonomy.model import VOCABULARY, Taxonomy

# The confidence a model states for a value, and the number stored for it. Shared by the meme profile extractor and the
# query parser, whose values are compared with each other in retrieval.
CONFIDENCE_LEVELS = {"low": 0.3, "medium": 0.6, "high": 0.9}


def vocabulary_prompt(axis: str, tax: Taxonomy | None = None) -> str:
    """Render an axis's choice list (key plus definition) for LLM prompts, in file order."""
    tax = tax or load()
    spec = tax.axes.get(axis)
    if spec is None or spec.type != VOCABULARY:
        raise ValueError(f"{axis!r} is not a controlled-vocabulary axis")
    return "\n".join(f"- {key}: {value.definition}" for key, value in tax.values[axis].items())


def vocabulary_blocks(tax: Taxonomy) -> str:
    """Every controlled axis with its choice list, one block per axis."""
    return "\n\n".join(f"{axis}:\n{vocabulary_prompt(axis, tax)}" for axis in tax.controlled_axes())


def axis_lines(tax: Taxonomy, template: str, guides: dict[str, str], fallback: str) -> str:
    """One line per controlled axis, from the caller's template (`axis`, `max_values`, `guide`) and guide texts."""
    return "\n".join(
        template.format(axis=axis, max_values=tax.axes[axis].max_values,
                        guide=guides.get(axis, fallback.format(axis=axis)))
        for axis in tax.controlled_axes()
    )


def axis_schema_properties(tax: Taxonomy) -> dict:
    """The JSON-schema property of every controlled axis: a list of {key, confidence}."""
    return {
        axis: {
            "type": "array",
            "maxItems": tax.axes[axis].max_values,
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "enum": list(tax.values[axis])},
                    "confidence": {"type": "string", "enum": list(CONFIDENCE_LEVELS)},
                },
                "required": ["key", "confidence"],
            },
        }
        for axis in tax.controlled_axes()
    }
