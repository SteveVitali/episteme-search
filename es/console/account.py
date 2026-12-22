"""The signed-in console: account, keys, usage, export, deletion and sign-out (spec Part 08 §8.2, §8.3, §8.7, §8.9,
§8.11, §8.12; REQ-C6-06, -07, -08, -11, -24, REQ-A3-23, REQ-B2-29; M4b.2).

Every page here needs a session (``es.shell.sessions.validate_session``): without one a GET answers a 303 to
``/signin`` and clears the cookie. Every POST runs §8.2's CSRF check in order: ``Sec-Fetch-Site``, then ``Origin`` or
``Referer`` (before the session is read), then the hidden field bound to the session's ``session_hash``; a failure is
the 403 page and changes nothing.

- ``GET /account``: banners (``es.console.banners``), the keys, today's quotas and the monitors, read-only (writes stay
  in REST).
- ``GET /account/keys``: each key's state, last use and calls a day for 7 days, with the create form and each key's
  rotate and revoke forms; ``POST /account/keys`` creates through ``mint_key`` (M1.2a's function, no fork);
  ``POST /account/keys/{key_id}/rotate`` rotates through ``rotate_key``; both reveal the secret once, in the POST's own
  response (no redirect, so never in a URL; ``/account*`` is ``no-store``). ``POST /account/keys/{key_id}/revoke``
  revokes through ``revoke_key`` (reason ``user``, the account's own key only), effective at the next request.
- ``GET /account/usage``: today's quotas, 30 days per key and endpoint class (``usage_daily`` plus the events of days
  not yet folded, today's included) and each key's last use; no query text and no address.
- ``GET /account/export``: §8.11's JSON file (``es.shell.deletion.export_account``).
- ``GET /account/delete`` and ``POST /account/delete``: the login retyped, then ``delete_account`` (§8.11 steps 1 to
  4 in one transaction).
- ``POST /signout``: this session's row; ``POST /account/sessions/revoke-all``: every session of the account.

**Terms acceptance** (§8.8; M4b.3): ``GET /account/terms`` is the acceptance page and ``POST /account/terms``
accepts the version it offered (``tos_version`` and ``tos_accepted_at``). While the account has not accepted the
``required`` version, every page here but export, deletion and sign-out answers a 303 to it (``_gated``); during a
notice the page offers ``next``, is the first page after sign-in, and can be deferred (a link on to ``/account``).

A suspended account still signs in (M4b.1); its console is read-only and shows the reason (§8.12): creating, rotating
and revoking keys answer the 403 page, while sign-out, export and deletion work.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qsl
from uuid import UUID

import psycopg
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from es.console.banners import banners
from es.console.pages import error_page, page
from es.console.signin import Console, _console, _trouble, _unavailable
from es.ids import IdPrefix, InvalidIdError, format_id, parse_id
from es.llm.suspension import AlwaysAvailable, LlmSuspension
from es.shell.csrf import CSRF_FIELD, check_csrf, csrf_token
from es.shell.deletion import DELETION_ACTOR, delete_account, export_account
from es.shell.keys import ALL_SCOPES, EXPIRY_DAYS, NAME_MAX, MintedKey, MintError, mint_key, rotate_key
from es.shell.revoke import revoke_key
from es.shell.safety import SafetyRecordError
from es.shell.sessions import SESSION_COOKIE, SessionAccount, end_account_sessions, end_session, validate_session
from es.shell.terms import Offer, offer, read_versions

__all__ = [
    "FORM_MAX_BYTES",
    "TERMS_PATH",
    "accept_terms",
    "account",
    "create_key",
    "delete_confirm",
    "delete_form",
    "export",
    "keys",
    "revoke",
    "revoke_all",
    "rotate",
    "signout",
    "terms",
    "terms_offer",
    "usage",
]

log = logging.getLogger("es.console.account")

FORM_MAX_BYTES: Final = 4096
_FORM_MAX_FIELDS: Final = 16
_SIGNIN: Final = "/signin"
TERMS_PATH: Final = "/account/terms"
_KEYS: Final = "/account/keys"
_DAILY: Final = ("search_daily", "read_daily", "summary_daily", "ask_daily")  # EP-15's four (§8.7)
_USAGE_DAYS: Final = 30
_KEY_DAYS: Final = 7
_EXPIRY_CHOICES: Final = tuple(sorted(EXPIRY_DAYS))

type Handler = Callable[[Request, Console, psycopg.AsyncConnection[Any], SessionAccount], Awaitable[Response]]
type FormHandler = Callable[
    [Request, Console, psycopg.AsyncConnection[Any], SessionAccount, list[tuple[str, str]]], Awaitable[Response]
]


def _clear_session(response: Response) -> Response:
    response.headers.append("set-cookie", f"{SESSION_COOKIE}=; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    return response


def _to_signin() -> Response:
    """No valid session: the sign-in page, and the stale cookie cleared."""
    return _clear_session(RedirectResponse(_SIGNIN, status_code=303))


def _forbidden() -> Response:
    return error_page(403, "The form could not be accepted", "Nothing was changed. Reload the page and try again.")


def _read_only() -> Response:
    return error_page(403, "This account is suspended",
                      "A suspended account's console is read-only: keys cannot be created, rotated or revoked. "
                      "You can still sign out, export your data or delete the account.")  # fmt: skip


def _llm(request: Request) -> LlmSuspension:
    services = getattr(request.app.state.es, "services", None)
    return getattr(services, "llm_suspension", None) or AlwaysAvailable()


def _csrf(console: Console, who: SessionAccount) -> str:
    return csrf_token(console.cookie_key, who.session_hash)


async def _read_form(request: Request) -> list[tuple[str, str]] | None:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > FORM_MAX_BYTES:
            return None
    try:
        return parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=_FORM_MAX_FIELDS)
    except UnicodeDecodeError, ValueError:
        return None


async def terms_offer(conn: psycopg.AsyncConnection[Any], tos_version: str) -> Offer | None:
    """What the acceptance page offers this account now (``es.shell.terms.offer`` at the database clock)."""
    versions = await read_versions(conn)
    if versions is None:
        return None
    row = await (await conn.execute("SELECT now()")).fetchone()
    assert row is not None  # noqa: S101 -- SELECT now() returns its row
    return offer(tos_version, versions, row[0])


async def _gated(conn: psycopg.AsyncConnection[Any], who: SessionAccount) -> Response | None:
    """§8.8: an account that has not accepted the version in force reaches the acceptance page first."""
    found = await terms_offer(conn, who.tos_version)
    return None if found is None or found.deferrable else RedirectResponse(TERMS_PATH, status_code=303)


def _session_page(step: str, handler: Handler, *, gated: bool = True) -> Callable[[Request], Awaitable[Response]]:
    """A GET page that needs a session (``gated``: and the Terms in force accepted)."""

    async def endpoint(request: Request) -> Response:
        console = _console(request)
        if console is None:
            return _unavailable()
        try:
            async with console.connection() as conn:
                who = await validate_session(conn, request.cookies.get(SESSION_COOKIE))
                if who is None:
                    return _to_signin()
                if gated and (redirect := await _gated(conn, who)) is not None:
                    return redirect
                return await handler(request, console, conn, who)
        except Exception:
            return _trouble(step)

    endpoint.__name__ = step.replace(" ", "_")
    return endpoint


def _session_form(step: str, handler: FormHandler, *, gated: bool = True) -> Callable[[Request], Awaitable[Response]]:
    """A POST that needs a session: §8.2's checks 1 and 2, the session, then check 3 against its hash (``gated``:
    and the Terms in force accepted)."""

    async def endpoint(request: Request) -> Response:  # noqa: PLR0911 -- one return per refusal, in §8.2's order
        console = _console(request)
        if console is None:
            return _unavailable()
        headers = {k.lower(): v for k, v in request.headers.items()}
        origin = console.brand.public_origin
        failure = check_csrf(headers, None, cookie_key=console.cookie_key, binding=None, origin=origin)
        form = await _read_form(request)
        if failure is not None or form is None:
            log.warning("console form refused by the CSRF check: %s", failure or "form")
            return _forbidden()
        try:
            async with console.connection() as conn:
                who = await validate_session(conn, request.cookies.get(SESSION_COOKIE))
                if who is None:
                    return _to_signin()
                field = next((v for k, v in form if k == CSRF_FIELD), None)
                failure = check_csrf(headers, field, cookie_key=console.cookie_key, binding=who.session_hash,
                                     origin=origin)  # fmt: skip
                if failure is not None:
                    log.warning("console form refused by the CSRF check: %s", failure)
                    return _forbidden()
                if gated and (redirect := await _gated(conn, who)) is not None:
                    return redirect
                return await handler(request, console, conn, who, form)
        except Exception:
            return _trouble(step)

    endpoint.__name__ = step.replace(" ", "_")
    return endpoint


# ---- reads --------------------------------------------------------------------------------------------------------

_TODAY = """SELECT (now() AT TIME ZONE 'UTC')::date, date_trunc('day', now(), 'UTC') + interval '1 day',
  (SELECT coalesce(jsonb_object_agg(quota::text, used), '{}'::jsonb) FROM quota_counters
    WHERE account_id = %(a)s AND window_start = date_trunc('day', now(), 'UTC')),
  (SELECT count(*) FROM monitors WHERE account_id = %(a)s AND status = 'active')"""

_KEYS_SQL = """SELECT k.key_id, k.name, k.display_prefix, k.scopes, k.status::text, k.created_at, k.last_used_at,
       k.expires_at, k.grace_until, k.revoked_at, k.revoked_reason, s.display_prefix,
       k.status = 'active' AND (k.expires_at IS NULL OR k.expires_at > now()) AS rotatable,
       k.status IN ('active', 'rotating') AS live
