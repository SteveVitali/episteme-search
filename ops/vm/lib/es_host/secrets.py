"""``es-secrets``: the host side of Part 09 §9.8 "Delivery" (REQ-D1-15; I-8).

At boot and on ``systemctl reload es-secrets``, as es-vm@, read the ``latest`` version of each secret and write
``/run/es/secrets/<consumer>/<file>`` (``/run`` is tmpfs): one file per secret, ``es-app-keys`` member and consumer,
mode 0400, owned by the uid of the container that reads it. ``compose.prod.yaml`` mounts each as a Compose file secret
under the file's name, so inside the container it is ``/run/secrets/<file>``, where M1.2a's reader
(``es.config.secrets``) opens it. ``HOST_FILES`` is this side of the shared path table: its container rows equal
``es.config.secrets.SECRET_FILES`` (a test on each side reads both), and ``host`` rows are the probe's own.

- ``es-app-keys`` and ``es-db`` are JSON objects. A member of ``es-app-keys`` is its own file
  (``es-app-keys.ip_key`` holds the member ``ip_key``); ``es-db`` holds the three role passwords by role name, and
  each consumer's ``es-db`` file is its own role's (``db`` and ``migrate``: ``es_owner``; ``api``: ``es_api``;
  ``worker``: ``es_worker``). Every other secret is written as stored.
- A secret without an enabled version, or a member not set (``probe_api_key`` until the operator's account exists),
  writes an empty file: the reader treats empty as absent, so a required file refuses the start by name and an
  optional one (``es-github-oauth``) stays off, while Compose always finds its file.
- Each file is replaced atomically. Output names files, never a value or a byte of one.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "CONSUMER_UID",
    "HOST_FILES",
    "ROLE_OF",
    "RUN_DIR",
    "Planned",
    "SecretError",
    "plan",
    "replace_file",
    "write",
]

RUN_DIR = Path("/run/es")
APP_UID = 10001  # the app image's `es` user (Dockerfile)
DB_UID = 999  # the db image's `postgres` user (the pgvector image's base)
CONSUMER_UID = {"db": DB_UID, "migrate": APP_UID, "api": APP_UID, "worker": APP_UID, "host": 0}
ROLE_OF = {"db": "es_owner", "migrate": "es_owner", "api": "es_api", "worker": "es_worker"}

# §9.8's two tables as files: name -> consumers. `host` is the VM itself (the probe, §9.9).
HOST_FILES: Mapping[str, tuple[str, ...]] = {
    "es-anthropic": ("api",),
    "es-voyage": ("api", "worker"),
    "es-github-oauth": ("api",),
    "es-db": ("db", "migrate", "api", "worker"),
    "es-app-keys.cookie_key": ("api",),
    "es-app-keys.ip_key": ("api",),
    "es-app-keys.identity_key": ("api",),
    "es-app-keys.webhook_master": ("api", "worker"),
    "es-app-keys.cursor_key": ("api", "worker"),  # the worker seals resume_after (ADR-064; D-M4a.4-2)
    "es-app-keys.probe_key": ("api", "host"),
    "es-app-keys.probe_api_key": ("host",),
    "es-legal": ("api",),
}


class SecretError(ValueError):
    """A stored secret is not the shape its files need. The message names the secret, never its content."""


@dataclass(frozen=True)
class Planned:
    consumer: str
    name: str  # the file's name, inside the container too
    secret: str  # the Secret Manager secret it comes from
    member: str | None  # the JSON member, for es-app-keys and es-db

    def path(self, run_dir: Path = RUN_DIR) -> Path:
        return run_dir / "secrets" / self.consumer / self.name

    @property
    def uid(self) -> int:
        return CONSUMER_UID[self.consumer]


def plan() -> Iterator[Planned]:
    for name, consumers in HOST_FILES.items():
        secret, _, member = name.partition(".")
        for consumer in consumers:
            role = ROLE_OF[consumer] if secret == "es-db" else None  # noqa: S105 -- a secret's name, not a value
            yield Planned(consumer, name, secret, role or member or None)


def _member(secret: str, payload: bytes, member: str) -> bytes:
    try:
        body = json.loads(payload)
    except ValueError:
        raise SecretError(f"{secret} is not a JSON object") from None
    if not isinstance(body, dict):
        raise SecretError(f"{secret} is not a JSON object")
    value = body.get(member)
    if value is None or value == "":
        return b""
    if not isinstance(value, str):
        raise SecretError(f"{secret}: member {member} is not a string")
    return value.encode("utf-8")


def replace_file(path: Path, value: bytes, uid: int, dir_mode: int = 0o700) -> None:
    """Write ``path`` (mode 0400, owned by ``uid`` when run as root) by an atomic rename; its directory gets
    ``dir_mode`` (0700: Compose mounts the file itself; 0755 where a container mounts the directory)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(dir_mode)
    temporary = path.with_name(f".{path.name}.new")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    try:
        os.write(fd, value)
        os.fsync(fd)
        if os.geteuid() == 0:
            os.fchown(fd, uid, uid)
    finally:
        os.close(fd)
    temporary.replace(path)


def write(latest: Callable[[str], bytes | None], run_dir: Path = RUN_DIR) -> list[str]:
    """Write every planned file from ``latest(secret)`` (the payload, or None without a version); a line per file.
    Every secret is fetched and every member checked first, so a failed fetch or a malformed bundle writes nothing
    and the files of the last good run stay as they were."""
    payloads: dict[str, bytes | None] = {}
    values = []
    for item in plan():
        if item.secret not in payloads:
            payloads[item.secret] = latest(item.secret)
        payload = payloads[item.secret]
        value = (
            b"" if payload is None else payload if item.member is None else _member(item.secret, payload, item.member)
        )
        values.append((item, value))
    report = []
    for item, value in values:
        replace_file(item.path(run_dir), value, item.uid)
        report.append(f"es-secrets: {item.consumer}/{item.name} {'written' if value else 'empty'}")
    return report


def main() -> int:  # pragma: no cover - the VM's entry (es-secrets.service)
    from es_host.google import GoogleError, Session  # noqa: PLC0415

    try:
        session = Session.from_metadata()
        for line in write(session.latest_secret):
            print(line, flush=True)
    except (GoogleError, SecretError, OSError, KeyError, ValueError) as exc:  # a malformed reply too: no traceback
        print(f"es-secrets: failed: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0
