"""One pass of the worker half of the ops check survives its own failures (Part 09 §9.11; M4c.7z, ADR-095).

A failure inside a pass that is not a database loss is ``ALERT ops-check-error: <stage> <class>`` and the pass returns,
so ``Worker._every`` runs the next one; a ``psycopg.Error`` still reaches ``_every``, which logs it as before. On a fake
pool: the rows are replaced, so no database is needed.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from es.clock import FakeClock
from es.config.ops import OpsConfig, load_ops
from es.ops import ops_check
from es.ops.ops_check import Breach, OpsCheck
from es.worker.worker import Worker


class _Conn:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, sql: str, params: Any = None) -> _Conn:
        self.statements.append(sql)
        return self


class _Pool:
    def __init__(self, error: Exception | None = None) -> None:
        self.conn = _Conn()
        self.error = error

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[_Conn]:
        if self.error is not None:
            raise self.error
        yield self.conn


def _check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> OpsCheck:
    check = OpsCheck(FakeClock(datetime(2026, 12, 31, 12, tzinfo=UTC)), tmp_path / "none.json",
                     OpsConfig(load_ops().hot_set, None, None))  # fmt: skip

    async def no_rows(conn: Any) -> list[Breach]:
        return []

    async def no_llm(conn: Any) -> dict[str, Any]:
        return {"routes": {}}

    def raising(*args: Any, **kwargs: Any) -> None:
        raise TypeError("Object of type Decimal is not JSON serializable")

    monkeypatch.setattr(check, "run_once", no_rows)
    monkeypatch.setattr(ops_check, "llm_metrics", no_llm)
    monkeypatch.setattr(ops_check, "write_metrics_line", raising)
    return check


def test_a_raising_metrics_writer_ends_no_pass_and_logs_ops_check_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    check = _check(tmp_path, monkeypatch)
    with caplog.at_level(logging.ERROR, logger="es.ops.check"):
        asyncio.run(check.run(_Pool()))
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["ALERT ops-check-error: metrics TypeError"]  # the stage and the class, never the message (I-1)


def test_a_failure_elsewhere_in_the_pass_is_the_pass_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    check = _check(tmp_path, monkeypatch)

    async def broken(conn: Any) -> list[Breach]:
        raise KeyError("a bug outside the rows' own guard")

    monkeypatch.setattr(check, "run_once", broken)
    with caplog.at_level(logging.ERROR, logger="es.ops.check"):
        asyncio.run(check.run(_Pool()))
    assert [r.getMessage() for r in caplog.records] == ["ALERT ops-check-error: pass KeyError"]


def test_every_runs_a_second_pass_after_a_raising_metrics_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = _check(tmp_path, monkeypatch)
    passes: list[int] = []

    async def counted(pool: Any) -> None:
        passes.append(1)
        check._metrics_at = None  # every pass writes the (raising) line, not only the first of the hour
        await check.run(pool)

    async def scenario() -> None:
        worker = Worker("postgresql://unused")
        loop = asyncio.create_task(worker._every(timedelta(milliseconds=1), counted, _Pool()))  # type: ignore[arg-type]
        try:
            for _ in range(200):
                if len(passes) >= 2 or loop.done():
                    break
                await asyncio.sleep(0.01)
            assert not loop.done(), loop.exception()  # the loop is alive: no exception ended it
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)

    asyncio.run(scenario())
    assert len(passes) >= 2


@pytest.mark.parametrize("where", ["pool", "pass"])
def test_a_database_error_still_propagates_and_writes_no_heartbeat(
    where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database loss, taking the connection or inside the pass, is ``_every``'s to log (``run: <code>``), as before:
    the pass does not swallow it, and it is not a completed pass. (The ``pool`` case passes on the base too.)"""
    check = _check(tmp_path, monkeypatch)
    pool = _Pool(psycopg.OperationalError("connection refused") if where == "pool" else None)

    async def lost(conn: Any) -> list[Breach]:
        raise psycopg.OperationalError("server closed the connection")

    if where == "pass":
        monkeypatch.setattr(check, "run_once", lost)
    for _ in range(2):
        with pytest.raises(psycopg.OperationalError):
            asyncio.run(check.run(pool))
    assert pool.conn.statements == []  # no heartbeat write after a failed pass, nor on the second attempt
