"""The lexical level's plan for a high-frequency one-keyword query (M1.11a AC-2; spec Part 05 §5.2.3; REQ-C2-03,
REQ-C2-05, REQ-F2-02; migration 0003, ADR-026).

M1.11's first VM run read a one-keyword p95 of 12.9 s (max 112.8 s) at 1.06 M documents: with a frequency for a common
lexeme (ANALYZE's most-common elements of ``tsv``), the planner ran §5.2.3's level by walking ``search_text_pub``
newest-first (or the whole table) and testing ``tsv @@ $tq`` on each row, which reads every tested row's ``tsv`` from
TOAST. Migration 0003 keeps no statistics on the column, so the level takes the GIN bitmap at every frequency.

The corpus is the early measurement's own seeded generator (``es_eval.synthetic``), generated and loaded at test time
(I-6: no text is committed): 6,000 documents, about 10 s to load for each of the three tests (about 30 s added to
the suite). Its most frequent pseudo-word is in nearly every document, so the level has more than 5,000 matches and
reaches the rank cap (REQ-C2-05). The statement runs as
``es_api`` (its role settings) under the planner costs of ``ops/postgresql.conf`` (Part 03 §3.1.1), which the test
server, on PostgreSQL's built-in defaults, would not otherwise apply. The assertions are on the plan's shape, never on
wall-clock time.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from es_eval.synthetic import Corpus, load

from es.search.lexical import RANK_CAP, LexicalFilters, level_sql
from tests.support.database import Database
from tests.support.pins import REPO_ROOT

CORPUS = Corpus(documents=6_000, seed=3)
PLANNER = ("random_page_cost", "effective_cache_size")  # the server's planner costs of Part 03 §3.1.1
MIGRATION_0003 = REPO_ROOT / "es" / "db" / "migrations" / "0003_api_timeout_lexical_plan.sql"

type Conn = psycopg.Connection[Any]


def server_setting(name: str) -> str:
    """A setting of ``ops/postgresql.conf``, the production server's whole configuration."""
    text = (REPO_ROOT / "ops" / "postgresql.conf").read_text(encoding="utf-8")
    match = re.search(rf"^{name}\s*=\s*(\S+)", text, re.M)
    assert match, f"ops/postgresql.conf sets {name}"
    return match.group(1)


@pytest.fixture
def loaded(db: Database) -> Any:
    # the ages count back from now: the level's window is the database clock's (90 days), so a fixed anchor would
    # let the common word's in-window matches fall under the rank cap as the calendar moves on
    return load(db.dsn, CORPUS, datetime.now(UTC), log=lambda _: None)


def as_api(db: Database) -> Conn:
    """A connection as ``es_api`` with the production server's planner costs (session-level, this test only)."""
    conn = psycopg.connect(db.dsn_as("es_api"), autocommit=True)
    for name in PLANNER:
        conn.execute(f"SET {name} = '{server_setting(name)}'")
    return conn


def common_word(conn: Conn) -> tuple[str, int]:
    """The corpus's most frequent pseudo-word (rank 1 of its vocabulary) and its document count."""
    word = str(CORPUS.words[0])
    row = conn.execute("SELECT count(*) FROM search_text WHERE tsv @@ %s::tsquery", [word]).fetchone()
    assert row is not None
    return word, int(row[0])


def level(conn: Conn, word: str, *, explain: bool = False) -> Any:
    lo = conn.execute("SELECT now() - search_window()").fetchone()[0]  # type: ignore[index]
    statement = level_sql(LexicalFilters(lo), exclude_level1=False)
    if explain:
        return conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, {"tq": word, "lo": lo}).fetchone()[
            0
        ][0]  # type: ignore[index]
    return conn.execute(statement, {"tq": word, "lo": lo}).fetchall()


def nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    out = [plan]
    for child in plan.get("Plans", []):
        out += nodes(child)
    return out


def test_a_high_frequency_one_keyword_level_takes_the_gin_bitmap_and_tests_tsv_on_no_row(
    db: Database, loaded: Any
) -> None:
    """The fixed property: ``tsv @@`` is never a row filter on ``search_text`` (which reads the column's TOAST), the
    matches come from the GIN index as an exact bitmap (no lossy page, so no recheck reads ``tsv`` either), and the
    level reaches the rank cap."""
    with as_api(db) as conn:
        word, count = common_word(conn)
        assert count > RANK_CAP  # REQ-C2-05's fixture: more than 5,000 matches
        plan = level(conn, word, explain=True)["Plan"]
        on_text = [n for n in nodes(plan) if n.get("Relation Name") == "search_text"]
        assert not [n for n in on_text if "tsv @@" in n.get("Filter", "")], [n["Node Type"] for n in on_text]
        bitmap = [n for n in nodes(plan) if n["Node Type"] == "Bitmap Index Scan"]
        assert [n["Index Name"] for n in bitmap] == ["search_text_tsv"]
        heap = next(n for n in on_text if n["Node Type"] == "Bitmap Heap Scan")
        assert heap["Lossy Heap Blocks"] == 0 and heap["Exact Heap Blocks"] > 0
        rows = level(conn, word)
        assert len(rows) == 200 and rows[0][5] == RANK_CAP + 1  # the list length, and the cap detected


def test_the_level_returns_what_the_walk_returned(db: Database, loaded: Any) -> None:
    """§5.2.3's results are unchanged: the same statement, with the planner held to the walk the first run took (the
    GIN bitmap switched off for this transaction only), returns the same ids, ranks and order."""
    with as_api(db) as conn:
        word, _ = common_word(conn)
        fixed = level(conn, word)
        with conn.transaction():
            conn.execute("SET LOCAL enable_bitmapscan = off")
            walked_plan = level(conn, word, explain=True)["Plan"]
            walked = level(conn, word)
        filters = [n.get("Filter", "") for n in nodes(walked_plan) if n.get("Relation Name") == "search_text"]
        assert any("tsv @@" in f for f in filters)  # the reference really is the walk
        assert fixed == walked and len(fixed) == 200


def test_tsv_keeps_no_statistics_and_0003_clears_gathered_ones(db: Database, loaded: Any) -> None:
    """The mechanism (migration 0003): ``tsv``'s statistics target is 0, the load's ANALYZE gathered nothing for it,
    and 0003's statements clear statistics a loaded database had already gathered."""
    with db.connect() as conn:
        target = conn.execute(
            "SELECT attstattarget FROM pg_attribute WHERE attrelid = 'search_text'::regclass AND attname = 'tsv'"
        ).fetchone()
        assert target == (0,)
        stats = "SELECT count(*) FROM pg_stats WHERE tablename = 'search_text' AND attname = 'tsv'"
        assert conn.execute(stats).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM pg_stats WHERE tablename = 'search_text' AND attname = 'published_at'"
        ).fetchone() == (1,)  # the other columns keep theirs
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE search_text ALTER COLUMN tsv SET STATISTICS -1")
            conn.execute("ANALYZE search_text")
            assert conn.execute(stats).fetchone() == (1,)
            conn.execute(Path(MIGRATION_0003).read_text(encoding="utf-8"))
            assert conn.execute(stats).fetchone() == (0,)
