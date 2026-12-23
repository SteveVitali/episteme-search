"""GitHub secret scanning's partner endpoint against Postgres (spec Part 08 §8.4 "Leaked keys" and "Secret-scanning
verification" steps 1 to 4; Part 09 §9.5; REQ-C6-13; M4b.4).

The application is the console's (``tests.support.console.console_app``: the console and the key store on one pool as
``es_api``), with FakeGitHub behind the product's host-pinned ``GitHubClient``: the fake serves its test P-256 public
key at ``/meta/public_keys/secret_scanning`` and signs deliveries with the private half, as GitHub signs what it posts
to a partner. ``secret_scanning_enabled`` is set through the audited write path (``es.ops.policy.set_policy``). The
key cache runs on the console's ``FakeClock``. Keys are minted as the product mints them; identities, URLs and keys
are invented.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from es.clock import FakeClock
from es.obs.metrics import METRICS
from es.ops.policy import set_policy
from es.shell.keys import display_prefix, generate_key, mint_key, secret_sha256, well_formed
from es.shell.safety import UNWIRED, SafetyRecords
from es.shell.secret_scanning import ACTOR, CACHE_S, MAX_BODY, PATH, REFETCH_MIN_S, SIGNATURE_FAILURES
from es.shell.sessions import SESSION_COOKIE
from es.vendors.factory import RealClientRefusedError
from es.vendors.github import GitHubClient
from tests.fakes.github import FakeGitHub
from tests.support.console import browser, console_app, session_for
from tests.support.database import Database
from tests.support.shell import IP_KEY, api_dsn, connect, db_now, owner

FLAG = "secret_scanning_enabled"
ID_HEADER = "Github-Public-Key-Identifier"
SIGNATURE_HEADER = "Github-Public-Key-Signature"
JSON = {"Content-Type": "application/json"}


class _FailingSafety:
    """A safety-record function that cannot save (§8.4 "Upload failure": the revocation rolls back)."""

    async def save(self, conn: Any, *, op: str, table_name: str, pk: str, image: Mapping[str, Any], **_: Any) -> bool:
        raise RuntimeError("the safety store is unreachable")


class _World:
    """An account with a session, its keys, the console's application over FakeGitHub and its clock."""

    def __init__(self, db: Database, github_id: int, *, enabled: bool | None = True, safety: SafetyRecords = UNWIRED):
        self.db = db
        self.fake = FakeGitHub()
        self.clock = FakeClock(db_now(db))
        self.app = console_app(db, self.fake, self.clock, safety=safety)
        self.account, self.session = session_for(db, github_id)
        if enabled is not None:
            set_flag(db, enabled)

    def mint(self, count: int = 1) -> list[str]:
        account = self.account

        async def body() -> list[str]:
            async with await connect(api_dsn(self.db)) as conn:
                return [(await mint_key(conn, account_id=account, name=f"k{n}", ip_key=IP_KEY)).key
                        for n in range(count)]  # fmt: skip

        return asyncio.run(body())

    def client(self) -> Any:
        return browser(self.app)

    def fetches(self) -> int:
        return len(self.fake.calls_to("secret_scanning_keys"))


def set_flag(db: Database, value: bool) -> None:
    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            await set_policy(conn, FLAG, value, actor="test", reason="secret-scanning tests")

    asyncio.run(body())


def _post(client: Any, body: bytes, headers: Mapping[str, str]) -> Any:
    return client.post(PATH, content=body, headers={**JSON, **headers})


def _status(db: Database, key: str) -> tuple[str, str | None]:
    [(status, reason)] = owner(db, "SELECT status::text, revoked_reason FROM api_keys WHERE secret_sha256 = %s",
                               [secret_sha256(key)])  # fmt: skip
    return status, reason


def _audit(db: Database, key: str) -> list[tuple[Any, ...]]:
    return owner(
        db,
        "SELECT actor, action, object_kind, old_value, new_value FROM audit_log "
        "WHERE action = 'key_revoke' AND new_value->>'display_prefix' = %s ORDER BY audit_id",
        [display_prefix(key)],
    )


def _revocations(db: Database) -> int:
    return int(owner(db, "SELECT count(*) FROM audit_log WHERE action = 'key_revoke'")[0][0])


def _failures() -> int:
    return METRICS.snapshot()[SIGNATURE_FAILURES]


def _leak_banners(html: str) -> list[str]:
    return re.findall(r'<p class="banner banner-leak">(.*?)</p>', html, re.S)


