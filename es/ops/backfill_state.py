"""The backfill's state and progress (spec Part 04 §4.14 "Open" and "Done"; REQ-C3-18; Part 11 §11.9 GATE-G3 row 7;
M4c.9, ADR-081).

§4.14: the backfill is **open** from the seed until every backfill file is ``done``, ``skipped`` or ``failed``, nothing
is pending, and no document of those files awaits a first vector (``embed_failed_at`` excepted). It is **done** when
open ends with no ``failed`` file; a failed file is re-run (``es-admin backfill seed --file``) or recorded skipped
(``es-admin ingest-file skip``) by the operator. The launch gate waits for done; M4c.7 and GATE-G3 row 7 read this
report.

**The backfill's files** are the rows a seed wrote (``es-admin backfill seed``): the files it queued and the polled
months' files it recorded ``skipped`` (``before_window``). They are inserted in the seed's transaction, so their
``listed_at`` is that transaction's ``now()``, the ``at`` of its ``backfill_seed`` audit row; a file the poller lists
later is not one. The audit rows are kept 3 years and the ``ingest_files`` rows 104 days unless a document references
them (``es.worker.retention``), so this does not depend on the ``ingest_file`` jobs, which are purged 7 days after
they finish.

A file is **pending** while it is ``listed`` or ``processing``; one whose job is no longer queued or running (dead,
cancelled, or purged) is also **stalled**, which the operator answers (Part 03 §3.8; a dead job's file stays
``processing``). ``es.ingest.embed.backfill_open``, the embed stage's exemption, reads the seed's jobs instead and
does not see a stalled file (ADR-081). Progress is the files finished, the bytes read of the bytes known, and the
documents admitted, embedded and awaiting a first vector.

``python -m es.ops.backfill_state [--json]`` prints it and writes nothing; it runs where ``es-admin`` runs, in the
``api`` container as ``es_api`` (ADR-075 decision 6's pattern: §8.12's command table is closed). Exit 0 when the
backfill is done, 1 otherwise.

**Its own statement limit.** ``es_api`` runs with a 5 s ``statement_timeout`` (Part 03 §3.1.1), which the count of
documents awaiting a vector outgrew in production (9.2 s over 789,213 documents on 2026-12-31, M4c.7). The read-only
transaction therefore sets :data:`STATEMENT_TIMEOUT` with ``SET LOCAL``: it holds for this transaction's three reads
only, and the session (and every other statement of the role) keeps the role's 5 s. 60 s is about five times that
read scaled to the planned 1.06 M documents (12.4 s); the command writes nothing and runs by hand (M4c.7a).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal

import psycopg

from es.config.secrets import SecretFiles, database_conninfo
from es.config.settings import Settings

__all__ = ["STATEMENT_TIMEOUT", "BackfillState", "Phase", "main", "read_state", "read_transaction", "render"]

type Phase = Literal["not-seeded", "open", "done", "ended-with-failures"]

FILE_STATES = ("listed", "processing", "done", "skipped", "failed")
PENDING = ("listed", "processing")
LIVE_JOB = ("queued", "running")
STATEMENT_TIMEOUT = "60s"  # this transaction's own limit (the module docstring); the role's 5 s holds elsewhere

_FILES = """
SELECT f.file_id, f.path, f.state::text, f.state_reason, f.size_bytes, f.resume_offset,
       coalesce((f.counters ->> 'admitted')::bigint, 0), j.state::text
  FROM ingest_files f
  LEFT JOIN jobs j ON j.kind = 'ingest_file' AND j.natural_key = f.path
 WHERE f.listed_at IN (SELECT at FROM audit_log WHERE action = 'backfill_seed')
 ORDER BY f.path
"""
# The documents of those files that a first vector concerns (§4.12 "Needs a vector", as es.ingest.embed's
# backfill_open reads it): stored, pending or live, resolved, and with no row in doc_embeddings.
_DOCUMENTS = """
SELECT count(*) FILTER (WHERE e.document_id IS NOT NULL),
       count(*) FILTER (WHERE e.document_id IS NULL AND d.embed_failed_at IS NULL),
       count(*) FILTER (WHERE e.document_id IS NULL AND d.embed_failed_at IS NOT NULL)
  FROM documents d LEFT JOIN doc_embeddings e USING (document_id)
 WHERE d.origin_file_id = ANY (%(files)s) AND d.status IN ('pending', 'live') AND d.rights_signals IS NOT NULL
