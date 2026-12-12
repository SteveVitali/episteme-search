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
- :data:`EMBEDDED`: a document's embedding input fields beside its stored vector and the tokens Voyage reported, as
  the embed stage reads them (``es.ingest.embed``'s step 1), for the CI recordings (§10.12; ``es_eval.recordings``).
- :data:`CANONICAL`, :data:`OUTSIDE` and :data:`LEFT`: the CI slice's group canonicals, and the clone's documents
  outside the slice that the product's one deleter (``purge_documents``) removes, then what is left (M1.9, ADR-037).
- :data:`TEASERS`: ``eval-replay``'s teaser-only invariant (§10.12 "Invariants"; M1.10, ADR-039): teaser-only
  documents, and those with a body lexeme (weight D) in either lexical vector or a stored body, which ingest must
  never write (Part 04, Q-33). It reads every row of the search tables and ``document_texts``, as the writer side does.
"""

from __future__ import annotations

__all__ = ["CANONICAL", "EMBEDDED", "FIRST_DOCS", "HEAD_TSV", "LEFT", "NDOC", "OUTSIDE", "TEASERS", "head_join"]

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

EMBEDDED = """
SELECT d.url_key, d.title, d.publisher_description, d.content_class::text, t.body, e.emb::text, e.input_tokens
  FROM documents d JOIN doc_embeddings e USING (document_id) LEFT JOIN document_texts t USING (document_id)
 WHERE d.url_key = ANY (%s) ORDER BY d.url_key
"""

CANONICAL = """
SELECT d.url_key, c.url_key FROM documents d JOIN documents c
    ON c.syndication_group_id = d.syndication_group_id AND c.is_group_canonical
 WHERE d.url_key = ANY (%s) AND c.document_id <> d.document_id AND c.status = 'live'
"""
OUTSIDE = "SELECT document_id FROM documents WHERE NOT (url_key = ANY (%s))"
LEFT = "SELECT count(*), count(*) FILTER (WHERE status = 'live') FROM documents"

TEASERS = """
SELECT count(*) FILTER (WHERE s.teaser_only),
       count(*) FILTER (WHERE s.teaser_only AND (ts_filter(t.tsv, '{d}') <> ''::tsvector
                                                 OR ts_filter(t.tsv_head, '{d}') <> ''::tsvector)),
       count(*) FILTER (WHERE s.teaser_only AND EXISTS (SELECT 1 FROM document_texts x
                                                        WHERE x.document_id = s.document_id))
  FROM search_docs s JOIN search_text t USING (document_id)
"""
