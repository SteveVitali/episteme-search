"""The console's routes (spec Part 08 §8.9): outside the endpoint registry and the OpenAPI document, so each is a
Starlette ``Route``, not an operation. ``create_app`` mounts them on every application; one without a ``Console``
answers them with the 503 error page (``es.console.signin``). M4b.1 built sign-in and sign-up, M4b.2 the signed-in
console (``es.console.account``), M4b.3 the acceptance page, ``/``, the docs, the changelog and ``/coverage``; M4b.4
adds its pages here.

A console path answers HTML, errors included: ``is_console_path`` is what ``es.api.app`` reads to render a routing
refusal (404, 405) on one of these paths as the HTML error page rather than a problem document. ``CONSOLE_PATHS`` are
the routes' templates.
"""

from __future__ import annotations

import re
from typing import Final

from starlette.routing import Route

from es.console import account
from es.console.coverage import coverage
from es.console.leaks import REPORT_LEAK_PATH, report_leak, report_leak_form
from es.console.legal import LEGAL_ROUTES
from es.console.pages import CSS_PATH, css
from es.console.signin import accept, callback, signin, start

__all__ = ["CONSOLE_PATHS", "console_routes", "is_console_path"]


def console_routes() -> list[Route]:
    start_route = Route("/auth/github/start", start, methods=["GET"])
    callback_route = Route("/auth/github/callback", callback, methods=["GET"])
    for route in (start_route, callback_route):  # GET only: Starlette adds HEAD, which would run their side effects
        assert route.methods is not None  # noqa: S101 -- built with methods
        route.methods.discard("HEAD")
    return [
        Route("/signin", signin, methods=["GET"]),
        start_route,
        callback_route,
        Route("/signup/accept", accept, methods=["POST"]),
        Route(CSS_PATH, css, methods=["GET"]),
        # The signed-in console (M4b.2): GET pages read; every change is a POST behind §8.2's CSRF check.
        Route("/account", account.account, methods=["GET"]),
        Route("/account/keys", account.keys, methods=["GET"]),
        Route("/account/keys", account.create_key, methods=["POST"]),
        Route("/account/keys/{key_id}/rotate", account.rotate, methods=["POST"]),
        Route("/account/keys/{key_id}/revoke", account.revoke, methods=["POST"]),
        Route("/account/usage", account.usage, methods=["GET"]),
        Route("/account/export", account.export, methods=["GET"]),
        Route("/account/delete", account.delete_form, methods=["GET"]),
        Route("/account/delete", account.delete_confirm, methods=["POST"]),
        Route("/signout", account.signout, methods=["POST"]),
        Route("/account/sessions/revoke-all", account.revoke_all, methods=["POST"]),
        # M4b.3: the acceptance page (§8.8).
        Route(account.TERMS_PATH, account.terms, methods=["GET"]),
        Route(account.TERMS_PATH, account.accept_terms, methods=["POST"]),
        # M4b.3: the public pages (§8.9): `/`, the docs and the changelog from the build, and the coverage page.
        *_site_routes(),
        Route("/coverage", coverage, methods=["GET"]),
        # M4b.4: the legal pages (§8.10) and the leak report form (§8.4).
        *LEGAL_ROUTES,
        Route(REPORT_LEAK_PATH, report_leak_form, methods=["GET"]),
        Route(REPORT_LEAK_PATH, report_leak, methods=["POST"]),
    ]


def _site_routes() -> list[Route]:
    from es.console.site import SITE_ROUTES  # noqa: PLC0415 -- the docs build reads CONSOLE_PATHS

    return list(SITE_ROUTES)


CONSOLE_PATHS: Final = frozenset(route.path for route in console_routes())
_PATTERNS: Final = tuple(re.compile(route.path_regex.pattern) for route in console_routes())


def is_console_path(path: str) -> bool:
    """``path`` is one of the console's routes (a template with its parameter filled included)."""
    return path in CONSOLE_PATHS or any(p.match(path) for p in _PATTERNS)
