"""The database harness of spec §11.4.2 (REQ-E1-04): one session template, migrated once, and a clone per test.

Loaded as a pytest plugin by ``tests/conftest.py``. The server is the one ``ES_TEST_DSN`` names, and only a loopback
one (``require_loopback_dsn``; §11.4.3). ``make testdb`` starts it from the ``db`` base image that
``docker/db/Dockerfile`` pins (the one pin) with ``fsync``, ``synchronous_commit`` and ``full_page_writes`` off, its
superuser named ``es_owner`` as in Part 03 §3.2.3; the ``images`` workflow points the same tests at the built ``db``.

The template is named after a digest of every migration file (number and SHA-256), of the policy defaults and of the
modules that prepare it (``BUILD_CODE``), so it is rebuilt when a migration checksum changes or the steps change (a
long-lived ``make testdb`` server would otherwise serve a template the current code no longer builds); it is prepared
by the entry's own step sequence
(``es.ops.migrate_and_gate.prepare``: migrate, the restore gate over an empty store, seed, the gate
opened). Each test gets ``CREATE DATABASE … TEMPLATE … STRATEGY
FILE_COPY`` and a ``DROP … WITH (FORCE)`` after it. Tests make real commits: rollback isolation is not used, because
the queue, the snapshot clock and the triggers need them (§11.4.2).

Fixtures (the API every database test uses):

- ``pg_server`` (session) — ``PgServer``: the server, its admin DSN, ``connect(dbname)``.
- ``pg_template`` (session) — the name of the migrated, seeded template database; the session holds a shared
  advisory lock on it (``template_lease_key``) so a session on another migration set never drops it.
- ``db`` — ``Database``: a fresh clone of the template, dropped after the test.
- ``conn`` — an autocommit connection to ``db``.
- ``empty_db`` — ``Database``: an empty database (no migration), dropped after the test. The test holds the migration
  lock throughout.

Workers (§11.4.2: ``pytest-xdist`` "with one template per worker"; ADR-050). ``make pytest`` and ``make contract`` run
on several xdist workers that share the server:

- each worker clones from a template of its own (``template_name`` adds the worker's id);
- no sweep drops a template of the current digest, and a worker does not sweep when its session starts, because
  another worker's harness test may be using a template nobody leases. Serial sessions sweep (``make canary`` does);
- migrations run one at a time on a server (``migration_lock``): 0002 and 0003 alter ``es_api``, a cluster-wide row,
  and two databases doing so at once fail with "tuple concurrently updated";
- the controller prints one summary with every worker's clone and drop times.

Sessions sharing one server (sibling worktrees on ``make testdb``'s port) coordinate through advisory locks, which
Postgres scopes to a database: they must name the same database in ``ES_TEST_DSN`` (``make`` and CI use one each).
A killed session leaves its ``es_t_*`` clones behind; ``make testdb-down`` discards the server and them.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import statistics
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import es.config.policy
import es.db.migrate
import es.ops.migrate_and_gate
import es.ops.restore_gate
from es.config.policy import POLICY_DEFAULTS
from es.db.migrate import MIGRATIONS_DIR, discover
from es.ops.migrate_and_gate import Inputs, prepare
from es.shell.safety import DirectoryStore
from tests.support.netguard import require_loopback_dsn
from tests.support.pins import db_base_image

__all__ = [
    "BUILD_CODE",
    "DSN_ENV",
    "TEMPLATE_LOCK_KEY",
    "TEMPLATE_PREFIX",
    "WORKER_ENV",
    "Database",
    "PgServer",
    "drop_stale_templates",
    "ensure_template",
    "migration_lock",
    "server_from_env",
    "template_lease_key",
    "template_name",
]

type Conn = psycopg.Connection[tuple[object, ...]]

DSN_ENV = "ES_TEST_DSN"
TEMPLATE_PREFIX = "es_tpl_"
CLONE_PREFIX = "es_t_"
DIGEST_DIGITS = 16
# xdist sets it in each worker's environment (and child processes inherit it).
WORKER_ENV = "PYTEST_XDIST_WORKER"
# The modules whose code prepares a template: the runner, the seed and the entry's step table.
BUILD_CODE: tuple[Path, ...] = tuple(
    Path(module.__file__ or "")
    for module in (es.db.migrate, es.config.policy, es.ops.migrate_and_gate, es.ops.restore_gate)
)
# Serializes template builds, and every test that applies migration files, on one server (pg_advisory_lock in the admin
# database): "es.tmpl" as an integer.
TEMPLATE_LOCK_KEY = int.from_bytes(b"es.tmpl", "big")


class DatabaseUnavailableError(RuntimeError):
    """No usable test database server (the variable is unset)."""


@dataclass(frozen=True)
class PgServer:
    dsn: str  # the admin connection: any database of the server, as its superuser

    def dsn_for(self, dbname: str) -> str:
        return make_conninfo(self.dsn, dbname=dbname)

    def connect(self, dbname: str | None = None, *, autocommit: bool = True) -> Conn:
        dsn = self.dsn if dbname is None else self.dsn_for(dbname)
        return psycopg.connect(dsn, autocommit=autocommit, connect_timeout=10)

    @property
    def endpoint(self) -> str:
        params = conninfo_to_dict(self.dsn)
        return f"{params.get('host') or 'local socket'}:{params.get('port') or 5432}"


@dataclass(frozen=True)
class Database:
    """One test database on ``server``."""

    server: PgServer
    name: str

    @property
    def dsn(self) -> str:
        return self.server.dsn_for(self.name)

    def dsn_as(self, role: str) -> str:
        """This database as an application role of migration 0002 (``es_api``, ``es_worker``): code under test runs
        with its deployed rights, while setup and inspection stay on the owner's ``dsn`` (the server trusts loopback,
        as the local stack's database trusts its network)."""
        return make_conninfo(self.dsn, user=role)

    def connect(self, *, autocommit: bool = True) -> Conn:
        return self.server.connect(self.name, autocommit=autocommit)


