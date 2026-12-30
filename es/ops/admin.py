"""``es-admin`` (``python -m es.ops.admin``): the operator's commands (spec Part 08 §8.12; Part 04 §4.14; ADR-009).

M0.8 owns the entry and three commands; M1.2a adds ``account create`` and ``key create``, M1.3 ``outlet flag``,
``policy set`` and ``policy show``, M1.7a ``window set``, M4b.3 ``banner`` and ``terms publish``, M4b.4 the rest of
§8.12, M4c.10b ``registry load``, ``registry show`` and ``backfill reset``, M4c.10c ``account plan``. Each change
writes one ``audit_log`` row (actor ``es-admin``) in the transaction that makes it, with ``--reason`` where §8.12 shows
one.

- ``backfill seed``: §4.14. Every listed file whose name time lies within ``window_days`` of now gets its
  ``ingest_files`` row and an ``ingest_file`` job at priority 100, newest first; the two polled months' files outside
  the window are recorded ``skipped`` (``before_window``); then the ``ccnews_list`` schedule is enabled.
- ``backfill seed --file <path>``: re-runs one ``failed`` file: its row back to ``listed`` from offset 0, its job
  queued again. The counters are kept, and the job carries the failed run's cursor as ``counted_through`` and its
  object's ``etag`` as ``counted_etag``. Reading the same object, the rerun ends a segment at that cursor, its batches
  up to it add nothing and the later ones add theirs, so the file ends with an uninterrupted run's counters (§4.13,
  D-M0.8-5); its stored records are redeliveries (§3.12). A rerun that reads another object (the etag differs)
  starts the counters afresh, as a new read. A second rerun of the same object keeps the larger cursor; one whose job
  row was purged (7 days after it finished) knows only the latest.
- ``backfill reset (--reason <text> | --dry-run)``: §4.14 "Reset" (M4c.10b; Q-110; ADR-088): every CC-NEWS file inside
  the window that is ``done``, ``processing`` or ``failed`` and was read before the first registry version or is the
  current origin of no stored document, or that is ``listed`` with its job absent, ``failed`` or ``dead``, back to
  ``listed`` from offset 0 with counters ``{}`` and its job queued afresh; such a file outside the window that is
  unfinished is recorded ``skipped`` (``before_window``). Also Part 03 §3.11.3's cold-path step 4. ``--dry-run``
  prints the selection and writes nothing.
- ``registry load <n> --reason <text>``, ``registry show``: Part 02 §2.4 "The operator's load" (M4c.10b): the loader
  on the image's committed ``data/registry/us-outlets-v<n>.csv``; ``show`` prints the stored versions and the image's
  files. While no version is stored, ``backfill seed``, ``--file`` and ``reset`` refuse.
- ``ingest-file skip <path>``: records the file ``skipped`` (``operator``) and cancels its open job.
- ``job cancel <id>``: sets the job ``cancelled`` (Part 03 §3.8).
- ``account create --github-id <n> --login <name> [--plan <plan>]``: §8.3 "The operator's account" (S-64): the
  ``accounts`` row with ``tos_version = 'pre-launch'``, so the acceptance page appears at the first console sign-in.
- ``key create --account <acc_id or login> --name <name> [--scope <scope>]… [--expires-days 30|90|365]``: §8.3
  "Before the console exists": the console's own mint function (``es.shell.keys.mint_key``); the secret is printed
  once, alone, on standard output, and the log (standard error) holds only its display prefix.
- ``policy set <key> <value> --reason <text> [--ruling <id>] [--mirror-later]``: Part 02 §2.3's audited write
  (``es.ops.policy``); a ruled key (the blurb switch, ``verbatim_guard_k``) cites a recorded ruling; a restricting
  change saves its safety record (M4c.5a). ``policy show`` prints every key on
  standard output, an unset one as ``unset``.
- ``outlet flag <domain> <crawl_blocked|blurb_off|summary_disabled> <on|off> --reason <text>``: Part 02 §2.4; sets or
  clears one flag under the rights lock and re-resolves the outlet's documents (``es.registry.flags``).
- ``webhook master-replaced --reason <text>``: Part 07 §7.5's master-leak procedure (M4a.4; RB-6 cites it), run once
  the new webhook master is installed (its file must be there): every webhook monitor becomes ``suspended``,
  ``secret_reset_required``, ``prev_secret_valid_until`` null, open deliveries cancelled; each owner calls EP-14.
- ``window set <days> --reason <text>``: Part 03 §3.5.3 (M1.7a): the searchable window, 30 to 90 days, through the
  audited write (``es.ops.policy.set_window``), which refreshes ``outlet_window_stats`` in the same transaction. A
  shorter window hides older documents at once, and the daily ``retention`` deletes them: not undone by lengthening.
- ``banner set <text>``, ``banner clear``: §8.12 (M4b.3): ``console_banner``, the operator's broadcast, shown as a
  console banner and as the ``service-notice`` API notice (§8.8). One line, at most 280 characters.
- ``terms publish <terms|acceptable-use|privacy> <version> --effective <date> [--editorial]``: §8.8 (M4b.3;
  ``es.shell.terms.publish``): a material version needs 30 days' notice; ``--editorial`` changes ``current`` only.
  From M4b.4 the version's text must exist as ``legal/<doc>/<version>.md`` (ADR-070).
- M4b.4 (§8.12's remaining rows): ``account show|suspend|unsuspend|terminate`` and ``key revoke [--mirror-later]``
  and ``signup pause|resume`` (``es.ops.accounts``); ``legal list|show|add|state|replied`` (``es.shell.legal``);
  ``ai-output purge``, ``suppression apply|lift`` and ``llm clear-vendor-block`` (``es.ops.content``);
  ``outlet flag … --request <id> [--mirror-later]``. ``account show`` and ``legal list|show`` print on standard
  output; ``legal add`` prints the request id and, when due, the one reply.
- ``account plan <acc_id or login> <plan> --reason <text>``: §8.12 as Q-111 amends it (M4c.10c; ADR-089;
  ``es.ops.accounts.account_plan``): a plan of ``config/quotas.toml``; the plan it already has writes nothing.

It connects as ``es_api`` (Part 03 §3.2.3, §8.12; migration 0002) with ``ES_DATABASE_URL`` and, in production, the
role's password from the ``es-db`` secret file (``es.config.secrets``). The listings are read with the real CC-NEWS
client, which test and drill modes refuse (§11.4.5); tests call the functions below.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from es.clock import SYSTEM_CLOCK
from es.config.quotas import Quotas, QuotasError, load_quotas
from es.config.secrets import SecretFiles, SecretMissingError, database_conninfo
from es.config.settings import Settings, SettingsError
from es.console.legal import versions_on_disk
from es.db.audit import write_audit
from es.ids import IdPrefix, InvalidIdError, format_id, parse_id
from es.ingest.admission import window_bounds
from es.monitors import lifecycle
from es.monitors.secrets import load_master
from es.obs.ops_alert import install_alert_bridge
from es.ops import accounts, content
from es.ops.accounts import AccountCommandError
from es.ops.content import OPERATOR_BASES, ContentCommandError
from es.ops.policy import POLICY_KEYS, PolicyError, parse_value, set_policy, set_window, show_policy
from es.registry.data import REGISTRY_DIR, RegistryRefusedError, read_registry, registry_path
from es.registry.flags import OUTLET_FLAGS, FlagError, set_outlet_flag
from es.registry.loader import LoadResult, load_registry, registry_loaded, summary
from es.shell import legal, terms
from es.shell.keys import ALL_SCOPES, EXPIRY_DAYS, MintedKey, MintError, mint_key
from es.shell.legal import DMCA_ELEMENTS, Dmarc, LegalError, LegalKind, LegalState
from es.shell.redaction import install_redaction
from es.shell.safety import SafetyRecordError
from es.sources.ccnews.poller import INGEST_FILE, Month, fetch_listings, listing_months, production_client
from es.vendors.factory import RealClientRefusedError
from es.worker import schedules
from es.worker.kinds import REGISTRY
from es.worker.queue import cancel, enqueue

__all__ = [
    "ACTOR",
    "BACKFILL_PRIORITY",
    "ResetLine",
    "ResetResult",
    "SeedResult",
    "account_create",
    "backfill_reset",
    "backfill_seed",
    "banner_clear",
    "banner_set",
    "ingest_file_skip",
    "job_cancel",
    "key_create",
    "main",
    "registry_load",
    "registry_show",
]

log = logging.getLogger("es.ops.admin")

type AsyncConn = psycopg.AsyncConnection[Any]

ACTOR = "es-admin"
BACKFILL_PRIORITY = 100
_NAME_TIME = re.compile(r"CC-NEWS-([0-9]{14})-[0-9]{5}\.warc\.gz$")
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")  # GitHub's login form
PRE_LAUNCH_TOS = "pre-launch"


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
    """§4.14 "Seeding" over the listed ``paths``, in one transaction; refused while no registry version is stored
    (Part 02 §2.4; Q-110)."""
    async with conn.transaction():
        await require_registry(conn)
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


# A second rerun of the same object keeps the larger counted prefix: a rerun that failed before the first one's
# cursor counted nothing up to it (D-M0.8-5).
_REQUEUE = """
UPDATE jobs SET state = 'queued', attempts = 0, run_after = now(), finished_at = NULL, last_error = NULL,
       lease_owner = NULL, lease_expires_at = NULL, generation = generation + 1, updated_at = now(),
       payload = payload || jsonb_build_object(
         'counted_through', greatest(%(counted)s::bigint, CASE WHEN payload->>'counted_etag' = %(etag)s::text
                                     THEN coalesce((payload->>'counted_through')::bigint, 0) ELSE 0 END),
         'counted_etag', %(etag)s::text)