def _ok(response: Any) -> None:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json") and response.json() == []


def _padded(fake: FakeGitHub, token: str, size: int) -> tuple[bytes, dict[str, str]]:
    """A signed delivery of exactly ``size`` bytes: one item naming ``token``, padded in its ``url``."""
    item = {"token": token, "type": "episteme_search_api_key", "url": "https://gist.invalid/", "source": "gist"}
    base = len(json.dumps([item]).encode())
    item["url"] += "a" * (size - base)
    body = json.dumps([item]).encode()
    assert len(body) == size
    return body, fake.sign(body)


# ---- the switch -----------------------------------------------------------------------------------------------------


def _without_ids(response: Any) -> dict[str, Any]:
    problem: dict[str, Any] = response.json()
    problem.pop("request_id", None)
    problem.pop("instance", None)
    return problem


@pytest.mark.parametrize("flag", ["seeded-false", "absent", "string-true"])
def test_while_the_flag_is_off_the_endpoint_is_the_404_of_an_unrouted_path(db: Database, flag: str) -> None:
    """§8.4: the endpoint is off until H17's enrolment; off (anything but JSON ``true``), it answers as a path that
    does not exist, before the body is read or a key fetched."""
    w = _World(db, 9_100_001, enabled=None)
    if flag == "absent":
        owner(db, "DELETE FROM policy_config WHERE key = %s", [FLAG])
    elif flag == "string-true":
        owner(db, "UPDATE policy_config SET value = '\"true\"'::jsonb WHERE key = %s", [FLAG])
    expected = {"seeded-false": [(False,)], "absent": [], "string-true": [("true",)]}[flag]
    assert owner(db, "SELECT value FROM policy_config WHERE key = %s", [FLAG]) == expected
    [key] = w.mint()
    body, headers = w.fake.delivery([key])
    with w.client() as client:
        hidden = _post(client, body, headers)
        unrouted = client.post("/internal/github/nope", content=body, headers={**JSON, **headers})
    assert hidden.status_code == unrouted.status_code == 404
    assert hidden.headers["content-type"] == unrouted.headers["content-type"]
    assert _without_ids(hidden) == _without_ids(unrouted)
    assert set(hidden.headers) == set(unrouted.headers)
    assert w.fetches() == 0 and w.fake.calls == []
    assert _status(db, key) == ("active", None) and _revocations(db) == 0


def test_the_flag_is_read_on_every_request(db: Database) -> None:
    w = _World(db, 9_100_002)
    first, second = w.mint(2)
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([first])))
        set_flag(db, False)
        off = _post(client, *w.fake.delivery([second]))
    assert off.status_code == 404 and off.json()["status"] == 404
    assert _status(db, first) == ("revoked", "leak_github") and _status(db, second) == ("active", None)


