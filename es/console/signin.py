"""GitHub sign-in and the sign-up gates as console routes (spec Part 08 §8.1, §8.2, §8.9; REQ-C6-01 to REQ-C6-05,
REQ-B2-28, REQ-B2-44).

``Console`` is what the routes need from the process: a connection factory on the API's autocommit pool, the
``cookie_key``, ``identity_key`` and ``ip_key`` members, the GitHub client (built lazily at first use, behind the
real-client rule, so none exists in test or drill modes), the quotas, the clock and the safety-record function that
the signed-in console's revocations and deletions call (``es.shell.safety``; M4b.2). ``production_app`` builds it; an
application without one answers every console route with the 503 error page.

- ``GET /signin``: the sign-in page.
- ``GET /auth/github/start``: a fresh ``state`` in ``__Host-es_oauth`` (Secure, HttpOnly, Lax, ``Path=/``,
  ``Max-Age=600``), the PKCE verifier derived from it, and a 303 to GitHub's authorize URL.
- ``GET /auth/github/callback``: steps 1 to 6 of §8.1. The cookie is cleared in every outcome. A failure in steps 1 to
  4 renders the one generic page (400) and logs the failed step and its class, never a code, state or token; the
  request log names the route template, not the query (``es.api.app``), and the redaction filter drops the
  callback's query from any other line (M1.2b). The token is revoked after the response is sent (a background task
  of the response: "without waiting for the answer"), and held nowhere else.
- ``POST /signup/accept``: the pending identity re-checked, the CSRF check with its nonce, gates 1 and 3 again, the
  form's two boxes, then gates 6 and 7 charged, then the row and a session, and a 303 to ``/account``
  (``es.console.account``).

A sign-in that opens a session mints it through ``es.shell.sessions.mint_session``, which deletes the session the old
cookie names.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qsl

import psycopg
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from es.clock import SYSTEM_CLOCK, Clock
from es.config.brand import BRAND, Brand
from es.config.quotas import Quotas, load_quotas
from es.console.pages import error_page, page, refusal_page
from es.shell.accounts import (
    SIGNUP_COOKIE,
    SIGNUP_COOKIE_MAX_AGE_S,
    BanReason,
    Decision,
    PendingIdentity,
    SignupPolicy,
    charge_signup,
    create_account,
    decide,
    decode_pending,
    eligible_at,
    encode_pending,
    identity_hash,
    live_ban,
    refresh_sign_in,
    signup_policy,
)
from es.shell.client_ip import ClientAddress
from es.shell.csrf import CSRF_FIELD, check_csrf, csrf_token
from es.shell.oauth import (
    OAUTH_COOKIE,
    OAUTH_COOKIE_MAX_AGE_S,
    code_challenge,
    code_verifier,
    new_state,
    state_matches,
)
from es.shell.safety import UNWIRED, SafetyRecords
from es.shell.sessions import SESSION_COOKIE, mint_session, session_cookie
from es.vendors.github import GitHubClient, GitHubError

__all__ = [
    "ACCOUNT_PATH",
    "FORM_MAX_BYTES",
    "Console",
    "accept",
    "callback",
    "signin",
    "start",
]

log = logging.getLogger("es.console.signin")

ACCOUNT_PATH: Final = "/account"  # where a session lands (es.console.account)
FORM_MAX_BYTES: Final = 4096  # the sign-up form holds three short fields
_COOKIE_ATTRS: Final = "Secure; HttpOnly; SameSite=Lax; Path=/"

type Connect = Callable[[], AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]]


@dataclass
class Console:
    """The console's process inputs. ``connection`` yields an autocommit connection of the API's pool as
    ``es_api``; ``github`` builds the GitHub client (once, at first use)."""

    connection: Connect
    cookie_key: bytes
    identity_key: bytes
    ip_key: bytes
    github: Callable[[], GitHubClient]
    quotas: Quotas = field(default_factory=load_quotas)
    clock: Clock = SYSTEM_CLOCK
    brand: Brand = BRAND
    safety: SafetyRecords = UNWIRED  # the safety-record function (M4c.5a); revoke and delete call it (M4b.2)
    legal_values: Mapping[str, str] | None = None  # §8.10's placeholders, from `es-legal` (M4b.4; None: left as tokens)
    _client: GitHubClient | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        for name in ("cookie_key", "identity_key", "ip_key"):
            if not getattr(self, name):
                raise ValueError(f"{name} is empty")

    def github_client(self) -> GitHubClient:
        if self._client is None:
            self._client = self.github()
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


def _console(request: Request) -> Console | None:
    return getattr(request.app.state.es, "console", None)


def _unavailable() -> Response:
    return error_page(503, "The console is unavailable", "This page cannot be served right now; try again later.")


def _set(response: Response, name: str, value: str, max_age: int) -> None:
    response.headers.append("set-cookie", f"{name}={value}; {_COOKIE_ATTRS}; Max-Age={max_age}")


def _clear(response: Response, name: str) -> None:
    response.headers.append("set-cookie", f"{name}=; {_COOKIE_ATTRS}; Max-Age=0")


def _when(at: datetime) -> str:
    """A time a person may come back, in UTC, rounded up to the minute so it is never early."""
    at = at.astimezone(UTC)
    if at.second or at.microsecond:
        at = at.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return at.strftime("%Y-%m-%d %H:%M UTC")


def _trouble(step: str) -> Response:
    """A failure of ours (the database, most likely) behind a console page: logged with its traceback, answered with
    the HTML error page. No request value is in the message."""
    log.exception("console request failed at %s", step)
    return _unavailable()


# ---- /signin and /auth/github/start -----------------------------------------------------------------------------


async def signin(request: Request) -> Response:
    console = _console(request)
    if console is None:
        return _unavailable()
    async with console.connection() as conn:
        policy = await signup_policy(conn, console.clock.now())
    return page("signin.html", title="Sign in", min_age_days=policy.min_age_days)


async def start(request: Request) -> Response:
    console = _console(request)
    if console is None:
        return _unavailable()
    try:
        github = console.github_client()
    except Exception as exc:  # the real-client rule or the secret file refused: no sign-in can start
        log.warning("sign-in unavailable: the GitHub client was refused (%s)", type(exc).__name__)
        return _unavailable()
    state = new_state()
    challenge = code_challenge(code_verifier(console.cookie_key, state))
    url = github.authorize_url(state=state, code_challenge=challenge, redirect_uri=console.brand.oauth_callback_url)
    response = RedirectResponse(url, status_code=303)
    _set(response, OAUTH_COOKIE, state, OAUTH_COOKIE_MAX_AGE_S)
    return response


# ---- /auth/github/callback --------------------------------------------------------------------------------------


def _failed(step: int, kind: str) -> Response:
    """Step 6: the one generic page; the log names the step and the failure's class only."""
    log.warning("sign-in failed at step %d: %s", step, kind)
    response = error_page(400, "Sign-in did not complete", "Signing in with GitHub did not complete. Start again.")
    _clear(response, OAUTH_COOKIE)
    return response