FROM api_keys k LEFT JOIN api_keys s ON s.key_id = k.replaced_by
WHERE k.account_id = %(a)s
ORDER BY k.status IN ('active', 'rotating') DESC, k.created_at DESC, k.key_id"""

# §8.7: usage_daily for the days it holds, and usage_events for the days it does not hold yet (today, and a closed day
# before the nightly fold), per day, key and endpoint class.
_USAGE_SQL = """WITH d AS (
  SELECT day, key_id, endpoint_class::text AS class, calls::bigint AS calls, units FROM usage_daily
  WHERE account_id = %(a)s AND day >= (now() AT TIME ZONE 'UTC')::date - (%(days)s::int - 1)),
e AS (
  SELECT (called_at AT TIME ZONE 'UTC')::date AS day, key_id, endpoint_class::text AS class, count(*) AS calls,
         sum(units)::bigint AS units FROM usage_events
  WHERE account_id = %(a)s AND called_at >= date_trunc('day', now(), 'UTC') - make_interval(days => %(days)s - 1)
  GROUP BY 1, 2, 3)
SELECT day, key_id, class, calls, units FROM d
UNION ALL
SELECT day, key_id, class, calls, units FROM e
WHERE NOT EXISTS (SELECT 1 FROM d WHERE d.day = e.day AND d.key_id = e.key_id AND d.class = e.class)
ORDER BY day DESC, key_id, class"""

_MONITORS_SQL = """SELECT name, status::text, status_reason, channel::text, created_at, last_match_at FROM monitors
WHERE account_id = %(a)s ORDER BY created_at, monitor_id"""


def _minute(value: datetime | None) -> str:
    return "never" if value is None else value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


async def _quotas(conn: psycopg.AsyncConnection[Any], console: Console, who: SessionAccount) -> dict[str, Any]:
    row = await (await conn.execute(_TODAY, {"a": who.account_id})).fetchone()
    assert row is not None  # noqa: S101 -- a SELECT without FROM returns its row
    today, resets_at, used, monitors = row
    plan = console.quotas.plan(who.plan)
    quotas = [{"quota": q, "limit": (n := plan.integer(q)), "used": (u := int(used.get(q, 0))),
               "remaining": max(0, n - u)} for q in _DAILY]  # fmt: skip
    cap = plan.integer("monitors_active")
    quotas.append({"quota": "monitors_active", "limit": cap, "used": int(monitors),
                   "remaining": max(0, cap - int(monitors))})  # fmt: skip
    return {"quotas": quotas, "resets_at": _minute(resets_at), "today": today}


async def _keys(conn: psycopg.AsyncConnection[Any], who: SessionAccount) -> list[dict[str, Any]]:
    rows = await (await conn.execute(_KEYS_SQL, {"a": who.account_id})).fetchall()
    return [
        {"key_id": format_id(IdPrefix.KEY, r[0]), "uuid": r[0], "name": r[1], "prefix": r[2],
         "scopes": [s for s in ALL_SCOPES if s in set(r[3])], "status": r[4], "created": _minute(r[5]),
         "last_used": _minute(r[6]), "expires": None if r[7] is None else _minute(r[7]),
         "grace_until": None if r[8] is None else _minute(r[8]),
         "revoked": None if r[9] is None else f"{_minute(r[9])} ({r[10]})", "successor": r[11],
         "rotatable": bool(r[12]), "live": bool(r[13])}
        for r in rows
    ]  # fmt: skip


async def _usage(conn: psycopg.AsyncConnection[Any], who: SessionAccount, days: int) -> list[tuple[Any, ...]]:
    return await (await conn.execute(_USAGE_SQL, {"a": who.account_id, "days": days})).fetchall()


async def _monitors(conn: psycopg.AsyncConnection[Any], who: SessionAccount) -> list[dict[str, Any]]:
    rows = await (await conn.execute(_MONITORS_SQL, {"a": who.account_id})).fetchall()
    return [{"name": r[0], "status": r[1], "reason": r[2], "channel": r[3], "created": _minute(r[4]),
             "last_match": _minute(r[5])} for r in rows]  # fmt: skip


def _calls_a_day(keys: list[dict[str, Any]], rows: list[tuple[Any, ...]], today: date) -> None:
    """Each key's calls on each of the last 7 days, newest first (§8.3 "Grace": the keys page shows calls a day)."""
    calls: dict[tuple[UUID, date], int] = defaultdict(int)
    for day, key_id, _, n, _ in rows:
        calls[(key_id, day)] += int(n)
    for key in keys:
        key["calls"] = [calls[(key["uuid"], today - timedelta(days=i))] for i in range(_KEY_DAYS)]


