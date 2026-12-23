"""``python -m es.ops.migrate_and_gate``: the one-shot ``migrate`` service (spec Part 03 §3.1, §3.2.2, §3.2.4).

The entry runs its steps in order and stops at the first failure with a non-zero exit, so ``api`` and ``worker``
(which start after ``migrate`` exits 0) never run against a half-prepared database:

1. ``migrate`` — the runner of ``es.db.migrate`` (advisory lock, one transaction per pending file);
2. ``seed`` — ``config/policy_defaults.toml`` into ``policy_config`` (never overwriting an operator's value), and the
   launch embedding space of Part 05 §5.3.1 (``space_id`` 1, ``active``; a stored row with another digest fails);
3. ``window`` — ``search_window()`` is not NULL (REQ-F2-17, §3.5.3; ``es.db.window``): with ``window_days`` missing
   after the seed, reads would show nothing and retention would delete nothing, so the entry fails and the API and
   worker do not start.

M4c.5b inserts the restore gate of §3.11 between them: the seed runs after any user-state restore, because seeding
before a restore loses the operator's policy (§3.2.4). It connects with ``Settings.database_url`` as the superuser
owner ``es_owner`` (§3.2.3), with that role's password from its ``es-db`` file in production (Part 09 §9.8).
``prepare`` is the step sequence itself; the database test harness builds its template through it, so a template is
prepared exactly as a deployed database is.

``--pending`` applies nothing: it prints ``migrate_and_gate: pending: <NNNN …>`` (or ``none``) and exits 0.
``es-deploy`` runs it with the new release's image before step 4, which makes a user-state copy only when migrations
are pending (Part 09 §9.9).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg

from es.config.policy import POLICY_DEFAULTS, load_policy_defaults, seed_policy
from es.config.secrets import database_conninfo
from es.config.settings import Settings, SettingsError
from es.db.migrate import MIGRATIONS_DIR, MigrationError, migrate, pending
from es.db.window import require_window_sync
from es.ingest.embed import seed_space_sync

__all__ = ["STEPS", "Inputs", "main", "prepare"]

type Conn = psycopg.Connection[tuple[object, ...]]


@dataclass(frozen=True)
class Inputs:
    """What the steps read: the shipped files by default; the test harness passes copies."""

    migrations_dir: Path = MIGRATIONS_DIR
    policy_defaults: Path = POLICY_DEFAULTS


def _migrate(conn: Conn, inputs: Inputs) -> str:
    result = migrate(conn, inputs.migrations_dir)
    applied = ", ".join(f"{v:04d}" for v in result.applied) or "none pending"
    summary = f"applied {applied}; schema at {result.current:04d}"
    if result.ahead:
        summary += f"; the database is ahead of this release ({', '.join(f'{v:04d}' for v in result.ahead)})"
    return summary


def _seed(conn: Conn, inputs: Inputs) -> str:
    inserted = seed_policy(conn, load_policy_defaults(inputs.policy_defaults))
    policy = f"seeded {', '.join(inserted)}" if inserted else "every key already present"
    return f"{policy}; {seed_space_sync(conn)}"


def _window(conn: Conn, inputs: Inputs) -> str:
    del inputs
    window = require_window_sync(conn)
    return f"search_window() is {window.days} days"


# The entry's steps, in order. M4c.5b adds ("gate", ...) before "seed".
STEPS: tuple[tuple[str, Callable[[Conn, Inputs], str]], ...] = (
    ("migrate", _migrate),
    ("seed", _seed),
    ("window", _window),
)


def prepare(conn: Conn, inputs: Inputs = Inputs()) -> Iterator[tuple[str, str]]:
    """Run every step in order on ``conn`` (autocommit, the superuser owner), yielding (step, summary) as each ends;
    the first failure raises and the later steps do not run."""
    for name, step in STEPS:
        yield name, step(conn, inputs)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv or ())  # the command line's arguments (the module entry passes them)
    if args not in ([], ["--pending"]):
        print("usage: python -m es.ops.migrate_and_gate [--pending]", file=sys.stderr, flush=True)
        return 2
    try:
        settings = Settings.from_env()
        with psycopg.connect(
            database_conninfo(settings), autocommit=True, connect_timeout=10, application_name="es-migrate"
        ) as conn:
            if args:
                versions = " ".join(f"{v:04d}" for v in pending(conn)) or "none"
                print(f"migrate_and_gate: pending: {versions}", flush=True)
                return 0
            for name, summary in prepare(conn):
                print(f"migrate_and_gate: {name}: {summary}", flush=True)
    except (SettingsError, MigrationError, psycopg.Error, OSError, ValueError, RuntimeError) as exc:
        print(f"migrate_and_gate: failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
