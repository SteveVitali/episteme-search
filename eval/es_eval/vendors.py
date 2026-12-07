"""The vendor record gate (spec Part 10 §10.15 "Vendor record", "Gemini", "OpenAI"; Part 02 §2.10 "Vendor rule";
REQ-F3-16, REQ-D3-07; M1.8a).

``eval/vendor_passes.toml`` holds, per vendor and model, the training statement read, the list prices, when each was
read and the verdict. Only the operator records a verdict, after re-reading the vendor's terms and prices (HUMAN-H4,
and again before each evaluation release); the file ships with every verdict ``pending``. :func:`require_pass` is the
gate every client runs before it is built: a vendor or model without a recorded ``pass`` is not called. On top of the
record, two rules hold whatever it says: xAI is never called (its contract page could not be read), and Gemini calls
only ``gemini-4-carbon``, only on a project whose billing state the record holds as ``billed`` with the date it was
read, so no free-tier or Contributor call can succeed.

:func:`load_record` is the one reader of the file (``es_eval.spend`` reads its prices through it). Nothing here calls
a vendor or reads a key.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "GEMINI_MODELS",
    "NEVER_CALLED",
    "VENDOR_FILE",
    "VendorRefusedError",
    "load_record",
    "require_pass",
]

VENDOR_FILE = Path(__file__).resolve().parents[1] / "vendor_passes.toml"
GEMINI_MODELS = frozenset({"gemini-4-carbon"})  # §10.15 "Gemini": only this model
NEVER_CALLED = frozenset({"xai"})  # §10.15 "Vendor record": its contract page was INACCESSIBLE
BILLED = "billed"


class VendorRefusedError(RuntimeError):
    """A vendor or model the record does not pass, or one a vendor rule refuses: it is not called."""


def load_record(path: Path = VENDOR_FILE) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _require_read(entry: Mapping[str, Any], field: str, what: str) -> None:
    if not str(entry.get(field, "")).strip():
        raise VendorRefusedError(f"{what}: the record's pass has no {field} date (§10.15)")


def require_pass(record: Mapping[str, Any], provider: str, model: str) -> None:
    """Refuse (``VendorRefusedError``) unless ``provider`` and ``model`` both carry a recorded ``pass`` with the dates
    of their reads, and no vendor rule forbids the call."""
    if provider in NEVER_CALLED:
        raise VendorRefusedError(f"{provider} is never called (§10.15)")
    if provider == "google" and model not in GEMINI_MODELS:
        raise VendorRefusedError(f"google/{model}: Gemini calls only {', '.join(sorted(GEMINI_MODELS))} (§10.15)")
    entry = record.get(provider)
    if not isinstance(entry, Mapping) or entry.get("verdict") != "pass":
        raise VendorRefusedError(f"{provider}: no recorded pass in the vendor record (§10.15; HUMAN-H4)")
    _require_read(entry, "statement_read", provider)
    model_entry = entry.get("models", {}).get(model)
    if not isinstance(model_entry, Mapping) or model_entry.get("verdict") != "pass":
        raise VendorRefusedError(f"{provider}/{model}: no recorded pass in the vendor record (§10.15; HUMAN-H4)")
    _require_read(model_entry, "prices_read", f"{provider}/{model}")
    if provider == "google":
        if entry.get("billing") != BILLED:
            raise VendorRefusedError("google: the project's recorded billing state is not billed (§10.15)")
        _require_read(entry, "billing_read", provider)