def server_from_env(environ: Mapping[str, str] | None = None) -> PgServer:
    """The server ``ES_TEST_DSN`` names; refuses a non-loopback host (ValueError) and an unset variable."""
    env = os.environ if environ is None else environ
    dsn = env.get(DSN_ENV, "").strip()
    if not dsn:
        raise DatabaseUnavailableError(
            f"{DSN_ENV} is not set: the Postgres layer needs a loopback server (`make testdb`; `make test` starts it)"
        )
    return PgServer(require_loopback_dsn(dsn))


def template_name(
    migrations_dir: Path = MIGRATIONS_DIR,
    policy_defaults: Path = POLICY_DEFAULTS,
    build_code: tuple[Path, ...] = BUILD_CODE,
) -> str:
    """``es_tpl_`` + 16 hex digits of a digest over every migration (number and SHA-256), the policy defaults and the
    code that prepares the template; on an xdist worker, ``_`` and the worker's id after them."""
    digest = hashlib.sha256()
    for migration in discover(migrations_dir):
        digest.update(f"{migration.version}:".encode() + migration.checksum)
    digest.update(b"policy:" + hashlib.sha256(policy_defaults.read_bytes()).digest())
    for path in build_code:
        digest.update(f"code:{path.name}:".encode() + hashlib.sha256(path.read_bytes()).digest())
    worker = os.environ.get(WORKER_ENV, "")
    return TEMPLATE_PREFIX + digest.hexdigest()[:DIGEST_DIGITS] + (f"_{worker}" if worker else "")


def template_lease_key(name: str) -> int:
    """The advisory-lock key a session holds, shared, for as long as it clones from template ``name``."""
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


def _state(admin: Conn, name: str) -> tuple[bool, bool] | None:
    """(is a template, takes connections) for database ``name``; None when there is none."""
    row = admin.execute("SELECT datistemplate, datallowconn FROM pg_database WHERE datname = %s", [name]).fetchone()
    return None if row is None else (bool(row[0]), bool(row[1]))


def _drop(admin: Conn, name: str) -> None:
    admin.execute(sql.SQL("ALTER DATABASE {} IS_TEMPLATE false").format(sql.Identifier(name)))
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@contextmanager
def migration_lock(server: PgServer) -> Iterator[None]:
    """Hold the lock template builds take, so nothing else on ``server`` applies a migration file meanwhile. Take it
    only once this process's template is ready (``pg_template``): a build would otherwise wait for its own process."""
    with server.connect() as holder:  # the lock ends with the connection
        holder.execute("SELECT pg_advisory_lock(%s)", [TEMPLATE_LOCK_KEY])
        yield


