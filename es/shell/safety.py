"""The safety-record function and its store port (spec Part 03 §3.11.1; Part 08 §8.12; Part 09 §9.1 "Storage from
containers", §9.10; REQ-C1-17; Q-81, Q-86, Q-90, Q-93; M4c.5a, ADR-078).

§3.11.1: "One application function writes a safety record, in the transaction of the change: it inserts the
``ops_journal`` row, uploads the record, then sets ``mirrored_at`` and clears ``row_image``." ``SafetyJournal.save`` is
that function; every change that restricts content calls it inside its own transaction, through ``save_record``:

=====================  =================================================================================================
``suppress``           ``es.db.suppressions.write_suppression``: every non-lift row, the automatic ones included
``purge_output``       ``es.ops.content.ai_output_purge``
``revoke_key``         ``es.shell.revoke.revoke_key``: every revocation path of Part 08 §8.3 and §8.4
``delete_account``     ``es.shell.deletion.delete_account`` (self-deletion, ``account terminate``)
``ban``                the deletion's cooldown and ``terminate``'s ``abuse`` ban; ``account suspend``
``restrict_outlet``    ``es.registry.loader.load_registry`` (each tightened outlet) and ``outlet flag … on``
``restrict_policy``    ``es.ops.policy.set_policy``: the blurb switch-off, a lower ``blurb_cap_chars`` or
                       ``verbatim_guard_k`` (never the restore gate's write)
=====================  =================================================================================================

**Upload.** ``Upload.NOW`` (the default): a failed upload raises, so the change rolls back with its row and the caller
reports it; the ``ALERT`` line is written here (Part 08 §8.4 "rolls back and alerts"). ``Upload.LATER`` (the audited
``--mirror-later``): the row commits with its image and no upload is tried; ``Upload.TRY`` (a suspension, always,
Q-93): the upload is tried and, when it fails, the row commits with its image. In both the worker's ``mirror_pending``
loop uploads it, and until then ``es.ops.ops_check``'s ``safety-record-unsaved`` row alerts (at once; after 5 minutes
for a suspension's ``ban``). ``--mirror-later`` also writes an ``ALERT`` line here; a suspension does not, so the
worker's retry has those 5 minutes.

**The object** is ``safety/<seq, 12 digits>-<8 hex of the body's SHA-256>.json``; the body is the canonical JSON of
``op``, ``table_name``, ``pk``, ``image`` and ``at`` (the row's time), so a retry rebuilds the same bytes from the row
and writes the same name again without an overwrite right. A record holds ids, flags, reasons and values: never a
document's text (I-1).

**The store port** (``SafetyStore``): ``put``, ``list`` and ``get``. ``DirectoryStore`` is the tests' and the local
stack's (``ES_SAFETY_DIR``, which ``compose.prod.yaml`` never sets); ``es.vendors.google.GoogleStore`` is Cloud Storage
in production, in the bucket
``ES_BACKUP_BUCKET`` names, through the host-pinned Google client with ``es-gcp-token``'s token. A process reads that
choice from its environment on first use (``process_store``); a process with neither has a store that refuses every
call, so a restriction fails rather than commit unrecorded. ``UNWIRED`` records nothing and is a test double only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol

import psycopg
from psycopg.types.json import Jsonb

__all__ = [
    "JOURNAL",
    "PREFIX",
    "UNWIRED",
    "DirectoryStore",
    "ReadOnlyStore",
    "SafetyJournal",
    "SafetyRecordError",
    "SafetyRecords",
    "SafetyStore",
    "SafetyStoreError",
    "Unwired",
    "Upload",
    "install_store",
    "mirror_pending",
    "object_name",
    "process_store",
    "record_body",
    "save_record",
    "store_from_env",
]

log = logging.getLogger("es.safety")

PREFIX: Final = "safety/"
ALERT: Final = "safety-record-unsaved"  # es.ops.ops_check's row of the same name


class SafetyStoreError(Exception):
    """The store refused or could not be reached. The message names the step and its class, never a body."""


class SafetyRecordError(Exception):
    """A safety record could not be saved; the change it belonged to was rolled back."""

    def __init__(self, op: str) -> None:
        super().__init__(f"the {op} safety record could not be saved")
        self.op = op


class Upload(StrEnum):
    NOW = "now"  # upload in the transaction; a failure rolls the change back
    LATER = "later"  # --mirror-later: commit with the image; the worker uploads
    TRY = "try"  # a suspension: upload now if it can, else as LATER (Q-93)


class SafetyStore(Protocol):
    """The port of §3.11.1: create an object (never overwrite one), list names under a prefix, read one."""

    async def put(self, name: str, body: bytes) -> None: ...
    async def list(self, prefix: str) -> list[str]: ...
    async def get(self, name: str) -> bytes: ...


class SafetyRecords(Protocol):
    """The safety-record function's call shape. Returns whether the record was uploaded in the transaction."""

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Mapping[str, Any],
        upload: Upload = Upload.NOW,
    ) -> bool: ...  # fmt: skip


