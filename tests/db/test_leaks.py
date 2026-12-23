"""The revocation function and the URL and plain-HTTP leak paths against Postgres (spec Part 08 §8.3, §8.4; Part 09
§9.6; Part 01 §1.3.1; Q-49; REQ-C6-15, REQ-F1-12; M1.2b AC-4).

The application is the production wiring (``tests.support.shell.pg_app``). "Dead on its next call" is read through the
application itself: the next request with the key, over ``https`` with the key in its header, is 401
``invalid-credential``. Each revocation's ``audit_log`` row is read as the owner.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from es.ids import IdPrefix, format_id
from es.shell.keys import generate_key, secret_sha256
from es.shell.leaks import CREDENTIAL_PARAMS, LEAK_ACTOR, MAX_LEAKED_KEYS, Leak, keys_in
from es.shell.revoke import REVOKED_REASONS, revoke_key
from tests.support.api import assert_problem
from tests.support.database import Database
from tests.support.shell import (
    DOC_URL,
    PRIVATE,
    api_dsn,
    api_statement_calls,
    bearer,
    connect,
    http_client,
    make_keys,
    owner,
    pg_app,
)

REVOKED_CLAIM = "has been revoked"


def _status(db: Database, key: str) -> tuple[str, str | None]:
    rows = owner(db, "SELECT status::text, revoked_reason FROM api_keys WHERE secret_sha256 = %s", [secret_sha256(key)])
    assert len(rows) == 1
    return rows[0][0], rows[0][1]


def _audit(db: Database, key: str) -> list[tuple[Any, ...]]:
    return owner(
        db,
        "SELECT actor, action, object_kind, object_id, old_value, new_value FROM audit_log "
        "WHERE action = 'key_revoke' AND new_value->>'display_prefix' = %s ORDER BY audit_id",
        [key[:12]],
    )


def _dead(app_client: Any, key: str) -> None:
    """The next call, over https (an absolute URL, so one client of one process serves both schemes)."""
    assert_problem(app_client.get(f"https://testserver{DOC_URL}", headers=bearer(key)), "invalid-credential")


# ---- the revocation function ----------------------------------------------------------------------------------------


def test_revoke_key_revokes_a_live_key_once_with_its_audit_row(db: Database) -> None:
    account, (by_hash, by_id, rotating) = make_keys(db, 301, 3)
    owner(db, "UPDATE api_keys SET status = 'rotating', grace_until = now() + interval '7 days' "
              "WHERE display_prefix = %s", [rotating[:12]])  # fmt: skip
    key_id = UUID(str(owner(db, "SELECT key_id FROM api_keys WHERE secret_sha256 = %s", [secret_sha256(by_id)])[0][0]))

    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            done = await revoke_key(conn, reason="leak_url", actor="test", secret_hash=secret_sha256(by_hash),
                                    details={"source": "url", "position": "query"})  # fmt: skip
            assert done is not None and done.previous_status == "active" and done.account_id == account
            again = await revoke_key(conn, reason="leak_url", actor="test", secret_hash=secret_sha256(by_hash))
            assert again is None  # revoked is final: a repeat is a no-op, and writes nothing
            assert (await revoke_key(conn, reason="operator", actor="es-admin", key_id=key_id)) is not None
            rotated = await revoke_key(conn, reason="user", actor="test", secret_hash=secret_sha256(rotating))
            assert rotated is not None and rotated.previous_status == "rotating"
            assert (
                await revoke_key(conn, reason="user", actor="test", secret_hash=secret_sha256(generate_key())) is None
            )
            with pytest.raises(ValueError, match="not a revocation reason"):
                await revoke_key(conn, reason="rotation_end", actor="test", key_id=key_id)
            with pytest.raises(ValueError, match="exactly one"):
                await revoke_key(conn, reason="user", actor="test")

    asyncio.run(body())
    assert _status(db, by_hash) == ("revoked", "leak_url")
    assert _status(db, by_id) == ("revoked", "operator")
    assert _status(db, rotating) == ("revoked", "user")
    [(actor, action, kind, object_id, old, new)] = _audit(db, by_hash)  # one row: the repeat wrote none
    assert (actor, action, kind, old) == ("test", "key_revoke", "api_key", {"status": "active"})
    assert object_id.startswith("key_") and new == {
        "status": "revoked", "reason": "leak_url", "display_prefix": by_hash[:12],
        "account": format_id(IdPrefix.ACCOUNT, account), "source": "url", "position": "query",
    }  # fmt: skip
    assert by_hash not in json.dumps(new)  # the row holds the prefix, never the key
    assert {"user", "operator", "leak_github", "leak_reported", "leak_url", "leak_http",
                               "account_deleted"} == REVOKED_REASONS  # fmt: skip


# ---- a key in the URL (Q-49) ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("query", ["key={k}", "api_key={k}", "access_token={k}", "q={k}", "x=1&apikey={k}&y=2"])
def test_a_live_key_in_the_query_gets_400_and_is_dead_on_its_next_call(db: Database, query: str) -> None:
    _, (key,) = make_keys(db, 302)
    with http_client(pg_app(db)) as client:
        body = assert_problem(client.get(f"{DOC_URL}?{query.format(k=key)}", headers=bearer(key)), "invalid-request")
        assert REVOKED_CLAIM in body["detail"] and key not in json.dumps(body)
        _dead(client, key)
    assert _status(db, key) == ("revoked", "leak_url")
    [(actor, *_rest, new)] = _audit(db, key)
    assert actor == LEAK_ACTOR and new["source"] == "url" and new["position"] == "query"


def test_a_live_key_in_the_mcp_url_gets_400_before_json_rpc_and_is_dead_on_its_next_call(db: Database) -> None:
    """REQ-C5-22, REQ-B1-42 (M4a.5): ``/v1/mcp`` runs step 2's URL-key detection before the SDK sees the request."""
    _, (key,) = make_keys(db, 303)
    with http_client(pg_app(db)) as client:
        sent = client.post(f"/v1/mcp?key={key}", headers=bearer(key), json={"jsonrpc": "2.0", "id": 1})
        body = assert_problem(sent, "invalid-request")
        assert REVOKED_CLAIM in body["detail"] and key not in json.dumps(body)
        _dead(client, key)
    assert _status(db, key) == ("revoked", "leak_url")


