"""Snapshot S1: the evaluation database, its build, its manifest and its re-materialization (spec Part 10 §10.6;
REQ-D3-01, served here and stamped by M1.9; I-4, I-6; M1.8b).

- :func:`create` (``es-eval s1 create``) is offline and idempotent. It creates the evaluation database when it is
  absent, migrates and seeds it with the product's own steps (``es.ops.migrate_and_gate.prepare``: the migration
  runner, the policy seed that never overwrites a stored key, the launch space), replaces ``search_window()`` with the
  evaluation function, and stops. A rerun changes no row: the seed inserts only missing keys, and the function is
  replaced only when absent. ``voyage_training_opt_out_at`` is never written here: HUMAN-H3 records it with M1.3's
  audited ``es-admin policy set`` between this step and the first embed.
- **The evaluation window (§10.6 "Clock", O1).** After migration, ``search_window()`` becomes the window plus
  ``now() - W``, W the end of S1's last day, so "inside the window" means inside it as of W, for reads and for
  admission. The function carries the marker comment :data:`MARK` with W; only a database bearing it is an evaluation
  database, and :func:`create` refuses to convert a migrated database that does not bear it (a product database).
  Retention never runs there: nothing here schedules a job, and the worker never connects to it.
- :func:`build` (``es-eval s1 build``) refuses, before any read of the archive, while ``voyage_training_opt_out_at``
  is unset (I-4), and again before the first embed. It runs the product's ingest (``ingest_file`` jobs through
  ``make_ingest_handler``: S1 to S4, P1 to P6) and then its embed stage, with the commit, ``extraction_vid``,
  ``registry_version`` and ``space_id`` pinned and checked. The payload SHA-256 of every record the extractor sees is
  kept beside the run (numbers, no text) for the manifest.
- :func:`write_manifest`: one text-free line a document (§10.6 "Where things live"): ``url_key``, WARC file, offset,
  length, payload digest, outlet id, ``published_at``, group key (the canonical member's ``url_key``),
  ``content_class``, ``ai_input``, and the body hash that re-materialization reproduces.
- :func:`rematerialize`: the records again by single ranged reads into the 97-day text store, each payload checked
  against its digest, then extracted and keyed as ingest keys them; the ``url_key`` set and the body hashes must match.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import subprocess
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import AsyncConnectionPool

from es.config.prices import load_prices
from es.extract.client import ExtractClient
from es.extract.service import DEFAULT_SOCKET
from es.ingest.counters import Counts
from es.ingest.embed import (
    EMBEDDED_OR_FAILED_SQL,
    HELD_PENDING_SQL,
    NEEDS_A_VECTOR_SQL,
    NEEDS_SQL,
    ORPHANS_SQL,
    SPACE_1,
    EmbedStage,
    embedding_cut,
    enqueue_orphans,
    estimated_tokens,
    make_embed_handler,
)
from es.ingest.run import make_ingest_handler
from es.ingest.tokenizer import voyage_tokenizer
from es.ingest.write import Pipeline, prepare, read_outlets
from es.ops.copy_cache import CopyCache, default_cache_dir
from es.ops.migrate_and_gate import Inputs
from es.ops.migrate_and_gate import prepare as prepare_database
from es.registry.data import read_registry
from es.registry.hosts import HostMatcher
from es.registry.loader import load_registry
from es.sources.ccnews.adapter import CcNewsSource, Extractor, production_pipeline, unit_of
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.locator import LocatorEntry, materialize, read
from es.sources.ccnews.poller import production_client
from es.sources.ccnews.records import Extracted, from_capture
from es.vendors.pinned import pinned_client
from es.vendors.voyage import VOYAGE, HttpVoyageClient, OptOutGate, VoyageClient
from es.worker import queue
from es.worker.worker import JobContext
from es_eval.judges import _refuse_in_tests
from es_eval.keys import eval_key

__all__ = [
    "MANIFEST_SCHEMA",
    "MARK",
    "S1_DAYS",
    "DigestRecorder",
    "NotEvaluationDatabaseError",
    "OptOutUnsetError",
    "Pins",
    "Rematerialized",
    "RepairHaltedError",
    "RepairPlan",
    "RepairResult",
    "S1BuildError",
    "build",
    "create",
    "default_work_dir",
    "evaluation_w",
    "manifest_changes",
    "plan_repair",
    "production_inputs",
    "read_manifest",
    "read_repair",
    "rematerialize",
    "repair",
    "require_fix",
    "require_opt_out",
    "sample_rows",
    "voyage_eval_client",
    "window_end",
    "write_manifest",
    "write_manifest_rows",
]

S1_DAYS = 21
MARK = "es-eval S1 window"  # the comment on the evaluation search_window(): "<MARK> W=<instant>"
MANIFEST_SCHEMA = "es-s1-manifest/1"
# A manifest longer than this is written as its header plus parts of this many rows, each a plain JSONL file beside it
# (M1.9, ADR-028 note of 2026-12-09): S1's 178,856 rows are 106 MB, over the host's 100 MB a file, and the text scan of
# eval/ reads plain files only (REQ-D3-02). 60,000 rows are about 36 MB.
MANIFEST_PART_ROWS = 60_000
OPT_OUT_KEY = "voyage_training_opt_out_at"
_LEASE = timedelta(hours=2)
_WORKER = "es-eval-s1"

type AsyncConn = psycopg.AsyncConnection[Any]
type Conn = psycopg.Connection[Any]


class OptOutUnsetError(RuntimeError):
    """``voyage_training_opt_out_at`` is unset in the evaluation database: no step that embeds may run (I-4)."""


class NotEvaluationDatabaseError(RuntimeError):
    """The database is not an S1 evaluation database (no evaluation window), or is one of another range."""


class S1BuildError(RuntimeError):
    """The build stopped: a pin did not hold, or a file or an embed job failed."""


def window_end(first_day: date) -> datetime:
    """W: the end of S1's last day (the start of day 22), 00:00 UTC."""
    return datetime.combine(first_day + timedelta(days=S1_DAYS), time(), UTC)


