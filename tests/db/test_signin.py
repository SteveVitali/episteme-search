"""GitHub sign-in and the sign-up gates against Postgres, with FakeGitHub (M4b.1; spec Part 08 §8.1, §8.2; REQ-C6-01 to
REQ-C6-05, REQ-B2-28, REQ-B2-44).

The application is the one ``production_app`` builds (the console on the API's pool as ``es_api``), driven as a person
would: ``/auth/github/start``, approval at the fake GitHub, the callback, the sign-up form. The age gate and the
pending cookie run on the test's ``FakeClock``; the database's own clock decides the bans, the sessions and the GCRA,
so "the next day" of a ban is its row aged by a day, as the owner (I-12: tests never move the database clock).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from es.clock import FakeClock
from es.config.brand import BRAND
from es.config.quotas import QUOTAS_FILE, Quotas, load_quotas
from es.ops.policy import set_policy
from es.shell.accounts import BanReason, identity_hash, live_ban, upsert_ban
from es.shell.oauth import code_challenge, code_verifier
from es.shell.purge import PURGE_BANS_SQL
from es.shell.sessions import session_hash
from tests.fakes.github import CREDENTIALS, FakeGitHub, FakeUser
from tests.support.console import (
    COOKIE_KEY,
    IDENTITY_KEY,
    SAME_ORIGIN,
    TERMS,
    accept,
    browser,
    callback_url,
    console_app,
    open_signup,
    sign_in,
)
from tests.support.database import Database
from tests.support.shell import V4, V4_OTHER, api_dsn, connect, db_now, owner

GENERIC = "Sign-in did not complete"


def _fake(**user: Any) -> FakeGitHub:
    created = user.pop("created_at", datetime(2020, 1, 1, tzinfo=UTC))
    return FakeGitHub(user=FakeUser(user.pop("id", 5_000_001), user.pop("login", "fixture-person"), created, **user))


def _setup(db: Database, fake: FakeGitHub | None = None, **kwargs: Any) -> tuple[Any, FakeGitHub, FakeClock]:
    fake = fake or _fake()
    clock = FakeClock(db_now(db))
    return console_app(db, fake, clock, **kwargs), fake, clock


def _accounts(db: Database) -> list[tuple[Any, ...]]:
    return owner(db, "SELECT account_id, github_user_id, github_login, tos_version FROM accounts ORDER BY created_at")


def _signup_limits(db: Database) -> list[tuple[Any, ...]]:
    return owner(db, "SELECT limit_class FROM rate_limits WHERE limit_class IN (3, 4) ORDER BY limit_class")


def _sign_up(client: Any, fake: FakeGitHub) -> Any:
    form = sign_in(client, fake)
    assert form.status_code == 200 and "Create your account" in form.text, form.text
    return accept(client, form)


def _product_log(caplog: pytest.LogCaptureFixture) -> str:
    """Every record the application wrote: the test's own HTTP client (``httpx2``) logs the URLs it requests."""
    records = [r for r in caplog.records if not r.name.startswith("httpx2")]
    return " ".join(f"{r.name} {r.getMessage()} {r.exc_text or ''}" for r in records)


def _cookie_lines(response: Any) -> list[str]:
    return [str(line) for line in response.headers.get_list("set-cookie")]


# ---- REQ-C6-01: the authorize URL, the state cookie and PKCE ------------------------------------------------------


def test_start_sets_the_state_cookie_and_redirects_to_github_without_a_scope(db: Database) -> None:
    app, _fake_gh, _ = _setup(db)
    with browser(app) as client:
        started = client.get("/auth/github/start")
    assert started.status_code == 303
    location = urlsplit(started.headers["location"])
    assert (location.scheme, location.netloc, location.path) == ("https", "github.com", "/login/oauth/authorize")
    query = {k: v[0] for k, v in parse_qs(location.query, keep_blank_values=True).items()}
    assert "scope" not in query
    assert query["allow_signup"] == "false" and query["code_challenge_method"] == "S256"
    assert query["client_id"] == CREDENTIALS.client_id
    assert query["redirect_uri"] == f"{BRAND.public_base_url}/auth/github/callback"
    [cookie] = _cookie_lines(started)
    name, rest = cookie.split("=", 1)
    state = rest.split(";", 1)[0]
    assert name == "__Host-es_oauth" and state == query["state"]
    assert len(state) == 43 and "=" not in state  # 32 bytes, base64url without padding
    assert {a.strip() for a in cookie.split(";")[1:]} == {"Secure", "HttpOnly", "SameSite=Lax", "Path=/", "Max-Age=600"}
    # The verifier is derived from the state with cookie_key: nothing is stored.
    assert query["code_challenge"] == code_challenge(code_verifier(COOKIE_KEY, state))
    assert owner(db, "SELECT count(*) FROM console_sessions") == [(0,)]


