"""Query text stays in its allowed stores (M1.7a AC-7; REQ-B2-31; I-9; spec Part 02 §2.12 "Query text", Part 03 §3.7).

§2.12: query text lives in the request log (30 days, on the host), in ``idempotency_records`` (24 h) and in a monitor
while it exists; it is in no usage row, spend row, audit row, metric or analytics store. At M1 none of the three
allowed stores had a writer yet: the request log arrived with M4c.3a (``es.shell.request_log``; its 30 days are
``tests/unit/test_log_retention.py``'s), idempotency with M3.2 and monitors with M4a.1, and each of those tickets
carries its store's TTL test (kind-H rows ``D-M1.7a-1`` to ``-3``). What M1 can show:

- the schema scan: only the allowed stores have a column that can hold a query (a query-named column, a ``tsquery``, a
  query embedding), the idempotency store is bounded to 24 h by its CHECK, and the stores §2.12 names as query-free
  (usage, quota, spend, audit) hold no free-text column beyond the enumerations and codes listed here;
- the canary: a unique query string sent through EP-01 in every retrieval mode, a later page and EP-07 appears in no
  table of the database, in no metric and in no log line but the request line (``es.request``, M4c.3a);
- the one store a query reaches at M1, the frozen set: a parameter hash, never the text, gone at its 30 minutes.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from es.api.app import create_app
from es.clock import FakeClock
from es.obs.metrics import METRICS
from es.search.frozen import expire, set_lifetime
from es.shell.request_log import REQUEST_LOGGER
from tests.db.jobs import connect
from tests.db.retention_rows import BODY, db_now
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, client, fixture_keys
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run
from tests.support.search import rows_of, scalar, search_services

type Conn = psycopg.Connection[Any]

CANARY = "xyzzycanaryquery"  # one token, unlike any article word; its stem keeps the prefix
_TEXTUAL = ("text", "character varying", "character", "jsonb", "json", "tsquery", "tsvector", "bytea", "ARRAY")

# §2.12's query-free stores present in 0001, and every column of theirs that can hold text: codes, names of models and
# budgets, and the audit row's object and values (which the canary scan reads at run time).
QUERY_FREE = {
    "usage_events": set(),
    "usage_daily": set(),
    "quota_counters": set(),
    "spend_budgets": {"budget"},
    "spend_calls": {"budgets", "model", "effort", "stop_reason", "refusal_category", "document_ids",
                    "document_ai_input", "provider_request_id", "error"},
    "audit_log": {"actor", "action", "object_kind", "object_id", "old_value", "new_value"},
    "search_sets": {"document_ids", "scores", "notices", "params_hash"},
}  # fmt: skip


def _textual_columns(conn: Conn) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for table, column, data_type, udt in rows_of(
        conn,
        "SELECT table_name, column_name, data_type, udt_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public')",
    ):
        if data_type in _TEXTUAL or (data_type == "USER-DEFINED" and udt in ("tsquery", "halfvec", "vector")):
            found.setdefault(table, set()).add(column)
    return found


def test_the_schema_lets_only_the_allowed_stores_hold_a_query(conn: Conn) -> None:
    """REQ-B2-31's schema scan: a ``tsquery`` column, a query embedding and a query-named column exist only on
    ``monitors``; the idempotency response is bounded to 24 h; the query-free stores carry only the listed columns."""
    tsquery = rows_of(conn, "SELECT table_name, column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND udt_name = 'tsquery' AND table_name IN "
                            "(SELECT tablename FROM pg_tables WHERE schemaname = 'public')")  # fmt: skip
    assert tsquery == [("monitors", "query_tsq")]
    named = rows_of(conn, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = "
                          "'public' AND (column_name = 'q' OR column_name LIKE '%query%' OR column_name LIKE "
                          "'%question%') AND table_name IN (SELECT tablename FROM pg_tables WHERE "
                          "schemaname = 'public') ORDER BY 1, 2")  # fmt: skip
    assert named == [("monitors", "q"), ("monitors", "query_embedding"), ("monitors", "query_space_id"),
                     ("monitors", "query_tsq")]  # fmt: skip
    assert "CHECK (((expires_at - created_at) <= '24:00:00'::interval))" in {
        r[0] for r in rows_of(conn, "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                    "WHERE conrelid = 'idempotency_records'::regclass AND contype = 'c'")
    }  # fmt: skip
    textual = _textual_columns(conn)
    for table, allowed in QUERY_FREE.items():
        assert textual.get(table, set()) == allowed, table


@dataclass(frozen=True)
class Logged:
    product: str  # the product's own log lines, the request line aside
    requests: list[dict[str, Any]]  # the request lines (es.shell.request_log), parsed


@pytest.fixture
def searched(db: Database, caplog: pytest.LogCaptureFixture) -> Logged:
    """EP-01 in each mode, a later page, and EP-07, every request carrying the canary; returns the captured log."""
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        o = outlet(conn, "canary.example")
        now = db_now(conn)
        put(conn, o, [Doc(f"Harbor ferry {CANARY} schedule {i}", now - timedelta(hours=i + 1), BODY) for i in range(3)])
    app = create_app(
        clock=FakeClock(NOW),
        keys=fixture_keys(),
        services=search_services(db.dsn, clock=FakeClock(NOW), embed=FakeVoyage(), rerank=FakeVoyage()),
    )
    caplog.set_level(logging.DEBUG)
    http = client(app)
    for mode in ("hybrid", "lexical", "semantic"):
        response = http.get("/v1/search", params={"q": f"harbor {CANARY}", "retrieval": mode, "first": 1})
        assert response.status_code == 200 and response.json()["edges"], response.text
        later = http.get("/v1/search", params={"q": f"harbor {CANARY}", "retrieval": mode, "first": 1,
                                                "after": response.json()["page_info"]["end_cursor"]})  # fmt: skip
        assert later.status_code == 200, later.text
    assert http.get("/v1/sources", params={"first": 5}).status_code == 200
    # The product's own log lines (the test client's HTTP library logs the URL it sends; that is the caller's log).
    product = [r for r in caplog.records if r.name.split(".")[0] in ("es", "uvicorn")]
    return Logged("\n".join(r.getMessage() for r in product if r.name != REQUEST_LOGGER),
                  [json.loads(r.getMessage()) for r in product if r.name == REQUEST_LOGGER])  # fmt: skip


def test_a_canary_query_reaches_no_table_metric_or_log(db: Database, conn: Conn, searched: Logged) -> None:
    """REQ-B2-31's canary: after the searches, the canary appears in no row of any table (the documents' own text
    aside, which carries it as an article word), in no metric and in no log line but the request line, §2.12's one log
    store of query text. The spend rows of the query embedding and the rerank were written (the scan read them)."""
    assert scalar(conn, "SELECT count(*) FROM spend_calls") > 0
    # The scan finds the word where it is article text, so an empty result below is not a blind scan.
    assert scalar(conn, "SELECT count(*) FROM documents t WHERE t::text ILIKE %s", [f"%{CANARY}%"]) == 3
    searches = [line for line in searched.requests if line["endpoint_id"] == 1]
    assert len(searches) == 6 and all(line["q"] == f"harbor {CANARY}" for line in searches)  # the request lines
    assert all("q" not in line and CANARY not in json.dumps(line) for line in searched.requests if line not in searches)
    article_tables = {"documents", "document_texts", "search_text", "lexeme_df"}
    hits: dict[str, int] = {}
    for (table,) in rows_of(conn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"):
        if table in article_tables:
            continue
        text_hits = scalar(conn, f"SELECT count(*) FROM {table} t WHERE t::text ILIKE %s",  # noqa: S608
                           [f"%{CANARY}%"])  # fmt: skip
        byte_columns = [r[0] for r in rows_of(conn, "SELECT column_name FROM information_schema.columns WHERE "
                                                    "table_schema = 'public' AND table_name = %s AND data_type = "
                                                    "'bytea'", [table])]  # fmt: skip
        byte_hits = sum(
            scalar(conn, f"SELECT count(*) FROM {table} WHERE position(convert_to(%s, 'UTF8') IN {c}) > 0",  # noqa: S608
                   [CANARY])
            for c in byte_columns
        )  # fmt: skip
        if text_hits or byte_hits:
            hits[table] = text_hits + byte_hits
    assert hits == {}
    # pg_stat_statements, the database's own metric store, keeps statements with their parameters as placeholders.
    assert scalar(conn, "SELECT count(*) FROM pg_stat_statements WHERE query ILIKE %s", [f"%{CANARY}%"]) == 0
    assert scalar(conn, "SELECT count(*) FROM pg_stat_statements WHERE query ILIKE '%search_text%'") > 0
    assert CANARY not in METRICS.render()
    assert searched.product and CANARY not in searched.product


def test_the_frozen_set_keeps_a_hash_not_the_query_and_is_gone_at_30_minutes(
    db: Database, conn: Conn, searched: Logged
) -> None:
    """The one store a query reaches at M1 (Part 03 §3.7, §3.6.1): ``search_sets`` holds the parameter hash, and
    ``expire_short``'s delete removes every set at its ``expires_at``, 30 minutes after it was frozen."""
    del searched
    sets = rows_of(conn, "SELECT expires_at - created_at, octet_length(params_hash) FROM search_sets")
    assert sets and all(lifetime == set_lifetime() == timedelta(minutes=30) and n == 32 for lifetime, n in sets)
    latest = scalar(conn, "SELECT max(expires_at) FROM search_sets")

    async def purge() -> int:
        async with await connect(db.dsn) as aconn:
            early = await expire(aconn, latest - timedelta(microseconds=1))
            return early + await expire(aconn, latest)

    assert run(purge()) == len(sets)
    assert scalar(conn, "SELECT count(*) FROM search_sets") == 0
