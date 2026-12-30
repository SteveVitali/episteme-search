"""``es-userstate-dump`` and ``es-restore``: the hourly user-state copy and its load (Part 03 §3.11.3; Part 09 §9.10;
REQ-D1-22, REQ-F2-12; M4c.5b, ADR-079).

**The copy** (``dump``; ``es-userstate-dump.timer`` at :10, and ``es-deploy``'s step-4 hook before pending
migrations). It lists ``userstate/manifests/`` and refuses, with an ``ops.alert`` line, while the newest manifest's
number is above ``instance_state.userstate_copy`` (absent: 0) or ``restored`` is set: the data is then older than its
copies. It raises ``userstate_copy`` (one statement, so two copies at once get two numbers), runs ``pg_dump -Fc
--data-only`` of ``TABLES`` through the ``db`` container, reads ``ingest_clock.seq`` and the last applied migration,
uploads the dump to ``hourly/`` (and ``daily/`` for the day's first) and, last, ``manifests/<copy, 12 digits>.json``.

**The load** (``restore``; ``es-restore``, run with only ``db`` started, after ``migrate --migrate-only``):

1. ``choose``: the newest manifest whose migration is not above the database's and one of whose dump objects is
   still there with its SHA-256; none: stop;
2. the snapshot path (the database holds ``policy_config``), when the chosen copy's number is above the database's
   ``userstate_copy``: in one transaction with ``session_replication_role = replica``, every table of the list but
   ``CORPUS_BOUND`` emptied and loaded (with the identity sequences of those tables); the cold path (an empty
   database): every table, ``embedding_spaces`` first;
3. in that transaction, ``userstate_copy`` set to the newest manifest's number, chosen or not, and ``restored`` to
   ``{"at", "copy"}``; then ``migrate``'s gate finishes the restore.

A copy holding a column the schema has dropped fails to load: the transaction rolls back and ``es-restore`` exits
non-zero. Postgres is reached as ``es_owner`` over the ``db`` container's local socket, as ``es-db-roles`` does; the
dump never leaves the host except to the bucket. Standard library, ``es.clock`` and ``es_host`` only.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from es.clock import SYSTEM_CLOCK, Clock
from es_host.db_roles import DB_CONTAINER

__all__ = [
    "CORPUS_BOUND", "DAILY", "DRILL_MARKER", "HOURLY", "MANIFESTS", "TABLES", "Bucket", "DirectoryStore", "Postgres",
    "Refused", "RestoreError", "Store", "choose", "dump", "main", "main_restore", "postgres_from_env", "restore",
    "store_from_env",
]  # fmt: skip

# §3.11.3's 17 tables, in its order; schema_migrations is not among them (it collides with the migrated database's own).
TABLES: Final = (
    "embedding_spaces", "accounts", "api_keys", "monitors", "suppressions", "audit_log", "outlets",
    "outlet_registry_versions", "policy_config", "banned_identities", "legal_requests", "spend_budgets", "spend_calls",
    "usage_daily", "ops_journal", "ingest_files", "source_cursors",
)  # fmt: skip
CORPUS_BOUND: Final = ("embedding_spaces", "ingest_files", "source_cursors")  # the snapshot's own must agree with it
HOURLY: Final = "userstate/hourly/"
DAILY: Final = "userstate/daily/"
MANIFESTS: Final = "userstate/manifests/"
DRILL_MARKER: Final = Path("/etc/es/drill")  # the drill VM (Part 09 §9.10): no copy, no ops check, no proxy, no worker


class Refused(RuntimeError):
    """The copy refused: the database is older than its newest copy."""


class RestoreError(RuntimeError):
    """``es-restore`` stopped; nothing was loaded."""


class Store(Protocol):
    """``userstate/`` in the backup bucket: create (never overwrite), list, read."""

    def put(self, name: str, body: bytes) -> None: ...
    def list(self, prefix: str) -> list[str]: ...
    def get(self, name: str) -> bytes: ...


class DirectoryStore:
    """The bucket as a directory (the tests, the local drill, ``ES_BACKUP_DIR``): create-only, as the bucket's grants
    are. Every reader of a bucket reads every object (§3.11.1, §9.1), so an object is created as a plain file is,
    ``0o666 & ~umask`` (0644 under the usual 022): the store's root directory, not each object, is its access control.
    ``mkstemp``'s owner-only 0600 kept a copy written by one uid from ``migrate``'s gate, which runs as the app
    image's 10001 (M4c.10c, ADR-089)."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def put(self, name: str, body: bytes) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".put-{secrets.token_hex(8)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)  # the umask applies, as to a plain file
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            os.link(tmp, path)  # FileExistsError: never an overwrite
        finally:
            os.unlink(tmp)

    def list(self, prefix: str) -> list[str]:
        if not self.root.is_dir():
            return []
        names = (p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())
        return sorted(n for n in names if n.startswith(prefix) and not Path(n).name.startswith(".put-"))

    def get(self, name: str) -> bytes:
        return (self.root / name).read_bytes()


