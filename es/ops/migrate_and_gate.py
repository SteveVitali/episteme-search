"""``python -m es.ops.migrate_and_gate``: the one-shot ``migrate`` service and its restore gate (spec Part 03 §3.1,
§3.2.2, §3.2.4, §3.11.2; REQ-C1-18).

The entry runs its steps in order and stops at the first failure with a non-zero exit, so ``api`` and ``worker``
(which start after ``migrate`` exits 0) never run against a half-prepared database:

1. ``migrate`` — the runner of ``es.db.migrate`` (advisory lock, one transaction per pending file);
2. ``gate`` — §3.11.2 steps 2 to 5 (``es.ops.restore_gate``): the user-state manifests and the safety records read
   through the store port, a database older than its newest copy refused, a restore finished, the safety records
   made since the copy applied (M4c.5b). It runs before the seed, because seeding before a restore loses the
   operator's policy (§3.2.4);
3. ``seed`` — ``config/policy_defaults.toml`` into ``policy_config`` (never overwriting an operator's value), and the
   launch embedding space of Part 05 §5.3.1 (``space_id`` 1, ``active``; a stored row with another digest fails);
4. ``window`` — ``search_window()`` is not NULL (REQ-F2-17, §3.5.3; ``es.db.window``): with ``window_days`` missing
   after the seed, reads would show nothing and retention would delete nothing, so the entry fails;
5. ``open`` — §3.11.2 step 7: ``serving_gate`` open; the api answers 503 on every route until then.

``--migrate-only`` stops after step 1 (the cold path's first step and ``es-restore``'s precondition, §3.11.3). It
connects with ``Settings.database_url`` as the superuser owner ``es_owner`` (§3.2.3), with that role's password from
its ``es-db`` file in production (Part 09 §9.8). ``prepare`` is the step sequence itself; the database test harness
builds its template through it, so a template is prepared exactly as a deployed database is.

``--pending`` applies nothing: it prints ``migrate_and_gate: pending: <NNNN …>`` (or ``none``) and exits 0.
``es-deploy`` runs it with the new release's image before step 4, which makes a user-state copy only when migrations
are pending (Part 09 §9.9).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from es.config.policy import POLICY_DEFAULTS, load_policy_defaults, seed_policy
from es.config.secrets import database_conninfo
from es.config.settings import Settings, SettingsError
from es.db.migrate import MIGRATIONS_DIR, MigrationError, migrate, pending
from es.db.window import require_window_sync
from es.ingest.embed import seed_space_sync
from es.ops.restore_gate import GateError, StoreUnreadable, open_gate, run_gate
from es.shell.safety import SafetyStore, process_store

__all__ = ["STEPS", "Inputs", "main", "prepare"]

type Conn = psycopg.Connection[tuple[object, ...]]


@dataclass(frozen=True)
class Inputs:
    """What the steps read: the shipped files by default; the test harness passes copies."""

    migrations_dir: Path = MIGRATIONS_DIR
    policy_defaults: Path = POLICY_DEFAULTS
    store: SafetyStore | None = None  # the store port (§3.11.1); None: the process's


def _migrate(conn: Conn, inputs: Inputs) -> str:
    result = migrate(conn, inputs.migrations_dir)
    applied = ", ".join(f"{v:04d}" for v in result.applied) or "none pending"
    summary = f"applied {applied}; schema at {result.current:04d}"
    if result.ahead:
        summary += f"; the database is ahead of this release ({', '.join(f'{v:04d}' for v in result.ahead)})"
    return summary


def _async(conn: Conn, run: Callable[[psycopg.AsyncConnection[tuple[object, ...]]], object]) -> object:
    """``run`` on an async connection to the same database (the writers the gate reuses are async)."""
    conninfo = make_conninfo(conn.info.dsn, password=conn.info.password) if conn.info.password else conn.info.dsn

    async def go() -> object:
        async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True, application_name="es-gate") as a:
            return await run(a)  # type: ignore[misc]

    try:
        asyncio.get_running_loop()
    except RuntimeError:  # the entry, the template builder: no loop in this thread
        return asyncio.run(go())
    # A caller inside an event loop (evaluation's S1 builder): its own loop on a thread; the caller waits, as it does
    # for the synchronous steps around it.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="es-gate") as pool:
        return pool.submit(lambda: asyncio.run(go())).result()


def _gate(conn: Conn, inputs: Inputs) -> str:
    store = inputs.store if inputs.store is not None else process_store()
    return str(_async(conn, lambda a: run_gate(a, store)))


def _open(conn: Conn, inputs: Inputs) -> str:
    del inputs
    _async(conn, open_gate)
    return "serving_gate open"


def _seed(conn: Conn, inputs: Inputs) -> str:
    inserted = seed_policy(conn, load_policy_defaults(inputs.policy_defaults))
    policy = f"seeded {', '.join(inserted)}" if inserted else "every key already present"
    return f"{policy}; {seed_space_sync(conn)}"


def _window(conn: Conn, inputs: Inputs) -> str:
    del inputs
    window = require_window_sync(conn)
    return f"search_window() is {window.days} days"


# The entry's steps, in order (§3.11.2: 1, 2 to 5, 6, 6's refusal, 7).
STEPS: tuple[tuple[str, Callable[[Conn, Inputs], str]], ...] = (
    ("migrate", _migrate),
    ("gate", _gate),
    ("seed", _seed),
    ("window", _window),
    ("open", _open),
)


def prepare(conn: Conn, inputs: Inputs = Inputs(), *, migrate_only: bool = False) -> Iterator[tuple[str, str]]:
    """Run every step in order on ``conn`` (autocommit, the superuser owner), yielding (step, summary) as each ends;
    the first failure raises and the later steps do not run. ``migrate_only``: step 1 alone."""
    for name, step in STEPS[:1] if migrate_only else STEPS:
        yield name, step(conn, inputs)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv or ())  # the command line's arguments (the module entry passes them)
    if args not in ([], ["--pending"], ["--migrate-only"]):
        print("usage: python -m es.ops.migrate_and_gate [--pending | --migrate-only]", file=sys.stderr, flush=True)
        return 2
    try:
        settings = Settings.from_env()
        with psycopg.connect(
            database_conninfo(settings), autocommit=True, connect_timeout=10, application_name="es-migrate"
        ) as conn:
            if args == ["--pending"]:
                versions = " ".join(f"{v:04d}" for v in pending(conn)) or "none"
                print(f"migrate_and_gate: pending: {versions}", flush=True)
                return 0
            for name, summary in prepare(conn, migrate_only=args == ["--migrate-only"]):
                print(f"migrate_and_gate: {name}: {summary}", flush=True)
    except (GateError, StoreUnreadable) as exc:  # GateError: serving_gate is closed; StoreUnreadable: not opened
        print(f"migrate_and_gate: gate: failed: {exc}", file=sys.stderr, flush=True)
        return 1
    except (SettingsError, MigrationError, psycopg.Error, OSError, ValueError, RuntimeError) as exc:
        print(f"migrate_and_gate: failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
