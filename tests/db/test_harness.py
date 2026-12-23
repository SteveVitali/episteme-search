"""The clone harness (spec §11.4.2; REQ-E1-04): a template migrated once, a clone per test, dropped after it; two
committing tests pass in either order; the template is rebuilt when a migration checksum changes; only loopback.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

from es.db.migrate import MIGRATIONS_DIR, discover
from tests.support import pins
from tests.support.database import (
    BUILD_CODE,
    TEMPLATE_LOCK_KEY,
    TEMPLATE_PREFIX,
    WORKER_ENV,
    Database,
    PgServer,
    drop_stale_templates,
    ensure_template,
    migration_lock,
    report_header_lines,
    server_from_env,
    template_lease_key,
    template_name,
)
from tests.support.pins import db_base_digest, db_base_versions

type Conn = psycopg.Connection[tuple[object, ...]]

# The inner sessions load only the harness (as tests/conftest.py does for this one); no installed plugin autoloads.
PLUGIN = ("-p", "tests.support.database", "-p", "no:cacheprovider")


@pytest.fixture
def pytester(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> pytest.Pytester:
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    return pytester


COMMITTING_TESTS = """
def test_first(conn):
    assert conn.execute("SELECT count(*) FROM policy_config WHERE key = 'order_probe'").fetchone() == (0,)
    conn.execute("INSERT INTO policy_config (key, value, changed_by) VALUES ('order_probe', '1', 'first')")

def test_second(conn):
    assert conn.execute("SELECT count(*) FROM policy_config WHERE key = 'order_probe'").fetchone() == (0,)
    conn.execute("INSERT INTO policy_config (key, value, changed_by) VALUES ('order_probe', '2', 'second')")

def test_records_its_database(db, conn):
    import pathlib
    assert conn.execute("SELECT current_database()").fetchone() == (db.name,)
    pathlib.Path("seen.txt").write_text(db.name)
