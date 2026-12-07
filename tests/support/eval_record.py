"""A passing copy of the vendor record for the evaluation tests (spec Part 10 §10.15; M1.8a).

The committed ``eval/vendor_passes.toml`` is a living record: its verdicts are the operator's (HUMAN-H4) and change
over the build, so no test reads them. Tests that need passing vendors write this copy instead: the committed record's
statements and prices, with every verdict but xAI's recorded as ``pass`` and Gemini's billing as billed, as a
stand-in. Nothing here calls a vendor.
"""

from __future__ import annotations

import re
from pathlib import Path

from es_eval import spend

__all__ = ["write_passing_record"]


def write_passing_record(directory: Path) -> Path:
    text = spend.VENDOR_FILE.read_text(encoding="utf-8")
    text = re.sub(r'(?m)^verdict = "(pending|pass)"$', 'verdict = "pass"', text)
    text = re.sub(r'(?m)^billing = ".*"$', 'billing = "billed"', text)
    text = re.sub(r'(?m)^billing_read = ".*"$', 'billing_read = "stand-in (fixture)"', text)
    path = directory / "vendor_passes.toml"
    path.write_text(text, encoding="utf-8")
    return path