async def _common(
    request: Request, conn: psycopg.AsyncConnection[Any], console: Console, who: SessionAccount
) -> dict[str, Any]:
    return {"login": who.login, "suspended": who.suspended, "csrf": _csrf(console, who),
            "banners": await banners(conn, who, _llm(request))}  # fmt: skip


# ---- GET pages ----------------------------------------------------------------------------------------------------


async def _account(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount
) -> Response:
    common = await _common(request, conn, console, who)
    today = await _quotas(conn, console, who)
    return page("account.html", title="Your account", keys=await _keys(conn, who), monitors=await _monitors(conn, who),
                quotas=today["quotas"], resets_at=today["resets_at"], **common)  # fmt: skip


async def _keys_page(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    *, status: int = 200, problem: str | None = None, headers: dict[str, str] | None = None,
) -> Response:  # fmt: skip
    common = await _common(request, conn, console, who)
    today = await _quotas(conn, console, who)
    keys = await _keys(conn, who)
    _calls_a_day(keys, await _usage(conn, who, _KEY_DAYS), today["today"])
    return page("keys.html", status=status, headers=headers, title="API keys", keys=keys, scopes=ALL_SCOPES,
                expiries=_EXPIRY_CHOICES, name_max=NAME_MAX, problem=problem, **common)  # fmt: skip


