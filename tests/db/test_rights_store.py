"""A stored rights record: its query, its replay, and the columns that refuse null (M0.4 AC 13, 14; REQ-A2-09,
REQ-B2-07)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from es.domain.rights import Channel
from es.ingest import rights
from es.ingest.detect import WireBasis, WireDecision, wire_signal
from es.ingest.rights import RIGHTS_COMPONENT
from es.ingest.signals import header_signals
from es.registry import loader
from tests.db.jobs import connect
from tests.db.rights_rows import store_document
from tests.support.database import Database
from tests.support.registry import fixture_registry

AT = datetime(2026, 1, 1, 12, tzinfo=UTC)


@pytest.fixture
def loaded(db: Database, conn: psycopg.Connection[Any]) -> tuple[datetime, int]:
    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, fixture_registry(), actor="test")

    asyncio.run(body())
    row = conn.execute(
        "SELECT v.loaded_at, p.version_id FROM outlet_registry_versions v, pipeline_versions p "
        "WHERE v.registry_version = 1 AND p.component = %s",
        [RIGHTS_COMPONENT],
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def test_a_stored_document_answers_with_versions_and_the_deciding_evidence(
    conn: psycopg.Connection[Any], loaded: tuple[datetime, int]
) -> None:
    loaded_at, vid = loaded
    outlet = fixture_registry().by_domain()["licensed-ledger.test"].outlet_rights(1, loaded_at)
    record = rights.resolve(
        outlet,
        [wire_signal(WireDecision("AP", WireBasis.DATELINE), AT), *header_signals([("X-Robots-Tag", "noai")], AT)],
        rights_vid=vid,
    )
    doc = store_document(conn, "licensed-ledger.test", record, "a")
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            """
            SELECT d.registry_version, p.component, p.version AS rules_version, d.content_class::text,
                   d.ai_input::text, d.ai_input_basis::text, d.teaser_reason::text,
                   jsonb_path_query_array(d.rights_signals, '$[*] ? (exists(@.decides))') AS deciding
              FROM documents d JOIN pipeline_versions p ON p.version_id = d.rights_vid
             WHERE d.document_id = %s
            """,
            [doc],
        ).fetchone()
    assert row is not None
    assert (row["registry_version"], row["component"], row["rules_version"]) == (1, "rights", rights.RIGHTS_VERSION)
    assert (row["content_class"], row["teaser_reason"], row["ai_input"], row["ai_input_basis"]) == (
        "teaser_only", "wire", "deny", "outlet",
    )  # fmt: skip
    deciding = {(d["kind"], d["channel"], d["observed_at"], tuple(d["decides"])) for d in row["deciding"]}
    # The outlet decided ai_input (its registry class, observed at the version's load: no robots time in the fixture);
    # the dateline decided the class.
    assert deciding == {
        ("rights_class", "registry", loaded_at.isoformat().replace("+00:00", "Z"), ("ai_input",)),
        ("wire", "dom", "2026-01-01T12:00:00Z", ("content_class",)),
    }

    # Replay with the same registry version reproduces the record.
    with conn.cursor(row_factory=dict_row) as cur:
        cols = cur.execute(
            "SELECT content_class::text, teaser_reason::text, ai_input::text, ai_input_basis::text, blurb_allowed, "
            "blurb_max_chars, rights_signals, registry_version, rights_vid FROM documents WHERE document_id = %s",
            [doc],
        ).fetchone()
    assert cols is not None
    stored = rights.record_from_columns(cols)
    replayed = rights.replay(
        fixture_registry(cols["registry_version"]).by_domain()["licensed-ledger.test"].outlet_rights(1, loaded_at),
        stored.rights_signals,
        rights_vid=cols["rights_vid"],
    )
    assert replayed.columns() == record.columns()
    assert {(s.channel, s.observed_at) for s in stored.rights_signals if s.kind == "robots"} == {(Channel.HEADER, AT)}


REQUIRED = ("content_class", "ai_input", "ai_input_basis", "registry_version", "rights_vid", "blurb_allowed")


@pytest.mark.parametrize("column", REQUIRED)
def test_the_rights_columns_refuse_null(
    conn: psycopg.Connection[Any], loaded: tuple[datetime, int], column: str
) -> None:
    loaded_at, vid = loaded
    outlet = fixture_registry().by_domain()["gazette.example"].outlet_rights(1, loaded_at)
    doc = store_document(conn, "gazette.example", rights.resolve(outlet, [], rights_vid=vid), "n", summary=False)
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute(
            f"INSERT INTO documents SELECT (jsonb_populate_record(d, jsonb_build_object('document_id', uuidv7(), "  # noqa: S608
            f"'url_key_hash', '\\x00'::bytea, 'ingest_seq', null, 'status', 'pending', {column!r}, null))).* "
            "FROM documents d WHERE d.document_id = %s",
            [doc],
        )


def test_an_insert_that_omits_a_rights_column_fails(
    conn: psycopg.Connection[Any], loaded: tuple[datetime, int]
) -> None:
    for column in REQUIRED[:-1]:  # blurb_allowed has a default, so omitting it is not an error
        others = [
            "document_id", "outlet_id", "registry_version", "published_at", "crawled_at", "first_seen_at",
            "simhash64", "word_count", "content_class", "ai_input", "ai_input_basis", "published_at_basis",
            "adapter_id", "url_canon_vid", "extraction_vid", "rights_vid", "body_sha256", "url_key_hash", "url_key",
            "url", "title",
        ]  # fmt: skip
        values = {
            "document_id": "uuidv7()", "outlet_id": "(SELECT outlet_id FROM outlets LIMIT 1)", "registry_version": "1",
            "published_at": "now()", "crawled_at": "now()", "first_seen_at": "now()", "simhash64": "1",
            "word_count": "1", "content_class": "'fulltext'", "ai_input": "'allow'", "ai_input_basis": "'default'",
            "published_at_basis": "'metadata'", "adapter_id": "1",
            "url_canon_vid": "(SELECT min(version_id) FROM pipeline_versions)",
            "extraction_vid": "(SELECT min(version_id) FROM pipeline_versions)",
            "rights_vid": "(SELECT min(version_id) FROM pipeline_versions)", "body_sha256": "'\\x00'::bytea",
            "url_key_hash": "'\\x01'::bytea", "url_key": "'k'", "url": "'u'", "title": "'t'",
        }  # fmt: skip
        cols = [c for c in others if c != column]
        with pytest.raises(psycopg.errors.NotNullViolation, match=column):
            conn.execute(
                f"INSERT INTO documents ({', '.join(cols)}) VALUES ({', '.join(values[c] for c in cols)})"  # noqa: S608
            )


def test_rights_signals_is_null_by_design_and_a_teaser_needs_its_reason(
    conn: psycopg.Connection[Any], loaded: tuple[datetime, int]
) -> None:
    loaded_at, vid = loaded
    outlet = fixture_registry().by_domain()["gazette.example"].outlet_rights(1, loaded_at)
    doc = store_document(conn, "gazette.example", rights.resolve(outlet, [], rights_vid=vid), "z", summary=False)
    conn.execute("UPDATE documents SET rights_signals = NULL WHERE document_id = %s", [doc])  # allowed by 0001
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE documents SET content_class = 'teaser_only' WHERE document_id = %s", [doc])
