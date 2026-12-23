"""User-state copies and ``es-restore`` on the Postgres layer (Part 03 §3.11.3; Part 09 §9.10; REQ-D1-22, REQ-F2-12;
M4c.5b, ADR-079), with the test server's own ``pg_dump``, ``pg_restore`` and ``psql``, as the VM runs them.

- **A copy**: the 17 tables and not ``schema_migrations``; the copy number raised; the dump, and the day's first also
  in ``daily/``, then the manifest last; refused, with an ``ops.alert`` and nothing written, while the database is
  older than its newest copy, or restored.
- **Both paths**, then the gate: the user-state rows match the copy's, the monitors are counted, a non-default
  ``window_days`` survives the seed, and on the cold path ``embedding_spaces`` loads first, so no monitor loses its
  space.
- **The choice of manifest**: under the schema before a migration, the copy made before it; a manifest whose dump is
  gone or does not match is passed over.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any

import psycopg
import pytest
from es_host import userstate
from psycopg import sql

from es.clock import FakeClock
from es.ops.migrate_and_gate import prepare
from es.ops.restore_gate import CLOCK_MARGIN, GateError
from es.shell.safety import DirectoryStore
from tests.db.test_es_admin_commands import new_account, stored_documents
from tests.support.database import Database
from tests.support.restore import Copies, bucket, copies, gate, gate_state, postgres, rows
from tests.support.search import scalar
from tests.support.sweep import plant_monitor

__all__ = ["copies"]  # the fixture

USER_STATE = [t for t in userstate.TABLES if t not in userstate.CORPUS_BOUND]
VECTOR = "[" + ",".join(["0.03"] * 1024) + "]"


class Recorded(userstate.DirectoryStore):
    def __init__(self, root: Any) -> None:
        super().__init__(root)
        self.order: list[str] = []

    def put(self, name: str, body: bytes) -> None:
        super().put(name, body)
        self.order.append(name)


def _user_state(db: Database) -> list[Any]:
    """An account with a key, two monitors (one with its query vector in space 1) and ``window_days`` 45."""
    account, _ = new_account(db, 7401, keys=1)
    with db.connect() as c:
        monitors = [plant_monitor(c, account, "solar"), plant_monitor(c, account, "wind", query_embedding=VECTOR)]
        c.execute("UPDATE policy_config SET value = '45' WHERE key = 'window_days'")  # the default is 90
    return monitors


def _after_gate(db: Database) -> dict[str, Any]:
    with db.connect() as c:
        return {"monitors": scalar(c, "SELECT count(*) FROM monitors"),
                "with_space": scalar(c, "SELECT count(*) FROM monitors WHERE query_space_id = 1"),
                "window": scalar(c, "SELECT extract(epoch FROM search_window())::int / 86400"),
                "restored": scalar(c, "SELECT count(*) FROM instance_state WHERE key = 'restored'"),
                "gate": scalar(c, "SELECT value->>'state' FROM instance_state WHERE key = 'serving_gate'")}  # fmt: skip


def _empty(db: Database, copies: Copies) -> Database:
    """A new database after ``migrate --migrate-only`` (cold path step 1)."""
    name = f"{db.name}_c{len(copies.made)}"
    with db.server.connect() as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    copies.made.append(name)
    empty = Database(db.server, name)
    with psycopg.connect(empty.dsn, autocommit=True) as conn:
        assert [step for step, _ in prepare(conn, migrate_only=True)] == ["migrate"]
    return empty


def test_a_copy_holds_the_17_tables_and_not_schema_migrations_and_its_manifest_comes_last(
    db: Database, conn: Any, safety_store: DirectoryStore, clock: FakeClock
) -> None:
    pg, store = postgres(db), Recorded(safety_store.root)
    first = userstate.dump(pg, store, clock)
    assert first is not None
    assert first["copy"] == 1 and store.order == [*first["objects"], "userstate/manifests/000000000001.json"]
    assert first["objects"] == ["userstate/hourly/000000000001.dump", "userstate/daily/000000000001.dump"]
    data = store.get(first["objects"][0])
    assert store.get(first["objects"][1]) == data and hashlib.sha256(data).hexdigest() == first["sha256"]
    toc = pg.run("pg_restore", "-l", stdin=data).decode()
    assert set(re.findall(r"TABLE DATA public (\w+)", toc)) == set(userstate.TABLES)  # schema_migrations is not
    assert len(userstate.TABLES) == 17 and "schema_migrations" not in toc
    assert first["clock"] == scalar(conn, "SELECT seq FROM ingest_clock")
    assert first["migration"] == scalar(conn, "SELECT max(version) FROM schema_migrations")
    assert json.loads(store.get("userstate/manifests/000000000001.json")) == first
    clock.advance(timedelta(hours=1))
    second = userstate.dump(pg, store, clock)
    assert second is not None and second["copy"] == 2
    assert second["objects"] == ["userstate/hourly/000000000002.dump"]  # not the day's first
    assert scalar(conn, "SELECT value FROM instance_state WHERE key = 'userstate_copy'") == 2
    clock.advance(timedelta(days=1))
    assert userstate.dump(pg, store, clock)["objects"][1] == "userstate/daily/000000000003.dump"  # type: ignore[index]


def test_a_copy_refuses_with_an_alert_while_the_data_is_older_than_its_newest_copy_or_restored(
    db: Database, copies: Copies, safety_store: DirectoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Also REQ-C1-18's "the copy's timer fires before ``es-restore``": it writes nothing, and the load still
    happens."""
    store = bucket(safety_store)
    snapshot = copies.data(db)
    assert userstate.dump(postgres(db), store) is not None
    listed = store.list("userstate/")
    assert userstate.main(postgres(snapshot), store) == 1
    out = capsys.readouterr()
    assert json.loads(out.out)["check"] == "userstate-refused" and "RB-4" in out.err
    assert store.list("userstate/") == listed  # nothing written
    with snapshot.connect() as c:
        assert scalar(c, "SELECT count(*) FROM instance_state WHERE key = 'userstate_copy'") == 0
    assert "loaded copy 1" in userstate.restore(postgres(snapshot), store)
    with pytest.raises(userstate.Refused, match="restored"):  # restored, until the gate finishes it
        userstate.dump(postgres(snapshot), store)
    assert gate(snapshot, safety_store)["open"] == "serving_gate open"
    assert userstate.dump(postgres(snapshot), store) is not None  # copy 2: the restored database is current again


