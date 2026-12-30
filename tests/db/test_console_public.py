"""Terms changes, the banner command, the coverage page and the status line against Postgres (spec Part 08 §8.8, §8.9,
§8.12 rows ``banner set|clear`` and ``terms publish``; REQ-C6-29, REQ-C6-25, REQ-C6-30's ``service-notice``; M4b.3).

Versions, outlets and accounts are synthetic. ``terms publish`` and ``banner`` run through ``es-admin``'s parser and
runner on the system clock (the test server's clock is the host's), so the 30-day rule is measured from now."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.api.app import create_app
from es.clock import FakeClock
from es.console import coverage as coverage_module
from es.console.legal import versions_on_disk
from es.console.signin import _landing
from es.console.status import StatusLine
from es.ops import admin
from es.shell.csrf import csrf_token
from es.shell.notices import PolicyCache
from es.shell.sessions import SESSION_COOKIE, session_hash
from es.shell.terms import Versions
from tests.db import rows
from tests.db.search_rows import Doc
from tests.db.test_search_pipeline import put
from tests.fakes.github import FakeGitHub
from tests.support.api import FIXTURE_KEY, FixtureKeyStore, client, db_app, fixture_keys
from tests.support.console import COOKIE_KEY, SAME_ORIGIN, browser, console_app, session_for
from tests.support.database import Database
from tests.support.search import search_services
from tests.support.shell import api_dsn, connect, db_now, owner

DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
GATED = ("/account", "/account/keys", "/account/usage")
OPEN = ("/account/export", "/account/delete", "/account/terms")


class _Every:
    def __contains__(self, _: object) -> bool:
        return True


@pytest.fixture(autouse=True)
def _texts_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests exercise §8.8's version rules (M4b.3) with versions that have no text under ``legal/``; M4b.4's
    check that a published version has its file is ``test_terms_publish_refuses_a_version_without_its_text``."""
    monkeypatch.setattr(admin, "versions_on_disk", lambda doc: _Every())


