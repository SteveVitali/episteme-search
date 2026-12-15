"""The search query shapes in 0001's names, each run (M1.4 AC 8; REQ-F2-13; spec Part 03 §3.10, 17_F2 F3 and A4).

One test per search shape of 17_F2 F3 (07_C2's row, the search reads 06_C1 adds, and A4's four for the window: the clock
and window start, the similar anchor, the copies and the retention batch): each plans and runs on a small synthetic
corpus inside a ``REPEATABLE READ READ ONLY`` snapshot, the window start read in that snapshot (``now() - (SELECT
search_window())``, §3.4) and bound into every query on ``search_docs`` or ``search_text``. Each shape's check includes
a document just outside the window that it must not return. The lexical shapes run the shipped statement
(``es.search.lexical.level_sql``) and the ``lexeme_df`` rebuild runs the job's; the dense, similar and frozen-set shapes
are §5.3.5's, §5.8's and §5.7's published text until their owners (M1.5, M1.6a, M2) ship their modules, which then take
these tests over. M1.6a's are taken over: the copies count, §5.5's canonicals and the rerank input run the shipped
statements; so are M2.1's: the similar anchor (``es.search.similar.ANCHOR_SQL``), the similar scan
(``es.search.dense.scan_sql`` with ``similar_predicates``), the URL and alias lookups
(``es.db.aliases.BY_URL_SQL``, ``ALIAS_SQL``). The monitor shapes join at M4a.2 (Part 11 §11.1).
"""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.db.aliases import ALIAS_SQL, BY_URL_SQL
from es.ingest.embed import seed_space_sync
from es.search.collapse import COPY_COUNT_SQL, canonicals_sql
from es.search.dense import scan_sql
from es.search.lexical import LexicalFilters, level_sql
from es.search.rerank import INPUT_SQL as RERANK_INPUT_SQL
from es.search.similar import ANCHOR_SQL, similar_predicates
from es.worker.lexeme_df import _DELETE as LEXEME_DF_DELETE
from es.worker.lexeme_df import _INSERT as LEXEME_DF_INSERT
from tests.db.search_rows import Doc, outlet, store

type Conn = psycopg.Connection[Any]

BODY = "Officials met on Monday and spoke with residents for about an hour."


def _vector(seed_text: str) -> str:
    rng = random.Random(seed_text)  # noqa: S311 -- fixture vectors, not a secret
    values = [rng.gauss(0.0, 1.0) for _ in range(1024)]
    norm = math.sqrt(sum(v * v for v in values))
    return "[" + ",".join(f"{v / norm:.5f}" for v in values) + "]"


@dataclass
class Corpus:
    now: datetime
    outlets: dict[str, UUID]
    docs: dict[str, UUID]
    group: UUID
    vectors: dict[str, str]

    @property
    def outside(self) -> UUID:
        return self.docs["outside"]


def _embed(conn: Conn, document_id: UUID, vector: str) -> None:
    """§3.10's vector statements of the publication batch (the stored vector and the binary code)."""
    conn.execute(
        "INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64) "
        "VALUES (%s, 1, %s::halfvec(1024), 10, '\\x00', 0)",
        [document_id, vector],
    )
    conn.execute(
        "UPDATE search_docs SET space_id = 1, code = binary_quantize(%s::halfvec(1024))::bit(1024) "
        "WHERE document_id = %s",
        [vector, document_id],
    )