async def _keys_get(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount
) -> Response:
    return await _keys_page(request, console, conn, who)


async def _usage_page(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount
) -> Response:
    common = await _common(request, conn, console, who)
    today = await _quotas(conn, console, who)
    keys = await _keys(conn, who)
    prefixes = {k["uuid"]: k["prefix"] for k in keys}
    rows = [
        {"day": day.isoformat(), "key": prefixes.get(key_id, "(deleted key)"), "class": cls, "calls": int(calls),
         "units": int(units)}
        for day, key_id, cls, calls, units in await _usage(conn, who, _USAGE_DAYS)
    ]  # fmt: skip
    return page("usage.html", title="Usage", quotas=today["quotas"], resets_at=today["resets_at"], rows=rows,
                keys=keys, days=_USAGE_DAYS, **common)  # fmt: skip


async def _export(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount
) -> Response:
    data = await export_account(conn, who.account_id)
    if data is None:  # pragma: no cover - the session's account is read in the same request
        return _to_signin()
    day = str(data["exported_at"])[:10]
    body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(body, media_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="account-export-{day}.json"', "Cache-Control": "no-store",
    })  # fmt: skip


async def _delete_form(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    *, status: int = 200, problem: str | None = None,
) -> Response:  # fmt: skip
    common = await _common(request, conn, console, who)
    return page("delete.html", status=status, title="Delete your account", problem=problem, **common)


