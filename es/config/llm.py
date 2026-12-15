"""The one loader of ``config/llm.toml``: the Claude request settings of spec Part 06 §6.1 (REQ-C4-02, REQ-C4-26).

The model, the fallback list (which must stay empty, Q-52) and, per route, the effort and ``max_tokens``. The loader
refuses a missing key, an unknown key and a value outside its range rather than fall back to a default: the effort is
always explicit (§6.1), because the model's own default is another level.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal, get_args

__all__ = ["LLM_FILE", "ROUTES", "LlmConfigError", "LlmSettings", "Route", "RouteSettings", "load_llm", "parse_llm"]

LLM_FILE = Path(__file__).resolve().parents[2] / "config" / "llm.toml"

type Route = Literal["ask", "summary"]  # equals spend_calls.feature
ROUTES: Final[tuple[Route, ...]] = ("ask", "summary")
Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: Final[tuple[str, ...]] = get_args(Effort)


class LlmConfigError(ValueError):
    """A missing, unknown or refused LLM setting."""


@dataclass(frozen=True, slots=True)
class RouteSettings:
    effort: Effort
    max_tokens: int


@dataclass(frozen=True, slots=True)
class LlmSettings:
    model: str
    routes: Mapping[Route, RouteSettings]


def _keys(where: str, table: Any, expected: set[str]) -> Mapping[str, Any]:
    if not isinstance(table, dict) or set(table) != expected:
        raise LlmConfigError(f"llm.toml {where} holds exactly {sorted(expected)}")
    return table


def _route(name: str, table: Any) -> RouteSettings:
    row = _keys(f"[{name}]", table, {"effort", "max_tokens"})
    if row["effort"] not in EFFORTS:
        raise LlmConfigError(f"{name}.effort is one of {list(EFFORTS)}")
    tokens = row["max_tokens"]
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 1:
        raise LlmConfigError(f"{name}.max_tokens is a positive integer")
    return RouteSettings(row["effort"], tokens)


def parse_llm(data: Mapping[str, Any]) -> LlmSettings:
    top = _keys("", dict(data), {"llm", *ROUTES})
    llm = _keys("[llm]", top["llm"], {"model", "fallback_models"})
    if not isinstance(llm["model"], str) or not llm["model"].strip():
        raise LlmConfigError("llm.model is a model id")
    if llm["fallback_models"] != []:
        raise LlmConfigError("llm.fallback_models must be []: the refusal fallback is off and not built (Q-52)")
    return LlmSettings(llm["model"], MappingProxyType({route: _route(route, top[route]) for route in ROUTES}))


def load_llm(path: Path = LLM_FILE) -> LlmSettings:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LlmConfigError(f"{path.name}: {exc}") from None
    return parse_llm(data)