WHERE kind = %(kind)s AND natural_key = %(path)s AND state IN ('succeeded', 'failed', 'dead', 'cancelled')
"""


async def backfill_file(conn: AsyncConn, path: str, *, reason: str | None = None) -> None:
    """``backfill seed --file``: run one ``failed`` file again from its start (refused while no registry version is
    stored)."""
    async with conn.transaction():
        await require_registry(conn)
        row = await (
            await conn.execute(
                "SELECT file_id, state::text, resume_offset, etag FROM ingest_files WHERE path = %s FOR UPDATE",
                [path],
            )
        ).fetchone()
        if row is None or row[1] != "failed":
            raise AdminError(f"{path}: not a failed file")
        counted, etag = int(row[2]), row[3]  # the failed run's cursor and object: what it counted (its counters stay)
        await conn.execute(
            "UPDATE ingest_files SET state = 'listed', state_reason = NULL, resume_offset = 0, "
            "etag = NULL, size_bytes = NULL, started_at = NULL, finished_at = NULL WHERE file_id = %s",
            [row[0]],
        )
        cur = await conn.execute(_REQUEUE, {"counted": counted, "etag": etag, "kind": INGEST_FILE, "path": path})
        if cur.rowcount == 0:
            payload = {"file_id": int(row[0]), "path": path, "counted_through": counted, "counted_etag": etag}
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


# ---- the registry and the reset (Part 02 §2.4 "The operator's load", Part 04 §4.14 "Reset"; Q-110; ADR-088) ------

NO_REGISTRY = "no outlet registry is loaded: run es-admin registry load 1 first (Part 02 §2.4)"
_COMMITTED = re.compile(r"us-outlets-v([1-9][0-9]*)\.csv")


async def require_registry(conn: AsyncConn) -> None:
    """The backfill commands' refusal while no registry version is stored: a file read then stores nothing."""
    if not await registry_loaded(conn):
        raise AdminError(NO_REGISTRY)


def committed_versions(directory: Path) -> list[int]:
    """The registry versions the release image holds (``data/registry/us-outlets-v<n>.csv``), in order."""
    found = (_COMMITTED.fullmatch(p.name) for p in directory.glob("us-outlets-v*.csv"))
    return sorted(int(m.group(1)) for m in found if m)