def record_body(op: str, table_name: str, pk: Any, image: Any, at: str) -> bytes:
    """The object's bytes: canonical JSON, so the same row always gives the same bytes and name."""
    record = {"op": op, "table_name": table_name, "pk": pk, "image": image, "at": at}
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def object_name(seq: int, body: bytes) -> str:
    """``safety/<seq, 12 digits>-<8 hex digits of the content's SHA-256>.json`` (§3.11.1)."""
    if not 0 < seq < 10**12:
        raise ValueError(f"seq {seq} does not fit 12 digits")
    return f"{PREFIX}{seq:012d}-{hashlib.sha256(body).hexdigest()[:8]}.json"


# ---- the stores ------------------------------------------------------------------------------------------------------


class DirectoryStore:
    """The store as a directory (tests, the local stack): ``put`` creates the file whole or not at all and never
    replaces one; the same bytes again are a no-op (a retry), other bytes a refusal."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def _path(self, name: str) -> Path:
        if not name or ".." in Path(name).parts or Path(name).is_absolute():
            raise SafetyStoreError(f"refused object name {name!r}")
        return self.root / name

    async def put(self, name: str, body: bytes) -> None:
        path = self._path(name)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".put-")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(body)
                os.link(tmp, path)  # fails if the name exists: no overwrite
            finally:
                os.unlink(tmp)
        except FileExistsError:
            if path.read_bytes() != body:
                raise SafetyStoreError(f"put {name}: exists with other content") from None
        except OSError as exc:
            raise SafetyStoreError(f"put {name}: {type(exc).__name__}") from None

    async def list(self, prefix: str) -> list[str]:
        base = self.root
        if not base.is_dir():
            return []
        names = (p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())
        return sorted(n for n in names if n.startswith(prefix) and not Path(n).name.startswith(".put-"))

    async def get(self, name: str) -> bytes:
        try:
            return self._path(name).read_bytes()
        except OSError as exc:
            raise SafetyStoreError(f"get {name}: {type(exc).__name__}") from None


class ReadOnlyStore:
    """``ES_MODE=drill`` (Part 09 §9.10, O1): the drill reads production's records and copies and writes none, so a
    restriction made on the drill database fails rather than reach the bucket."""

    def __init__(self, inner: SafetyStore) -> None:
        self.inner = inner

    async def put(self, name: str, body: bytes) -> None:
        raise SafetyStoreError(f"put {name}: no Cloud Storage write in ES_MODE=drill (Part 09 §9.10)")

    async def list(self, prefix: str) -> list[str]:
        return await self.inner.list(prefix)

    async def get(self, name: str) -> bytes:
        return await self.inner.get(name)


class _NoStore:
    """A process with no store configured: every call fails, so no restriction commits unrecorded."""

    def __init__(self, why: str) -> None:
        self.why = why

    async def put(self, name: str, body: bytes) -> None:
        raise SafetyStoreError(f"no safety store: {self.why}")

    async def list(self, prefix: str) -> list[str]:
        raise SafetyStoreError(f"no safety store: {self.why}")

    async def get(self, name: str) -> bytes:
        raise SafetyStoreError(f"no safety store: {self.why}")


def store_from_env(environ: Mapping[str, str] | None = None) -> SafetyStore:
    """``ES_SAFETY_DIR`` → a directory; else, outside ``test``, ``ES_BACKUP_BUCKET`` → Cloud Storage (the real-client
    rule, with the storage token as its file); else a store that refuses. Under ``ES_MODE=drill`` either one is read
    only (``ReadOnlyStore``)."""
    env = os.environ if environ is None else environ
    drill = env.get("ES_MODE", "").strip() == "drill"
    directory = env.get("ES_SAFETY_DIR", "").strip()
    if directory:
        return ReadOnlyStore(DirectoryStore(directory)) if drill else DirectoryStore(directory)
    bucket = env.get("ES_BACKUP_BUCKET", "").strip()
    if not bucket:
        return _NoStore("neither ES_SAFETY_DIR nor ES_BACKUP_BUCKET is set")
    from es.vendors.google import google_store  # noqa: PLC0415 -- httpx loads only where the bucket is used

    try:
        store: SafetyStore = google_store(bucket, environ=env)
    except Exception as exc:  # the real-client rule's refusal, or a bad bucket name
        return _NoStore(str(exc))
    return ReadOnlyStore(store) if drill else store


_installed: SafetyStore | None = None


def install_store(store: SafetyStore | None) -> None:
    """Set the process's store (``None``: read the environment again on next use)."""
    global _installed  # noqa: PLW0603 -- one store per process, like the alert bridge
    _installed = store


