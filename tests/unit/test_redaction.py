"""Log redaction (spec Part 08 §8.4 "Log redaction"; REQ-C6-15; I-8, I-9; M1.2b AC-4's log leg).

The end-to-end leg runs the api's logging as deployed: uvicorn in a child process with ``python -m es.api``'s log
configuration (``uvicorn_log_config``) serving an application that logs the way the api process does
(``configure_logging(API_LOG_FORMAT)``), on loopback. A canary key and an OAuth ``code`` sent in the query, the headers
and the OAuth callback must be absent from everything the process writes, while their redacted forms are present (the
positive control: the log lines were written). REQ-C6-15's journald case is §11.1's, closed at M4c.3a.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import subprocess
import sys
import time
from typing import Any

import httpx
import pytest

from es.api.__main__ import uvicorn_log_config, uvicorn_options
from es.shell.keys import display_prefix, generate_key
from es.shell.redaction import REDACTED, RedactionFilter, configure_logging, install_redaction, redact
from tests.support.pins import REPO_ROOT

KEY = generate_key()


# ---- the rules ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["api_key", "apikey", "access_token", "token", "key", "code", "state", "KEY"])
def test_credential_query_values_are_replaced(name: str) -> None:
    out = redact(f"GET /v1/x?q=fine&{name}=s3cr3t-value&page=2 200")
    assert "s3cr3t-value" not in out and f"{name}={REDACTED}" in out and "q=fine" in out and "page=2" in out


def test_other_parameters_and_lookalike_names_are_kept() -> None:
    kept = "/x?monkey=1&keys=2&codec=3&statement=4&secret_key=5"
    assert redact(kept) == kept
    assert redact("{'cookie': 'x', 'accept': '*/*'}") == f"{{'cookie': '{REDACTED}', 'accept': '*/*'}}"


def test_a_key_anywhere_is_replaced_by_its_display_prefix() -> None:
    for text in (f"/v1/x?q={KEY}", f"failed for {KEY}.", f"body {{'k': '{KEY}'}}"):
        out = redact(text)
        assert KEY not in out and KEY[4:47] not in out and display_prefix(KEY) in out


@pytest.mark.parametrize(
    "text",
    [
        f"/v1/x?q=Bearer%20{KEY}",  # glued to a percent-encoded separator
        f"/v1/x?r=%3Fapi_key%3D{KEY}",
        f"{KEY}_tail",  # glued to a word character
        f"esk%5F{KEY[4:]}",  # its underscore percent-encoded
    ],
    ids=["percent-encoded separator", "nested query", "word character", "percent-encoded underscore"],
)
def test_a_key_glued_to_other_text_is_still_replaced(text: str) -> None:
    out = redact(text)
    assert KEY[4:] not in out and display_prefix(KEY) in out


@pytest.mark.parametrize(
    "text",
    [
        "QueryParams('code=abc123&state=xyz789')",  # a bare query: the first parameter has no "?" before it
        "query=code=abc123&state=xyz789",
        "{'code': 'abc123', 'state': 'xyz789'}",  # request.query_params as a mapping
        "[('code', 'abc123'), ('state', 'xyz789')]",  # ... and as pairs
    ],
)
def test_the_oauth_code_and_state_are_replaced_in_every_query_form(text: str) -> None:
    out = redact(text)
    assert "abc123" not in out and "xyz789" not in out and REDACTED in out


def test_the_oauth_callback_is_logged_without_its_query() -> None:
    out = redact("GET http://h/auth/github/callback?code=abc123&state=xyz789 failed")
    assert out == "GET http://h/auth/github/callback failed"


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer opaque-token-1",
        "authorization=Basic opaque-token-1",
        "{'authorization': 'Bearer opaque-token-1', 'accept': '*/*'}",
        '{"Cookie": "__Host-es_session=opaque-token-1"}',
        "[(b'cookie', b'__Host-es_session=opaque-token-1'), (b'accept', b'*/*')]",
        "Set-Cookie: __Host-es_session=opaque-token-1; Secure",
        "Proxy-Authorization: Basic opaque-token-1",
        'Cookie: a="x"; __Host-es_session=opaque-token-1',  # a quote inside the value does not end it
        "{'cookie': \"a='x'; __Host-es_session=opaque-token-1\", 'accept': '*/*'}",
        "{'authorization': 'Bearer opaque-token-1\\' tail'}",  # an escaped quote
    ],
)
def test_authorization_and_cookie_values_are_never_logged(text: str) -> None:
    out = redact(text)
    assert "opaque-token-1" not in out and REDACTED in out


def _record(msg: str, *args: Any, name: str = "es.test", exc: BaseException | None = None) -> logging.LogRecord:
    exc_info = (type(exc), exc, exc.__traceback__) if exc is not None else None
    return logging.LogRecord(name, logging.ERROR, __file__, 1, msg, args or None, exc_info)


def test_the_filter_redacts_arguments_exceptions_and_stacks() -> None:
    try:
        raise ValueError(f"bad request /v1/x?key={KEY}")
    except ValueError as caught:
        record = _record("headers %s", {"authorization": f"Bearer {KEY}"}, exc=caught)
    record.stack_info = f"stack with {KEY}"
    assert RedactionFilter().filter(record) is True
    text = logging.Formatter().format(record)
    assert KEY not in text and display_prefix(KEY) in text and "ValueError" in text
    assert RedactionFilter().filter(record) is True  # idempotent


def test_uvicorns_access_records_keep_their_argument_shape() -> None:
    record = _record('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", f"/v1/x?key={KEY}", "1.1", 200,
                     name="uvicorn.access")  # fmt: skip
    RedactionFilter().filter(record)
    assert isinstance(record.args, tuple) and len(record.args) == 5
    assert record.args[2] == f"/v1/x?key={REDACTED}"


def test_install_redaction_is_idempotent_and_configure_logging_installs_it() -> None:
    handler = install_redaction(install_redaction(logging.StreamHandler()))
    assert sum(isinstance(f, RedactionFilter) for f in handler.filters) == 1
    root = logging.getLogger()
    kept = list(root.handlers)
    root.handlers.clear()
    try:
        configured = configure_logging("%(message)s")
        assert any(isinstance(f, RedactionFilter) for f in configured.filters)
    finally:
        root.handlers[:] = kept


def test_uvicorns_handlers_carry_the_filter_in_the_start_command() -> None:
    config = uvicorn_options()["log_config"]
    assert config == uvicorn_log_config()
    assert isinstance(config, dict)
    assert all(h.get("filters") == ["redact"] for h in config["handlers"].values())
    assert config["filters"]["redact"]["()"] == "es.shell.redaction.RedactionFilter"


# ---- the application's log output (AC-4) ----------------------------------------------------------------------------

_SERVE = """
import sys, uvicorn
from es.api.__main__ import uvicorn_log_config
uvicorn.run("tests.support.redaction_app:app", host="127.0.0.1", port=int(sys.argv[1]), loop="asyncio",
            access_log=False, log_config=uvicorn_log_config())
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_ready(base: str, server: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise AssertionError(f"the server exited: {server.communicate()}")
        try:
            httpx.get(f"{base}/v1/versions", timeout=1)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    raise AssertionError("the server did not start")


def test_a_canary_key_and_an_oauth_code_are_absent_from_the_applications_log_output() -> None:
    code, state = f"oauthcode{secrets.token_hex(8)}", f"oauthstate{secrets.token_hex(8)}"
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "ES_MODE": "test", "PYTHONPATH": str(REPO_ROOT)}
    server = subprocess.Popen(
        [sys.executable, "-c", _SERVE, str(port)], cwd=REPO_ROOT, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        _wait_ready(base, server)
        headers = {"Authorization": f"Bearer {KEY}", "Cookie": f"__Host-es_session={KEY}"}
        assert (
            httpx.get(
                f"{base}/echo?api_key={KEY}&code={code}&state={state}&q=fine&note={KEY}", headers=headers
            ).status_code
            == 200
        )
        assert httpx.get(f"{base}/auth/github/callback?code={code}&state={state}").status_code == 500
        assert httpx.get(f"{base}/v1/documents/doc_x?key={KEY}", headers=headers).status_code == 400
    finally:
        server.terminate()
        out, err = server.communicate(timeout=30)
    written = out + err
    assert "Exception in ASGI application" in written and "sign-in failed for" in written  # the error report
    assert "request http://127.0.0.1" in written and "q=fine" in written  # the echo line was written
    assert display_prefix(KEY) in written and REDACTED in written  # in its redacted form
    for secret in (KEY, KEY[4:], code, state):
        assert secret not in written