async def _revoke(github: GitHubClient, token: str) -> None:
    """Step 4, after the response: a failed revocation is logged without the token."""
    try:
        await github.revoke(token)
    except GitHubError as exc:
        log.warning("GitHub token revocation failed: %s", exc.kind)


async def callback(request: Request) -> Response:  # noqa: PLR0911 -- one return per step of §8.1, in order
    console = _console(request)
    if console is None:
        return _unavailable()
    state = request.cookies.get(OAUTH_COOKIE)
    code = request.query_params.get("code")
    if not state_matches(request.query_params.get("state"), state):
        return _failed(1, "state")
    if not code:  # GitHub sends ``error=access_denied`` instead when the person cancels
        return _failed(1, "no code")
    assert state is not None  # noqa: S101 -- state_matches refuses a missing cookie
    try:
        github = console.github_client()
    except Exception as exc:
        return _failed(2, f"client refused ({type(exc).__name__})")
    redirect_uri = console.brand.oauth_callback_url
    try:
        token = await github.exchange(code=code, code_verifier=code_verifier(console.cookie_key, state),
                                      redirect_uri=redirect_uri)  # fmt: skip
    except GitHubError as exc:
        return _failed(2, exc.kind)
    revocation = BackgroundTask(_revoke, github, token)
    try:
        user = await github.user(token)
    except GitHubError as exc:
        response = _failed(3, exc.kind)
        response.background = revocation
        return response
    del token  # held only by the revocation task from here on
    try:
        response = await _decide(request, console, user.id, user.login, user.type, user.created_at)
    except Exception:  # the token is still revoked and the state cookie still cleared
        response = _trouble("callback step 5")
    _clear(response, OAUTH_COOKIE)
    response.background = revocation
    return response


