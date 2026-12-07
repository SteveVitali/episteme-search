"""The window under concurrent writers (M1.7a AC-8; spec Appendix G row "M1.7", Part 03 §3.14's open item; 17_F2 A5
used one writer and two readers).

For a fixed time, on one database: two ingest writers publish documents aged 55 to 95 days through the ingest clock
(``es.ingest.publish``), the window command flips ``window_days`` between 60 and 90 (``es.ops.policy.set_window``, as
``es_api``), and a retention writer purges expired documents through the call pattern (``es.worker.retention``, as
``es_worker``). Three readers check, in each of their transactions, the invariant the request path relies on: one
``REPEATABLE READ`` snapshot reads ``now() - (SELECT search_window())`` once, and both the candidate query on
``search_text`` (``listable`` and the bound) and ``listable_documents`` return only rows inside that one value, and the
same rows. A fourth reader does what EP-01 does across its two transactions (the candidates in the snapshot, hydration
through the view in the next): a row the window dropped in between is skipped, never shown outside the window.

The measurements are printed (``-s``) and recorded in the run ledger, ``docs/build/runs/M1.7a.md``.
"""

from __future__ import annotations

import asyncio
import itertools
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import psycopg

from es.ingest.publish import publish, take_clock
from es.ops.policy import set_window
from es.worker.retention import purge_expired
from tests.db import rows
from tests.db.jobs import connect
from tests.db.search_rows import mirror_mismatches, outlet
from tests.support.database import Database
from tests.support.pipeline import as_worker, run
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]
type AsyncConn = psycopg.AsyncConnection[Any]

DURATION_S = 4.0
_KEYS = itertools.count(1)

_INSERT = """
INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at, simhash64,
                       word_count, content_class, ai_input, ai_input_basis, published_at_basis, adapter_id,
                       url_canon_vid, extraction_vid, rights_vid, body_sha256, url_key_hash, url_key, url, title,
                       rights_signals)
VALUES (uuidv7(), %(outlet)s, %(registry)s, now() - make_interval(secs => %(age)s), now(), now(),
        hashtextextended(%(key)s, 0), 12, 'fulltext', 'allow', 'default', 'metadata', 1, %(v0)s, %(v1)s, %(v2)s,
        sha256(convert_to(%(key)s, 'UTF8')), substring(sha256(convert_to(%(key)s, 'UTF8')) FROM 1 FOR 16), %(key)s,
        'https://' || %(key)s, 'Window writer ' || %(key)s, '[]'::jsonb)
RETURNING document_id
"""
_SEARCH = """
INSERT INTO search_text (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, tsv_head, tsv)
SELECT published_at, document_id, outlet_id, NULL, false, to_tsvector('english', title), to_tsvector('english', title)
  FROM documents WHERE document_id = %(id)s;
INSERT INTO search_docs (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input,
                         teaser_only)
SELECT published_at, document_id, outlet_id, NULL, false, true, false FROM documents WHERE document_id = %(id)s
"""
_SNAPSHOT = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"
# The bound as the request reads it, and the inputs to compute it independently: the snapshot's now() and the stored
# day count (search_window() is that many 24-hour days).
_LO = (
    "SELECT now() - (SELECT search_window()), now(), "
    "(SELECT (value #>> '{}')::int FROM policy_config WHERE key = 'window_days')"
)
_CANDIDATES = "SELECT document_id, published_at FROM search_text WHERE listable AND published_at >= %s"
_LISTABLE = "SELECT document_id, published_at FROM search_text WHERE listable AND outlet_id = %s"  # unbounded
_VIEW = "SELECT document_id, published_at FROM listable_documents WHERE outlet_id = %s"
_HYDRATE = (
    "SELECT document_id, published_at, now(), "
    "(SELECT (value #>> '{}')::int FROM policy_config WHERE key = 'window_days') "
    "FROM listable_documents WHERE document_id = ANY (%s)"
)


@dataclass
class Tally:
    writes: int = 0
    flips: list[float] = field(default_factory=list)  # seconds per window command
    purged: int = 0
    snapshots: int = 0
    violations: list[str] = field(default_factory=list)
    hydration_drops: int = 0
    hydrations: int = 0
    errors: Counter[str] = field(default_factory=Counter)


async def _writer(dsn: str, params: dict[str, Any], stop: asyncio.Event, tally: Tally, seed: int) -> None:
    ages = itertools.cycle(range(55, 96, 3))
    for _ in range(seed):
        next(ages)
    async with await connect(dsn) as conn:
        while not stop.is_set():
            key = f"window.example/{next(_KEYS)}"
            try:
                async with conn.transaction():
                    row = await (
                        await conn.execute(_INSERT, params | {"key": key, "age": next(ages) * 86_400})
                    ).fetchone()
                    assert row is not None
                    for statement in _SEARCH.split(";"):
                        await conn.execute(statement, {"id": row[0]})
                    clock = await take_clock(conn, 1)
                    await publish(conn, [row[0]], clock)
                tally.writes += 1
            except psycopg.Error as exc:
                tally.errors[f"writer {type(exc).__name__}"] += 1
            await asyncio.sleep(0)


async def _window_flipper(dsn: str, stop: asyncio.Event, tally: Tally) -> None:
    async with await connect(dsn) as conn:
        for days in itertools.cycle((60, 90)):
            if stop.is_set():
                return
            started = time.perf_counter()
            try:
                await set_window(conn, days, actor="test", reason="concurrent writers")
                tally.flips.append(time.perf_counter() - started)
            except psycopg.Error as exc:
                tally.errors[f"window {type(exc).__name__}"] += 1
            await asyncio.sleep(0.02)


