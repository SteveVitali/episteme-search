"""GitHub OAuth's binding values (spec Part 08 §8.1 ``GET /auth/github/start`` and the callback's step 1; REQ-C6-01).

There is no server-side state table: the ``state`` lives in the ``__Host-es_oauth`` cookie (Lax, 600 s), and the PKCE
verifier is derived from it with ``cookie_key``, so the callback derives it again and nothing is stored.

- ``new_state``: 32 random bytes, base64url without padding.
- ``code_verifier``: ``base64url(HMAC-SHA-256(cookie_key, "pkce|" ‖ state))`` (43 characters, inside RFC 7636's
  43 to 128).
- ``code_challenge``: ``base64url(SHA-256(verifier))``, sent with ``code_challenge_method=S256``.
- ``state_matches``: the callback's constant-time compare of the ``state`` parameter with the cookie.

Rotating ``cookie_key`` breaks only the sign-ins in flight (§8.1's key table).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from typing import Final

__all__ = [
    "OAUTH_COOKIE",
    "OAUTH_COOKIE_MAX_AGE_S",
    "STATE_BYTES",
    "b64url",
    "code_challenge",
    "code_verifier",
    "new_state",
    "state_matches",
]

OAUTH_COOKIE: Final = "__Host-es_oauth"
OAUTH_COOKIE_MAX_AGE_S: Final = 600
STATE_BYTES: Final = 32


def b64url(raw: bytes) -> str:
    """base64url without padding."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def new_state() -> str:
    return b64url(secrets.token_bytes(STATE_BYTES))


def code_verifier(cookie_key: bytes, state: str) -> str:
    if not cookie_key:
        raise ValueError("cookie_key is empty")
    return b64url(hmac.new(cookie_key, b"pkce|" + state.encode("ascii"), hashlib.sha256).digest())


def code_challenge(verifier: str) -> str:
    return b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def state_matches(parameter: str | None, cookie: str | None) -> bool:
    """Step 1: the ``state`` parameter equals the cookie, compared in constant time; both must be present."""
    if not parameter or not cookie:
        return False
    return hmac.compare_digest(parameter.encode("utf-8"), cookie.encode("utf-8"))