async def registry_load(conn: AsyncConn, version: int, *, reason: str, directory: Path | None = None) -> LoadResult:
    """``registry load <n>``: §2.4's loader on the image's committed version ``n`` (never a path, so a stored version
    is exactly a file of the release, ADR-005), actor ``es-admin``, the reason as the version's note. The loader's
    refusals become one ``AdminError`` naming them; a version stored with the same SHA-256 changes nothing."""
    directory = REGISTRY_DIR if directory is None else directory
    for needed in sorted({1, version}):  # every later version is checked against version 1's in-scope set
        if not registry_path(needed, directory).is_file():
            held = ", ".join(str(v) for v in committed_versions(directory)) or "none"
            raise AdminError(f"{registry_path(needed, directory).name} is not in this release (it holds version(s) "
                             f"{held})")  # fmt: skip
    try:
        return await load_registry(conn, read_registry(version, directory), actor=ACTOR, note=reason)
    except RegistryRefusedError as exc:
        raise AdminError(f"registry version {version} refused: {'; '.join(exc.problems)}") from None


_STORED_VERSIONS = (
    "SELECT registry_version, file_sha256, row_count, loaded_at, note FROM outlet_registry_versions "
    "ORDER BY registry_version"
)


async def registry_show(conn: AsyncConn, *, directory: Path | None = None) -> list[str]:
    """``registry show``: one line per stored version, then each committed version of the image and whether it is
    stored. Writes nothing."""
    directory = REGISTRY_DIR if directory is None else directory
    async with conn.transaction():
        rows = await (await conn.execute(_STORED_VERSIONS)).fetchall()
    stored = {int(r[0]): bytes(r[1]) for r in rows}
    lines = [
        f"stored: version {v}  sha256 {bytes(sha).hex()[:12]}  {n} rows  loaded {at.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"
        f"  note: {note if note else '-'}"
        for v, sha, n, at, note in rows
    ] or ["stored: none"]
    for version in committed_versions(directory):
        digest = hashlib.sha256(registry_path(version, directory).read_bytes()).digest()
        state = ("not stored" if version not in stored
                 else "stored" if stored[version] == digest else "stored with another SHA-256")  # fmt: skip
        lines.append(f"image: version {version}  sha256 {digest.hex()[:12]}  {state}")
    return lines


BEFORE_REGISTRY = "before the registry"
NO_DOCUMENT = "no stored document"
LISTED_NO_JOB = "listed without a live job"
REQUEUE, SKIP, IN_FLIGHT = "requeue", "skip", "in flight, not reset"

# The CC-NEWS files a reset may select, with what its rule reads: the file read before the first stored version, the
# file the current origin of no stored document, and its ingest_file job (Part 04 §4.14 "Reset"). `files` NULL reads
# every file; a list re-reads the locked ones. A path with no CC-NEWS name time is never selected (the window rule
# reads it), so one odd row cannot abort the whole reset.
_RESET_FILES = """
SELECT f.file_id, f.path, f.state::text, f.resume_offset, f.counters,
       coalesce(f.started_at < (SELECT min(loaded_at) FROM outlet_registry_versions), false),
       NOT EXISTS (SELECT FROM documents d WHERE d.origin_file_id = f.file_id),
       j.job_id, j.state::text, coalesce(j.lease_expires_at > now(), false),
       substring(j.last_error FROM ':([A-Za-z0-9_.-]+)$')
  FROM ingest_files f
  LEFT JOIN jobs j ON j.kind = 'ingest_file' AND j.natural_key = f.path
 WHERE f.adapter_id = 1 AND f.state <> 'skipped' AND f.path ~ %(name)s
   AND (%(files)s::integer[] IS NULL OR f.file_id = ANY (%(files)s))
 ORDER BY f.file_id
"""
_LOCK_JOBS = "SELECT FROM jobs WHERE job_id = ANY (%s) ORDER BY job_id FOR UPDATE"
_LOCK_FILES = "SELECT FROM ingest_files WHERE file_id = ANY (%s) ORDER BY file_id FOR UPDATE"
_RESET_FILE = """
UPDATE ingest_files SET state = 'listed', state_reason = NULL, etag = NULL, size_bytes = NULL, started_at = NULL,
       finished_at = NULL, resume_offset = 0, counters = '{}'
 WHERE file_id = %s
"""
# Queued afresh: a fresh claim's attempts, the payload a seed writes (no counted prefix), a new generation (an older
# claim is fenced, §4.13 "stale worker commits"); the priority is kept (a poll file stays at 10).
_RESET_JOB = """
UPDATE jobs SET state = 'queued', attempts = 0, generation = generation + 1, lease_owner = NULL,
       lease_expires_at = NULL, last_error = NULL, finished_at = NULL, run_after = %(run_after)s,
       payload = %(payload)s, updated_at = now()
 WHERE job_id = %(job)s
"""
_SKIP_FILE = (
    "UPDATE ingest_files SET state = 'skipped', state_reason = 'before_window', finished_at = now() WHERE file_id = %s"
)


@dataclass(frozen=True)
class ResetLine:
    """One selected file and what the reset does with it."""

    file_id: int
    path: str
    state: str
    clause: str
    action: str
    job_id: int | None
    job_state: str | None
    resume_offset: int
    counters: dict[str, Any]
    error: str | None = None

    def render(self) -> str:
        job = self.job_state or "no job"
        if self.error:
            job += f" {self.error}"
        return f"{self.path}  {self.state}  {self.clause} ({job})  {self.action}"


@dataclass
class ResetResult:
    lines: list[ResetLine] = field(default_factory=list)

    def count(self, action: str, clause: str | None = None) -> int:
        return sum(1 for x in self.lines if x.action == action and (clause is None or x.clause == clause))

    def totals(self) -> str:
        return (
            f"reset {self.count(REQUEUE)} files ({BEFORE_REGISTRY} {self.count(REQUEUE, BEFORE_REGISTRY)}, "
            f"{NO_DOCUMENT} {self.count(REQUEUE, NO_DOCUMENT)}, {LISTED_NO_JOB} {self.count(REQUEUE, LISTED_NO_JOB)}); "
            f"{self.count(SKIP)} outside the window skipped; {self.count(IN_FLIGHT)} in flight left"
        )


