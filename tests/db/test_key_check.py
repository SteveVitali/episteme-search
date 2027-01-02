"""The Anthropic key check's owner row on the database (M4c.7d; Q-120; ADR-098): ``es.llm.key_check.CLAIM_SQL`` as
``es_api``, two simulated api processes. Only the owner checks, again after 55 minutes; another takes over once the
row is 70 minutes old; nothing is called while the Ask feature is suspended. No migration: ``es_api`` already writes
``instance_state`` (0002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from es.llm.builder import CountRequest, key_check_request
from es.llm.client import KeyCheckResult
from es.llm.key_check import STATE_KEY, KeyCheck
from es.llm.suspension import Suspension
from tests.fakes.claude import FakeClaude
from tests.support.claude import SETTINGS
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.search import DsnConnections, as_api


class Checker:
    calls = 0

    async def check_key(self, request: CountRequest) -> KeyCheckResult:
        self.calls += 1
        return KeyCheckResult("ok", 200)


def _age(db: Database, minutes: int) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE instance_state SET updated_at = now() - %s * interval '1 minute' WHERE key = %s",
                     [minutes, STATE_KEY])  # fmt: skip


def _row(db: Database) -> Any:
    with db.connect() as conn:
        return conn.execute("SELECT value FROM instance_state WHERE key = %s", [STATE_KEY]).fetchone()


def test_one_owner_checks_hourly_and_another_takes_over_when_it_is_gone(db: Database) -> None:
    connect = DsnConnections(as_api(db.dsn)).connection
    request = key_check_request(SETTINGS)
    a_calls, b_calls = Checker(), Checker()
    a = KeyCheck(connect, a_calls, request, owner="process-a")
    b = KeyCheck(connect, b_calls, request, owner="process-b")
    assert _row(db) is None

    assert run(a.tick()) == KeyCheckResult("ok", 200)  # the row was absent: a owns it
    assert run(b.tick()) is None and run(a.tick()) is None  # fresh: nobody checks again
    assert _row(db)[0] == {"owner": "process-a", "state": "ok"}

    _age(db, 54)
    assert run(a.tick()) is None and run(b.tick()) is None
    _age(db, 56)  # the owner's hour
    assert run(b.tick()) is None and run(a.tick()) is not None
    assert (a_calls.calls, b_calls.calls) == (2, 0)

    _age(db, 69)  # a is gone, but not long enough
    assert run(b.tick()) is None
    _age(db, 71)
    assert run(b.tick()) == KeyCheckResult("ok", 200) and run(a.tick()) is None
    assert (a_calls.calls, b_calls.calls) == (2, 1) and _row(db)[0]["owner"] == "process-b"


def test_no_call_while_suspended(db: Database) -> None:
    from tests.support.claude import open_claude

    class Suspended:
        async def state(self, feature: str) -> Suspension:
            return Suspension("suspended", datetime.now(UTC) + timedelta(days=1))

    fake = FakeClaude()
    claude = open_claude(db.dsn, fake)
    claude.suspension = Suspended()
    check = KeyCheck(DsnConnections(as_api(db.dsn)).connection, claude, key_check_request(SETTINGS), owner="p")
    assert run(check.tick()) == KeyCheckResult("suspended")
    assert fake.calls == [] and _row(db)[0] == {"owner": "p", "state": "suspended"}