"""


def database_exists(server: PgServer, name: str) -> bool:
    with server.connect() as admin:
        return admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name]).fetchone() is not None


@contextmanager
def leased(server: PgServer, name: str) -> Iterator[None]:
    """Hold a template's lease as a session does, so a sibling session's sweep leaves it alone meanwhile."""
    with server.connect() as lease:
        lease.execute("SELECT pg_advisory_lock_shared(%s)", [template_lease_key(name)])
        yield


def drop_template(server: PgServer, name: str) -> None:
    with server.connect() as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name]).fetchone() is not None:
            admin.execute(f'ALTER DATABASE "{name}" IS_TEMPLATE false')
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.mark.parametrize("order", [("test_first", "test_second"), ("test_second", "test_first")])
def test_two_committing_tests_pass_in_either_order(pytester: pytest.Pytester, order: tuple[str, str]) -> None:
    path = pytester.makepyfile(test_committing=COMMITTING_TESTS)
    result = pytester.runpytest_inprocess(*(f"{path.name}::{name}" for name in order), *PLUGIN, "-v")
    result.assert_outcomes(passed=2)
    ran = [line.split("::", 1)[1].split()[0] for line in result.outlines if line.startswith(path.name + "::")]
    assert ran == list(order)


def test_each_test_gets_its_own_clone_and_it_is_dropped_after(pytester: pytest.Pytester, pg_server: PgServer) -> None:
    path = pytester.makepyfile(test_committing=COMMITTING_TESTS)
    result = pytester.runpytest_inprocess(f"{path.name}::test_records_its_database", *PLUGIN)
    result.assert_outcomes(passed=1)
    name = (pytester.path / "seen.txt").read_text()
    assert name.startswith("es_t_")
    assert not database_exists(pg_server, name)


def test_the_clone_is_a_real_database_with_real_commits(db: Database, conn: Conn, pg_template: str) -> None:
    assert db.name != pg_template
    conn.execute("INSERT INTO policy_config (key, value, changed_by) VALUES ('commit_probe', '1', 'test')")
    with db.connect() as other:  # a second session sees the committed row: no rollback isolation
        assert other.execute("SELECT changed_by FROM policy_config WHERE key = 'commit_probe'").fetchone() == ("test",)


def test_the_template_is_migrated_seeded_and_closed_to_connections(pg_server: PgServer, pg_template: str) -> None:
    assert pg_template == template_name()
    with pg_server.connect() as admin:
        row = admin.execute(
            "SELECT datistemplate, datallowconn FROM pg_database WHERE datname = %s", [pg_template]
        ).fetchone()
    assert row == (True, False)


def test_the_template_name_follows_every_migration_checksum(tmp_path: Path) -> None:
    copy = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, copy)
    assert template_name(copy) == template_name()
    newest = discover()[-1]
    (copy / newest.name).write_bytes(newest.path.read_bytes() + b"\n-- edited\n")
    assert template_name(copy) != template_name()
    defaults = tmp_path / "policy_defaults.toml"
    defaults.write_text("window_days = 60\n", encoding="utf-8")
    assert template_name(MIGRATIONS_DIR, defaults) != template_name()


def test_the_template_name_follows_the_code_that_prepares_it(tmp_path: Path) -> None:
    assert {p.name for p in BUILD_CODE} == {"migrate.py", "policy.py", "migrate_and_gate.py", "restore_gate.py"}
    edited = tmp_path / BUILD_CODE[-1].name
    edited.write_bytes(BUILD_CODE[-1].read_bytes() + b"\n# a changed step table\n")
    assert template_name(build_code=(*BUILD_CODE[:-1], edited)) != template_name()


def test_a_changed_migration_set_builds_a_new_template_and_the_old_one_is_dropped(
    pg_server: PgServer, pg_template: str, tmp_path: Path
) -> None:
    copy = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, copy)
    (copy / f"{discover()[-1].version + 1:04d}_probe.sql").write_text("CREATE TABLE harness_probe (id integer);\n")
    name = template_name(copy)
    assert name != pg_template
    try:
        with leased(pg_server, name):
            assert ensure_template(pg_server, name, copy) is True
            assert ensure_template(pg_server, name, copy) is False  # migrated once, then reused
            clone = f"{name}_clone"
            with pg_server.connect() as admin:
                admin.execute(f'CREATE DATABASE "{clone}" TEMPLATE "{name}" STRATEGY FILE_COPY')
                try:
                    with pg_server.connect(clone) as conn:
                        assert conn.execute("SELECT to_regclass('harness_probe') IS NOT NULL").fetchone() == (True,)
                finally:
                    admin.execute(f'DROP DATABASE "{clone}" WITH (FORCE)')
        stale = f"{TEMPLATE_PREFIX}0000000000000000"
        with pg_server.connect() as admin:
            admin.execute(f'CREATE DATABASE "{stale}" TEMPLATE template0')
        drop_stale_templates(pg_server, keep=pg_template)  # a sibling session's sweep may drop them first: same end
        assert not database_exists(pg_server, name)
        assert not database_exists(pg_server, stale)
        assert database_exists(pg_server, pg_template)
    finally:
        drop_template(pg_server, name)


def test_a_failed_build_leaves_no_database_behind(pg_server: PgServer, tmp_path: Path) -> None:
    copy = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, copy)
    (copy / f"{discover()[-1].version + 1:04d}_broken.sql").write_text("CREATE TABLE broken (;\n")
    name = template_name(copy)
    with leased(pg_server, name), pytest.raises(psycopg.errors.SyntaxError):
        ensure_template(pg_server, name, copy)
    assert not database_exists(pg_server, name)
    assert not database_exists(pg_server, f"{name}_build")


def test_a_template_another_session_holds_is_never_dropped(pg_server: PgServer, pg_template: str) -> None:
    """Sibling worktrees share one test server: a session keeps a shared lease on its template for its whole run."""
    other = f"{TEMPLATE_PREFIX}1111111111111111"
    with pg_server.connect() as admin:
        admin.execute(f'CREATE DATABASE "{other}" TEMPLATE template0')
    try:
        with pg_server.connect() as lease:
            lease.execute("SELECT pg_advisory_lock_shared(%s)", [template_lease_key(other)])
            assert other not in drop_stale_templates(pg_server, keep=pg_template)
            assert database_exists(pg_server, other)
        drop_stale_templates(pg_server, keep=pg_template)  # the lease ended with its session
        assert not database_exists(pg_server, other)
    finally:
        with pg_server.connect() as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{other}" WITH (FORCE)')


def test_an_unfinished_database_under_a_template_name_is_rebuilt(pg_server: PgServer, tmp_path: Path) -> None:
    copy = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, copy)
    (copy / f"{discover()[-1].version + 1:04d}_probe.sql").write_text("CREATE TABLE unfinished_probe (id integer);\n")
    name = template_name(copy)
    try:
        with leased(pg_server, name):
            with pg_server.connect() as admin:
                # what a crash before the marking would leave
                admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
            assert ensure_template(pg_server, name, copy) is True
            with pg_server.connect() as admin:
                row = admin.execute(
                    "SELECT datistemplate, datallowconn FROM pg_database WHERE datname = %s", [name]
                ).fetchone()
            assert row == (True, False)
    finally:
        drop_template(pg_server, name)


@pytest.mark.parametrize(
    "dsn", ["postgresql://es_owner@db.example.com/postgres", "host=10.0.0.5 user=es_owner", "host=db"]
)
def test_a_non_loopback_server_is_refused(dsn: str) -> None:
    with pytest.raises(ValueError, match="non-loopback"):
        server_from_env({"ES_TEST_DSN": dsn})


def test_a_loopback_server_is_accepted_and_an_unset_one_explained() -> None:
    assert server_from_env({"ES_TEST_DSN": "postgresql://es_owner@127.0.0.1:55433/postgres"}).endpoint == (
        "127.0.0.1:55433"
    )
    with pytest.raises(RuntimeError, match="make testdb"):
        server_from_env({})


def test_the_pytest_header_names_the_db_digest() -> None:
    lines = report_header_lines()
    assert any(db_base_digest() in line for line in lines)


def test_a_session_reports_the_pin_and_the_clone_and_drop_times(pytester: pytest.Pytester) -> None:
    """What the CI log shows (REQ-E1-04, Appendix G): the db digest in the header, the timings in the summary."""
    path = pytester.makepyfile(test_committing=COMMITTING_TESTS)
    result = pytester.runpytest_inprocess(f"{path.name}::test_first", *PLUGIN)
    result.assert_outcomes(passed=1)
    header = [line for line in result.outlines if line.startswith("db image pin (docker/db/Dockerfile): ")]
    assert len(header) == 1 and db_base_digest() in header[0]
    section = next(i for i, line in enumerate(result.outlines) if "database harness" in line)
    summary = result.outlines[section:]
    assert any(line.startswith("db clones (CREATE DATABASE … STRATEGY FILE_COPY): median ") for line in summary)
    assert any(line.startswith("db drops (DROP DATABASE … WITH (FORCE)): median ") for line in summary)
    assert any(line.startswith("db server: PostgreSQL ") for line in summary)


def test_the_server_runs_the_pinned_major_version(conn: Conn) -> None:
    row = conn.execute("SELECT current_setting('server_version_num')::integer / 10000").fetchone()
    assert row == (db_base_versions()[1],)


# ---- workers: a template each, no sweep of a live run, one migration at a time, one report (ADR-050) ----------------


def test_each_worker_has_a_template_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(WORKER_ENV, raising=False)
    serial = template_name()
    assert re.fullmatch(r"es_tpl_[0-9a-f]{16}", serial)
    named = []
    for worker in ("gw0", "gw1"):
        monkeypatch.setenv(WORKER_ENV, worker)
        named.append(template_name())
    assert named == [f"{serial}_gw0", f"{serial}_gw1"]


def test_a_sweep_keeps_every_worker_s_template_of_the_current_digest(
    pg_server: PgServer, pg_template: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WORKER_ENV, f"probe{secrets.token_hex(3)}")
    current, other = template_name(), f"{TEMPLATE_PREFIX}{secrets.token_hex(8)}_gw0"
    try:
        with pg_server.connect() as admin:
            for name in (current, other):
                admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')  # nobody leases either
        assert current not in drop_stale_templates(pg_server, keep=pg_template)
        assert database_exists(pg_server, current) and database_exists(pg_server, pg_template)
        assert not database_exists(pg_server, other)
    finally:
        drop_template(pg_server, current)
        drop_template(pg_server, other)


IMPORTS = os.pathsep.join([str(pins.REPO_ROOT), str(pins.REPO_ROOT / "eval")])  # an inner session's PYTHONPATH
RECORDS_SWEEPS = """
import os
import pathlib
from tests.support import database