# ---- POST forms ---------------------------------------------------------------------------------------------------


def _created(minted: MintedKey, *, rotated_from: str | None = None) -> Response:
    """The one response that holds the secret (under ``no-store``: ``/account*``)."""
    return page("key_created.html", status=201 if rotated_from is None else 200,
                title="Key rotated" if rotated_from else "Key created", secret=minted.key, prefix=minted.display_prefix,
                scopes=list(minted.scopes), expires=None if minted.expires_at is None else _minute(minted.expires_at),
                rotated_from=rotated_from)  # fmt: skip


def _mint_refused(exc: MintError) -> tuple[int, dict[str, str] | None]:
    if exc.retry_after is not None:
        return 429, {"Retry-After": str(exc.retry_after)}
    return 400, None


async def _create(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    if who.suspended:
        return _read_only()
    name = next((v for k, v in form if k == "name"), "").strip()
    scopes = [v for k, v in form if k == "scope"]
    expiry = next((v for k, v in form if k == "expiry"), "")
    days: int | None = None
    if expiry and expiry != "none":
        if not expiry.isdigit() or int(expiry) not in EXPIRY_DAYS:
            return await _keys_page(request, console, conn, who, status=400, problem="Choose an expiry from the list.")
        days = int(expiry)
    try:
        minted = await mint_key(conn, account_id=who.account_id, name=name, scopes=scopes, expires_days=days,
                                quotas=console.quotas, ip_key=console.ip_key)  # fmt: skip
    except MintError as exc:
        status, headers = _mint_refused(exc)
        return await _keys_page(request, console, conn, who, status=status, problem=str(exc), headers=headers)
    log.info("console key created: %s", minted.display_prefix)
    return _created(minted)


def _key_id(request: Request) -> UUID | None:
    try:
        return parse_id(str(request.path_params["key_id"]), IdPrefix.KEY)
    except InvalidIdError:
        return None


def _record_failed(title: str, state: str) -> Response:
    """§8.3 "Revoke" and §8.11 step 1: a failed safety-record upload aborts the change, and the page says so."""
    return error_page(503, title, f"Its safety record could not be saved, so nothing was changed. {state}; try again "
                                  "in a few minutes.", headers={"Retry-After": "60"})  # fmt: skip


def _no_key() -> Response:
    return error_page(404, "No such key", "This account has no live key with that id.")


async def _rotate(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    if who.suspended:
        return _read_only()
    key_id = _key_id(request)
    if key_id is None:
        return _no_key()
    try:
        minted = await rotate_key(conn, account_id=who.account_id, key_id=key_id, quotas=console.quotas,
                                  ip_key=console.ip_key)  # fmt: skip
    except MintError as exc:
        status, headers = _mint_refused(exc)
        return await _keys_page(request, console, conn, who, status=status, problem=str(exc), headers=headers)
    log.info("console key rotated: successor %s", minted.display_prefix)
    return _created(minted, rotated_from=format_id(IdPrefix.KEY, key_id))


async def _revoke(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    if who.suspended:
        return _read_only()
    key_id = _key_id(request)
    if key_id is None:
        return _no_key()
    try:
        done = await revoke_key(conn, reason="user", actor=DELETION_ACTOR, key_id=key_id, account_id=who.account_id,
                                safety=console.safety)  # fmt: skip
    except SafetyRecordError:
        log.warning("console key revocation rolled back: its safety record could not be saved")
        return _record_failed("The key was not revoked", "The key still works")
    if done is None:
        return _no_key()
    log.info("console key revoked: %s", done.display_prefix)
    return RedirectResponse(_KEYS, status_code=303)


async def _delete(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    typed = next((v for k, v in form if k == "login"), "").strip()
    if typed.casefold() != who.login.casefold():
        return await _delete_form(request, console, conn, who, status=400,
                                  problem="Type your GitHub login exactly as shown to delete the account.")  # fmt: skip
    try:
        deleted = await delete_account(conn, who.account_id, identity_key=console.identity_key, safety=console.safety)
    except SafetyRecordError:
        log.warning("console account deletion rolled back: a safety record could not be saved")
        return _record_failed("The account was not deleted", "The account, its keys and its data are unchanged")
    if deleted is None:  # pragma: no cover - the session's account is read in the same request
        return _to_signin()
    log.info("console account deleted (%d keys revoked)", deleted.keys_revoked)
    return _clear_session(page("deleted.html", title="Account deleted", reopens=_minute(deleted.ban_expires_at)))


async def _signout(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    await end_session(conn, request.cookies.get(SESSION_COOKIE))
    return _to_signin()


async def _revoke_all(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    ended = await end_account_sessions(conn, who.account_id)
    log.info("console sign-out everywhere: %d sessions ended", ended)
    return _to_signin()


# ---- the acceptance page (§8.8; M4b.3) ------------------------------------------------------------------------------


async def _terms_page(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount
) -> Response:
    found = await terms_offer(conn, who.tos_version)
    if found is None:
        return RedirectResponse("/account", status_code=303)
    effective = None if found.effective_at is None else _minute(found.effective_at)
    return page("terms.html", title="Terms of Service", offer=found, effective=effective,
                **await _common(request, conn, console, who))  # fmt: skip


async def _accept(
    request: Request, console: Console, conn: psycopg.AsyncConnection[Any], who: SessionAccount,
    form: list[tuple[str, str]],
) -> Response:  # fmt: skip
    """Accept the version the page offered: the form names it, and a version no longer offered changes nothing."""
    found = await terms_offer(conn, who.tos_version)
    version = next((v for k, v in form if k == "version"), None)
    if found is None or version != found.version:
        return RedirectResponse(TERMS_PATH if found is not None else "/account", status_code=303)
    await conn.execute("UPDATE accounts SET tos_version = %s, tos_accepted_at = now() WHERE account_id = %s",
                       [found.version, who.account_id])  # fmt: skip
    return RedirectResponse("/account", status_code=303)


account = _session_page("account", _account)
keys = _session_page("keys", _keys_get)
usage = _session_page("usage", _usage_page)
export = _session_page("export", _export, gated=False)  # §8.8: export and deletion stay reachable
delete_form = _session_page("delete form", _delete_form, gated=False)
terms = _session_page("terms", _terms_page, gated=False)
create_key = _session_form("key create", _create)
rotate = _session_form("key rotate", _rotate)
revoke = _session_form("key revoke", _revoke)
delete_confirm = _session_form("account delete", _delete, gated=False)
accept_terms = _session_form("terms accept", _accept, gated=False)
signout = _session_form("sign-out", _signout, gated=False)
revoke_all = _session_form("sign out everywhere", _revoke_all, gated=False)