def _w_text(w: datetime) -> str:
    return w.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _window_sql(product_body: str, w: datetime) -> sql.Composed:
    # The product's own function body (``RETURN <window>``, as the pinned migrations made it) plus now() - W (§10.6
    # "Clock"). STABLE and PARALLEL SAFE like the original: now() is stable.
    return sql.SQL(
        "CREATE OR REPLACE FUNCTION search_window() RETURNS interval LANGUAGE sql STABLE PARALLEL SAFE "
        "{} + (now() - {}::timestamptz)"
    ).format(sql.SQL(product_body), sql.Literal(_w_text(w)))


_COMMENT_SQL = "SELECT obj_description('search_window()'::regprocedure, 'pg_proc')"


def _marked_w(comment: str | None) -> datetime | None:
    if not comment or not comment.startswith(MARK + " W="):
        return None
    return datetime.fromisoformat(comment.removeprefix(MARK + " W="))


def evaluation_w(conn: Conn) -> datetime:
    """W of an evaluation database, or ``NotEvaluationDatabaseError``."""
    exists = conn.execute("SELECT to_regprocedure('search_window()') IS NOT NULL").fetchone()
    w = _marked_w(conn.execute(_COMMENT_SQL).fetchone()[0]) if exists and exists[0] else None  # type: ignore[index]
    if w is None:
        raise NotEvaluationDatabaseError(
            "not an S1 evaluation database: search_window() carries no evaluation window; run `es-eval s1 create`"
        )
    return w


def _install_window(conn: Conn, w: datetime) -> str:
    exists = conn.execute("SELECT to_regprocedure('search_window()') IS NOT NULL").fetchone()
    current = _marked_w(conn.execute(_COMMENT_SQL).fetchone()[0]) if exists and exists[0] else None  # type: ignore[index]
    if current == w:
        return f"evaluation search_window() already in place (W {_w_text(w)})"
    if current is not None:
        raise NotEvaluationDatabaseError(f"this evaluation database is S1 to W {_w_text(current)}, not {_w_text(w)}")
    body = conn.execute("SELECT pg_get_function_sqlbody('search_window()'::regprocedure)").fetchone()
    if body is None or not str(body[0]).startswith("RETURN "):
        raise NotEvaluationDatabaseError("search_window() is not the product's one-expression function")
    with conn.transaction():
        conn.execute(_window_sql(str(body[0]), w))
        conn.execute(sql.SQL("COMMENT ON FUNCTION search_window() IS {}").format(sql.Literal(f"{MARK} W={_w_text(w)}")))
    return f"search_window() replaced: the window as of W {_w_text(w)} (§10.6)"


def _opt_out_state(conn: Conn) -> str:
    row = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = %s", [OPT_OUT_KEY]).fetchone()
    if row is None:
        return f"{OPT_OUT_KEY} unset: HUMAN-H3 records it with `es-admin policy set` before `es-eval s1 build`"
    return f"{OPT_OUT_KEY} recorded ({row[0]})"


def create(dsn: str, first_day: date, *, inputs: Inputs | None = None) -> list[str]:
    """``es-eval s1 create``: the evaluation database at ``dsn`` (created when absent), migrated, seeded, its window
    replaced; returns one line a step. Never resets a row; stops before anything that embeds."""
    lines: list[str] = []
    name = conninfo_to_dict(dsn).get("dbname")
    if not name:
        raise ValueError("the evaluation database's connection string names its database (dbname)")
    with psycopg.connect(make_conninfo(dsn, dbname="postgres"), autocommit=True) as admin:
        w = window_end(first_day)
        mark = f"{MARK} W={_w_text(w)}"
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name]).fetchone() is None:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(str(name))))
            # Marked at birth, so a create interrupted between the migration and the window can be finished.
            admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(sql.Identifier(str(name)), sql.Literal(mark)))
            lines.append(f"database {name}: created")
        else:
            lines.append(f"database {name}: exists")
        born = admin.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s", [name]
        ).fetchone()
    with psycopg.connect(dsn, autocommit=True) as conn:
        migrated = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()
        if migrated and migrated[0]:
            try:
                evaluation_w(conn)
            except NotEvaluationDatabaseError:
                if born is None or born[0] != mark:
                    raise NotEvaluationDatabaseError(
                        f"database {name} is migrated but is no evaluation database: refusing to replace its window"
                    ) from None
        lines += [f"{step}: {summary}" for step, summary in prepare_database(conn, inputs or Inputs())]
        lines.append(f"window: {_install_window(conn, w)}")
        lines.append(f"policy: {_opt_out_state(conn)}")
    lines.append(f"stopped: S1 days {first_day.isoformat()} to {(first_day + timedelta(days=S1_DAYS - 1)).isoformat()}")
    return lines