def recorded(server, keep):
    pathlib.Path("swept." + os.environ.get("PYTEST_XDIST_WORKER", "serial")).touch()

database.drop_stale_templates = recorded
"""
TWO_CLONES = """
import os
import pathlib

def test_one(conn):
    pathlib.Path("ran." + os.environ["PYTEST_XDIST_WORKER"]).touch()

def test_two(conn):
    pass
"""


def test_workers_print_the_pin_and_one_summary_and_do_not_sweep(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", IMPORTS)
    pytester.makeconftest(RECORDS_SWEEPS)
    pytester.makepyfile(test_a=TWO_CLONES, test_b=TWO_CLONES)
    result = pytester.runpytest_subprocess("-p", "xdist.plugin", *PLUGIN, "-n", "2", "--dist", "loadfile")
    result.assert_outcomes(passed=4)
    assert sorted(p.name for p in pytester.path.glob("ran.*")) == ["ran.gw0", "ran.gw1"]
    assert list(pytester.path.glob("swept.*")) == []
    assert len([line for line in result.outlines if line.startswith("db image pin (docker/db/Dockerfile): ")]) == 1
    (section,) = [i for i, line in enumerate(result.outlines) if "database harness" in line]
    clones, drops, server = result.outlines[section + 1 : section + 4]
    assert clones.startswith("db clones (") and clones.endswith("n=4")  # both workers' two
    assert drops.startswith("db drops (") and drops.endswith("n=4")
    assert server.startswith("db server: PostgreSQL ")


def test_a_serial_session_still_sweeps(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    """Being a worker is read from pytest's config: this session inherits a worker's environment and is none."""
    monkeypatch.setenv(WORKER_ENV, "gw0")
    swept: list[str] = []
    monkeypatch.setattr("tests.support.database.drop_stale_templates", lambda server, keep: swept.append(keep))
    path = pytester.makepyfile(test_committing=COMMITTING_TESTS)
    pytester.runpytest_inprocess(f"{path.name}::test_first", *PLUGIN).assert_outcomes(passed=1)
    assert swept == [template_name()]


MIGRATES = """
import pathlib
import time
{imports}

