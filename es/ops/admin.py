"""``es-admin`` (``python -m es.ops.admin``): the operator's commands (spec Part 08 §8.12; Part 04 §4.14; ADR-009).

M0.8 owns the entry and three commands; M1.3 adds ``outlet flag`` and ``policy set``, M4b.4 the rest of §8.12. Each
change takes ``--reason`` and writes one ``audit_log`` row (actor ``es-admin``) in the transaction that makes it.

- ``backfill seed``: §4.14. Every listed file whose name time lies within ``window_days`` of now gets its
  ``ingest_files`` row and an ``ingest_file`` job at priority 100, newest first; the two polled months' files outside
  the window are recorded ``skipped`` (``before_window``); then the ``ccnews_list`` schedule is enabled.
- ``backfill seed --file <path>``: re-runs one ``failed`` file: its row back to ``listed`` from offset 0 with fresh
  counters, its job queued again.
- ``ingest-file skip <path>``: records the file ``skipped`` (``operator``) and cancels its open job.
- ``job cancel <id>``: sets the job ``cancelled`` (Part 03 §3.8).

It connects with ``ES_DATABASE_URL`` (``es_api`` from migration 0002; the M0 stack's owner until then). The listings
are read with the real CC-NEWS client, which test and drill modes refuse (§11.4.5); tests call the functions below.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from es.config.settings import Settings, SettingsError
from es.db.audit import write_audit
from es.ingest.admission import window_bounds
from es.sources.ccnews.poller import INGEST_FILE, Month, fetch_listings, listing_months, production_client
from es.vendors.factory import RealClientRefusedError
from es.worker import schedules
from es.worker.kinds import REGISTRY
from es.worker.queue import cancel, enqueue

__all__ = ["ACTOR", "BACKFILL_PRIORITY", "SeedResult", "backfill_seed", "ingest_file_skip", "job_cancel", "main"]

type AsyncConn = psycopg.AsyncConnection[Any]

ACTOR = "es-admin"
BACKFILL_PRIORITY = 100
_NAME_TIME = re.compile(r"CC-NEWS-([0-9]{14})-[0-9]{5}\.warc\.gz$")


class AdminError(ValueError):
    """A command refused: nothing was written."""


@dataclass
class SeedResult:
    seeded: list[str]
    skipped: list[str]


def name_time(path: str) -> datetime:
    match = _NAME_TIME.search(path)
    if match is None:
        raise AdminError(f"not a CC-NEWS file name: {path}")
    return datetime.strptime(match.group(1), "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def months_back(now: datetime, window: timedelta) -> list[Month]:
    """Every UTC month from the window's start to now, oldest first (the listings a backfill reads)."""
    first = now - window
    months, month = [], listing_months(now)[1]
    while (month.year, month.month) >= (first.year, first.month):
        months.append(month)
        month = month.previous()
    return months[::-1]


async def backfill_seed(conn: AsyncConn, paths: Sequence[str], *, reason: str | None = None) -> SeedResult:
    """§4.14 "Seeding" over the listed ``paths``, in one transaction."""
    async with conn.transaction():
        bounds = await window_bounds(conn)
        start = bounds.now - bounds.window
        polled = {f"{m.year:04d}/{m.month:02d}" for m in listing_months(bounds.now)}
        inside = sorted((p for p in set(paths) if name_time(p) > start), key=name_time, reverse=True)
        before = sorted(p for p in set(paths) if name_time(p) <= start and "/".join(p.split("/")[2:4]) in polled)
        seeded: list[str] = []
        for rank, path in enumerate(inside):  # newest first: the claim order is (priority, run_after)
            row = await (
                await conn.execute(
                    "INSERT INTO ingest_files (adapter_id, path) VALUES (1, %s) ON CONFLICT (path) DO NOTHING "
                    "RETURNING file_id",
                    [path],
                )
            ).fetchone()
            if row is None:
                continue
            await enqueue(
                conn,
                INGEST_FILE,
                path,
                priority=BACKFILL_PRIORITY,
                run_after=bounds.now + timedelta(microseconds=rank),
                payload={"file_id": int(row[0]), "path": path},
            )
            seeded.append(path)
        for path in before:
            await conn.execute(
                "INSERT INTO ingest_files (adapter_id, path, state, state_reason) "
                "VALUES (1, %s, 'skipped', 'before_window') ON CONFLICT (path) DO NOTHING",
                [path],
            )
        await schedules.ensure(conn, REGISTRY)
        await conn.execute("UPDATE schedules SET enabled = true WHERE name = 'ccnews_list'")
        await write_audit(
            conn,
            actor=ACTOR,
            action="backfill_seed",
            object_kind="ingest_files",
            object_id="backfill",
            new={"seeded": len(seeded), "skipped_before_window": len(before), "reason": reason},
        )
    return SeedResult(seeded, before)


_REQUEUE = """
UPDATE jobs SET state = 'queued', attempts = 0, run_after = now(), finished_at = NULL, last_error = NULL,
       lease_owner = NULL, lease_expires_at = NULL, generation = generation + 1, updated_at = now()
WHERE kind = %s AND natural_key = %s AND state IN ('succeeded', 'failed', 'dead', 'cancelled')
"""