def _reset_lines(rows: Sequence[tuple[Any, ...]], start: datetime) -> list[ResetLine]:
    """§4.14 "Reset"'s rule over ``_RESET_FILES``'s rows. Never selected: a ``skipped`` file (the query leaves it
    out), a cancelled job (an operator's act), a ``listed`` file whose job is queued or running; a read in flight
    under a live lease is listed but left. Inside the window a candidate is queued afresh; outside it an unfinished
    one is recorded ``skipped``, and a finished one is left as it is."""
    lines = []
    for file_id, path, state, offset, counters, before, no_document, job_id, job_state, live, error in rows:
        if job_state == "cancelled":
            continue
        if state in ("done", "processing", "failed") and (before or no_document):
            clause = BEFORE_REGISTRY if before else NO_DOCUMENT
        elif state == "listed" and job_state in (None, "failed", "dead"):
            clause = LISTED_NO_JOB
        else:
            continue
        if job_state == "running" and live:
            action = IN_FLIGHT
        elif name_time(path) > start:  # the seed's rule for "inside the window"
            action = REQUEUE
        elif state in ("processing", "listed"):
            action = SKIP
        else:
            continue
        lines.append(ResetLine(int(file_id), path, state, clause, action, None if job_id is None else int(job_id),
                               job_state, int(offset), dict(counters), error))  # fmt: skip
    return lines


async def backfill_reset(conn: AsyncConn, *, reason: str | None = None, dry_run: bool = False) -> ResetResult:
    """``backfill reset``: Part 04 §4.14 "Reset" (also Part 03 §3.11.3's cold-path step 4), in one transaction.

    It reads the selection, then locks the jobs in ``job_id`` order and then the files in ``file_id`` order (§3.4:
    the fence first, then the file rows, as a worker batch takes them, so the two cannot deadlock), reads the
    selection again under those locks, and acts on it: one ``audit_log`` row per file. ``es_api``'s 5 s statement
    timeout bounds every lock wait: past it the transaction rolls back, nothing is written, and the command can run
    again. ``dry_run`` reads and writes nothing. Refused while no registry version is stored."""
    if not dry_run and not reason:
        raise AdminError("backfill reset needs --reason (or --dry-run)")
    async with conn.transaction():
        await require_registry(conn)
        bounds = await window_bounds(conn)
        start = bounds.now - bounds.window
        select: dict[str, Any] = {"files": None, "name": _NAME_TIME.pattern}
        lines = _reset_lines(await (await conn.execute(_RESET_FILES, select)).fetchall(), start)
        acted = [x for x in lines if x.action != IN_FLIGHT]
        if dry_run or not acted:
            return ResetResult(lines)
        jobs = sorted({x.job_id for x in acted if x.job_id is not None})
        await conn.execute(_LOCK_JOBS, [jobs])
        await conn.execute(_LOCK_FILES, [sorted(x.file_id for x in acted)])
        locked = {x.file_id: x.job_id for x in acted}
        select["files"] = list(locked)
        again = _reset_lines(await (await conn.execute(_RESET_FILES, select)).fetchall(), start)
        # A file whose job appeared since the first read (a concurrent seed or poll) holds a job this run did not lock:
        # it is left, and is then a listed file with a queued job.
        again = [x for x in again if x.job_id == locked[x.file_id]]
        result = ResetResult([x for x in lines if x.action == IN_FLIGHT] + again)
        requeue = sorted((x for x in again if x.action == REQUEUE), key=lambda x: name_time(x.path), reverse=True)
        for rank, line in enumerate(requeue):  # newest first, as the seed orders them: the claim order is
            run_after = bounds.now + timedelta(microseconds=rank)  # (priority, run_after)
            payload = {"file_id": line.file_id, "path": line.path}
            await conn.execute(_RESET_FILE, [line.file_id])
            if line.job_id is None:
                await enqueue(conn, INGEST_FILE, line.path, priority=BACKFILL_PRIORITY, run_after=run_after,
                              payload=payload)  # fmt: skip
            else:
                await conn.execute(_RESET_JOB, {"run_after": run_after, "payload": Jsonb(payload), "job": line.job_id})
            await _reset_audit(conn, line, {"state": "listed", "reason": reason})
        if any(x.job_id is not None for x in requeue):
            await conn.execute("NOTIFY jobs")  # delivered at commit: the worker claims at once
        for line in (x for x in again if x.action == SKIP):
            await conn.execute(_SKIP_FILE, [line.file_id])
            cancelled = line.job_id is not None and await cancel(conn, line.job_id)
            await _reset_audit(conn, line, {"state": "skipped", "state_reason": "before_window", "reason": reason,
                                            "cancelled_job": line.job_id if cancelled else None})  # fmt: skip
    return result


async def _reset_audit(conn: AsyncConn, line: ResetLine, new: dict[str, Any]) -> None:
    await write_audit(
        conn, actor=ACTOR, action="backfill_reset", object_kind="ingest_file", object_id=line.path,
        old={"state": line.state, "resume_offset": line.resume_offset, "counters": line.counters,
             "clause": line.clause, "job_state": line.job_state},
        new=new,
    )  # fmt: skip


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


_WEBHOOK_LOCKS = "SELECT FROM monitors WHERE channel = 'webhook' ORDER BY monitor_id FOR NO KEY UPDATE"


async def webhook_master_replaced(conn: AsyncConn, *, reason: str) -> int:
    """§7.5's master-leak procedure (RB-6, Part 09 §9.13; REQ-C5-10; ADR-064), run once the new master is installed:
    every webhook monitor becomes ``suspended``, ``secret_reset_required``, with ``prev_secret_valid_until`` null and
    its open deliveries ``cancelled`` (M4a.1's ``master_replaced``), and one audit row records the count. Each owner
    then calls EP-14. Running it again finds the monitors already reset and changes nothing but their frozen time."""
    async with conn.transaction():
        await conn.execute(_WEBHOOK_LOCKS)  # monitor_id order, the outbox's order (ADR-064)
        moved = await lifecycle.master_replaced(conn)
        await write_audit(
            conn, actor=ACTOR, action="webhook_master_replaced", object_kind="monitors", object_id="webhook",
            new={"status_reason": lifecycle.SECRET_RESET, "monitors": moved, "reason": reason},
        )  # fmt: skip
    return moved