def test_terms_publish_refuses_a_version_without_its_text(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR-070 decision 2: a published version names a file ``legal/<doc>/<version>.md``."""
    monkeypatch.setattr(admin, "versions_on_disk", versions_on_disk)
    assert "does not exist" in _refused(db, "terms", "publish", "terms", "2026-12-01", "--effective", _day(db, 0))
    assert _versions(db) is None  # nothing written: the refusal precedes the write
    assert "terms_version" in _es_admin(db, "terms", "publish", "terms", "2026-12-22", "--effective", _day(db, 0))


def _es_admin(db: Database, *argv: str) -> str:
    args = admin._parser().parse_args(list(argv))
    return asyncio.run(admin._run(args, api_dsn(db)))


def _refused(db: Database, *argv: str) -> str:
    with pytest.raises(admin.AdminError) as refused:
        _es_admin(db, *argv)
    return str(refused.value)


def _versions(db: Database, key: str = "terms_version") -> Versions | None:
    found = owner(db, "SELECT value FROM policy_config WHERE key = %s", [key])
    return Versions.parse(found[0][0]) if found else None


def _day(db: Database, days: int) -> str:
    return (db_now(db).date() + timedelta(days=days)).isoformat()


class _Person:
    def __init__(self, db: Database, github_id: int, app: Any) -> None:
        self.db, self.app = db, app
        self.account, self.token = session_for(db, github_id)

    def browser(self) -> Any:
        c = browser(self.app)
        c.cookies.set(SESSION_COOKIE, self.token)
        return c

    def post(self, c: Any, path: str, **data: str) -> Any:
        csrf = csrf_token(COOKIE_KEY, session_hash(self.token))
        return c.post(path, data={"csrf": csrf, **data}, headers=SAME_ORIGIN)

    def tos(self) -> tuple[str, datetime | None]:
        [(version, at)] = owner(self.db, "SELECT tos_version, tos_accepted_at FROM accounts WHERE account_id = %s",
                                [self.account])  # fmt: skip
        return version, at


def _landing_of(db: Database, account: UUID) -> str:
    async def body() -> str:
        async with await connect(api_dsn(db)) as conn:
            return await _landing(conn, account)

    return asyncio.run(body())


# ---- REQ-C6-29: terms publish ----------------------------------------------------------------------------------------


def test_terms_publish_refuses_29_days_and_publishes_30_with_its_audit_row(db: Database) -> None:
    assert "terms_version" in _es_admin(db, "terms", "publish", "terms", "2026-12-01", "--effective", _day(db, 0))
    first = Versions("2026-12-01", "2026-12-01", None, None, (("2026-12-01", _day(db, 0)[:10]),))  # Q-112: effective
    assert _versions(db) == first  # the first version: in force at once
    message = _refused(db, "terms", "publish", "terms", "2027-01-20", "--effective", _day(db, 29))
    assert "30 days' notice" in message and "29 days away" in message
    assert _versions(db) == first  # nothing written
    _es_admin(db, "terms", "publish", "terms", "2027-01-20", "--effective", _day(db, 30))
    found = _versions(db)
    assert found is not None and found.next == "2027-01-20" and found.current == "2026-12-01"
    assert found.next_effective_at == datetime.fromisoformat(_day(db, 30)).replace(tzinfo=UTC)
    audit = owner(db, "SELECT actor, new_value->'value'->>'next', new_value->>'reason' FROM audit_log "
                      "WHERE action = 'policy.set' AND object_id = 'terms_version' ORDER BY audit_id")  # fmt: skip
    assert [a[:2] for a in audit] == [("es-admin", None), ("es-admin", "2027-01-20")]
    assert "terms publish terms 2027-01-20" in audit[1][2] and "(material)" in audit[1][2]


def test_editorial_changes_current_only_and_policy_set_cannot_write_the_members(db: Database) -> None:
    _es_admin(db, "terms", "publish", "privacy", "2026-12-01", "--effective", _day(db, 0))
    _es_admin(db, "terms", "publish", "privacy", "2026-12-05", "--effective", _day(db, 0), "--editorial")
    today = _day(db, 0)[:10]
    assert _versions(db, "privacy_version") == Versions(
        "2026-12-05", "2026-12-01", None, None, (("2026-12-01", today), ("2026-12-05", today))
    )  # Q-112
    assert "terms publish" in _refused(db, "policy", "set", "terms_version", "{}", "--reason", "x")
    assert "`banner` command" in _refused(db, "policy", "set", "console_banner", "x", "--reason", "x")


def test_an_acceptable_use_change_needs_the_terms_version_of_its_date(db: Database) -> None:
    for doc in ("terms", "acceptable-use"):
        _es_admin(db, "terms", "publish", doc, "2026-12-01", "--effective", _day(db, 0))
    assert "Terms version" in _refused(db, "terms", "publish", "acceptable-use", "2027-02-01", "--effective",
                                       _day(db, 31))  # fmt: skip
    _es_admin(db, "terms", "publish", "terms", "2027-02-01", "--effective", _day(db, 31))
    _es_admin(db, "terms", "publish", "acceptable-use", "2027-02-01", "--effective", _day(db, 31))
    assert (_versions(db, "aup_version") or Versions(None, None, None, None)).next == "2027-02-01"


# ---- REQ-C6-29: acceptance and the notice --------------------------------------------------------------------------


def test_an_account_that_has_not_accepted_reaches_the_acceptance_page_first_with_export_and_deletion_open(
    db: Database,
) -> None:
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    person = _Person(db, 7_300_001, app)
    with person.browser() as c:
        assert [c.get(p).status_code for p in GATED] == [200, 200, 200]  # no Terms published: nothing to accept
        _es_admin(db, "terms", "publish", "terms", "2026-12-01", "--effective", _day(db, 0))
        assert _landing_of(db, person.account) == "/account/terms"
        for path in GATED:
            gated = c.get(path)
            assert (gated.status_code, gated.headers["location"]) == (303, "/account/terms"), path
        assert person.post(c, "/account/keys", name="k", scope="read:documents").headers["location"] == "/account/terms"
        page = c.get("/account/terms")
        assert page.status_code == 200 and 'name="version" value="2026-12-01"' in page.text
        assert 'href="/account">Later' not in page.text  # not deferrable: the version is in force
        assert [c.get(p).status_code for p in OPEN[:2]] == [200, 200]  # export and deletion stay reachable
        assert person.post(c, "/account/terms", version="2026-11-01").headers["location"] == "/account/terms"
        assert person.tos()[0] == "pre-launch"  # a version not offered changes nothing
        accepted = person.post(c, "/account/terms", version="2026-12-01")
        assert (accepted.status_code, accepted.headers["location"]) == (303, "/account")
        version, at = person.tos()
        assert version == "2026-12-01" and at is not None and abs(at - db_now(db)) < timedelta(minutes=1)
        assert [c.get(p).status_code for p in GATED] == [200, 200, 200]
        assert _landing_of(db, person.account) == "/account"
        assert c.get("/account/terms").headers["location"] == "/account"  # nothing to offer
        out = person.post(c, "/signout")
        assert out.status_code == 303


def test_the_notice_and_banner_reach_only_accounts_that_have_not_accepted_and_can_be_deferred(db: Database) -> None:
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    _es_admin(db, "terms", "publish", "terms", "2026-12-01", "--effective", _day(db, 0))
    _es_admin(db, "terms", "publish", "privacy", "2026-12-01", "--effective", _day(db, 0))
    waiting, ahead = _Person(db, 7_300_002, app), _Person(db, 7_300_003, app)
    owner(db, "UPDATE accounts SET tos_version = '2026-12-01'")
    _es_admin(db, "terms", "publish", "terms", "2027-01-25", "--effective", _day(db, 35))
    _es_admin(db, "terms", "publish", "privacy", "2027-01-25", "--effective", _day(db, 35))
    owner(db, "UPDATE accounts SET tos_version = '2027-01-25' WHERE account_id = %s", [ahead.account])
    assert _landing_of(db, waiting.account) == "/account/terms"  # the first page of its session
    assert _landing_of(db, ahead.account) == "/account"
    with waiting.browser() as c:
        page = c.get("/account/terms")
        assert 'name="version" value="2027-01-25"' in page.text and 'href="/account">Later' in page.text
        home = c.get("/account")  # deferrable: the pages stay open during the notice
        assert home.status_code == 200
        assert "Terms of Service (2027-01-25) takes effect" in home.text
        assert "Privacy Policy (2027-01-25) takes effect" in home.text
        person = waiting
        person.post(c, "/account/terms", version="2027-01-25")
        assert "Terms of Service (2027-01-25)" not in c.get("/account").text
    with ahead.browser() as c:
        text = c.get("/account").text
        assert "Terms of Service (2027-01-25)" not in text  # accepted already: no banner
        assert "Privacy Policy (2027-01-25) takes effect" in text  # privacy takes no acceptance: every account


def test_an_acceptable_use_banner_follows_acceptance_of_the_terms_version_it_ships_with(db: Database) -> None:
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    for doc in ("terms", "acceptable-use"):
        _es_admin(db, "terms", "publish", doc, "2026-12-01", "--effective", _day(db, 0))
    waiting, ahead = _Person(db, 7_300_006, app), _Person(db, 7_300_007, app)
    owner(db, "UPDATE accounts SET tos_version = '2026-12-01'")
    _es_admin(db, "terms", "publish", "terms", "2027-02-01", "--effective", _day(db, 40))
    _es_admin(db, "terms", "publish", "acceptable-use", "2027-02-03", "--effective", _day(db, 40))  # another number
    owner(db, "UPDATE accounts SET tos_version = '2027-02-01' WHERE account_id = %s", [ahead.account])
    with waiting.browser() as c:
        assert "Acceptable Use Policy (2027-02-03) takes effect" in c.get("/account").text
    with ahead.browser() as c:  # accepted the Terms version that covers it
        assert "Acceptable Use Policy (2027-02-03)" not in c.get("/account").text


# ---- §8.12: banner set|clear, and the service notice ----------------------------------------------------------------


def test_banner_set_and_clear_reach_the_console_and_the_api(db: Database) -> None:
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)), policy=True)
    person = _Person(db, 7_300_004, app)
    assert "no banner is set" in _refused(db, "banner", "clear")
    assert "one line" in _refused(db, "banner", "set", "two\nlines")
    _es_admin(db, "banner", "set", "Maintenance tonight at 22:00 UTC.")
    with person.browser() as c:
        assert "Maintenance tonight at 22:00 UTC." in c.get("/account").text
    _es_admin(db, "banner", "clear")
    with person.browser() as c:
        assert "Maintenance tonight" not in c.get("/account").text
    assert "no banner is set" in _refused(db, "banner", "clear")  # cleared: null
    audit = owner(db, "SELECT new_value->'value', new_value->>'reason' FROM audit_log "
                      "WHERE object_id = 'console_banner' ORDER BY audit_id")  # fmt: skip
    assert audit == [({"message": "Maintenance tonight at 22:00 UTC."}, "banner set"), (None, "banner clear")]


def _connector(db: Database, fail: list[bool] | None = None) -> Any:
    """A pool's ``connection()`` stand-in, as ``es_api``; it raises while ``fail[0]`` is set."""

    @asynccontextmanager
    async def connected() -> AsyncIterator[Any]:
        if fail and fail[0]:
            raise psycopg.OperationalError("planted")
        async with await connect(api_dsn(db)) as conn:
            yield conn

    return connected


def test_the_api_reads_the_banner_and_a_pending_terms_version_through_its_cache(db: Database) -> None:
    """REQ-C6-30 end to end: ``banner set`` and ``terms publish`` reach EP-02's envelope through ``PolicyCache``'s own
    read (as ``es_api``), at most a minute late, and a failed read keeps the last values."""
    clock, fail = FakeClock(db_now(db)), [False]
    store = FixtureKeyStore()
    store.add(FIXTURE_KEY, tos_version="2026-12-01")
    app = db_app(db.dsn, keys=store, clock=clock, policy=PolicyCache(_connector(db, fail), clock))

    def codes() -> dict[str, Any]:
        response = client(app).get(DOC_URL)
        assert response.status_code == 200, response.text
        return {n["code"]: n for n in response.json()["notices"]}

    assert codes() == {}
    _es_admin(db, "terms", "publish", "terms", "2026-12-01", "--effective", _day(db, 0))
    _es_admin(db, "terms", "publish", "terms", "2027-02-01", "--effective", _day(db, 40))
    _es_admin(db, "banner", "set", "Maintenance tonight at 22:00 UTC.")
    assert codes() == {}  # read less than a minute ago
    clock.advance(timedelta(seconds=60))
    found = codes()
    assert found["service-notice"]["message"] == "Maintenance tonight at 22:00 UTC."
    assert found["terms-update"]["details"]["version"] == "2027-02-01"
    _es_admin(db, "banner", "clear")
    fail[0] = True
    clock.advance(timedelta(seconds=60))
    assert set(codes()) == {"service-notice", "terms-update"}  # the read failed: the last values stand
    fail[0] = False
    clock.advance(timedelta(seconds=60))
    assert set(codes()) == {"terms-update"}


# ---- REQ-C6-25: /coverage --------------------------------------------------------------------------------------------


def test_the_coverage_page_totals_equal_ep_07s_sums_and_name_the_window(db: Database) -> None:
    now = db_now(db)
    with db.connect() as conn:
        outlets = {d: rows.outlet(conn, d, s) for d, s in (("capitol.example", "national"), ("town.example", "local"),
                                                             ("quiet.example", "state"))}  # fmt: skip
        put(conn, outlets["capitol.example"], [Doc(f"Harbor report {i}", now - timedelta(days=i + 1), "Body text.")
                                               for i in range(3)])  # fmt: skip
        put(conn, outlets["town.example"], [Doc("Council vote", now - timedelta(days=2), "Body text.")])
        conn.execute("UPDATE outlets SET ccbot_disallowed = 'yes', robots_checked_at = '2026-12-01T17:40:56Z' "
                     "WHERE domain = 'quiet.example'")  # fmt: skip
        rows.outlet(conn, "blocked-out.example")
        conn.execute("UPDATE outlets SET in_scope = false, ccbot_disallowed = 'yes', name = 'Out Of Scope Daily' "
                     "WHERE domain = 'blocked-out.example'")  # fmt: skip
        conn.execute("UPDATE outlets SET summary_disabled = true WHERE domain = 'town.example'")
        conn.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")
        days = conn.execute("SELECT value FROM policy_config WHERE key = 'window_days'").fetchone()[0]  # type: ignore[index]
    api = create_app(clock=FakeClock(now), keys=fixture_keys(), services=search_services(db.dsn))
    edges = client(api).get("/v1/sources", params={"first": 100}).json()["edges"]
    live = [e["node"] for e in edges if e["node"]["document_count"] > 0]
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    with browser(app) as anonymous:
        page = anonymous.get("/coverage")
    assert page.status_code == 200 and page.headers["cache-control"] == "public, max-age=600"
    text = page.text
    documents = sum(n["document_count"] for n in live)
    assert f"<strong>{len(live)}</strong> outlets with <strong>{documents}</strong>" in text
    assert f"over the last {days} days" in text and f"in the last {days} days" in text
    assert "<td>capitol.example</td><td>national</td><td>3</td>" in text
    assert "<td>town.example</td><td>local</td><td>1</td>" in text and "<td>no</td>" in text  # summaries off
    assert "quiet.example</td>" not in text  # no live documents: not in the table
    assert "registry has 4 rows, 3 of them in scope" in text
    assert "These 2 outlets (1 of them in scope) block Common Crawl" in text and "read on 2026-12-01" in text
    assert "Synthetic quiet.example (quiet.example)</li>" in text
    assert "Out Of Scope Daily (blocked-out.example), out of scope</li>" in text
    assert 'href="/legal"' in text and "CC-NEWS" in text
    with browser(app) as anonymous:
        docs = anonymous.get("/docs/coverage").text
    for served in (text, docs):  # Q-114: no page promises the withdrawn corpus
        assert "so they are absent." in served and "Episteme's own corpus" not in served


def test_the_coverage_page_is_kept_ten_minutes(db: Database) -> None:
    clock = FakeClock(db_now(db))
    app = console_app(db, FakeGitHub(), clock)
    with browser(app) as anonymous:
        before = anonymous.get("/coverage").text
        with db.connect() as conn:
            put(conn, rows.outlet(conn, "late.example"), [Doc("Late", db_now(db) - timedelta(days=1), "Body.")])
            conn.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")
        clock.advance(timedelta(minutes=9))
        assert anonymous.get("/coverage").text == before
        clock.advance(timedelta(minutes=1))
        assert "late.example" in anonymous.get("/coverage").text


def test_a_failed_coverage_read_keeps_the_last_page_and_waits_out_the_period(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock, reads = FakeClock(db_now(db)), [0]

    async def failing(conn: Any) -> Any:
        reads[0] += 1
        raise psycopg.OperationalError("planted")

    app = console_app(db, FakeGitHub(), clock)
    with browser(app) as anonymous:
        monkeypatch.setattr(coverage_module, "read_coverage", failing)
        assert anonymous.get("/coverage").status_code == 503  # nothing read yet: the 503 page, never a 500
        monkeypatch.undo()
        clock.advance(timedelta(minutes=10))
        good = anonymous.get("/coverage")
        assert good.status_code == 200
        monkeypatch.setattr(coverage_module, "read_coverage", failing)
        clock.advance(timedelta(minutes=10))
        assert [anonymous.get("/coverage").text for _ in range(3)] == [good.text] * 3
    assert reads == [2]  # one failed read per period, not one per request


# ---- the status line -------------------------------------------------------------------------------------------------


def test_every_console_page_carries_the_status_line(db: Database) -> None:
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('ingested_through', '\"2026-12-20T08:15:00Z\"') "
              "ON CONFLICT (key) DO UPDATE SET value = excluded.value")  # fmt: skip
    app = console_app(db, FakeGitHub(), FakeClock(db_now(db)), status=True)
    person = _Person(db, 7_300_005, app)
    line = "Status: ingest complete through 2026-12-20 08:15 UTC · Ask available · Summaries available."
    with browser(app) as anonymous:
        for path in ("/", "/docs", "/docs/errors", "/changelog", "/coverage", "/signin"):
            assert line in anonymous.get(path).text, path
    with person.browser() as c:
        for path in ("/account", "/account/keys", "/account/usage", "/account/delete"):
            assert line in c.get(path).text, path
    plain = console_app(db, FakeGitHub(), FakeClock(db_now(db)))
    with browser(plain) as anonymous:
        assert "Status: unavailable." in anonymous.get("/docs").text  # no reader: said, never a failed page


def test_a_failing_budget_reader_says_the_status_is_unavailable(db: Database) -> None:
    class Broken:
        async def state(self, feature: Any) -> Any:
            raise RuntimeError("planted")

    line = StatusLine(_connector(db), FakeClock(db_now(db)), Broken())
    assert asyncio.run(line.text()) == "Status: unavailable."
