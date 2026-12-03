"""Process settings read from the environment (spec §11.3 ``es/config/``). Later tickets add their keys here.

The environment carries no secret (invariant I-8; Part 09 §9.8): a setting that would hold one is refused, and
passwords arrive through the secret-file reader that M1.2a adds to this package.

- ``ES_DATABASE_URL`` → ``database_url``: a libpq URI or keyword DSN with no password. Until migration 0002 the M0
  stack connects as ``es_owner`` (Part 03 §3.2.3).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from psycopg.conninfo import conninfo_to_dict

__all__ = ["Settings", "SettingsError"]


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


@dataclass(frozen=True)
class Settings:
    database_url: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        return cls(database_url=_database_url(env))