async def account_create(
    conn: AsyncConn, *, github_id: int, login: str, plan: str = "free", quotas: Quotas | None = None
) -> UUID:
    """§8.3 "The operator's account": insert the ``accounts`` row (``tos_version = 'pre-launch'``); returns its id."""
    if github_id <= 0:
        raise AdminError("--github-id is a positive GitHub user id")
    if not _LOGIN.match(login):
        raise AdminError("--login is a GitHub login (letters, digits and single hyphens, at most 39)")
    try:
        (quotas or load_quotas()).plan(plan)
    except QuotasError as exc:
        raise AdminError(str(exc)) from None
    async with conn.transaction():
        try:
            row = await (
                await conn.execute(
                    "INSERT INTO accounts (account_id, github_user_id, github_login, plan, tos_version, "
                    "tos_accepted_at, eligibility_affirmed_at) VALUES (uuidv7(), %s, %s, %s, %s, now(), now()) "
                    "RETURNING account_id",
                    [github_id, login, plan, PRE_LAUNCH_TOS],
                )
            ).fetchone()
        except psycopg.errors.UniqueViolation:
            raise AdminError("an account with this GitHub id exists") from None
        if row is None:  # pragma: no cover - RETURNING of a successful INSERT always has a row
            raise RuntimeError("accounts insert returned no row")
        account_id: UUID = row[0]
        # No login or GitHub id in the audit row: it outlives the account (§8.11), and those identify a person.
        await write_audit(
            conn, actor=ACTOR, action="account_create", object_kind="account",
            object_id=format_id(IdPrefix.ACCOUNT, account_id), new={"plan": plan, "tos_version": PRE_LAUNCH_TOS},
        )  # fmt: skip
    return account_id


async def _account_id(conn: AsyncConn, account: str) -> UUID:
    """An ``acc_`` id, or a GitHub login naming exactly one account."""
    if account.startswith(f"{IdPrefix.ACCOUNT.value}_"):
        try:
            return parse_id(account, IdPrefix.ACCOUNT)
        except InvalidIdError as exc:
            raise AdminError(str(exc)) from None
    rows = await (
        await conn.execute("SELECT account_id FROM accounts WHERE lower(github_login) = lower(%s)", [account])
    ).fetchall()
    if len(rows) != 1:
        raise AdminError(f"--account {account!r} names {len(rows)} accounts; give its acc_ id")
    return UUID(str(rows[0][0]))


async def key_create(
    conn: AsyncConn,
    *,
    account: str,
    name: str,
    scopes: Sequence[str] | None = None,
    expires_days: int | None = None,
    quotas: Quotas | None = None,
    ip_key: bytes,
) -> MintedKey:
    """§8.3 "Before the console exists": the console's mint function, with its audit row (the prefix, never the
    secret). The caller shows ``MintedKey.key`` once. ``ip_key`` keys the account's ``key_mint`` row."""
    async with conn.transaction():
        account_id = await _account_id(conn, account)
        try:
            minted = await mint_key(
                conn, account_id=account_id, name=name, scopes=scopes or ALL_SCOPES, expires_days=expires_days,
                quotas=quotas, ip_key=ip_key,
            )  # fmt: skip
        except MintError as exc:
            raise AdminError(str(exc)) from None
        await write_audit(
            conn, actor=ACTOR, action="key_create", object_kind="api_key",
            object_id=format_id(IdPrefix.KEY, minted.key_id),
            new={
                "account": format_id(IdPrefix.ACCOUNT, account_id), "display_prefix": minted.display_prefix,
                "scopes": list(minted.scopes),
                "expires_at": minted.expires_at.isoformat() if minted.expires_at else None,
            },
        )  # fmt: skip
    return minted


BANNER_KEY = "console_banner"


async def banner_set(conn: AsyncConn, text: str) -> int:
    """``banner set``: ``console_banner`` = ``{"message": text}`` through the audited write; returns its version."""
    try:
        change = await set_policy(conn, BANNER_KEY, {"message": text.strip()}, actor=ACTOR, reason="banner set")
    except PolicyError as exc:
        raise AdminError(str(exc)) from None
    return change.version


async def banner_clear(conn: AsyncConn) -> int:
    """``banner clear``: ``console_banner`` = null; refused when no banner is set."""
    row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s", [BANNER_KEY])).fetchone()
    await conn.commit()
    if row is None or row[0] is None:
        raise AdminError("no banner is set")
    try:
        change = await set_policy(conn, BANNER_KEY, None, actor=ACTOR, reason="banner clear")
    except PolicyError as exc:
        raise AdminError(str(exc)) from None
    return change.version


def _utc(text: str) -> datetime:
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an ISO 8601 time") from None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date (YYYY-MM-DD)") from None


def _account_parser(groups: Any) -> None:
    accounts = groups.add_parser("account").add_subparsers(dest="command", required=True)
    account = accounts.add_parser("create")
    account.add_argument("--github-id", type=int, required=True)
    account.add_argument("--login", required=True)
    account.add_argument("--plan", default="free")
    accounts.add_parser("show").add_argument("account", help="acc_ id or GitHub login")
    for name in ("suspend", "unsuspend", "terminate"):
        change = accounts.add_parser(name)
        change.add_argument("account", help="acc_ id or GitHub login")
        change.add_argument("--reason", required=True)
    plan = accounts.add_parser("plan")
    plan.add_argument("account", help="acc_ id or GitHub login")
    plan.add_argument("plan", help="the plan's name (refused unless the quotas define it)")
    plan.add_argument("--reason", required=True)
    keys = groups.add_parser("key").add_subparsers(dest="command", required=True)
    key = keys.add_parser("create")
    key.add_argument("--account", required=True, help="acc_ id or GitHub login")
    key.add_argument("--name", required=True)
    key.add_argument("--scope", action="append", choices=ALL_SCOPES, dest="scopes", help="repeat; default all six")
    key.add_argument("--expires-days", type=int, choices=sorted(EXPIRY_DAYS))
    revoke = keys.add_parser("revoke")
    revoke.add_argument("key", help="key_ id or display prefix")
    revoke.add_argument("--mirror-later", action="store_true")
    signup = groups.add_parser("signup").add_subparsers(dest="command", required=True)
    for name in ("pause", "resume"):
        signup.add_parser(name).add_argument("--reason")


