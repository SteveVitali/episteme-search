"""§7.4's transitions, the query embedding, the day counters and the exact per-account limits over a test database
(M4a.1 AC3, AC4, AC5, AC6, AC7; REQ-C5-04, REQ-C5-07, REQ-C5-08, REQ-C5-16, REQ-B1-44)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

import numpy as np
import psycopg
import pytest

from es.api.problems import ProblemError
from es.config.quotas import load_quotas
from es.ids import derived_uuid7
from es.ingest.embed import seed_space_sync
from es.monitors import lifecycle, limits, rules
from es.monitors.caps import DayCounters, record_day
from es.monitors.embedding import make_monitor_embed, stage_space_vectors, switch_space
from es.search.budget import BudgetConfig, SpendLedger
from es.search.query_embedding import QueryEmbedder, QueryEmbedding, QueryVector
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.monitors import MonitorWorld, ScriptedGuard, insert_monitor, monitor_world
from tests.support.pipeline import as_worker, record_opt_out, run
from tests.support.search import as_api

EVALUATED = f"SELECT count(*) FROM monitors m JOIN accounts a USING (account_id) WHERE {lifecycle.EVALUATED}"  # noqa: S608


def mid(name: str) -> UUID:
    return derived_uuid7(1_765_000_000_000, f"mon:{name}")


def clock(w: MonitorWorld) -> int:
    return int(w.sql("SELECT seq FROM ingest_clock")[0][0])


def state(w: MonitorWorld, monitor: UUID) -> tuple[Any, ...]:
    sql = "SELECT status::text, status_reason, watch_from, last_evaluated_at FROM monitors WHERE monitor_id = %s"
    return w.sql(sql, [monitor])[0]


def plant(w: MonitorWorld, name: str, **values: Any) -> UUID:
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        return insert_monitor(conn, mid(name), w.account, **values)


def sweep_ran(w: MonitorWorld, through: int) -> None:
    """What M4a.2's sweep leaves: its cursor and time."""
    w.sql("UPDATE instance_state SET value = to_jsonb(%s::bigint) WHERE key = 'monitor_eval_through'", [through])
    w.sql("UPDATE instance_state SET value = to_jsonb(now() + interval '1 second') WHERE key = 'monitor_eval_at'")


def in_tx(w: MonitorWorld, step: Any, *args: Any) -> Any:
    async def body() -> Any:
        async with await connect(as_api(w.db.dsn)) as conn, conn.transaction():
            return await step(conn, *args)

    return run(body())


@pytest.fixture
def w(db: Database) -> MonitorWorld:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
    return monitor_world(db)


def test_pause_resume_and_the_frozen_fields(w: MonitorWorld) -> None:
    monitor = plant(w, "pause")
    sweep_ran(w, clock(w) + 40)
    path = f"/v1/monitors/mon_{monitor}"
    before = w.call("GET", path).json()["data"]
    paused = w.call("PATCH", path, json={"status": "paused"}).json()["data"]
    assert (paused["evaluated_through"], paused["last_evaluated_at"]) == (before["evaluated_through"],
                                                                         before["last_evaluated_at"])  # fmt: skip
    assert state(w, monitor)[2] == clock(w) + 40  # watch_from = max(watch_from, monitor_eval_through)
    sweep_ran(w, clock(w) + 90)  # frozen: a later sweep moves nothing
    assert w.call("GET", path).json()["data"]["evaluated_through"] == clock(w) + 40
    w.sql("UPDATE ingest_clock SET seq = seq + 100")
    resumed = w.call("PATCH", path, json={"status": "active"}).json()["data"]
    assert resumed["status"] == "active" and state(w, monitor)[2] == clock(w)  # no backfill
    assert w.call("PATCH", path, json={"status": "paused"}).status_code == 200


