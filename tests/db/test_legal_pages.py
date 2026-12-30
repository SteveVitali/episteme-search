"""The legal pages through the application against Postgres (spec Part 08 §8.10, §8.8, §8.9; Part 02 §2.9, §2.14;
REQ-C6-27, REQ-B2-24, REQ-B2-25, REQ-B2-40; M4b.4).

The console is the one ``production_app`` builds (``tests.support.console``), its placeholders the invented values of
``es.console.legal.INVENTED_VALUES`` (I-8, K13) or none at all (the launch check's case). Versions are published with
``es-admin terms publish`` on the system clock; the window is the database's ``search_window()``."""

from __future__ import annotations

import asyncio
import html
import re
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI

from es.clock import FakeClock
from es.console.legal import INVENTED_VALUES, transparency_cells, versions_on_disk
from es.ops import admin
from es.ops.policy import set_policy
from es.shell.terms import DOCS
from tests.fakes.github import FakeGitHub, FakeUser
from tests.support.console import accept, browser, console_app, sign_in
from tests.support.database import Database
from tests.support.shell import api_dsn, connect, db_now, owner

DRAFT = "2026-12-30"  # Q-112: M4c.10d's versions; M4b.4's 2026-12-22 drafts are never-published records
OLD = "2026-12-22"
WINDOW = 47
TITLES = {"terms": "Terms of Service", "acceptable-use": "Acceptable Use Policy", "privacy": "Privacy Policy"}


def _app(db: Database, *, values: bool = True, fake: FakeGitHub | None = None) -> FastAPI:
    app = console_app(db, fake or FakeGitHub(), FakeClock(db_now(db)))
    app.state.es.console.legal_values = INVENTED_VALUES if values else None
    return app


def _get(app: FastAPI, path: str) -> Any:
    with browser(app) as client:
        return client.get(path)


def _text(response: Any) -> str:
    """The page's text: tags dropped, entities decoded, white space folded."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", response.text)).split())


def _main(response: Any) -> str:
    """The page's own content, without the site footer every page shares."""
    text: str = response.text
    return text.split("<main>", 1)[1].split("</main>", 1)[0]


def _publish(db: Database, doc: str, version: str) -> None:
    today = db_now(db).date().isoformat()
    args = admin._parser().parse_args(["terms", "publish", doc, version, "--effective", today])
    asyncio.run(admin._run(args, api_dsn(db)))


def _window(db: Database, days: int) -> None:
    owner(db, "UPDATE policy_config SET value = to_jsonb(%s::int) WHERE key = 'window_days'", [days])


# ---- REQ-C6-27: /legal, /legal/{doc} and /legal/{doc}/{version} ---------------------------------------------------


def test_the_legal_page_lists_the_three_documents_with_their_versions_and_no_placeholder(db: Database) -> None:
    _window(db, WINDOW)
    response = _get(_app(db), "/legal")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert "{{" not in response.text and "}}" not in response.text
    for doc, title in TITLES.items():
        assert f'<a href="/legal/{doc}">{title}</a>' in response.text
        newest = versions_on_disk(doc)[0]
        assert f'<a href="/legal/{doc}/{newest}">{newest}</a> (draft, not in force)' in response.text
        assert f"/legal/{doc}/{OLD}" not in response.text  # Q-112: never published and older than {newest}
    text = _text(response)
    assert "No designated agent is registered" in text and INVENTED_VALUES["LEGAL_EMAIL"] in text  # Q-112
    assert "(i) a signature" in text and "CCBot" in text


def test_the_window_on_the_legal_page_is_search_window(db: Database) -> None:
    """REQ-C6-27: a window in the text equals ``window_days``."""
    for days in (WINDOW, 61):
        _window(db, days)
        [(window,)] = owner(db, "SELECT (extract(epoch FROM search_window()) / 86400)::int")
        assert window == days
        text = _text(_get(_app(db), "/legal"))
        assert f"over the last {window} days" in text and f"unreadable {window} days after its date" in text
        assert re.findall(r"(?:last|unreadable) (\d+) days", text) == [str(window)] * 2


