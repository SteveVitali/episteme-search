"""The headers of every HTML page (spec Part 08 §8.2 "Headers on every HTML page"; REQ-C6-08; M4b.2).

``ApiMiddleware`` passes every response outside ``/v1`` through ``page_headers``: a response whose ``Content-Type`` is
``text/html`` gets the four security headers (a value its handler set is replaced), and a response on a path of §8.2's
``no-store`` list gets ``Cache-Control: no-store`` whatever it set. The console ships no JavaScript, so the policy has
no ``script-src`` at all; a later feature that needs client code takes a nonce-based one, never ``'unsafe-inline'``.
"""

from __future__ import annotations

from typing import Final

__all__ = ["CONTENT_SECURITY_POLICY", "NO_STORE_PREFIXES", "PAGE_HEADERS", "needs_no_store", "page_headers"]

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)
PAGE_HEADERS: Final = (
    ("content-security-policy", CONTENT_SECURITY_POLICY),
    ("referrer-policy", "same-origin"),
    ("x-content-type-options", "nosniff"),
    ("cross-origin-opener-policy", "same-origin"),
)
# §8.2: `no-store` on /account*, /signin, /signup/*, /auth/* and /keys/*.
NO_STORE_PREFIXES: Final = ("/account", "/signup/", "/auth/", "/keys/")
_NO_STORE_EXACT: Final = frozenset({"/signin"})
_OURS: Final = frozenset(name.encode("ascii") for name, _ in PAGE_HEADERS)


def needs_no_store(path: str) -> bool:
    return path in _NO_STORE_EXACT or path.startswith(NO_STORE_PREFIXES)


def page_headers(path: str, raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """``raw`` (lower- or mixed-case ASGI header pairs) with §8.2's page headers applied for ``path``."""
    content_type = next((v for k, v in raw if k.lower() == b"content-type"), b"")
    html = content_type.lower().startswith(b"text/html")
    no_store = needs_no_store(path)
    if not html and not no_store:
        return raw
    out = [
        (k, v) for k, v in raw if not (html and k.lower() in _OURS) and not (no_store and k.lower() == b"cache-control")
    ]
    if html:
        out += [(name.encode("ascii"), value.encode("ascii")) for name, value in PAGE_HEADERS]
    if no_store:
        out.append((b"cache-control", b"no-store"))
    return out
