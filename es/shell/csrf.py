"""The CSRF check of every console POST (spec Part 08 §8.2 "CSRF"; REQ-C6-07's function, applied here to
``/signup/accept``; M4b.2 applies it to every other POST).

In this order; a failure is a 403 page and changes nothing:

1. ``Sec-Fetch-Site``, when present, is ``same-origin``.
2. When it is absent, ``Origin`` is the public origin (``config/brand.toml``); when ``Origin`` is absent too,
   ``Referer`` starts with that origin followed by ``/``. With none of the three headers the request is refused.
3. The hidden field equals the first 32 characters of ``base64url(HMAC-SHA-256(cookie_key, "csrf|" ‖ binding))``,
   compared in constant time. The binding is the session's ``session_hash`` (32 bytes), or, on the sign-up form, the
   ``__Host-es_signup`` nonce. The one form with neither (``/keys/report-leak``) passes ``binding=None`` and relies
   on checks 1 and 2.

``csrf_token`` is the value a page puts in its hidden field (``CSRF_FIELD``).
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from es.shell.oauth import b64url

__all__ = ["CSRF_FIELD", "TOKEN_CHARS", "CsrfFailure", "check_csrf", "csrf_token"]

CSRF_FIELD: Final = "csrf"
TOKEN_CHARS: Final = 32


class CsrfFailure(StrEnum):
    """Which check refused: logged by its name, never with a header's value."""

    FETCH_SITE = "sec-fetch-site"
    ORIGIN = "origin"
    REFERER = "referer"
    NO_HEADER = "no-origin-header"
    TOKEN = "token"  # noqa: S105 -- a check's name, not a credential


def csrf_token(cookie_key: bytes, binding: bytes) -> str:
    if not cookie_key:
        raise ValueError("cookie_key is empty")
    return b64url(hmac.new(cookie_key, b"csrf|" + binding, hashlib.sha256).digest())[:TOKEN_CHARS]


def check_csrf(  # noqa: PLR0911 -- one return per check, in §8.2's order
    headers: Mapping[str, str], field: str | None, *, cookie_key: bytes, binding: bytes | None, origin: str
) -> CsrfFailure | None:
    """``None`` when the POST passes §8.2's three checks; otherwise the first check that refused. ``headers`` has
    lower-case names; ``origin`` is the public origin (no trailing slash)."""
    site = headers.get("sec-fetch-site")
    if site is not None:
        if site != "same-origin":
            return CsrfFailure.FETCH_SITE
    elif (sent := headers.get("origin")) is not None:
        if sent != origin:
            return CsrfFailure.ORIGIN
    elif (referer := headers.get("referer")) is not None:
        if not referer.startswith(origin + "/"):
            return CsrfFailure.REFERER
    else:
        return CsrfFailure.NO_HEADER
    if binding is None:
        return None
    expected = csrf_token(cookie_key, binding)
    if field is None or not hmac.compare_digest(field.encode("utf-8"), expected.encode("ascii")):
        return CsrfFailure.TOKEN
    return None