@pytest.fixture
def corpus(conn: Conn) -> Corpus:
    seed_space_sync(conn)
    now = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    start = conn.execute("SELECT now() - (SELECT search_window())").fetchone()[0]  # type: ignore[index]
    outlets = {name: outlet(conn, f"{name}.shapes.example") for name in ("big", "small1", "small2", "small3")}
    spec = {
        "recent": ("big", Doc("Harbor bridge reopens", now - timedelta(days=1), BODY)),
        "week": ("small1", Doc("Harbor bridge inspection", now - timedelta(days=5), BODY)),
        "month": ("small2", Doc("Harbor ferry strike", now - timedelta(days=20), BODY)),
        "denied": ("small3", Doc("Harbor bridge toll", now - timedelta(days=2), BODY, ai_input="deny")),
        "teaser": ("big", Doc("Harbor bridge closure", now - timedelta(days=3), None, "Bridge teaser")),
        "copy_a": ("big", Doc("Harbor bridge wire story", now - timedelta(days=4), BODY)),
        "copy_b": ("small1", Doc("Harbor bridge wire story", now - timedelta(days=4, hours=1), BODY)),
        "copy_c": ("small2", Doc("Harbor bridge wire story", now - timedelta(days=4, hours=2), BODY)),
        "outside": ("big", Doc("Harbor bridge history", start - timedelta(hours=1), BODY)),
    }
    docs = {key: store(conn, outlets[o], [doc])[0] for key, (o, doc) in spec.items()}
    # One syndication group of three copies (dedup's writer is M0.7's; the rows here follow its election).
    group = conn.execute(
        "INSERT INTO syndication_groups (group_id, canonical_document_id, member_count) VALUES (uuidv7(), %s, 3) "
        "RETURNING group_id",
        [docs["copy_c"]],
    ).fetchone()[0]  # type: ignore[index]
    with conn.transaction():
        copies = [docs["copy_a"], docs["copy_b"], docs["copy_c"]]
        conn.execute(
            "UPDATE documents SET syndication_group_id = %s, is_group_canonical = (document_id = %s) "
            "WHERE document_id = ANY (%s::uuid[])",
            [group, docs["copy_c"], copies],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [copies])
    vectors = {key: _vector(key) for key in docs}
    for key, document_id in docs.items():
        _embed(conn, document_id, vectors[key])
    conn.execute("INSERT INTO document_texts (document_id, body) SELECT document_id, %s FROM documents "
                 "WHERE content_class = 'fulltext' ON CONFLICT DO NOTHING", [BODY])  # fmt: skip
    conn.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")
    return Corpus(now, outlets, docs, group, vectors)


