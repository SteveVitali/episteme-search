"""The signed-in console against Postgres (spec Part 08 §8.2, §8.3, §8.8, §8.11, §8.12; REQ-C6-06, REQ-C6-07,
REQ-C6-08, REQ-C6-11, REQ-A3-23, REQ-B2-29, REQ-C6-24; M4b.2).

The application is the one ``production_app`` builds (the console and the key store on the API's pool as ``es_api``),
driven as a person's browser over ``https``. Sessions are minted by the product's own function for accounts made by
``es-admin account create``'s; a sign-up through FakeGitHub lands on ``/account`` as well. Lifetimes run on the
database clock (I-12), so the clock fixtures move a session's stored times; key grace runs on the application's clock
(authentication's), so those fixtures move the ``FakeClock``. Identities and keys are invented.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from psycopg.conninfo import make_conninfo

from es.clock import FakeClock
from es.config.brand import BRAND
from es.ids import IdPrefix, format_id
from es.llm.suspension import Suspension
from es.shell.accounts import BanReason, identity_hash, upsert_ban
from es.shell.csrf import csrf_token
from es.shell.deletion import export_columns
from es.shell.keys import ALL_SCOPES, secret_sha256
from es.shell.purge import PURGE_SESSIONS_SQL, purge_limits, purge_sessions
from es.shell.sessions import SESSION_COOKIE, end_account_sessions, session_hash
from es.worker.kinds import REGISTRY
from es.worker.retention import make_retention_handler, retention_monthly
from tests.fakes.github import FakeGitHub
from tests.support.console import (
    COOKIE_KEY,
    IDENTITY_KEY,
    SAME_ORIGIN,
    TERMS,
    accept,
    browser,
    console_app,
    csrf_of,
    new_session,
    open_signup,
    session_for,
    sign_in,
    tables_holding,
)
from tests.support.database import Database
from tests.support.documents import seed_fixture_document
from tests.support.pipeline import job
from tests.support.shell import DOC_URL, api_dsn, bearer, connect, db_now, owner

ORIGIN = {"Origin": BRAND.public_origin}
POSTS = ("/account/keys", "/account/keys/{key}/rotate", "/account/keys/{key}/revoke", "/account/delete", "/signout",
         "/account/sessions/revoke-all")  # fmt: skip
GETS = ("/account", "/account/keys", "/account/usage", "/account/export", "/account/delete")


class _World:
    """One account with a session, the application and its clock."""

    def __init__(self, db: Database, github_id: int = 7_000_001, **app: Any) -> None:
        self.db = db
        self.clock = FakeClock(db_now(db))
        self.app = console_app(db, FakeGitHub(), self.clock, **app)
        self.account, self.token = session_for(db, github_id)
        self.login = f"fixture-{github_id}"

    def browser(self, token: str | None = None) -> Any:
        client = browser(self.app)
        client.cookies.set(SESSION_COOKIE, token or self.token)
        return client

    @property
    def csrf(self) -> str:
        return csrf_token(COOKIE_KEY, session_hash(self.token))

    def post(self, client: Any, path: str, data: Mapping[str, Any] | None = None, **headers: str) -> Any:
        return client.post(path, data={"csrf": self.csrf, **(data or {})}, headers=headers or SAME_ORIGIN)

    def create(self, client: Any, name: str = "k", **fields: Any) -> Any:
        """The create form as a browser posts it: every scope box is checked unless ``scope`` says otherwise."""
        return self.post(client, "/account/keys", {"name": name, "scope": list(ALL_SCOPES), "expiry": "none", **fields})


def _secret(page: Any) -> str:
    text: str = page.text
    return text.split('class="secret" type="text" readonly value="', 1)[1].split('"', 1)[0]


def _key_ids(db: Database, account: UUID, status: str | None = None) -> list[UUID]:
    where = "" if status is None else " AND status = %s"
    params = [account] + ([status] if status else [])
    rows = owner(db, f"SELECT key_id FROM api_keys WHERE account_id = %s{where} ORDER BY created_at", params)  # noqa: S608
    return [r[0] for r in rows]


def _kid(key_id: UUID) -> str:
    return format_id(IdPrefix.KEY, key_id)


def _cookies(response: Any) -> list[str]:
    return [str(line) for line in response.headers.get_list("set-cookie")]


def _sessions(db: Database, account: UUID) -> int:
    return int(owner(db, "SELECT count(*) FROM console_sessions WHERE account_id = %s", [account])[0][0])


# ---- REQ-C6-06: sessions --------------------------------------------------------------------------------------------


def test_a_session_is_valid_at_29_minutes_idle_and_refused_at_31(db: Database) -> None:
    w = _World(db)
    digest = session_hash(w.token)
    owner(db, "UPDATE console_sessions SET last_seen_at = now() - interval '29 minutes' WHERE session_hash = %s",
          [digest])  # fmt: skip
    with w.browser() as client:
        page = client.get("/account")
        assert page.status_code == 200 and w.login in page.text
        [(seen,)] = owner(db, "SELECT now() - last_seen_at FROM console_sessions WHERE session_hash = %s", [digest])
        assert seen < timedelta(minutes=1)  # the 29-minute-old row was touched: idle starts again
        owner(db, "UPDATE console_sessions SET last_seen_at = now() - interval '31 minutes' WHERE session_hash = %s",
              [digest])  # fmt: skip
        refused = client.get("/account")
    assert refused.status_code == 303 and refused.headers["location"] == "/signin"
    assert any(c.startswith(f"{SESSION_COOKIE}=;") and "Max-Age=0" in c for c in _cookies(refused))


def test_a_session_is_refused_at_8_hours_however_recently_it_was_used(db: Database) -> None:
    w = _World(db)
    digest = session_hash(w.token)
    [(lifetime,)] = owner(db, "SELECT expires_at - created_at FROM console_sessions WHERE session_hash = %s", [digest])
    assert lifetime == timedelta(hours=8)
    shift = "UPDATE console_sessions SET created_at = now() - %s, expires_at = now() - %s + interval '8 hours', " \
            "last_seen_at = now() WHERE session_hash = %s"  # fmt: skip
    with w.browser() as client:
        owner(db, shift, [timedelta(hours=7, minutes=59), timedelta(hours=7, minutes=59), digest])
        assert client.get("/account").status_code == 200
        owner(db, shift, [timedelta(hours=8), timedelta(hours=8), digest])
        assert client.get("/account").status_code == 303


def test_last_seen_is_written_at_most_once_a_minute(db: Database) -> None:
    w = _World(db)
    digest = session_hash(w.token)
    owner(db, "UPDATE console_sessions SET last_seen_at = now() - interval '50 seconds' WHERE session_hash = %s",
          [digest])  # fmt: skip
    [(before,)] = owner(db, "SELECT last_seen_at FROM console_sessions WHERE session_hash = %s", [digest])
    with w.browser() as client:
        for _ in range(3):
            assert client.get("/account").status_code == 200
        [(after,)] = owner(db, "SELECT last_seen_at FROM console_sessions WHERE session_hash = %s", [digest])
        assert after == before  # less than a minute old: not written
        owner(db, "UPDATE console_sessions SET last_seen_at = now() - interval '61 seconds' WHERE session_hash = %s",
              [digest])  # fmt: skip
        assert client.get("/account").status_code == 200
    [(moved,)] = owner(db, "SELECT now() - last_seen_at FROM console_sessions WHERE session_hash = %s", [digest])
    assert moved < timedelta(seconds=5)


def test_a_stolen_session_hash_cannot_authenticate(db: Database) -> None:
    """The table holds SHA-256 of the token; presenting the stored hash (in any spelling) hashes to nothing."""
    w = _World(db)
    [(stored,)] = owner(db, "SELECT session_hash FROM console_sessions WHERE account_id = %s", [w.account])
    import base64

    for stolen in (bytes(stored).hex(), base64.urlsafe_b64encode(bytes(stored)).decode().rstrip("=")):
        with w.browser(stolen) as client:
            page = client.get("/account")
        assert page.status_code == 303 and page.headers["location"] == "/signin"
    with w.browser() as client:
        assert client.get("/account").status_code == 200  # the token itself still works


def test_a_page_without_a_session_redirects_to_sign_in_and_a_post_changes_nothing(db: Database) -> None:
    w = _World(db)
    with browser(w.app) as client:
        for path in GETS:
            page = client.get(path)
            assert (page.status_code, page.headers["location"]) == (303, "/signin"), path
        posted = client.post("/account/keys", data={"csrf": w.csrf, "name": "x"}, headers=SAME_ORIGIN)
    assert posted.status_code == 303
    assert _key_ids(db, w.account) == []


def test_sign_out_ends_this_session_only_and_clears_the_cookie(db: Database) -> None:
    w = _World(db)
    second = new_session(db, w.account)
    with w.browser() as client:
        out = w.post(client, "/signout")
        assert out.status_code == 303 and out.headers["location"] == "/signin"
        assert any(c.startswith(f"{SESSION_COOKIE}=;") for c in _cookies(out))
    assert owner(db, "SELECT count(*) FROM console_sessions WHERE session_hash = %s", [session_hash(w.token)]) == [(0,)]
    with w.browser(second) as client:
        assert client.get("/account").status_code == 200  # the other session lives


def test_sign_out_everywhere_ends_every_session_of_the_account(db: Database) -> None:
    w = _World(db)
    others = [new_session(db, w.account) for _ in range(2)]
    stranger = _World(db, 7_000_002)
    assert _sessions(db, w.account) == 3
    with w.browser() as client:
        out = w.post(client, "/account/sessions/revoke-all")
    assert out.status_code == 303 and out.headers["location"] == "/signin"
    assert _sessions(db, w.account) == 0
    for token in others:
        with w.browser(token) as client:
            assert client.get("/account").status_code == 303  # every other session ended
    assert _sessions(db, stranger.account) == 1  # another account's session is untouched


def test_the_suspension_hook_ends_every_session_of_the_account(db: Database) -> None:
    w = _World(db)
    new_session(db, w.account)
    stranger = _World(db, 7_000_002)

    async def body() -> int:
        async with await connect(api_dsn(db)) as conn:
            return await end_account_sessions(conn, w.account)

    assert asyncio.run(body()) == 2
    assert (_sessions(db, w.account), _sessions(db, stranger.account)) == (0, 1)


def test_purge_sessions_deletes_expired_and_idle_rows_as_the_worker(db: Database) -> None:
    w = _World(db)
    idle = new_session(db, w.account)
    expired = new_session(db, w.account)
    owner(db, "UPDATE console_sessions SET last_seen_at = now() - interval '30 minutes' WHERE session_hash = %s",
          [session_hash(idle)])  # fmt: skip
    owner(db, "UPDATE console_sessions SET expires_at = now() WHERE session_hash = %s", [session_hash(expired)])
    kind = REGISTRY.get("purge_sessions")
    assert kind is not None and kind.slot == "maintenance" and kind.handler is purge_sessions
    assert kind.schedule is not None and kind.schedule.every == timedelta(minutes=15)
    assert "console_sessions" in PURGE_SESSIONS_SQL

    async def body() -> None:
        async with job(make_conninfo(db.dsn, user="es_worker"), "purge_sessions", "purge_sessions:test") as ctx:
            await purge_sessions(ctx)
            assert ctx.finished

    asyncio.run(body())
    assert [bytes(r[0]) for r in owner(db, "SELECT session_hash FROM console_sessions")] == [session_hash(w.token)]
    assert owner(db, "SELECT state::text FROM jobs WHERE kind = 'purge_sessions'") == [("succeeded",)]


def test_a_sign_up_lands_on_the_account_page(db: Database) -> None:
    clock = FakeClock(db_now(db))
    fake = FakeGitHub()
    app = console_app(db, fake, clock)
    open_signup(db)
    with browser(app) as client:
        done = accept(client, sign_in(client, fake))
        assert (done.status_code, done.headers["location"]) == (303, "/account")
        page = client.get("/account")
    assert page.status_code == 200 and "fixture-person" in page.text and "No keys yet." in page.text


# ---- REQ-C6-07: CSRF on every console POST --------------------------------------------------------------------------


def _post_paths(db: Database, w: _World) -> list[str]:
    asyncio.run(_mint(db, w.account))
    [key] = _key_ids(db, w.account)
    return [p.format(key=_kid(key)) for p in POSTS]


async def _mint(db: Database, account: UUID, n: int = 1) -> list[str]:
    from es.shell.keys import mint_key
    from tests.support.shell import IP_KEY

    async with await connect(api_dsn(db)) as conn:
        return [(await mint_key(conn, account_id=account, name=f"m{i}", ip_key=IP_KEY)).key for i in range(n)]


def _state(db: Database, w: _World) -> tuple[Any, ...]:
    """Everything a console POST could change."""
    return (
        owner(db, "SELECT key_id, status::text FROM api_keys ORDER BY key_id"),
        owner(db, "SELECT session_hash FROM console_sessions ORDER BY session_hash"),
        owner(db, "SELECT account_id FROM accounts ORDER BY account_id"),
        owner(db, "SELECT count(*) FROM banned_identities"),
    )


@pytest.mark.parametrize(
    ("case", "headers", "token"),
    [
        ("cross-site", {"Sec-Fetch-Site": "cross-site"}, None),
        ("same-site", {"Sec-Fetch-Site": "same-site"}, None),
        ("foreign origin", {"Origin": "https://evil.example"}, None),
        ("foreign referer", {"Referer": "https://evil.example/account"}, None),
        ("origin prefix", {"Referer": BRAND.public_origin + ".evil.example/"}, None),
        ("header-less", {}, None),
        ("wrong token", SAME_ORIGIN, "A" * 32),
        ("no token", SAME_ORIGIN, ""),
    ],
)
def test_every_console_post_refuses_a_cross_site_foreign_header_less_or_wrong_token_request(
    db: Database, case: str, headers: dict[str, str], token: str | None
) -> None:
    w = _World(db)
    paths = _post_paths(db, w)
    before = _state(db, w)
    with w.browser() as client:
        for path in paths:
            data = {"csrf": w.csrf if token is None else token, "name": "x", "login": w.login}
            if token == "":
                data.pop("csrf")
            refused = client.post(path, data=data, headers=headers)
            assert refused.status_code == 403, (case, path, refused.status_code)
            assert refused.headers["content-type"].startswith("text/html") and "Nothing was changed" in refused.text
    assert _state(db, w) == before, case


def test_a_same_origin_form_succeeds_by_fetch_metadata_origin_or_referer(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        assert w.create(client, "a").status_code == 201
        form = {"csrf": w.csrf, "name": "b", "scope": "read:documents"}
        assert client.post("/account/keys", data=form, headers=ORIGIN).status_code == 201
        referer = {"Referer": BRAND.public_origin + "/account/keys"}
        assert client.post("/account/keys", data=form | {"name": "c"}, headers=referer).status_code == 201
        csrf = csrf_of(client.get("/account/keys").text)
        assert csrf == w.csrf  # the page's hidden field is the token bound to this session
    assert len(_key_ids(db, w.account, "active")) == 3


# ---- REQ-C6-08: no script, every header, no-store -------------------------------------------------------------------

_HEADERS = {
    "content-security-policy": "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'",
    "referrer-policy": "same-origin",
    "x-content-type-options": "nosniff",
    "cross-origin-opener-policy": "same-origin",
}
_NO_STORE = ("/account", "/signin", "/signup/", "/auth/", "/keys/")


def test_a_crawl_of_every_console_route_finds_no_script_and_every_header(db: Database) -> None:
    """Every console route, signed out and signed in, the forms' answers and the error pages: HTML carries the four
    headers and no ``<script``; ``/account*``, ``/signin``, ``/signup/*``, ``/auth/*`` and ``/keys/*`` are
    ``no-store``."""
    from es.console.routes import console_routes

    w = _World(db)
    open_signup(db)
    owner(db, "UPDATE accounts SET tos_version = %s WHERE account_id = %s", [TERMS["required"], w.account])
    fake = FakeGitHub()
    w.app = console_app(db, fake, w.clock)
    public = (
        "/",
        "/docs",
        "/docs/quickstart",
        "/coverage",
        "/changelog",
        "/changelog.atom",  # M4b.3
        "/legal",
        "/legal/transparency",
        "/legal/terms",
        "/legal/privacy/2026-12-30",  # Q-112: the version on disk that is listed and served
        "/legal/nope",
    )  # M4b.4
    responses: list[tuple[str, Any]] = []
    with browser(w.app) as anonymous:
        for path in ("/signin", "/static/console.css", "/auth/github/start", *GETS, "/account/keys/x/rotate",
                     *public):  # fmt: skip
            responses.append((path, anonymous.get(path)))
        form = sign_in(anonymous, fake)
        responses += [("/auth/github/callback", form), ("/signup/accept", accept(anonymous, form))]
        responses.append(("/keys/report-leak", anonymous.get("/keys/report-leak")))
    with w.browser() as client:
        for path in (*GETS, "/account/terms"):
            responses.append((path, client.get(path)))
        created = w.create(client, "crawl")
        [key] = _key_ids(db, w.account)
        responses += [
            ("/account/keys", created),
            ("/account/keys", w.create(client, "")),  # a refused form re-renders the page
            (f"/account/keys/{_kid(key)}/rotate", w.post(client, f"/account/keys/{_kid(key)}/rotate")),
            ("/account/keys/key_x/revoke", w.post(client, "/account/keys/key_x/revoke")),
            ("/account/delete", w.post(client, "/account/delete", {"login": "someone-else"})),
            ("/account/keys", client.post("/account/keys", data={}, headers={"Sec-Fetch-Site": "cross-site"})),
            ("/account", client.put("/account")),
        ]
    templated = {"/legal/{doc}": "/legal/terms", "/legal/{doc}/{version}": "/legal/privacy/2026-12-30"}  # M4b.4; Q-112
    crawled = {templated.get(route.path, route.path) for route in console_routes()}
    posted_only = {"/account/keys/{key_id}/rotate", "/account/keys/{key_id}/revoke", "/account/sessions/revoke-all",
                   "/signout", "/docs/{page}"}  # fmt: skip
    assert crawled <= {p for p, _ in responses} | posted_only
    html = 0
    for path, response in responses:
        if response.headers.get("content-type", "").startswith("text/html"):
            html += 1
            assert "<script" not in response.text.lower(), path
            for name, value in _HEADERS.items():
                assert response.headers.get(name) == value, (path, name, response.status_code)
        if path.startswith(_NO_STORE) or path == "/signin":
            assert response.headers.get("cache-control") == "no-store", (path, response.status_code)
    # the sign-in page, the sign-up form, the five signed-in pages, the forms' answers, the errors, and (M4b.3) /,
    # /docs, a docs page, /coverage and /changelog; (M4b.4) the report-leak form and five legal pages, a 404 included
    assert html == 25


# ---- REQ-C6-11, REQ-A3-23: the key lifecycle ------------------------------------------------------------------------


def test_a_created_key_is_revealed_once_in_its_post_response_and_works(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        created = w.create(client, "laptop", scope=["read:documents", "read:usage"], expiry="30")
        assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
        secret = _secret(created)
        assert "location" not in created.headers  # no redirect: the secret is never in a URL
        assert client.get(DOC_URL, headers=bearer(secret)).status_code == 200
        later = [client.get(p) for p in GETS]
    for page in later:  # the secret cannot be fetched again
        assert page.status_code == 200 and secret not in page.text
    assert tables_holding(db, secret) == set()
    [(stored, scopes, expires)] = owner(
        db, "SELECT secret_sha256, scopes, expires_at - created_at FROM api_keys WHERE account_id = %s", [w.account]
    )
    assert bytes(stored) == secret_sha256(secret) and scopes == ["read:documents", "read:usage"]
    assert expires == timedelta(days=30)


def test_create_refuses_a_bad_name_scope_or_expiry_and_writes_nothing(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        for name, fields in (("", {}), ("x" * 41, {}), ("ok", {"scope": "write:everything"}), ("ok", {"scope": []}),
                             ("ok", {"expiry": "7"}), ("ok", {"expiry": "abc"})):  # fmt: skip
            refused = w.create(client, name, **fields)
            assert refused.status_code == 400 and 'class="problem"' in refused.text, (name, fields)
    assert _key_ids(db, w.account) == []


def test_a_fourth_active_key_is_refused(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        for n in range(3):
            assert w.create(client, f"k{n}").status_code == 201
        fourth = w.create(client, "k3")
    assert fourth.status_code == 400 and "keys_active" in fourth.text
    assert len(_key_ids(db, w.account)) == 3


def test_an_eleventh_mint_within_24_hours_is_refused(db: Database) -> None:
    """``key_mint``: 5 at once, then one each T = 17,280 s (the bucket's ``tat`` moved back by T stands for T passing),
    so the 10th mint comes 24 h after the first and an 11th at that moment is refused. Creations and rotations both
    count."""
    w = _World(db)
    statuses: list[int] = []
    with w.browser() as client:
        statuses.append(w.create(client, "chain").status_code)
        for n in range(10):
            if 4 <= n <= 8:  # mints 6 to 10, at T, 2T, … 5T = 24 h; the 11th comes at 24 h too
                owner(db, "UPDATE rate_limits SET tat = tat - interval '17280 seconds' WHERE limit_class = 2")
            [live] = _key_ids(db, w.account, "active")
            statuses.append(w.post(client, f"/account/keys/{_kid(live)}/rotate").status_code)
        refused = w.post(client, f"/account/keys/{_kid(_key_ids(db, w.account, 'active')[0])}/rotate")
        created = w.create(client, "another")
    assert statuses == [201] + [200] * 4 + [200] * 5 + [429]  # the 11th: refused
    assert (refused.status_code, created.status_code) == (429, 429)
    assert int(refused.headers["retry-after"]) > 0 and "key_mint" in refused.text
    assert len(_key_ids(db, w.account)) == 10  # 10 mints: the first key and 9 successors


def test_a_refused_rotation_mid_charge_count_is_honest(db: Database) -> None:
    """The 6th mint at once is refused before any row is written, and its charge is not kept."""
    w = _World(db)
    with w.browser() as client:
        assert [w.create(client, f"k{n}").status_code for n in range(3)] == [201] * 3
        rotations = []
        for _ in range(3):
            live = _key_ids(db, w.account, "active")[0]
            rotations.append(w.post(client, f"/account/keys/{_kid(live)}/rotate").status_code)
    assert rotations == [200, 200, 429]
    assert len(_key_ids(db, w.account)) == 5
    [(rotating,)] = owner(db, "SELECT count(*) FROM api_keys WHERE status = 'rotating'")
    assert rotating == 2


def test_after_a_rotation_both_keys_work_at_day_6_and_the_old_one_fails_at_day_8(db: Database) -> None:
    w = _World(db)
    start = w.clock.now()
    with w.browser() as client:
        old = _secret(w.create(client, "server", expiry="90"))
        [old_id] = _key_ids(db, w.account)
        rotated = w.post(client, f"/account/keys/{_kid(old_id)}/rotate")
        assert rotated.status_code == 200 and rotated.headers["cache-control"] == "no-store"
        new = _secret(rotated)
        w.clock.travel_to(start + timedelta(days=6))
        assert client.get(DOC_URL, headers=bearer(old)).status_code == 200
        assert client.get(DOC_URL, headers=bearer(new)).status_code == 200
        w.clock.travel_to(start + timedelta(days=8))
        assert client.get(DOC_URL, headers=bearer(old)).status_code == 401
        assert client.get(DOC_URL, headers=bearer(new)).status_code == 200
    rows = owner(db, "SELECT k.status::text, k.grace_until - now(), k.replaced_by = s.key_id, s.name, s.scopes, "
                     "s.expires_at = k.expires_at FROM api_keys k JOIN api_keys s ON s.secret_sha256 = %s "
                     "WHERE k.key_id = %s", [secret_sha256(new), old_id])  # fmt: skip
    [(status, grace, linked, name, scopes, same_expiry)] = rows
    assert (status, linked, name, same_expiry) == ("rotating", True, "server", True)
    assert timedelta(days=7) - timedelta(minutes=1) < grace <= timedelta(days=7)
    assert len(scopes) == 6


def test_only_an_active_unexpired_key_rotates(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        w.create(client, "a")
        [key] = _key_ids(db, w.account)
        assert w.post(client, f"/account/keys/{_kid(key)}/rotate").status_code == 200
        again = w.post(client, f"/account/keys/{_kid(key)}/rotate")  # now rotating
        assert again.status_code == 400 and "active, unexpired" in again.text
        [successor] = _key_ids(db, w.account, "active")
        owner(db, "UPDATE api_keys SET expires_at = now() - interval '1 second' WHERE key_id = %s", [successor])
        expired = w.post(client, f"/account/keys/{_kid(successor)}/rotate")
    assert expired.status_code == 400
    assert len(_key_ids(db, w.account)) == 2


def test_a_revoked_key_fails_on_its_next_call_without_a_restart(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        secret = _secret(w.create(client, "phone"))
        assert client.get(DOC_URL, headers=bearer(secret)).status_code == 200
        [key] = _key_ids(db, w.account)
        revoked = w.post(client, f"/account/keys/{_kid(key)}/revoke")
        assert (revoked.status_code, revoked.headers["location"]) == (303, "/account/keys")
        assert client.get(DOC_URL, headers=bearer(secret)).status_code == 401  # the same process: no cache
        page = client.get("/account/keys")
    assert "revoked" in page.text and f"/account/keys/{_kid(key)}/revoke" not in page.text
    [(reason,)] = owner(db, "SELECT revoked_reason FROM api_keys WHERE key_id = %s", [key])
    assert reason == "user"
    [(actor, new)] = owner(db, "SELECT actor, new_value FROM audit_log WHERE action = 'key_revoke'")
    assert actor == "user:console" and new["reason"] == "user" and new["display_prefix"] == secret[:12]


def test_a_key_of_another_account_cannot_be_rotated_or_revoked(db: Database) -> None:
    w = _World(db)
    stranger = _World(db, 7_000_002)
    asyncio.run(_mint(db, stranger.account))
    [theirs] = _key_ids(db, stranger.account)
    with w.browser() as client:
        for action in ("rotate", "revoke"):
            refused = w.post(client, f"/account/keys/{_kid(theirs)}/{action}")
            assert refused.status_code in (400, 404), action
        assert w.post(client, "/account/keys/not-an-id/revoke").status_code == 404
    assert owner(db, "SELECT status::text FROM api_keys WHERE key_id = %s", [theirs]) == [("active",)]
    assert len(_key_ids(db, stranger.account)) == 1


class _FailingRecords:
    """A safety-record function whose upload fails (§3.11.1): the change it sits in must roll back."""

    def __init__(self) -> None:
        self.ops: list[str] = []

    async def save(self, conn: Any, *, op: str, table_name: str, pk: str, image: Mapping[str, Any], **_: Any) -> bool:
        self.ops.append(op)
        raise RuntimeError("upload failed")


class _Records:
    def __init__(self) -> None:
        self.saved: list[tuple[str, str, str, dict[str, Any]]] = []

    async def save(self, conn: Any, *, op: str, table_name: str, pk: str, image: Mapping[str, Any], **_: Any) -> bool:
        self.saved.append((op, table_name, pk, dict(image)))
        return True


def test_a_revocation_whose_safety_record_fails_changes_nothing(db: Database) -> None:
    failing = _FailingRecords()
    w = _World(db, safety=failing)
    asyncio.run(_mint(db, w.account))
    [key] = _key_ids(db, w.account)
    with w.browser() as client:
        refused = w.post(client, f"/account/keys/{_kid(key)}/revoke")
    assert refused.status_code == 503 and refused.headers["content-type"].startswith("text/html")
    assert "The key was not revoked" in refused.text and "The key still works" in refused.text  # §8.3: says so
    assert failing.ops == ["revoke_key"]
    assert owner(db, "SELECT status::text FROM api_keys WHERE key_id = %s", [key]) == [("active",)]
    assert owner(db, "SELECT count(*) FROM audit_log WHERE action = 'key_revoke'") == [(0,)]


def test_a_revocation_saves_its_safety_record_in_the_change(db: Database) -> None:
    records = _Records()
    w = _World(db, safety=records)
    asyncio.run(_mint(db, w.account))
    [key] = _key_ids(db, w.account)
    with w.browser() as client:
        assert w.post(client, f"/account/keys/{_kid(key)}/revoke").status_code == 303
    [(op, table, pk, image)] = records.saved
    assert (op, table, pk) == ("revoke_key", "api_keys", _kid(key))
    assert image["key_id"] == _kid(key) and image["reason"] == "user" and image["at"]


# ---- banners and the suspended console (§8.8, §8.12) ----------------------------------------------------------------


def _monitor(db: Database, account: UUID, name: str, *, status: str = "active", reason: str | None = None) -> UUID:
    [(monitor,)] = owner(
        db,
        "INSERT INTO monitors (monitor_id, account_id, watch_from, channel, name, q, query_tsq, status, status_reason) "
        "VALUES (uuidv7(), %s, 0, 'poll', %s, 'harbor', to_tsquery('english', 'harbor'), %s, %s) RETURNING monitor_id",
        [account, name, status, reason],
    )
    return monitor  # type: ignore[no-any-return]


class _Suspended:
    async def state(self, feature: str) -> Suspension:
        return Suspension("suspended", datetime(2027, 1, 1, tzinfo=UTC)) if feature == "ask" else Suspension(
            "available", None)  # fmt: skip


def test_banners_are_derived_at_render(db: Database) -> None:
    w = _World(db)
    keys = asyncio.run(_mint(db, w.account, 3))
    leaked, rotating, expiring = _key_ids(db, w.account)
    owner(db, "UPDATE api_keys SET status = 'revoked', revoked_reason = 'leak_url', revoked_at = now() - "
              "interval '29 days' WHERE key_id = %s", [leaked])  # fmt: skip
    owner(db, "UPDATE api_keys SET status = 'rotating', grace_until = now() + interval '3 days', replaced_by = %s "
              "WHERE key_id = %s", [expiring, rotating])  # fmt: skip
    owner(db, "UPDATE api_keys SET expires_at = now() + interval '6 days' WHERE key_id = %s", [expiring])
    _monitor(db, w.account, "harbor watch", status="suspended", reason="webhook_failing")
    owner(db, "INSERT INTO policy_config (key, value, changed_by) VALUES ('console_banner', %s, 'test')",
          [json.dumps({"message": "Maintenance tonight at 22:00 UTC."})])  # fmt: skip
    w.app.state.es.services = type("S", (), {"llm_suspension": _Suspended()})()
    with w.browser() as client:
        page = client.get("/account").text
    for text in (f"Key {keys[0][:12]} was revoked", "found in a request URL", f"Key {keys[1][:12]} was rotated",
                 f"Move your clients to {keys[2][:12]}", f"Key {keys[2][:12]} expires at", "harbor watch",
                 "its webhook kept failing", "Ask are paused", "Maintenance tonight at 22:00 UTC."):  # fmt: skip
        assert text in page, text
    assert "Summaries are paused" not in page and "This account was suspended" not in page
    for secret in keys:
        assert secret not in page  # banners name keys by display prefix only
    owner(db, "UPDATE api_keys SET revoked_at = now() - interval '31 days' WHERE key_id = %s", [leaked])
    owner(db, "UPDATE policy_config SET value = 'null' WHERE key = 'console_banner'")
    with w.browser() as client:
        later = client.get("/account").text
    assert f"Key {keys[0][:12]} was revoked" not in later and "Maintenance tonight" not in later


def test_a_suspended_account_reads_but_cannot_change_keys_and_can_export_sign_out_and_delete(db: Database) -> None:
    w = _World(db)
    asyncio.run(_mint(db, w.account))
    [key] = _key_ids(db, w.account)
    owner(db, "UPDATE accounts SET status = 'suspended', suspended_at = now(), suspended_reason = 'abuse report 7' "
              "WHERE account_id = %s", [w.account])  # fmt: skip
    with w.browser() as client:
        pages = {p: client.get(p) for p in GETS}
        refused = [w.create(client, "x"), w.post(client, f"/account/keys/{_kid(key)}/rotate"),
                   w.post(client, f"/account/keys/{_kid(key)}/revoke")]  # fmt: skip
        exported = pages["/account/export"]
    assert all(r.status_code == 200 for r in pages.values())
    account_page = pages["/account"].text
    assert "This account was suspended" in account_page and "abuse report 7" in account_page
    assert '<form method="post" action="/account/keys">' not in pages["/account/keys"].text
    assert all(r.status_code == 403 and "read-only" in r.text for r in refused)
    assert owner(db, "SELECT status::text FROM api_keys WHERE key_id = %s", [key]) == [("active",)]
    assert exported.json()["account"]["status"] == "suspended"
    with w.browser() as client:
        assert w.post(client, "/signout").status_code == 303


# ---- REQ-B2-29, REQ-C6-24: deletion ---------------------------------------------------------------------------------


def _populate(db: Database, account: UUID) -> list[str]:
    """Rows in every store that holds the account, as a month of use leaves them."""
    seed_fixture_document(db.dsn)  # the monitor's one match
    secrets = asyncio.run(_mint(db, account, 3))
    first, second, third = _key_ids(db, account)
    owner(db, "UPDATE api_keys SET status = 'rotating', grace_until = now() + interval '7 days', replaced_by = %s "
              "WHERE key_id = %s", [third, second])  # fmt: skip
    owner(db, "UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = 'user' WHERE key_id = %s",
          [first])  # fmt: skip
    monitor = _monitor(db, account, "watch")
    params = {"a": account, "k": third, "m": monitor}
    for sql in (
        "INSERT INTO monitor_matches (match_seq, match_id, monitor_id, document_id, match_basis) "
        "SELECT 1, uuidv7(), %(m)s, document_id, 'lexical' FROM documents LIMIT 1",
        "INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq) "
        "VALUES (uuidv7(), %(m)s, 1, 1)",
        "INSERT INTO idempotency_records (account_id, scope_hash, fingerprint, expires_at) "
        "VALUES (%(a)s, '\\x01', '\\x02', now() + interval '1 hour')",
        "INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, api_version, "
        "endpoint_class, endpoint_id, status, surface, quota) VALUES "
        "(now(), uuidv7(), %(a)s, %(k)s, 2, 5, '2026-12-01', 'live_read', 2, 200, 'rest', 'read_daily'), "
        "(now() - interval '1 day', uuidv7(), %(a)s, %(k)s, 2, 5, '2026-12-01', 'live_read', 2, 200, 'rest', "
        "'read_daily')",
        "INSERT INTO usage_daily (day, account_id, key_id, calls, units, endpoint_class) "
        "VALUES ((now() AT TIME ZONE 'UTC')::date - 2, %(a)s, %(k)s, 3, 6, 'live_read')",
        "INSERT INTO quota_counters (window_start, account_id, used, quota) "
        "VALUES (date_trunc('day', now(), 'UTC'), %(a)s, 2, 'read_daily')",
        "INSERT INTO search_sets (expires_at, watermark, set_id, account_id, kind, retrieval, params_hash, "
        "document_ids, scores) VALUES (now() + interval '30 minutes', 0, uuidv7(), %(a)s, 'search', 'hybrid', "
        "'\\x03', '{}', '{}')",
        "INSERT INTO inflight_leases (expires_at, subject, holder_turn_id, kind) "
        "VALUES (now() + interval '1 minute', %(a)s, uuidv7(), 'ask')",
        "INSERT INTO spend_calls (reserved_micro_usd, call_id, account_id, key_id, provider, feature, budgets, model) "
        "VALUES (10, uuidv7(), %(a)s, %(k)s, 'anthropic', 'ask', '{llm_day}', 'fixture-model')",
    ):
        owner(db, sql, params)
    return secrets


def _holding(db: Database, account: UUID) -> set[str]:
    return tables_holding(db, str(account))


@pytest.mark.parametrize("suspended", [False, True])
def test_deletion_leaves_the_id_only_in_usage_events_and_audit_log(db: Database, suspended: bool) -> None:
    records = _Records()
    w = _World(db, safety=records)
    stranger = _World(db, 7_000_002)
    asyncio.run(_mint(db, stranger.account))
    secrets = _populate(db, w.account)
    if suspended:
        owner(db, "UPDATE accounts SET status = 'suspended', suspended_at = now(), suspended_reason = 'r' "
                  "WHERE account_id = %s", [w.account])  # fmt: skip
    assert owner(db, "SELECT count(*) FROM monitor_matches") == [(1,)]
    assert {"accounts", "api_keys", "console_sessions", "monitors", "idempotency_records",
            "usage_events", "usage_daily", "quota_counters", "search_sets", "inflight_leases",
            "spend_calls"} <= _holding(db, w.account)  # fmt: skip
    with w.browser() as client:
        form = client.get("/account/delete")
        assert form.status_code == 200 and w.login in form.text
        done = w.post(client, "/account/delete", {"login": w.login.upper()})  # GitHub logins ignore case
        assert done.status_code == 200 and "Account deleted" in done.text
        assert any(c.startswith(f"{SESSION_COOKIE}=;") for c in _cookies(done))
        for secret in secrets:
            assert client.get(DOC_URL, headers=bearer(secret)).status_code == 401
        assert client.get("/account").status_code == 303  # the session went with the account
    assert _holding(db, w.account) == {"usage_events", "audit_log"}
    assert owner(db, "SELECT count(*) FROM spend_calls WHERE account_id IS NULL AND key_id IS NULL") == [(1,)]
    # held by monitor id: they went with the monitor (step 3, "monitors with their matches")
    assert owner(db, "SELECT count(*) FROM webhook_deliveries") == [(0,)]
    assert owner(db, "SELECT count(*) FROM monitor_matches") == [(0,)]
    revocations = owner(db, "SELECT new_value->>'reason', new_value->>'account' FROM audit_log "
                            "WHERE action = 'key_revoke' ORDER BY audit_id")  # fmt: skip
    assert revocations == [("account_deleted", format_id(IdPrefix.ACCOUNT, w.account))] * 2  # the two live keys
    [(reason, expires, midnight)] = owner(
        db, "SELECT reason, expires_at, date_trunc('day', now(), 'UTC') + interval '24 hours' FROM banned_identities"
    )
    assert (reason, expires) == ("deletion_cooldown", midnight)  # only the cooldown: never a 12-month ban
    assert [r[0] for r in records.saved] == ["revoke_key", "revoke_key", "delete_account", "ban"]
    assert records.saved[2][3] == {"account_id": format_id(IdPrefix.ACCOUNT, w.account)}
    assert _sessions(db, stranger.account) == 1 and len(_key_ids(db, stranger.account, "active")) == 1


def test_deletion_needs_the_login_retyped_and_changes_nothing_otherwise(db: Database) -> None:
    w = _World(db)
    _populate(db, w.account)
    before = _holding(db, w.account)
    with w.browser() as client:
        for typed in ("", "someone-else", w.login + "x"):
            refused = w.post(client, "/account/delete", {"login": typed})
            assert refused.status_code == 400 and "Type your GitHub login" in refused.text, typed
    assert _holding(db, w.account) == before
    assert owner(db, "SELECT count(*) FROM banned_identities") == [(0,)]


def test_a_deletion_whose_safety_record_fails_changes_nothing(db: Database) -> None:
    failing = _FailingRecords()
    w = _World(db, safety=failing)
    _populate(db, w.account)
    before = _holding(db, w.account)
    with w.browser() as client:
        refused = w.post(client, "/account/delete", {"login": w.login})
    assert refused.status_code == 503 and "The account was not deleted" in refused.text
    assert failing.ops == ["revoke_key"]  # the first record failed: the whole deletion rolled back
    assert _holding(db, w.account) == before
    assert owner(db, "SELECT count(*) FROM api_keys WHERE status IN ('active', 'rotating')") == [(2,)]
    assert owner(db, "SELECT count(*) FROM banned_identities") == [(0,)]


def test_after_deletion_the_remaining_rows_age_out(db: Database) -> None:
    """The TTL check of the in-database rows (REQ-B2-29): usage events at 35 days (``retention``), the safety records'
    rows 13 days after their upload (``retention``; D-M4b.2-4, M4c.5a: the console's default is the real function, and
    the bucket's lifecycle deletes the objects at 13 days, inside §8.11's 14), the cooldown ban at the next 00:00 UTC
    (``purge_limits``) and the audit rows at 3 years (``retention_monthly``), each by its own job on the database
    clock, the rows' times moved back to stand for the time passing."""
    w = _World(db)
    _populate(db, w.account)
    with w.browser() as client:
        assert w.post(client, "/account/delete", {"login": w.login}).status_code == 200
    assert _holding(db, w.account) == {"usage_events", "audit_log", "ops_journal"}
    rows = owner(db, "SELECT op, mirrored_at IS NOT NULL, row_image IS NULL FROM ops_journal ORDER BY seq")
    assert rows == [("revoke_key", True, True)] * 2 + [("delete_account", True, True), ("ban", True, True)]
    owner(db, "UPDATE ops_journal SET mirrored_at = mirrored_at - interval '13 days'")
    worker = make_conninfo(db.dsn, user="es_worker")
    owner(db, "UPDATE usage_events SET called_at = called_at - interval '35 days'")
    owner(db, "UPDATE banned_identities SET expires_at = now(), banned_at = now() - interval '1 day'")
    owner(db, "ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only")
    owner(db, "UPDATE audit_log SET at = at - interval '3 years 1 day'")
    owner(db, "ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only")

    async def body() -> None:
        async with job(worker, "retention", "retention:ttl") as ctx:
            await make_retention_handler()(ctx)
        async with job(worker, "purge_limits", "purge_limits:ttl") as ctx:
            await purge_limits(ctx)
        async with job(worker, "retention_monthly", "retention_monthly:ttl") as ctx:
            await retention_monthly(ctx)

    asyncio.run(body())
    assert _holding(db, w.account) == set()
    assert owner(db, "SELECT count(*) FROM banned_identities") == [(0,)]


def test_the_nightly_fold_skips_a_deleted_account(db: Database) -> None:
    """§8.11: "the roll-up … skip it". Yesterday's events of a deleted account are not folded into ``usage_daily``
    again; a live account's are."""
    w = _World(db)
    stranger = _World(db, 7_000_002)
    for world in (w, stranger):
        _populate(db, world.account)
    with w.browser() as client:
        assert w.post(client, "/account/delete", {"login": w.login}).status_code == 200

    async def body() -> None:
        async with job(make_conninfo(db.dsn, user="es_worker"), "retention", "retention:fold") as ctx:
            await make_retention_handler()(ctx)

    asyncio.run(body())
    assert "usage_daily" not in _holding(db, w.account)
    yesterday = "(now() AT TIME ZONE 'UTC')::date - 1"
    folded = owner(db, f"SELECT count(*) FROM usage_daily WHERE account_id = %s AND day = {yesterday}",  # noqa: S608
                   [stranger.account])  # fmt: skip
    assert folded == [(1,)]


def test_an_upsert_after_an_earlier_abuse_ban_keeps_the_abuse_ban(db: Database) -> None:
    """Deletion writes the cooldown through M4b.1's upsert, which never lowers an abuse ban (an identity banned for
    abuse that still has an account cannot have its ban shortened by deleting it)."""
    w = _World(db, 7_000_003)
    github_hash = identity_hash(IDENTITY_KEY, 7_000_003)

    async def ban() -> None:
        async with await connect(api_dsn(db)) as conn:
            await upsert_ban(conn, github_hash, BanReason.ABUSE)

    asyncio.run(ban())
    with w.browser() as client:
        assert w.post(client, "/account/delete", {"login": w.login}).status_code == 200
    [(reason, months)] = owner(db, "SELECT reason, expires_at > now() + interval '11 months' FROM banned_identities")
    assert (reason, months) == ("abuse", True)


# ---- REQ-C6-24: export ----------------------------------------------------------------------------------------------


def test_the_export_has_every_listed_field(db: Database) -> None:
    w = _World(db)
    _populate(db, w.account)
    for months, calls in ((14, 1), (12, 7)):  # 13 months: the one at 12 is exported, the one at 14 is not
        owner(db, "INSERT INTO usage_daily (day, account_id, key_id, calls, units, endpoint_class) VALUES "
                  "((now() AT TIME ZONE 'UTC')::date - make_interval(months => %s), %s, uuidv7(), %s, 1, 'live_read')",
              [months, w.account, calls])  # fmt: skip
    with w.browser() as client:
        exported = client.get("/account/export")
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("application/json")
    assert exported.headers["content-disposition"].startswith('attachment; filename="account-export-')
    assert exported.headers["cache-control"] == "no-store"
    data = exported.json()
    columns = export_columns()
    assert set(data["account"]) == set(columns["accounts"])
    assert data["account"]["account_id"] == format_id(IdPrefix.ACCOUNT, w.account)
    assert data["account"]["github_login"] == w.login
    assert [set(k) for k in data["api_keys"]] == [set(columns["api_keys"])] * 3
    assert "secret_sha256" not in columns["api_keys"]  # key metadata without hashes
    [monitor] = data["monitors"]
    assert set(monitor) == set(columns["monitors"]) and monitor["q"] == "harbor"  # I-9: the export carries q
    assert {"query_tsq", "query_embedding"}.isdisjoint(monitor)
    assert [set(r) for r in data["usage_daily"]] == [set(columns["usage_daily"])] * 2
    assert sorted(r["calls"] for r in data["usage_daily"]) == [3, 7]  # the 14-month row is out
    for key in data["api_keys"]:
        assert key["key_id"].startswith("key_") and key["display_prefix"].startswith("esk_")
    text = exported.text
    for (stored,) in owner(db, "SELECT secret_sha256 FROM api_keys"):
        assert bytes(stored).hex() not in text


# ---- /account/usage (§8.7) ------------------------------------------------------------------------------------------


def _far_east(db: Database) -> None:
    """Sessions of this database run at UTC+14, so a day computed in the session's zone and not in UTC is a day off
    for most of the UTC day (the console's days are UTC days, §8.7)."""
    owner(db, f"ALTER DATABASE \"{db.name}\" SET timezone = 'Pacific/Kiritimati'")


def test_the_usage_page_shows_30_days_per_key_and_class_and_each_keys_last_use(db: Database) -> None:
    _far_east(db)
    w = _World(db)
    _populate(db, w.account)
    [live] = _key_ids(db, w.account, "active")
    owner(db, "UPDATE api_keys SET last_used_at = date_trunc('day', now(), 'UTC') + interval '1 hour 2 minutes' "
              "WHERE key_id = %s", [live])  # fmt: skip
    for days, cls in ((31, "synthesis"), (29, "list_page")):
        owner(db, "INSERT INTO usage_daily (day, account_id, key_id, calls, units, endpoint_class) VALUES "
                  "((now() AT TIME ZONE 'UTC')::date - %s, %s, uuidv7(), 9, 9, %s)",
              [days, w.account, cls])  # fmt: skip
    [(today,)] = owner(db, "SELECT (now() AT TIME ZONE 'UTC')::date")
    with w.browser() as client:
        page = client.get("/account/usage")
    assert page.status_code == 200
    rows = page.text.split("<h2>The last 30 days</h2>", 1)[1]
    assert rows.count("<tr><td>") == 4  # day -29, day -2 (folded), day -1 and today (events not folded yet)
    assert "list_page" in rows and "synthesis" not in rows  # 29 days ago is in, 31 is out
    assert (
        f"<tr><td>{today.isoformat()}</td>" in rows and f"<td>{(today - timedelta(days=29)).isoformat()}</td>" in rows
    )
    assert f"{today.isoformat()} 01:02 UTC" in page.text  # the key's last use, in UTC
    assert "harbor" not in page.text  # no query text
    assert "<td>read_daily</td><td>" in page.text and "monitors_active" in page.text


def test_the_keys_page_shows_each_keys_calls_a_day_and_last_use(db: Database) -> None:
    """§8.3 "Grace": the keys page shows each key's last use and calls a day (7 UTC days, newest first), so a person
    sees which clients still use the old key."""
    _far_east(db)
    w = _World(db)
    _populate(db, w.account)  # the live key: 1 call today and 1 yesterday (events), 3 two days ago (folded)
    [live] = _key_ids(db, w.account, "active")
    owner(db, "UPDATE api_keys SET last_used_at = date_trunc('day', now(), 'UTC') + interval '3 minutes' "
              "WHERE key_id = %s", [live])  # fmt: skip
    [(today,)] = owner(db, "SELECT (now() AT TIME ZONE 'UTC')::date")
    with w.browser() as client:
        page = client.get("/account/keys").text
    [prefix] = [r[0] for r in owner(db, "SELECT display_prefix FROM api_keys WHERE key_id = %s", [live])]
    row = page.split(f"<code>{prefix}</code>", 1)[1].split("</tr>", 1)[0]
    assert "1 · 1 · 3 · 0 · 0 · 0 · 0" in row, row
    assert f"{today.isoformat()} 00:03 UTC" in row


def test_a_revoked_key_that_was_rotating_is_not_shown_as_working(db: Database) -> None:
    w = _World(db)
    with w.browser() as client:
        w.create(client, "a")
        [key] = _key_ids(db, w.account)
        assert w.post(client, f"/account/keys/{_kid(key)}/rotate").status_code == 200
        rotating = client.get("/account/keys").text
        assert w.post(client, f"/account/keys/{_kid(key)}/revoke").status_code == 303
        page = client.get("/account/keys").text
    assert "rotating: works until" in rotating
    assert "works until" not in page and "revoked: revoked" not in page
