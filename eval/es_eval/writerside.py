"""The evaluation's three writer-side reads (spec Part 03 §3.5.4's last row; Part 10 §10.9, Appendix G "M1.9"; M1.9,
ADR-036). They rebuild what ingest and the maintenance jobs compute, so they read ``documents``, ``document_texts``
and all of ``search_text`` as the writer side does. The read lints name this module beside the writer side
(``tests/lint/reads.py``); nothing on a request path imports it.

- :data:`HEAD_TSV` and :func:`head_join`: ``tsv_head`` rebuilt at another head length (the title A, the publisher's
  description B, the body's first ``n`` words D; §5.2.3), for §10.9's head-length variants.
- :data:`FIRST_DOCS`: the first documents by ingest order with the tokens Voyage reported for their embedding input
  (Appendix G "M1.9": tokens a word from the first 10,000 documents; §5.13 item 3).
- :data:`NDOC`: each lexeme's document frequency over every listable row, a full ``ts_stat`` pass (what the daily
  ``lexeme_df`` job's sample estimates, §5.2.5).
"""

from __future__ import annotations

__all__ = ["FIRST_DOCS", "HEAD_TSV", "NDOC", "head_join"]

HEAD_TSV = (
    "setweight(to_tsvector('english', coalesce(d.title, '')), 'A') || "
    "setweight(to_tsvector('english', coalesce(d.publisher_description, '')), 'B') || "
    "setweight(to_tsvector('english', array_to_string((regexp_split_to_array(btrim(coalesce(x.body, '')), "
    "'\\s+'))[1:{n}], ' ')), 'D')"
)

_LEVEL_JOIN = "FROM k JOIN search_text t USING (document_id)"
_HEAD_JOIN = (
    "FROM k JOIN search_text t USING (document_id) JOIN documents d USING (document_id) "
    "LEFT JOIN document_texts x USING (document_id)"
)


def head_join(statement: str) -> str:
    """A lexical level's statement (``es.search.lexical.level_sql``, which carries ``listable`` and the window bound)
    with the documents and their text joined, so :data:`HEAD_TSV` can read them."""
    if _LEVEL_JOIN not in statement:
        raise ValueError("the lexical level's statement changed: its search_text join is not where it was")
    return statement.replace(_LEVEL_JOIN, _HEAD_JOIN)


FIRST_DOCS = """
SELECT d.title, d.publisher_description, t.body, t.body IS NULL, e.input_tokens
  FROM documents d JOIN doc_embeddings e USING (document_id) LEFT JOIN document_texts t USING (document_id)
 WHERE e.input_tokens IS NOT NULL ORDER BY d.ingest_seq, d.document_id LIMIT %s
"""

NDOC = "SELECT word, ndoc FROM ts_stat('SELECT tsv FROM search_text WHERE listable')"