OTHER_METHODS = ["GET", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"]


@pytest.mark.parametrize("method", OTHER_METHODS)
def test_while_the_flag_is_off_every_method_gets_the_404_of_an_unrouted_path(db: Database, method: str) -> None:
    """A 405 naming ``POST`` would show that the path exists."""
    w = _World(db, 9_100_003, enabled=None)
    with w.client() as client:
        hidden = client.request(method, PATH)
        unrouted = client.request(method, "/internal/github/nope")
    assert hidden.status_code == unrouted.status_code == 404
    assert "allow" not in hidden.headers
    assert hidden.headers["content-type"] == unrouted.headers["content-type"]
    assert set(hidden.headers) == set(unrouted.headers)
    if method != "HEAD":
        assert _without_ids(hidden) == _without_ids(unrouted)
    assert w.fake.calls == []


@pytest.mark.parametrize("method", OTHER_METHODS)
def test_while_the_flag_is_on_any_method_but_post_is_405_naming_post(db: Database, method: str) -> None:
    w = _World(db, 9_100_004)
    [key] = w.mint()
    body, headers = w.fake.delivery([key])
    with w.client() as client:
        refused = client.request(method, PATH, content=body, headers={**JSON, **headers})
    assert refused.status_code == 405 and refused.headers["allow"] == "POST"
    assert w.fake.calls == [] and _status(db, key) == ("active", None)


# ---- step 4: the revocation -----------------------------------------------------------------------------------------


def test_a_signed_delivery_naming_a_live_key_revokes_it_once_and_the_owner_sees_the_banner(db: Database) -> None:
    w = _World(db, 9_100_010)
    key, bystander = w.mint(2)
    body, headers = w.fake.delivery([key], url="https://gist.invalid/fixture-leak/1", source="gist")
    before = _failures()
    with w.client() as client:
        _ok(_post(client, body, headers))
        _ok(_post(client, body, headers))  # GitHub repeats a delivery: a no-op
        client.cookies.set(SESSION_COOKIE, w.session)
        page = client.get("/account")
    assert _status(db, key) == ("revoked", "leak_github") and _status(db, bystander) == ("active", None)
    [(actor, action, kind, old, new)] = _audit(db, key)  # one row: the repeat wrote none
    assert (actor, action, kind, old) == (ACTOR, "key_revoke", "api_key", {"status": "active"})
    assert new["reason"] == "leak_github" and new["display_prefix"] == display_prefix(key)
    assert new["url"] == "https://gist.invalid/fixture-leak/1" and new["source"] == "gist"
    assert key not in json.dumps(new)
    assert _revocations(db) == 1 and _failures() == before
    assert page.status_code == 200, page.text
    [banner] = _leak_banners(page.text)  # §8.4: the console banner with the key's display prefix, for 30 days
    assert display_prefix(key) in banner and "GitHub secret scanning" in banner and key not in page.text


def test_the_leak_banner_is_gone_after_30_days(db: Database) -> None:
    w = _World(db, 9_100_011)
    [key] = w.mint()
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([key])))
        owner(db, "UPDATE api_keys SET revoked_at = now() - interval '31 days' WHERE secret_sha256 = %s",
              [secret_sha256(key)])  # fmt: skip
        client.cookies.set(SESSION_COOKIE, w.session)
        page = client.get("/account")
    assert page.status_code == 200 and _leak_banners(page.text) == []


def test_dead_unknown_and_malformed_tokens_are_ignored_and_answered_200(db: Database) -> None:
    w = _World(db, 9_100_020)
    dead, bystander, live = w.mint(3)
    owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user' "
              "WHERE secret_sha256 = %s", [secret_sha256(dead)])  # fmt: skip
    unknown = generate_key()
    broken = bystander[:-1] + ("A" if bystander[-1] != "A" else "B")  # the checksum fails
    assert well_formed(unknown) and not well_formed(broken)
    with w.client() as client:
        ignored = w.fake.delivery([dead, unknown, broken, "esk_short", "not a key at all", bystander[:-3]])
        _ok(_post(client, *ignored))
        assert _revocations(db) == 0
        items = [{"token": 12345}, "a string", {"no": "token"}, {"token": live, "url": "https://gist.invalid/m"}]
        body = json.dumps(items).encode()
        _ok(_post(client, body, w.fake.sign(body)))  # junk items are skipped; the live key after them is not
    assert _status(db, dead) == ("revoked", "user") and _audit(db, dead) == []
    assert _status(db, bystander) == ("active", None)
    assert _status(db, live) == ("revoked", "leak_github") and _revocations(db) == 1


def test_a_signed_body_that_is_not_an_array_is_refused_and_touches_nothing(db: Database) -> None:
    w = _World(db, 9_100_021)
    [key] = w.mint()
    body = json.dumps({"token": key, "url": "https://gist.invalid/o", "source": "gist"}).encode()
    with w.client() as client:
        refused = _post(client, body, w.fake.sign(body))
    assert refused.status_code == 400
    assert _status(db, key) == ("active", None)


# ---- steps 2 and 3: the signature -----------------------------------------------------------------------------------


def _other_key_signature(body: bytes) -> str:
    other = ec.generate_private_key(ec.SECP256R1())
    return base64.b64encode(other.sign(body, ec.ECDSA(hashes.SHA256()))).decode()


@pytest.mark.parametrize("tamper", ["body-altered", "other-key", "not-base64", "truncated"])
def test_a_bad_signature_is_401_counted_and_touches_no_key(db: Database, tamper: str) -> None:
    w = _World(db, 9_100_030)
    [key] = w.mint()
    body, headers = w.fake.delivery([key])
    if tamper == "body-altered":
        body = body.replace(b"gist", b"gisT")  # signed, then altered in transit
    elif tamper == "other-key":
        headers[SIGNATURE_HEADER] = _other_key_signature(body)
    elif tamper == "not-base64":
        headers[SIGNATURE_HEADER] = "!!not base64!!"
    else:
        headers[SIGNATURE_HEADER] = headers[SIGNATURE_HEADER][:-8]
    before = _failures()
    with w.client() as client:
        refused = _post(client, body, headers)
    assert refused.status_code == 401
    assert _failures() == before + 1
    assert _status(db, key) == ("active", None) and _revocations(db) == 0