async def _retention(dsn: str, stop: asyncio.Event, tally: Tally) -> None:
    async with await connect(dsn) as conn:
        while not stop.is_set():
            try:
                async with conn.transaction():
                    _, deleted = await purge_expired(conn, batch=50)
                tally.purged += deleted
            except psycopg.Error as exc:
                tally.errors[f"retention {type(exc).__name__}"] += 1
            await asyncio.sleep(0.01)


async def _reader(dsn: str, outlet_id: Any, stop: asyncio.Event, tally: Tally) -> None:
    async with await connect(dsn) as conn:
        while not stop.is_set():
            await conn.execute(_SNAPSHOT)
            try:
                lo, now, days = await (await conn.execute(_LO)).fetchone()  # type: ignore[misc]
                candidates = dict(await (await conn.execute(_CANDIDATES, [lo])).fetchall())
                listable = dict(await (await conn.execute(_LISTABLE, [outlet_id])).fetchall())
                view = dict(await (await conn.execute(_VIEW, [outlet_id])).fetchall())
            finally:
                await conn.execute("COMMIT")
            tally.snapshots += 1
            expected = now - timedelta(days=days)  # computed here, not by search_window()
            if lo != expected:
                tally.violations.append(f"the bound {lo} is not now() - {days} days")
            inside = {d for d, p in listable.items() if p > expected}
            if set(view) != inside:
                tally.violations.append(f"view {len(view)} rows, {len(inside)} listable rows inside the window")
            if {d for d, p in candidates.items() if p > expected} != inside:
                tally.violations.append("the bounded candidates miss a listable row inside the window")
            await asyncio.sleep(0)


async def _two_step_reader(dsn: str, stop: asyncio.Event, tally: Tally) -> None:
    """EP-01's shape: candidates in the snapshot, hydration through the view in the next transaction."""
    async with await connect(dsn) as conn:
        while not stop.is_set():
            await conn.execute(_SNAPSHOT)
            try:
                lo = (await (await conn.execute(_LO)).fetchone())[0]  # type: ignore[index]
                ids = [r[0] for r in await (await conn.execute(_CANDIDATES, [lo])).fetchall()]
            finally:
                await conn.execute("COMMIT")
            await asyncio.sleep(0.005)  # let a window command land between the two
            hydrated = await (await conn.execute(_HYDRATE, [ids])).fetchall()
            tally.hydrations += 1
            tally.hydration_drops += len(ids) - len(hydrated)
            if not {d for d, *_ in hydrated} <= set(ids):
                tally.violations.append("hydration returned a row that was not a candidate")
            if any(p <= now - timedelta(days=days) for _, p, now, days in hydrated):
                tally.violations.append("hydration showed a row outside the window of its own statement")


def _seed(conn: Conn, outlet_id: Any) -> dict[str, Any]:
    params = {f"v{i}": rows.pipeline_version(conn, c) for i, c in enumerate(("url_canon", "extraction", "rights"))}
    return params | {"outlet": outlet_id, "registry": rows.registry_version(conn)}


def test_the_window_holds_for_every_reader_under_concurrent_writers(db: Database, conn: Conn) -> None:
    o = outlet(conn, "window.example")
    params = _seed(conn, o)
    tally = Tally()

    async def body() -> None:
        stop = asyncio.Event()
        tasks = [
            asyncio.create_task(_writer(as_worker(db.dsn), params, stop, tally, seed=0)),
            asyncio.create_task(_writer(as_worker(db.dsn), params, stop, tally, seed=7)),
            asyncio.create_task(_window_flipper(db.dsn_as("es_api"), stop, tally)),
            asyncio.create_task(_retention(as_worker(db.dsn), stop, tally)),
            *(asyncio.create_task(_reader(db.dsn_as("es_api"), o, stop, tally)) for _ in range(3)),
            asyncio.create_task(_two_step_reader(db.dsn_as("es_api"), stop, tally)),
        ]
        await asyncio.sleep(DURATION_S)
        stop.set()
        await asyncio.gather(*tasks)

    run(body())
    window = scalar(conn, "SELECT value FROM policy_config WHERE key = 'window_days'")
    with conn.transaction():
        while scalar(conn, "SELECT count(*) FROM documents WHERE published_at <= now() - (SELECT search_window())"):
            conn.execute(
                "SELECT purge_documents(array(SELECT document_id FROM documents "
                "WHERE published_at <= now() - (SELECT search_window()) LIMIT 5000))"
            )
    flips = sorted(tally.flips)
    print(
        f"\nwindow under concurrent writers ({DURATION_S:.0f} s): writes {tally.writes} by 2 writers; "
        f"window commands {len(flips)} (p50 {statistics.median(flips) * 1000:.1f} ms, "
        f"max {flips[-1] * 1000:.1f} ms); purged {tally.purged} by the retention writer; "
        f"reader snapshots {tally.snapshots} (3 readers), violations {len(tally.violations)}; "
        f"two-step hydrations {tally.hydrations}, candidates dropped by a window change between the two "
        f"{tally.hydration_drops}; errors {dict(tally.errors)}; final window_days {window}"
    )
    assert tally.violations == []
    assert tally.errors == Counter()
    assert tally.writes > 20 and len(flips) > 10 and tally.snapshots > 20 and tally.purged > 0
    assert scalar(conn, "SELECT count(*) FROM documents WHERE published_at <= now() - (SELECT search_window())") == 0
    assert mirror_mismatches(conn) == []
    assert scalar(conn, "SELECT count(*) FROM policy_config WHERE key = 'window_days'") == 1
    assert scalar(conn, "SELECT count(*) FROM audit_log WHERE object_id = 'window_days'") == len(flips)
    assert scalar(conn, "SELECT max(ingest_seq) FROM documents") is not None
    assert timedelta(days=window) == scalar(conn, "SELECT search_window()")
