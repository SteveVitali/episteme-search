"""The trigger-values report of Part 11 §11.11.1 (REQ-E1-14; ADR-075 decision 6), as ``es_api`` (the role it runs
as, in the ``api`` container): every row of the trigger table, in its order, with a value or ``no data`` and how it is
wired; with no host readings each host row reads ``no data``; and the report writes nothing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import psycopg

from es.ops import triggers
from es.ops.triggers import NO_DATA, TriggerValue, render, trigger_values
from tests.support.database import Database

# §11.11.1's table, in its order
ROWS = ("Dense leg", "Lexical leg", "Rescoring", "Hot set", "Disk", "CPU", "Rerank money", "LLM budget", "Ask latency",
        "Declines", "Monitors", "Floods", "Egress")  # fmt: skip
HOST = {"data_disk_used": 0.42, "cpu_load_15m": 0.31, "floods_30d": 2, "egress_month_bytes": 5 * (1 << 30)}


def report(db: Database, host: dict[str, Any]) -> list[TriggerValue]:
    async def body() -> list[TriggerValue]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_api")) as conn:
            rows = await trigger_values(conn, host)
            assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE  # the snapshot is closed
            return rows

    return asyncio.run(body())


def test_every_row_of_the_trigger_table_has_a_value_or_no_data_and_its_wiring(db: Database) -> None:
    rows = report(db, HOST)
    assert tuple(r.component for r in rows) == ROWS
    assert all(r.value and r.wired for r in rows)
    by = {r.component: r for r in rows}
    assert by["Hot set"].value.endswith("GB)") and "hot-set" in by["Hot set"].wired
    assert by["Disk"].value == "data disk 42.0% used" and "A5" in by["Disk"].wired
    assert by["Egress"].value == "5.00 GiB this month" and "egress-shut" in by["Egress"].wired
    assert by["Floods"].value == "2 flood episode(s) in 30 days"
    assert by["Monitors"].value.startswith("evaluation lag ") and "monitors-lag" in by["Monitors"].wired
    assert by["Rerank money"].value == NO_DATA  # its counters are in the api's ops.metrics lines only
    text = render(rows)
    assert len(text.splitlines()) == len(ROWS) and all(f"[{r.wired}]" in text for r in rows)


def test_with_no_host_readings_the_host_rows_read_no_data(db: Database, tmp_path: Path) -> None:
    by = {r.component: r.value for r in report(db, triggers._read_host(tmp_path / "absent.json"))}
    assert by["Disk"] == by["CPU"] == by["Floods"] == by["Egress"] == NO_DATA
    (tmp_path / "list.json").write_text(json.dumps([1, 2]))
    assert triggers._read_host(tmp_path / "list.json") == {}
    (tmp_path / "bool.json").write_text(json.dumps({"data_disk_used": True}))
    assert {r.component: r.value for r in report(db, triggers._read_host(tmp_path / "bool.json"))}["Disk"] == NO_DATA
