"""The recorded three-file backfill (M4c.9; spec Part 04 §4.14 "The backfill command … Results do not depend on file
order, with the two exceptions stated in 4.9"; §4.9 "Recaptures"; §4.13 "Counters"; REQ-C3-18; D-M0.8-5).

Three synthetic WARC files (§11.4.4: "recorded WARC" in a behavior test is a synthetic fixture), built here from
M0.7's authored pages and served by the loopback archive, go through the pipeline into two empty databases, forwards
in one and backwards in the other, as ``ingest_file`` jobs run them. Outside §4.9's two exceptions the rows agree;
a ``url_key`` captured in two files ends with the later capture's text and the earliest ``first_seen_at`` in both
orders (its id may differ); a document that matches two groups joins one and never merges them.

D-M0.8-5: a file that fails halfway and is re-run by ``backfill seed --file`` ends with an uninterrupted run's
counters."""

from __future__ import annotations

import html
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from es.ingest.counters import COST_KEYS
from es.ingest.dedup import hamming
from es.ops import admin
from es.sources.ccnews.adapter import unit_of
from es.sources.ccnews.client import CcNewsClient
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.dedup_pages import LATER_DATE, dedup_page
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    KilledError,
    age_delta,
    as_worker,
    ccnews_source,
    job,
    load_fixture_registry,
    run,
    run_embeds,
    test_pipeline,
)
from tests.support.warcgen import Page, build_warc, english_paragraphs

FILES = {  # newest last; the seed claims newest first (§4.14 "Order"), a re-read may come in any order
    "f1": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260130000000-00201.warc.gz",
    "f2": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131000000-00202.warc.gz",
    "f3": "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201060000-00203.warc.gz",
}
RECAPTURED = "gazette.example/news/pool-hours"
BRIDGE = "licensed-ledger.test/news/lantern-walk-and-valley-bridge"


# M0.7's pages are written in an invented lexicon, which language detection reads as not English; each gets an
# English lead of M0.5's prose, seeded by its story, so the copies of one story stay copies and the pipeline admits
# them. A recapture's two captures get leads of their own, so the later one is a material change.
_STORY = {"mirror-original": "mirror", "mirror-copy": "mirror", "wire-1": "wire", "wire-2": "wire", "wire-3": "wire",
          "reprint-original": "reprint", "reprint-comments": "reprint", "trim-original": "trim", "trim-copy": "trim",
          "review-original": "review", "review-rewrite": "review"}  # fmt: skip


def _lead(key: str) -> list[str]:
    return english_paragraphs(f"m4c9:{_STORY.get(key, key)}", 220)


def _page(base: Page, key: str, url: str, paragraphs: list[str]) -> Page:
    lede = paragraphs[0].split(". ")[0].rstrip(".") + "."
    head = (f'<meta charset="utf-8"><title>{html.escape(base.title)}</title>'
            f'<meta name="description" content="{html.escape(lede)}">')  # fmt: skip
    body = "".join(f"<p>{html.escape(p, quote=False)}</p>" for p in paragraphs)
    return replace(base, key=key, url=url, description=lede, paragraphs=tuple(paragraphs), head=head,
                   body_html=f"<article><h1>{html.escape(base.title)}</h1>{body}</article>")  # fmt: skip


def _english(key: str) -> Page:
    p = dedup_page(key)
    return _page(p, key, p.url, [*_lead(key), *p.paragraphs])


# The two groups the bridge matches (§4.9 "Order": "a document matching two groups joins one"): the bodies S and T
# are 4 bits apart, too far for rung 2, and the bridge's body U is 2 bits from each; S and T each hold U whole and a
# paragraph more. Found once by search over these seeds; the test checks the distances on the stored rows.
_U = english_paragraphs("m4c9:two-groups", 400)
_S = [*_U, *english_paragraphs("m4c9:two-groups-228", 30)]
_T = [*_U, *english_paragraphs("m4c9:two-groups-230", 30)]
GROUP_S = {"gazette.example/news/harbor-ferry", "conflicting-lines.test/mirror/harbor-ferry"}
GROUP_T = {"wire-desk.example/stories/harbor-ferry", "gazette.example/news/harbor-ferry-wire"}


