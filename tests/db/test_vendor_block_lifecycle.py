"""The vendor block's life cycle end to end (M4c.6 AC-5; REQ-C4-22; spec Part 06 §6.10, §6.13; Part 09 §9.11): a fake
usage-limit 400 and a fake ``enforced_spend_limit_reached`` 429 each end the call after exactly one request and set
``instance_state.llm_vendor_block``; the alert fires and the ops check's row sees it; the next Ask and summary are 503
``llm-budget-exhausted`` with no further call; the block ends at the month's turn on a fake clock (the pacing job
deletes it) and by the operator's command (audited); and exactly one module writes it, M3.3's ``es/llm/spend.py``.
FakeClaude only; synthetic text only (I-6)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from es.clock import FakeClock
from es.llm.spend import block_in_force, read_vendor_block
from es.ops.content import clear_vendor_block
from es.ops.ops_check import OpsCheck
from es.search.budget import BudgetConfig, periods
from es.worker.pacing import pace_all
from tests.db.jobs import connect
from tests.db.test_ops_check import config, run
from tests.fakes.claude import COUNT, USAGE_LIMIT_MESSAGE, Reply, failure
from tests.support.api import assert_problem
from tests.support.ask import AskWorld, ask_world, reply
from tests.support.database import Database
from tests.support.pins import REPO_ROOT
from tests.support.pipeline import as_worker
from tests.support.shell import db_now, owner

REFUSALS = [
    pytest.param(failure(400, "invalid_request_error", USAGE_LIMIT_MESSAGE), "usage_limit_reached", id="usage-400"),
    pytest.param(failure(429, "rate_limit_error", code="enforced_spend_limit_reached"),
                 "enforced_spend_limit_reached", id="spend-429"),
]  # fmt: skip
ANSWER = "It adds 14 trips. [D1]"


def _calls(world: AskWorld) -> tuple[int, int]:
    """(message calls, count calls) Claude has seen."""
    return len(world.claude.bodies()), len(world.claude.calls_to(COUNT))


def _stored(db: Database) -> Any:
    return (owner(db, "SELECT value FROM instance_state WHERE key = 'llm_vendor_block'") or [(None,)])[0][0]


def _blocked_by_the_first_refusal(world: AskWorld, refusal: Reply, code: str, caplog: pytest.LogCaptureFixture) -> Any:
    world.claude.replies = [refusal, reply(ANSWER)]
    with caplog.at_level(logging.ERROR):
        assert_problem(world.ask(), "llm-budget-exhausted", 503)
    assert len(world.claude.replies) == 1 and _calls(world)[0] == 1  # exactly one call reached the vendor
    assert [r for r in caplog.records if f"ALERT llm-vendor-block set: {code}" in r.getMessage()]
    value = _stored(world.db)
    assert value is not None and block_in_force(value, db_now(world.db))
    return value


def _refused_without_a_call(world: AskWorld) -> None:
    before = _calls(world)
    assert_problem(world.ask(), "llm-budget-exhausted", 503)
    assert_problem(world.summarize(), "llm-budget-exhausted", 503)
    assert _calls(world) == before  # neither the Ask nor the summary sent a request, nor a count


@pytest.mark.parametrize(("refusal", "code"), REFUSALS)
def test_a_vendor_refusal_blocks_until_the_month_turns(
    db: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture, refusal: Reply, code: str
) -> None:
    world = ask_world(db)
    value = _blocked_by_the_first_refusal(world, refusal, code, caplog)
    _refused_without_a_call(world)
    check = OpsCheck(FakeClock(db_now(db)), tmp_path / "none.json", config())
    assert "llm-vendor-block" in run(db, check, lambda c: c.counts)

    first = periods(db_now(db))[1]
    turn = datetime(first.year + first.month // 12, first.month % 12 + 1, 1, tzinfo=UTC)  # 00:00Z, the next first
    clock = FakeClock(turn)
    assert not block_in_force(value, clock.now())  # it ends at the turn whether or not the job has run

    async def pacing_job() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await pace_all(conn, BudgetConfig.from_quotas(), clock.now())

    asyncio.run(pacing_job())
    assert _stored(db) is None and run(db, check, lambda c: c.counts) == set()
    assert world.ask().status_code == 200 and _calls(world)[0] == 2  # the queued answer: the next call goes out


@pytest.mark.parametrize(("refusal", "code"), REFUSALS)
def test_a_vendor_refusal_blocks_until_the_operator_clears_it(
    db: Database, caplog: pytest.LogCaptureFixture, refusal: Reply, code: str
) -> None:
    world = ask_world(db)
    value = _blocked_by_the_first_refusal(world, refusal, code, caplog)
    _refused_without_a_call(world)

    async def operator() -> str:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await clear_vendor_block(conn, reason="the workspace limit was raised")

    assert asyncio.run(operator()) == str(value)
    assert _stored(db) is None
    assert owner(db, "SELECT action, object_id, new_value->>'reason' FROM audit_log "
                     "WHERE action = 'llm.clear_vendor_block'") == [
        ("llm.clear_vendor_block", "llm_vendor_block", "the workspace limit was raised")
    ]  # fmt: skip
    assert world.ask().status_code == 200 and _calls(world)[0] == 2


def test_exactly_one_module_writes_the_vendor_block() -> None:
    """§6.10: ``set_vendor_block`` (``es/llm/spend.py``) is the one writer; the vendor client is its one caller. The
    operator command and the pacing job only delete it; the ops check and the suspension state only read it."""
    key = re.compile(r"VENDOR_BLOCK_KEY|llm_vendor_block")
    write = re.compile(r"INSERT\s+INTO\s+(public\.)?instance_state|UPDATE\s+(public\.)?instance_state", re.IGNORECASE)
    writers, callers = set(), set()
    for root in ("es", "eval", "ops"):
        for path in sorted((REPO_ROOT / root).rglob("*")):
            if path.suffix not in {".py", ".sh"} or not path.is_file():
                continue
            text, name = path.read_text(encoding="utf-8"), path.relative_to(REPO_ROOT).as_posix()
            if key.search(text) and write.search(text):
                writers.add(name)
            if re.search(r"\bset_vendor_block\(", text):
                callers.add(name)
    assert writers == {"es/llm/spend.py"}
    assert callers == {"es/llm/spend.py", "es/llm/client.py"}  # the definition and the one call site
    migrations = "".join(p.read_text(encoding="utf-8") for p in (REPO_ROOT / "es/db/migrations").glob("*.sql"))
    seeded = re.findall(r"INSERT\s+INTO\s+instance_state[^;]*;", migrations, re.IGNORECASE)
    assert seeded and not any(key.search(statement) for statement in seeded)  # no migration seeds a block


def test_the_stored_value_is_the_time_it_was_set_by_the_database_clock(db: Database) -> None:
    """The setter writes ``now()``: read back, the value is an ISO time a block_in_force check can read."""

    async def body() -> Any:
        from es.llm.spend import set_vendor_block

        async with await connect(db.dsn_as("es_api")) as conn:
            at = await set_vendor_block(conn, "usage_limit_reached")
            return at, await read_vendor_block(conn)

    at, value = asyncio.run(body())
    assert datetime.fromisoformat(value) == at