def test_the_snapshot_path_loads_the_copy_over_older_data_and_the_gate_finishes_it(
    db: Database, conn: Any, copies: Copies, safety_store: DirectoryStore
) -> None:
    stored_documents(db, conn)
    snapshot = copies.data(db)  # the corpus, and no account yet
    _user_state(db)
    assert userstate.dump(postgres(db), bucket(safety_store)) is not None
    expected = rows(db, *USER_STATE)
    with db.connect() as c:
        c.execute("DELETE FROM monitors")  # after the copy: lost by the restore (Q-81)
    assert gate_state(snapshot)["state"] == "open"  # as the snapshot was taken
    out = userstate.restore(postgres(snapshot), bucket(safety_store))
    assert out.startswith("es-restore: snapshot path: loaded copy 1 (14 tables)")
    assert rows(snapshot, *USER_STATE) == expected
    assert gate_state(snapshot) | {"at": None} == {"state": "closed", "reason": "es-restore", "at": None}
    gate(snapshot, safety_store)
    assert _after_gate(snapshot) == {"monitors": 2, "with_space": 1, "window": 45, "restored": 0, "gate": "open"}


def test_the_cold_path_loads_every_table_into_an_empty_database_embedding_spaces_first(
    db: Database, copies: Copies, safety_store: DirectoryStore
) -> None:
    _user_state(db)
    assert userstate.dump(postgres(db), bucket(safety_store)) is not None
    expected = rows(db, *userstate.TABLES)
    empty = _empty(db, copies)
    with pytest.raises(GateError, match="cold path"):  # the guard: a start without es-restore is refused
        gate(empty, safety_store)
    out = userstate.restore(postgres(empty), bucket(safety_store))
    assert out.startswith("es-restore: cold path: loaded copy 1 (17 tables)")
    assert rows(empty, *userstate.TABLES) == expected
    gate(empty, safety_store)  # before any seeding: the seed keeps the copy's window_days
    assert _after_gate(empty) == {"monitors": 2, "with_space": 1, "window": 45, "restored": 0, "gate": "open"}