def test_a_document_before_any_publish_shows_its_draft_and_once_published_is_in_force(db: Database) -> None:
    app = _app(db)
    before = _get(app, "/legal/terms")
    assert before.status_code == 200
    assert f"Version {DRAFT}: draft, not in force." in _text(before)
    assert "in force. Effective" not in _text(before)
    _publish(db, "terms", DRAFT)
    today = db_now(db).date().isoformat()
    after = _text(_get(app, "/legal/terms"))
    assert f"Version {DRAFT}: in force. Effective {today}." in after  # Q-112: the date --effective gave it
    assert "can be wrong" in after and "ai_generated" in after
    assert f"Version {DRAFT}: draft, not in force." in _text(_get(app, "/legal/privacy"))  # each document on its own
    listing = _get(app, "/legal").text
    assert f'<a href="/legal/terms/{DRAFT}">{DRAFT}</a> (in force, effective {today})' in listing
    assert f'<a href="/legal/privacy/{DRAFT}">{DRAFT}</a> (draft, not in force)' in listing


@pytest.mark.parametrize("doc", list(DOCS))
def test_each_version_page_answers_and_an_unknown_one_is_the_html_404(db: Database, doc: str) -> None:
    app = _app(db)
    page = _get(app, f"/legal/{doc}/{DRAFT}")
    assert page.status_code == 200 and "{{" not in page.text
    assert "<h1" in page.text and TITLES[doc] in page.text
    for path in (f"/legal/{doc}/1999-01-01", f"/legal/{doc}/latest", f"/legal/{doc}/{DRAFT}.md"):
        missing = _get(app, path)
        assert missing.status_code == 404, path
        assert missing.headers["content-type"].startswith("text/html"), path
        assert "Not found" in missing.text


def test_an_unknown_document_is_404(db: Database) -> None:
    app = _app(db)
    for path in ("/legal/nope", f"/legal/nope/{DRAFT}", "/legal/index"):
        response = _get(app, path)
        assert response.status_code == 404 and response.headers["content-type"].startswith("text/html"), path


def test_without_the_values_the_placeholders_remain_on_the_page(db: Database) -> None:
    """REQ-C6-27: with the values absent the page keeps ``{{NAME}}``, which the launch check finds."""
    text = _get(_app(db, values=False), "/legal/terms").text
    assert "{{ENTITY_NAME}}" in text and "{{LEGAL_EMAIL}}" in text  # Q-112: no {{GOVERNING_LAW}} in force
    assert "{{WINDOW_DAYS}}" not in text
    assert INVENTED_VALUES["ENTITY_NAME"] not in text


# ---- REQ-B2-25: links to the privacy page from sign-in and from the docs ---------------------------------------------


def test_sign_in_and_the_docs_link_to_the_privacy_page(db: Database) -> None:
    app = _app(db)
    for path in ("/signin", "/docs"):
        response = _get(app, path)
        assert response.status_code == 200, path
        assert 'href="/legal/privacy"' in _main(response), path
    privacy = _get(app, "/legal/privacy")
    assert privacy.status_code == 200
    text = _text(privacy)
    assert "__Host-es_session" in text and "Evaluation vendors" in text and "Let's Encrypt" in text


# ---- REQ-B2-40: the transparency page ------------------------------------------------------------------------------


def _suppressions(db: Database, basis: str, count: int, host: str) -> None:
    owner(
        db,
        "INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, scope_host, effect, basis, actor) "
        "SELECT now(), now(), uuidv7(), 'host', %s, 'ai_off', %s, 'test-operator' FROM generate_series(1, %s)",
        [host, basis, count],
    )


def test_transparency_merges_cells_below_10_and_names_no_host(db: Database) -> None:
    _suppressions(db, "policy", 3, "hidden-small.example")
    _suppressions(db, "dmca_notice", 12, "hidden-large.example")
    [(lifted,)] = owner(db, "SELECT suppression_id FROM suppressions WHERE basis = 'dmca_notice' LIMIT 1")
    owner(
        db,
        "INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, scope_host, effect, basis, actor, "
        "is_lift, lifts) VALUES (now(), now(), uuidv7(), 'host', 'hidden-large.example', 'ai_off', 'dmca_notice', "
        "'test-operator', true, ARRAY[%s::uuid])",
        [lifted],
    )  # a lift is not a suppression: the count stays 12
    [(quarter,)] = owner(db, "SELECT to_char(date_trunc('quarter', now() AT TIME ZONE 'UTC'), 'YYYY-\"Q\"Q')")
    response = _get(_app(db), "/legal/transparency")
    assert response.status_code == 200
    page = response.text
    assert "<th>dmca_notice</th><th>policy</th>" in page
    assert f"<tr><td>{quarter}</td><td>12</td><td>fewer than 10</td></tr>" in page
    assert ">3<" not in page and "hidden-" not in page and "test-operator" not in page