def test_a_key_in_the_url_of_a_path_that_does_not_exist_is_revoked_too(db: Database) -> None:
    _, (key, in_path) = make_keys(db, 303, 2)
    with http_client(pg_app(db)) as client:
        assert REVOKED_CLAIM in assert_problem(client.get(f"/v1/nope?token={key}"), "invalid-request")["detail"]
        assert REVOKED_CLAIM in assert_problem(client.post(f"/v1/{in_path}"), "invalid-request")["detail"]
    assert _status(db, key) == ("revoked", "leak_url") and _status(db, in_path) == ("revoked", "leak_url")


def test_the_detail_claims_a_revocation_only_when_one_happened(db: Database) -> None:
    _, (key,) = make_keys(db, 304)
    owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user'")
    with http_client(pg_app(db)) as client:
        for url in (f"{DOC_URL}?key={key}", f"{DOC_URL}?key={generate_key()}", f"{DOC_URL}?token=not-a-key",
                    f"{DOC_URL}?api_key="):  # fmt: skip
            body = assert_problem(client.get(url), "invalid-request")
            assert REVOKED_CLAIM not in body["detail"] and "Authorization header" in body["detail"]
    assert _status(db, key) == ("revoked", "user") and _audit(db, key) == []
    assert {"api_key", "apikey", "access_token", "token", "key"} == CREDENTIAL_PARAMS


def test_without_a_database_the_url_key_still_gets_its_400_and_no_claim(db: Database) -> None:
    _, (key,) = make_keys(db, 305)
    owner(db, "REVOKE UPDATE ON api_keys FROM es_api")  # the revocation fails; the refusal still goes out
    try:
        with http_client(pg_app(db)) as client:
            body = assert_problem(client.get(f"{DOC_URL}?key={key}"), "invalid-request")
    finally:
        owner(db, "GRANT UPDATE ON api_keys TO es_api")
    assert REVOKED_CLAIM not in body["detail"]
    assert _status(db, key) == ("active", None)


def test_a_flood_of_url_keys_past_l1b_reaches_no_sql_and_revokes_nothing(db: Database) -> None:
    _, (key,) = make_keys(db, 306)
    with http_client(pg_app(db)) as client:
        for _ in range(100):  # spend L1b: a credential-named parameter without a key reaches no SQL either
            assert client.get(f"{DOC_URL}?token=x", headers=bearer(key)).status_code == 400
        before = api_statement_calls(db)
        assert_problem(client.get(f"{DOC_URL}?key={key}"), "rate-limited")
        assert api_statement_calls(db) == before
    assert _status(db, key) == ("active", None)  # §8.4: the lookup runs only after step 3 admitted the request


