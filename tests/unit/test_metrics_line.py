"""The ``ops.metrics`` line (Part 09 §9.11: a log line, never a billed series; ADR-075 decision 7): numbers only, bare
JSON on standard error so the Ops Agent's ``parse_json`` makes it a ``jsonPayload``, and the api's hourly task."""

from __future__ import annotations

import asyncio
import io
import json

import pytest

from es.obs.metrics import METRICS_EVENT, MetricsRegistry, log_metrics_every, write_metrics_line


def test_the_line_is_one_bare_json_object_of_counters() -> None:
    registry = MetricsRegistry()
    registry.declare("things_total", "things")
    registry.add("things_total", 3)
    stream = io.StringIO()
    write_metrics_line("api", registry, {"llm": None}, stream)
    (line,) = stream.getvalue().splitlines()
    assert json.loads(line) == {"severity": "INFO", "event": METRICS_EVENT, "process": "api",
                                "counters": {"things_total": 3}, "llm": None}  # fmt: skip


def test_the_hourly_task_writes_the_line_until_cancelled(capsys: pytest.CaptureFixture[str]) -> None:
    registry = MetricsRegistry()

    async def body() -> None:
        task = asyncio.create_task(log_metrics_every("api", 0.01, registry))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(body())
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) >= 2 and all(json.loads(line)["event"] == METRICS_EVENT for line in lines)
