"""The Claude configuration and price table (M3.3 AC6, AC4's settings; REQ-C4-18, REQ-C4-26, REQ-C4-02; spec Part 06
§6.1, §6.6). The audit row is ``tests/db/test_llm_startup.py``'s."""

from __future__ import annotations

import copy
import importlib
import tomllib
from fractions import Fraction
from typing import Any

import pytest
import uvicorn

from es.api import __main__ as api_main
from es.config.llm import LLM_FILE, AskFloors, LlmConfigError, load_llm, parse_llm
from es.config.prices import PRICES_FILE, PricesError, load_prices, parse_prices
from es.llm import startup

LLM = tomllib.loads(LLM_FILE.read_text())
PRICES = tomllib.loads(PRICES_FILE.read_text())


def changed(data: dict[str, Any], table: str, **values: Any) -> dict[str, Any]:
    """``data`` with ``values`` set in ``table``; a value of ``...`` removes its key."""
    out = copy.deepcopy(data)
    node = out
    for key in table.split("/"):
        node = node[key]
    for key, value in values.items():
        if value is ...:
            del node[key]
        else:
            node[key] = value
    return out


def test_the_shipped_settings_are_the_specs() -> None:
    settings = load_llm()
    assert settings.model == "claude-opus-5-5" and settings.claude_slots == 6
    assert {r: (s.effort, s.max_tokens) for r, s in settings.routes.items()} == {
        "ask": ("low", 3_000), "summary": ("low", 1_500),
    }  # fmt: skip
    # §6.3: M3.9 calibrated them with no Claude call (eval/reports/m3.9-abstain-floors.json; test_eval_floors.py)
    assert settings.floors == AskFloors(0.3719, 0.3994, 0.5077)


def test_the_shipped_claude_row_is_the_specs() -> None:
    price = load_prices().claude("claude-opus-5-5")
    columns = (price.input, price.cache_write_5m, price.cache_write_1h, price.cache_read, price.output)
    assert columns == tuple(map(Fraction, ("4", "5", "8", "0.2", "20")))


@pytest.mark.parametrize(
    ("table", "values"),
    [
        ("llm", {"fallback_models": ["claude-opus-5"]}),
        ("llm", {"fallback_models": "default"}),
        ("llm", {"model": " "}),
        ("llm", {"model": ...}),
        ("llm", {"claude_slots": ...}),
        ("llm", {"claude_slots": 0}),
        ("llm", {"claude_slots": 7}),  # §6.7's slots are six rows
        ("llm", {"claude_slots": True}),
        ("ask", {"effort": ...}),  # the effort is always explicit
        ("ask", {"effort": "default"}),
        ("ask", {"min_rerank_score": ...}),
        ("ask", {"min_dense_cosine": 1.5}),
        ("ask", {"min_pack_score": -0.1}),
        ("ask", {"min_pack_score": True}),
        ("summary", {"min_pack_score": 0.0}),
        ("summary", {"max_tokens": 0}),
        ("summary", {"display": "summarized"}),
    ],
)
def test_a_refused_setting_fails_the_load(table: str, values: dict[str, Any]) -> None:
    with pytest.raises(LlmConfigError):
        parse_llm(changed(LLM, table, **values))


@pytest.mark.parametrize("column", ["input", "cache_write_5m", "cache_write_1h", "cache_read", "output"])
def test_an_incomplete_or_negative_claude_row_is_refused(column: str) -> None:
    for value in (..., -1, "4"):
        with pytest.raises(PricesError):
            parse_prices(changed(PRICES, "model/claude-opus-5-5", **{column: value}))


def test_the_start_refuses_a_fallback_and_a_model_without_a_claude_row(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``python -m es.api`` returns 2 before it opens the database or starts a server."""
    monkeypatch.setattr(api_main, "require_window_at_start", lambda *_: pytest.fail("reached the database"))
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **_k: pytest.fail("started"))
    monkeypatch.setattr(importlib.import_module("es.api.app"), "start_inputs", lambda: (None, None))
    cases = {
        "fallback_models": lambda: parse_llm(changed(LLM, "llm", fallback_models=["claude-opus-5"])),
        "no row for model": lambda: parse_llm(changed(LLM, "llm", model="claude-opus-9")),
        "not a Claude row": lambda: parse_llm(changed(LLM, "llm", model="voyage-4-lite")),
    }
    for expected, load in cases.items():
        monkeypatch.setattr(startup, "load_llm", load)
        assert api_main.main() == 2
        assert expected in capsys.readouterr().err