class Bucket:
    """``gs://<project>-es-backup`` as es-vm@ (``es_host.google``)."""

    def __init__(self, session: Any, bucket: str) -> None:
        self.session, self.bucket = session, bucket

    def put(self, name: str, body: bytes) -> None:
        self.session.put_object(self.bucket, name, body)

    def list(self, prefix: str) -> list[str]:
        return list(self.session.list_objects(self.bucket, prefix))

    def get(self, name: str) -> bytes:
        return bytes(self.session.get_object(self.bucket, name))


_NOISE: Final = ("DETAIL:", "CONTEXT:", "HINT:", "QUERY:", "LINE ")


def _reason(stderr: bytes) -> str:
    """A failed tool's error line without a row's values (the journal and the drill's record keep it): psql's DETAIL
    and CONTEXT lines are dropped (a COPY's CONTEXT quotes the row), and the line ends before a quoted value."""
    lines = [line.strip() for line in stderr.decode("utf-8", "replace").splitlines()]
    kept = [line for line in lines if line and not any(tag in line for tag in _NOISE)]
    return (kept[-1] if kept else "").split(': "', 1)[0][:300]


@dataclass(frozen=True)
class Postgres:
    """The database through the ``db`` container's own tools (``prefix`` runs a command in it)."""

    prefix: Sequence[str] = ("/usr/bin/docker", "exec", "-i", DB_CONTAINER)
    dbname: str = "es"

    def run(self, *args: str, stdin: bytes | None = None) -> bytes:
        done = subprocess.run([*self.prefix, *args], input=stdin, capture_output=True, check=False, timeout=1800)  # noqa: S603
        if done.returncode:
            raise RestoreError(f"{args[0]}: exit {done.returncode}: {_reason(done.stderr)}")
        return done.stdout

    def query(self, statement: str) -> list[str]:
        """One statement's rows, ``|``-separated."""
        out = self.run("psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-U", "es_owner", "-d", self.dbname,
                       "-c", statement)  # fmt: skip
        return out.decode("utf-8").splitlines()

    def script(self, text: bytes) -> None:
        args = ("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-U", "es_owner", "-d", self.dbname, "-f", "-")
        self.run(*args, stdin=text)

    def dump(self) -> bytes:
        tables = [arg for t in TABLES for arg in ("-t", f"public.{t}")]
        return self.run("pg_dump", "-U", "es_owner", "-d", self.dbname, "-Fc", "--data-only", *tables)

    def restore_sql(self, data: bytes, names: Sequence[str]) -> bytes:
        """``pg_restore``'s script of ``names`` (tables and sequences) from a dump on standard input."""
        return self.run("pg_restore", "-f", "-", "--data-only", *[a for n in names for a in ("-t", n)], stdin=data)


def _number(name: str) -> int | None:
    stem = name.removeprefix(MANIFESTS).removesuffix(".json")
    return int(stem) if name.startswith(MANIFESTS) and len(stem) == 12 and stem.isdigit() else None


def _numbers(store: Store) -> list[int]:
    return sorted(n for n in map(_number, store.list(MANIFESTS)) if n is not None)


