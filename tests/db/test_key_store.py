"""The key store, the mint function and ``es-admin``'s account and key commands against Postgres, as ``es_api``
(spec Part 08 §8.3, §8.6; Part 03 §3.9.6; REQ-B1-02, REQ-C6-09, REQ-C6-10, REQ-C6-12, REQ-F2-11, REQ-C6-16,
REQ-F1-08; M1.2a AC-1 to AC-4, AC-8, AC-10).

Every application statement here runs as ``es_api`` on a clone of the migrated template; states the API never writes
(a revocation, a rotation, a suspension: M3.3 and M3.6) are set as the owner. The application is the real one
(``create_app`` with ``PgKeyStore`` on an autocommit pool opened in its lifespan, as ``production_app`` builds it) over
the fixture registry, whose ``read:documents`` GET is the authenticated route.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from es.api.app import create_app, production_app
from es.clock import FakeClock
from es.config.settings import Settings
from es.ids import IdPrefix, format_id
from es.ops import admin
from es.shell.keys import (
    ALL_SCOPES,
    SCANNER_REGEX,
    MintError,
    PgKeyStore,
    checksum,
    display_prefix,
    generate_key,
    mint_key,
    secret_sha256,
)
from tests.support.api import assert_problem, client, fixture_entries
from tests.support.database import Database

DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
IP_KEY = b"fixture-ip-key-not-a-secret-0000"  # synthetic; keys the key_mint rows
type AsyncConn = psycopg.AsyncConnection[Any]


def api_dsn(db: Database) -> str:
    return make_conninfo(db.dsn, user="es_api")


async def _connect(dsn: str) -> AsyncConn:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


async def _db_now(dsn: str) -> datetime:
    async with await _connect(dsn) as conn:
        row = await (await conn.execute("SELECT now()")).fetchone()
    assert row is not None
    return row[0].astimezone(UTC)  # type: ignore[no-any-return]


def _app(db: Database, now: datetime) -> FastAPI:
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        api_dsn(db), min_size=1, max_size=2, open=False, kwargs={"autocommit": True}
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pool.open(wait=True)
        try:
            yield
        finally:
            await pool.close()

    return create_app(clock=FakeClock(now), registry=fixture_entries(), keys=PgKeyStore(pool), lifespan=lifespan)


def _get(app_client: Any, key: str | None) -> Any:
    headers = {"Authorization": f"Bearer {key}"} if key is not None else {}
    return app_client.get(DOC_URL, headers=headers)


async def _account(conn: AsyncConn, github_id: int, plan: str = "free") -> UUID:
    return await admin.account_create(conn, github_id=github_id, login=f"fixture-{github_id}", plan=plan)


def _owner(db: Database, sql: str, params: Any = None) -> None:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        conn.execute(sql, params)


def _every_value(db: Database) -> str:
    """Every row of every table in ``public`` as text (a bytea renders as its hex), one blob to search."""
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        tables = [
            str(r[0])
            for r in conn.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
            ).fetchall()
        ]
        parts: list[str] = []
        for table in tables:
            rows = conn.execute(f'SELECT t::text FROM "{table}" t').fetchall()  # noqa: S608 - catalog names
            parts.extend(str(r[0]) for r in rows)
    return "\n".join(parts)


def _absent(key: str, blob: str) -> None:
    assert key not in blob
    assert key[4:47] not in blob  # nor its body
    assert key.encode().hex() not in blob  # nor its bytes
    assert SCANNER_REGEX.search(blob) is None


# ---- AC-1: the authentication cases against Postgres ----------------------------------------------------------------


def test_each_authentication_case_against_postgres_and_no_plaintext_is_stored(db: Database) -> None:
    labels = ("valid", "revoked", "expired", "past expires_at", "rotating in grace", "rotating past grace",
              "scope missing", "suspended")  # fmt: skip

    async def setup() -> dict[str, str]:
        async with await _connect(api_dsn(db)) as conn:
            keys = {}
            for n, label in enumerate(labels):
                scopes = ("write:monitors",) if label == "scope missing" else ALL_SCOPES
                account = await _account(conn, 101 + n)
                keys[label] = (await mint_key(conn, account_id=account, name=label, scopes=scopes, ip_key=IP_KEY)).key
            return keys

    keys = asyncio.run(setup())
    for sql in (
        "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user' WHERE name = 'revoked'",
        "UPDATE api_keys SET status = 'expired' WHERE name = 'expired'",
        "UPDATE api_keys SET expires_at = now() - interval '1 second' WHERE name = 'past expires_at'",
        "UPDATE api_keys SET status = 'rotating', grace_until = now() + interval '7 days' "
        "WHERE name = 'rotating in grace'",
        "UPDATE api_keys SET status = 'rotating', grace_until = now() - interval '1 second' "
        "WHERE name = 'rotating past grace'",
        "UPDATE accounts SET status = 'suspended', suspended_at = now() "
        "WHERE account_id = (SELECT account_id FROM api_keys WHERE name = 'suspended')",
    ):
        _owner(db, sql)

    expected = {
        "valid": (200, None), "revoked": (401, "invalid-credential"), "expired": (401, "invalid-credential"),
        "past expires_at": (401, "invalid-credential"), "rotating in grace": (200, None),
        "rotating past grace": (401, "invalid-credential"), "suspended": (403, "account-suspended"),
        "scope missing": (403, "insufficient-scope"),
    }  # fmt: skip
    with client(_app(db, asyncio.run(_db_now(db.dsn))), key=None) as app_client:
        for label, (status, slug) in expected.items():
            response = _get(app_client, keys[label])
            assert response.status_code == status, (label, response.text)
            if slug is not None:
                assert_problem(response, slug)
        assert_problem(_get(app_client, None), "unauthenticated")

    stored = _every_value(db)
    for key in keys.values():
        _absent(key, stored)
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        hashes = {bytes(r[0]) for r in conn.execute("SELECT secret_sha256 FROM api_keys").fetchall()}
    assert hashes == {secret_sha256(k) for k in keys.values()}  # what is stored is the hash, and only it


# ---- AC-2: a malformed key reaches no SQL ---------------------------------------------------------------------------


def _api_statement_calls(db: Database) -> int:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        row = conn.execute(
            "SELECT coalesce(sum(calls), 0) FROM pg_stat_statements s "
            "JOIN pg_database d ON d.oid = s.dbid JOIN pg_roles r ON r.oid = s.userid "
            "WHERE d.datname = %s AND r.rolname = 'es_api'",
            [db.name],
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_a_one_character_mutation_is_refused_with_zero_sql_statements(db: Database) -> None:
    """The statement counter is ``pg_stat_statements`` for this clone and ``es_api``; the positive control (a
    well-formed unknown key) shows the counter moving by exactly the one lookup."""

    async def mint() -> str:
        async with await _connect(api_dsn(db)) as conn:
            return (await mint_key(conn, account_id=await _account(conn, 201), name="m", ip_key=IP_KEY)).key

    key = asyncio.run(mint())
    position = 30
    mutated = key[:position] + ("A" if key[position] != "A" else "B") + key[position + 1 :]
    unknown = generate_key()
    assert checksum(unknown[4:47]) == unknown[47:]
    with client(_app(db, asyncio.run(_db_now(db.dsn))), key=None) as app_client:
        for refused in (mutated, "esk_short", key + "x", key.lower()):
            before = _api_statement_calls(db)
            assert_problem(_get(app_client, refused), "invalid-credential")
            assert _api_statement_calls(db) == before, refused[:12]
        before = _api_statement_calls(db)
        assert_problem(_get(app_client, unknown), "invalid-credential")
        assert _api_statement_calls(db) == before + 1  # the counter sees the lookup when there is one
        before = _api_statement_calls(db)
        assert _get(app_client, key).status_code == 200
        assert _api_statement_calls(db) == before + 1  # authentication is the one statement


# ---- AC-3 and AC-8: the schema ----------------------------------------------------------------------------------


def test_no_column_holds_a_secret_or_an_ip_address(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    columns = conn.execute(
        "SELECT table_name, column_name, data_type, udt_name FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    ).fetchall()
    api_keys = {str(c[1]): str(c[3]) for c in columns if c[0] == "api_keys"}
    assert api_keys["secret_sha256"] == "bytea" and api_keys["display_prefix"] == "text"  # noqa: S105
    assert not {"secret", "key", "api_key", "plaintext", "token"} & set(api_keys)
    # A column that could hold a secret's text: secret-, password- or token-named and of a type that holds bytes or
    # text. The two that exist are a hash (§8.3) and a derived webhook secret's display prefix (Part 07 §7.5);
    # secret_version, prev_secret_valid_until and the *_tokens counts are numbers and times.
    textual = {"text", "bytea", "character varying", "jsonb", "json", "ARRAY"}
    secretish = {
        (str(t), str(c)) for t, c, kind, _ in columns
        if any(w in str(c) for w in ("secret", "password", "token", "plaintext")) and kind in textual
    }  # fmt: skip
    assert secretish == {("api_keys", "secret_sha256"), ("monitors", "secret_prefix")}
    ip_typed = [(t, c) for t, c, _, udt in columns if udt in ("inet", "cidr", "macaddr", "macaddr8")]
    assert ip_typed == []
    ip_named = [(t, c) for t, c, _, _ in columns if str(c) in ("ip", "client_ip", "ip_address", "remote_addr")
                or str(c).startswith("ip_") or str(c).endswith("_ip")]  # fmt: skip
    assert ip_named == []


# ---- AC-3 and AC-4: es-admin, as the deployed command runs it ------------------------------------------------------


def _es_admin(db: Database, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "ES_MODE": "test", "ES_DATABASE_URL": api_dsn(db)}
    return subprocess.run(
        [sys.executable, "-m", "es.ops.admin", *argv], capture_output=True, text=True, env=env, timeout=60,
        check=False,
    )  # fmt: skip


def test_es_admin_mints_a_working_key_prints_it_once_and_logs_only_its_prefix(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    created = _es_admin(db, "account", "create", "--github-id", "301", "--login", "Fixture-Operator")
    assert created.returncode == 0, created.stderr
    assert created.stdout == "" and "account acc_" in created.stderr

    minted = _es_admin(db, "key", "create", "--account", "fixture-operator", "--name", "canary", "--expires-days", "90")
    assert minted.returncode == 0, minted.stderr
    key = minted.stdout.removesuffix("\n")
    assert minted.stdout == key + "\n" and SCANNER_REGEX.fullmatch(key)  # the key, alone, once
    assert display_prefix(key) in minted.stderr and key not in minted.stderr and key[12:] not in minted.stderr

    with psycopg.connect(db.dsn, autocommit=True) as conn:
        row = conn.execute(
            "SELECT k.display_prefix, k.scopes, k.expires_at - k.created_at, a.tos_version, a.plan "
            "FROM api_keys k JOIN accounts a USING (account_id)"
        ).fetchone()
        audit = conn.execute(
            "SELECT action, object_kind, new_value::text FROM audit_log WHERE action IN ('account_create', "
            "'key_create') ORDER BY action"
        ).fetchall()
    assert row == (display_prefix(key), list(ALL_SCOPES), timedelta(days=90), "pre-launch", "free")
    assert [a[:2] for a in audit] == [("account_create", "account"), ("key_create", "api_key")]
    assert "Fixture-Operator" not in str(audit) and "301" not in str(audit[0][2])  # the audit row names no person
    assert display_prefix(key) in str(audit[1][2])

    with (
        caplog.at_level(logging.DEBUG),
        client(_app(db, asyncio.run(_db_now(db.dsn))), key=key) as app_client,
    ):
        assert app_client.get(DOC_URL).status_code == 200  # the printed key works
    _absent(key, caplog.text + minted.stderr + created.stderr)  # the canary is in no log
    _absent(key, _every_value(db))  # nor in any table


def test_es_admin_refuses_what_the_mint_function_refuses(db: Database) -> None:
    assert _es_admin(db, "account", "create", "--github-id", "302", "--login", "fixture-two").returncode == 0
    for args in (
        ("--name", ""), ("--name", "x" * 41), ("--name", "k", "--expires-days", "7"), ("--name", "k", "--scope", "*"),
    ):  # fmt: skip
        refused = _es_admin(db, "key", "create", "--account", "fixture-two", *args)
        assert refused.returncode != 0 and refused.stdout == "", args
    nobody = _es_admin(db, "key", "create", "--account", "nobody-here", "--name", "k")
    assert nobody.returncode == 1 and nobody.stdout == "" and "names 0 accounts" in nobody.stderr
    twice = _es_admin(db, "account", "create", "--github-id", "302", "--login", "fixture-two")
    assert twice.returncode == 1 and "exists" in twice.stderr
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM api_keys").fetchone() == (0,)


def test_a_mint_past_keys_active_is_refused_and_a_race_cannot_pass_it(db: Database) -> None:
    async def body() -> None:
        async with await _connect(api_dsn(db)) as conn, await _connect(api_dsn(db)) as other:
            account = await _account(conn, 401)
            acc = format_id(IdPrefix.ACCOUNT, account)
            for n in range(3):
                await admin.key_create(conn, account=acc, name=f"k{n}", ip_key=IP_KEY)
            with pytest.raises(admin.AdminError, match="keys_active"):
                await admin.key_create(conn, account=acc, name="fourth", ip_key=IP_KEY)
            _owner(db, "UPDATE api_keys SET status = 'revoked' WHERE account_id = %s AND name = 'k0'", [account])
            # one slot free: two concurrent mints, one wins (the account row is locked FOR UPDATE)
            results = await asyncio.gather(
                mint_key(conn, account_id=account, name="a", ip_key=IP_KEY),
                mint_key(other, account_id=account, name="b", ip_key=IP_KEY),
                return_exceptions=True,
            )  # fmt: skip
            assert sorted(type(r).__name__ for r in results) == ["MintError", "MintedKey"]
            for bad in ({"name": ""}, {"name": "k", "scopes": ()}, {"name": "k", "scopes": ("read:everything",)},
                        {"name": "k", "expires_days": 31}):  # fmt: skip
                with pytest.raises(MintError):
                    await mint_key(conn, account_id=account, ip_key=IP_KEY, **bad)
            with pytest.raises(MintError, match="no such account"):
                await mint_key(conn, account_id=UUID(int=7), name="k", ip_key=IP_KEY)

    asyncio.run(body())
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        counts = conn.execute("SELECT status::text, count(*) FROM api_keys GROUP BY 1 ORDER BY 1").fetchall()
        audits = conn.execute("SELECT count(*) FROM audit_log WHERE action = 'key_create'").fetchone()
    assert counts == [("active", 3), ("revoked", 1)]
    assert audits == (3,)  # the refused mint wrote nothing


# ---- AC-10: the API's own pool connects as es_api -----------------------------------------------------------------


@pytest.fixture
def api_app(db: Database) -> FastAPI:
    return production_app(Settings(database_url=api_dsn(db), mode="test"))


def test_the_production_app_serves_on_its_pool_as_es_api(api_app: FastAPI) -> None:
    with client(api_app, key=None) as app_client:
        assert app_client.get("/v1/versions").status_code == 200

        async def whoami() -> str:
            store = _store_of(api_app)
            async with store.pool.connection() as conn:
                row = await (await conn.execute("SELECT current_user")).fetchone()
            assert row is not None
            return str(row[0])

        assert app_client.portal is not None
        assert app_client.portal.call(whoami) == "es_api"


def _store_of(app: FastAPI) -> PgKeyStore:
    found = getattr(app.state.es, "keys", None)
    assert isinstance(found, PgKeyStore), "ApiState.keys is the application's key store"
    return found