# ---- plain HTTP (§9.6) ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("position", ["header", "query", "body"])
def test_a_live_key_over_plain_http_gets_403_and_is_dead_on_its_next_call(db: Database, position: str) -> None:
    _, (key,) = make_keys(db, 310 + ["header", "query", "body"].index(position))
    app = pg_app(db)
    with http_client(app, scheme="http") as plain:
        if position == "header":
            response = plain.get(DOC_URL, headers=bearer(key))
        elif position == "query":
            response = plain.get(f"/v1/versions?note={key}")
        else:
            response = plain.post("/v1/monitors", json={"name": "m", "query": {"q": key}})
        body = assert_problem(response, "invalid-request", 403)
        assert REVOKED_CLAIM in body["detail"] and "HTTPS" in body["detail"]
        _dead(plain, key)
    assert _status(db, key) == ("revoked", "leak_http")
    [(actor, *_rest, new)] = _audit(db, key)
    assert actor == LEAK_ACTOR and new["source"] == "http" and new["position"] == position


def test_plain_http_without_a_key_is_403_and_outside_v1_too(db: Database) -> None:
    _, (key,) = make_keys(db, 320)
    app = _with_pages(pg_app(db))
    with http_client(app, scheme="http") as plain:
        body = assert_problem(plain.get("/v1/versions"), "invalid-request", 403)
        assert REVOKED_CLAIM not in body["detail"]
        outside = plain.post("/about", content=f"api_key={key}".encode())
        assert outside.status_code == 403 and REVOKED_CLAIM in outside.json()["detail"]
    assert _status(db, key) == ("revoked", "leak_http")


def test_health_checks_from_private_addresses_pass_over_plain_http(db: Database) -> None:
    app = _with_pages(pg_app(db))
    with http_client(app, PRIVATE, scheme="http") as health:
        # The route itself answers (es.ops.health): this app has no health check, so 503 "starting", not the 403.
        reached = health.get("/healthz")
        assert reached.status_code == 503 and reached.json()["detail"] == "starting"
        assert health.get("/v1/versions").status_code == 200


def _with_pages(app: FastAPI) -> FastAPI:
    async def page(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app.add_route("/about", page, methods=["GET", "POST"])
    return app


# ---- bounds and glued keys ------------------------------------------------------------------------------------------


def test_one_request_revokes_at_most_three_keys(db: Database) -> None:
    """Each key found costs a revocation transaction and well-formed keys cost nothing to forge, so one request is
    bounded: the first ``MAX_LEAKED_KEYS`` distinct keys are revoked, the rest are counted as skipped."""
    keys = [*make_keys(db, 310, 3)[1], *make_keys(db, 312, 2)[1]]  # keys_active is 3 an account
    query = "&".join(f"q{n}={k}" for n, k in enumerate(keys))
    with http_client(pg_app(db, api_rate=False)) as client:
        assert REVOKED_CLAIM in assert_problem(client.get(f"{DOC_URL}?{query}"), "invalid-request")["detail"]
    statuses = [_status(db, k)[0] for k in keys]
    assert statuses == ["revoked"] * MAX_LEAKED_KEYS + ["active"] * (5 - MAX_LEAKED_KEYS)
    leak = Leak("url")
    leak.add("query", query)
    assert (len(leak.found), leak.skipped) == (MAX_LEAKED_KEYS, 2)


def test_a_key_glued_to_other_text_in_the_url_is_found(db: Database) -> None:
    _, (key,) = make_keys(db, 311)
    assert keys_in(f"Bearer%20{key}") == [key] and keys_in(f"{key}_tail") == [key] and keys_in(f"x{key}9") == [key]
    with http_client(pg_app(db)) as client:
        assert REVOKED_CLAIM in assert_problem(client.get(f"{DOC_URL}?q=Bearer%20{key}_x"), "invalid-request")["detail"]
    assert _status(db, key) == ("revoked", "leak_url")


def test_revocation_details_cannot_replace_the_audit_rows_own_fields(db: Database) -> None:
    async def attempt() -> None:
        async with await connect(api_dsn(db)) as conn:
            await revoke_key(conn, reason="user", actor="t", key_id=UUID(int=1), details={"reason": "forged"})

    with pytest.raises(ValueError, match="may not replace reason"):
        asyncio.run(attempt())