def _legal_parser(groups: Any) -> None:
    legal = groups.add_parser("legal").add_subparsers(dest="command", required=True)
    legal.add_parser("list").add_argument("--open", action="store_true", help="only requests not closed")
    legal.add_parser("show").add_argument("request_id")
    add = legal.add_parser("add")
    add.add_argument("--kind", required=True, choices=[k.value for k in LegalKind])
    add.add_argument("--url", action="append", default=[], dest="urls", help="a target URL; repeat")
    add.add_argument("--element", action="append", default=[], choices=tuple(DMCA_ELEMENTS),
                     help="a DMCA element the notice contains; repeat")  # fmt: skip
    add.add_argument("--domain", help="publisher_request: the outlet's domain")
    add.add_argument("--scope", choices=("url_key", "host", "host_prefix", "outlet"), help="publisher_request")
    add.add_argument("--effect", choices=("remove", "ai_off", "blurb_off", "crawl_blocked"), help="publisher_request")
    add.add_argument("--dmarc", choices=[d.value for d in Dmarc], help="publisher_request: the email's DMARC result")
    add.add_argument("--received", type=_utc, help="when it arrived (ISO 8601, UTC unless an offset is given)")
    for name in ("name", "email", "org", "notes"):
        add.add_argument(f"--{name}")
    state = legal.add_parser("state")
    state.add_argument("request_id")
    state.add_argument("state", choices=[s.value for s in LegalState])
    state.add_argument("--reason", required=True)
    state.add_argument("--element", action="append", default=[], choices=tuple(DMCA_ELEMENTS), help="arrived")
    state.add_argument("--dmarc", choices=[d.value for d in Dmarc], help="the DMARC result that arrived")
    legal.add_parser("replied").add_argument("request_id")


def _content_parser(groups: Any) -> None:
    purge = groups.add_parser("ai-output").add_subparsers(dest="command", required=True).add_parser("purge")
    purge.add_argument("document", help="doc_ id")
    purge.add_argument("--reason", required=True)
    purge.add_argument("--request")
    purge.add_argument("--ai-off", action="store_true", help="also a document-scope ai_off suppression (policy)")
    purge.add_argument("--mirror-later", action="store_true")
    suppression = groups.add_parser("suppression").add_subparsers(dest="command", required=True)
    apply = suppression.add_parser("apply")
    scope = apply.add_mutually_exclusive_group(required=True)
    for name in ("document", "url", "host", "host-prefix"):
        scope.add_argument(f"--{name}")
    apply.add_argument("--effect", required=True, choices=("remove", "ai_off", "blurb_off"))
    apply.add_argument("--basis", required=True, choices=OPERATOR_BASES)
    apply.add_argument("--reason", required=True)
    apply.add_argument("--request")
    apply.add_argument("--mirror-later", action="store_true")
    lift = suppression.add_parser("lift")
    lift.add_argument("ids", nargs="+", help="suppression ids")
    lift.add_argument("--reason", required=True)
    lift.add_argument("--request")
    groups.add_parser("llm").add_subparsers(dest="command", required=True).add_parser(
        "clear-vendor-block"
    ).add_argument("--reason")


def _backfill_and_registry_parsers(groups: Any) -> None:
    backfill = groups.add_parser("backfill").add_subparsers(dest="command", required=True)
    seed = backfill.add_parser("seed")
    seed.add_argument("--file")
    seed.add_argument("--reason")
    reset = backfill.add_parser("reset").add_mutually_exclusive_group(required=True)
    reset.add_argument("--reason")
    reset.add_argument("--dry-run", action="store_true", help="print the selection; write nothing")
    registry = groups.add_parser("registry").add_subparsers(dest="command", required=True)
    load = registry.add_parser("load")
    load.add_argument("version", type=int, help="the committed version number (data/registry/us-outlets-v<n>.csv)")
    load.add_argument("--reason", required=True)
    registry.add_parser("show")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="es-admin")
    groups = parser.add_subparsers(dest="group", required=True)
    _backfill_and_registry_parsers(groups)
    skip = groups.add_parser("ingest-file").add_subparsers(dest="command", required=True).add_parser("skip")
    skip.add_argument("path")
    skip.add_argument("--reason", required=True)
    job = groups.add_parser("job").add_subparsers(dest="command", required=True).add_parser("cancel")
    job.add_argument("job_id", type=int)
    job.add_argument("--reason", required=True)
    _account_parser(groups)
    _legal_parser(groups)
    _content_parser(groups)
    policy = groups.add_parser("policy").add_subparsers(dest="command", required=True)
    policy_set = policy.add_parser("set")
    policy_set.add_argument("key", choices=sorted(POLICY_KEYS))
    policy_set.add_argument("value")
    policy_set.add_argument("--reason", required=True)
    policy_set.add_argument("--ruling", help="the recorded operator ruling a ruled key's change cites")
    policy_set.add_argument("--mirror-later", action="store_true")
    policy.add_parser("show")
    window = groups.add_parser("window").add_subparsers(dest="command", required=True).add_parser("set")
    window.add_argument("days", type=int, help="30 to 90")
    window.add_argument("--reason", required=True)
    flag = groups.add_parser("outlet").add_subparsers(dest="command", required=True).add_parser("flag")
    flag.add_argument("domain")
    flag.add_argument("flag", choices=OUTLET_FLAGS)
    flag.add_argument("state", choices=("on", "off"))
    flag.add_argument("--reason", required=True)
    flag.add_argument("--request", help="the legal_requests id the change answers (§8.10)")
    flag.add_argument("--mirror-later", action="store_true")
    banner = groups.add_parser("banner").add_subparsers(dest="command", required=True)
    banner.add_parser("set").add_argument("text")
    banner.add_parser("clear")
    publish = groups.add_parser("terms").add_subparsers(dest="command", required=True).add_parser("publish")
    publish.add_argument("doc", choices=tuple(terms.DOCS))
    publish.add_argument("version", help="YYYY-MM-DD")
    publish.add_argument("--effective", type=_date, required=True, help="YYYY-MM-DD (UTC)")
    publish.add_argument("--editorial", action="store_true", help="change current only; no notice")
    webhook = groups.add_parser("webhook").add_subparsers(dest="command", required=True).add_parser("master-replaced")
    webhook.add_argument("--reason", required=True)
    return parser


