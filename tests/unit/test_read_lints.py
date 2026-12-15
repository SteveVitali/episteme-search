"""The read lints and the mirror and rank rows (``tests/lint/reads.py``; M1.4 AC 2, 6 and 9; REQ-C1-08, REQ-F2-16,
REQ-F2-03, REQ-C2-11, REQ-C2-03): the shipped tree is clean, and each row fails on a planted violation."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests.lint import harness
from tests.lint.reads import (
    RERANK_BUILDER,
    check_bounded_search,
    check_lexical_rank,
    check_mirror_writer,
    check_read_relations,
    check_summary_validity,
    check_window_expiry,
    check_window_reader,
)
from tests.support.pins import REPO_ROOT

ROWS = {
    "read-relations": check_read_relations,
    "window-reader": check_window_reader,
    "bounded-search": check_bounded_search,
    "mirror-writer": check_mirror_writer,
    "lexical-rank": check_lexical_rank,
    "window-expiry": check_window_expiry,
    "summary-validity": check_summary_validity,
}


def _plant(root: Path, rel: str, body: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return root


def _found(rule: str, root: Path) -> list[tuple[str, str]]:
    return [(v.path, v.rule) for v in ROWS[rule](root)]


def test_the_rows_are_rules_of_the_harness_and_the_tree_is_clean() -> None:
    assert set(ROWS) <= {r.id for r in harness.RULES}
    for check in ROWS.values():
        assert check(REPO_ROOT) == []


PLANTED = [
    # REQ-C1-08: a read or prompt module reading documents or document_texts.
    ("read-relations", "es/api/x.py", 'SQL = "SELECT title FROM documents WHERE document_id = %s"\n'),
    ("read-relations", "es/search/x.py",
     'SQL = "SELECT d.title FROM listable_documents d JOIN documents e USING (x)"\n'),
    ("read-relations", "es/llm/prompt.py", 'SQL = "SELECT body FROM document_texts WHERE document_id = %s"\n'),
    ("read-relations", "es/monitors/x.py", 'SQL = f"SELECT * FROM public.documents WHERE {where}"\n'),
    ("read-relations", RERANK_BUILDER, 'SQL = "SELECT body FROM document_texts WHERE document_id = ANY (%s)"\n'),
    # Review of M1.4: request-side code outside the old read-module list, a comma join, a JOIN fragment, the prompt
    # modules' own rule, and a package no list names yet.
    ("read-relations", "es/db/hydrate.py", 'SQL = "SELECT title FROM documents WHERE document_id = ANY (%s)"\n'),
    ("read-relations", "es/shell/x.py", 'SQL = "SELECT d.title FROM document_texts t JOIN y USING (z)"\n'),
    ("read-relations", "es/api/z.py", 'SQL = "SELECT d.title FROM outlets o, documents d WHERE o.x = d.x"\n'),
    ("read-relations", "es/search/z.py", 'JOIN_TEXT = " JOIN documents d USING (document_id)"\n'),
    ("read-relations", "es/newpkg/x.py", 'SQL = "SELECT title FROM documents"\n'),
    ("read-relations", "es/llm/prompt.py", 'SQL = "SELECT title FROM listable_documents WHERE document_id = %s"\n'),
    ("read-relations", "es/llm/x.py",
     'SQL = "SELECT document_id FROM search_text WHERE listable AND published_at >= %s"\n'),
    # REQ-F2-16: another reader of window_days; a bare search_window() in a filter.
    ("window-reader", "es/api/x.py", "SQL = \"SELECT value FROM policy_config WHERE key = 'window_days'\"\n"),
    ("window-reader", "es/worker/x.py",
     'conn.execute("SELECT value FROM policy_config WHERE key = %s", ["window_days"])\n'),
    ("window-reader", "es/db/migrations/0099_x.sql",
     "CREATE VIEW v AS SELECT 1 FROM policy_config WHERE key = 'window_days';\n"),
    ("window-reader", "es/search/x.py",
     'SQL = "SELECT document_id FROM search_docs WHERE listable AND published_at > now() - search_window()"\n'),
    # REQ-F2-16: a read of a search table without listable and the bound.
    ("bounded-search", "es/search/x.py", 'SQL = "SELECT document_id FROM search_text WHERE tsv @@ %s::tsquery"\n'),
    ("bounded-search", "es/api/x.py", 'SQL = "SELECT count(*) FROM search_docs WHERE published_at >= %s"\n'),
    ("bounded-search", "es/monitors/x.py",
     'SQL = """\nWITH m AS (SELECT document_id FROM search_docs WHERE listable)\nSELECT * FROM m\n"""\n'),
    # Review of M1.4: an INSERT … SELECT, a negated listable, a minus-infinity bound, an unbounded UNION branch,
    # request-side code outside the old read-module list.
    ("bounded-search", "es/monitors/y.py",
     'SQL = "INSERT INTO monitor_matches (monitor_id, document_id) SELECT %s, document_id FROM search_text '
     'WHERE tsv @@ %s"\n'),
    ("bounded-search", "es/search/n.py",
     'SQL = "SELECT document_id FROM search_docs WHERE NOT listable AND published_at >= %s"\n'),
    ("bounded-search", "es/search/f.py",
     'SQL = "SELECT document_id FROM search_docs WHERE listable = false AND published_at >= %s"\n'),
    ("bounded-search", "es/search/i.py",
     "SQL = \"SELECT document_id FROM search_docs WHERE listable AND published_at >= '-infinity'\"\n"),
    ("bounded-search", "es/search/u.py",
     'SQL = "SELECT document_id FROM search_docs WHERE listable AND published_at >= %s '
     'UNION ALL SELECT document_id FROM search_text"\n'),
    ("bounded-search", "es/db/x.py", 'SQL = "SELECT document_id FROM search_docs s, outlets o WHERE o.x = s.x"\n'),
    # REQ-F2-03, REQ-C2-11: another writer of a mirrored column.
    ("mirror-writer", "es/ingest/x.py", 'SQL = "UPDATE search_docs SET listable = true WHERE document_id = %s"\n'),
    ("mirror-writer", "es/ops/x.py", 'SQL = "UPDATE search_text t SET published_at = %s, tsv = %s"\n'),
    ("mirror-writer", "es/worker/x.py",
     'SQL = "INSERT INTO search_docs (document_id, listable) VALUES (%s, true)"\n'),
    ("mirror-writer", "es/ingest/y.py",
     'SQL = "INSERT INTO search_text (document_id, tsv) VALUES (%s, %s) ON CONFLICT (document_id) DO UPDATE SET '
     'outlet_id = excluded.outlet_id"\n'),
    ("mirror-writer", "es/db/migrations/0099_x.sql",
     "CREATE FUNCTION f() RETURNS void LANGUAGE sql AS $$ UPDATE search_docs SET (ai_input, teaser_only) = (true, "
     "false) $$;\n"),
    ("mirror-writer", "es/ops/z.py", 'q = sql.SQL("UPDATE {} SET x = 1").format(sql.Identifier("search_docs"))\n'),
    ("mirror-writer", "ops/fix.sh.py", 'SQL = "COPY search_text FROM STDIN"\n'),
    # Review of M1.4: an insert without a column list, a subquery in the SET list, a table named at run time.
    ("mirror-writer", "es/ingest/z.py", 'SQL = "INSERT INTO search_docs SELECT * FROM staged"\n'),
    ("mirror-writer", "es/ingest/w.py",
     'SQL = "UPDATE search_docs SET space_id = (SELECT s FROM spaces WHERE active), listable = true"\n'),
    ("mirror-writer", "es/ops/r.py", 'T = "search_docs"\nSQL = f"UPDATE {T} SET listable = true"\n'),
    # REQ-F3-03 (M1.7a): a migration that fixes an expiry with a literal interval of days or more.
    ("window-expiry", "es/db/migrations/0099_x.sql",
     "ALTER TABLE documents ADD COLUMN expires_at timestamptz GENERATED ALWAYS AS (published_at + interval '90 days') "
     "STORED;\n"),
    ("window-expiry", "es/db/migrations/0099_y.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - '60 days'::interval;\n"),
    ("window-expiry", "es/db/migrations/0099_z.sql",
     "CREATE INDEX i ON documents (published_at) WHERE published_at > now() - make_interval(days => 90);\n"),
    ("window-expiry", "es/db/migrations/0099_w.sql",
     "CREATE FUNCTION f() RETURNS interval LANGUAGE sql RETURN INTERVAL '3 mons';\n"),
    ("window-expiry", "es/db/migrations/0099_v.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - interval '90' day;\n"),
    ("window-expiry", "es/db/migrations/0099_u.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - CAST('90 days' AS interval);\n"),
    ("window-expiry", "es/db/migrations/0099_t.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - make_interval(0, 0, 0, 90);\n"),
    ("window-expiry", "es/db/migrations/0099_s.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - interval '2160 hours';\n"),
    ("window-expiry", "es/db/migrations/0099_r.sql",
     "CREATE FUNCTION w() RETURNS interval LANGUAGE sql RETURN (SELECT make_interval(hours => 24 * 90));\n"),
    ("window-expiry", "es/db/migrations/0099_q.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - interval 'P3M';\n"),
    ("window-expiry", "es/db/migrations/0099_p.sql",
     "CREATE VIEW v AS SELECT * FROM documents WHERE published_at > now() - '36:00:00'::interval;\n"),
    # REQ-C2-03: ts_rank_cd, or ranking on tsv.
    ("lexical-rank", "es/search/x.py", 'SQL = "SELECT ts_rank_cd(tsv_head, q) FROM search_text"\n'),
    ("lexical-rank", "es/search/y.py", 'SQL = "SELECT ts_rank(t.tsv, %s::tsquery, 1) FROM search_text t"\n'),
    ("lexical-rank", "es/search/w.py", "SQL = \"SELECT ts_rank('{0.1,0.2,0.4,1.0}', tsv, q) FROM search_text\"\n"),
    ("lexical-rank", "es/search/a.py",
     'SQL = "SELECT ts_rank(array[0.1, 0.2, 0.4, 1.0]::float4[], t.tsv, q) FROM search_text t"\n'),
]  # fmt: skip


PLANTED += [
    # REQ-A3-30 (M2.1): a second reading of the cache, wherever it sits, in any form.
    ("summary-validity", "es/api/x.py", 'SQL = "SELECT text FROM summaries WHERE document_id = %s"\n'),
    ("summary-validity", "es/api/y.py",
     'SQL = "SELECT d.title, s.text FROM listable_documents d LEFT JOIN summaries s USING (document_id)"\n'),
    ("summary-validity", "es/llm/z.py", 'SQL = "SELECT s.state FROM llm_eligible_documents d, summaries s"\n'),
    ("summary-validity", "es/db/suppressions.py",
     'SQL = "DELETE FROM summaries WHERE document_id IN (SELECT document_id FROM summaries WHERE x)"\n'),
    ("summary-validity", "eval/es_eval/x.py", 'SQL = "SELECT count(*) FROM public.summaries"\n'),
]  # fmt: skip


@pytest.mark.parametrize(("rule", "rel", "source"), PLANTED, ids=[f"{r}:{p}" for r, p, _ in PLANTED])
def test_a_planted_violation_fails_its_row(tmp_path: Path, rule: str, rel: str, source: str) -> None:
    assert _found(rule, _plant(tmp_path, rel, source)) == [(rel, rule)]


ALLOWED = [
    ("read-relations", "es/api/x.py",
     'SQL = "SELECT d.* FROM listable_documents d JOIN outlets o USING (outlet_id)"\n'),
    ("read-relations", "es/ingest/x.py", 'SQL = "SELECT title FROM documents WHERE document_id = %s"\n'),  # ingest
    ("read-relations", RERANK_BUILDER,
     'SQL = "SELECT d.title, left(t.body, 4000) FROM listable_documents d LEFT JOIN document_texts t USING (x)"\n'),
    ("read-relations", "es/api/y.py", '"""Reads FROM documents never happen here."""\n'),  # a docstring
    ("window-reader", "es/ops/policy.py", 'KEY = "window_days"\n'),
    ("window-reader", "es/config/policy.py", 'KEY = "window_days"\n'),
    ("window-reader", "es/ingest/x.py", 'raise RuntimeError("search_window() is null: no window_days")\n'),  # prose
    ("window-reader", "es/ingest/y.py", 'SQL = "SELECT now(), search_window()"\n'),  # a select list runs it once
    ("window-reader", "es/search/x.py",
     'SQL = "SELECT 1 FROM listable_documents WHERE published_at > now() - (SELECT search_window())"\n'),
    ("bounded-search", "es/search/x.py",
     'SQL = "SELECT document_id FROM search_text WHERE tsv @@ %(tq)s AND listable AND published_at >= %(lo)s"\n'),
    ("bounded-search", "es/search/y.py",
     'X = " AND EXISTS (SELECT 1 FROM search_docs s WHERE s.document_id = search_text.document_id)"\n'),  # fragment
    ("bounded-search", "es/api/x.py",
     'SQL = "SELECT d.document_id FROM search_docs s JOIN listable_documents d USING (document_id)"\n'),
    ("bounded-search", "es/worker/x.py", 'SQL = "SELECT tsv FROM search_text TABLESAMPLE SYSTEM (10)"\n'),  # no request
    ("mirror-writer", "es/ingest/x.py",
     'SQL = "INSERT INTO search_docs (published_at, document_id, outlet_id, ai_input) SELECT 1 '
     'ON CONFLICT (document_id) DO UPDATE SET space_id = NULL, code = NULL"\n'),
    ("mirror-writer", "es/ingest/y.py",
     'SQL = "UPDATE search_docs SET space_id = %s, code = %s WHERE document_id = %s"\n'),
    ("mirror-writer", "es/db/migrations/0001_init.sql", "UPDATE search_docs s SET listable = true;\n"),  # 0001's writer
    ("lexical-rank", "es/search/x.py", 'SQL = "SELECT ts_rank(t.tsv_head, %s::tsquery, 1) FROM search_text t"\n'),
    ("lexical-rank", "es/search/y.py", '# ts_rank_cd is never used (a comment)\n'),
    ("lexical-rank", "es/search/w.py",
     "SQL = \"SELECT ts_rank('{0.1,0.2,0.4,1.0}', tsv_head, q) FROM search_text\"\n"),
    # Forms the review's fixes must still accept.
    ("read-relations", "es/llm/prompt.py",
     'SQL = "SELECT title, body FROM llm_eligible_documents WHERE document_id = ANY (%s)"\n'),
    ("read-relations", "es/db/dedup.py", 'SQL = "SELECT simhash64 FROM documents d, outlets o WHERE o.x = d.x"\n'),
    ("read-relations", "es/shell/purge.py", 'SQL = "SELECT document_id FROM documents WHERE status = %s"\n'),
    ("read-relations", "es/api/p.py", 'raise LookupError("not found in documents or outlets")\n'),  # prose
    ("read-relations", "es/api/e.py",
     'SQL = "SELECT extract(epoch FROM published_at), d.title FROM listable_documents d"\n'),
    ("bounded-search", "es/monitors/y.py",
     'SQL = "INSERT INTO monitor_matches (monitor_id, document_id) SELECT %s, document_id FROM search_text '
     'WHERE tsv @@ %s AND listable AND published_at >= %s"\n'),
    ("bounded-search", "es/search/u.py",
     'SQL = "SELECT document_id FROM search_docs WHERE listable AND published_at >= %s '
     'UNION ALL SELECT document_id FROM search_text WHERE listable IS TRUE AND published_at > %s"\n'),
    ("bounded-search", "es/ingest/embed2.py", 'SQL = "SELECT document_id FROM search_docs WHERE space_id IS NULL"\n'),
    ("mirror-writer", "es/ingest/w.py",
     'SQL = "UPDATE search_docs SET space_id = (SELECT s FROM spaces WHERE active) WHERE document_id = %s"\n'),
    ("mirror-writer", "es/ops/r.py", 'T = "search_docs"\nSQL = f"UPDATE {T} SET space_id = %s"\n'),
    # REQ-F3-03: hours through window_days, Q-65's 24-hour CHECK, an interval column, a comment, and Python's own SQL
    # (the retention job's day-scale periods are code, not a migration).
    ("window-expiry", "es/db/migrations/0099_x.sql",
     "CREATE FUNCTION w() RETURNS interval LANGUAGE sql\n"
     "  RETURN (SELECT make_interval(hours => 24 * value::integer) FROM policy_config WHERE key = 'window_days');\n"
     "CREATE TABLE t (created_at timestamptz, expires_at timestamptz, every interval NOT NULL,\n"
     "  CHECK (expires_at - created_at <= interval '24 hours'), CHECK (every >= '00:30:00'::interval),\n"
     "  CHECK (every <= make_interval(mins => 30)));\n"
     "-- documents leave after interval '97 days', by the retention job\n"),
    ("window-expiry", "es/worker/x.py", 'SQL = "DELETE FROM jobs WHERE finished_at <= now() - interval \'7 days\'"\n'),
]  # fmt: skip


ALLOWED += [
    ("summary-validity", "es/db/summaries.py",
     'SQL = "SELECT s.text FROM summaries s JOIN llm_eligible_documents d USING (document_id)"\n'),
    ("summary-validity", "es/db/suppressions.py", 'SQL = "DELETE FROM summaries WHERE document_id = ANY (%s)"\n'),
    ("summary-validity", "es/api/x.py", 'raise LookupError("no row in summaries")\n'),  # prose
    ("summary-validity", "es/db/migrations/0099_x.sql", "CREATE INDEX s ON summaries (generated_at);\n"),
]  # fmt: skip


@pytest.mark.parametrize(("rule", "rel", "source"), ALLOWED, ids=[f"{r}:{p}" for r, p, _ in ALLOWED])
def test_an_allowed_form_passes(tmp_path: Path, rule: str, rel: str, source: str) -> None:
    assert _found(rule, _plant(tmp_path, rel, source)) == []


def test_the_lexical_leg_and_the_rebuild_are_what_the_rows_read() -> None:
    """The shipped statements are scanned (not skipped): the lexical leg is a request-side statement with the bound,
    and the rebuild's one unbounded query sits on the writer side."""
    from tests.lint.reads import ARTICLE_WRITERS, sql_texts

    lexical = REPO_ROOT / "es/search/lexical.py"
    texts = [t for _, t in sql_texts(REPO_ROOT, lexical)]
    assert any("FROM search_text" in t and "published_at >= %(lo)s" in t and "listable" in t for t in texts)
    assert "es/worker/lexeme_df.py".startswith(tuple(ARTICLE_WRITERS))
    assert not "es/search/lexical.py".startswith(tuple(ARTICLE_WRITERS))