def test_failure_threshold_master_replacement_and_delete(w: MonitorWorld) -> None:
    hook, poll, paused = plant(w, "hook"), plant(w, "poll", channel="poll"), plant(w, "paused", status="paused")
    for monitor in (hook, paused):
        w.sql("INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq) "
              "VALUES (uuidv7(), %s, 1, 1)", [monitor])  # fmt: skip
    w.sql("INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq, state) "
          "VALUES (uuidv7(), %s, 2, 2, 'delivering')", [hook])  # the attempt that crossed the threshold  # fmt: skip
    watch = state(w, hook)[2]
    sweep_ran(w, clock(w) + 7)
    assert in_tx(w, lifecycle.suspend_for_failure, hook) is True
    assert state(w, hook)[:3] == ("suspended", "webhook_failing", watch)  # still evaluated: nothing frozen
    found = w.sql("SELECT state::text FROM webhook_deliveries WHERE monitor_id = %s ORDER BY first_match_seq", [hook])
    assert found == [("cancelled",), ("delivering",)]  # pending cancelled; the attempt in flight left to its outcome
    assert in_tx(w, lifecycle.suspend_for_failure, hook) is False  # only from active
    assert w.sql("SELECT state::text FROM webhook_deliveries WHERE monitor_id = %s", [paused]) == [("pending",)]  # held
    assert in_tx(w, lifecycle.master_replaced) == 2
    assert state(w, hook)[:3] == ("suspended", "secret_reset_required", clock(w) + 7)  # frozen: it was evaluated
    assert state(w, paused)[:3] == ("suspended", "secret_reset_required", watch)  # already frozen at its pause
    assert state(w, poll)[0] == "active"
    assert w.sql("SELECT count(*) FROM webhook_deliveries WHERE state IN ('pending', 'delivering')")[0][0] == 0
    w.sql("INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq) "
          "VALUES (uuidv7(), %s, 2, 2)", [hook])  # fmt: skip
    assert w.call("DELETE", f"/v1/monitors/mon_{hook}").status_code == 204
    assert w.sql("SELECT count(*) FROM webhook_deliveries WHERE monitor_id = %s", [hook])[0][0] == 0  # cascaded


def test_account_suspension_and_unsuspension_keep_three_and_three(w: MonitorWorld) -> None:
    active = [plant(w, f"a{i}") for i in range(3)]
    failing = [plant(w, f"f{i}", status="suspended", reason="webhook_failing") for i in range(3)]
    assert w.sql(EVALUATED)[0][0] == 6
    w.sql("UPDATE accounts SET status = 'suspended', suspended_at = now() WHERE account_id = %s", [w.account])
    in_tx(w, lifecycle.account_suspended, w.account)
    assert {state(w, m)[1] for m in active} == {"account_suspended"}
    assert {state(w, m)[1] for m in failing} == {"webhook_failing"}
    assert w.sql(EVALUATED)[0][0] == 0  # outside the evaluated (and deliverable) states
    w.sql("UPDATE ingest_clock SET seq = seq + 50")
    w.sql("UPDATE accounts SET status = 'active', suspended_at = NULL WHERE account_id = %s", [w.account])
    in_tx(w, lifecycle.account_unsuspended, w.account)
    states = [state(w, m) for m in (*active, *failing)]
    assert [s[:2] for s in states] == [("active", None)] * 3 + [("suspended", "webhook_failing")] * 3
    assert {s[2] for s in states} == {clock(w)}  # watch_from = the clock at unsuspension


def test_an_activation_after_the_account_is_suspended_is_refused_under_the_lock(w: MonitorWorld) -> None:
    """Admission read the account active; a suspension committed before the activation's lock is seen under it."""
    plant(w, "held", status="paused")
    w.sql("UPDATE accounts SET status = 'suspended', suspended_at = now() WHERE account_id = %s", [w.account])
    in_tx(w, lifecycle.account_suspended, w.account)
    with pytest.raises(ProblemError, match=r"^account-suspended"):
        in_tx(w, lambda conn: limits.check(conn, w.account, load_quotas(), creating=False))


def test_ep11_without_a_query_carries_retrieval_degraded_while_the_leg_is_not_on(w: MonitorWorld) -> None:
    hybrid, lexical = plant(w, "hybrid"), plant(w, "lexical", retrieval="lexical")

    def codes(monitor: UUID) -> set[str]:
        done = w.call("PATCH", f"/v1/monitors/mon_{monitor}", json={"name": "renamed"})
        assert done.status_code == 200, done.text
        return {n["code"] for n in done.json()["notices"]}

    assert "retrieval-degraded" in codes(hybrid)  # θ unset: the leg is off
    assert "retrieval-degraded" not in codes(lexical)
    w.sql("UPDATE embedding_spaces SET monitor_theta = 0.3 WHERE space_id = 1")
    assert "retrieval-degraded" in codes(hybrid)  # pending: no embedding
    w.sql("UPDATE monitors SET query_space_id = 1, query_embedding = array_fill(0.03::real, ARRAY[1024])::halfvec "
          "WHERE monitor_id = %s", [hybrid])  # fmt: skip
    assert "retrieval-degraded" not in codes(hybrid)  # on


