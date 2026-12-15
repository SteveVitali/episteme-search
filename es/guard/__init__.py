"""The verbatim normalizer and guard (Part 10 §10.11; Part 02 §2.2). The one function the product guard calls."""

from es.guard.verbatim import (
    GATE_RULES_VERSION,
    GUARD_COMPONENT,
    NORMALIZER_VERSION,
    K,
    PackDocument,
    forbidden_grams,
    grams,
    guard_version_string,
    normalize,
    summary_text,
    violates,
    violates_ask_unit,
    violates_summary,
    words,
)

__all__ = [
    "GATE_RULES_VERSION",
    "GUARD_COMPONENT",
    "NORMALIZER_VERSION",
    "K",
    "PackDocument",
    "forbidden_grams",
    "grams",
    "guard_version_string",
    "normalize",
    "summary_text",
    "violates",
    "violates_ask_unit",
    "violates_summary",
    "words",
]