async def _decide(  # noqa: PLR0917 -- the identity GitHub returned, field by field
    request: Request, console: Console, github_id: int, login: str, user_type: str, created_at: datetime
) -> Response:
    """Step 5's table, then gates 1 to 4 for a new person."""
    now = console.clock.now()
    async with console.connection() as conn:
        ban = await live_ban(conn, identity_hash(console.identity_key, github_id)) if user_type == "User" else None
        found = await (
            await conn.execute("SELECT account_id FROM accounts WHERE github_user_id = %s", [github_id])
        ).fetchone()
        decision = decide(user_type, ban, account_exists=found is not None)
        if decision is Decision.SIGN_IN:
            account_id = await refresh_sign_in(conn, github_id, login)
            if account_id is not None:
                return await _signed_in(request, conn, account_id)
            decision = decide(user_type, ban, account_exists=False)  # deleted in between: a new person
        policy = await signup_policy(conn, now) if decision is Decision.SIGN_UP else None
    if decision is Decision.REFUSED_TYPE:
        return _refused_type()
    if decision is Decision.REFUSED_ABUSE:
        return _refused_ban()
    if decision is Decision.REFUSED_COOLDOWN:
        assert ban is not None  # noqa: S101 -- the decision needs a ban
        return _refused_cooldown(ban.expires_at)
    assert policy is not None  # noqa: S101 -- read for a sign-up
    refused = _gates_1_and_4(policy, created_at, now)
    if refused is not None:
        return refused
    pending = PendingIdentity.issue(github_id, login, now)
    response = _signup_form(console, pending)
    _set(response, SIGNUP_COOKIE, encode_pending(console.cookie_key, pending), SIGNUP_COOKIE_MAX_AGE_S)
    return response


def _closed() -> Response:
    """Gate 1: ``signup_open`` is false (or sign-up's policy is incomplete)."""
    return refusal_page(
        403, "Sign-up is not open", "New accounts cannot be created at the moment.",
        when="Try again later: an opening is announced on the changelog.",
    )  # fmt: skip


def _gates_1_and_4(policy: SignupPolicy, created_at: datetime, now: datetime) -> Response | None:
    if not policy.open:  # gate 1 (gates 2 and 3 are the decision's)
        return _closed()
    assert policy.min_age_days is not None  # noqa: S101 -- an open policy has its age
    eligible = eligible_at(created_at, policy.min_age_days)
    if now < eligible:  # gate 4: the page names the eligible date; the GitHub date is not stored
        return refusal_page(
            403, "Your GitHub account is too new",
            f"A new account needs a GitHub account at least {policy.min_age_days} days old.",
            when=f"You can sign up from {_when(eligible)}.",
        )  # fmt: skip
    return None


def _refused_type() -> Response:
    return refusal_page(
        403, "Only personal GitHub accounts can sign in",
        "This GitHub account is an organization or a bot; sign in with a personal account.",
        when="A personal GitHub account can sign in at any time.",
    )  # fmt: skip


def _refused_ban() -> Response:
    return refusal_page(
        403, "This GitHub account cannot sign in", "This GitHub account may not use the service.",
        when="This does not lapse while the ban stands.",
    )  # fmt: skip


def _refused_cooldown(expires_at: datetime) -> Response:
    return refusal_page(
        403, "Sign-up reopens tomorrow",
        "An account of this GitHub identity was deleted today, so a new one cannot be created yet.",
        when=f"You can sign up again from {_when(expires_at)}.",
    )  # fmt: skip


def _signup_form(
    console: Console, pending: PendingIdentity, *, problem: str | None = None, status: int = 200
) -> Response:
    token = csrf_token(console.cookie_key, pending.nonce.encode("ascii"))
    return page("signup.html", status=status, title="Create your account", login=pending.login, csrf=token,
                problem=problem)  # fmt: skip


