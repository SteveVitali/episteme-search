"""§8.2's page headers (REQ-C6-08; M4b.2): the four headers on HTML, ``no-store`` on the listed paths."""

from __future__ import annotations

import pytest

from es.console.headers import CONTENT_SECURITY_POLICY, needs_no_store, page_headers

HTML = [(b"content-type", b"text/html; charset=utf-8")]


def _dict(raw: list[tuple[bytes, bytes]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for k, v in raw:
        out.setdefault(k.decode().lower(), []).append(v.decode())
    return out


def test_html_gets_the_four_headers_and_a_handler_value_is_replaced() -> None:
    got = _dict(page_headers("/legal", [*HTML, (b"Content-Security-Policy", b"script-src *"), (b"x-other", b"1")]))
    assert got["content-security-policy"] == [CONTENT_SECURITY_POLICY]
    assert "script-src" not in CONTENT_SECURITY_POLICY and "unsafe-inline" not in CONTENT_SECURITY_POLICY
    assert got["referrer-policy"] == ["same-origin"] and got["x-content-type-options"] == ["nosniff"]
    assert got["cross-origin-opener-policy"] == ["same-origin"] and got["x-other"] == ["1"]
    assert "cache-control" not in got  # /legal is not on the no-store list


def test_a_non_html_response_off_the_list_is_untouched() -> None:
    raw = [(b"content-type", b"text/css"), (b"cache-control", b"max-age=3600")]
    assert page_headers("/static/console.css", raw) is raw


@pytest.mark.parametrize(
    ("path", "listed"),
    [("/account", True), ("/account/keys", True), ("/signin", True), ("/signup/accept", True),
     ("/auth/github/callback", True), ("/keys/report-leak", True), ("/signin/x", False), ("/signup", False),
     ("/legal", False), ("/", False), ("/static/console.css", False)],
)  # fmt: skip
def test_the_no_store_list(path: str, listed: bool) -> None:
    assert needs_no_store(path) is listed
    got = _dict(page_headers(path, [(b"content-type", b"application/json"), (b"Cache-Control", b"max-age=60")]))
    assert got["cache-control"] == (["no-store"] if listed else ["max-age=60"])
    assert "content-security-policy" not in got  # JSON is not a page
