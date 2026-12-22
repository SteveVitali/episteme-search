"""The versioned system prompt (spec Part 06 §6.1 "The system prompt", §6.15; REQ-C4-06).

One frozen text per ``prompt_version`` serves both routes. A version is a file under ``es/llm/prompts/`` and one row of
``_VERSIONS``: its SHA-256 and its measured token count ``S``, which §6.9 prices as the cached prefix. The text is sent
as read, never formatted (the lint row ``system-prompt``), and a file whose bytes do not match its hash is refused, so
an edit without a new version cannot ship. A new version is a new file and a new row (M3.9 adds version 2).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

from es.config.llm import Route

__all__ = ["PROMPTS_DIR", "PROMPT_VERSION", "TASK_LINES", "SystemPrompt", "system_prompt"]

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
# The version every call uses; recorded in spend_calls and summaries. 2 since M3.9 (ADR-059): under Q-106 it meets
# REQ-C4-27's four launch thresholds on R2 and R3 (eval/reports/m3.9-counted-measures.json).
PROMPT_VERSION: Final = 2
TASK_LINES: Final[dict[Route, str]] = {"ask": "Task: ANSWER", "summary": "Task: SUMMARY"}  # the user turn's first line


@dataclass(frozen=True, slots=True)
class SystemPrompt:
    version: int
    text: str
    tokens: int  # S: ``count_tokens`` of the text, measured when the version was added


_VERSIONS: Final = {
    1: ("system_v1.txt", "e0c7f542a7a75f9efa246a4db0f61c0cdea128cb4b70a5e4edfd4fb0a171aa7f", 929),
    # §6.13's two additions (M3.9, ADR-058). count_tokens gives 970, and 927 for version 1, whose cached prefix is
    # 929 in every recorded reply: the system block's 2 tokens of framing are added.
    2: ("system_v2.txt", "d3d1cfef1feec8a635d4377230f066a7aa7d96ce5c922059d4438395729c29bf", 972),
}


@cache
def system_prompt(version: int = PROMPT_VERSION) -> SystemPrompt:
    name, sha256, tokens = _VERSIONS[version]
    data = (PROMPTS_DIR / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"es/llm/prompts/{name} is not prompt version {version}: a change is a new version (§6.15)")
    return SystemPrompt(version, data.decode("ascii"), tokens)