def _two_groups(name: str) -> list[Page]:
    base = _english("mirror-original")
    urls = {"f1": ("gazette.example/news/harbor-ferry", "wire-desk.example/stories/harbor-ferry"),
            "f2": ("conflicting-lines.test/mirror/harbor-ferry", "gazette.example/news/harbor-ferry-wire")}  # fmt: skip
    if name == "f3":
        return [_page(base, "bridge", f"https://{BRIDGE}", _U)]
    s_url, t_url = urls[name]
    return [_page(base, f"s-{name}", f"https://{s_url}", _S), _page(base, f"t-{name}", f"https://{t_url}", _T)]


def _pages() -> dict[str, list[Page]]:
    base, material = _english("recapture-base"), _english("recapture-material")
    assert material.warc_date == LATER_DATE and base.url == material.url
    return {
        "f1": [_english(k) for k in ("mirror-original", "wire-1", "reprint-original", "quote-a", "trim-original")]
        + [base, *_two_groups("f1")],
        "f2": [_english(k) for k in ("mirror-copy", "wire-2", "review-original", "quote-b", "trim-copy")]
        + _two_groups("f2"),
        "f3": [_english(k) for k in ("reprint-comments", "wire-3", "review-rewrite")] + [*_two_groups("f3"), material],
    }


def _serve(archive: FixtureServer) -> None:
    for name, pages in _pages().items():
        data, _records = build_warc(name, pages)
        archive.put(FILES[name], data)


_DOCS = """
SELECT d.document_id, d.url_key, d.status::text, d.content_class::text, d.ai_input::text, d.body_sha256, d.simhash64,
       d.outlet_id, d.crawled_at, d.first_seen_at, d.word_count, d.title, d.syndication_group_id, t.body,
       f.path, d.origin_offset
  FROM documents d LEFT JOIN document_texts t USING (document_id) JOIN ingest_files f ON f.file_id = d.origin_file_id
 ORDER BY d.url_key
"""
_COMPARED = ("document_id", "status", "content_class", "ai_input", "body_sha256", "simhash64", "outlet_id",
             "crawled_at", "first_seen_at", "word_count", "title", "body", "path", "origin_offset")  # fmt: skip


async def _rows(dsn: str, sql: str = _DOCS, params: Any = None) -> list[dict[str, Any]]:
    async with await connect(dsn) as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        names = [c.name for c in cur.description or ()]
        return [dict(zip(names, r, strict=True)) for r in await cur.fetchall()]


async def _backfill(dsn: str, client: CcNewsClient, order: list[str]) -> dict[str, dict[str, Any]]:
    """Each file of ``order`` as its ``ingest_file`` job, then the embeds: the documents by ``url_key``."""
    from es.ingest.run import register_units, run_unit

    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    for name in order:
        unit = unit_of(FILES[name])
        async with await connect(as_worker(dsn)) as conn:
            file_id = (await register_units(conn, [unit]))[unit.unit_key]
        async with job(
            as_worker(dsn), "ingest_file", unit.unit_key, {"file_id": file_id, "path": unit.unit_key}
        ) as ctx:
            await run_unit(ctx, ccnews_source(client, delta=delta), test_pipeline(), unit, file_id)
    await run_embeds(dsn, FakeVoyage())
    return {r["url_key"]: r for r in await _rows(dsn)}


def _groups(docs: dict[str, dict[str, Any]]) -> set[frozenset[str]]:
    """The syndication groups as sets of ``url_key`` (their ids are minted per database)."""
    by: dict[Any, set[str]] = {}
    for key, doc in docs.items():
        if doc["syndication_group_id"] is not None:
            by.setdefault(doc["syndication_group_id"], set()).add(key)
    return {frozenset(members) for members in by.values()}