def _in_snapshot(conn: Conn, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Plan, then run, inside one ``REPEATABLE READ READ ONLY`` snapshot with ``lo`` read in it (§5.1.3 step 4)."""
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        seq, lo = conn.execute("SELECT seq, now() - (SELECT search_window()) FROM ingest_clock").fetchone()  # type: ignore[misc]
        bound = {"lo": lo, "seq": seq} | params
        conn.execute("EXPLAIN " + sql, bound)
        return conn.execute(sql, bound).fetchall()


def _first(rows: list[tuple[Any, ...]]) -> set[Any]:
    return {r[0] for r in rows}


# ---- the shapes ---------------------------------------------------------------------------------------------------

_DENSE = """
SELECT c.document_id, c.syndication_group_id, c.is_group_canonical, c.published_at,
       1 - (e.emb <=> %(qv)s::halfvec(1024)) AS cos
FROM (SELECT document_id, syndication_group_id, is_group_canonical, published_at FROM search_docs
      WHERE listable AND space_id = 1 AND published_at >= %(lo)s{predicates}
      ORDER BY code <~> binary_quantize(%(qv)s::halfvec(1024))::bit(1024), document_id LIMIT 200) c
JOIN doc_embeddings e USING (document_id)
ORDER BY e.emb <=> %(qv)s::halfvec(1024), c.document_id LIMIT 200
"""  # §5.3.5, in bind names


def _dense(predicates: str = "") -> str:
    return _DENSE.format(predicates=predicates)


_SCAN_BINDS = {"space": 1, "c": 200}


def _similar(*, grouped: bool) -> str:
    """§5.8 step 2 as shipped: the dense scan with the similar predicates inside its inner query."""
    return scan_sql(LexicalFilters(_T), similar_predicates(grouped))


def _lexical(filters: LexicalFilters, *, level2: bool = False) -> str:
    return level_sql(filters, exclude_level1=level2)


@dataclass(frozen=True)
class Shape:
    name: str
    sql: Callable[[Corpus], str]
    params: Callable[[Corpus], dict[str, Any]]
    check: Callable[[Corpus, list[tuple[Any, ...]]], None]


def _lexical_params(tq: str, **extra: Any) -> Callable[[Corpus], dict[str, Any]]:
    return lambda c: (
        {"tq": tq, "hi": None, "src": [], "ex": [], "level1": []}
        | {k: (v(c) if callable(v) else v) for k, v in extra.items()}
    )


def _excludes_outside(c: Corpus, rows: list[tuple[Any, ...]]) -> set[Any]:
    ids = _first(rows)
    assert c.outside not in ids
    return ids


_T = datetime(2000, 1, 1, tzinfo=UTC)  # a placeholder filter value: level_sql reads only which filters are present

SHAPES = [
    Shape("lexical L1", lambda c: _lexical(LexicalFilters(_T)), _lexical_params("'harbor' & 'bridg'"),
          lambda c, r: _assert(_excludes_outside(c, r) == {c.docs[k] for k in
                               ("recent", "week", "denied", "teaser", "copy_a", "copy_b", "copy_c")})),
    Shape("lexical L2", lambda c: _lexical(LexicalFilters(_T), level2=True),
          _lexical_params("( 'harbor' & 'ferri' ) | ( 'harbor' & 'bridg' )", level1=lambda c: [c.docs["recent"]]),
          lambda c, r: _assert(c.docs["month"] in _excludes_outside(c, r) and c.docs["recent"] not in _first(r))),
    Shape("lexical outlet include", lambda c: _lexical(LexicalFilters(_T, sources=())),
          _lexical_params("'harbor'", src=lambda c: [c.outlets["small1"], c.outlets["small2"]]),
          lambda c, r: _assert(_excludes_outside(c, r) == {c.docs[k] for k in ("week", "month", "copy_b", "copy_c")})),
    Shape("lexical outlet exclude", lambda c: _lexical(LexicalFilters(_T, exclude_sources=(UUID(int=1),))),
          _lexical_params("'harbor'", ex=lambda c: [c.outlets["big"]]),
          lambda c, r: _assert(not {c.docs[k] for k in ("recent", "teaser", "copy_a")} & _excludes_outside(c, r))),
    Shape("lexical date range", lambda c: _lexical(LexicalFilters(_T, published_before=_T)),
          _lexical_params("'harbor'", hi=lambda c: c.now - timedelta(days=4, minutes=30)),
          lambda c, r: _assert(_excludes_outside(c, r) == {c.docs[k] for k in ("week", "month", "copy_b", "copy_c")})),
    Shape("lexical phrase and negation", lambda c: _lexical(LexicalFilters(_T)),
          _lexical_params("'harbor' <-> 'bridg' & !'toll'"),
          lambda c, r: _assert(c.docs["denied"] not in _excludes_outside(c, r) and c.docs["recent"] in _first(r))),
    Shape("lexical Ask re-run", lambda c: _lexical(LexicalFilters(_T, ai_eligible=True)), _lexical_params("'harbor'"),
          lambda c, r: _assert(not {c.docs["denied"], c.docs["teaser"]} & _excludes_outside(c, r))),
    Shape("dense unfiltered", lambda c: _dense(), lambda c: {"qv": c.vectors["recent"]},
          lambda c, r: _assert(r[0][0] == c.docs["recent"] and len(_excludes_outside(c, r)) == 8)),
    Shape("dense 7 days", lambda c: _dense(), lambda c: {"qv": c.vectors["month"], "lo": c.now - timedelta(days=7)},
          lambda c, r: _assert(c.docs["month"] not in _excludes_outside(c, r) and len(r) == 7)),
    Shape("dense 3 small outlets", lambda c: _dense(" AND outlet_id = ANY (%(src)s::uuid[])"),
          lambda c: {"qv": c.vectors["week"], "src": [c.outlets[f"small{i}"] for i in (1, 2, 3)]},
          lambda c, r: _assert(_excludes_outside(c, r) == {c.docs[k] for k in
                               ("week", "month", "denied", "copy_b", "copy_c")})),
    Shape("dense exclusion", lambda c: _dense(" AND NOT (outlet_id = ANY (%(ex)s::uuid[]))"),
          lambda c: {"qv": c.vectors["recent"], "ex": [c.outlets["big"]]},
          lambda c, r: _assert(c.docs["recent"] not in _excludes_outside(c, r))),
    Shape("dense Ask re-run", lambda c: _dense(" AND ai_input AND NOT teaser_only"),
          lambda c: {"qv": c.vectors["denied"]},
          lambda c, r: _assert(not {c.docs["denied"], c.docs["teaser"]} & _excludes_outside(c, r))),
    Shape("similar anchor", lambda c: ANCHOR_SQL,  # M2.1's shipped statement (es.search.similar)
          lambda c: {"self": c.docs["copy_a"]},
          lambda c, r: _assert(r[0][0] == c.docs["copy_a"] and r[0][1] == c.group and r[0][2] == 1)),
    Shape("similar anchor outside the window", lambda c: ANCHOR_SQL,
          lambda c: {"self": c.outside}, lambda c, r: _assert(r == [])),
    Shape("similar dense, grouped anchor", lambda c: _similar(grouped=True),  # M2.1's shipped scan
          lambda c: {"qv": c.vectors["copy_a"], "self": c.docs["copy_a"], "group": c.group} | _SCAN_BINDS,
          lambda c, r: _assert(not {c.docs[k] for k in ("copy_a", "copy_b", "copy_c")} & _excludes_outside(c, r)
                               and len(r) == 5)),
    Shape("similar dense, ungrouped anchor", lambda c: _similar(grouped=False),
          lambda c: {"qv": c.vectors["recent"], "self": c.docs["recent"]} | _SCAN_BINDS,
          lambda c, r: _assert(c.docs["recent"] not in _excludes_outside(c, r) and len(r) == 7)),
    Shape("hydration",
          lambda c: "SELECT d.*, o.name AS outlet_name, o.domain, o.blurb_off FROM listable_documents d "
                    "JOIN outlets o USING (outlet_id) WHERE d.document_id = ANY (%(ids)s::uuid[])",
          lambda c: {"ids": list(c.docs.values())}, lambda c, r: _assert(len(_excludes_outside(c, r)) == 8)),
    Shape("copies",
          lambda c: "SELECT document_id, outlet_id, published_at FROM listable_documents WHERE syndication_group_id = "
                    "%(group)s AND document_id <> %(self)s ORDER BY published_at, document_id LIMIT 20",
          lambda c: {"group": c.group, "self": c.docs["copy_c"]},
          lambda c, r: _assert([x[0] for x in r] == [c.docs["copy_b"], c.docs["copy_a"]])),
    Shape("copy_count", lambda c: COPY_COUNT_SQL,  # M1.6a's shipped statement (es.search.collapse)
          lambda c: {"groups": [c.group]}, lambda c, r: _assert(r == [(c.group, 3)])),
    Shape("collapse canonicals", lambda c: canonicals_sql(LexicalFilters(_T)),  # §5.5's query (es.search.collapse)
          lambda c: {"groups": [c.group], "hi": None, "src": [], "ex": []},
          lambda c, r: _assert([(x[0], x[1]) for x in r] == [(c.group, c.docs["copy_c"])])),
    Shape("collapse canonicals filtered", lambda c: canonicals_sql(LexicalFilters(_T, sources=(UUID(int=1),))),
          lambda c: {"groups": [c.group], "hi": None, "src": [c.outlets["small1"]], "ex": []},
          lambda c, r: _assert(r == [])),  # the canonical (small2's copy) fails a filter to small1
    Shape("LLM hydration",
          lambda c: "SELECT document_id, title, publisher_description, body FROM llm_eligible_documents "
                    "WHERE document_id = ANY (%(ids)s::uuid[])",
          lambda c: {"ids": list(c.docs.values())},
          lambda c, r: _assert(not {c.docs["denied"], c.docs["teaser"]} & _excludes_outside(c, r) and len(r) == 6)),
    Shape("rerank input", lambda c: RERANK_INPUT_SQL,  # M1.6a's shipped statement (es.search.rerank)
          lambda c: {"ids": list(c.docs.values())},
          lambda c, r: _assert(len(_excludes_outside(c, r)) == 8 and {x[3] for x in r if x[0] == c.docs["teaser"]}
                               == {None})),
    Shape("URL lookup", lambda c: BY_URL_SQL,  # M2.1's shipped statement (es.db.aliases)
          lambda c: {"hash": None}, lambda c, r: None),  # parameters filled from the corpus below
    Shape("alias lookup", lambda c: ALIAS_SQL,  # M2.1's shipped statement (es.db.aliases)
          lambda c: {"ids": [UUID(int=7)]}, lambda c, r: None),
    Shape("outlet stats", lambda c: "SELECT outlet_id, document_count FROM outlet_window_stats ORDER BY outlet_id",
          lambda c: {}, lambda c, r: _assert(sum(x[1] for x in r) == 8)),
    Shape("clock and window start", lambda c: "SELECT seq, now() - (SELECT search_window()) FROM ingest_clock",
          lambda c: {}, lambda c, r: _assert(len(r) == 1 and r[0][1] > c.now - timedelta(days=91))),
    # §3.10 "Retention", repeated until no row (§3.6): the one window shape that selects past the window.
    Shape("retention batch",
          lambda c: "SELECT document_id FROM documents WHERE published_at <= now() - (SELECT search_window()) "
                    "ORDER BY published_at LIMIT 5000",
          lambda c: {}, lambda c, r: None),  # checked below: it selects exactly what the reads never return
    Shape("frozen-set write",
          lambda c: "INSERT INTO search_sets (set_id, account_id, kind, retrieval, watermark, document_ids, scores, "
                    "notices, params_hash, expires_at) VALUES (uuidv7(), %(account)s, 'search', 'lexical', %(seq)s, "
                    "%(ids)s::uuid[], %(scores)s::real[], '[]', %(hash)s, now() + interval '30 minutes') "
                    "RETURNING set_id",
          lambda c: {"account": UUID(int=1), "ids": [c.docs["recent"], c.docs["week"]], "scores": [1.0, 0.5],
                     "hash": hashlib.sha256(b"params").digest()},
          lambda c, r: _assert(len(r) == 1)),
    Shape("lexeme_df rebuild",
          lambda c: LEXEME_DF_DELETE + "; " + LEXEME_DF_INSERT.replace("%s::integer", "%(pct)s::integer"),
          lambda c: {"pct": 100}, lambda c, r: None),
]  # fmt: skip


def _assert(condition: object) -> None:
    assert condition


# The shapes that write (the frozen set, the lexeme_df rebuild) run outside the read-only snapshot.
_WRITES = {"frozen-set write", "lexeme_df rebuild"}


@pytest.mark.parametrize("shape", SHAPES, ids=lambda s: s.name)
def test_the_shape_plans_and_runs_with_the_window_bound(conn: Conn, corpus: Corpus, shape: Shape) -> None:
    params = shape.params(corpus)
    sql = shape.sql(corpus)
    if shape.name == "URL lookup":
        params["hash"] = conn.execute(
            "SELECT url_key_hash FROM documents WHERE document_id = %s", [corpus.docs["recent"]]
        ).fetchone()[0]  # type: ignore[index]
        assert _in_snapshot(conn, sql, params) == [(corpus.docs["recent"],)]
        outside = conn.execute("SELECT url_key_hash FROM documents WHERE document_id = %s", [corpus.outside]).fetchone()
        assert _in_snapshot(conn, sql, {"hash": outside[0]}) == []  # type: ignore[index]
        return
    if shape.name == "alias lookup":
        conn.execute(
            "INSERT INTO document_aliases (alias_id, survivor_id, reason) "
            "VALUES (%s, %s, 'merged'), (%s, %s, 'merged')",
            [UUID(int=7), corpus.docs["week"], UUID(int=8), corpus.outside],
        )
        assert _in_snapshot(conn, sql, params) == [(UUID(int=7), corpus.docs["week"])]
        assert _in_snapshot(conn, sql, {"ids": [UUID(int=8)]}) == []
        return
    if shape.name == "retention batch":
        assert _in_snapshot(conn, sql, params) == [(corpus.outside,)]
        with conn.transaction():
            (ids,) = zip(*conn.execute(sql).fetchall(), strict=True)
            assert conn.execute("SELECT purge_documents(%s::uuid[])", [list(ids)]).fetchone() == (1,)
        assert conn.execute(sql).fetchall() == []  # the loop's stop
        remaining = {r[0] for r in conn.execute("SELECT document_id FROM documents").fetchall()}
        assert corpus.outside not in remaining and set(corpus.docs.values()) - {corpus.outside} <= remaining
        return
    if shape.name in _WRITES:
        with conn.transaction():
            seq, lo = conn.execute("SELECT seq, now() - (SELECT search_window()) FROM ingest_clock").fetchone()  # type: ignore[misc]
            bound = {"lo": lo, "seq": seq} | params
            for statement in sql.split("; "):
                conn.execute("EXPLAIN " + statement, bound)
                cur = conn.execute(statement, bound)
            rows = cur.fetchall() if cur.description else []
        if shape.name == "lexeme_df rebuild":
            assert conn.execute("SELECT ndoc FROM lexeme_df WHERE word = 'harbor'").fetchone() == (9,)
            return
        stored = conn.execute(
            "SELECT document_ids, watermark FROM search_sets WHERE set_id = %s", [rows[0][0]]
        ).fetchone()
        assert stored == ([corpus.docs["recent"], corpus.docs["week"]], seq)
        # The frozen-set read (§5.7.1 "Later pages", step 1), then its re-check through listable_documents.
        read = conn.execute(
            "SELECT document_ids, scores, notices, params_hash, watermark FROM search_sets "
            "WHERE set_id = %s AND account_id = %s AND expires_at > now()",
            [rows[0][0], UUID(int=1)],
        ).fetchone()
        assert read is not None and read[4] == seq
        assert conn.execute(
            "SELECT count(*) FROM search_sets WHERE set_id = %s AND account_id = %s AND expires_at > now()",
            [rows[0][0], UUID(int=2)],
        ).fetchone() == (0,)  # another account cannot read it
        return
    shape.check(corpus, _in_snapshot(conn, sql, params))


def test_every_search_table_shape_carries_the_window_bound() -> None:
    """The bound is in the text of every shape that reads a search table (§5.4: "Every query on search_docs or
    search_text that serves a request carries the window bound"); the rebuild is the one exception (§3.5.4)."""
    corpus = Corpus(datetime(2026, 1, 1, tzinfo=UTC), {}, {}, UUID(int=0), {})
    for shape in SHAPES:
        text = shape.sql(corpus)
        if shape.name == "lexeme_df rebuild" or not any(t in text for t in ("search_docs", "search_text")):
            continue
        assert "published_at >=" in text or "published_at >" in text, shape.name
        assert "listable" in text, shape.name