async def require_opt_out(conn: AsyncConn) -> str:
    """The recorded opt-out date, or ``OptOutUnsetError`` naming HUMAN-H3 (I-4)."""
    row = await (
        await conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = %s", [OPT_OUT_KEY])
    ).fetchone()
    if row is None or not row[0]:
        raise OptOutUnsetError(
            f"refused: {OPT_OUT_KEY} is unset in the evaluation database; no step that embeds runs until HUMAN-H3 "
            "records the operator's Voyage training opt-out with `es-admin policy set` (I-4; Part 02 §2.10)"
        )
    return str(row[0])


# ---- build --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pins:
    """What S1 is built at (§10.6 "Build"): the code's commit, the extractor's version, the registry, the space."""

    commit: str
    extraction_vid: str
    registry_version: int
    space_id: int


def current_commit(root: Path) -> str:
    """HEAD of the working tree, refused when tracked files are modified (S1 is built at a pinned commit)."""
    dirty = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    if dirty:
        raise S1BuildError("the working tree has modified tracked files: S1 is built at a pinned, clean commit")
    head = ["git", "-C", str(root), "rev-parse", "HEAD"]
    return subprocess.run(head, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603


@dataclass
class DigestRecorder:
    """The extractor, wrapped: it refuses a batch extracted under another ``extraction_vid`` (before anything is
    stored) and appends each record's payload SHA-256 to ``path`` (path, offset, length, digest; no text)."""

    extract: Extractor
    path: Path
    extraction_vid: str

    def __call__(self, records: Sequence[Any]) -> Any:
        batch = self.extract(records)
        if batch.results and batch.extraction_vid != self.extraction_vid:
            raise S1BuildError(f"extraction_vid {batch.extraction_vid} is not the pinned {self.extraction_vid}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for record in records:
                digest = hashlib.sha256(record.payload).hexdigest()
                handle.write(json.dumps([record.path, record.offset, record.length, digest]) + "\n")
        return batch


def read_digests(path: Path) -> dict[tuple[str, int], tuple[int, str]]:
    found: dict[tuple[str, int], tuple[int, str]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            warc, offset, length, digest = json.loads(line)
            found[(warc, int(offset))] = (int(length), digest)
    return found


@dataclass
class BuildResult:
    files_run: list[str] = field(default_factory=list)
    files_skipped: list[str] = field(default_factory=list)
    embed_jobs: int = 0
    documents: int = 0


async def _space_and_registry(conn: AsyncConn, pins: Pins, registry_dir: Path | None) -> None:
    space = await (await conn.execute("SELECT space_id FROM embedding_spaces WHERE status = 'active'")).fetchone()
    if space is None or int(space[0]) != pins.space_id:
        raise S1BuildError(f"the active space is {space and space[0]}, not the pinned space_id {pins.space_id}")
    loaded = await (await conn.execute("SELECT max(registry_version) FROM outlet_registry_versions")).fetchone()
    if loaded is None or loaded[0] is None:
        registry = (
            read_registry(pins.registry_version, registry_dir) if registry_dir else read_registry(pins.registry_version)
        )
        await load_registry(conn, registry, actor="es-eval", note="S1")
    elif int(loaded[0]) != pins.registry_version:
        raise S1BuildError(f"the database holds registry {loaded[0]}, not the pinned {pins.registry_version}")


async def _drain(
    pool: AsyncConnectionPool[Any],
    kind: str,
    handler: Callable[[JobContext], Awaitable[None]],
    rerun: str = "es-eval s1 build",
) -> int:
    """Run every claimable ``kind`` job through ``handler``, as the worker does: a ``PermanentJobError`` fails the job;
    any other error queues it again with the worker's backoff (``dead`` at its attempt limit). Either stops the build,
    and a rerun resumes: the backoff of S1's own queued jobs is released first."""
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET run_after = now() WHERE kind = %s AND state = 'queued' AND run_after > now()", [kind]
        )
    ran = 0
    while True:
        async with pool.connection() as conn:
            claimed = await queue.claim(conn, _WORKER, {kind: _LEASE})
        if claimed is None:
            return ran
        ctx = JobContext(claimed, pool)
        try:
            await handler(ctx)
            if not ctx.finished:
                async with ctx.step() as step:
                    await step.finish()
        except Exception as exc:
            async with pool.connection() as conn:
                if isinstance(exc, queue.PermanentJobError):
                    await queue.fail(conn, claimed, exc)
                    state = "failed"
                else:
                    state = await queue.retry(conn, claimed, exc) or "lost"
            raise S1BuildError(
                f"{kind} job {claimed.natural_key} stopped the build ({state}): {type(exc).__name__}: {exc}; "
                f"rerun `{rerun}` to resume"
            ) from exc
        ran += 1


async def _build(
    dsn: str,
    files: Sequence[str],
    pins: Pins,
    *,
    client: CcNewsClient,
    extract: Extractor,
    pipeline: Callable[[], Pipeline],
    voyage: Callable[[OptOutGate], VoyageClient],
    digests: Path,
    registry_dir: Path | None,
) -> BuildResult:
    result = BuildResult()
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(dsn, min_size=1, max_size=3, open=False,
                                                         kwargs={"autocommit": True})  # fmt: skip
    await pool.open()
    try:
        async with pool.connection() as conn:
            await require_opt_out(conn)  # before any read of the archive (AC-1: no Voyage call while unset)
            await _space_and_registry(conn, pins, registry_dir)
            outlets = await read_outlets(conn)
            for path in files:
                row = await (
                    await conn.execute("SELECT state::text FROM ingest_files WHERE path = %s", [path])
                ).fetchone()
                if row is not None and row[0] == "done":
                    result.files_skipped.append(path)
                    continue
                file_row = await (await conn.execute(
                    "INSERT INTO ingest_files (adapter_id, path) VALUES (1, %s) ON CONFLICT (path) DO UPDATE "
                    "SET path = EXCLUDED.path RETURNING file_id", [path],
                )).fetchone()  # fmt: skip
                if file_row is None:
                    raise S1BuildError(f"{path}: no ingest_files row")
                await queue.enqueue(conn, "ingest_file", path, payload={"file_id": int(file_row[0]), "path": path})
                result.files_run.append(path)
        matcher = HostMatcher({domain: o.rights for domain, o in outlets.items()})
        source = CcNewsSource(client, matcher, DigestRecorder(extract, digests, pins.extraction_vid))

        async def source_factory(_conn: AsyncConn) -> CcNewsSource[Any]:
            return source

        await _drain(pool, "ingest_file", make_ingest_handler(source_factory, pipeline, unit_of))
        async with pool.connection() as conn:
            await require_opt_out(conn)  # again, before the first embed
        stage = EmbedStage(lambda: voyage(stage.gate))
        result.embed_jobs = await _drain(pool, "embed", make_embed_handler(stage.client_factory, stage=stage))
        async with pool.connection() as conn:
            vids = await (await conn.execute(
                "SELECT DISTINCT v.version FROM listable_documents d "
                "JOIN pipeline_versions v ON v.version_id = d.extraction_vid"
            )).fetchall()  # fmt: skip
            open_jobs = await (await conn.execute(
                "SELECT count(*) FROM jobs WHERE kind IN ('ingest_file', 'embed') AND state <> 'succeeded'"
            )).fetchone()  # fmt: skip
            count = await (await conn.execute("SELECT count(*) FROM listable_documents")).fetchone()
        if {str(v[0]) for v in vids} - {pins.extraction_vid}:
            raise S1BuildError(f"documents carry extraction_vid {sorted(str(v[0]) for v in vids)}")
        if open_jobs and open_jobs[0]:
            raise S1BuildError(f"{open_jobs[0]} ingest or embed job(s) did not succeed: S1 is not complete")
        result.documents = int(count[0]) if count else 0
        return result
    finally:
        await pool.close()


def build(
    dsn: str,
    files: Sequence[str],
    pins: Pins,
    *,
    commit: str,
    client: CcNewsClient,
    extract: Extractor,
    pipeline: Callable[[], Pipeline],
    voyage: Callable[[OptOutGate], VoyageClient],
    digests: Path,
    registry_dir: Path | None = None,
) -> BuildResult:
    """``es-eval s1 build``: the product's ingest and embed stage over ``files`` into the evaluation database. The
    commit of the code running it (``commit``) must be the pinned one."""
    if commit != pins.commit:
        raise S1BuildError(f"the code is at {commit[:12]}, not the pinned commit {pins.commit[:12]}")
    with psycopg.connect(dsn, autocommit=True) as conn:
        evaluation_w(conn)
    return asyncio.run(_build(dsn, files, pins, client=client, extract=extract, pipeline=pipeline, voyage=voyage,
                              digests=digests, registry_dir=registry_dir))  # fmt: skip


# ---- repair (M1.9a; ADR-031) --------------------------------------------------------------------------------------

REPAIR_MAX_USD = 0.50  # the operator's stop: no request that would take the repair's spend past it (M1.9a)
REPAIR_FILE = "repair.json"  # the manifest's additive repair record, kept in the work directory until `s1 manifest`
# A halted repair's state in the work directory: when the first run began and the documents it set out to embed, so a
# resumed run counts its cap and its record from that start, not from its own (removed once the record is written).
REPAIR_PROGRESS = "repair-progress.json"
# §4.12's estimate (characters ÷ 5) ran about 9% under the tokenizer on S1; the cap checks it with this margin.
ESTIMATE_MARGIN = 1.25


class RepairHaltedError(RuntimeError):
    """The next Voyage request would take the repair's spend past its cap: the repair stops before sending it."""


@dataclass
class CappedVoyageClient:
    """The real (or fake) client with the repair's cap in front of every embed request: a request whose estimated
    cost (§4.12's characters ÷ 5, times ``ESTIMATE_MARGIN``) would take the repair past ``cap_micro`` is never sent.
    ``spent_micro`` starts at what earlier runs of a halted repair spent; spend is counted from the reported usage,
    and a request that fails after it may have been sent counts at its estimate."""

    inner: VoyageClient
    cap_micro: int
    price: Any  # es.config.prices.ModelPrice
    spent_micro: int = 0

    def embed(self, texts: Sequence[str], **kwargs: Any) -> Any:
        estimate = self.price.input_cost(math.ceil(sum(estimated_tokens(t) for t in texts) * ESTIMATE_MARGIN))
        if self.spent_micro + estimate > self.cap_micro:
            raise RepairHaltedError(
                f"the next request (about ${estimate / 1e6:.4f}) would take the repair past "
                f"${self.cap_micro / 1e6:.2f} (spent about ${self.spent_micro / 1e6:.4f}); stopped before sending it"
            )
        try:
            result = self.inner.embed(texts, **kwargs)
        except Exception:
            self.spent_micro += estimate
            raise
        self.spent_micro += self.price.input_cost(int(result.total_tokens))
        return result

    def rerank(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover -- the repair never reranks
        raise RepairHaltedError("the repair makes no rerank call")


@dataclass(frozen=True)
class RepairPlan:
    """What a repair would do, read before any call: the orphans (pending, needing a vector, in no embed job), the
    other documents that need a vector (expected 0 on S1), and the projected tokens and cost of embedding the orphans
    (the local tokenizer's counts of the cut inputs; §4.12's estimate beside them)."""

    orphans: int
    others: int
    held: int  # pending documents a live embed job holds (0 before a repair; a halted repair's own otherwise)
    tokens: int
    estimated_tokens: int
    usd: float


def plan_repair(conn: Conn, tokenizer: Callable[[], Any] | None = None) -> RepairPlan:
    """The orphans and the projection, from the evaluation database alone (no call)."""
    evaluation_w(conn)
    orphans = [row[0] for row in conn.execute(ORPHANS_SQL, [None]).fetchall()]  # LIMIT NULL: every orphan
    held = [row[0] for row in conn.execute(HELD_PENDING_SQL).fetchall()]
    needing = conn.execute(NEEDS_A_VECTOR_SQL).fetchone()
    others = int(needing[0]) - len(orphans) - int(needing[1]) if needing else 0
    ids = orphans + held
    tok = (tokenizer or voyage_tokenizer)()
    tokens = estimate = 0
    for start in range(0, len(ids), 1000):
        for row in conn.execute(NEEDS_SQL, [ids[start : start + 1000]]).fetchall():
            cut = embedding_cut(row, tok)
            tokens += cut.tokens
            estimate += estimated_tokens(cut.text)
    price = load_prices().model(SPACE_1.model)
    return RepairPlan(len(orphans), others, len(held), tokens, estimate, price.input_cost(tokens) / 1e6)


def require_fix(root: Path, fix_commit: str) -> str:
    """HEAD of a clean working tree that contains ``fix_commit`` (ADR-031's fix): the repair embeds only with the
    fixed code. Returns HEAD."""
    head = current_commit(root)
    found = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "merge-base", "--is-ancestor", fix_commit, "HEAD"],  # noqa: S607
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if found.returncode != 0:
        raise S1BuildError(f"refused: the fix commit {fix_commit[:12]} is not an ancestor of HEAD {head[:12]}")
    return head


@dataclass
class RepairResult:
    orphans: int = 0
    embed_jobs: int = 0
    embedded: int = 0
    failed: int = 0
    calls: int = 0
    tokens: int = 0
    usd: float = 0.0
    keys: list[str] = field(default_factory=list)


_SPEND_SINCE = """
SELECT count(*), coalesce(sum(input_tokens), 0), coalesce(sum(coalesce(settled_micro_usd, reserved_micro_usd)), 0)
  FROM spend_calls WHERE feature = 'embed_documents' AND created_at >= %s
"""


async def _repair(
    dsn: str, voyage: Callable[[OptOutGate], VoyageClient], cap_usd: float, price: Any, work: Path
) -> RepairResult:
    result = RepairResult()
    progress_file = work / REPAIR_PROGRESS
    progress = json.loads(progress_file.read_text(encoding="utf-8")) if progress_file.exists() else None
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(dsn, min_size=1, max_size=3, open=False,
                                                         kwargs={"autocommit": True})  # fmt: skip
    await pool.open()
    try:
        async with pool.connection() as conn:
            await require_opt_out(conn)  # I-4: no step that embeds runs while it is unset
            started = (await (await conn.execute("SELECT now()")).fetchone() or [None])[0]
            orphans = [row[0] for row in await (await conn.execute(ORPHANS_SQL, [None])).fetchall()]  # LIMIT NULL
            held = [row[0] for row in await (await conn.execute(HELD_PENDING_SQL)).fetchall()]  # a halted run's jobs
            needing = await (await conn.execute(NEEDS_A_VECTOR_SQL)).fetchone()
            others = int(needing[0]) - len(orphans) - int(needing[1]) if needing else 0
            if others:
                raise S1BuildError(f"refused: {others} other document(s) need a vector (not orphans); stop and ask")
            ids = [str(d) for d in (*orphans, *held)]
            if progress is not None:  # a resumed repair: its first run's start and documents
                started = datetime.fromisoformat(progress["started"])
                ids = sorted({*progress["ids"], *ids})
            result.orphans = len(ids)
            if not ids:
                return result  # a rerun: nothing to do, no call
            if progress is None:
                work.mkdir(parents=True, exist_ok=True)
                progress_file.write_text(json.dumps({"started": started.isoformat(), "ids": ids}) + "\n",
                                         encoding="utf-8")  # fmt: skip
            async with conn.transaction():
                _placed, result.keys = await enqueue_orphans(conn)
            spent = await (await conn.execute(_SPEND_SINCE, [started])).fetchone()
        # One client a process (EmbedStage builds it once), so the cap counts the whole repair, earlier runs included.
        before = int(spent[2]) if spent else 0
        stage = EmbedStage(lambda: CappedVoyageClient(voyage(stage.gate), round(cap_usd * 1e6), price, before))
        handler = make_embed_handler(stage.client_factory, stage=stage)
        result.embed_jobs = await _drain(pool, "embed", handler, rerun="es-eval s1 repair")
        async with pool.connection() as conn:
            open_jobs = await (await conn.execute(
                "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state IN ('queued', 'running')"
            )).fetchone()  # fmt: skip
            done = await (await conn.execute(EMBEDDED_OR_FAILED_SQL, [ids])).fetchone()
            spend = await (await conn.execute(_SPEND_SINCE, [started])).fetchone()
        if open_jobs and open_jobs[0]:
            raise S1BuildError(f"{open_jobs[0]} embed job(s) still open after the repair")
        if done is None or spend is None:
            raise S1BuildError("the repair's closing reads returned no row")
        result.embedded, result.failed = int(done[0]), int(done[1])
        if done[2]:
            raise S1BuildError(f"{done[2]} orphan(s) have neither a vector nor a recorded embed_failed_at")
        result.calls, result.tokens, result.usd = int(spend[0]), int(spend[1]), int(spend[2]) / 1e6
        return result
    finally:
        await pool.close()


def repair(
    dsn: str,
    *,
    voyage: Callable[[OptOutGate], VoyageClient],
    commit: str,
    work: Path,
    at: Callable[[], str],
    cap_usd: float = REPAIR_MAX_USD,
) -> RepairResult:
    """``es-eval s1 repair`` (M1.9a; ADR-031): embed S1's orphans with the fixed product code. Refused unless the
    database is an evaluation database and the training opt-out is recorded; refused when any other document needs a
    vector. It enqueues the orphans through ``enqueue_embed`` (the shared orphan query), drains ``embed`` with the
    product's handler and the real client behind the cap, and checks that no embed job is open and every orphan has a
    vector or a recorded ``embed_failed_at``. It never ingests, re-fetches or publishes lexical-only. A run that
    embedded writes the manifest's repair record (``commit``, ``at``, embedded, failed) to ``work``; a rerun finds
    nothing and calls nothing. A halted repair resumes on a rerun: its cap, spend and record count from the first
    run's start, kept in ``work`` (``REPAIR_PROGRESS``)."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        evaluation_w(conn)
    price = load_prices().model(SPACE_1.model)
    result = asyncio.run(_repair(dsn, voyage, cap_usd, price, work))
    if result.orphans:
        record = {"commit": commit, "at": at(), "embedded": result.embedded, "failed": result.failed}
        work.mkdir(parents=True, exist_ok=True)
        (work / REPAIR_FILE).write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
        (work / REPAIR_PROGRESS).unlink(missing_ok=True)
    return result


def read_repair(work: Path) -> dict[str, Any] | None:
    path = work / REPAIR_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


MANIFEST_FIELDS = ("warc", "offset", "length", "payload_sha256", "outlet_id", "published_at", "group_key",
                   "content_class", "ai_input", "body_sha256")  # fmt: skip


def manifest_changes(old: Iterable[Mapping[str, Any]], new: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Rows added and removed by ``url_key``, and the rows of ``old`` that changed, counted by field (a repaired
    document that becomes its group's canonical changes ``group_key`` on rows already listed)."""
    before = {row["url_key"]: row for row in old}
    after = {row["url_key"]: row for row in new}
    by_field: dict[str, int] = {}
    changed = 0
    for key in before.keys() & after.keys():
        moved = [f for f in MANIFEST_FIELDS if before[key].get(f) != after[key].get(f)]
        changed += bool(moved)
        for f in moved:
            by_field[f] = by_field.get(f, 0) + 1
    return {"added": len(after.keys() - before.keys()), "removed": len(before.keys() - after.keys()),
            "changed_rows": changed, "changed_by_field": dict(sorted(by_field.items()))}  # fmt: skip


def default_work_dir() -> Path:
    """Where ``s1 build`` keeps its pins and payload digests (numbers, no text): the user cache."""
    return default_cache_dir("s1")


def production_inputs(
    voyage: Callable[[OptOutGate], VoyageClient] | None, extract_socket: Path = DEFAULT_SOCKET
) -> dict[str, Any]:  # pragma: no cover
    """The real archive client (refused in test and drill modes), the sandboxed extract service and the production
    pipeline, as ``s1 build`` and ``s1 rematerialize`` use them on the build machine. ``extract_socket`` is where the
    extract service listens: the product's path in its container, or the path a build machine reaches it at (M1.9's
    build machine runs the service in its container and the build beside it, ADR-028)."""
    inputs: dict[str, Any] = {"client": production_client(), "extract": ExtractClient(extract_socket).extract,
                              "pipeline": production_pipeline}  # fmt: skip
    if voyage is not None:
        inputs["voyage"] = voyage
    return inputs


def voyage_eval_client(environment: Mapping[str, str], gate: OptOutGate) -> HttpVoyageClient:  # pragma: no cover
    """The real Voyage client of evaluation: the product's client class, pinned to Voyage's host, keyed from the
    operator's evaluation environment file (one Voyage project, Q-100). Refused in test and drill modes."""
    _refuse_in_tests("voyage", None)
    key = eval_key("voyage", environment).encode("ascii")
    return HttpVoyageClient(pinned_client(VOYAGE.pin, timeout=httpx.Timeout(30.0), follow_redirects=False), key, gate)


# ---- manifest -----------------------------------------------------------------------------------------------------

# S1 is what search sees at W: the listable documents (all of them live, in the evaluation window, teaser-only and
# denied included). The build ends only when no embed job is left unfinished.
_MANIFEST_SQL = """
SELECT d.url_key, f.path, d.origin_offset, d.origin_length, d.outlet_id, d.published_at, g.url_key,
       d.content_class::text, d.ai_input::text, encode(d.body_sha256, 'hex')
  FROM listable_documents d LEFT JOIN ingest_files f ON f.file_id = d.origin_file_id
  LEFT JOIN syndication_groups s ON s.group_id = d.syndication_group_id
  LEFT JOIN listable_documents g ON g.document_id = s.canonical_document_id
 ORDER BY d.url_key
"""


def write_manifest(
    conn: Conn, digests: Path, out: Path, pins: Pins, repair: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The text-free manifest of the evaluation database (§10.6), sorted by ``url_key``; returns its header. A
    document whose record has no recorded payload digest refuses the manifest. ``repair`` (the record ``s1 repair``
    wrote) is added to the header as ``repair``; the ingest pins stay the build's (M1.9a)."""
    w = evaluation_w(conn)
    recorded = read_digests(digests)
    lines: list[dict[str, Any]] = []
    for key, path, offset, length, outlet, published, group, klass, ai_input, body in conn.execute(
        _MANIFEST_SQL
    ).fetchall():
        if path is None or offset is None or length is None:
            raise S1BuildError(f"{key} has no WARC record of origin: S1 holds only what its build ingested")
        digest = recorded.get((path, int(offset)))
        if digest is None or digest[0] != int(length):
            raise S1BuildError(f"no payload digest was recorded for the record of {key}")
        lines.append({
            "url_key": key, "warc": path, "offset": int(offset), "length": int(length), "payload_sha256": digest[1],
            "outlet_id": str(outlet), "published_at": _w_text(published), "group_key": group,
            "content_class": klass, "ai_input": ai_input, "body_sha256": body,
        })  # fmt: skip
    watermark = conn.execute("SELECT seq FROM ingest_clock").fetchone()
    first_day = (w - timedelta(days=S1_DAYS)).date()
    header = {
        "kind": "header", "schema": MANIFEST_SCHEMA, "snapshot": "S1", "first_day": first_day.isoformat(),
        "last_day": (w - timedelta(days=1)).date().isoformat(), "w": _w_text(w),
        "read_model_watermark": int(watermark[0]) if watermark else 0, **asdict(pins), "documents": len(lines),
    }  # fmt: skip
    if repair is not None:
        header["repair"] = dict(repair)
    return write_manifest_rows(out, header, lines)


def _jsonl(rows: Iterable[Mapping[str, Any]]) -> str:
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def _part_name(out: Path, index: int) -> str:
    return f"{out.stem}.part-{index:03d}{out.suffix}"


def write_manifest_rows(
    out: Path, header: dict[str, Any], rows: Sequence[Mapping[str, Any]], part_rows: int = MANIFEST_PART_ROWS
) -> dict[str, Any]:
    """Write ``header`` and ``rows`` to ``out``: one file while the rows fit in ``part_rows``; otherwise ``out`` holds
    the header alone, naming its parts (``<stem>.part-NNN<suffix>`` beside it, in row order) with each part's row count
    and sha256, and each part holds its rows. Returns the header as written."""
    out.parent.mkdir(parents=True, exist_ok=True)
    for stale in out.parent.glob(f"{out.stem}.part-*{out.suffix}"):
        stale.unlink()
    if len(rows) <= part_rows:
        out.write_text(_jsonl([header, *rows]), encoding="utf-8")
        return header
    parts = []
    for index, start in enumerate(range(0, len(rows), part_rows)):
        body = _jsonl(rows[start : start + part_rows]).encode("utf-8")
        name = _part_name(out, index)
        (out.parent / name).write_bytes(body)
        parts.append({"file": name, "rows": len(rows[start : start + part_rows]),
                      "sha256": hashlib.sha256(body).hexdigest()})  # fmt: skip
    header = {**header, "parts": parts}
    out.write_text(_jsonl([header]), encoding="utf-8")
    return header


def sample_rows(rows: Sequence[Mapping[str, Any]], n: int | None, seed: int) -> list[Mapping[str, Any]]:
    """A seeded sample of ``n`` manifest rows in ``url_key`` order (all of them when ``n`` is None or covers them):
    re-materializing every record would copy the whole snapshot into the 97-day store, so REQ-D3-01's check on the
    build machine reads a sample (M1.9, ADR-028)."""
    ordered = sorted(rows, key=lambda row: str(row["url_key"]))
    if n is None or n >= len(ordered):
        return ordered
    if n < 1:
        raise ValueError("a sample of at least one record")
    return sorted(random.Random(seed).sample(ordered, n), key=lambda row: str(row["url_key"]))  # noqa: S311 (a seeded draw)


def _rows_of(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def read_manifest(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The header and the rows, from one file or from the parts its header names (each checked against its row count
    and sha256, and the total against ``documents``)."""
    rows = _rows_of(path.read_text(encoding="utf-8"))
    if not rows or rows[0].get("schema") != MANIFEST_SCHEMA:
        raise ValueError(f"{path}: not an S1 manifest ({MANIFEST_SCHEMA})")
    header = rows[0]
    if "parts" not in header:
        if len(rows) - 1 != header.get("documents"):
            raise ValueError(f"{path}: {len(rows) - 1} rows, the header says {header.get('documents')}")
        return header, rows[1:]
    if len(rows) > 1:
        raise ValueError(f"{path}: a header with parts holds no rows")
    found: list[dict[str, Any]] = []
    for part in header["parts"]:
        body = (path.parent / part["file"]).read_bytes()
        if hashlib.sha256(body).hexdigest() != part["sha256"]:
            raise ValueError(f"{part['file']}: its sha256 is not the header's")
        part_rows = _rows_of(body.decode("utf-8"))
        if len(part_rows) != part["rows"]:
            raise ValueError(f"{part['file']}: {len(part_rows)} rows, the header says {part['rows']}")
        found.extend(part_rows)
    if len(found) != header.get("documents"):
        raise ValueError(f"{path}: {len(found)} rows in its parts, the header says {header.get('documents')}")
    return header, found


@dataclass
class Rematerialized:
    checked: int = 0
    fetched: int = 0
    url_keys_missing: list[str] = field(default_factory=list)  # in the manifest, not reproduced
    url_keys_extra: list[str] = field(default_factory=list)  # reproduced, not in the manifest
    body_mismatch: list[str] = field(default_factory=list)

    @property
    def reproduced(self) -> bool:
        return not (self.url_keys_missing or self.url_keys_extra or self.body_mismatch)


def rematerialize(
    rows: Iterable[Mapping[str, Any]],
    client: CcNewsClient,
    cache: CopyCache,
    extract: Extractor,
    pipeline: Pipeline,
) -> Rematerialized:
    """Read each manifest record again by a single ranged read into ``cache`` (verified against its payload digest;
    a cached copy younger than 97 days is reused), extract and key it as ingest does, and compare."""
    wanted = {row["url_key"]: row for row in rows}
    entries = {
        key: LocatorEntry(row["warc"], int(row["offset"]), int(row["length"]), row["payload_sha256"])
        for key, row in wanted.items()
    }
    result = Rematerialized(fetched=len(materialize(client, cache, entries.values())))
    found: dict[str, str] = {}
    for key, entry in entries.items():
        capture = read(cache, entry)
        batch = extract([from_capture(capture, capture.offset)])
        observations = [r.observation for r in batch.results if isinstance(r, Extracted)]
        for prepared in prepare(pipeline, observations, Counts()):
            found[prepared.identity.canonical.url_key] = prepared.fingerprints.body_sha256.hex()
        result.checked += 1
        if key in found and found[key] != wanted[key]["body_sha256"]:
            result.body_mismatch.append(key)
    result.url_keys_missing = sorted(set(wanted) - set(found))
    result.url_keys_extra = sorted(set(found) - set(wanted))
    return result