async def _policy(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.command == "show":
        print("\n".join(await show_policy(conn)), flush=True)  # the policy on standard output, one key a line
        return "policy shown"
    if POLICY_KEYS[args.key].command != "policy set":
        raise AdminError(f"{args.key} is set by the `{POLICY_KEYS[args.key].command}` command")
    try:
        change = await set_policy(conn, args.key, parse_value(args.key, args.value), actor=ACTOR, reason=args.reason,
                                  ruling=args.ruling, mirror_later=args.mirror_later)  # fmt: skip
    except PolicyError as exc:
        raise AdminError(str(exc)) from None
    return f"policy {change.key} set (version {change.version})"


async def _window(conn: AsyncConn, args: argparse.Namespace) -> str:
    try:
        change = await set_window(conn, args.days, actor=ACTOR, reason=args.reason)
    except PolicyError as exc:
        raise AdminError(str(exc)) from None
    return (
        f"window set to {change.new} days (was {change.old}; version {change.version}); outlet_window_stats refreshed"
    )


async def _outlet_flag(conn: AsyncConn, args: argparse.Namespace) -> str:
    try:
        on = args.state == "on"
        result = await set_outlet_flag(conn, args.domain, args.flag, on, actor=ACTOR, reason=args.reason,
                                       request_ref=args.request, mirror_later=args.mirror_later)  # fmt: skip
    except FlagError as exc:
        raise AdminError(str(exc)) from None
    return (
        f"outlet {result.domain}: {result.flag} {args.state}; documents re-resolved: {result.documents_reresolved}; "
        f"summaries deleted: {result.summaries_deleted}"
    )


async def _registry(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.command == "show":
        print("\n".join(await registry_show(conn)), flush=True)  # on standard output, as `policy show`
        return "registry shown"
    result = await registry_load(conn, args.version, reason=args.reason)
    return "; ".join(summary(result))


async def _backfill(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.command == "reset":
        reset = await backfill_reset(conn, reason=args.reason, dry_run=args.dry_run)
        if args.dry_run:
            print("\n".join([*(x.render() for x in reset.lines), reset.totals()]), flush=True)
            return f"dry run, nothing written: {reset.totals()}"
        return reset.totals() if reset.lines else "reset: nothing selected, nothing written"
    if args.file:
        await backfill_file(conn, args.file, reason=args.reason)
        return f"{args.file} queued again"
    # Before the listing is read: a refused seed builds no client and makes no network call (Q-110).
    async with conn.transaction():
        await require_registry(conn)
        bounds = await window_bounds(conn)
    client = production_client()
    try:
        listings = await asyncio.to_thread(fetch_listings, client, months_back(bounds.now, bounds.window), {})
    finally:
        client.close()
    result = await backfill_seed(conn, [p for listing in listings for p in listing.paths], reason=args.reason)
    return f"seeded {len(result.seeded)} files; {len(result.skipped)} before the window skipped"


async def _cancel_or_skip(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.group == "job":
        await job_cancel(conn, args.job_id, reason=args.reason)
        return f"job {args.job_id} cancelled"
    await ingest_file_skip(conn, args.path, reason=args.reason)
    return f"{args.path} skipped"


async def _webhook(conn: AsyncConn, args: argparse.Namespace, files: SecretFiles | None) -> str:
    if files is None:
        raise AdminError("webhook master-replaced reads es-app-keys.webhook_master; no secret files were given")
    load_master(files)  # the new master is installed: its file is there (its value is not used here)
    moved = await webhook_master_replaced(conn, reason=args.reason)
    return f"webhook master replaced: {moved} webhook monitors now need EP-14 (secret_reset_required)"


async def _banner(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.command == "set":
        return f"banner set (version {await banner_set(conn, args.text)})"
    return f"banner cleared (version {await banner_clear(conn)})"


async def _terms(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.version not in versions_on_disk(args.doc):
        raise AdminError(f"legal/{args.doc}/{args.version}.md does not exist: a published version has its text")
    try:
        change = await terms.publish(conn, args.doc, args.version, args.effective, editorial=args.editorial,
                                     actor=ACTOR)  # fmt: skip
    except PolicyError as exc:
        raise AdminError(str(exc)) from None
    return f"{change.key} = {json.dumps(change.new)} (version {change.version})"


async def _account(conn: AsyncConn, args: argparse.Namespace, files: SecretFiles | None) -> str:
    if args.command == "create":
        account_id = await account_create(conn, github_id=args.github_id, login=args.login, plan=args.plan)
        return f"account {format_id(IdPrefix.ACCOUNT, account_id)} created"
    if args.command == "show":
        print("\n".join(await accounts.account_show(conn, args.account)), flush=True)
        return "account shown"
    if args.command == "suspend":
        done = await accounts.account_suspend(conn, args.account, reason=args.reason)
        saved = "" if done.record_saved else "; its safety record is not saved yet (the worker retries; alert)"
        return (f"account {format_id(IdPrefix.ACCOUNT, done.account_id)} suspended; {done.sessions_ended} sessions "
                f"ended{saved}")  # fmt: skip
    if args.command == "unsuspend":
        account_id = await accounts.account_unsuspend(conn, args.account, reason=args.reason)
        return f"account {format_id(IdPrefix.ACCOUNT, account_id)} unsuspended"
    if args.command == "plan":
        change = await accounts.account_plan(conn, args.account, args.plan, reason=args.reason)
        ref = format_id(IdPrefix.ACCOUNT, change.account_id)
        return (
            f"{ref}: plan {change.old} → {change.new}" if change.changed else f"{ref} is already on plan {change.new}"
        )
    if files is None:
        raise AdminError("account terminate reads es-app-keys.identity_key; no secret files were given")
    account_id = await accounts.account_terminate(conn, args.account, reason=args.reason,
                                                  identity_key=files.require("es-app-keys.identity_key"))  # fmt: skip
    return f"account {format_id(IdPrefix.ACCOUNT, account_id)} terminated; its GitHub identity banned 12 months"


async def _key(conn: AsyncConn, args: argparse.Namespace, files: SecretFiles | None) -> str:
    if args.command == "revoke":
        revoked = await accounts.key_revoke(conn, args.key, mirror_later=args.mirror_later)
        return f"key {revoked.display_prefix} ({format_id(IdPrefix.KEY, revoked.key_id)}) revoked: operator"
    if files is None:
        raise AdminError("key create reads es-app-keys.ip_key; no secret files were given")
    minted = await key_create(
        conn, account=args.account, name=args.name, scopes=args.scopes, expires_days=args.expires_days,
        ip_key=files.require("es-app-keys.ip_key"),
    )  # fmt: skip
    print(minted.key, flush=True)  # the secret, once, alone on standard output (§8.3)
    return f"key {minted.display_prefix} ({format_id(IdPrefix.KEY, minted.key_id)}) created"


async def _signup(conn: AsyncConn, args: argparse.Namespace) -> str:
    version = await accounts.signup_set(conn, open_=args.command == "resume", reason=args.reason)
    return f"sign-up {'resumed' if args.command == 'resume' else 'paused'} (version {version})"


async def _legal(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.command in ("list", "show"):
        lines = await (legal.list_requests(conn, open_only=args.open) if args.command == "list"
                       else legal.show_request(conn, args.request_id))  # fmt: skip
        print("\n".join(lines), flush=True)  # requester text is escaped (§8.10)
        return f"legal {args.command}"
    if args.command == "replied":
        sent = await legal.mark_replied(conn, args.request_id, actor=ACTOR)
        return f"legal request {args.request_id}: the reply recorded as sent at {sent:%Y-%m-%dT%H:%M:%SZ}"
    if args.command == "state":
        old, new = await legal.set_state(conn, args.request_id, LegalState(args.state), actor=ACTOR,
                                         reason=args.reason, elements=args.element,
                                         dmarc=Dmarc(args.dmarc) if args.dmarc else None)  # fmt: skip
        return f"legal request {args.request_id}: {old} -> {new}"
    kind = LegalKind(args.kind)
    foreign = [f"--{n}" for n in ("domain", "scope", "effect", "dmarc") if getattr(args, n) is not None]
    if kind is not LegalKind.PUBLISHER and foreign:
        raise AdminError(f"{', '.join(foreign)}: a publisher_request's checklist, not a {kind}'s")
    if kind is not LegalKind.DMCA and args.element:
        raise AdminError(f"--element: a dmca_notice's checklist, not a {kind}'s")
    statements: dict[str, Any] = {}
    verification: dict[str, Any] = {}
    if kind is LegalKind.DMCA:
        statements["elements"] = {e: e in args.element for e in DMCA_ELEMENTS}
    if kind is LegalKind.PUBLISHER:
        statements.update(scope=args.scope, effect=args.effect)
        verification.update(method="dmarc", domain=args.domain or "", dmarc=args.dmarc,
                            checked_at=SYSTEM_CLOCK.now().strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
    added = await legal.add_request(
        conn, kind, actor=ACTOR, target_urls=args.urls, statements=statements, verification=verification,
        requester={"name": args.name, "email": args.email, "org": args.org}, notes=args.notes,
        received_at=args.received,
    )  # fmt: skip
    print(f"request {added.request_id}  {added.kind}  {added.state}", flush=True)  # the id the one reply quotes
    if added.missing:
        print(f"missing: {', '.join(added.missing)}", flush=True)
    if added.reply_due_on is not None:
        print(f"the one reply is due by {added.reply_due_on} (legal show {added.request_id} prints it; record it "
              f"with legal replied {added.request_id}):", flush=True)  # fmt: skip
        print(legal.reply_text(added.request_id, added.received_at, added.missing), flush=True)
    return f"legal request {added.request_id} entered: {added.state}"


async def _content(conn: AsyncConn, args: argparse.Namespace) -> str:
    if args.group == "llm":
        at = await content.clear_vendor_block(conn, reason=args.reason)
        return f"vendor block (set {at}) cleared"
    if args.group == "ai-output":
        done = await content.ai_output_purge(conn, args.document, reason=args.reason, request_ref=args.request,
                                             ai_off=args.ai_off, mirror_later=args.mirror_later)  # fmt: skip
        extra = f"; ai_off suppression {done.suppression.suppression_id}" if done.suppression else ""
        return f"{args.document}: summary {'purged' if done.summary_deleted else 'absent'}{extra}"
    if args.command == "lift":
        lifted = await content.suppression_lift(conn, args.ids, reason=args.reason, request_ref=args.request)
        return (f"lift {lifted.suppression_id}: {len(lifted.documents)} documents re-resolved, "
                f"{len(lifted.restored)} restored, {len(lifted.putback)} queued for put-back")  # fmt: skip
    scope = content.parse_scope(document=args.document, url=args.url, host=args.host, host_prefix=args.host_prefix)
    applied = await content.suppression_apply(conn, scope, args.effect, args.basis, reason=args.reason,
                                              request_ref=args.request, mirror_later=args.mirror_later)  # fmt: skip
    return (f"suppression {applied.suppression_id}: {len(applied.documents)} documents, "
            f"{applied.summaries_deleted} summaries deleted")  # fmt: skip


_BY_GROUP = {"policy": _policy, "banner": _banner, "terms": _terms, "outlet": _outlet_flag, "window": _window,
             "job": _cancel_or_skip, "ingest-file": _cancel_or_skip, "signup": _signup, "legal": _legal,
             "ai-output": _content, "suppression": _content, "llm": _content, "registry": _registry,
             "backfill": _backfill}  # fmt: skip


async def _run(args: argparse.Namespace, conninfo: str, files: SecretFiles | None = None) -> str:
    async with await psycopg.AsyncConnection.connect(conninfo, application_name="es-admin") as conn:
        if args.group == "account":
            return await _account(conn, args, files)
        if args.group == "key":
            return await _key(conn, args, files)
        if args.group in _BY_GROUP:
            return await _BY_GROUP[args.group](conn, args)
        return await _webhook(conn, args, files)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command. Outcomes go to the log (standard error); only ``key create`` writes standard output: the
    new key, once."""
    if not log.handlers:
        handler = install_redaction(logging.StreamHandler(sys.stderr))  # §8.4: no key or credential in a log line
        handler.setFormatter(logging.Formatter("es-admin: %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
        # An ALERT line of a command also writes ops.alert (Part 09 §9.11): this logger does not propagate, so the
        # bridge is on it as well as on the root, where the other modules' records arrive.
        log.addHandler(install_alert_bridge("admin"))
    args = _parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        files = SecretFiles.from_settings(settings)
        log.info("%s", asyncio.run(_run(args, database_conninfo(settings, files), files)))
    except (
        SettingsError, SecretMissingError, AdminError, RealClientRefusedError, psycopg.Error, AccountCommandError,
        ContentCommandError, LegalError, SafetyRecordError,
    ) as exc:  # fmt: skip
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
