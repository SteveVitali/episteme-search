"""``/keys/report-leak`` against Postgres (spec Part 08 §8.4 "Leaked keys", §8.2's CSRF checks 1 and 2, §8.5's public
forms throttle; REQ-C6-14; M4b.4).

The application is the console's (``tests.support.console.console_app``: the console and the key store on one pool as
``es_api``), driven as an anonymous browser over ``https``; the per-IP layer is the one ``create_app`` builds from the
edge settings. The answer is compared byte for byte (``response.content``) across a live, a dead, a malformed and an
unknown key. Keys are minted as the product mints them; identities and keys are invented.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any

import pytest

from es.clock import FakeClock
from es.config.brand import BRAND
from es.console.account import FORM_MAX_BYTES
from es.console.leaks import REPORT_ACTOR, REPORT_LEAK_PATH
from es.shell.keys import display_prefix, generate_key, mint_key, secret_sha256, well_formed
from es.shell.limits import RouteClasses
from es.shell.safety import UNWIRED, SafetyRecords
from es.shell.sessions import SESSION_COOKIE
from tests.fakes.github import FakeGitHub
from tests.support.console import SAME_ORIGIN, browser, console_app, session_for
from tests.support.database import Database
from tests.support.shell import IP_KEY, api_dsn, connect, db_now, owner

RECEIVED = "The report was received."


class _FailingSafety:
    """A safety-record function that cannot save: the revocation rolls back (§8.4)."""

    async def save(self, conn: Any, *, op: str, table_name: str, pk: str, image: Mapping[str, Any], **_: Any) -> bool:
        raise RuntimeError("the safety store is unreachable")


class _World:
    """An account with a session and its keys, and the console's application."""

    def __init__(self, db: Database, github_id: int, *, safety: SafetyRecords = UNWIRED) -> None:
        self.db = db
        self.app = console_app(db, FakeGitHub(), FakeClock(db_now(db)), safety=safety)
        self.account, self.session = session_for(db, github_id)

    def mint(self, count: int = 1) -> list[str]:
        account = self.account

        async def body() -> list[str]:
            async with await connect(api_dsn(self.db)) as conn:
                return [(await mint_key(conn, account_id=account, name=f"k{n}", ip_key=IP_KEY)).key
                        for n in range(count)]  # fmt: skip

        return asyncio.run(body())

    def kill(self, key: str) -> None:
        owner(self.db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user' "
                       "WHERE secret_sha256 = %s", [secret_sha256(key)])  # fmt: skip


def _report(client: Any, text: str, headers: Mapping[str, str] = SAME_ORIGIN) -> Any:
    return client.post(REPORT_LEAK_PATH, data={"key": text}, headers=dict(headers))


def _status(db: Database, key: str) -> tuple[str, str | None]:
    [(status, reason)] = owner(db, "SELECT status::text, revoked_reason FROM api_keys WHERE secret_sha256 = %s",
                               [secret_sha256(key)])  # fmt: skip
    return status, reason


def _audit(db: Database, key: str) -> list[tuple[Any, ...]]:
    return owner(
        db,
        "SELECT actor, object_kind, old_value, new_value FROM audit_log "
        "WHERE action = 'key_revoke' AND new_value->>'display_prefix' = %s ORDER BY audit_id",
        [display_prefix(key)],
    )


def _revocations(db: Database) -> int:
    return int(owner(db, "SELECT count(*) FROM audit_log WHERE action = 'key_revoke'")[0][0])


def _unknown_and_malformed() -> tuple[str, str]:
    unknown = generate_key()
    malformed = unknown[:-1] + ("A" if unknown[-1] != "A" else "B")  # the right shape, a failing checksum
    assert well_formed(unknown) and not well_formed(malformed)
    return unknown, malformed


def test_the_form_is_a_plain_page_without_script(db: Database) -> None:
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    with browser(app) as client:
        page = client.get(REPORT_LEAK_PATH)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert '<form method="post" action="/keys/report-leak">' in page.text and 'name="key"' in page.text
    assert "<script" not in page.text.lower() and RECEIVED not in page.text


def test_a_live_a_dead_a_malformed_and_an_unknown_key_get_the_same_bytes_and_only_the_live_one_is_revoked(
    db: Database,
) -> None:
    w = _World(db, 9_200_001)
    live, dead, bystander = w.mint(3)
    w.kill(dead)
    unknown, malformed = _unknown_and_malformed()
    texts = {
        "live": f"found this in a public gist:\n  API_KEY={live}\nplease kill it",
        "dead": dead,
        "malformed": malformed,
        "unknown": unknown,
    }
    with browser(w.app) as client:
        answers = {label: _report(client, text) for label, text in texts.items()}
        client.cookies.set(SESSION_COOKIE, w.session)
        account_page = client.get("/account")
    for label, answer in answers.items():
        assert answer.status_code == 200, (label, answer.text)
        assert answer.content == answers["live"].content, label
        assert answer.headers["content-type"] == answers["live"].headers["content-type"], label
        assert answer.headers.get("set-cookie") is None, label
    assert RECEIVED in answers["live"].text and live not in answers["live"].text
    assert _status(db, live) == ("revoked", "leak_reported")
    [(actor, kind, old, new)] = _audit(db, live)
    assert (actor, kind, old) == (REPORT_ACTOR, "api_key", {"status": "active"})
    assert new["reason"] == "leak_reported" and new["source"] == "report-leak" and live not in str(new)
    assert _status(db, dead) == ("revoked", "user") and _audit(db, dead) == []
    assert _status(db, bystander) == ("active", None)
    assert _revocations(db) == 1
    banners = re.findall(r'<p class="banner banner-leak">(.*?)</p>', account_page.text, re.S)
    assert len(banners) == 1 and display_prefix(live) in banners[0] and "a report" in banners[0]


