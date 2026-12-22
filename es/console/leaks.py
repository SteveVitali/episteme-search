"""``/keys/report-leak``: anyone who finds a key reports it (spec Part 08 §8.4; §8.5 "public forms"; REQ-C6-14;
M4b.4).

``GET`` is the form; ``POST`` takes the pasted text (field ``key``, the form's limit of ``FORM_MAX_BYTES``), finds the
keys in it by the regex and checksum (``es.shell.leaks.keys_in``, at most ``MAX_LEAKED_KEYS``), and revokes each live
one with reason ``leak_reported``: possession of the secret is authority enough to kill it. The answer is one fixed
page with status 200, byte for byte the same for a live, dead, malformed or unknown key, and when the database or the
safety record fails (the failure is logged, and the operator's path is RB-6). The POST passes §8.2's checks 1 and 2
(no session, so no token), and the admission chain throttles it with the public forms (``RouteClasses.public_forms``).
"""

from __future__ import annotations

import logging
from typing import Final

import psycopg
from starlette.requests import Request
from starlette.responses import Response

from es.console.account import _read_form
from es.console.pages import error_page, page
from es.console.signin import _console
from es.shell.csrf import check_csrf
from es.shell.keys import secret_sha256
from es.shell.leaks import MAX_LEAKED_KEYS, keys_in
from es.shell.revoke import revoke_key
from es.shell.safety import SafetyRecordError

__all__ = ["REPORT_ACTOR", "REPORT_LEAK_PATH", "report_leak", "report_leak_form"]

log = logging.getLogger("es.console.leaks")

REPORT_LEAK_PATH: Final = "/keys/report-leak"
REPORT_ACTOR: Final = "system:report-leak"


async def report_leak_form(request: Request) -> Response:
    return page("report_leak.html", title="Report a leaked key", received=False)


async def report_leak(request: Request) -> Response:
    console = _console(request)
    if console is None:
        return error_page(503, "Reporting is unavailable", "This page cannot be served right now; try again later.")
    headers = {k.lower(): v for k, v in request.headers.items()}
    failure = check_csrf(headers, None, cookie_key=console.cookie_key, binding=None, origin=console.brand.public_origin)
    if failure is not None:
        return error_page(403, "The form could not be accepted", "Reload the page and try again.")
    form = await _read_form(request)
    if form is None:  # too long or not UTF-8: no key to find, and the same answer as any other report
        return page("report_leak.html", title="Report a leaked key", received=True)
    text = "\n".join(v for k, v in form if k == "key")
    for key in list(dict.fromkeys(keys_in(text)))[:MAX_LEAKED_KEYS]:  # each a transaction: a bounded cost
        try:
            async with console.connection() as conn:
                done = await revoke_key(conn, reason="leak_reported", actor=REPORT_ACTOR,
                                        secret_hash=secret_sha256(key), details={"source": "report-leak"},
                                        safety=console.safety)  # fmt: skip
        except (psycopg.Error, SafetyRecordError) as exc:
            log.error("leak-revocation-failed: report-leak (%s)", type(exc).__name__)
            continue
        if done is not None:
            log.warning("key %s revoked: leak_reported", done.display_prefix)
    return page("report_leak.html", title="Report a leaked key", received=True)
