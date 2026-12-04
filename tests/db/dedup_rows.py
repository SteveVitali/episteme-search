"""Documents for the ladder's database tests (M0.7): a fixture page observed by S4, keyed by ``url_canon/1`` and stored
the way M0.8's P5 will store it, or a synthetic row with chosen fingerprints; and a runner for the ladder.

Synthetic rows over the test registry's reserved names (I-6). M0.8's writer replaces this for the pipeline.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

from es import ids
from es.config.dedup import DEDUP_1, DedupConfig
from es.db.dedup import LadderDocument, LadderOutcome, register_dedup_vid, run_ladder
from es.db.versions import ensure_version_sync
from es.ingest.canon import Identity, UrlCanonicalizer
from es.ingest.dedup import Fingerprints, fingerprints, sketch_text
from es.registry.hosts import psl_extractor
from es.sources.ccnews.records import Extracted
from tests.db import rows
from tests.db.jobs import connect
from tests.support.dedup_records import dedup_observed
from tests.support.registry import RESERVED_SUFFIXES

__all__ = ["TEST_CANON", "Stored", "ladder", "outlet", "store_page", "store_synthetic"]

type Conn = psycopg.Connection[Any]

# The test registry's reserved TLDs act as public suffixes, so gazette.example is a registrable domain (ADR-005).
TEST_CANON = UrlCanonicalizer(extractor=psl_extractor(RESERVED_SUFFIXES))

_INSERT = """
INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at, ingest_seq,
                       status, simhash64, word_count, content_class, teaser_reason, ai_input, ai_input_basis,
                       published_at_basis, adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256,
                       url_key_hash, url_key, url, fetched_url, title, publisher_description)
VALUES (%(id)s, %(outlet)s, %(registry)s, %(published_at)s, %(crawled_at)s, %(crawled_at)s, %(seq)s, 'live',
        %(simhash)s, %(words)s, %(content_class)s, %(teaser_reason)s, 'allow', 'default', 'crawl', 1, %(canon_vid)s,
        %(extraction_vid)s, %(rights_vid)s, %(sha)s, %(hash)s, %(url_key)s, %(url)s, %(fetched_url)s, %(title)s,
        %(description)s)
