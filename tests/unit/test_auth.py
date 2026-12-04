"""Admission steps 4 to 7: authentication outcomes, suspension, scope (spec Part 01 §1.3.3, §1.3.4; Part 08 §8.3,
§8.6; REQ-B1-02, M1.2a AC-1). The key store here is the in-memory fixture; tests/db/test_key_store.py runs the same
cases against Postgres through ``PgKeyStore``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from es.shell.admission import AdmissionChain, AdmissionContext, Step
from es.shell.auth import AUTH, WWW_AUTHENTICATE, AuthOutcome
from es.shell.keys import secret_sha256
from tests.support.api import (
    FIXTURE_KEY,
    NOW,
    FixtureKeyStore,
    assert_problem,
    client,
    fixture_app,
    fixture_key,
)

DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
WWW = WWW_AUTHENTICATE["WWW-Authenticate"]


def _store() -> FixtureKeyStore:
    store = FixtureKeyStore()
    store.add(FIXTURE_KEY)
    store.add(fixture_key(2), status="revoked")
    store.add(fixture_key(3), status="expired")
    store.add(fixture_key(4), expires_at=NOW)
    store.add(fixture_key(5), status="rotating", grace_until=NOW + timedelta(days=7))
    store.add(fixture_key(6), status="rotating", grace_until=NOW)
    store.add(fixture_key(7), account_status="suspended")
    store.add(fixture_key(8), scopes=frozenset({"write:monitors"}))
    store.add(fixture_key(9), expires_at=NOW + timedelta(days=3))
    return store


MUTATED = FIXTURE_KEY[:20] + ("A" if FIXTURE_KEY[20] != "A" else "B") + FIXTURE_KEY[21:]
UNKNOWN = fixture_key(99)  # well formed, never stored

# (case, Authorization header or None, expected status, slug or None)
CASES: list[tuple[str, str | None, int, str | None]] = [
    ("no header", None, 401, "unauthenticated"),
    ("another scheme", f"Basic {FIXTURE_KEY}", 401, "unauthenticated"),
    ("a token without a scheme", FIXTURE_KEY, 401, "unauthenticated"),
    ("empty bearer", "Bearer ", 401, "invalid-credential"),
    ("not a key", "Bearer hello", 401, "invalid-credential"),
    ("wrong checksum", f"Bearer {MUTATED}", 401, "invalid-credential"),
    ("two keys", f"Bearer {FIXTURE_KEY} {FIXTURE_KEY}", 401, "invalid-credential"),
    ("unknown key", f"Bearer {UNKNOWN}", 401, "invalid-credential"),
    ("revoked", f"Bearer {fixture_key(2)}", 401, "invalid-credential"),
    ("expired", f"Bearer {fixture_key(3)}", 401, "invalid-credential"),
    ("past expires_at before the daily job", f"Bearer {fixture_key(4)}", 401, "invalid-credential"),
    ("rotating inside its grace", f"Bearer {fixture_key(5)}", 200, None),
    ("rotating at the end of its grace", f"Bearer {fixture_key(6)}", 401, "invalid-credential"),
    ("suspended account", f"Bearer {fixture_key(7)}", 403, "account-suspended"),
    ("scope missing", f"Bearer {fixture_key(8)}", 403, "insufficient-scope"),
    ("inside its expiry notice period", f"Bearer {fixture_key(9)}", 200, None),
    ("valid", f"Bearer {FIXTURE_KEY}", 200, None),
    ("scheme in another case", f"bEaReR {FIXTURE_KEY}", 200, None),
]
ZERO_LOOKUP = {"no header", "another scheme", "a token without a scheme", "empty bearer", "not a key",
               "wrong checksum", "two keys"}  # fmt: skip


@pytest.mark.parametrize(("case", "header", "status", "slug"), CASES, ids=[c[0] for c in CASES])
def test_each_authentication_case(case: str, header: str | None, status: int, slug: str | None) -> None:
    store = _store()
    app = fixture_app(keys=store)
    headers = {"Authorization": header} if header is not None else {}
    response = client(app, key=None).get(DOC_URL, headers=headers)
    assert response.status_code == status, (case, response.text)
    if slug is not None:
        body = assert_problem(response, slug)
        assert (response.headers.get("www-authenticate") == WWW) is (status == 401)  # every 401, and only a 401
        if slug == "insufficient-scope":
            assert body["required_scope"] == "read:documents"
        sent = (header or "").split()[-1] if header else ""
        if len(sent) > 12:
            assert sent[12:] not in response.text  # the problem never echoes the credential it refused
    assert store.lookups == (0 if case in ZERO_LOOKUP else 1), case  # a malformed key reads nothing


def test_the_outcome_is_exposed_to_later_steps() -> None:
    seen: dict[str, Any] = {}
    chain = AdmissionChain()

    async def after(ctx: AdmissionContext) -> None:
        seen["outcome"] = ctx.extras[AUTH]

    chain.install(Step.SETTLEMENT, after)  # runs after a refusal too, as M1.2b's and M3.1's hooks do
    app = fixture_app(chain=chain, keys=_store())
    client(app).get(DOC_URL)
    ok = seen["outcome"]
    assert isinstance(ok, AuthOutcome) and ok.authenticated and ok.credential
    assert (
        ok.key_hash == secret_sha256(FIXTURE_KEY) and ok.key is not None and ok.key.display_prefix == FIXTURE_KEY[:12]
    )

    client(app, key=UNKNOWN).get(DOC_URL)
    failed = seen["outcome"]
    assert failed.credential and failed.refusal == "invalid-credential" and not failed.authenticated
    assert failed.key_hash == secret_sha256(UNKNOWN)  # M1.2b's exemption map keys on (address, key hash)

    client(app, key=None).get(DOC_URL)
    none = seen["outcome"]
    assert not none.credential and none.refusal == "unauthenticated" and none.key_hash is None


def test_the_public_entries_need_no_key_and_ignore_a_bad_one() -> None:
    store = _store()
    app = fixture_app(keys=store)
    for key in (None, "garbage", fixture_key(7)):
        assert client(app, key=key).get("/v1/versions").status_code == 200
    assert store.lookups == 0


def test_an_application_without_a_key_store_fails_closed() -> None:
    from es.api.app import create_app
    from es.clock import FakeClock
    from tests.support.api import fixture_entries

    app = create_app(clock=FakeClock(NOW), registry=fixture_entries())
    assert_problem(client(app, key=None).get(DOC_URL), "unauthenticated")
    assert_problem(client(app).get(DOC_URL), "internal")  # never served without a store to check the key against


def test_the_database_step_maps_an_outage_to_503() -> None:
    import psycopg

    class Down:
        async def lookup(self, secret_hash: bytes) -> None:
            raise psycopg.OperationalError("connection refused")

    body = assert_problem(client(fixture_app(keys=Down())).get(DOC_URL), "service-unavailable")
    assert body["retry_after"] >= 1
