"""Webhook-secret primitives (spec Part 07 §7.5 "Secrets and signatures", Part 01 §1.8, §1.12.1; Part 09 §9.8;
REQ-B1-30, REQ-C5-10's derivation half; I-8; ADR-061).

- **The secret** is ``"whs_" ‖ base64url_nopad(HMAC-SHA256(master, "whs:" ‖ mon_<uuid> ‖ ":" ‖ version))``: 47
  characters, derived on demand and never stored; ``secret_prefix`` is its first 8 characters. A database copy leaks
  no secret, and the version lets one monitor rotate alone.
- **The signing set** at an instant: the current version's secret, then version - 1's while ``prev_secret_valid_until``
  is later than that instant (24 h after a rotation). The previous version is always ``secret_version - 1``, so after a
  second rotation inside the overlap only the last two sign (O1).
- **``v1``** is the lowercase hex HMAC-SHA256 keyed by the secret string's UTF-8 bytes over ``"<t>.<raw body>"``. The
  ``Episteme-Signature`` header that carries it is M4a.4's.
- **The master** is the ``es-app-keys`` member file ``es-app-keys.webhook_master``, read through the one secret-file
  reader (``es.config.secrets``); its bytes are the HMAC key, as ``ip_key``'s are. It never reaches a log, a table or
  an environment variable.
- **Replay** (§1.8): a stored EP-08 or EP-14 response holds ``webhook_secret: null`` and the version; ``rederiver``
  derives it again from the stored body's ``data.monitor_id``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from es.config.secrets import SecretFiles
from es.ids import IdPrefix, format_id, parse_id

__all__ = [
    "MASTER_FILE",
    "PREFIX_CHARS",
    "SECRET_CHARS",
    "load_master",
    "rederiver",
    "secret_for",
    "secret_prefix",
    "signature_v1",
    "signing_secrets",
]

MASTER_FILE = "es-app-keys.webhook_master"  # §9.8's member, mounted in api and worker
SECRET_CHARS = 47  # "whs_" and 43 base64url characters
PREFIX_CHARS = 8


def secret_for(master: bytes, monitor_id: UUID, version: int) -> str:
    """§7.5's secret of ``monitor_id`` at ``version`` (from 1)."""
    if version < 1:
        raise ValueError("a secret version counts from 1")
    message = f"whs:{format_id(IdPrefix.MONITOR, monitor_id)}:{version}".encode()
    digest = hmac.new(master, message, hashlib.sha256).digest()
    return "whs_" + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def secret_prefix(secret: str) -> str:
    return secret[:PREFIX_CHARS]


def signature_v1(secret: str, t: int, body: bytes) -> str:
    """The ``v1`` value for an attempt sent at unix second ``t`` with the raw ``body``."""
    return hmac.new(secret.encode("utf-8"), f"{t}.".encode("ascii") + body, hashlib.sha256).hexdigest()


def signing_secrets(
    master: bytes, monitor_id: UUID, version: int | None, prev_valid_until: datetime | None, at: datetime
) -> list[str]:
    """The secrets that sign at ``at``: none for a monitor without a secret, else the current one first and, inside
    the overlap, version - 1's."""
    if version is None:
        return []
    found = [secret_for(master, monitor_id, version)]
    if version > 1 and prev_valid_until is not None and at < prev_valid_until:
        found.append(secret_for(master, monitor_id, version - 1))
    return found


def load_master(files: SecretFiles) -> bytes:
    """The webhook master; ``SecretMissingError`` when its file is absent (the api and the worker refuse to start)."""
    return files.require(MASTER_FILE)


def rederiver(master: bytes) -> Callable[[dict[str, Any], int], Awaitable[str]]:
    """The idempotency store's hook (``es.shell.idempotency.SecretRederiver``): the stored body of EP-08 or EP-14 names
    its monitor in ``data.monitor_id``."""

    async def rederive(body: dict[str, Any], version: int) -> str:
        return secret_for(master, parse_id(body["data"]["monitor_id"], IdPrefix.MONITOR), version)

    return rederive
