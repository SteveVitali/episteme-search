"""The verbatim normalizer and guard (Part 10 §10.11; Part 02 §2.2). The one function the product guard calls."""

from es.guard.verbatim import (
    NORMALIZER_VERSION,
    K,
    PackDocument,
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
    "NORMALIZER_VERSION",
    "K",
    "PackDocument",
    "grams",
    "guard_version_string",
    "normalize",
    "summary_text",
    "violates",
    "violates_ask_unit",
    "violates_summary",
    "words",
]