def test_a_vector_of_a_space_no_longer_active_is_not_stored(w: MonitorWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """A switch between the call and the write: the vector's space is not the active one, so both columns stay null."""

    async def stale(*_: Any) -> QueryEmbedding:
        return QueryEmbedding(vector=QueryVector(2, np.full(1024, 0.03, dtype=np.float16)))

    monkeypatch.setattr("es.api.routes.monitors.embed_monitor_query", stale)
    monitor = make(w, "harbour pilot", "lexical").json()["data"]["monitor_id"].removeprefix("mon_")
    assert w.sql("SELECT query_space_id, query_embedding IS NULL FROM monitors WHERE monitor_id = %s",
                 [monitor]) == [(None, True)]  # fmt: skip


def test_the_ep11_transaction_rechecks_the_state_it_started_from(w: MonitorWorld) -> None:
    monitor = plant(w, "racing")

    class Racing(ScriptedGuard):
        async def check(self, url: str) -> str | None:
            if len(self.checked) == 0:  # another request pauses the monitor between the plan and the transaction
                w.sql("UPDATE monitors SET status = 'paused' WHERE monitor_id = %s", [monitor])
            return await super().check(url)

    w.app.state.es.services.monitors.url_guard = guard = Racing()
    done = w.call("PATCH", f"/v1/monitors/mon_{monitor}", json={"webhook_url": "https://hooks.example/b"})
    assert done.status_code == 200 and len(guard.checked) == 2  # planned again from the new state
    assert state(w, monitor)[0] == "paused"


def make(w: MonitorWorld, q: str, retrieval: str) -> Any:
    return w.call(
        "POST", "/v1/monitors", json={"name": q, "query": {"q": q, "retrieval": retrieval}, "channel": "poll"}
    )


def test_the_query_embedding_at_create_change_fault_and_monitor_embed(w: MonitorWorld) -> None:
    run(record_opt_out(w.db.dsn))
    assert [p["name"] for p in make(w, "lifeboat drill", "semantic").json()["invalid_params"]] == ["query.retrieval"]
    assert [p["name"] for p in make(w, "the and", "lexical").json()["invalid_params"]] == ["query.q"]
    w.sql("UPDATE embedding_spaces SET monitor_theta = 0.3 WHERE space_id = 1")
    calls = len(w.embed.calls_to("embed"))
    lexical = make(w, "lifeboat drill", "lexical")
    assert len(w.embed.calls_to("embed")) == calls + 1  # one call in every mode, the dry run none
    monitor = lexical.json()["data"]["monitor_id"].removeprefix("mon_")
    assert w.sql("SELECT query_space_id, query_embedding IS NOT NULL FROM monitors WHERE monitor_id = %s",
                 [monitor]) == [(1, True)]  # fmt: skip
    w.call("PATCH", f"/v1/monitors/mon_{monitor}", json={"query": {"q": "harbour pilot", "retrieval": "hybrid"}})
    assert len(w.embed.calls_to("embed")) == calls + 2
    w.embed.fail_next("timeout")
    pending = make(w, "storm surge", "hybrid")
    assert pending.status_code == 201
    assert {n["code"] for n in pending.json()["notices"]} >= {"retrieval-degraded"}
    filled = pending.json()["data"]["monitor_id"].removeprefix("mon_")
    before = w.sql("SELECT watch_from, updated_at FROM monitors WHERE monitor_id = %s", [filled])
    cursor = w.sql("SELECT value FROM instance_state WHERE key = 'monitor_eval_through'")
    assert w.sql("SELECT query_embedding IS NULL FROM monitors WHERE monitor_id = %s", [filled]) == [(True,)]
    fake = FakeVoyage()
    handler = make_monitor_embed(lambda: QueryEmbedder(lambda: fake), SpendLedger())
    run(handler(cast(Any, _Ctx(as_worker(w.db.dsn)))))
    assert fake.calls_to("embed")[0].inputs["texts"] == ["storm surge"]
    assert w.sql("SELECT query_space_id, query_embedding IS NOT NULL FROM monitors WHERE monitor_id = %s",
                 [filled]) == [(1, True)]  # fmt: skip
    assert w.sql("SELECT watch_from, updated_at FROM monitors WHERE monitor_id = %s", [filled]) == before
    assert w.sql("SELECT value FROM instance_state WHERE key = 'monitor_eval_through'") == cursor
    assert w.sql("SELECT count(*) FROM spend_calls WHERE account_id = %s", [w.account])[0][0] >= 1  # metered


def test_the_space_switch_writes_both_columns_or_nulls_both(w: MonitorWorld) -> None:
    kept, lost = plant(w, "kept"), plant(w, "lost")
    w.sql("INSERT INTO embedding_spaces (space_id, provider, model, dimension, output_dtype, input_template_version, "
          "digest) VALUES (2, 'voyage', 'next', 1024, 'float', 'v2', '\\x02')")  # fmt: skip
    run(record_opt_out(w.db.dsn))
    fake = FakeVoyage()
    fake.fail_next("timeout")  # the first monitor's staging call fails: it is left out and becomes pending
    staged = in_tx(w, stage_space_vectors, QueryEmbedder(lambda: fake, space_id=2), BudgetConfig.from_quotas())
    assert len(fake.calls_to("embed")) >= 2 and {v.space_id for v in staged.values()} == {2}
    assert len(staged) == 1  # staged in the new space while space 1 is still active
    vector = QueryVector(2, np.full(1024, 0.03, dtype=np.float16))
    in_tx(w, switch_space, 2, {kept: vector})
    found = {r[0]: r[1:] for r in w.sql("SELECT monitor_id, query_space_id, query_embedding IS NULL FROM monitors")}
    assert found[kept] == (2, False) and found[lost] == (None, True)
    with pytest.raises(ValueError, match="another space"):
        in_tx(w, switch_space, 1, {kept: vector})


def test_the_dry_run_makes_no_voyage_call(w: MonitorWorld) -> None:
    spec = rules.QuerySpec("harbor ferry", "hybrid", (), (), True)
    calls = len(w.embed.calls)

    async def body() -> int:
        async with await connect(as_api(w.db.dsn)) as conn:
            return await rules.dry_run(conn, spec, None, 0.3)

    assert run(body()) == 0 and len(w.embed.calls) == calls


def test_the_day_counters(w: MonitorWorld) -> None:
    monitor = plant(w, "capped")
    w.sql("UPDATE monitors SET day_match_date = current_date - 1, day_match_count = 200, day_matches_dropped = 3 "
          "WHERE monitor_id = %s", [monitor])  # fmt: skip
    today = w.sql("SELECT (now() AT TIME ZONE 'UTC')::date")[0][0]
    assert in_tx(w, record_day, [(monitor, 2, 0)]) == {monitor: DayCounters(today, 2, 0)}  # a new day resets both
    assert in_tx(w, record_day, [(monitor, 0, 5)]) == {monitor: DayCounters(today, 2, 5)}
    assert w.sql("SELECT count(*) FROM monitor_matches")[0][0] == 0  # a drop is counted, never stored


def test_two_concurrent_creations_cannot_both_pass_a_per_account_limit(w: MonitorWorld) -> None:
    for i in range(2):
        plant(w, f"c{i}")
    quotas = load_quotas()

    async def body() -> list[str]:
        outcome: list[str] = []
        async with await connect(as_api(w.db.dsn)) as a, await connect(as_api(w.db.dsn)) as b:
            await a.execute("BEGIN")
            await limits.check(a, w.account, quotas, creating=True)
            await a.execute("SELECT 1")
            await b.execute("BEGIN")
            second = asyncio.create_task(limits.check(b, w.account, quotas, creating=True))
            await asyncio.sleep(0.3)
            outcome.append("blocked" if not second.done() else "passed")
            await a.execute("INSERT INTO monitors (monitor_id, account_id, name, channel, watch_from, q, query_tsq) "
                            "VALUES (uuidv7(), %s, 'x', 'poll', 0, 'x', 'x')", [w.account])  # fmt: skip
            await a.execute("COMMIT")
            try:
                await second
                outcome.append("passed")
            except Exception as exc:
                outcome.append(getattr(exc, "extensions", {}).get("limit", type(exc).__name__))
            await b.execute("ROLLBACK")
        return outcome

    assert run(body()) == ["blocked", "monitors_active"]


@dataclass
class _Ctx:
    """The ``JobContext`` members ``monitor_embed`` reads: a pool's ``connection``."""

    dsn: str

    @property
    def pool(self) -> Any:
        return self

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[Any]:
        async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            yield conn
