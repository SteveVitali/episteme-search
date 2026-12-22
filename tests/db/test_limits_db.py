"""The per-IP layers' zero-SQL legs, ``api_rate``, ``key_mint`` and ``purge_limits`` against Postgres (spec Part 08
§8.3, §8.5, §8.6; Part 09 §9.6; Part 03 §3.6.1; REQ-F1-09, REQ-C6-17, REQ-F1-10, REQ-C6-18; M1.2b AC-1 to AC-3).

The application is the production wiring (``tests.support.shell.pg_app``): every application statement runs as
``es_api`` on a clone of the migrated template, and ``pg_stat_statements`` counts them. The fake clock drives the
per-IP buckets (fixed unless a test moves it); the GCRA runs on the database's own clock, as in production.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from psycopg.conninfo import make_conninfo

from es.config.quotas import load_quotas
from es.shell.admission import AdmissionChain, AdmissionContext, Step
from es.shell.auth import outcome
from es.shell.keys import MintError, generate_key, mint_key
from es.shell.limits import (
    API_RATE,
    KEY_MINT,
    LIMIT_CLASSES,
    SIGNUP_GLOBAL,
    SIGNUP_IP,
    account_subject,
    api_rate_limit,
    gcra,
    key_mint_limit,
)
from es.shell.purge import PURGE_LIMITS_SQL, purge_limits
from es.worker.kinds import REGISTRY
from tests.support.api import assert_problem
from tests.support.database import Database
from tests.support.pipeline import job
from tests.support.shell import (
    DOC_URL,
    IP_KEY,
    V4,
    api_dsn,
    api_statement_calls,
    bearer,
    connect,
    http_client,
    make_keys,
    owner,
    pg_app,
    quotas_with,
)

# ---- AC-1 (REQ-F1-09): a flood from one address, zero SQL after the refusal ----------------------------------------


def test_a_flood_from_one_address_gets_429_with_retry_after_and_zero_sql(db: Database, tmp_path: Path) -> None:
    _, (key,) = make_keys(db, 101)
    quotas = quotas_with(tmp_path, rate_minute=6000, rate_burst=1000)  # api_rate out of the way of L1b
    with http_client(pg_app(db, quotas=quotas)) as client:
        assert [client.get(DOC_URL, headers=bearer(key)).status_code for _ in range(100)] == [200] * 100
        before = api_statement_calls(db)
        refused = [client.get(DOC_URL, headers=bearer(key)) for _ in range(200)]
        assert api_statement_calls(db) == before  # no statement after the refusal point
        assert {r.status_code for r in refused} == {429}
        assert_problem(refused[0], "rate-limited")
        assert int(refused[0].headers["retry-after"]) >= 1


# ---- AC-2 (REQ-C6-17, REQ-F1-10): the bad-key flood and the exemption ----------------------------------------------


def test_1000_bad_keys_from_one_address_get_429_after_30_and_no_sql_after_the_first_30(db: Database) -> None:
    with http_client(pg_app(db)) as client:
        statuses: list[int] = []
        calls: list[int] = []
        for _ in range(1000):
            statuses.append(client.get(DOC_URL, headers=bearer(generate_key())).status_code)
            calls.append(api_statement_calls(db))
    assert statuses == [401] * 30 + [429] * 970
    assert calls[29] - calls[0] == 29  # one lookup each for the first 30 (the counter read after each)
    assert calls[-1] == calls[29]  # and none after


def test_after_31_bad_keys_a_known_key_is_served_an_unknown_one_refused_and_a_revoked_known_one_401(
    db: Database,
) -> None:
    _, (known, revoked) = make_keys(db, 102, 2)
    with http_client(pg_app(db)) as client:
        assert client.get(DOC_URL, headers=bearer(known)).status_code == 200
        assert client.get(DOC_URL, headers=bearer(revoked)).status_code == 200
        owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user' "
                  "WHERE display_prefix = %s", [revoked[:12]])  # fmt: skip
        bad = [client.get(DOC_URL, headers=bearer(generate_key())).status_code for _ in range(31)]
        assert bad == [401] * 30 + [429]
        assert client.get(DOC_URL, headers=bearer(known)).status_code == 200
        assert client.get(DOC_URL, headers=bearer(generate_key())).status_code == 429
        before = api_statement_calls(db)
        assert_problem(client.get(DOC_URL, headers=bearer(revoked)), "invalid-credential")
        assert api_statement_calls(db) == before + 1  # the lookup still ran: the revocation held at once


# ---- AC-3 (REQ-C6-18): api_rate ------------------------------------------------------------------------------------


def test_60_calls_in_under_a_second_admit_10_from_the_shipped_quotas(db: Database) -> None:
    limit = api_rate_limit(load_quotas().plan("free"))
    assert (limit.period, limit.burst) == (timedelta(seconds=1), 10)  # rate_minute 60, rate_burst 10 (§10.5)
    subject = account_subject(IP_KEY, make_keys(db, 103, 0)[0])

    async def body() -> tuple[list[bool], float]:
        async with await connect(api_dsn(db)) as conn:
            started = time.monotonic()
            results = [(await gcra(conn, subject, API_RATE, limit)).admitted for _ in range(60)]
            return results, time.monotonic() - started

    admitted, elapsed = asyncio.run(body())
    assert elapsed < 1.0
    assert admitted == [True] * 10 + [False] * 50


def test_api_rate_refuses_with_retry_after_and_the_quota_and_two_keys_share_one_bucket(
    db: Database, tmp_path: Path
) -> None:
    account, (first, second) = make_keys(db, 104, 2)
    quotas = quotas_with(tmp_path, rate_minute=1)  # T = 60 s: no token comes back during the test
    with http_client(pg_app(db, quotas=quotas)) as client:
        statuses = [client.get(DOC_URL, headers=bearer(k)).status_code for _ in range(6) for k in (first, second)]
        assert statuses == [200] * 10 + [429] * 2  # burst 10, across both keys
        body = assert_problem(client.get(DOC_URL, headers=bearer(second)), "rate-limited")
        assert body["quota"] == "rate_minute" and 1 <= body["retry_after"] <= 60
    rows = owner(db, "SELECT subject FROM rate_limits WHERE limit_class = %s", [API_RATE.number])
    assert rows == [(account_subject(IP_KEY, account),)]  # one row for the account, both keys


def test_the_rate_and_burst_come_from_the_quotas_file(db: Database, tmp_path: Path) -> None:
    _, (key,) = make_keys(db, 105)
    _, (other,) = make_keys(db, 106)
    for burst, account_key in ((3, key), (5, other)):
        quotas = quotas_with(tmp_path, rate_minute=1, rate_burst=burst)
        assert api_rate_limit(quotas.plan("free")).burst == burst
        with http_client(pg_app(db, quotas=quotas)) as client:
            statuses = [client.get(DOC_URL, headers=bearer(account_key)).status_code for _ in range(burst + 1)]
        assert statuses == [200] * burst + [429]


def test_step_9_has_committed_before_step_10_runs(db: Database) -> None:
    """No transaction spans steps 9 to 11: when step 10 starts, another connection already sees the row step 9
    wrote, with the ``tat`` step 9 returned, and step 9's connection is idle (autocommit)."""
    account, (key,) = make_keys(db, 107)
    seen: list[Any] = []

    async def step_10(ctx: AdmissionContext) -> None:
        assert outcome(ctx).key is not None
        rows = owner(db, "SELECT tat FROM rate_limits WHERE subject = %s AND limit_class = %s",
                     [account_subject(IP_KEY, account), API_RATE.number])  # fmt: skip
        seen.append((rows, ctx.extras["api_rate_tat"]))

    chain = AdmissionChain()
    chain.install(Step.IDEMPOTENCY, step_10)
    with http_client(pg_app(db, chain=chain)) as client:
        assert client.get(DOC_URL, headers=bearer(key)).status_code == 200
        assert client.get(DOC_URL, headers=bearer(key)).status_code == 200
    assert len(seen) == 2
    for rows, tat in seen:
        assert rows == [(tat,)]


