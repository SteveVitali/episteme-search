"""The offline BM25 baseline (spec Part 10 §10.9 "BM25 gap"; REQ-D3-15, served here and stamped by M1.9; M1.8b).

The gap check compares the product's ``lexical`` run with offline ``bm25s`` on S1, over GS-T. Both read the same
tokens: the baseline indexes each listable document's ``search_text.tsv`` at the evaluation watermark (title,
description and body as the english configuration stemmed them; a lexeme's frequency is its count of positions), and
a query is the lexemes of ``to_tsvector('english', q)``. So the comparison isolates the ranking function, not the
tokenizer. ``bm25s`` (the ``eval`` extra, Lucene BM25 with k1 1.5 and b 0.75) is imported when the baseline runs;
tests may pass another engine.
"""

from __future__ import annotations

import importlib
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import psycopg

__all__ = ["DEPTH", "Engine", "bm25s_engine", "query_tokens", "read_corpus", "run"]

DEPTH = 100  # recall@100 is the deepest metric of §10.9
type Engine = Callable[[list[list[str]], list[list[str]], int], list[list[int]]]

# Every listable document in the window (the evaluation window, §10.6), at the watermark: its url_key and lexemes.
_CORPUS = """
SELECT d.url_key, (u).lexeme, coalesce(cardinality((u).positions), 1)
  FROM search_text st JOIN listable_documents d USING (document_id), LATERAL unnest(st.tsv) AS u
 WHERE st.listable AND st.published_at > now() - (SELECT search_window()) AND d.ingest_seq <= %(watermark)s
 ORDER BY d.url_key, (u).lexeme
"""
_QUERY = "SELECT lexeme FROM unnest(to_tsvector('english', %s)) ORDER BY lexeme"


def read_corpus(conn: psycopg.Connection[Any], watermark: int) -> tuple[list[str], list[list[str]]]:
    """(url_keys, token lists): each document's lexemes, each repeated as often as it occurs."""
    tokens: dict[str, list[str]] = defaultdict(list)
    for url_key, lexeme, count in conn.execute(_CORPUS, {"watermark": watermark}).fetchall():
        tokens[url_key] += [lexeme] * int(count)
    keys = sorted(tokens)
    return keys, [tokens[key] for key in keys]


def query_tokens(conn: psycopg.Connection[Any], text: str) -> list[str]:
    return [str(row[0]) for row in conn.execute(_QUERY, [text]).fetchall()]


def bm25s_engine(corpus: list[list[str]], queries: list[list[str]], k: int) -> list[list[int]]:  # pragma: no cover
    """Lucene BM25 by ``bm25s`` (k1 1.5, b 0.75): each query's top ``k`` document indexes with a positive score."""
    bm25s = importlib.import_module("bm25s")
    retriever = bm25s.BM25()
    retriever.index(corpus, show_progress=False)
    found, scores = retriever.retrieve(queries, k=min(k, len(corpus)), show_progress=False)
    return [[int(i) for i, s in zip(row, srow, strict=True) if s > 0] for row, srow in zip(found, scores, strict=True)]


def run(
    conn: psycopg.Connection[Any],
    queries: Mapping[str, str],
    watermark: int,
    *,
    engine: Engine | None = None,
    depth: int = DEPTH,
) -> dict[str, list[str]]:
    """The baseline's ranked ``url_key`` lists by query id."""
    keys, corpus = read_corpus(conn, watermark)
    ids: Sequence[str] = sorted(queries)
    tokenized = [query_tokens(conn, queries[item_id]) for item_id in ids]
    if not keys:
        return {item_id: [] for item_id in ids}
    ranked = (engine or bm25s_engine)(corpus, tokenized, depth)
    return {item_id: [keys[i] for i in row[:depth]] for item_id, row in zip(ids, ranked, strict=True)}
