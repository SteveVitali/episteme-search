"""The normative cues of the output gate (spec Part 06 §6.5 "Normative cues"; REQ-C4-08).

A unit judges who is right, or tells the reader what to believe or support, when it holds a cue phrase as whole words
after the shared normalizer. The phrases are package data (``cue_lists/normative_v<n>.toml``): §6.5's starting list,
which is always enforced, and the list ported at M3.5. Some ported phrases are ordinary words of reported opinion, so
they count only in a unit that attributes nothing. The file's bytes are pinned to the gate rules version, as the system
prompt's are to its own: an edit without a new version is refused at load.
"""

from __future__ import annotations

import hashlib
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

from es.guard import GATE_RULES_VERSION

__all__ = ["CUES_DIR", "Cues", "is_normative", "load_cues"]

CUES_DIR = Path(__file__).resolve().parent / "cue_lists"
# gate rules version → (file, SHA-256)
_VERSIONS: Final = {
    "1": ("normative_v1.toml", "467f75b00c41f5ccddac025c70950af78ce6718de53c58ec1e85bfa1de6c4efc"),
    "2": ("normative_v1.toml", "467f75b00c41f5ccddac025c70950af78ce6718de53c58ec1e85bfa1de6c4efc"),  # the number rule
}

type Phrases = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Cues:
    always: Phrases
    unattributed: Phrases
    attribution: Phrases


@cache
def load_cues(version: str = GATE_RULES_VERSION) -> Cues:
    name, sha256 = _VERSIONS[version]
    data = (CUES_DIR / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(
            f"es/llm/cue_lists/{name} is not gate rules version {version}: a change is a new version (§6.5)"
        )
    table = tomllib.loads(data.decode("utf-8"))
    return Cues(tuple(table["always"]), tuple(table["unattributed"]), tuple(table["attribution"]))


def is_normative(unit_words: Sequence[str], cues: Cues) -> bool:
    """Whether a unit, as the shared normalizer's words, holds a cue."""
    text = f" {' '.join(unit_words)} "

    def holds(phrases: Phrases) -> bool:
        return any(f" {phrase} " in text for phrase in phrases)

    return holds(cues.always) or (holds(cues.unattributed) and not holds(cues.attribution))
