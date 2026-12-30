"""Evaluation key names (spec Part 10 §10.15 "Keys"; REQ-D3-26, REQ-D3-08; I-8).

The OpenAI, Anthropic and Voyage keys of evaluation live in the operator's local environment file, under
these names, apart from the product's: the product's Anthropic and Voyage keys are Part 09 §9.8's secret files, which
nothing under ``eval/`` names (``tests/unit/test_eval_isolation.py``). Evaluation never falls back to an SDK's default
variable either; a client built here is handed its key from :func:`eval_key`. Evaluation reads its keys only from that
file, never from CI, Secret Manager, the VM or the repository, and nothing at M0 reads one: the clients arrive with
M1.8a. One waiver: the product uses the key evaluation already used, so the same Anthropic key is also the product's
``es-anthropic`` secret in Secret Manager and on the VM (GATE DECISIONS 2026-12-24T04:17:36Z and 2026-12-30T07:46:22Z;
§10.15 as amended by Q-112). Google has no evaluation key: it is
not called (Q-104), so ``eval_key("google", …)`` raises.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

__all__ = ["EVAL_KEY_NAMES", "MissingEvaluationKeyError", "eval_key", "read_environment_file"]

EVAL_KEY_NAMES: Mapping[str, str] = {
    "openai": "ES_EVAL_OPENAI_API_KEY",
    "anthropic": "ES_EVAL_ANTHROPIC_API_KEY",
    "voyage": "ES_EVAL_VOYAGE_API_KEY",
}


class MissingEvaluationKeyError(LookupError):
    """The operator's environment file does not hold this vendor's evaluation key."""


def eval_key(vendor: str, environment: Mapping[str, str]) -> str:
    """The evaluation key of ``vendor`` from ``environment`` (the operator's local file, loaded by the caller); only
    the evaluation name is read, never another variable."""
    name = EVAL_KEY_NAMES.get(vendor)
    if name is None:
        raise MissingEvaluationKeyError(f"{vendor}: no evaluation key is defined for this vendor")
    value = environment.get(name, "").strip()
    if not value:
        raise MissingEvaluationKeyError(f"{name} is not set in the operator's evaluation environment file")
    return value


def read_environment_file(path: Path) -> dict[str, str]:
    """The operator's local environment file (``NAME=value`` lines; ``#`` comments, blank lines and an ``export``
    prefix ignored; one pair of surrounding quotes removed). Nothing else is read: evaluation never reads the
    process's environment for a key."""
    found: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        found[name] = value
    return found