ON CONFLICT (url_key_hash) DO NOTHING
RETURNING document_id
"""


@dataclass(frozen=True, slots=True)
class Stored:
    """A stored document (``inserted`` False: its ``url_key_hash`` was already stored, the row kept) and the ladder's
    view of it."""

    key: str
    document_id: UUID
    inserted: bool
    ladder: LadderDocument
    identity: Identity | None = None


def outlet(conn: Conn, domain: str) -> UUID:
    row = conn.execute("SELECT outlet_id FROM outlets WHERE domain = %s", [domain]).fetchone()
    return row[0] if row else rows.outlet(conn, domain)


def _insert(conn: Conn, values: dict[str, Any], body: str | None) -> tuple[UUID, bool]:
    """One document and its search rows in one transaction, as P5 writes them (the one-writer guard, M1.4)."""
    with conn.transaction():
        return _insert_rows(conn, values, body)


def _insert_rows(conn: Conn, values: dict[str, Any], body: str | None) -> tuple[UUID, bool]:
    seq = conn.execute("UPDATE ingest_clock SET seq = seq + 1 RETURNING seq").fetchone()
    assert seq is not None
    vids = {f"{c}_vid": ensure_version_sync(conn, c, "test-1") for c in ("extraction", "rights")}
    row = conn.execute(_INSERT, values | vids | {"seq": seq[0], "registry": rows.registry_version(conn)}).fetchone()
    if row is None:
        existing = conn.execute(
            "SELECT document_id FROM documents WHERE url_key_hash = %s", [values["hash"]]
        ).fetchone()
        assert existing is not None
        return existing[0], False
    doc_id: UUID = row[0]
    if body is not None:
        conn.execute("INSERT INTO document_texts (document_id, body) VALUES (%s, %s)", [doc_id, body])
    for table in ("search_docs", "search_text"):
        extra = ", tsv_head, tsv" if table == "search_text" else ""
        vectors = ", to_tsvector('simple', title), to_tsvector('simple', title)" if extra else ""
        conn.execute(
            f"INSERT INTO {table} (published_at, document_id, outlet_id{extra}) "  # noqa: S608 -- fixed names
            f"SELECT published_at, document_id, outlet_id{vectors} FROM documents WHERE document_id = %s",
            [doc_id],
        )
    conn.execute("SELECT sync_search_rows(%s::uuid[])", [[doc_id]])  # the one writer of the mirror (M1.4)
    return doc_id, True


def store_page(
    conn: Conn,
    key: str,
    *,
    domain: str | None = None,
    published_at: datetime | None = None,
    crawled_at: datetime | None = None,
    url_suffix: str = "",
    config: DedupConfig = DEDUP_1,
) -> Stored:
    """Store fixture page ``key`` of ``dedup.warc.gz`` as S4 observed it: its identity by ``url_canon/1`` (the
    fetched URL, or its adopted ``rel=canonical``), its fingerprints by ``dedup@1``, its outlet the fetched host's
    registrable domain unless ``domain`` is given. ``url_suffix`` makes a second copy of a page under another key."""
    extracted: Extracted = dedup_observed()[key]
    o = extracted.observation
    identity = TEST_CANON.identity(o.fetched_url + url_suffix, o.canonical_url)
    fulltext = not extracted.guard_failed and o.body_text is not None
    fp = fingerprints(sketch_text(o.body_text, o.title, o.description, guard_failed=extracted.guard_failed), config)
    at = crawled_at or o.crawled_at
    published = published_at or o.published_at or at
    outlet_id = outlet(conn, domain or TEST_CANON.registrable_domain(o.host) or o.host)
    url_key = identity.canonical.url_key
    doc_id = ids.document_id(url_key, at)
    values = {
        "id": doc_id,
        "outlet": outlet_id,
        "published_at": published,
        "crawled_at": at,
        "simhash": fp.simhash64,
        "words": len((o.body_text or "").split()),
        "content_class": "fulltext" if fulltext else "teaser_only",
        "teaser_reason": None if fulltext else "extraction",
        "canon_vid": ensure_version_sync(conn, "url_canon", identity.canonical.version),
        "sha": fp.body_sha256,
        "hash": identity.canonical.url_key_hash,
        "url_key": url_key,
        "url": identity.canonical.url,
        "fetched_url": identity.fetched_url,
        "title": o.title,
        "description": (o.description or "")[:300] or None,
    }
    stored_id, inserted = _insert(conn, values, o.body_text if fulltext else None)
    hint = identity.syndicates_from.url_key if identity.syndicates_from else None
    doc = LadderDocument(
        stored_id, outlet_id, published, at, url_key, fulltext, fp, o.body_text if fulltext else None, hint
    )
    return Stored(key, stored_id, inserted, doc, identity)


def store_synthetic(
    conn: Conn,
    key: str,
    *,
    simhash64: int,
    published_at: datetime,
    crawled_at: datetime,
    domain: str = "gazette.example",
    body_sha256: bytes | None = None,
    prose: int = 40,
) -> Stored:
    """A full-text document with chosen fingerprints (by default enough prose for rung 2), for the stars and election
    tests."""
    sha = body_sha256 or hashlib.sha256(f"synthetic {key}".encode()).digest()
    fp = Fingerprints(sha, simhash64, frozenset(range(prose)), frozenset(range(prose)), None)
    outlet_id = outlet(conn, domain)
    url_key = f"{domain}/synthetic/{key}"
    values = {
        "id": ids.document_id(url_key, crawled_at),
        "outlet": outlet_id,
        "published_at": published_at,
        "crawled_at": crawled_at,
        "simhash": simhash64,
        "words": 40,
        "content_class": "fulltext",
        "teaser_reason": None,
        "canon_vid": ensure_version_sync(conn, "url_canon", "url_canon/1"),
        "sha": sha,
        "hash": ids.url_key_hash(url_key),
        "url_key": url_key,
        "url": f"https://{url_key}",
        "fetched_url": f"https://{url_key}",
        "title": f"Synthetic {key}",
        "description": None,
    }
    doc_id, inserted = _insert(conn, values, f"synthetic body {key}")
    return Stored(key, doc_id, inserted, LadderDocument(doc_id, outlet_id, published_at, crawled_at, url_key, True, fp))


def store_text(
    conn: Conn,
    key: str,
    body: str,
    *,
    domain: str,
    crawled_at: datetime,
    config: DedupConfig,
    syndicates_from_key: str | None = None,
) -> Stored:
    """A full-text document whose fingerprints are computed from ``body`` (for rung-3 cases no fixture page pins)."""
    fp = fingerprints(body, config)
    outlet_id = outlet(conn, domain)
    url_key = f"{domain}/text/{key}"
    values = {
        "id": ids.document_id(url_key, crawled_at),
        "outlet": outlet_id,
        "published_at": crawled_at,
        "crawled_at": crawled_at,
        "simhash": fp.simhash64,
        "words": len(body.split()),
        "content_class": "fulltext",
        "teaser_reason": None,
        "canon_vid": ensure_version_sync(conn, "url_canon", "url_canon/1"),
        "sha": fp.body_sha256,
        "hash": ids.url_key_hash(url_key),
        "url_key": url_key,
        "url": f"https://{url_key}",
        "fetched_url": f"https://{url_key}",
        "title": f"Text {key}",
        "description": None,
    }
    doc_id, inserted = _insert(conn, values, body)
    doc = LadderDocument(doc_id, outlet_id, crawled_at, crawled_at, url_key, True, fp, body, syndicates_from_key)
    return Stored(key, doc_id, inserted, doc)


def ladder(dsn: str, stored: Stored, config: DedupConfig = DEDUP_1) -> LadderOutcome:
    """Run the ladder for ``stored`` in one transaction, as M0.8's batch will."""

    async def body() -> LadderOutcome:
        async with await connect(dsn) as aconn, aconn.transaction():
            vid = await register_dedup_vid(aconn, config)
            return await run_ladder(aconn, stored.ladder, config, vid)

    return asyncio.run(body())