def _state(pg: Postgres) -> tuple[int, bool]:
    (row,) = pg.query("SELECT coalesce((SELECT value #>> '{}' FROM instance_state WHERE key = 'userstate_copy'), '0'), "
                      "EXISTS (SELECT 1 FROM instance_state WHERE key = 'restored')")  # fmt: skip
    copy, restored = row.split("|")
    return int(copy), restored == "t"


_RAISE = """INSERT INTO instance_state (key, value) VALUES ('userstate_copy', to_jsonb({n}))
ON CONFLICT (key) DO UPDATE SET value = to_jsonb(greatest((instance_state.value #>> '{{}}')::bigint, {newest}) + 1),
updated_at = now() RETURNING value"""


def dump(pg: Postgres, store: Store, clock: Clock = SYSTEM_CLOCK) -> dict[str, Any] | None:
    """One copy; returns its manifest, or None for a database no migration has run in (the first release: nothing to
    copy). ``Refused`` while the database is older than its newest copy."""
    if pg.query("SELECT to_regclass('public.instance_state') IS NULL") == ["t"]:
        return None
    numbers = _numbers(store)
    newest = numbers[-1] if numbers else 0
    copy, restored = _state(pg)
    if newest > copy or restored:
        raise Refused(f"the newest copy is {newest}, this database's {copy}{' and it is restored' if restored else ''}")
    first_today = True
    if numbers:
        last = json.loads(store.get(f"{MANIFESTS}{newest:012d}.json"))
        first_today = str(last.get("time", ""))[:10] != clock.today().isoformat()
    (number,) = pg.query(_RAISE.format(n=newest + 1, newest=newest))
    copy = int(number)
    data = pg.dump()
    (row,) = pg.query("SELECT (SELECT seq FROM ingest_clock), (SELECT max(version) FROM schema_migrations)")
    seq, migration = (int(v) for v in row.split("|"))
    objects = [f"{HOURLY}{copy:012d}.dump"] + ([f"{DAILY}{copy:012d}.dump"] if first_today else [])
    for name in objects:
        store.put(name, data)
    manifest = {"copy": copy, "time": clock.now().isoformat(), "clock": seq, "migration": migration,
                "sha256": hashlib.sha256(data).hexdigest(), "objects": objects}  # fmt: skip
    store.put(f"{MANIFESTS}{copy:012d}.json", json.dumps(manifest, sort_keys=True).encode())  # last
    return manifest


def choose(store: Store, migration: int) -> tuple[dict[str, Any], bytes] | None:
    """§3.11.3 step 1: the newest manifest not above ``migration`` whose dump is still in ``hourly/`` or ``daily/`` with
    its SHA-256. A dump is gone when the bucket's listing lacks it (the lifecycle rule); a listed object or a manifest
    that cannot be read stops the choice (it raises), because passing over it would load an older copy and step 3 would
    then record the newer number, losing that copy for good."""
    present = set(store.list(HOURLY)) | set(store.list(DAILY))
    for number in reversed(_numbers(store)):
        body = store.get(f"{MANIFESTS}{number:012d}.json")  # unreadable: raises
        try:
            manifest = json.loads(body)
            if int(manifest["migration"]) > migration:
                continue
            objects, digest = [str(o) for o in manifest["objects"]], str(manifest["sha256"])
        except (ValueError, KeyError, TypeError):  # not a manifest: as if absent
            continue
        for name in (o for o in objects if o in present):
            data = store.get(name)  # unreadable: raises
            if hashlib.sha256(data).hexdigest() == digest:
                return manifest, data
    return None


_SEQUENCES = """SELECT s.relname FROM pg_class s
JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid AND d.deptype IN ('a', 'i')
JOIN pg_class t ON t.oid = d.refobjid WHERE s.relkind = 'S' AND t.relname IN ({}) ORDER BY 1"""


# Step 3, and serving_gate closed with it: the stack is stopped during a restore (§3.11.2 "Serving"), and an api started
# before migrate then answers 503 instead of serving the snapshot's "open".
_MARK = """INSERT INTO public.instance_state (key, value) VALUES ('userstate_copy', '{newest}'::jsonb),
('restored', '{restored}'::jsonb),
('serving_gate', jsonb_build_object('state', 'closed', 'reason', 'es-restore', 'at', now()))
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now();
COMMIT;
"""


