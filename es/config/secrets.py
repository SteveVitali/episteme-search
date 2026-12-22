"""The one in-process secret-file reader (spec Part 09 §9.8 "Delivery"; invariant I-8; manifest Shared decisions).

On the VM, ``es-secrets.service`` writes one file per secret, per ``es-app-keys`` member and per consumer under
``/run/es/secrets/<service>/`` (M4c.3a's host side), and Compose mounts each as a file secret, so inside a container
every secret is one file under ``/run/secrets/`` named as ``SECRET_FILES`` says. A member of ``es-app-keys`` is its
own file (``es-app-keys.ip_key``), never a slice of a bundle, and ``es-db`` holds the password of the reading
service's own role. ``SECRET_FILES`` is the shared path table: M4c.3a's host side writes exactly these names for
exactly these consumers, and a test on each side reads it.

Rules:

- A secret never comes from an environment variable (a lint row, ``secret-env``, fails a read of one); the only
  environment input here is ``ES_SECRETS_DIR``, a directory, which local runs outside a container set.
- ``require(name)`` refuses to start (``SecretMissingError``) when the file is absent or empty, outside
  ``ES_MODE=test``. ``optional(name)`` returns ``None`` instead (the local stack's database trusts loopback and has
  no ``es-db``).
- Under ``ES_MODE=test`` a stand-in answers every name with a fixed synthetic value and never opens a file; the
  values are derived from the name, so they are stable across runs and are no real secret.
- A value is the file's bytes without trailing CR or LF (Secret Manager values are text; an editor's newline is
  not part of the key). Error messages name the secret, never its value or a byte of it.

Every later consumer reads through ``SecretFiles`` and adds no second reader: ``es-voyage`` (M1.5), ``es-anthropic``
(M3.3), the webhook master (M4a.1), ``cursor_key`` (M4a.2), ``es-github-oauth``, ``cookie_key`` and ``identity_key``
(M4b.1), ``es-legal`` (M4b.4), ``probe_key`` (M4c.4b). A lint row, ``secret-reader``, fails any other module that
names ``/run/secrets``.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from psycopg.conninfo import make_conninfo

from es.config.settings import MODES, Settings

__all__ = [
    "CONTAINER_SECRETS_DIR",
    "SECRETS_DIR_ENV",
    "SECRET_FILES",
    "SecretFile",
    "SecretFiles",
    "SecretMissingError",
    "database_conninfo",
    "test_value",
]

CONTAINER_SECRETS_DIR = Path("/run/secrets")  # where Compose mounts file secrets inside a container
SECRETS_DIR_ENV = "ES_SECRETS_DIR"  # a directory, for a local run outside a container; never a secret value


@dataclass(frozen=True)
class SecretFile:
    """One file of the path table: its name inside the container and the services that mount it (§9.8)."""

    name: str
    secret: str  # the Secret Manager secret it comes from
    consumers: tuple[str, ...]


# §9.8's two tables as files. `probe_api_key` lives on the host only (the probe runs there), so no container reads it.
SECRET_FILES: Mapping[str, SecretFile] = {
    f.name: f
    for f in (
        SecretFile("es-anthropic", "es-anthropic", ("api",)),
        SecretFile("es-voyage", "es-voyage", ("api", "worker")),
        SecretFile("es-github-oauth", "es-github-oauth", ("api",)),
        SecretFile("es-db", "es-db", ("db", "migrate", "api", "worker")),  # each service its own role's password
        SecretFile("es-app-keys.cookie_key", "es-app-keys", ("api",)),
        SecretFile("es-app-keys.ip_key", "es-app-keys", ("api",)),
        SecretFile("es-app-keys.identity_key", "es-app-keys", ("api",)),
        SecretFile("es-app-keys.webhook_master", "es-app-keys", ("api", "worker")),
        SecretFile("es-app-keys.cursor_key", "es-app-keys", ("api", "worker")),  # the worker: resume_after (ADR-064)
        SecretFile("es-app-keys.probe_key", "es-app-keys", ("api",)),
        SecretFile("es-legal", "es-legal", ("api",)),  # §8.10's eight placeholder values, JSON (M4b.4, ADR-070)
    )
}


class SecretMissingError(RuntimeError):
    """A required secret file is absent or empty: the process refuses to start."""


def test_value(name: str) -> bytes:
    """The test-mode stand-in's value for ``name``: 64 hex characters derived from the name (no real secret)."""
    return hashlib.sha256(b"es-test-secret:" + name.encode("utf-8")).hexdigest().encode("ascii")


test_value.__test__ = False  # type: ignore[attr-defined]  # a helper, not a pytest test


class SecretFiles:
    """Reads the secret files of one process. ``mode`` is ``Settings.mode``; ``directory`` the mount point."""

    def __init__(self, mode: str, directory: Path = CONTAINER_SECRETS_DIR) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(sorted(MODES))}")
        self.mode = mode
        self.directory = directory

    @classmethod
    def from_settings(cls, settings: Settings, environ: Mapping[str, str] | None = None) -> SecretFiles:
        env = os.environ if environ is None else environ
        directory = env.get(SECRETS_DIR_ENV, "").strip()
        return cls(settings.mode, Path(directory) if directory else CONTAINER_SECRETS_DIR)

    @property
    def stand_in(self) -> bool:
        return self.mode == "test"

    def _read(self, name: str) -> bytes | None:
        if name not in SECRET_FILES:
            raise KeyError(f"{name!r} is not a secret file of the path table (es.config.secrets.SECRET_FILES)")
        if self.stand_in:
            return test_value(name)
        try:
            value = (self.directory / name).read_bytes().rstrip(b"\r\n")
        except FileNotFoundError:
            return None
        return value or None

    def path(self, name: str) -> Path:
        """Where ``name``'s file is read from (the real-client rule checks that it exists; its value is not read)."""
        if name not in SECRET_FILES:
            raise KeyError(f"{name!r} is not a secret file of the path table (es.config.secrets.SECRET_FILES)")
        return self.directory / name

    def require(self, name: str) -> bytes:
        """The secret's value; ``SecretMissingError`` when its file is absent or empty (a start-up refusal)."""
        value = self._read(name)
        if value is None:
            raise SecretMissingError(
                f"secret file {name} is missing or empty under {self.directory} (ES_MODE={self.mode}); "
                "it is delivered as a Compose file secret (Part 09 §9.8)"
            )
        return value

    def optional(self, name: str) -> bytes | None:
        """The secret's value, or ``None`` when its file is absent or empty."""
        return self._read(name)


def database_conninfo(settings: Settings, files: SecretFiles | None = None) -> str:
    """``settings.database_url`` with the reading service's own role password from ``es-db`` when that file exists
    (production); unchanged without one (the local stack's database trusts its private network). The result holds a
    password: it is passed to libpq and never logged."""
    files = files or SecretFiles.from_settings(settings)
    password = files.optional("es-db")
    if password is None:
        return settings.database_url
    return make_conninfo(settings.database_url, password=password.decode("utf-8"))
