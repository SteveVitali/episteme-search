"""The worker half of the ops check over seeded tables, as ``es_worker`` (Part 09 §9.11's "worker" rows; REQ-D1-27,
REQ-C1-29, REQ-D2-08, REQ-C4-25's alerts, REQ-C6-32's database conditions, REQ-C5-17's lag clause; and REQ-C3-20's
``ccnews_stalled`` alert, found later, owned by M1.6b, discharged here). One breach and one non-breach fixture per row,
the once-an-hour rule through the bridge, and a failing row that hides no other."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from es.clock import FakeClock
from es.config.ops import HotSet, OpsConfig, load_ops
from es.ingest.freshness import LAST_NEW_PATH_KEY, STALL_EVENT
from es.obs.ops_alert import AlertBridge
from es.ops.ops_check import Breach, OpsCheck, hot_set_bytes
from tests.support.ask import ask_world
from tests.support.database import Database
from tests.support.shell import db_now, owner
from tests.unit.test_ops_alert import a2_matches

FAR = date(2099, 1, 1)


def config(hot: HotSet | None = None, *, dmca: date | None = FAR, domain: date | None = FAR) -> OpsConfig:
    return OpsConfig(hot or load_ops().hot_set, dmca, domain)


def run(db: Database, check: OpsCheck, row: Callable[[OpsCheck], Callable[[Any], Awaitable[list[Breach]]]]) -> set[str]:
    async def body() -> set[str]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
            return {b.check for b in await row(check)(conn)}

    return asyncio.run(body())


def checker(db: Database, tmp_path: Path, cfg: OpsConfig | None = None) -> OpsCheck:
    return OpsCheck(FakeClock(db_now(db)), tmp_path / "none.json", cfg or config())


def test_a_fresh_database_breaches_no_worker_row(db: Database, tmp_path: Path) -> None:
    check = checker(db, tmp_path)

    async def body() -> list[Breach]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
            return await check.run_once(conn)

    assert asyncio.run(body()) == []


def test_req_d2_08_the_hot_set_is_the_hot_tiers_relation_sizes_on_a_fixture(db: Database, tmp_path: Path) -> None:
    """REQ-D2-08, REQ-C1-29: the sum of ``pg_relation_size`` over ``search_docs``, ``search_text`` and their indexes,
    and the indexes of ``documents`` (not its heap), from a catalog read of its own; it grows with the corpus."""
    independent = """
    SELECT pg_relation_size('search_docs') + pg_relation_size('search_text')
         + (SELECT coalesce(sum(pg_relation_size(format('%I', indexname)::regclass)), 0) FROM pg_indexes
             WHERE schemaname = 'public' AND tablename IN ('search_docs', 'search_text', 'documents'))
    """
    hot = load_ops().hot_set

    def measured() -> int:
        async def body() -> int:
            async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
                return await hot_set_bytes(conn, hot)

        return asyncio.run(body())

    empty = measured()
    assert empty == owner(db, independent)[0][0]
    ask_world(db, {f"d{n}": {"body": "A boat sails along the river. " * 40} for n in range(40)})
    owner(db, "VACUUM search_text")  # TOAST excluded, main forks only: let the sizes settle
    grown = measured()
    assert grown > empty and grown == owner(db, independent)[0][0]
    assert owner(db, "SELECT pg_relation_size('documents')")[0][0] > 0  # a heap the metric leaves out (lever 1's side)
    for ticket, alert, expected in ((grown, grown + 1, set()), (grown - 1, grown + 1, {"hot-set-ticket"}),
                                    (grown - 2, grown - 1, {"hot-set"})):  # fmt: skip
        cfg = config(HotSet(hot.tables, hot.indexes_of, ticket, alert))
        assert run(db, checker(db, tmp_path, cfg), lambda c: c.hot_set) == expected


def test_req_c3_20_ccnews_stalled_fires_after_six_hours(db: Database, tmp_path: Path) -> None:
    """REQ-C3-20 (found later; M1.6b's id): the stall fixture at 6 hours raises ``ccnews_stalled``."""
    check = checker(db, tmp_path)
    assert run(db, check, lambda c: c.ccnews_stalled) == set()  # before the first path: no age
    now = check._clock.now()
    owner(db, "INSERT INTO instance_state (key, value) VALUES (%s, to_jsonb(%s::text))",
          [LAST_NEW_PATH_KEY, (now - timedelta(hours=6)).isoformat()])  # fmt: skip
    assert run(db, check, lambda c: c.ccnews_stalled) == set()  # exactly 6 h
    check._clock.advance(timedelta(seconds=1))  # type: ignore[attr-defined]
    assert run(db, check, lambda c: c.ccnews_stalled) == {STALL_EVENT}


def test_a_safety_record_not_uploaded_alerts_at_once_or_a_suspension_after_5_minutes(
    db: Database, tmp_path: Path
) -> None:
    check = checker(db, tmp_path)
    insert = (
        "INSERT INTO ops_journal (op, table_name, pk, row_image, at, mirrored_at) "
        "VALUES (%s, 't', '{{}}', '{{}}', {}, {})"
    )
    owner(db, insert.format("now() - interval '1 hour'", "now()"), ["revoke_key"])  # uploaded
    owner(db, insert.format("now()", "NULL"), ["ban"])  # a suspension's upload, retried for 5 minutes
    assert run(db, check, lambda c: c.safety_records) == set()
    owner(db, insert.format("now() - interval '5 minutes 1 second'", "NULL"), ["ban"])
    assert run(db, check, lambda c: c.safety_records) == {"safety-record-unsaved"}
    owner(db, "DELETE FROM ops_journal WHERE op = 'ban'")
    owner(db, insert.format("now()", "NULL"), ["suppress"])  # --mirror-later: at once
    assert run(db, check, lambda c: c.safety_records) == {"safety-record-unsaved"}


def month_row(db: Database, budget: str, committed: int, cap: int = 1000) -> None:
    owner(db, "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) VALUES "
              "(%s, (date_trunc('month', now() AT TIME ZONE 'UTC'))::date, %s, %s) ON CONFLICT (budget, period_start) "
              "DO UPDATE SET cap_micro_usd = EXCLUDED.cap_micro_usd, "
              "committed_micro_usd = EXCLUDED.committed_micro_usd",
          [budget, cap, committed])  # fmt: skip


@pytest.mark.parametrize(
    ("budget", "committed", "expected"),
    [("llm_month", 499, set()), ("llm_month", 500, {"llm_month-50"}), ("llm_month", 800, {"llm_month-80"}),
     ("llm_month", 1000, {"llm_month-100"}), ("voyage_month", 799, set()), ("voyage_month", 800, {"voyage_month-80"}),
     ("voyage_month", 1000, {"voyage_month-100"}), ("variable_month", 1000, set())],
)  # fmt: skip
def test_the_month_budgets_at_their_thresholds(
    db: Database, tmp_path: Path, budget: str, committed: int, expected: set[str]
) -> None:
    """§9.11, §6.13: ``llm_month`` at 50, 80 and 100%; ``voyage_month`` at 80 and 100%."""
    month_row(db, budget, committed)
    assert run(db, checker(db, tmp_path), lambda c: c.budgets) == expected


def test_the_gcp_ratio_alerts_and_applies_the_cut(db: Database, tmp_path: Path) -> None:
    """§9.2: a control file of the current month at 1.0 or more raises ``gcp-budget`` and cuts ``variable_month``."""
    check = checker(db, tmp_path)
    now = check._clock.now()
    path = tmp_path / "none.json"
    for month, ratio, expected in ((now.strftime("%Y-%m"), 0.99, set()), ("2000-01", 1.5, set()),
                                   (now.strftime("%Y-%m"), 1.0, {"gcp-budget"})):  # fmt: skip
        path.write_text(json.dumps({"month": month, "ratio": ratio, "written_at": now.isoformat()}))
        assert run(db, check, lambda c: c.gcp_budget) == expected
    caps = owner(db, "SELECT cap_micro_usd FROM spend_budgets WHERE budget = 'variable_month' "
                     "AND period_start = (date_trunc('month', now() AT TIME ZONE 'UTC'))::date")  # fmt: skip
    assert caps == [(22_930_000,)]  # §9.2's $22.93


def test_renewal_dates(db: Database, tmp_path: Path) -> None:
    today = date(2027, 6, 15)  # fixed: no 29 February within three years of a case, on any day the suite runs
    clock = FakeClock(datetime.combine(today, time(12), UTC))
    dmca_at = today.replace(year=today.year - 3)  # it ends today: 0 days left
    cases: list[tuple[dict[str, date | None], set[str]]] = [
        ({"dmca": dmca_at + timedelta(days=61), "domain": today + timedelta(days=15)}, set()),
        ({"dmca": dmca_at + timedelta(days=59), "domain": today + timedelta(days=15)}, {"dmca-designation"}),
        ({"dmca": dmca_at + timedelta(days=61), "domain": today + timedelta(days=14)}, set()),  # §9.11: < 14 days
        ({"dmca": dmca_at + timedelta(days=61), "domain": today + timedelta(days=13)}, {"domain-registration"}),
        ({"dmca": None, "domain": None}, {"domain-registration"}),  # Q-112: no DMCA date, no designation, no alert
    ]
    for dates, expected in cases:
        check = OpsCheck(clock, tmp_path / "none.json", config(dmca=dates["dmca"], domain=dates["domain"]))
        assert run(db, check, lambda c: c.renewals) == expected, dates


def test_req_b2_23_the_dmca_alert_fires_60_days_before_the_three_year_expiry_and_not_a_day_earlier(
    db: Database, tmp_path: Path
) -> None:
    """REQ-B2-23 (M4c.6 AC-7; ADR-080 decision 8): the designation registered on 2027-03-15 lasts three years (Part 02
    §2.9) and ends on 2030-03-15; the ops check on a fake clock is quiet on 2030-01-13 (61 days left) and alerts from
    2030-01-14 (60 days left), the day RB-9's renewal starts. A 29 February registration ends on 28 February."""
    registered = date(2027, 3, 15)
    assert config(dmca=registered).dmca_expires == date(2030, 3, 15)
    assert config(dmca=date(2028, 2, 29)).dmca_expires == date(2031, 2, 28)
    for today, expected in [(date(2030, 1, 13), set()), (date(2030, 1, 14), {"dmca-designation"}),
                            (date(2030, 3, 15), {"dmca-designation"})]:  # fmt: skip
        clock = FakeClock(datetime.combine(today, time(12), UTC))
        check = OpsCheck(clock, tmp_path / "none.json", config(dmca=registered))
        assert run(db, check, lambda c: c.renewals) == expected, today
    clock = FakeClock(datetime.combine(date(2030, 1, 14), time(0), UTC))
    found = asyncio.run(OpsCheck(clock, tmp_path / "none.json", config(dmca=registered)).renewals(None))
    assert [(b.check, b.detail, b.fields) for b in found] == [("dmca-designation", "60 days left", {"days_left": 60})]


def account(db: Database, at: str = "now()") -> uuid.UUID:
    account_id = uuid.uuid4()
    owner(db, f"INSERT INTO accounts (account_id, github_user_id, github_login, tos_version, tos_accepted_at, "  # noqa: S608
              f"eligibility_affirmed_at, created_at) VALUES (%s, %s, 'user', 'v1', now(), now(), {at})",
          [account_id, uuid.uuid4().int % 10**12])  # fmt: skip
    return account_id


def leaked_keys(db: Database, count: int) -> None:
    holder = account(db, "now() - interval '1 day'")
    for n in range(count):
        owner(db, "INSERT INTO api_keys (key_id, account_id, secret_sha256, display_prefix, name, scopes, status, "
                  "revoked_at, revoked_reason) VALUES (%s, %s, %s, %s, 'k', '{}', 'revoked', now(), 'leak_url')",
              [uuid.uuid4(), holder, uuid.uuid4().bytes * 2, f"esk_{n:08d}"])  # fmt: skip


def test_signups_and_leak_revocations(db: Database, tmp_path: Path) -> None:
    """§8.12: more than 50 accounts in an hour; more than 5 leak revocations in a day."""
    check = checker(db, tmp_path)
    for _ in range(50):
        account(db)
    account(db, "now() - interval '61 minutes'")
    leaked_keys(db, 5)
    assert run(db, check, lambda c: c.counts) == set()
    account(db)
    leaked_keys(db, 1)
    assert run(db, check, lambda c: c.counts) == {"signups-hour", "leak-revocations"}


def call(db: Database, **values: Any) -> None:
    row = {"call_id": uuid.uuid4(), "reserved_micro_usd": 10, "provider": "anthropic", "feature": "ask",
           "state": "settled", "budgets": ["llm_day"], "model": "m", **values}  # fmt: skip
    names = ", ".join(row)
    owner(db, f"INSERT INTO spend_calls ({names}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))  # noqa: S608


def test_failed_jobs_orphans_and_the_vendor_block(db: Database, tmp_path: Path) -> None:
    """§3.8 ``dead`` and §4.3 ``failed`` alert; §6.13: an orphaned settlement or the vendor block set, any."""
    check = checker(db, tmp_path)
    owner(db, "INSERT INTO jobs (kind, natural_key, state, updated_at) VALUES ('k', 'a', 'dead', now() - interval "
              "'2 hours'), ('k', 'b', 'succeeded', now())")  # fmt: skip
    call(db, state="orphaned", settled_at=db_now(db) - timedelta(hours=2))
    assert run(db, check, lambda c: c.counts) == set()
    owner(db, "INSERT INTO jobs (kind, natural_key, state, updated_at) VALUES ('ingest_file', 'c', 'failed', now())")
    call(db, state="orphaned", settled_at=db_now(db))
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('llm_vendor_block', '{}')")
    assert run(db, check, lambda c: c.counts) == {"jobs-failed", "llm-orphaned", "llm-vendor-block"}


def test_a_job_refused_a_client_disabled_by_configuration_is_not_counted_failed(db: Database, tmp_path: Path) -> None:
    """D-M4c.10-10 (ADR-087): ``jobs-failed`` leaves out a ``failed`` job whose ``last_error`` code is in
    ``CONFIGURATION_REFUSALS`` (the hourly ``ccnews_list`` while the CC-NEWS client is disabled); a missing secret's
    ``real_client_refused``, any other code and a ``dead`` job with the excluded code still count."""
    check = checker(db, tmp_path)
    disabled = "es.sources.ccnews.client.ClientDisabledError:ccnews_client_disabled"
    insert = "INSERT INTO jobs (kind, natural_key, state, updated_at, last_error) VALUES (%s, %s, %s, now(), %s)"
    owner(db, insert, ["ccnews_list", "l1", "failed", disabled])
    owner(db, insert, ["ccnews_list", "l2", "failed", disabled])
    assert run(db, check, lambda c: c.counts) == set()
    for key, state, error in (("m", "failed", "es.vendors.factory.RealClientRefusedError:real_client_refused"),
                              ("o", "failed", "es.worker.queue.SomeError:other_code"), ("n", "failed", None),
                              ("d", "dead", disabled)):  # fmt: skip
        owner(db, "DELETE FROM jobs WHERE kind = 'k'")
        owner(db, insert, ["k", key, state, error])
        assert run(db, check, lambda c: c.counts) == {"jobs-failed"}, (state, error)


def test_stop_reason_rates_over_a_week(db: Database, tmp_path: Path) -> None:
    """§6.13: ``max_tokens`` above 1% per route; ``model_declined`` above 0.5% of Ask turns in a week."""
    check = checker(db, tmp_path)
    for n in range(200):
        call(db, stop_reason="max_tokens" if n < 2 else ("refusal" if n == 2 else "end_turn"))
    call(db, stop_reason="max_tokens", created_at=db_now(db) - timedelta(days=8))  # outside the week
    assert run(db, check, lambda c: c.stop_rates) == set()  # 2 of 201 is under 1%; 1 of 201 under 0.5%
    call(db, stop_reason="max_tokens")
    call(db, stop_reason="refusal")
    assert run(db, check, lambda c: c.stop_rates) == {"max_tokens-ask", "model_declined"}  # 3 of 203; 2 of 203


def test_llm_day_exhausted_three_days_running(db: Database, tmp_path: Path) -> None:
    check = checker(db, tmp_path)
    day = "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) VALUES " \
          "('llm_day', (now() AT TIME ZONE 'UTC')::date - %s, 100, %s)"  # fmt: skip
    for back, committed in ((1, 100), (2, 120), (3, 99), (0, 100)):
        owner(db, day, [back, committed])
    assert run(db, check, lambda c: c.llm_day) == set()
    owner(db, "UPDATE spend_budgets SET committed_micro_usd = 100 WHERE budget = 'llm_day' AND cap_micro_usd = 100 "
              "AND committed_micro_usd = 99")  # fmt: skip
    assert run(db, check, lambda c: c.llm_day) == {"llm_day-exhausted"}


def test_the_monitor_lag_alerts_once_it_stays_above_zero_for_15_minutes(db: Database, tmp_path: Path) -> None:
    """§7.8, REQ-C5-17's alert clause: the sweep has not reached the clock value of more than 15 min ago."""
    check = checker(db, tmp_path)
    clock: FakeClock = check._clock  # type: ignore[assignment]

    def at(seq: int, through: int) -> set[str]:
        owner(db, "UPDATE ingest_clock SET seq = %s", [seq])
        owner(
            db, "UPDATE instance_state SET value = to_jsonb(%s::bigint) WHERE key = 'monitor_eval_through'", [through]
        )
        return run(db, check, lambda c: c.monitor_lag)

    assert at(10, 9) == set()
    clock.advance(timedelta(minutes=16))
    assert at(20, 12) == set()  # behind, but past where the clock stood 16 minutes ago
    clock.advance(timedelta(minutes=16))
    assert at(30, 15) == {"monitors-lag"}  # not yet at 20, the value of 16 minutes ago
    clock.advance(timedelta(minutes=1))
    assert at(31, 31) == set()


def test_every_breach_reaches_a2_once_an_hour_and_a_failing_row_hides_no_other(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = checker(db, tmp_path, config(domain=None))  # Q-112: an unset DMCA date is quiet; the domain's is not
    stream = io.StringIO()
    bridge = AlertBridge("worker", stream, check._clock)
    source = logging.getLogger("es.ops.check")
    source.addHandler(bridge)

    async def broken(conn: Any) -> list[Breach]:
        raise RuntimeError("a row failed")

    monkeypatch.setattr(check, "llm_day", broken)

    async def body() -> list[Breach]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
            return await check.run_once(conn)

    try:
        for _ in range(3):
            found = asyncio.run(body())
            check._clock.advance(timedelta(minutes=1))  # type: ignore[attr-defined]
        assert {b.check for b in found} == {"domain-registration", "ops-check-error"}
        written = [json.loads(line) for line in stream.getvalue().splitlines()]
        assert sorted(w["check"] for w in written) == ["domain-registration", "ops-check-error"]  # 3 runs, once each
        assert all(a2_matches(line) for line in stream.getvalue().splitlines())
        check._clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]
        asyncio.run(body())
        assert len(stream.getvalue().splitlines()) == 4
    finally:
        source.removeHandler(bridge)


def test_the_worker_runs_the_ops_check_as_a_resident_loop_with_the_hourly_metrics_line(
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``Worker(ops_check=…)`` (§3.8, §9.11): the pass runs over the worker's own pool beside the job loops, with no
    job; the first pass writes the ``ops.metrics`` line, the next within the hour does not; a failing
    ``llm_metrics`` raises ``ops-check-error`` and never ends the loop (the worker would stop with it)."""
    from es.worker.worker import Worker
    from tests.fakes.queue_kinds import FAST, registry

    check = checker(db, tmp_path)
    passes: list[int] = []

    async def counted(pool: Any) -> None:
        await check.run(pool)
        passes.append(1)

    async def serve() -> None:
        worker = Worker(db.dsn_as("es_worker"), registry(), FAST, ops_check=counted)
        task = asyncio.create_task(worker.run())
        try:
            for _ in range(200):
                if passes:
                    break
                await asyncio.sleep(0.05)
        finally:
            worker.stop()
            await asyncio.wait_for(task, 10)

    capsys.readouterr()
    asyncio.run(serve())
    assert passes
    # bare JSON on standard error, never through a formatter: the Ops Agent's parse_json reads it (§9.11)
    lines = [json.loads(out) for out in capsys.readouterr().err.splitlines() if '"ops.metrics"' in out]
    assert [line["process"] for line in lines] == ["worker"] and "routes" in lines[0]["llm"]
    assert lines[0]["severity"] == "INFO"

    async def broken(conn: Any) -> dict[str, Any]:
        raise RuntimeError("metrics failed")

    monkeypatch.setattr("es.ops.ops_check.llm_metrics", broken)
    caplog.clear()
    pool_runs = 0

    async def twice() -> None:
        nonlocal pool_runs
        from psycopg_pool import AsyncConnectionPool

        async with AsyncConnectionPool(db.dsn_as("es_worker"), min_size=1, max_size=1,
                                       kwargs={"autocommit": True}) as pool:  # fmt: skip
            await check.run(pool)  # within the hour: no line, and the broken reader is not called
            check._clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]
            await check.run(pool)
            pool_runs = 2

    asyncio.run(twice())
    assert pool_runs == 2
    assert "ALERT ops-check-error: llm_metrics RuntimeError" in [r.getMessage() for r in caplog.records]
    written = [json.loads(out) for out in capsys.readouterr().err.splitlines() if '"ops.metrics"' in out]
    assert [line["llm"] for line in written] == [None]


def _leaves(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in _leaves(item)]
    return [value]


def test_the_metrics_line_carries_plain_numbers_for_settled_ask_and_summary_rows(
    db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """M4c.7z (ADR-095): ``sum`` over ``bigint`` is ``numeric`` and came back a ``Decimal``, which ``json.dumps``
    refused, ending the worker on its first pass once a settled Ask was in the week. The line now holds plain numbers.
    ``Decimal(1234567) == 1234567``, so the leaf types are asserted, not only the values."""
    from decimal import Decimal

    from psycopg_pool import AsyncConnectionPool

    from es.ops.ops_check import llm_metrics

    tokens = {"input_tokens": 900, "output_tokens": 60, "thinking_tokens": 25, "cache_read_tokens": 3000,
              "cache_write_tokens": 200}  # fmt: skip
    call(db, feature="ask", settled_micro_usd=1_234_567, **tokens)
    call(db, feature="ask", settled_micro_usd=1, **tokens)
    call(db, feature="summary", settled_micro_usd=4_321, **tokens)
    check = checker(db, tmp_path)

    async def body() -> dict[str, Any]:
        async with AsyncConnectionPool(db.dsn_as("es_worker"), min_size=1, max_size=1,
                                       kwargs={"autocommit": True}) as pool:  # fmt: skip
            await check.run(pool)
            async with pool.connection() as conn:
                return await llm_metrics(conn)

    capsys.readouterr()
    direct = asyncio.run(body())
    lines = [json.loads(out) for out in capsys.readouterr().err.splitlines() if '"ops.metrics"' in out]
    assert [line["process"] for line in lines] == ["worker"]
    llm = lines[0]["llm"]
    assert llm["routes"]["ask"]["cost_micro_usd"] == 1_234_568 and llm["routes"]["ask"]["calls"] == 2
    assert llm["routes"]["ask"]["cost_per_call_micro_usd"] == 617_284.0
    assert llm["routes"]["summary"]["cost_micro_usd"] == 4_321
    numbers = [leaf for leaf in _leaves(direct) if leaf is not None and not isinstance(leaf, bool)]
    assert numbers and all(type(leaf) in (int, float) for leaf in numbers), [type(leaf) for leaf in numbers]
    assert not any(isinstance(leaf, Decimal) for leaf in _leaves(direct))
    assert direct["routes"]["ask"]["cost_micro_usd"] == 1_234_568


def test_the_second_completed_pass_of_a_process_writes_the_worker_heartbeat(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """M4c.7z (ADR-095): every completed pass after the process's first writes ``instance_state.worker_heartbeat`` (the
    database's clock), which ``/healthz`` reads; a pass that logged ``ops-check-error`` still writes it. A worker that
    dies on its first pass never does, so its age grows past §9.11's 3 min."""
    from psycopg_pool import AsyncConnectionPool

    from es.ops import ops_check
    from es.ops.health import WORKER_HEARTBEAT_KEY

    def key() -> list[tuple[Any, ...]]:
        return owner(db, "SELECT (value #>> '{}')::timestamptz, now() FROM instance_state WHERE key = %s",
                     [WORKER_HEARTBEAT_KEY])  # fmt: skip

    check = checker(db, tmp_path)

    def raising(*args: Any, **kwargs: Any) -> None:
        raise TypeError("not serializable")

    async def passes(count: int) -> None:
        async with AsyncConnectionPool(db.dsn_as("es_worker"), min_size=1, max_size=1,
                                       kwargs={"autocommit": True}) as pool:  # fmt: skip
            for _ in range(count):
                await check.run(pool)
                check._clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]

    asyncio.run(passes(1))
    assert key() == []  # the first pass writes no key
    monkeypatch.setattr(ops_check, "write_metrics_line", raising)
    caplog.clear()
    asyncio.run(passes(1))
    assert "ALERT ops-check-error: metrics TypeError" in [r.getMessage() for r in caplog.records]
    ((written, now),) = key()
    assert timedelta(0) <= now - written < timedelta(seconds=30)  # the second does, after its failed metrics line
    fresh = OpsCheck(check._clock, tmp_path / "none.json", config())  # a new process: its first pass writes nothing
    owner(db, "UPDATE instance_state SET value = to_jsonb(now() - interval '1 hour') WHERE key = %s",
          [WORKER_HEARTBEAT_KEY])  # fmt: skip
    check = fresh
    asyncio.run(passes(1))
    ((written, now),) = key()
    assert now - written >= timedelta(hours=1)