def restore(pg: Postgres, store: Store, clock: Clock = SYSTEM_CLOCK) -> str:
    """§3.11.3's ``es-restore``; returns what it did."""
    (migration,) = pg.query("SELECT coalesce(max(version), 0) FROM schema_migrations")
    chosen = choose(store, int(migration))
    if chosen is None:
        raise RestoreError("no copy to load: no manifest at or below this schema with its dump")
    manifest, data = chosen
    newest = _numbers(store)[-1]
    (empty,) = pg.query("SELECT NOT EXISTS (SELECT 1 FROM policy_config)")
    cold = empty == "t"
    db_copy, _ = _state(pg)
    load = cold or int(manifest["copy"]) > db_copy
    tables = list(TABLES) if cold else [t for t in TABLES if t not in CORPUS_BOUND]
    parts = [b"BEGIN;\nSET LOCAL session_replication_role = replica;\n"]
    if load:
        parts += [f"DELETE FROM public.{t};\n".encode() for t in tables]  # noqa: S608 -- TABLES' own names
        sequences = pg.query(_SEQUENCES.format(", ".join(f"'{t}'" for t in tables)))
        if cold:  # embedding_spaces first (§3.11.3: without it a cold restore loses every monitor)
            parts.append(pg.restore_sql(data, ["embedding_spaces"]))
        rest = [t for t in tables if not (cold and t == "embedding_spaces")]
        parts.append(pg.restore_sql(data, [*rest, *sequences]))
    restored = json.dumps({"at": clock.now().isoformat(), "copy": int(manifest["copy"])})
    parts.append(_MARK.format(newest=newest, restored=restored).encode())
    pg.script(b"".join(parts))
    path = "cold" if cold else "snapshot"
    what = f"loaded copy {manifest['copy']} ({len(tables)} tables)" if load else f"copy {manifest['copy']} not loaded"
    return f"es-restore: {path} path: {what}; userstate_copy {newest}; restored set: now run migrate"


def store_from_env() -> Store:  # pragma: no cover - the VM's bucket, or the drill harness's directory
    directory = os.environ.get("ES_BACKUP_DIR", "").strip()
    if directory:
        return DirectoryStore(directory)
    from es_host.google import Session  # noqa: PLC0415

    session = Session.from_metadata()
    return Bucket(session, f"{session.project}-es-backup")


def postgres_from_env() -> Postgres:
    container = os.environ.get("ES_DB_CONTAINER", "").strip() or DB_CONTAINER
    return Postgres(("/usr/bin/docker", "exec", "-i", container), os.environ.get("ES_DB_NAME", "").strip() or "es")


def main(pg: Postgres | None = None, store: Store | None = None) -> int:
    """``es-userstate-dump``'s entry (the timer, ``es-deploy``'s step-4 hook): exit 0 only when the copy exists (or
    no migration has run: nothing to copy); a refusal prints the ``ops.alert`` line."""
    from es.obs.ops_alert import alert_line  # noqa: PLC0415

    if DRILL_MARKER.exists():
        print("es-userstate-dump: not on the drill VM (Part 09 §9.10)", file=sys.stderr)
        return 2
    try:
        manifest = dump(pg or postgres_from_env(), store or store_from_env())
    except Refused as exc:
        print(alert_line("userstate-refused", "host"), flush=True)
        print(f"es-userstate-dump: refused: {exc} (RB-4)", file=sys.stderr, flush=True)
        return 1
    except Exception as exc:
        print(f"es-userstate-dump: failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    if manifest is None:
        print("es-userstate-dump: no migration has run here: nothing to copy", flush=True)
        return 0
    print(f"es-userstate-dump: copy {manifest['copy']} ({len(manifest['objects'])} object(s))", flush=True)
    return 0


def main_restore(pg: Postgres | None = None, store: Store | None = None) -> int:
    """``es-restore``'s entry (RB-4, RB-5): its line, or why it stopped (exit 1)."""
    try:
        print(restore(pg or postgres_from_env(), store or store_from_env()), flush=True)
    except Exception as exc:
        print(f"es-restore: stopped: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0
