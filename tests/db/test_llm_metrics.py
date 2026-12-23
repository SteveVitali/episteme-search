"""Part 06 §6.13's metrics, moved by a synthetic Ask on FakeClaude (REQ-C4-25; Part 09 §9.11: log lines and database
checks, never a billed series). The in-process counters go out in the api's ``ops.metrics`` line; the database ones
are ``es.ops.ops_check.llm_metrics``, which the worker writes in its own hourly line. Each §6.13 alert has its fixture
in ``tests/db/test_ops_check.py`` (``max_tokens``, ``model_declined``, ``llm_month``, ``llm_day``, orphans, the
vendor block)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import psycopg

from es.llm import ask, gate
from es.obs.metrics import METRICS, METRICS_EVENT, metrics_line
from es.ops.ops_check import llm_metrics
from tests.fakes.claude import message, stream
from tests.support.ask import QUESTION, ask_world, lines
from tests.support.database import Database

IN_PROCESS = (  # §6.13's rows carried by the process: time to first sentence, gate drops, URL strips, markers
    ask.FIRST_SENTENCE_TURNS, ask.FIRST_SENTENCE_MS, ask.TEXT_TO_SENTENCE_MS, "answer_gate_drops_uncited",
    gate.URL_STRIPS, gate.REMOVED_MARKERS,
)  # fmt: skip


def read(db: Database) -> dict[str, Any]:
    async def body() -> dict[str, Any]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
            return await llm_metrics(conn)

    return asyncio.run(body())


def test_a_synthetic_ask_moves_each_metric_of_6_13(db: Database) -> None:
    world = ask_world(db, {"d1": {"body": "A boat sails along the river at dawn."}})
    before, base = METRICS.snapshot(), read(db)
    text = lines("A boat sails at dawn https://elsewhere.example/x [D1][D9]", "Another claim without a source.",
                 "The river is wide. [D9]")  # fmt: skip
    usage = {"input_tokens": 900, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 200}
    world.claude.replies = [stream(message(text, usage=usage, output_tokens=60, thinking_tokens=25,
                                           stop_reason="max_tokens"))]  # fmt: skip
    assert world.ask(QUESTION).status_code == 200
    moved = {name: METRICS.snapshot()[name] - before[name] for name in IN_PROCESS}
    assert all(moved.values()), moved
    line = json.loads(metrics_line("api"))
    assert line["event"] == METRICS_EVENT and set(IN_PROCESS) <= set(line["counters"])

    after = read(db)
    ask = after["routes"]["ask"]
    assert ask["calls"] == base["routes"].get("ask", {}).get("calls", 0) + 1
    assert ask["cost_micro_usd"] > 0 and ask["cost_per_call_micro_usd"] > 0  # cost per call by route
    assert (ask["input_tokens"], ask["cache_read_tokens"], ask["cache_write_tokens"]) == (900, 3000, 200)
    assert ask["output_tokens"] >= 60 and ask["thinking_tokens"] == 25  # the thinking split
    assert ask["max_tokens_stops"] == 1 and ask["refusal_stops"] == 0  # stop-reason rates
    assert ask["prompt_cache_hit_rate"] == round(3000 / 4100, 4)
    assert after["llm_month_committed_micro_usd"] > (base["llm_month_committed_micro_usd"] or 0)
    assert after["orphaned_7d"] == 0 and after["llm_vendor_block"] is False
    assert "summary_cache_hit_rate" in after  # EP-05's hits; None with no summary request in the week
