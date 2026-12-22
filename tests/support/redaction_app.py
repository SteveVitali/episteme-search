"""A test-only application for the log-output test of REQ-C6-15 (``tests/unit/test_redaction.py``): the API's fixture
application with the api process's own logging (``es.api.API_LOG_FORMAT`` through ``configure_logging``), plus routes
that put a request's URL and headers into a log line and into an unhandled exception, as a careless handler or a
library would. ``python -m es.api``'s uvicorn log configuration is applied by the test's runner.
"""

from __future__ import annotations

import logging

from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from es.api import API_LOG_FORMAT
from es.shell.redaction import configure_logging
from tests.support.api import fixture_app

configure_logging(API_LOG_FORMAT)
log = logging.getLogger("es.test.redaction")

app = fixture_app(mode="production")


async def echo(request: Request) -> PlainTextResponse:
    log.warning("request %s with headers %s", request.url, dict(request.headers))
    log.warning("raw headers %r", request.scope["headers"])
    return PlainTextResponse("ok")


async def callback(request: Request) -> PlainTextResponse:
    raise RuntimeError(f"sign-in failed for {request.url}")


app.add_route("/echo", echo, methods=["GET"])
# Ahead of the console's own callback (M4b.1), which this stand-in replaces: it fails the way a careless handler would.
app.router.routes.insert(0, Route("/auth/github/callback", callback, methods=["GET"]))