@pytest.mark.parametrize("missing", [ID_HEADER, SIGNATURE_HEADER, "both", "empty"])
def test_a_missing_header_is_401_before_any_key_fetch(db: Database, missing: str) -> None:
    w = _World(db, 9_100_031)
    [key] = w.mint()
    body, headers = w.fake.delivery([key])
    if missing == "both":
        headers = {}
    elif missing == "empty":
        headers[SIGNATURE_HEADER] = ""
    else:
        del headers[missing]
    before = _failures()
    with w.client() as client:
        refused = _post(client, body, headers)
    assert refused.status_code == 401 and _failures() == before + 1
    assert w.fetches() == 0
    assert _status(db, key) == ("active", None)


def test_an_unknown_identifier_refetches_once_then_is_401_and_refetches_at_most_once_a_minute(db: Database) -> None:
    w = _World(db, 9_100_032)
    [key] = w.mint()
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        assert w.fetches() == 1
        w.clock.advance(timedelta(seconds=61))
        body, headers = w.fake.delivery([key])
        headers[ID_HEADER] = "fixture-key-nobody-knows"
        before = _failures()
        assert _post(client, body, headers).status_code == 401
        assert w.fetches() == 2  # exactly one refetch
        assert _post(client, body, headers).status_code == 401
        assert w.fetches() == 2  # an unsigned flood cannot make every request a fetch
        assert _failures() == before + 2
    assert _status(db, key) == ("active", None)


def test_after_github_rotates_its_key_a_delivery_signed_with_the_new_one_verifies_through_the_refetch(
    db: Database,
) -> None:
    w = _World(db, 9_100_033)
    [key] = w.mint()
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        old_identifier = w.fake.key_identifier
        w.fake.rotate()
        assert w.fake.key_identifier != old_identifier
        w.clock.advance(timedelta(seconds=61))
        _ok(_post(client, *w.fake.delivery([key])))
    assert w.fetches() == 2
    assert _status(db, key) == ("revoked", "leak_github")


@pytest.mark.parametrize("kind", ["500", "timeout", "401"])
def test_when_the_key_list_cannot_be_fetched_the_answer_is_503_and_no_key_is_touched(db: Database, kind: str) -> None:
    """§8.4: GitHub retries a 503. A failed fetch starts the minute's throttle too: within it the answer is 503 with
    no fetch; GitHub's retry after it verifies."""
    w = _World(db, 9_100_034)
    [key] = w.mint()
    body, headers = w.fake.delivery([key])
    before = _failures()
    w.fake.fail_next("secret_scanning_keys", kind)
    with w.client() as client:
        failed = _post(client, body, headers)
        assert failed.status_code == 503 and w.fetches() == 1
        assert _status(db, key) == ("active", None) and _revocations(db) == 0
        w.clock.advance(timedelta(seconds=REFETCH_MIN_S - 1))
        assert _post(client, body, headers).status_code == 503  # inside the minute: no fetch
        assert w.fetches() == 1
        w.clock.advance(timedelta(seconds=1))
        _ok(_post(client, body, headers))  # GitHub's retry, a minute on
    assert w.fetches() == 2 and _failures() == before
    assert _status(db, key) == ("revoked", "leak_github")


def test_after_a_failed_fetch_a_burst_of_unknown_identifiers_within_a_minute_makes_no_fetch(db: Database) -> None:
    w = _World(db, 9_100_036)
    [key] = w.mint()
    w.fake.fail_next("secret_scanning_keys", "500")
    body, headers = w.fake.delivery([key])
    with w.client() as client:
        assert _post(client, body, headers).status_code == 503
        for n in range(8):
            w.clock.advance(timedelta(seconds=5))
            assert _post(client, body, {**headers, ID_HEADER: f"fixture-key-burst-{n}"}).status_code == 503
    assert w.fetches() == 1
    assert _status(db, key) == ("active", None)