async def backfill_file(conn: AsyncConn, path: str, *, reason: str | None = None) -> None:
    """``backfill seed --file``: run one ``failed`` file again from its start."""
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT file_id, state::text FROM ingest_files WHERE path = %s FOR UPDATE", [path])
        ).fetchone()
        if row is None or row[1] != "failed":
            raise AdminError(f"{path}: not a failed file")
        await conn.execute(
            "UPDATE ingest_files SET state = 'listed', state_reason = NULL, resume_offset = 0, counters = '{}', "
            "etag = NULL, size_bytes = NULL, started_at = NULL, finished_at = NULL WHERE file_id = %s",
            [row[0]],
        )
        cur = await conn.execute(_REQUEUE, [INGEST_FILE, path])
        if cur.rowcount == 0:
            payload = {"file_id": int(row[0]), "path": path}
            await enqueue(conn, INGEST_FILE, path, priority=BACKFILL_PRIORITY, payload=payload)
        await write_audit(
            conn,
            actor=ACTOR,
            action="backfill_file",
            object_kind="ingest_file",
            object_id=path,
            old={"state": "failed"},
            new={"state": "listed", "reason": reason},
        )


async def ingest_file_skip(conn: AsyncConn, path: str, *, reason: str) -> None:
    """§4.14 "Done": record a file ``skipped`` and cancel its open job."""
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT file_id, state::text FROM ingest_files WHERE path = %s FOR UPDATE", [path])
        ).fetchone()
        if row is None:
            raise AdminError(f"{path}: no such file")
        if row[1] in ("done", "skipped"):
            raise AdminError(f"{path}: already {row[1]}")
        await conn.execute(
            "UPDATE ingest_files SET state = 'skipped', state_reason = 'operator', finished_at = now() "
            "WHERE file_id = %s",
            [row[0]],
        )
        jobs = await (
            await conn.execute(
                "SELECT job_id FROM jobs WHERE kind = %s AND natural_key = %s AND state IN ('queued', 'running')",
                [INGEST_FILE, path],
            )
        ).fetchall()
        for (job_id,) in jobs:
            await cancel(conn, int(job_id))
        await write_audit(
            conn,
            actor=ACTOR,
            action="ingest_file_skip",
            object_kind="ingest_file",
            object_id=path,
            old={"state": row[1]},
            new={"state": "skipped", "reason": reason, "cancelled_jobs": [int(j) for (j,) in jobs]},
        )


async def job_cancel(conn: AsyncConn, job_id: int, *, reason: str) -> None:
    async with conn.transaction():
        row = await (await conn.execute("SELECT state::text FROM jobs WHERE job_id = %s", [job_id])).fetchone()
        if row is None or not await cancel(conn, job_id):
            raise AdminError(f"job {job_id}: no such job, or already finished")
        await write_audit(
            conn,
            actor=ACTOR,
            action="job_cancel",
            object_kind="job",
            object_id=str(job_id),
            old={"state": row[0]},
            new={"state": "cancelled", "reason": reason},
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="es-admin")
    groups = parser.add_subparsers(dest="group", required=True)
    backfill = groups.add_parser("backfill").add_subparsers(dest="command", required=True)
    seed = backfill.add_parser("seed")
    seed.add_argument("--file")
    seed.add_argument("--reason")
    skip = groups.add_parser("ingest-file").add_subparsers(dest="command", required=True).add_parser("skip")
    skip.add_argument("path")
    skip.add_argument("--reason", required=True)
    job = groups.add_parser("job").add_subparsers(dest="command", required=True).add_parser("cancel")
    job.add_argument("job_id", type=int)
    job.add_argument("--reason", required=True)
    return parser


async def _run(args: argparse.Namespace, database_url: str) -> str:
    async with await psycopg.AsyncConnection.connect(database_url, application_name="es-admin") as conn:
        if args.group == "job":
            await job_cancel(conn, args.job_id, reason=args.reason)
            return f"job {args.job_id} cancelled"
        if args.group == "ingest-file":
            await ingest_file_skip(conn, args.path, reason=args.reason)
            return f"{args.path} skipped"
        if args.file:
            await backfill_file(conn, args.file, reason=args.reason)
            return f"{args.file} queued again"
        bounds = await window_bounds(conn)
        await conn.commit()
        client = production_client()
        try:
            listings = await asyncio.to_thread(fetch_listings, client, months_back(bounds.now, bounds.window), {})
        finally:
            client.close()
        result = await backfill_seed(conn, [p for listing in listings for p in listing.paths], reason=args.reason)
        return f"seeded {len(result.seeded)} files; {len(result.skipped)} before the window skipped"


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        print(f"es-admin: {asyncio.run(_run(args, Settings.from_env().database_url))}")
    except (SettingsError, AdminError, RealClientRefusedError, psycopg.Error) as exc:
        print(f"es-admin: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