def test_a_restore_loads_embedding_spaces_in_a_pass_of_its_own_first_on_the_cold_path_only(
    db: Database, copies: Copies, safety_store: DirectoryStore
) -> None:
    calls: list[list[str]] = []

    class Spy(userstate.Postgres):
        def restore_sql(self, data: bytes, names: Any) -> bytes:
            calls.append(list(names))
            return super().restore_sql(data, names)

    assert userstate.dump(postgres(db), bucket(safety_store)) is not None
    cold = _empty(db, copies)
    userstate.restore(Spy(postgres(cold).prefix, cold.name), bucket(safety_store))
    assert calls[0] == ["embedding_spaces"] and "embedding_spaces" not in calls[1]
    assert set(calls[1]) >= set(userstate.TABLES) - {"embedding_spaces"}
    assert {"audit_log_audit_id_seq", "ops_journal_seq_seq"} <= set(calls[1])  # the identities come with their rows
    calls.clear()
    snapshot = copies.data(db)
    with snapshot.connect() as c:
        c.execute("DELETE FROM instance_state WHERE key = 'userstate_copy'")  # a snapshot from before the copy
    userstate.restore(Spy(postgres(snapshot).prefix, snapshot.name), bucket(safety_store))
    assert len(calls) == 1 and not set(calls[0]) & set(userstate.CORPUS_BOUND)


def test_under_the_schema_before_a_migration_the_copy_made_before_it_loads_and_the_gate_passes(
    db: Database, copies: Copies, safety_store: DirectoryStore
) -> None:
    store = bucket(safety_store)
    snapshot = copies.data(db)
    _user_state(db)
    first = userstate.dump(postgres(db), store)  # copy 1, under the current schema
    with db.connect() as c:
        c.execute("INSERT INTO schema_migrations (version, checksum) SELECT max(version) + 1, '\\x00' "
                  "FROM schema_migrations")  # fmt: skip
        c.execute("DELETE FROM monitors")
        c.execute("UPDATE ingest_clock SET seq = seq + %s", [2 * CLOCK_MARGIN])  # ingest since copy 1
    later = userstate.dump(postgres(db), store)  # copy 2, after a migration the snapshot's schema lacks
    assert first is not None and later is not None and later["migration"] == first["migration"] + 1
    assert "loaded copy 1" in userstate.restore(postgres(snapshot), store)
    gate(snapshot, safety_store)
    with snapshot.connect() as c:
        assert scalar(c, "SELECT count(*) FROM monitors") == 2  # copy 1's
        assert scalar(c, "SELECT value FROM instance_state WHERE key = 'userstate_copy'") == 2  # the newest, not chosen
        # step 5 raises the clock past the newest manifest's value (step 2's), not only the loaded copy's
        assert scalar(c, "SELECT seq FROM ingest_clock") >= later["clock"] + CLOCK_MARGIN


@pytest.mark.parametrize("damage", ["gone", "mismatched"])
def test_a_manifest_whose_dump_is_gone_or_does_not_match_is_passed_over(
    db: Database, copies: Copies, safety_store: DirectoryStore, damage: str
) -> None:
    store = bucket(safety_store)
    snapshot = copies.data(db)
    assert userstate.dump(postgres(db), store) is not None
    newest = userstate.dump(postgres(db), store)
    assert newest is not None
    for name in newest["objects"]:
        path = safety_store.root / name
        if damage == "gone":
            path.unlink()
        else:
            path.write_bytes(path.read_bytes() + b"x")
    assert "loaded copy 1" in userstate.restore(postgres(snapshot), store)


def test_a_copy_older_than_2_hours_raises_the_userstate_age_row(
    db: Database, safety_store: DirectoryStore, tmp_path: Any
) -> None:
    """M4c.3b's host row over this copy's manifest (on the VM, the object's creation time in the bucket)."""
    from tests.unit.test_host_ops_check import Host

    host, store = Host(tmp_path), bucket(safety_store)
    assert userstate.dump(postgres(db), store, host.clock) is not None
    host.fake.newest_userstate = lambda: max(  # type: ignore[method-assign]
        datetime.fromisoformat(json.loads(store.get(n))["time"]) for n in store.list(userstate.MANIFESTS)
    )
    host.clock.advance(timedelta(hours=2))
    assert "userstate-age" not in host.run()
    host.clock.advance(timedelta(minutes=1))
    assert "userstate-age" in host.run()