def process_store() -> SafetyStore:
    global _installed  # noqa: PLW0603
    if _installed is None:
        _installed = store_from_env()
    return _installed


# ---- the function ----------------------------------------------------------------------------------------------------

_INSERT = "INSERT INTO ops_journal (op, table_name, pk, row_image) VALUES (%s, %s, %s, %s) RETURNING seq, at"
_MIRRORED = "UPDATE ops_journal SET mirrored_at = now(), row_image = NULL WHERE seq = %s"


def _iso(at: datetime) -> str:
    """The row's time in UTC, so a retry from another session's time zone rebuilds the same bytes."""
    return at.astimezone(UTC).isoformat()


class SafetyJournal:
    """§3.11.1's one function, over ``store`` (default: the process's store, read when first needed)."""

    def __init__(self, store: SafetyStore | None = None) -> None:
        self._store = store

    @property
    def store(self) -> SafetyStore:
        return self._store if self._store is not None else process_store()

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Mapping[str, Any],
        upload: Upload = Upload.NOW,
    ) -> bool:  # fmt: skip
        row = await (await conn.execute(_INSERT, [op, table_name, Jsonb(pk), Jsonb(dict(image))])).fetchone()
        assert row is not None  # noqa: S101 -- RETURNING of an INSERT
        seq, at = int(row[0]), row[1]
        if upload is not Upload.LATER:
            body = record_body(op, table_name, pk, dict(image), _iso(at))
            try:
                await self.store.put(object_name(seq, body), body)
            except Exception as exc:
                if upload is Upload.NOW:  # §8.4 "rolls back and alerts"; the caller reports it
                    log.error("ALERT %s: %s upload failed (%s); the change rolls back", ALERT, op, type(exc).__name__)
                    raise
                # a suspension (Q-93): the worker retries; the ops check alerts after its 5 minutes (ADR-075)
                log.warning("%s: %s record %s committed unuploaded; the worker retries", ALERT, op, seq)
                return False
            await conn.execute(_MIRRORED, [seq])
            return True
        log.error("ALERT %s: %s record %s committed unuploaded (--mirror-later); the worker uploads it", ALERT, op, seq)
        return False

    def __repr__(self) -> str:
        return f"SafetyJournal({self._store!r})"


JOURNAL: Final[SafetyRecords] = SafetyJournal()


class Unwired:
    """A test double that records nothing (no production path uses it)."""

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Mapping[str, Any],
        upload: Upload = Upload.NOW,
    ) -> bool:  # fmt: skip
        return True

    def __repr__(self) -> str:
        return "Unwired()"


UNWIRED: Final[SafetyRecords] = Unwired()


async def save_record(
    safety: SafetyRecords, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str,
    image: Mapping[str, Any], upload: Upload = Upload.NOW,
) -> bool:  # fmt: skip
    """``safety.save`` at a call point: any failure becomes ``SafetyRecordError``, raised inside the change's
    transaction so that the change rolls back. Returns whether the record was uploaded now."""
    try:
        return await safety.save(conn, op=op, table_name=table_name, pk=pk, image=image, upload=upload)
    except Exception as exc:
        raise SafetyRecordError(op) from exc


# ---- the worker's retry ----------------------------------------------------------------------------------------------

_PENDING = """
SELECT seq, op, table_name, pk, row_image, at FROM ops_journal
WHERE mirrored_at IS NULL AND row_image IS NOT NULL ORDER BY seq LIMIT %s FOR UPDATE SKIP LOCKED
"""


async def mirror_pending(
    conn: psycopg.AsyncConnection[Any], store: SafetyStore | None = None, *, limit: int = 100
) -> int:
    """Upload the committed rows that wait (``--mirror-later``, a suspension), oldest first, in one transaction that
    locks them (a second worker skips them); returns how many were uploaded. A failed upload leaves its row for the next
    pass (and ends this one), and the alert stands."""
    target = store if store is not None else process_store()
    done = 0
    async with conn.transaction():
        rows: Sequence[Any] = await (await conn.execute(_PENDING, [limit])).fetchall()
        for seq, op, table_name, pk, image, at in rows:
            body = record_body(op, table_name, pk, image, _iso(at))
            try:
                await target.put(object_name(int(seq), body), body)
            except Exception as exc:  # the bucket is down: stop the pass, so it holds its locks one timeout at most
                log.warning("safety record %s not uploaded yet: %s", seq, type(exc).__name__)
                break
            await conn.execute(_MIRRORED, [seq])
            done += 1
    return done
