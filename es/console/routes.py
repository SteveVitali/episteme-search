"""The console's routes (spec Part 08 §8.9): outside the endpoint registry and the OpenAPI document, so each is a
Starlette ``Route``, not an operation. ``create_app`` mounts them on every application; one without a ``Console``
answers them with the 503 error page (``es.console.signin``). M4b.2 to M4b.4 add their pages here.

A console path answers HTML, errors included: ``CONSOLE_PATHS`` is what ``es.api.app`` reads to render a routing
refusal (404, 405) on one of these paths as the HTML error page rather than a problem document.
"""

from __future__ import annotations

from typing import Final

from starlette.routing import Route

from es.console.pages import CSS_PATH, css
from es.console.signin import accept, callback, signin, start

__all__ = ["CONSOLE_PATHS", "console_routes"]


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
    ]


CONSOLE_PATHS: Final = frozenset(route.path for route in console_routes())