def test_transparency_with_no_suppression_says_so(db: Database) -> None:
    response = _get(_app(db), "/legal/transparency")
    assert response.status_code == 200 and "No suppressions have been recorded." in response.text


def test_transparency_cells_merge_every_count_below_10() -> None:
    rows = [("2026-Q4", "policy", 9), ("2026-Q4", "dmca_notice", 10), ("2026-Q3", "privacy_request", 1)]
    assert transparency_cells(rows) == [
        {"quarter": "2026-Q4", "cells": {"policy": "fewer than 10", "dmca_notice": "10"}},
        {"quarter": "2026-Q3", "cells": {"privacy_request": "fewer than 10"}},
    ]


# ---- REQ-B2-24: sign-up accepts the version on disk that is in force ------------------------------------------------


def test_sign_up_records_the_published_terms_version_which_its_page_serves(db: Database) -> None:
    [version] = versions_on_disk("terms")[:1]
    fake = FakeGitHub(user=FakeUser(5_400_001, "fixture-legal", db_now(db) - timedelta(days=400)))
    app = _app(db, fake=fake)

    async def open_signup() -> None:
        async with await connect(api_dsn(db)) as conn:
            await set_policy(conn, "signup_open", True, actor="test", reason="legal page tests")

    asyncio.run(open_signup())
    _publish(db, "terms", version)
    with browser(app) as client:
        form = sign_in(client, fake)
        assert form.status_code == 200 and "Create your account" in form.text, form.text
        for doc in DOCS:
            assert f'href="/legal/{doc}"' in _main(form)
        done = accept(client, form)
        assert done.status_code == 303, done.text
        terms = client.get(f"/legal/terms/{version}")
    assert owner(db, "SELECT tos_version FROM accounts WHERE github_user_id = 5400001") == [(version,)]
    assert terms.status_code == 200 and f"Version {version}: in force." in _text(terms)


# ---- Q-112 (M4c.10d): the effective date at publish; the old unpublished drafts ---------------------------------


def test_terms_publish_records_the_effective_date_and_the_page_shows_it(db: Database) -> None:
    later = (db_now(db).date() + timedelta(days=9)).isoformat()
    args = admin._parser().parse_args(["terms", "publish", "privacy", DRAFT, "--effective", later])
    asyncio.run(admin._run(args, api_dsn(db)))
    [(effective,)] = owner(db, "SELECT value->'effective' FROM policy_config WHERE key = 'privacy_version'")
    assert effective == {DRAFT: later}
    text = _text(_get(_app(db), "/legal/privacy"))
    assert f"Version {DRAFT}: takes effect {later}." in text and "Effective" not in text.split("Version", 1)[1][:60]


@pytest.mark.parametrize("doc", list(DOCS))
def test_an_old_draft_never_published_is_neither_listed_nor_served(db: Database, doc: str) -> None:
    app = _app(db)
    assert OLD in versions_on_disk(doc)  # kept in the repository as a record
    for path in (f"/legal/{doc}", "/legal"):
        assert f"/legal/{doc}/{OLD}" not in _get(app, path).text, path
    missing = _get(app, f"/legal/{doc}/{OLD}")
    assert missing.status_code == 404 and "Not found" in missing.text


def test_a_version_published_before_effective_existed_stays_listed_and_served(db: Database) -> None:
    """A value stored before Q-112 names its versions without `effective`: it never hides its own version."""

    async def store() -> None:
        async with await connect(api_dsn(db)) as conn:
            await set_policy(
                conn,
                "terms_version",
                {"current": OLD, "required": OLD, "next": None, "next_effective_at": None},
                actor="test",
                reason="before Q-112",
            )

    asyncio.run(store())
    app = _app(db)
    page = _get(app, f"/legal/terms/{OLD}")
    assert page.status_code == 200 and f"Version {OLD}: in force." in _text(page)
    assert "Effective" not in _text(page).split(f"Version {OLD}: in force.", 1)[1][:12]  # no date recorded: none shown
    assert f'<a href="/legal/terms/{OLD}">{OLD}</a> (in force)' in _get(app, "/legal").text