async def _landing(conn: psycopg.AsyncConnection[Any], account_id: Any) -> str:
    """Where a new session lands: the acceptance page when it offers anything (§8.8: "the first page of its
    session"), else ``/account``."""
    from es.console.account import TERMS_PATH, terms_offer  # noqa: PLC0415 -- es.console.account imports this module

    row = await (await conn.execute("SELECT tos_version FROM accounts WHERE account_id = %s", [account_id])).fetchone()
    found = None if row is None else await terms_offer(conn, str(row[0]))
    return ACCOUNT_PATH if found is None else TERMS_PATH


async def _signed_in(request: Request, conn: psycopg.AsyncConnection[Any], account_id: Any) -> Response:
    token = await mint_session(conn, account_id, old_token=request.cookies.get(SESSION_COOKIE))
    response = RedirectResponse(await _landing(conn, account_id), status_code=303)
    response.headers.append("set-cookie", session_cookie(token))
    return response


# ---- POST /signup/accept ----------------------------------------------------------------------------------------


async def _form(request: Request) -> dict[str, str] | None:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > FORM_MAX_BYTES:
            return None
    try:
        return dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=8))
    except UnicodeDecodeError, ValueError:
        return None


def _expired() -> Response:
    response = refusal_page(
        400, "Your sign-up page expired", "The sign-up page is valid for 15 minutes after signing in with GitHub.",
        when="Sign in again to continue.",
    )  # fmt: skip
    _clear(response, SIGNUP_COOKIE)
    return response


async def accept(request: Request) -> Response:
    console = _console(request)
    if console is None:
        return _unavailable()
    now = console.clock.now()
    pending = decode_pending(console.cookie_key, request.cookies.get(SIGNUP_COOKIE), now)
    if pending is None:
        return _expired()
    form = await _form(request)
    headers = {k.lower(): v for k, v in request.headers.items()}
    failure = check_csrf(headers, None if form is None else form.get(CSRF_FIELD), cookie_key=console.cookie_key,
                         binding=pending.nonce.encode("ascii"), origin=console.brand.public_origin)  # fmt: skip
    if form is None or failure is not None:
        log.warning("sign-up refused by the CSRF check: %s", failure or "form")
        return error_page(403, "The form could not be accepted", "Nothing was changed. Sign in again to continue.")
    ctx = request.scope["state"]["es_ctx"]
    address: ClientAddress | None = ctx.extras.get("client_ip")
    try:
        return await _accept(request, console, pending, form, address, now)
    except Exception:
        return _trouble("sign-up")


async def _accept(  # noqa: PLR0917 -- the request's parts, checked in §8.1's order
    request: Request,
    console: Console,
    pending: PendingIdentity,
    form: dict[str, str],
    address: ClientAddress | None,
    now: datetime,
) -> Response:
    async with console.connection() as conn:
        policy = await signup_policy(conn, now)
        if not policy.open:  # gate 1 again
            return _closed()
        ban = await live_ban(conn, identity_hash(console.identity_key, pending.github_id))
        if ban is not None:  # gate 3 again
            return _refused_ban() if ban.reason is BanReason.ABUSE else _refused_cooldown(ban.expires_at)
        if form.get("age") != "yes" or form.get("terms") != "yes":  # gate 5: nothing charged, nothing written
            return _signup_form(console, pending, status=400, problem="Tick both boxes to create your account.")
        charged = await charge_signup(conn, address, console.ip_key, console.quotas)
        if charged is not None:
            return _limited(charged.gate, charged.retry_after, now)
        assert policy.terms_version is not None  # noqa: S101 -- an open policy has its terms version
        account_id, created = await create_account(conn, github_id=pending.github_id, login=pending.login,
                                                   tos_version=policy.terms_version)  # fmt: skip
        if not created:
            log.info("sign-up lost a race: signed in to the existing account")
        response = await _signed_in(request, conn, account_id)
    _clear(response, SIGNUP_COOKIE)
    return response


def _limited(gate: int, retry_after: int, now: datetime) -> Response:
    again = _when(now + timedelta(seconds=retry_after))
    if gate == 7:  # the pause: sign-ups resume as the bucket refills (§8.1); the alert is §8.12's (M4c.3b wires it)
        log.error("ALERT signup-global-refused: the global sign-up limiter refused a sign-up")
        title, message = "Sign-up is paused for a moment", "Too many accounts were created in the last minutes."
    else:
        title, message = "Too many sign-ups from this network", "This network has created several accounts recently."
    return refusal_page(429, title, message, when=f"Try again from {again}.", headers={"Retry-After": str(retry_after)})