def test_a_database_error_at_step_9_is_503_and_the_handler_does_not_run(db: Database) -> None:
    _, (key,) = make_keys(db, 108)
    owner(db, "REVOKE INSERT, UPDATE ON rate_limits FROM es_api")  # the upsert now fails (permission denied)
    try:
        with http_client(pg_app(db)) as client:
            body = assert_problem(client.get(DOC_URL, headers=bearer(key)), "service-unavailable")
        assert body["retry_after"] >= 1
    finally:
        owner(db, "GRANT INSERT, UPDATE ON rate_limits TO es_api")


# ---- key_mint ------------------------------------------------------------------------------------------------------


def test_key_mint_allows_5_creations_then_refuses_and_a_refused_creation_is_not_charged(db: Database) -> None:
    limit = key_mint_limit(load_quotas().plan("free"))
    assert (limit.burst, limit.period) == (5, timedelta(seconds=17_280))  # n = 10: burst 5, T = 86,400 / 5 (§8.3)
    account, _ = make_keys(db, 109, 3)  # 3 charges

    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            with pytest.raises(MintError, match="keys_active"):  # refused by the cap, before the charge
                await mint_key(conn, account_id=account, name="fourth", ip_key=IP_KEY)
            owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user'")
            for n in range(2):  # charges 4 and 5
                await mint_key(conn, account_id=account, name=f"more{n}", ip_key=IP_KEY)
            owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user'")
            with pytest.raises(MintError, match="key_mint"):
                await mint_key(conn, account_id=account, name="sixth", ip_key=IP_KEY)

    asyncio.run(body())
    assert owner(db, "SELECT count(*) FROM api_keys WHERE account_id = %s", [account]) == [(5,)]
    rows = owner(db, "SELECT subject, limit_class FROM rate_limits")
    assert rows == [(account_subject(IP_KEY, account), KEY_MINT.number)]
    assert set(LIMIT_CLASSES) == {"api_rate", "key_mint", "signup_ip", "signup_global"}  # sign-up's two: M4b.1
    assert (API_RATE.number, KEY_MINT.number, SIGNUP_IP.number, SIGNUP_GLOBAL.number) == (1, 2, 3, 4)