def test_a_foreign_state_a_missing_cookie_and_a_replayed_callback_each_get_the_one_generic_page(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    app, fake, _ = _setup(db)
    open_signup(db)
    pages = {}
    with browser(app) as client:
        started = client.get("/auth/github/start")
        query = fake.authorize(started.headers["location"])
        pages["foreign state"] = client.get(callback_url({**query, "state": "A" * 43}))
    with browser(app) as client:  # a cookie set in another browser: this one has none
        started = client.get("/auth/github/start")
        query = fake.authorize(started.headers["location"])
    with browser(app) as client:
        pages["missing cookie"] = client.get(callback_url(query))
    with browser(app) as client:
        query = fake.authorize(client.get("/auth/github/start").headers["location"])
        first = client.get(callback_url(query))
        assert first.status_code == 200 and "Create your account" in first.text
        pages["replayed"] = client.get(callback_url(query))  # the cookie is gone: step 1 fails
    bodies = {name: (r.status_code, r.headers["content-type"], r.text) for name, r in pages.items()}
    assert len(set(bodies.values())) == 1, bodies  # one page, whatever failed
    status, media, text = next(iter(bodies.values()))
    assert status == 400 and media.startswith("text/html") and GENERIC in text
    for response in pages.values():
        assert any(line.startswith("__Host-es_oauth=;") for line in _cookie_lines(response))  # cleared every time
    assert len(fake.calls_to("token")) == 1  # only the one good callback reached GitHub
    logged = _product_log(caplog)
    assert "sign-in failed at step 1: state" in logged
    assert query["code"] not in logged and query["state"] not in logged


def test_a_github_failure_at_steps_2_and_3_renders_the_generic_page_and_still_revokes(db: Database) -> None:
    app, fake, _ = _setup(db)
    with browser(app) as client:
        fake.fail_next("token", "500")
        exchanged = sign_in(client, fake)
        fake.fail_next("user", "timeout")
        user_failed = sign_in(client, fake)
    for response in (exchanged, user_failed):
        assert response.status_code == 400 and GENERIC in response.text
    assert len(fake.revoked) == 1  # step 3 failed after a token existed: it is revoked all the same
    assert _accounts(db) == []


def test_a_failure_after_the_exchange_still_revokes_the_token_and_clears_the_state_cookie(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    app, fake, _ = _setup(db)
    caplog.set_level(logging.INFO)

    def broken() -> Any:
        raise RuntimeError("the database is away")

    with browser(app) as client:
        app.state.es.console.connection = broken  # step 5 reads the database
        response = sign_in(client, fake)
    assert response.status_code == 503 and response.headers["content-type"].startswith("text/html")
    assert len(fake.revoked) == 1  # step 4 holds on every path once a token exists
    assert any(line.startswith("__Host-es_oauth=;") and "Max-Age=0" in line for line in _cookie_lines(response))
    assert "console request failed at callback step 5" in _product_log(caplog)
    assert _accounts(db) == []


def test_an_undecodable_github_answer_is_the_generic_page(db: Database) -> None:
    app, fake, _ = _setup(db)
    with browser(app) as client:
        fake.fail_next("token", "decode")
        response = sign_in(client, fake)
    assert response.status_code == 400 and GENERIC in response.text


def test_a_cancel_at_github_is_the_generic_page_and_logged_as_no_code(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    app, _fake_gh, _ = _setup(db)
    caplog.set_level(logging.INFO)
    with browser(app) as client:
        started = client.get("/auth/github/start")
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        response = client.get(f"/auth/github/callback?error=access_denied&state={state}")
    assert response.status_code == 400 and GENERIC in response.text
    assert "sign-in failed at step 1: no code" in _product_log(caplog)


def test_head_runs_neither_github_route(db: Database) -> None:
    app, fake, _ = _setup(db)
    with browser(app) as client:
        start = client.head("/auth/github/start")
        query = fake.authorize(client.get("/auth/github/start").headers["location"])
        replay = client.head(callback_url(query))
        signin = client.head("/signin")
    assert (start.status_code, replay.status_code, signin.status_code) == (405, 405, 200)
    assert "set-cookie" not in start.headers and "set-cookie" not in replay.headers
    assert fake.calls_to("token") == []  # the code was not exchanged
    assert _accounts(db) == []


def test_without_a_console_every_console_route_answers_the_html_error_page(db: Database) -> None:
    app, _fake_gh, _ = _setup(db, console=False)
    with browser(app) as client:
        responses = [client.get("/signin"), client.get("/auth/github/start"), client.get("/auth/github/callback"),
                     client.post("/signup/accept", headers=SAME_ORIGIN)]  # fmt: skip
        not_allowed = client.post("/signin")
    for response in responses:
        assert response.status_code == 503 and response.headers["content-type"].startswith("text/html")
    assert not_allowed.status_code == 405 and not_allowed.headers["content-type"].startswith("text/html")


# ---- REQ-C6-02, REQ-B2-28: the token's one use and its revocation --------------------------------------------------


def test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app, fake, _ = _setup(db)
    open_signup(db)
    token = "gho_m4b1tokencanary7qz"  # noqa: S105 -- a fixture token FakeGitHub issues
    fake.next_token = token
    with browser(app) as client:
        started = client.get("/auth/github/start")
        query = fake.authorize(started.headers["location"])
        form = client.get(callback_url(query))
        done = accept(client, form)
        jar = dict(client.cookies)
    assert done.status_code == 303 and done.headers["location"] == "/account"
    assert [c.operation for c in fake.calls] == ["authorize", "token", "user", "revoke"]  # one GET /user
    assert fake.revoked == [token] and token not in fake.live_tokens
    [revoke] = fake.calls_to("revoke")
    assert revoke.inputs["path"] == f"/applications/{CREDENTIALS.client_id}/token"
    responses = (started, form, done)
    for secret in (token, query["code"]):
        for response in responses:
            assert secret not in str(response.headers) and secret not in response.text
        assert secret not in _product_log(caplog)
        assert secret not in str(jar)
        assert _tables_holding(db, secret) == set()
    # The state reaches only its binding cookie (__Host-es_oauth, cleared by the callback), never a table or a log.
    assert _tables_holding(db, query["state"]) == set() and query["state"] not in _product_log(caplog)
    assert "HTTP Request: GET https://api.github.com/user" in _product_log(caplog)  # the scan reads the product's log
    assert set(jar) == {"__Host-es_session"}


def _tables_holding(db: Database, word: str) -> set[str]:
    tables = [r[0] for r in owner(db, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    found = set()
    for table in tables:
        hit = owner(db, f'SELECT count(*) FROM "{table}" t WHERE t::text LIKE %s OR t::text LIKE %s',  # noqa: S608
                    [f"%{word}%", f"%{word.encode().hex()}%"])  # fmt: skip
        if hit[0][0]:
            found.add(table)
    return found


def test_the_account_table_stores_only_what_section_8_11_lists(db: Database) -> None:
    """REQ-B2-28, REQ-C6-04: the account row holds the GitHub id and login, timestamps, the terms acceptance and the
    eligibility time; no GitHub date, token, email, name or avatar column exists (§8.11 "Never stored")."""
    columns = {r[0] for r in owner(db, "SELECT column_name FROM information_schema.columns "
                                       "WHERE table_schema = 'public' AND table_name = 'accounts'")}  # fmt: skip
    assert columns == {
        "account_id", "github_user_id", "github_login", "created_at", "last_sign_in_at", "tos_version",
        "tos_accepted_at", "eligibility_affirmed_at", "status", "suspended_at", "suspended_reason", "plan",
    }  # fmt: skip
    # created_at and last_sign_in_at are Episteme's own times (DEFAULT now()); nothing is copied from GitHub's date.
    defaults = dict(
        owner(
            db,
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'accounts' AND column_name IN ('created_at', 'last_sign_in_at')",
        )
    )
    assert defaults == {"created_at": "now()", "last_sign_in_at": "now()"}


# ---- REQ-C6-03: the account key and the type ----------------------------------------------------------------------


def test_a_renamed_login_keeps_its_account_and_the_login_follows(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        assert _sign_up(client, fake).status_code == 303
    [(account_id, github_id, login, _)] = _accounts(db)
    assert (github_id, login) == (fake.user.id, "fixture-person")
    fake.user.login = "fixture-renamed"
    with browser(app) as client:
        again = sign_in(client, fake)
    assert again.status_code == 303 and again.headers["location"] == "/account"
    assert _accounts(db) == [(account_id, github_id, "fixture-renamed", TERMS["current"])]


@pytest.mark.parametrize("kind", ["Organization", "Bot"])
def test_an_organization_and_a_bot_are_refused(db: Database, kind: str) -> None:
    app, fake, _ = _setup(db, _fake(type=kind))
    open_signup(db)
    with browser(app) as client:
        refused = sign_in(client, fake)
    assert refused.status_code == 403 and "Only personal GitHub accounts can sign in" in refused.text
    assert _accounts(db) == [] and fake.revoked  # the token is revoked whatever the decision


# ---- REQ-C6-04, REQ-B2-44: the gates before any row ---------------------------------------------------------------


def test_sign_up_is_refused_while_closed(db: Database) -> None:
    app, fake, _ = _setup(db)  # the shipped seed: signup_open = false
    with browser(app) as client:
        refused = sign_in(client, fake)
    assert refused.status_code == 403 and "Sign-up is not open" in refused.text and "Try again later" in refused.text
    assert _accounts(db) == [] and _signup_limits(db) == []


def test_a_29_day_old_github_account_is_refused_with_its_eligible_date(db: Database) -> None:
    now = db_now(db)
    # mid-minute, whole seconds: GitHub's timestamp has no fraction, so a time in a minute's first second would round
    # differently here and in the product (a 1-in-60 flake seen in M4b.2's full run)
    created = (now - timedelta(days=29)).replace(second=30, microsecond=0)
    app, fake, _ = _setup(db, _fake(created_at=created))
    open_signup(db)
    with browser(app) as client:
        refused = sign_in(client, fake)
    eligible = (created + timedelta(days=30)).replace(second=0, microsecond=0) + timedelta(minutes=1)  # never early
    assert refused.status_code == 403 and "too new" in refused.text
    assert f"You can sign up from {eligible:%Y-%m-%d %H:%M} UTC." in refused.text
    assert _accounts(db) == [] and _signup_limits(db) == []


def test_the_age_gate_reads_its_policy_value(db: Database) -> None:
    app, fake, clock = _setup(db, _fake(created_at=datetime(2026, 1, 1, tzinfo=UTC)))
    clock.travel_to(datetime(2026, 1, 3, tzinfo=UTC))  # two days old
    open_signup(db, min_age_days=2)
    with browser(app) as client:
        assert "Create your account" in sign_in(client, fake).text  # exactly 2 days: old enough


def test_an_abandoned_acceptance_page_leaves_no_row_and_no_charge(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        form = sign_in(client, fake)
    assert form.status_code == 200 and "__Host-es_signup=" in str(_cookie_lines(form))
    assert _accounts(db) == [] and _signup_limits(db) == []
    assert owner(db, "SELECT count(*) FROM console_sessions") == [(0,)]


def test_no_account_and_so_no_key_exists_until_both_boxes_are_ticked(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        form = sign_in(client, fake)
        for age, terms in ((False, False), (True, False), (False, True)):
            refused = accept(client, form, age=age, terms=terms)
            assert refused.status_code == 400 and "Tick both boxes" in refused.text
            assert _accounts(db) == [] and _signup_limits(db) == []
        done = accept(client, form)
    assert done.status_code == 303
    [(_, github_id, login, tos_version)] = _accounts(db)
    assert (github_id, login, tos_version) == (fake.user.id, "fixture-person", TERMS["current"])
    times = owner(db, "SELECT tos_accepted_at, eligibility_affirmed_at, created_at FROM accounts")[0]
    assert times[0] == times[1] == times[2]  # both affirmations recorded at the insert
    assert owner(db, "SELECT count(*) FROM api_keys") == [(0,)]
    assert [r[0] for r in _signup_limits(db)] == [3, 4]  # charged at submit, once each


def test_a_fourth_sign_up_from_one_address_within_8_hours_of_three_is_refused(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    outcomes = []
    for n in range(4):
        fake.user = FakeUser(6_000_000 + n, f"fixture-{n}", datetime(2020, 1, 1, tzinfo=UTC))
        with browser(app, V4) as client:
            outcomes.append(_sign_up(client, fake))
    assert [r.status_code for r in outcomes] == [303, 303, 303, 429]
    refused = outcomes[3]
    assert "Too many sign-ups from this network" in refused.text and 0 < int(refused.headers["retry-after"]) <= 8 * 3600
    assert len(_accounts(db)) == 3
    fake.user = FakeUser(6_000_009, "fixture-9", datetime(2020, 1, 1, tzinfo=UTC))
    with browser(app, V4_OTHER) as client:  # another address has its own budget
        assert _sign_up(client, fake).status_code == 303


def _service_quotas(tmp_path: Path, **values: int) -> Quotas:
    """``config/quotas.toml`` with some ``[service]`` values changed, read through the one loader."""
    lines = QUOTAS_FILE.read_text().split("\n")
    for key, value in values.items():
        index = next(i for i, line in enumerate(lines) if line.split("=")[0].strip() == key)
        lines[index] = f"{key} = {value}"
    path = tmp_path / "quotas.toml"
    path.write_text("\n".join(lines))
    return load_quotas(path)


def test_a_global_refusal_pauses_sign_up_and_raises_the_alert(
    db: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    quotas = _service_quotas(tmp_path, signup_global_burst=1, signup_global_interval_s=3600)
    app, fake, _ = _setup(db, quotas=quotas)
    open_signup(db)
    with browser(app, V4) as client:
        assert _sign_up(client, fake).status_code == 303
    fake.user = FakeUser(6_100_000, "fixture-second", datetime(2020, 1, 1, tzinfo=UTC))
    with browser(app, V4_OTHER) as client:
        paused = _sign_up(client, fake)
    assert paused.status_code == 429 and "Sign-up is paused for a moment" in paused.text
    assert 3000 < int(paused.headers["retry-after"]) <= 3600
    assert "ALERT signup-global-refused" in caplog.text
    assert len(_accounts(db)) == 1


def test_a_lost_race_signs_in_to_the_existing_row(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as first, browser(app, V4_OTHER) as second:
        form_a, form_b = sign_in(first, fake), sign_in(second, fake)
        assert accept(first, form_a).status_code == 303
        late = accept(second, form_b)
    assert late.status_code == 303 and late.headers["location"] == "/account"
    assert len(_accounts(db)) == 1
    assert owner(db, "SELECT count(DISTINCT account_id), count(*) FROM console_sessions") == [(1, 2)]


def test_the_pending_identity_expires_after_15_minutes(db: Database) -> None:
    app, fake, clock = _setup(db)
    open_signup(db)
    with browser(app) as client:
        form = sign_in(client, fake)
        clock.advance(timedelta(minutes=15))
        expired = accept(client, form)
    assert expired.status_code == 400 and "Your sign-up page expired" in expired.text
    assert _accounts(db) == [] and _signup_limits(db) == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},
        {"Referer": f"{BRAND.public_base_url}.evil.example/x"},
    ],
    ids=["no header", "cross-site", "foreign origin", "foreign referer"],
)
def test_the_sign_up_form_refuses_a_cross_site_post_and_changes_nothing(db: Database, headers: dict[str, str]) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        form = sign_in(client, fake)
        csrf = form.text.split('name="csrf" value="', 1)[1].split('"', 1)[0]
        refused = client.post("/signup/accept", data={"csrf": csrf, "age": "yes", "terms": "yes"}, headers=headers)
        forged = client.post("/signup/accept", data={"csrf": "x" * 32, "age": "yes", "terms": "yes"},
                             headers={"Origin": BRAND.public_base_url})  # fmt: skip
    for response in (refused, forged):
        assert response.status_code == 403 and "Nothing was changed" in response.text
    assert _accounts(db) == [] and _signup_limits(db) == []


# ---- REQ-C6-05: the deletion cooldown ----------------------------------------------------------------------------


def test_a_self_deleted_identity_is_refused_until_00_utc_then_allowed_with_fresh_quotas(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        assert _sign_up(client, fake).status_code == 303
    [(old_account, *_)] = _accounts(db)
    owner(db, "INSERT INTO quota_counters (window_start, account_id, used, quota) "
              "VALUES (date_trunc('day', now(), 'UTC'), %s, 3, 'ask_daily')", [old_account])  # fmt: skip
    _self_delete(db, old_account, fake.user.id)  # M4b.2's deletion path, as far as the ban and the rows
    with browser(app) as client:
        refused = sign_in(client, fake)
    tomorrow = owner(db, "SELECT date_trunc('day', now(), 'UTC') + interval '24 hours'")[0][0]
    assert refused.status_code == 403 and f"You can sign up again from {tomorrow:%Y-%m-%d} 00:00 UTC." in refused.text
    assert _accounts(db) == []
    # The next day: the cooldown has lapsed (its row aged by a day, the database clock being left alone).
    owner(db, "UPDATE banned_identities SET banned_at = banned_at - interval '1 day', "
              "expires_at = expires_at - interval '1 day'")  # fmt: skip
    with browser(app) as client:
        assert _sign_up(client, fake).status_code == 303
    [(new_account, github_id, *_)] = _accounts(db)
    assert github_id == fake.user.id and new_account != old_account  # fresh quotas: counters are keyed by account


def _self_delete(db: Database, account_id: Any, github_id: int) -> None:
    async def body() -> None:
        async with await connect(api_dsn(db)) as conn, conn.transaction():
            await conn.execute("DELETE FROM quota_counters WHERE account_id = %s", [account_id])
            await conn.execute("DELETE FROM accounts WHERE account_id = %s", [account_id])
            ban = await upsert_ban(conn, identity_hash(IDENTITY_KEY, github_id), BanReason.DELETION_COOLDOWN)
            assert ban.reason is BanReason.DELETION_COOLDOWN

    asyncio.run(body())


def test_an_abuse_ban_refuses_sign_in_and_sign_up(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        assert _sign_up(client, fake).status_code == 303
    _ban(db, fake.user.id, BanReason.ABUSE)
    with browser(app) as client:
        refused = sign_in(client, fake)  # an existing account: the abuse ban comes first in the table
    assert refused.status_code == 403 and "cannot sign in" in refused.text
    assert owner(db, "SELECT count(*) FROM console_sessions") == [(1,)]  # only the first sign-up's


def test_an_abuse_ban_refuses_a_new_identity_at_the_callback(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    _ban(db, fake.user.id, BanReason.ABUSE)
    with browser(app) as client:
        refused = sign_in(client, fake)
    assert refused.status_code == 403 and "cannot sign in" in refused.text
    assert _accounts(db) == [] and _signup_limits(db) == []


@pytest.mark.parametrize("change", ["closed", "abuse", "cooldown"])
def test_the_submit_checks_gates_1_and_3_again(db: Database, change: str) -> None:
    """Between the form and its submit, sign-up closes or the identity is banned: refused, nothing charged or
    written."""
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        form = sign_in(client, fake)
        assert form.status_code == 200 and "Create your account" in form.text
        if change == "closed":
            _set_open(db, value=False)
        else:
            _ban(db, fake.user.id, BanReason.ABUSE if change == "abuse" else BanReason.DELETION_COOLDOWN)
        refused = accept(client, form)
    expected = {"closed": "Sign-up is not open", "abuse": "cannot sign in", "cooldown": "Sign-up reopens tomorrow"}
    assert refused.status_code == 403 and expected[change] in refused.text
    assert _accounts(db) == [] and _signup_limits(db) == []
    assert owner(db, "SELECT count(*) FROM console_sessions") == [(0,)]


def _set_open(db: Database, *, value: bool) -> None:
    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            await set_policy(conn, "signup_open", value, actor="test", reason="sign-up tests")

    asyncio.run(body())


def _ban(db: Database, github_id: int, reason: BanReason) -> Any:
    async def body() -> Any:
        async with await connect(api_dsn(db)) as conn:
            return await upsert_ban(conn, identity_hash(IDENTITY_KEY, github_id), reason)

    return asyncio.run(body())


def test_the_ban_upsert_keeps_the_later_expiry_and_abuse_wins_in_either_order(db: Database) -> None:
    async def body() -> None:
        async with await connect(api_dsn(db)) as conn:
            [day] = await (await conn.execute("SELECT date_trunc('day', now(), 'UTC')")).fetchall()
            [year] = await (await conn.execute("SELECT now() + interval '12 months'")).fetchall()
            day, year = day[0], year[0]
            first, second = identity_hash(IDENTITY_KEY, 1), identity_hash(IDENTITY_KEY, 2)
            cooldown = await upsert_ban(conn, first, BanReason.DELETION_COOLDOWN)
            assert cooldown.reason is BanReason.DELETION_COOLDOWN and cooldown.expires_at == day + timedelta(days=1)
            abuse = await upsert_ban(conn, first, BanReason.ABUSE)  # abuse replaces a cooldown
            assert abuse.reason is BanReason.ABUSE and abuse.expires_at >= year - timedelta(minutes=1)
            again = await upsert_ban(conn, first, BanReason.DELETION_COOLDOWN)  # never the reverse
            assert (again.reason, again.expires_at) == (BanReason.ABUSE, abuse.expires_at)
            await upsert_ban(conn, second, BanReason.ABUSE)
            await conn.execute("UPDATE banned_identities SET expires_at = now() - interval '1 second' "
                               "WHERE github_id_hash = %s", [second])  # fmt: skip
            assert await live_ban(conn, second) is None  # expired: no ban
            fresh = await upsert_ban(conn, second, BanReason.DELETION_COOLDOWN)  # an expired row is replaced whole
            assert (fresh.reason, fresh.expires_at) == (BanReason.DELETION_COOLDOWN, day + timedelta(days=1))
            await conn.execute("UPDATE banned_identities SET expires_at = now() - interval '1 second' "
                               "WHERE github_id_hash = %s", [second])  # fmt: skip
            await conn.execute(PURGE_BANS_SQL)
            rows = await (await conn.execute("SELECT github_id_hash FROM banned_identities")).fetchall()
            assert rows == [(first,)]  # the purge deletes expired rows only

    asyncio.run(body())


# ---- the session mint ---------------------------------------------------------------------------------------------


def test_a_sign_in_mints_a_session_row_and_deletes_the_one_the_old_cookie_named(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        done = _sign_up(client, fake)
        [cookie] = [c for c in _cookie_lines(done) if c.startswith("__Host-es_session=")]
        token = cookie.split("=", 1)[1].split(";", 1)[0]
        assert {a.strip() for a in cookie.split(";")[1:]} == {"Secure", "HttpOnly", "SameSite=Lax", "Path=/"}
        assert len(token) == 43
        rows = owner(db, "SELECT session_hash, expires_at - created_at, last_seen_at = created_at "
                         "FROM console_sessions")  # fmt: skip
        assert rows == [(session_hash(token), timedelta(hours=8), True)]
        again = sign_in(client, fake)  # the browser still holds the first session's cookie
    [cookie2] = [c for c in _cookie_lines(again) if c.startswith("__Host-es_session=")]
    token2 = cookie2.split("=", 1)[1].split(";", 1)[0]
    assert token2 != token
    assert owner(db, "SELECT session_hash FROM console_sessions") == [(session_hash(token2),)]


def test_a_suspended_account_still_signs_in(db: Database) -> None:
    app, fake, _ = _setup(db)
    open_signup(db)
    with browser(app) as client:
        assert _sign_up(client, fake).status_code == 303
    owner(db, "UPDATE accounts SET status = 'suspended', suspended_at = now(), suspended_reason = 'fixture'")
    with browser(app) as client:
        again = sign_in(client, fake)
    assert again.status_code == 303 and again.headers["location"] == "/account"  # the read-only console is M4b.2's


def test_the_signin_page_and_the_stylesheet(db: Database) -> None:
    app, _fake_gh, _ = _setup(db)
    with browser(app) as client:
        signin = client.get("/signin")
        css = client.get("/static/console.css")
    assert signin.status_code == 200 and signin.headers["content-type"].startswith("text/html")
    assert 'href="/auth/github/start"' in signin.text and "30 days old" in signin.text
    assert '<link rel="stylesheet" href="/static/console.css">' in signin.text
    assert "<script" not in signin.text  # the console ships no JavaScript
    assert signin.headers["cache-control"] == "no-store"
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
