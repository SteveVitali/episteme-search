"""The monitor query shapes of spec Part 03 §3.10 in 0001's names, one integration test each (M4a.2; REQ-F2-13's late
clause for the monitor shapes; REQ-F3-03).

Each shape runs as the role that runs it in production (the sweep as ``es_worker``, the match page and the dry run as
``es_api``), against a corpus with a document inside the window and one the query-time window bound leaves out: the
bound comes from the one window function, ``search_window()``, read through ``listable_documents``. The outbox and the
delivery claim are M4a.4's shapes.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import psycopg
import pytest

import es.api.registry  # noqa: F401 -- the registry imports the routes, so it loads first
from es.api.routes.monitors import _MATCH_PAGE
from es.ids import match_id
from es.ingest.embed import seed_space_sync
from es.monitors.rules import DRY_RUN_SQL, QuerySpec, dry_run_params
from es.monitors.sweep import _INSERT, STATEMENT
from tests.support.database import Database
from tests.support.pipeline import as_worker
from tests.support.search import as_api
from tests.support.shell import db_now, make_keys
from tests.support.sweep import Doc, plant_monitor, publish_now, source, unit


@pytest.fixture
def corpus(db: Database) -> Iterator[dict[str, Any]]:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
        account = make_keys(db, 9101)[0]
        monitor = plant_monitor(conn, account, "harbor", query_embedding=unit(1.0))
        now = db_now(db)
        inside, outside = publish_now(conn, source(conn), [Doc("Harbor inside", now - timedelta(hours=2), "A note."),
                                                           Doc("Harbor outside", now - timedelta(hours=30), "A note.")],
                                      [unit(0.4), unit(0.4)])  # fmt: skip
        # The window shortened to one day, as an evaluation database may fix it (§3.5.3): "outside" leaves every shape.
        conn.execute("CREATE OR REPLACE FUNCTION search_window() RETURNS interval LANGUAGE sql STABLE "
                     "AS $$ SELECT interval '1 day' $$")  # fmt: skip
        yield {"monitor": monitor, "inside": inside, "outside": outside, "dsn": db.dsn}


def _rows(dsn: str, sql: str, params: Any) -> tuple[list[str], list[tuple[Any, ...]]]:
    with psycopg.connect(dsn) as conn:
        cur = conn.execute(sql, params)
        return [c.name for c in cur.description or []], list(cur.fetchall())


def test_the_sweep_statement(corpus: dict[str, Any]) -> None:
    """``new_window``, ``evaluated_monitors`` and the crossed join, with the seen-set and the collapse."""
    names, rows = _rows(as_worker(corpus["dsn"]), STATEMENT, {"lo": 0, "hi": 10**9, "theta": None})
    assert names == ["monitor_id", "document_id", "ingest_seq", "syndication_group_id", "cos", "match_basis",
                     "day_rank", "plan"]  # fmt: skip
    assert [(r[0], r[1], r[5], r[6]) for r in rows] == [(corpus["monitor"], corpus["inside"], "lexical", 1)]


def test_the_match_insert(corpus: dict[str, Any]) -> None:
    monitor, doc = corpus["monitor"], corpus["inside"]
    columns = [[7], [match_id(monitor, doc)], [monitor], [doc], [None], [0.4], ["lexical"]]
    with psycopg.connect(as_worker(corpus["dsn"])) as conn:
        assert conn.execute(_INSERT, columns).fetchall() == [(monitor,)]
        assert conn.execute(_INSERT, columns).fetchall() == []  # the seen-set: (document, monitor) is unique


def test_the_match_page(corpus: dict[str, Any]) -> None:
    monitor = corpus["monitor"]
    with psycopg.connect(corpus["dsn"], autocommit=True) as conn:
        for n, doc in enumerate((corpus["inside"], corpus["outside"])):
            conn.execute(
                "INSERT INTO monitor_matches (match_seq, match_id, monitor_id, document_id, match_basis) "
                "VALUES (%s, %s, %s, %s, 'lexical')",
                [n + 1, match_id(monitor, doc), monitor, doc],
            )
    names, rows = _rows(as_api(corpus["dsn"]), _MATCH_PAGE, {"id": monitor, "after": 0, "limit": 26})
    assert names == ["match_seq", "match_id", "matched_at", "score", "match_basis", "document_id"]
    assert [r[5] for r in rows] == [corpus["inside"]]  # the match whose document left the window is hidden


def test_the_dry_run(corpus: dict[str, Any]) -> None:
    spec = QuerySpec("harbor", "hybrid", (), (), True)
    params = dry_run_params(spec, unit(1.0), 0.9)
    assert _rows(as_api(corpus["dsn"]), DRY_RUN_SQL, params)[1] == [(1,)]  # the last 24 h, within the window


def test_each_shape_reads_only_the_published_relations() -> None:
    for sql in (STATEMENT, _MATCH_PAGE, DRY_RUN_SQL):
        assert "FROM documents" not in sql and "JOIN documents" not in sql
        assert "listable_documents" in sql