def ensure_template(
    server: PgServer, name: str, migrations_dir: Path = MIGRATIONS_DIR, policy_defaults: Path = POLICY_DEFAULTS
) -> bool:
    """Build template ``name`` unless a finished one exists. A scratch database is prepared by the entry's steps, closed
    to connections and marked a template, and only then renamed, so a crash never leaves an unfinished database under
    the final name (one found there is rebuilt). Returns True when it built one. Builds serialize on a lock."""
    with server.connect() as admin:
        admin.execute("SELECT pg_advisory_lock(%s)", [TEMPLATE_LOCK_KEY])
        try:
            state = _state(admin, name)
            if state == (True, False):
                return False
            if state is not None:
                _drop(admin, name)
            scratch = f"{name}_build"
            if _state(admin, scratch) is not None:
                _drop(admin, scratch)
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE template0 STRATEGY FILE_COPY").format(sql.Identifier(scratch))
            )
            try:
                with server.connect(scratch) as conn, tempfile.TemporaryDirectory() as empty:
                    list(prepare(conn, Inputs(migrations_dir, policy_defaults, DirectoryStore(empty))))
            except BaseException:
                _drop(admin, scratch)  # leave nothing half-built behind; the next session starts clean
                raise
            admin.execute(
                sql.SQL("ALTER DATABASE {} WITH IS_TEMPLATE true ALLOW_CONNECTIONS false").format(
                    sql.Identifier(scratch)
                )
            )
            admin.execute(
                sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(scratch), sql.Identifier(name))
            )
            return True
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", [TEMPLATE_LOCK_KEY])


def drop_stale_templates(server: PgServer, keep: str) -> list[str]:
    """Drop the ``es_tpl_*`` databases that no session uses: templates of migration sets that changed and scratch builds
    a crashed session left. It runs under the build lock, so no build is in progress. It keeps every template of
    ``keep``'s digest, whichever worker's it is, and a template another session holds a lease on (a sibling worktree
    sharing the server, on another migration set)."""
    dropped: list[str] = []
    current = keep[: len(TEMPLATE_PREFIX) + DIGEST_DIGITS]
    with server.connect() as admin:
        admin.execute("SELECT pg_advisory_lock(%s)", [TEMPLATE_LOCK_KEY])
        try:
            rows = admin.execute(
                "SELECT datname FROM pg_database WHERE starts_with(datname, %s) AND datname <> %s ORDER BY datname",
                [TEMPLATE_PREFIX, keep],
            ).fetchall()
            for name in (str(row[0]) for row in rows):
                if name.endswith("_build"):
                    _drop(admin, name)
                    dropped.append(name)
                    continue
                if name.startswith(current):
                    continue
                key = template_lease_key(name)
                free = admin.execute("SELECT pg_try_advisory_lock(%s)", [key]).fetchone()
                if free is None or free[0] is not True:
                    continue
                try:
                    _drop(admin, name)
                    dropped.append(name)
                finally:
                    admin.execute("SELECT pg_advisory_unlock(%s)", [key])
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", [TEMPLATE_LOCK_KEY])
    return dropped


@dataclass
class _Timings:
    clone_ms: list[float] = field(default_factory=list)
    drop_ms: list[float] = field(default_factory=list)
    server: str = ""

    def merge(self, worker: dict[str, Any]) -> None:
        """Add one worker's times (``dataclasses.asdict`` of its ``_Timings``)."""
        self.clone_ms += worker["clone_ms"]
        self.drop_ms += worker["drop_ms"]
        self.server = self.server or worker["server"]

    def summary(self) -> list[str]:
        if not self.clone_ms:
            return []

        def stats(values: list[float]) -> str:
            return f"median {statistics.median(values):.1f} ms, max {max(values):.1f} ms, n={len(values)}"

        lines = [f"db clones (CREATE DATABASE … STRATEGY FILE_COPY): {stats(self.clone_ms)}"]
        if self.drop_ms:
            lines.append(f"db drops (DROP DATABASE … WITH (FORCE)): {stats(self.drop_ms)}")
        if self.server:
            lines.append(f"db server: {self.server}")
        return lines


_TIMINGS = _Timings()


def _new_database(admin: Conn, server: PgServer, template: str) -> Database:
    name = f"{CLONE_PREFIX}{secrets.token_hex(6)}"
    started = time.monotonic()
    admin.execute(
        sql.SQL("CREATE DATABASE {} TEMPLATE {} STRATEGY FILE_COPY").format(
            sql.Identifier(name), sql.Identifier(template)
        )
    )
    if template != "template0":
        _TIMINGS.clone_ms.append((time.monotonic() - started) * 1000)
    return Database(server, name)