@pytest.mark.parametrize(
    "headers",
    [{}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "https://evil.invalid"},
     {"Referer": "https://evil.invalid/keys/report-leak"}],
    ids=["no-header", "cross-site", "same-site", "foreign-origin", "foreign-referer"],
)  # fmt: skip
def test_a_post_that_fails_the_csrf_checks_is_403_and_revokes_nothing(db: Database, headers: dict[str, str]) -> None:
    w = _World(db, 9_200_010)
    [live] = w.mint()
    with browser(w.app) as client:
        refused = _report(client, live, headers)
    assert refused.status_code == 403 and RECEIVED not in refused.text
    assert _status(db, live) == ("active", None) and _revocations(db) == 0


@pytest.mark.parametrize(
    "headers",
    [{"Origin": BRAND.public_origin}, {"Referer": BRAND.public_origin + REPORT_LEAK_PATH}],
    ids=["origin", "referer"],
)
def test_a_same_origin_post_by_origin_or_referer_needs_no_token(db: Database, headers: dict[str, str]) -> None:
    """§8.2 checks 1 and 2 only: the form has no session, so no CSRF token."""
    w = _World(db, 9_200_011)
    [live] = w.mint()
    with browser(w.app) as client:
        answer = _report(client, live, headers)
    assert answer.status_code == 200 and RECEIVED in answer.text
    assert _status(db, live) == ("revoked", "leak_reported")


def test_the_post_is_a_public_form_and_the_sixth_in_an_hour_from_one_address_is_throttled(db: Database) -> None:
    assert REPORT_LEAK_PATH in RouteClasses().public_forms
    w = _World(db, 9_200_020)
    live, other = w.mint(2)
    with browser(w.app) as client:
        first = [_report(client, generate_key()) for _ in range(5)]
        throttled = _report(client, live)
    assert [r.status_code for r in first] == [200] * 5
    assert throttled.status_code == 429 and int(throttled.headers["retry-after"]) >= 1
    assert _status(db, live) == ("active", None)  # refused before the handler: nothing revoked
    with browser(w.app, address="203.0.113.77") as elsewhere:
        assert _report(elsewhere, other).status_code == 200  # the throttle is per address
    assert _status(db, other) == ("revoked", "leak_reported")


@pytest.mark.parametrize("failure", ["safety-record", "database"])
def test_a_failed_revocation_still_answers_the_same_page_and_the_key_stays_live(db: Database, failure: str) -> None:
    w = _World(db, 9_200_030, safety=_FailingSafety() if failure == "safety-record" else UNWIRED)
    [live] = w.mint()
    _, malformed = _unknown_and_malformed()
    if failure == "database":
        owner(db, "REVOKE UPDATE ON api_keys FROM es_api")
    try:
        with browser(w.app) as client:
            failed = _report(client, live)
            baseline = _report(client, malformed)
    finally:
        if failure == "database":
            owner(db, "GRANT UPDATE ON api_keys TO es_api")
    assert failed.status_code == baseline.status_code == 200
    assert failed.content == baseline.content and RECEIVED in failed.text
    assert _status(db, live) == ("active", None) and _audit(db, live) == []


def test_an_oversized_or_non_utf8_body_gets_the_same_page_and_only_a_csrf_failure_is_403(db: Database) -> None:
    """§8.4: the answer is one fixed page whatever is posted; a body the form cannot read finds no key."""
    w = _World(db, 9_200_040)
    in_long, in_binary = w.mint(2)
    form = {"Content-Type": "application/x-www-form-urlencoded", **SAME_ORIGIN}
    long_body = f"key={in_long}&pad=".encode() + b"a" * FORM_MAX_BYTES
    binary_body = b"key=" + in_binary.encode() + b"%0A\xff\xfe\x80"
    assert len(long_body) > FORM_MAX_BYTES
    with pytest.raises(UnicodeDecodeError):
        binary_body.decode("utf-8")
    with browser(w.app) as client:
        baseline = _report(client, generate_key())
        too_long = client.post(REPORT_LEAK_PATH, content=long_body, headers=form)
        not_utf8 = client.post(REPORT_LEAK_PATH, content=binary_body, headers=form)
        cross_site = client.post(REPORT_LEAK_PATH, content=long_body,
                                 headers={**form, "Sec-Fetch-Site": "cross-site"})  # fmt: skip
    for answer in (too_long, not_utf8):
        assert answer.status_code == 200 and answer.content == baseline.content
    assert RECEIVED in baseline.text
    assert cross_site.status_code == 403 and RECEIVED not in cross_site.text
    assert _status(db, in_long) == ("active", None) and _status(db, in_binary) == ("active", None)
    assert _revocations(db) == 0