def test_the_template_is_ready(pg_template):
    pathlib.Path("ready").touch()
    while not pathlib.Path("held").exists():
        time.sleep(0.02)

def test_migrates({fixture}):
    pathlib.Path("entered").touch()
"""


def polled(inner: subprocess.Popen[str]) -> Iterator[None]:
    """A turn every 20 ms while ``inner`` runs, for two minutes; past that, a failure."""
    deadline = time.monotonic() + 120
    while inner.poll() is None and time.monotonic() < deadline:
        yield
        time.sleep(0.02)
    pytest.fail(f"the inner session never got there (exit {inner.poll()})")


@pytest.mark.parametrize(
    ("fixture", "imports"), [("empty_db", ""), ("eval_dsn", "from tests.pipeline.test_eval_s1 import eval_dsn")]
)
def test_a_test_that_migrates_waits_for_the_migration_lock(
    tmp_path: Path, pg_server: PgServer, pg_template: str, fixture: str, imports: str
) -> None:
    """The template is ready before the lock is taken here, so the waiter is the fixture and not a template build."""
    (tmp_path / "test_inner.py").write_text(MIGRATES.format(fixture=fixture, imports=imports), encoding="utf-8")
    name = f"es-inner-{secrets.token_hex(4)}"  # how the inner session's connections are told from other workers'
    env = {
        **{k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"},
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONPATH": IMPORTS,
        "PGAPPNAME": name,
    }
    command = [sys.executable, "-m", "pytest", "test_inner.py", *PLUGIN]
    with subprocess.Popen(command, cwd=tmp_path, env=env, stdout=subprocess.PIPE, text=True) as inner:
        try:
            assert any((tmp_path / "ready").exists() for _ in polled(inner))
            with migration_lock(pg_server), pg_server.connect() as admin:
                (tmp_path / "held").touch()
                waiting = (
                    "SELECT 1 FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                    "WHERE l.locktype = 'advisory' AND NOT l.granted AND a.application_name = %s "
                    "AND ((l.classid::bigint << 32) | l.objid::bigint) = %s"
                )
                assert any(admin.execute(waiting, [name, TEMPLATE_LOCK_KEY]).fetchone() for _ in polled(inner))
                assert not (tmp_path / "entered").exists()
            out, _ = inner.communicate(timeout=120)
            assert inner.returncode == 0, out
            assert (tmp_path / "entered").exists()
        finally:
            inner.kill()