def _drop_database(admin: Conn, database: Database, *, timed: bool) -> None:
    started = time.monotonic()
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database.name)))
    if timed:
        _TIMINGS.drop_ms.append((time.monotonic() - started) * 1000)


# ---- fixtures -----------------------------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def pg_server() -> PgServer:
    try:
        server = server_from_env()
    except DatabaseUnavailableError as exc:
        reason = str(exc)
    else:
        reason = ""
    if reason:
        pytest.fail(reason, pytrace=False)
    with server.connect() as conn:
        row = conn.execute("SELECT current_setting('server_version'), current_user").fetchone()
    _TIMINGS.server = f"PostgreSQL {row[0] if row else '?'} at {server.endpoint} as {row[1] if row else '?'}"
    return server


@pytest.fixture(scope="session")
def pg_template(pg_server: PgServer, request: pytest.FixtureRequest) -> Iterator[str]:
    name = template_name()
    with pg_server.connect() as lease:  # held for the session: no other session drops the template it clones from
        lease.execute("SELECT pg_advisory_lock_shared(%s)", [template_lease_key(name)])
        ensure_template(pg_server, name)
        if not _is_worker(request.config):
            drop_stale_templates(pg_server, keep=name)
        yield name


@pytest.fixture(scope="session")
def _pg_admin(pg_server: PgServer) -> Iterator[Conn]:
    with pg_server.connect() as admin:
        yield admin


@pytest.fixture
def db(pg_server: PgServer, pg_template: str, _pg_admin: Conn) -> Iterator[Database]:
    database = _new_database(_pg_admin, pg_server, pg_template)
    try:
        yield database
    finally:
        _drop_database(_pg_admin, database, timed=True)


@pytest.fixture
def db2(pg_server: PgServer, pg_template: str, _pg_admin: Conn) -> Iterator[Database]:
    """A second clone, for tests that compare two empty databases (M0.8's identical ids)."""
    database = _new_database(_pg_admin, pg_server, pg_template)
    try:
        yield database
    finally:
        _drop_database(_pg_admin, database, timed=True)


@pytest.fixture
def conn(db: Database) -> Iterator[Conn]:
    with db.connect() as connection:
        yield connection


@pytest.fixture
def empty_db(pg_server: PgServer, pg_template: str, _pg_admin: Conn) -> Iterator[Database]:
    with migration_lock(pg_server):  # after pg_template, whose build takes the same lock
        database = _new_database(_pg_admin, pg_server, "template0")
        try:
            yield database
        finally:
            _drop_database(_pg_admin, database, timed=False)


# ---- reporting ----------------------------------------------------------------------------------------------------


# The key of a worker's times in xdist's ``workeroutput``.
_WORKER_TIMES = "es_db_timings"


def _is_worker(config: pytest.Config) -> bool:
    """Whether this session is an xdist worker's. Read from pytest's own config: child processes and inner sessions
    inherit ``PYTEST_XDIST_WORKER`` but are not workers."""
    return hasattr(config, "workerinput")


def pytest_sessionfinish(session: pytest.Session) -> None:
    """A worker hands its times to the controller, which prints the one summary."""
    if _is_worker(session.config):
        session.config.workeroutput[_WORKER_TIMES] = asdict(_TIMINGS)  # type: ignore[attr-defined]


@pytest.hookimpl(optionalhook=True)  # xdist's hook: the plugin also loads without xdist
def pytest_testnodedown(node: Any) -> None:
    """A crashed worker hands nothing over."""
    if times := getattr(node, "workeroutput", {}).get(_WORKER_TIMES):
        _TIMINGS.merge(times)


def report_header_lines() -> list[str]:
    """The pin the Postgres layer runs on, in every pytest header (the CI log shows the db digest; REQ-E1-04)."""
    return [f"db image pin (docker/db/Dockerfile): {db_base_image()}"]


def pytest_report_header(config: pytest.Config) -> list[str]:
    del config
    return report_header_lines()


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    lines = _TIMINGS.summary()
    if lines:
        terminalreporter.section("database harness")
        for line in lines:
            terminalreporter.write_line(line)