def test_a_failed_refresh_of_a_stale_list_keeps_the_cached_keys_in_use(db: Database) -> None:
    w = _World(db, 9_100_037)
    [key] = w.mint()
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        w.clock.advance(timedelta(seconds=CACHE_S + 1))
        w.fake.fail_next("secret_scanning_keys", "500")
        _ok(_post(client, *w.fake.delivery([key])))  # the refresh failed; the known key still verifies
        assert w.fetches() == 2
        _ok(_post(client, *w.fake.delivery([generate_key()])))  # still stale, but inside the minute: no fetch
        assert w.fetches() == 2
        w.clock.advance(timedelta(seconds=REFETCH_MIN_S))
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        assert w.fetches() == 3
    assert _status(db, key) == ("revoked", "leak_github")


def test_an_unknown_identifier_whose_refetch_fails_is_503(db: Database) -> None:
    w = _World(db, 9_100_038)
    [key] = w.mint()
    before = _failures()
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        w.clock.advance(timedelta(seconds=REFETCH_MIN_S + 1))
        w.fake.fail_next("secret_scanning_keys", "500")
        body, headers = w.fake.delivery([key])
        assert _post(client, body, {**headers, ID_HEADER: "fixture-key-nobody-knows"}).status_code == 503
        assert w.fetches() == 2
        _ok(_post(client, body, headers))  # the cached list is fresh: the known key verifies without a fetch
        assert w.fetches() == 2
    assert _failures() == before
    assert _status(db, key) == ("revoked", "leak_github")


@pytest.mark.parametrize("error", ["real-client-refused", "no-oauth-file"])
def test_a_missing_github_client_is_503_not_500(db: Database, error: str) -> None:
    """No real client in ``test`` or ``drill`` (§11.4.5), or no OAuth file: the key list is unavailable."""
    w = _World(db, 9_100_039)
    [key] = w.mint()

    def refused() -> GitHubClient:
        if error == "real-client-refused":
            raise RealClientRefusedError("github: no real client in ES_MODE=test (spec §11.4.5)")
        raise ValueError("the es-github-oauth secret file is missing")

    w.app.state.es.console.github = refused
    with w.client() as client:
        failed = _post(client, *w.fake.delivery([key]))
    assert failed.status_code == 503 and failed.json() == {"message": "key list unavailable"}
    assert w.fake.calls == [] and _status(db, key) == ("active", None)


def test_the_key_list_is_cached_for_24_hours(db: Database) -> None:
    w = _World(db, 9_100_035)
    with w.client() as client:
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        assert w.fetches() == 1
        w.clock.advance(timedelta(seconds=CACHE_S - 1))
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        assert w.fetches() == 1
        w.clock.advance(timedelta(seconds=1))
        _ok(_post(client, *w.fake.delivery([generate_key()])))
        assert w.fetches() == 2
    assert CACHE_S == 24 * 3600


# ---- step 1: the body's size ----------------------------------------------------------------------------------------


def test_a_body_over_64_kib_is_refused_and_one_at_64_kib_is_served(db: Database) -> None:
    """Part 09 §9.5: the proxy's 64 KiB, not the API's 16 KiB (a GitHub batch can be large)."""
    w = _World(db, 9_100_040)
    over, at = w.mint(2)
    assert MAX_BODY == 64 * 1024
    with w.client() as client:
        refused = _post(client, *_padded(w.fake, over, MAX_BODY + 1))
        assert refused.status_code == 413
        assert w.fetches() == 0
        _ok(_post(client, *_padded(w.fake, at, MAX_BODY)))
    assert _status(db, over) == ("active", None)
    assert _status(db, at) == ("revoked", "leak_github")
    [(*_, new)] = _audit(db, at)
    assert len(new["url"]) == 2048  # the recorded url is bounded


# ---- §8.4 "Upload failure": the revocation fails --------------------------------------------------------------------


def test_a_revocation_whose_safety_record_fails_is_503_and_the_key_stays_live(db: Database) -> None:
    w = _World(db, 9_100_050, safety=_FailingSafety())
    [key] = w.mint()
    with w.client() as client:
        failed = _post(client, *w.fake.delivery([key]))
    assert failed.status_code == 503
    assert _status(db, key) == ("active", None) and _audit(db, key) == []


def test_a_revocation_whose_database_write_fails_is_503_and_the_key_stays_live(db: Database) -> None:
    w = _World(db, 9_100_051)
    [key] = w.mint()
    owner(db, "REVOKE UPDATE ON api_keys FROM es_api")
    try:
        with w.client() as client:
            failed = _post(client, *w.fake.delivery([key]))
    finally:
        owner(db, "GRANT UPDATE ON api_keys TO es_api")
    assert failed.status_code == 503
    assert _status(db, key) == ("active", None) and _audit(db, key) == []