def test_three_files_give_the_same_rows_forwards_and_backwards_outside_the_two_exceptions(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    _serve(archive)

    async def body() -> None:
        forwards = await _backfill(db.dsn, client, ["f1", "f2", "f3"])
        backwards = await _backfill(db2.dsn, client, ["f3", "f2", "f1"])
        assert set(forwards) == set(backwards) and len(forwards) == 19
        hops = {(a, b): hamming(forwards[a]["simhash64"], forwards[b]["simhash64"])
                for a in GROUP_S for b in GROUP_T | {BRIDGE}}  # fmt: skip
        assert {d for (_a, b), d in hops.items() if b != BRIDGE} == {4} and {
            d for (_a, b), d in hops.items() if b == BRIDGE} <= {1, 2, 3}  # fmt: skip

        # Outside the exceptions: every compared column of every row, and every group the bridge does not touch.
        exceptions = {RECAPTURED, BRIDGE}
        diffs = [(key, column) for key in sorted(set(forwards) - exceptions) for column in _COMPARED
                 if forwards[key][column] != backwards[key][column]]  # fmt: skip
        assert diffs == []
        untouched = [
            {g for g in _groups(docs) if not g & (GROUP_S | GROUP_T | {BRIDGE})} for docs in (forwards, backwards)
        ]
        assert untouched[0] == untouched[1] and len(untouched[0]) >= 2  # the mirror and wire stories, in both orders

        # Exception 1: the recaptured url_key ends with the later capture's text and the earliest first_seen_at.
        material = _english("recapture-material")
        later = " ".join([material.title, *material.paragraphs])
        for docs in (forwards, backwards):
            doc = docs[RECAPTURED]
            assert doc["path"] == FILES["f3"] and doc["body"].split() == later.split()
        assert forwards[RECAPTURED]["first_seen_at"] == backwards[RECAPTURED]["first_seen_at"]
        assert forwards[RECAPTURED]["first_seen_at"] <= forwards[RECAPTURED]["crawled_at"]
        assert forwards[RECAPTURED]["body_sha256"] == backwards[RECAPTURED]["body_sha256"]

        # Exception 2: forwards, the bridge comes last and matches both groups by rung 2; it joins one, the other is
        # left as it was, and the two are never merged. Backwards it comes first, and the S and T copies each join
        # the bridge's group (a star on it): the order dependence §4.9 states.
        ahead = _groups(forwards)
        joined = [g for g in ahead if BRIDGE in g]
        assert len(joined) == 1 and joined[0] in (GROUP_S | {BRIDGE}, GROUP_T | {BRIDGE})
        assert (GROUP_T if joined[0] >= GROUP_S else GROUP_S) in ahead
        assert _groups(backwards) >= {frozenset(GROUP_S | GROUP_T | {BRIDGE})}

    run(body())


async def _fail_halfway(dsn: str, client: CcNewsClient) -> tuple[int, Any, dict[str, int]]:
    """f1 read until its first batch commits, then failed as the reader fails ``object_changed``: the file id, the
    age delta and its counters then."""
    from es.ingest.run import register_units, run_unit

    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    unit = unit_of(FILES["f1"])
    async with await connect(as_worker(dsn)) as conn:
        file_id = (await register_units(conn, [unit]))[unit.unit_key]
    payload = {"file_id": file_id, "path": unit.unit_key}
    async with job(as_worker(dsn), "ingest_file", unit.unit_key, payload) as ctx:
        with pytest.raises(KilledError):
            await run_unit(ctx, ccnews_source(client, delta=delta, fail_after=1), test_pipeline(), unit, file_id)
    async with await connect(dsn) as conn:
        await conn.execute("UPDATE ingest_files SET state = 'failed', state_reason = 'object_changed'")
        await conn.execute("UPDATE jobs SET state = 'failed', finished_at = now() WHERE kind = 'ingest_file'")
    return file_id, delta, await _counters(dsn)


def _uncosted(counters: dict[str, int]) -> dict[str, int]:
    return {k: v for k, v in counters.items() if k not in COST_KEYS}


@pytest.mark.parametrize("segment_docs", [2, 3], ids=["same-segments", "shifted-segments"])
def test_a_failed_file_re_run_from_its_start_ends_with_an_uninterrupted_runs_counters(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient, segment_docs: int
) -> None:
    """D-M0.8-5: f1 fails after its first batch commits; ``backfill seed --file`` runs it again from offset 0. Its
    stored records are redeliveries, so the rows do not change, and the counters equal those of f1 read once,
    uninterrupted, in another empty database. With ``shifted-segments`` the rerun's segments end elsewhere (as after a
    registry change, since a segment also ends at 200 admitted documents): the rerun still ends one at the failed run's
    cursor, so no batch is counted twice."""
    _serve(archive)

    async def body() -> None:
        straight = await _backfill(db.dsn, client, ["f1"])
        expected = await _counters(db.dsn)
        file_id, delta, partial = await _fail_halfway(db2.dsn, client)
        assert 0 < partial["captures"] < expected["captures"]
        async with await connect(db2.dsn) as conn:
            await admin.backfill_file(conn, FILES["f1"], reason="re-read")
        rows = await _rows(db2.dsn, "SELECT state::text, resume_offset, counters, etag FROM ingest_files")
        assert rows[0]["state"] == "listed" and rows[0]["resume_offset"] == 0 and rows[0]["counters"] == partial
        async with await connect(as_worker(db2.dsn)) as conn:
            claimed = await (await conn.execute("SELECT payload FROM jobs WHERE kind = 'ingest_file'")).fetchone()
        assert claimed is not None and claimed[0]["counted_through"] > 0
        assert claimed[0]["counted_etag"] == archive.resource(FILES["f1"]).etag
        done = await _claim_and_run(db2.dsn, client, delta, file_id, segment_docs=segment_docs)
        assert done.done
        await run_embeds(db2.dsn, FakeVoyage())
        assert _uncosted(expected) == _uncosted(await _counters(db2.dsn))
        rerun = {r["url_key"]: r for r in await _rows(db2.dsn)}
        assert set(rerun) == set(straight)
        assert [(k, c) for k in straight for c in _COMPARED if straight[k][c] != rerun[k][c]] == []

    run(body())


def test_a_re_run_that_reads_another_object_starts_its_counters_afresh(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    """The object was replaced upstream (its etag differs from the failed run's): the failed run's counters are not
    this object's, so the rerun counts as a new read. Its reader counters (``captures``, the records read) equal an
    uninterrupted read of the new object."""
    _serve(archive)

    async def body() -> None:
        file_id, delta, partial = await _fail_halfway(db2.dsn, client)
        replaced, _records = build_warc("f1-replaced", [*_pages()["f2"], *_pages()["f3"]])
        archive.put(FILES["f1"], replaced)
        await _backfill(db.dsn, client, ["f1"])
        expected = await _counters(db.dsn)
        assert partial["captures"] > 0  # kept, they would be counted on top of the new read
        async with await connect(db2.dsn) as conn:
            await admin.backfill_file(conn, FILES["f1"], reason="object replaced upstream")
        done = await _claim_and_run(db2.dsn, client, delta, file_id)
        assert done.done
        assert (await _counters(db2.dsn))["captures"] == expected["captures"]

    run(body())


async def _claim_and_run(dsn: str, client: CcNewsClient, delta: Any, file_id: int, *, segment_docs: int = 2) -> Any:
    """The re-queued job as the worker claims it (its payload with ``counted_through``), run to its end."""
    from psycopg_pool import AsyncConnectionPool

    from es.ingest.run import run_unit
    from es.worker import queue
    from es.worker.worker import JobContext

    unit = unit_of(FILES["f1"])
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        as_worker(dsn), min_size=1, max_size=3, open=False, kwargs={"autocommit": True}
    )
    await pool.open()
    try:
        async with pool.connection() as conn:
            await conn.execute("UPDATE jobs SET run_after = now() WHERE natural_key = %s", [unit.unit_key])
            claimed = await queue.claim(conn, "test-rerun", {"ingest_file": timedelta(minutes=5)})
        assert claimed is not None and claimed.payload["counted_through"] > 0
        source = ccnews_source(client, delta=delta, segment_docs=segment_docs)
        return await run_unit(JobContext(claimed, pool), source, test_pipeline(), unit, file_id)
    finally:
        await pool.close()


async def _counters(dsn: str) -> dict[str, int]:
    (row,) = await _rows(dsn, "SELECT counters FROM ingest_files")
    return dict(row["counters"])