"""
_SEEDED = "SELECT max(at) FROM audit_log WHERE action = 'backfill_seed'"


@dataclass(frozen=True)
class BackfillState:
    seeded_at: datetime | None
    files: Mapping[str, int]  # by ingest_files.state, every state present
    stalled: Sequence[str] = ()  # pending files whose job is not queued or running
    failed: Sequence[str] = ()  # the failed files' paths, for the operator's rerun or skip
    bytes_read: int = 0
    bytes_known: int = 0  # the sizes of the files read so far (a listed file's size is unknown until its first read)
    admitted: int = 0
    embedded: int = 0
    awaiting_vector: int = 0
    embed_failed: int = 0  # excepted from "open" (§4.14)
    reasons: Sequence[str] = field(default_factory=tuple)  # why it is open, in §4.14's words

    @property
    def total(self) -> int:
        return sum(self.files.values())

    @property
    def finished(self) -> int:
        return self.total - sum(self.files[s] for s in PENDING)

    @property
    def open(self) -> bool:
        return bool(self.reasons)

    @property
    def phase(self) -> Phase:
        if self.seeded_at is None and self.total == 0:
            return "not-seeded"
        if self.open:
            return "open"
        return "ended-with-failures" if self.files["failed"] else "done"

    @property
    def done(self) -> bool:
        return self.phase == "done"

    def as_json(self) -> dict[str, Any]:
        out = asdict(self)
        out |= {"seeded_at": self.seeded_at.isoformat() if self.seeded_at else None, "files": dict(self.files),
                "stalled": list(self.stalled), "failed": list(self.failed), "reasons": list(self.reasons),
                "phase": self.phase, "open": self.open, "done": self.done, "total": self.total,
                "finished": self.finished}  # fmt: skip
        return out


@asynccontextmanager
async def read_transaction(conn: psycopg.AsyncConnection[Any]) -> AsyncIterator[None]:
    """One read-only snapshot with :data:`STATEMENT_TIMEOUT` local to it (the session's limit is untouched)."""
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        await conn.execute("SELECT set_config('statement_timeout', %s, true)", [STATEMENT_TIMEOUT])  # SET LOCAL
        yield


async def read_state(conn: psycopg.AsyncConnection[Any]) -> BackfillState:
    """§4.14's open and done over the database, read in one snapshot."""
    async with read_transaction(conn):
        rows = await (await conn.execute(_FILES)).fetchall()
        seeded = await (await conn.execute(_SEEDED)).fetchone()
        ids = [int(r[0]) for r in rows]
        docs = await (await conn.execute(_DOCUMENTS, {"files": ids})).fetchone()
    files = dict.fromkeys(FILE_STATES, 0)
    for row in rows:
        files[row[2]] += 1
    pending = [r for r in rows if r[2] in PENDING]
    embedded, awaiting, excepted = (int(v) for v in docs) if docs else (0, 0, 0)
    reasons = []
    if pending:
        reasons.append(f"{len(pending)} file(s) not yet done, skipped or failed")
    if awaiting:
        reasons.append(f"{awaiting} document(s) await a first vector")
    return BackfillState(
        seeded_at=seeded[0] if seeded else None,
        files=files,
        stalled=tuple(r[1] for r in pending if r[7] not in LIVE_JOB),
        failed=tuple(r[1] for r in rows if r[2] == "failed"),
        bytes_read=sum(int(r[5]) for r in rows if r[2] != "skipped"),
        bytes_known=sum(int(r[4]) for r in rows if r[4] is not None and r[2] != "skipped"),
        admitted=sum(int(r[6]) for r in rows),
        embedded=embedded,
        awaiting_vector=awaiting,
        embed_failed=excepted,
        reasons=tuple(reasons),
    )


def render(state: BackfillState) -> str:
    """The operator's reading: the phase, why it is open, and the progress."""
    if state.phase == "not-seeded":
        return "backfill: not seeded (es-admin backfill seed starts it; Part 04 §4.14)\n"
    pct = 100 * state.finished // state.total if state.total else 100
    lines = [
        f"backfill: {state.phase}" + (f" (seeded {state.seeded_at:%Y-%m-%dT%H:%M:%SZ})" if state.seeded_at else ""),
        f"files: {state.finished} of {state.total} finished ({pct}%): "
        + ", ".join(f"{n} {s}" for s, n in state.files.items() if n),
        f"bytes: {state.bytes_read:,} read of {state.bytes_known:,} known",
        f"documents: {state.admitted:,} admitted, {state.embedded:,} embedded, {state.awaiting_vector:,} await a first "
        f"vector, {state.embed_failed:,} excepted (embed_failed_at)",
    ]
    lines += [f"open: {r}" for r in state.reasons]
    lines += [f"stalled: {p} (its job is not queued or running)" for p in state.stalled]
    lines += [
        f"failed: {p} (re-run with es-admin backfill seed --file, or es-admin ingest-file skip)" for p in state.failed
    ]
    if state.phase == "ended-with-failures":
        lines.append("not done: open ended with failed files; the launch gate waits (Part 11 §11.9)")
    return "\n".join(lines) + "\n"


async def _run(conninfo: str) -> BackfillState:
    async with await psycopg.AsyncConnection.connect(conninfo, application_name="es-backfill-state") as conn:
        return await read_state(conn)


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - the operator's entry; tests call the above
    parser = argparse.ArgumentParser(prog="python -m es.ops.backfill_state", description="Part 04 §4.14: open or done")
    parser.add_argument("--json", action="store_true", help="the state as one JSON object")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    state = asyncio.run(_run(database_conninfo(settings, SecretFiles.from_settings(settings))))
    sys.stdout.write(json.dumps(state.as_json(), sort_keys=True) + "\n" if args.json else render(state))
    return 0 if state.done else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
