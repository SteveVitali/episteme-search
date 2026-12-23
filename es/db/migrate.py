"""The migration runner (spec Part 03 §3.2.2; REQ-C1-03, REQ-F2-01, REQ-E1-18).

1. Migration 0001 is ``docs/design/schema/0001_init.sql`` byte for byte (a unit test compares the SHA-256 of both).
2. ``migrate`` runs as the superuser owner ``es_owner`` and takes ``pg_advisory_lock`` on ``LOCK_KEY``; a second
   runner waits for the first.
3. It lists ``migrations/NNNN_<name>.sql`` in order. A gap in the numbers, or an applied version whose SHA-256 differs
   from ``schema_migrations.checksum``, fails the run. An absent ``schema_migrations`` table means nothing is applied.
4. Each unapplied file runs in one transaction together with its ``schema_migrations`` row. The files contain no
   transaction control (the migration lint checks it). 0001 refuses to run twice; skipping it is the runner's job.
5. The lock is released; ``es.ops.migrate_and_gate`` runs the gate (M4c.5b) and the policy seed after it.

``pending`` reads which files a run would apply, under the same checks and without applying any: ``es-deploy`` asks it
before step 4 whether a user-state copy is due (Part 09 §9.9; ``migrate_and_gate --pending``).

A database *ahead* of this code (an applied version above the newest file) is accepted and reported: a rollback runs
the previous release's ``migrate`` against a schema its successor expanded, and migrations are never reversed
(Part 09 §9.9). The runner reads no clock; ``applied_at`` is the database's ``now()``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg

__all__ = [
    "LOCK_KEY",
    "MIGRATIONS_DIR",
    "OWNER",
    "Migration",
    "MigrationError",
    "MigrationResult",
    "discover",
    "migrate",
    "pending",
]

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
# The one constant advisory-lock key of §3.2.2: the ASCII bytes of "es.migr" as a signed 64-bit integer.
LOCK_KEY = int.from_bytes(b"es.migr", "big")
# The superuser owner that runs the migrations and owns every object (§3.2.2 step 2, §3.2.3).
OWNER = "es_owner"
FILE_NAME = re.compile(r"^(?P<version>\d{4})_[a-z0-9][a-z0-9_]*\.sql$")


class MigrationError(RuntimeError):
    """The runner refused to go on: a gap, an edited applied file, a bad file name, or not the superuser owner."""


@dataclass(frozen=True)
class Migration:
    version: int
    path: Path
    sql: str
    checksum: bytes  # SHA-256 of the file's bytes

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class MigrationResult:
    applied: tuple[int, ...]  # versions applied by this run, in order
    current: int  # the newest applied version after the run (0 when none)
    ahead: tuple[int, ...]  # applied versions newer than every file (a rollback's view)


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """The migration files in version order. Refuses a ``.sql`` file outside the ``NNNN_<name>.sql`` form, a duplicate
    number, and a gap (the numbers run 0001, 0002, ... with none missing)."""
    found: dict[int, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = FILE_NAME.match(path.name)
        if match is None:
            raise MigrationError(f"{path.name}: a migration is named NNNN_<lowercase_name>.sql")
        version = int(match.group("version"))
        if version in found:
            raise MigrationError(f"{path.name}: version {version:04d} is taken by {found[version].name}")
        data = path.read_bytes()
        found[version] = Migration(version, path, data.decode("utf-8"), hashlib.sha256(data).digest())
    versions = sorted(found)
    expected = list(range(1, len(versions) + 1))
    if versions != expected:
        missing = sorted(set(range(1, max(versions, default=0) + 1)) - set(versions))
        raise MigrationError(f"a gap in the migration numbers: missing {', '.join(f'{v:04d}' for v in missing)}")
    return [found[v] for v in versions]


def _applied(conn: psycopg.Connection[tuple[object, ...]]) -> dict[int, bytes]:
    row = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()
    if row is None or not row[0]:
        return {}
    rows = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
    return {cast(int, version): bytes(cast(bytes, checksum)) for version, checksum in rows}


def _check(migrations: Sequence[Migration], applied: dict[int, bytes]) -> tuple[list[Migration], tuple[int, ...]]:
    by_version = {m.version: m for m in migrations}
    for version, checksum in sorted(applied.items()):
        migration = by_version.get(version)
        if migration is not None and migration.checksum != checksum:
            raise MigrationError(
                f"{migration.name} was edited after it was applied: its SHA-256 differs from schema_migrations "
                "(an applied file never changes; a wrong migration is followed by a later one)"
            )
    pending = [m for m in migrations if m.version not in applied]
    newest_file = migrations[-1].version if migrations else 0
    ahead = tuple(v for v in sorted(applied) if v > newest_file)
    if pending and applied and pending[0].version < max(applied):
        raise MigrationError(
            f"{pending[0].name} is not applied but version {max(applied):04d} is: migrations apply in order"
        )
    return pending, ahead


def pending(conn: psycopg.Connection[tuple[object, ...]], directory: Path = MIGRATIONS_DIR) -> tuple[int, ...]:
    """The versions a ``migrate`` run would apply now, in order, under its checks (an edited applied file or an
    out-of-order gap raises ``MigrationError``); nothing is applied and no lock is taken."""
    migrations, _ = _check(discover(directory), _applied(conn))
    return tuple(m.version for m in migrations)


def migrate(
    conn: psycopg.Connection[tuple[object, ...]], directory: Path = MIGRATIONS_DIR, *, owner: str = OWNER
) -> MigrationResult:
    """Apply every pending migration under the advisory lock, each in its own transaction with its
    ``schema_migrations`` row. ``conn`` must be an autocommit connection of ``owner``, a superuser, so that role owns
    every object the migrations create."""
    if not conn.autocommit:
        raise MigrationError("migrate needs an autocommit connection: it opens one transaction per file")
    migrations = discover(directory)
    row = conn.execute("SELECT current_user::text, rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
    if row is None or row[0] != owner or row[1] is not True:
        role = row[0] if row is not None else "?"
        raise MigrationError(
            f"migrate runs as the superuser owner {owner} (Part 03 §3.2.2, §3.2.3), not as {role}: "
            "the role that migrates owns every object"
        )
    conn.execute("SELECT pg_advisory_lock(%s)", [LOCK_KEY])
    try:
        pending, ahead = _check(migrations, _applied(conn))
        for migration in pending:
            with conn.transaction():
                conn.execute(migration.sql.encode("utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                    [migration.version, migration.checksum],
                )
            # A file's session-level SET outlives its COMMIT; the next file and the seed start from the defaults.
            # (RESET ALL keeps the advisory lock, which DISCARD ALL would release.)
            conn.execute("RESET ALL")
        row = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()
    finally:
        if not conn.closed:  # a broken connection has lost the session lock already; keep the first error
            conn.execute("SELECT pg_advisory_unlock(%s)", [LOCK_KEY])
    current = cast(int, row[0]) if row is not None and row[0] is not None else 0
    return MigrationResult(applied=tuple(m.version for m in pending), current=current, ahead=ahead)