# ---- purge_limits ---------------------------------------------------------------------------------------------------


def test_purge_limits_deletes_rows_idle_23_hours_as_the_worker(db: Database) -> None:
    owner(db, "INSERT INTO rate_limits (subject, limit_class, tat) VALUES "
              "('\\x01', 1, now() - interval '24 hours'), ('\\x02', 1, now() - interval '22 hours'), "
              "('\\x03', 2, now() + interval '1 hour')")  # fmt: skip
    owner(db, "INSERT INTO banned_identities (github_id_hash, reason, banned_at, expires_at) VALUES "
              "('\\x0a', 'deletion_cooldown', now() - interval '2 days', now() - interval '1 day'), "
              "('\\x0b', 'abuse', now() - interval '1 day', now() + interval '1 day')")  # fmt: skip
    kind = REGISTRY.get("purge_limits")
    assert kind is not None and kind.slot == "maintenance" and kind.handler is purge_limits
    assert kind.schedule is not None and kind.schedule.every == timedelta(hours=1)
    assert "rate_limits" in PURGE_LIMITS_SQL and "23 hours" in PURGE_LIMITS_SQL

    async def body() -> None:
        async with job(make_worker_dsn(db), "purge_limits", "purge_limits:test") as ctx:
            await purge_limits(ctx)
            assert ctx.finished

    asyncio.run(body())
    assert sorted(bytes(r[0]) for r in owner(db, "SELECT subject FROM rate_limits")) == [b"\x02", b"\x03"]
    assert [bytes(r[0]) for r in owner(db, "SELECT github_id_hash FROM banned_identities")] == [b"\x0b"]  # expired go
    assert owner(db, "SELECT state::text FROM jobs WHERE kind = 'purge_limits'") == [("succeeded",)]


def make_worker_dsn(db: Database) -> str:
    return make_conninfo(db.dsn, user="es_worker")


def test_the_per_ip_layers_refuse_without_any_statement_even_for_a_fresh_address(db: Database) -> None:
    """L2 for the unauthenticated class: the 61st request reaches no statement either (none do: EP-16 is static)."""
    with http_client(pg_app(db), V4) as client:
        before = api_statement_calls(db)
        statuses = [client.get("/v1/versions").status_code for _ in range(61)]
        assert statuses == [200] * 60 + [429]
        assert api_statement_calls(db) == before
