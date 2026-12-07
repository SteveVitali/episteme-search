"""P1 to P6 end to end on the synthetic WARC files (M0.8 AC 2 to 7, 12 to 14; REQ-C3-01, REQ-C3-16, REQ-A1-05,
REQ-A1-10, REQ-C3-17, REQ-C2-27, REQ-C3-14, REQ-C2-07): the CC-NEWS adapter over the fixture server, S4 in process,
the batch transaction, the embedding stage on FakeVoyage, and what is stored, counted, exported and logged."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import pytest

from es.config.dedup import DEDUP_1
from es.ingest.counters import COST_KEYS, KEYS
from es.ingest.dedup import fingerprints, sketch_text
from es.ingest.personal_data import scan_metadata
from es.obs.metrics import METRICS
from es.sources.ccnews.adapter import unit_of
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.observe import observe
from es.sources.ccnews.reader import parse_member, read_record
from es.sources.ccnews.records import Extracted, from_capture
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    KilledError,
    age_delta,
    ccnews_source,
    load_fixture_registry,
    run,
    run_embeds,
    run_source,
)
from tests.support.pipeline_pages import pipeline_page
from tests.support.registry import fixture_registry
from tests.support.warcgen import FIXTURES, MANIFEST, PIPELINE_FILES

_DOCS = """
SELECT d.document_id, d.url_key, d.status::text, d.content_class::text, d.teaser_reason::text, d.ai_input::text,
       d.ai_input_basis::text, d.body_sha256, d.simhash64, d.outlet_id, d.origin_offset, d.origin_length,
       d.origin_record_id, d.crawled_at, d.first_seen_at, d.syndication_group_id, d.word_count, d.rights_signals,
       d.title, d.authors, d.publisher_description, t.body
  FROM documents d LEFT JOIN document_texts t USING (document_id) ORDER BY d.url_key
"""


def _serve(archive: FixtureServer) -> None:
    for name, path in PIPELINE_FILES.items():
        archive.put(path, (FIXTURES / "warc" / name).read_bytes())


async def _ingest(dsn: str, client: CcNewsClient, name: str, fake: FakeVoyage, **kw: Any) -> int:
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    file_id, _run = await run_source(dsn, ccnews_source(client, delta=delta, **kw), unit_of(PIPELINE_FILES[name]))
    await run_embeds(dsn, fake)
    return file_id


async def _rows(dsn: str, sql: str = _DOCS, params: Any = None) -> list[dict[str, Any]]:
    async with await connect(dsn) as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        names = [c.name for c in cur.description or ()]
        return [dict(zip(names, r, strict=True)) for r in await cur.fetchall()]


async def _counters(dsn: str, file_id: int) -> dict[str, int]:
    rows = await _rows(dsn, "SELECT counters FROM ingest_files WHERE file_id = %s", [file_id])
    return dict(rows[0]["counters"])


def _key(page: str) -> str:
    return pipeline_page(page).url.split("://", 1)[1]


def test_p1_to_p6_on_the_handoff_file_index_only_the_listed_english_page(
    db: Database, archive: FixtureServer, client: CcNewsClient, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-A2-02's handoff: a listed English, a listed Spanish, an unlisted and a denylisted page; only the first is
    stored, counted 1, 1, 1 and 1; the counters are stored, exported under the same names and logged."""
    _serve(archive)
    before = METRICS.snapshot()
    caplog.set_level(logging.INFO, logger="es.ingest.run")
    fake = FakeVoyage()

    async def body() -> None:
        file_id = await _ingest(db.dsn, client, "handoff.warc.gz", fake)
        docs = await _rows(db.dsn)
        assert [d["url_key"] for d in docs] == [_key("handoff-english")]
        assert docs[0]["status"] == "live" and docs[0]["content_class"] == "fulltext"
        counters = await _counters(db.dsn, file_id)
        assert {k: counters.get(k, 0) for k in ("admitted", "not_english", "unlisted", "denylisted")} == dict.fromkeys(
            ("admitted", "not_english", "unlisted", "denylisted"), 1
        )
        assert counters["captures"] == 4 and counters["allowlisted"] == 2
        assert set(counters) <= set(KEYS) and "candidates" not in counters  # §4.13's keys only (Q-51)
        exported = {k: v - before.get(k, 0) for k, v in METRICS.snapshot().items() if k in KEYS}
        assert {k: v for k, v in exported.items() if v} == counters
        file_row = (await _rows(db.dsn, "SELECT state::text, resume_offset, size_bytes FROM ingest_files"))[0]
        assert file_row["state"] == "done" and file_row["resume_offset"] == file_row["size_bytes"]
        # The file finished, so freshness moved to its last WARC-Date (es.ingest.run's hook, REQ-C3-20).
        through = await _rows(db.dsn, "SELECT value, (SELECT max(crawled_at) FROM documents) AS last "
                                      "FROM instance_state WHERE key = 'ingested_through'")  # fmt: skip
        assert len(through) == 1 and datetime.fromisoformat(through[0]["value"]) == through[0]["last"]

    run(body())
    logged = [r.getMessage() for r in caplog.records if "done:" in r.getMessage()]
    assert len(logged) == 1 and "admitted=1" in logged[0] and "not_english=1" in logged[0]
    assert "zqbody" not in " ".join(logged)  # names and numbers only (I-1)


