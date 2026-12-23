"""Process settings read from the environment (spec §11.3 ``es/config/``). Later tickets add their keys here.

The environment carries no secret (invariant I-8; Part 09 §9.8): a setting that would hold one is refused, and
passwords arrive through the secret-file reader that M1.2a adds to this package.

- ``ES_DATABASE_URL`` → ``database_url``: a libpq URI or keyword DSN with no password. Until migration 0002 the M0
  stack connects as ``es_owner`` (Part 03 §3.2.3).
- ``ES_MODE`` → ``mode``: ``production`` (the default), ``test`` or ``drill`` (spec §11.4.5, Part 09 §9.10). In
  ``test`` and ``drill`` no real outbound client is built.
- ``ES_CCNEWS_CONTACT_URL`` → ``ccnews_contact_url``: the contact URL in the CC-NEWS reader's user agent (Part 04
  §4.3: "the contact address is configuration and never in the repository"). An ``https`` URL; optional, but the
  real CC-NEWS client refuses to start without it.
- ``ES_RELEASE`` → ``release``: the release's app image digest, ``sha256:<64 hex>``, which ``/healthz`` reports (Part 09
  §9.9; ``compose.prod.yaml`` passes ``ES_APP_DIGEST``); optional (the local stack has no digest).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from psycopg.conninfo import conninfo_to_dict

__all__ = ["MODES", "Settings", "SettingsError"]

MODES = frozenset({"production", "test", "drill"})


class SettingsError(ValueError):
    """A setting is missing or not allowed."""


def _database_url(environ: Mapping[str, str]) -> str:
    value = environ.get("ES_DATABASE_URL", "").strip()
    if not value:
        raise SettingsError("ES_DATABASE_URL is not set (the database to connect to, without a password)")
    try:
        params = conninfo_to_dict(value)
    except Exception:  # psycopg raises ProgrammingError; its text may echo the value, so it is not repeated
        raise SettingsError("ES_DATABASE_URL is not a valid libpq DSN") from None
    if params.get("password"):
        raise SettingsError("ES_DATABASE_URL carries a password: secrets never travel in the environment (I-8)")
    return value


def _mode(environ: Mapping[str, str]) -> str:
    value = environ.get("ES_MODE", "").strip() or "production"
    if value not in MODES:
        raise SettingsError(f"ES_MODE must be one of {', '.join(sorted(MODES))}")
    return value


def _contact_url(environ: Mapping[str, str]) -> str | None:
    value = environ.get("ES_CCNEWS_CONTACT_URL", "").strip()
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query:
        raise SettingsError("ES_CCNEWS_CONTACT_URL must be an https URL without credentials or a query")
    if any(c.isspace() or c in "()" for c in value):  # it sits inside the user agent's parentheses
        raise SettingsError("ES_CCNEWS_CONTACT_URL may not contain spaces or parentheses")
    return value


_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def _release(environ: Mapping[str, str]) -> str | None:
    value = environ.get("ES_RELEASE", "").strip()
    if value and not _DIGEST.fullmatch(value):
        raise SettingsError("ES_RELEASE must be an image digest, sha256:<64 hex>")
    return value or None


@dataclass(frozen=True)
class Settings:
    database_url: str
    mode: str = "production"
    ccnews_contact_url: str | None = None
    release: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        return cls(
            database_url=_database_url(env), mode=_mode(env), ccnews_contact_url=_contact_url(env),
            release=_release(env),
        )  # fmt: skip
