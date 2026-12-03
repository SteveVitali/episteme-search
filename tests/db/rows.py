"""Minimal valid rows for schema tests: an outlet (with its registry version) and synthetic documents.

Synthetic, never third-party text (invariant I-6). The pipeline's own writers (M0.4, M0.8) replace these for anything
beyond the schema's rules.
"""

from __future__ import annotations

from uuid import UUID

import psycopg

from es import ids

type Conn = psycopg.Connection[tuple[object, ...]]


def registry_version(conn: Conn, version: int = 1) -> int:
    conn.execute(
        "INSERT INTO outlet_registry_versions (registry_version, file_sha256, row_count) "
        "VALUES (%s, sha256('synthetic registry'::bytea), 0) ON CONFLICT DO NOTHING",
        [version],
    )
    return version


def outlet(conn: Conn, domain: str = "example.com", scope: str | None = "national") -> UUID:
    """Insert an outlet of ``scope`` (None leaves it out, which the schema refuses) and return its id."""
    outlet_id = ids.outlet_id(domain)
    conn.execute(
        "INSERT INTO outlets (outlet_id, registry_version, scope, rights_class, in_scope, domain, source_key, name, "
        "language, entry_source, rights_evidence) "
        "VALUES (%s, %s, %s::outlet_scope, 'llm_input_ok', true, %s, 'domain:' || %s, %s, 'en', 'synthetic', "
        "'synthetic')",
        [outlet_id, registry_version(conn), scope, domain, domain, f"Synthetic {domain}"],
    )
    return outlet_id


def pipeline_version(conn: Conn, component: str, version: str = "test-1") -> int:
    row = conn.execute(
        "INSERT INTO pipeline_versions (component, version) VALUES (%s, %s) "
        "ON CONFLICT (component, version) DO UPDATE SET component = excluded.component RETURNING version_id",
        [component, version],
    ).fetchone()
    assert row is not None
    return int(str(row[0]))


def documents(conn: Conn, outlet_id: UUID | None, count: int, *, prefix: str = "doc") -> None:
    """Insert ``count`` pending full-text documents of ``outlet_id``, published inside the window, with spread
    pseudo-random Simhashes; ``outlet_id=None`` leaves the outlet out, which the schema refuses."""
    vids = [pipeline_version(conn, c) for c in ("url_canon", "extraction", "rights")]
    conn.execute(
        """
        INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at,
                               simhash64, word_count, content_class, ai_input, ai_input_basis, published_at_basis,
                               adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256, url_key_hash,
                               url_key, url, title)
        SELECT uuidv7(), %(outlet)s, %(registry)s, now() - (i %% 80) * interval '1 day', now(), now(),
               hashtextextended(%(prefix)s || i, 0), 100, 'fulltext', 'allow', 'default', 'metadata', 1,
               %(v0)s, %(v1)s, %(v2)s, sha256(convert_to(%(prefix)s || ' body ' || i, 'UTF8')),
               substring(sha256(convert_to('example.com/' || %(prefix)s || i, 'UTF8')) FROM 1 FOR 16),
               'example.com/' || %(prefix)s || i, 'https://example.com/' || %(prefix)s || i, 'Synthetic ' || i
          FROM generate_series(1, %(count)s) AS i
        """,
        {"outlet": outlet_id, "registry": registry_version(conn), "prefix": prefix, "count": count,
         "v0": vids[0], "v1": vids[1], "v2": vids[2]},
    )  # fmt: skip