def test_the_pipeline_file_stores_texts_pointers_and_rights_and_embeds_every_admitted_document(
    db: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    _serve(archive)
    fake = FakeVoyage()
    path = PIPELINE_FILES["pipeline.warc.gz"]
    records = {
        r["page"]: r
        for r in json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/pipeline.warc.gz"]["records"]
        if r.get("type") == "response"
    }

    async def body() -> None:
        file_id = await _ingest(db.dsn, client, "pipeline.warc.gz", fake)
        docs = {d["url_key"]: d for d in await _rows(db.dsn)}
        # REQ-A2-07: a crawl_blocked outlet ingests nothing.
        assert _key("pipe-blocked") not in docs and (await _counters(db.dsn, file_id))["crawl_blocked"] == 1
        assert len(docs) == 7
        # Teaser-only (Q-33): no text row, and the transient body is nowhere: not in a table, not in FakeVoyage.
        for page, reason in (("pipe-wire", "wire"), ("pipe-paywall", "paywall"), ("pipe-guard", "extraction")):
            doc = docs[_key(page)]
            assert (doc["content_class"], doc["teaser_reason"], doc["body"]) == ("teaser_only", reason, None)
            word = pipeline_page(page).canaries["TEASER_BODY"]
            assert not fake.saw(word)
            dump = await _rows(
                db.dsn,
                "SELECT (SELECT count(*) FROM documents d WHERE d::text LIKE %(w)s) "
                "+ (SELECT count(*) FROM document_texts t WHERE t::text LIKE %(w)s) "
                "+ (SELECT count(*) FROM search_text s WHERE s::text LIKE %(w)s) AS n",
                {"w": f"%{word}%"},
            )
            assert dump[0]["n"] == 0
        # Denial is not removal: the noai page is stored with its body and embedded (Q-35, Q-63).
        noai = docs[_key("pipe-noai")]
        assert (noai["ai_input"], noai["ai_input_basis"]) == ("deny", "page_signal")
        assert fake.saw(pipeline_page("pipe-noai").canaries["DENY_BODY"])
        # Every admitted document is embedded once, cut at 512 tokens, and live (AC 6, 7).
        vectors = await _rows(
            db.dsn,
            "SELECT e.document_id, e.input_tokens, e.space_id, s.space_id AS s_space, s.code IS NOT NULL AS coded "
            "FROM doc_embeddings e JOIN search_docs s USING (document_id)",
        )
        assert len(vectors) == 7 and all(v["space_id"] == 1 == v["s_space"] and v["coded"] for v in vectors)
        assert sum(v["input_tokens"] for v in vectors) == sum(fake.token_counts)
        assert len(fake.embedded_texts) == 7 and max(fake.token_counts) <= 512
        assert {d["status"] for d in docs.values()} == {"live"}
        # REQ-A1-05: the origin pointer, and no HTML anywhere.
        for key, doc in docs.items():
            page = next(p for p, r in records.items() if r["target_uri"].split("://", 1)[1] == key)
            assert (doc["origin_offset"], doc["origin_length"]) == (records[page]["offset"], records[page]["length"])
            assert doc["origin_record_id"] is not None
            assert "<p>" not in (doc["body"] or "") and "<html" not in (doc["body"] or "")
        # REQ-B2-16: no email, telephone or address in the stored metadata (the byline page's body holds two).
        for doc in docs.values():
            fields = {
                "title": doc["title"],
                "authors": " ".join(doc["authors"]),
                "publisher_description": doc["publisher_description"] or "",
                "url_key": doc["url_key"],
            }
            assert scan_metadata(fields) == []
        assert docs[_key("pipe-byline")]["authors"] == ["Lena Example"]
        # AC 13 / REQ-A2-10: every document's outlet scope is its registry row's.
        scopes = await _rows(db.dsn, "SELECT o.domain, o.scope::text FROM documents d JOIN outlets o USING (outlet_id)")
        registry = fixture_registry().by_domain()
        assert scopes and all(s["scope"] and s["scope"] == registry[s["domain"]].scope.value for s in scopes)

        # Re-extraction at the pointer through the fixture server reproduces the text hash (§4.11).
        council = docs[_key("pipe-council")]
        member = read_record(client, path, council["origin_offset"], council["origin_length"])
        capture = parse_member(path, council["origin_offset"], member)
        assert capture is not None
        observed = observe(from_capture(capture, 0))
        assert isinstance(observed, Extracted)
        o = observed.observation
        text = sketch_text(o.body_text, o.title, o.description, guard_failed=observed.guard_failed)
        assert fingerprints(text, DEDUP_1).body_sha256 == bytes(council["body_sha256"])

    run(body())


def test_the_schema_has_no_column_for_html_or_warc_bytes(db: Database) -> None:
    async def body() -> None:
        cols = await _rows(
            db.dsn,
            "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name IN ('documents', 'document_texts', 'search_text', 'search_docs', 'ingest_files') "
            "AND column_name ~ '(^|_)(html|warc|payload|raw|page|bytes)(_|$)' AND column_name <> 'size_bytes'",
        )
        assert cols == []

    run(body())


_COMPARED = (
    "document_id",
    "url_key",
    "status",
    "content_class",
    "ai_input",
    "body_sha256",
    "simhash64",
    "outlet_id",
    "origin_offset",
    "crawled_at",
    "first_seen_at",
    "syndication_group_id",
    "rights_signals",
    "body",
)


def _comparable(doc: dict[str, Any]) -> dict[str, Any]:
    """A row as two databases must agree on it. Registry evidence carries its registry version's load time, which
    differs between two databases loaded a moment apart, so it is left out."""
    out = {k: doc[k] for k in _COMPARED}
    out["rights_signals"] = [s for s in doc["rights_signals"] if s["channel"] != "registry"]
    return out


def test_a_killed_and_resumed_run_equals_an_uninterrupted_one_in_two_empty_databases(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    """M0 exit (2) and AC 12: the same file into two empty databases, one run killed after its first batch commits
    and resumed at generation + 1; rows, ids and counters agree, and each document is embedded once."""
    _serve(archive)
    straight, resumed = FakeVoyage(), FakeVoyage()
    path = PIPELINE_FILES["pipeline.warc.gz"]

    async def body() -> None:
        first = await _ingest(db.dsn, client, "pipeline.warc.gz", straight)
        async with await connect(db2.dsn) as conn:
            await load_fixture_registry(conn)
            delta = await age_delta(conn)
        with pytest.raises(KilledError):
            await run_source(db2.dsn, ccnews_source(client, delta=delta, fail_after=1), unit_of(path))
        partial = await _rows(db2.dsn, "SELECT state::text, resume_offset FROM ingest_files")
        assert partial[0]["state"] == "processing" and partial[0]["resume_offset"] > 0
        assert await _rows(db2.dsn, "SELECT * FROM source_cursors") == []  # the cursor commits with the unit's end
        second, run2 = await run_source(db2.dsn, ccnews_source(client, delta=delta), unit_of(path))
        assert run2.done and run2.dropped == 0
        await run_embeds(db2.dsn, resumed)
        rows_a = [_comparable(d) for d in await _rows(db.dsn)]
        rows_b = [_comparable(d) for d in await _rows(db2.dsn)]
        diffs = [(a["url_key"], k) for a, b in zip(rows_a, rows_b, strict=True) for k in _COMPARED if a[k] != b[k]]
        assert diffs == [] and len(rows_a) == 7
        uncosted = [
            {k: v for k, v in (await _counters(dsn, f)).items() if k not in COST_KEYS}
            for dsn, f in ((db.dsn, first), (db2.dsn, second))
        ]
        assert uncosted[0] == uncosted[1]
        assert sorted(straight.embedded_texts) == sorted(resumed.embedded_texts)
        assert len(set(resumed.embedded_texts)) == len(resumed.embedded_texts) == 7  # each embedded once
        cursors = await _rows(db2.dsn, "SELECT adapter_id, scope, cursor FROM source_cursors")
        assert cursors == [{"adapter_id": 1, "scope": "", "cursor": {"month": "2026/01", "last_path": path}}]

    run(body())


def _service_like(records: Any) -> Any:
    """S4 in process, with the two fault pages answered as the service answers them (``extract_error``: the child
    looped or crashed twice; ``tests/pipeline/test_extract_service.py`` shows that on the real service)."""
    from es.sources.ccnews.records import Skipped
    from tests.support.pipeline import in_process_extract
    from tests.support.s4pages import FAULT_MARKER

    batch = in_process_extract(records)
    for i, record in enumerate(records):
        if FAULT_MARKER.encode() in record.payload:
            batch.results[i] = Skipped("extract_error", record.offset)
            batch.counters["extract_error"] += 1
    return batch


def test_s4s_output_reaches_the_stored_document(db: Database, archive: FixtureServer, client: CcNewsClient) -> None:
    """D-M0.6-1 over M0.6's own fixture file: every document carries the registered extraction_vid, the naive date's
    signal is stored, and the file counts guard_fail and extract_error. (Its guard-failed video page is 88 words, so
    §4.5's length check refuses it; ``pipe-guard`` above is the stored teaser-only/extraction case.)"""
    from es.sources.ccnews.adapter import CcNewsSource
    from es.sources.ccnews.extraction import EXTRACTION_VID
    from es.sources.ccnews.reader import ReaderLimits
    from tests.support.pipeline import Aged
    from tests.support.registry import fixture_matcher
    from tests.support.s4pages import s4_page
    from tests.support.warcgen import S4_FILES

    path = S4_FILES["extract.warc.gz"]
    archive.put(path, (FIXTURES / "warc" / "extract.warc.gz").read_bytes())

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
            delta = await age_delta(conn)
        source = CcNewsSource(client, fixture_matcher(), _service_like, limits=ReaderLimits(segment_docs=8), chunk=4)
        file_id, _run = await run_source(db.dsn, Aged(source, delta), unit_of(path))
        vids = await _rows(
            db.dsn,
            "SELECT DISTINCT v.component, v.version FROM documents d JOIN pipeline_versions v "
            "ON v.version_id = d.extraction_vid",
        )
        assert vids == [{"component": "extraction", "version": EXTRACTION_VID}]
        docs = {d["url_key"]: d for d in await _rows(db.dsn)}
        naive = docs[s4_page("date-naive").url.split("://", 1)[1]]
        assert {"kind": "published_precision", "value": "naive"}.items() <= next(
            s for s in naive["rights_signals"] if s["kind"] == "published_precision"
        ).items()
        counters = await _counters(db.dsn, file_id)
        assert counters["guard_fail"] == 1 and counters["extract_error"] == 2 and counters["too_short"] >= 1

    run(body())
