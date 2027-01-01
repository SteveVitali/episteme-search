"""Search variants on S1 through the product's own pipeline (spec Part 10 §10.9 "rho for binary rescoring", "Fusion
variants", "Recency grid", "Relaxation and head length", "Known-item"; Part 05 §5.3.5, §5.2.4, §5.6; §10.12
"Recordings"; REQ-C2-09, REQ-D3-14, REQ-D3-15, REQ-C2-14; M1.9 pass 4).

- :class:`CachingVoyage` stands between the pipeline and the evaluation Voyage client. A query is embedded once and its
  vector reused by every variant (Voyage's vectors vary call to call, ADR-029, so variants compared on different
  vectors would measure the vendor's noise); a rerank sends only the documents it has no score for, so variants whose
  windows overlap pay for each (query, document) once. Its file (outside git) keeps the vectors and scores by the keys
  ``eval-replay`` replays them by (:func:`embed_key`, :func:`rerank_key`), and it times every real call (Appendix G).
- :class:`Variant` is one configuration: the shipped settings with a patch, the dense leg (launch C or the exact scan),
  the fusion (RRF at a k, or the convex min-max combination of the legs' scores), and the lexical leg's head length
  and lexeme frequencies. RRF's k and the head length are code constants of the product (``es.search.fuse``,
  ``es.ingest.texts``), so those variants are evaluation-side: :class:`HeadLexicalRetriever` ranks by ``ts_rank`` of a
  ``tsv_head`` rebuilt from the stored text at another length, and the fusion is swapped for the call.
- :func:`run_variants` runs every query through every variant in turn at S1's watermark and returns each variant's
  ranked ``url_key`` lists, what it served and whether it reranked. A rerank that did not happen (its deadline passed)
  is tried again: the late answer has by then filled the cache. A search still not whole after the retries is never
  kept as the variant's list: ``searchruns.DegradedSearchError`` names it and stops the run, for the operator.

No article text is written here: vectors, scores and ``url_key`` lists only.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

import es.search.fuse as fuse_module
import es.search.pipeline as pipeline_module
from es.config.search import DenseSettings, LexicalSettings, RecencySettings, SearchSettings
from es.search.collapse import Candidate, Kept, representative
from es.search.fuse import RRF_SCALE, Fused
from es.search.lexical import (
    LIST_LENGTH,
    LexicalFilters,
    LexicalHit,
    LexicalLevel,
    LexicalResult,
    SqlLexicalRetriever,
    level_sql,
    relaxed_tsquery,
)
from es.search.query_embedding import Mode
from es.vendors.voyage import EmbedResult, RerankResult
from es_eval import writerside
from es_eval.searchruns import DegradedSearchError, whole

__all__ = [
    "CachingVoyage",
    "HeadLexicalRetriever",
    "Variant",
    "VariantRuns",
    "embed_key",
    "minmax_fuse",
    "rerank_key",
    "rrf_fuse",
    "run_variants",
    "search_whole",
]


def embed_key(model: str, dims: int, input_type: str, text: str) -> str:
    """The replay key of a vector, as the product's strict-replay fake reads it: sha256(model, dims, input, text)."""
    return hashlib.sha256("\x00".join((model, str(dims), input_type, text)).encode()).hexdigest()


def rerank_key(model: str, query: str, document: str) -> str:
    """The replay key of one rerank score: sha256(model, query, the document's rerank text)."""
    return hashlib.sha256("\x00".join((model, query, document)).encode()).hexdigest()


@dataclass
class CachingVoyage:
    """A Voyage client that answers from its cache and calls ``factory()``'s client only for what it lacks; new entries
    are appended to ``path`` (JSON lines outside git) after every real call, so an interrupted run loses nothing."""

    factory: Callable[[], Any]
    path: Path
    vectors: dict[str, tuple[float, ...]] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)
    calls: dict[str, int] = field(default_factory=lambda: {"embed": 0, "rerank": 0})
    tokens: dict[str, int] = field(default_factory=lambda: {"embed": 0, "rerank": 0})
    latency_ms: dict[str, list[float]] = field(default_factory=lambda: {"embed": [], "rerank": []})
    _client: Any = None

    def __post_init__(self) -> None:
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if row["kind"] == "embed":
                    self.vectors[row["key"]] = tuple(row["vector"])
                else:
                    self.scores[row["key"]] = float(row["score"])

    def _real(self) -> Any:
        if self._client is None:
            self._client = self.factory()
        return self._client

    def _append(self, rows: Sequence[Mapping[str, Any]]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))

    def _timed(self, kind: str, call: Callable[[], Any]) -> Any:
        started = time.perf_counter()
        result = call()
        self.latency_ms[kind].append((time.perf_counter() - started) * 1000)
        self.calls[kind] += 1
        self.tokens[kind] += int(result.total_tokens)
        return result

    def embed(
        self, texts: Sequence[str], *, model: str, input_type: str, output_dimension: int, output_dtype: str,
        timeout: float | None = None,
    ) -> EmbedResult:  # fmt: skip
        keys = [embed_key(model, output_dimension, input_type, t) for t in texts]
        missing = [(k, t) for k, t in zip(keys, texts, strict=True) if k not in self.vectors]
        tokens = 0
        if missing:
            result = self._timed("embed", lambda: self._real().embed(
                [t for _k, t in missing], model=model, input_type=input_type, output_dimension=output_dimension,
                output_dtype=output_dtype, timeout=None))  # fmt: skip
            tokens = result.total_tokens
            self.vectors.update({k: v for (k, _t), v in zip(missing, result.vectors, strict=True)})
            self._append([{"kind": "embed", "key": k, "vector": list(v)}
                          for (k, _t), v in zip(missing, result.vectors, strict=True)])  # fmt: skip
        return EmbedResult(tuple(self.vectors[k] for k in keys), tokens)

    def rerank(self, query: str, documents: Sequence[str], *, model: str, timeout: float | None = None) -> RerankResult:
        keys = [rerank_key(model, query, d) for d in documents]
        missing = list(dict.fromkeys((k, d) for k, d in zip(keys, documents, strict=True) if k not in self.scores))
        tokens = 0
        if missing:
            result = self._timed("rerank", lambda: self._real().rerank(query, [d for _k, d in missing], model=model,
                                                                        timeout=None))  # fmt: skip
            tokens = result.total_tokens
            self.scores.update({k: s for (k, _d), s in zip(missing, result.scores, strict=True)})
            self._append([{"kind": "rerank", "key": k, "score": s}
                          for (k, _d), s in zip(missing, result.scores, strict=True)])  # fmt: skip
        return RerankResult(tuple(self.scores[k] for k in keys), tokens)


# ---- fusion variants (Part 05 §5.6.1; §10.9 "Fusion variants") ------------------------------------------------------


def _fused(
    lexical: Sequence[Kept], dense: Sequence[Kept], canonicals: Mapping[UUID, Candidate], score: Callable[..., int]
) -> list[Fused]:
    held: dict[Any, list[tuple[str, Kept, int]]] = {}
    for name, kept_list in (("lexical", lexical), ("dense", dense)):
        for kept in kept_list:
            held.setdefault(kept.key, []).append((name, kept, score(name, kept)))
    fused = []
    for key, entries in held.items():
        canonical = canonicals.get(key.id) if key.grouped else None
        chosen = representative([(c, kept.member) for _, kept, c in entries], canonical)
        ranks = {name: kept.rank for name, kept, _ in entries}
        fused.append(Fused(key, sum(c for _, _, c in entries), chosen, ranks.get("lexical"), ranks.get("dense")))
    fused.sort(key=lambda x: (-x.f, x.representative.document_id))
    return fused


def rrf_fuse(k: int) -> Callable[..., list[Fused]]:
    """``es.search.fuse.fuse`` with RRF's k other than the product's 60 (the weights as configured)."""

    def fuse(lexical: Sequence[Kept], dense: Sequence[Kept], canonicals: Mapping[UUID, Candidate],
             weights: tuple[int, int] = (1, 1)) -> list[Fused]:  # fmt: skip
        w = {"lexical": weights[0], "dense": weights[1]}
        return _fused(lexical, dense, canonicals, lambda name, kept: w[name] * (RRF_SCALE // (k + kept.rank)))

    return fuse


def minmax_fuse(scores: Mapping[str, Mapping[UUID, float]]) -> Callable[..., list[Fused]]:
    """The convex combination of the legs' min-max normalized scores (lexical ``ts_rank``, dense cosine), weighted
    as the RRF weights are; a key absent from a list adds 0 for it. ``scores`` holds the current request's leg scores
    by document id (:class:`_ScoreCapture`)."""

    def fuse(lexical: Sequence[Kept], dense: Sequence[Kept], canonicals: Mapping[UUID, Candidate],
             weights: tuple[int, int] = (1, 1)) -> list[Fused]:  # fmt: skip
        share = {"lexical": weights[0] / sum(weights), "dense": weights[1] / sum(weights)}
        bounds = {}
        for name, kept_list in (("lexical", lexical), ("dense", dense)):
            values = [scores[name][kept.member.document_id] for kept in kept_list]
            bounds[name] = (min(values), max(values)) if values else (0.0, 0.0)

        def score(name: str, kept: Kept) -> int:
            low, high = bounds[name]
            value = scores[name][kept.member.document_id]
            norm = 1.0 if high == low else (value - low) / (high - low)
            return round(share[name] * norm * RRF_SCALE)

        return _fused(lexical, dense, canonicals, score)

    return fuse


# ---- lexical variants (§5.2.1's head, §5.2.4's relaxation) ---------------------------------------------------------

# ``tsv_head`` rebuilt at another head length from the stored text, as ``es.ingest.texts.TSVECTOR_SQL`` builds it:
# headline (A), publisher description (B), the first ``n`` whitespace-delimited body words (D).


class HeadLexicalRetriever(SqlLexicalRetriever):
    """The launch lexical leg with the ranking head at ``head_words`` words (``None``: the stored ``tsv_head``) and,
    when ``ndoc`` is given, relaxation's rarest lexemes read from it instead of ``lexeme_df`` (S1 carries no daily
    ``lexeme_df`` build; §5.2.5)."""

    def __init__(self, settings: LexicalSettings, *, head_words: int | None = None,
                 ndoc: Mapping[str, int] | None = None) -> None:  # fmt: skip
        super().__init__(settings)
        self.head_words = head_words
        self.ndoc = ndoc

    async def retrieve(self, conn: Any, q: str, filters: LexicalFilters) -> LexicalResult:
        if self.ndoc is None:
            return await super().retrieve(conn, q, filters)
        parsed = await self.parse(conn, q)
        if parsed.empty or not parsed.usable or filters.matches_nothing:
            return LexicalResult(parsed)
        hits, level1 = await self._level(conn, 1, parsed.text, filters, ())
        levels = [level1]
        if len(hits) < self.settings.relax_min_hits and len(parsed.free) >= 3:
            ndoc = {word: self.ndoc.get(word, 0) for word in parsed.free}
            relaxed = relaxed_tsquery(parsed, ndoc, self.settings)
            if relaxed is not None:
                more, level2 = await self._level(conn, 2, relaxed, filters, [h.document_id for h in hits])
                added = more[: LIST_LENGTH - len(hits)]
                hits += added
                levels.append(LexicalLevel(2, level2.matched, len(added)))
        return LexicalResult(parsed, tuple(hits), tuple(levels))

    async def _level(
        self, conn: Any, level: int, tq: str, filters: LexicalFilters, level1: Sequence[UUID]
    ) -> tuple[list[LexicalHit], LexicalLevel]:
        if self.head_words is None:
            return await super()._level(conn, level, tq, filters, level1)
        statement = writerside.head_join(level_sql(filters, exclude_level1=level == 2))
        if "ts_rank(t.tsv_head, %(tq)s::tsquery, 1)" not in statement:
            raise ValueError("the lexical level's rank expression changed: the head variants cannot swap it")
        statement = statement.replace(
            "ts_rank(t.tsv_head, %(tq)s::tsquery, 1)",
            f"ts_rank({writerside.HEAD_TSV.format(n=int(self.head_words))}, %(tq)s::tsquery, 1)",
        )
        params = {"tq": tq, "lo": filters.lo, "hi": filters.published_before, "src": list(filters.sources or ()),
                  "ex": list(filters.exclude_sources), "level1": list(level1)}  # fmt: skip
        async with conn.cursor(row_factory=dict_row) as cur:
            rows = await (await cur.execute(statement, params)).fetchall()
        hits = [LexicalHit(r["document_id"], r["syndication_group_id"], r["is_group_canonical"], r["published_at"],
                           r["r"], level) for r in rows]  # fmt: skip
        matched = int(rows[0]["matched"]) if rows else 0
        return hits, LexicalLevel(level, matched, len(hits))


# ---- the variants ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variant:
    """One configuration of the pipeline: the shipped settings with ``rerank`` (None: shipped), ``recency`` (None:
    shipped; ``"neutral"``: floor 1; else (floor, half-life hours)), the fusion weights, ``relax`` (min hits,
    fraction) and the dense leg's C; plus the evaluation-side swaps: ``exact`` dense scan, ``rrf_k``, ``minmax``
    fusion, ``head_words`` and ``ndoc`` (relaxation's frequencies built)."""

    mode: Mode = "hybrid"
    rerank: bool | None = None
    recency: tuple[float, float] | str | None = None
    weights: tuple[int, int] | None = None
    relax: tuple[int, str] | None = None
    candidates: int | None = None
    exact: bool = False
    collapse: bool = True
    rrf_k: int | None = None
    minmax: bool = False
    head_words: int | None = None
    ndoc: bool = False

    def settings(self, shipped: SearchSettings) -> SearchSettings:
        from fractions import Fraction  # noqa: PLC0415

        s = shipped
        if self.rerank is not None:
            s = replace(s, rerank=replace(s.rerank, rerank_enabled=self.rerank))
        if self.recency == "neutral":
            s = replace(s, recency=replace(s.recency, recency_floor=1.0))
        elif isinstance(self.recency, tuple):
            s = replace(s, recency=RecencySettings(self.recency[0], self.recency[1]))
        if self.weights is not None:
            s = replace(s, fusion=replace(s.fusion, rrf_weights=self.weights))
        if self.relax is not None:
            s = replace(s, lexical=LexicalSettings(self.relax[0], Fraction(self.relax[1])))
        if self.candidates is not None:
            s = replace(s, dense=DenseSettings(self.candidates))
        return s


@dataclass
class _ScoreCapture:
    """The current request's leg scores by document id, for the min-max fusion."""

    scores: dict[str, dict[UUID, float]] = field(default_factory=lambda: {"lexical": {}, "dense": {}})


class _Capturing:
    def __init__(self, inner: Any, capture: _ScoreCapture, leg: str) -> None:
        self.inner, self.capture, self.leg = inner, capture, leg

    async def retrieve(self, *args: Any, **kwargs: Any) -> Any:
        result = await self.inner.retrieve(*args, **kwargs)
        self.capture.scores[self.leg] = {h.document_id: float(h.rank if self.leg == "lexical" else h.cosine)
                                         for h in result.hits}  # fmt: skip
        return result


@contextlib.contextmanager
def _fusion(fuse: Callable[..., list[Fused]] | None) -> Iterator[None]:
    """The pipeline's ``fuse`` swapped for one search (runs are sequential, so no other search sees it)."""
    if fuse is None:
        yield
        return
    original = pipeline_module.fuse  # type: ignore[attr-defined]
    pipeline_module.fuse = fuse  # type: ignore[attr-defined]
    try:
        yield
    finally:
        pipeline_module.fuse = original  # type: ignore[attr-defined]


assert fuse_module.RRF_K == 60  # noqa: S101 -- the product's k, which rrf_fuse varies


@dataclass
class VariantRuns:
    ranked: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # variant -> query id -> url_keys
    served: dict[str, dict[str, int]] = field(default_factory=dict)
    reranked: dict[str, int] = field(default_factory=dict)
    retried: dict[str, int] = field(default_factory=dict)
    watermarks: set[int] = field(default_factory=set)
    seconds: dict[str, float] = field(default_factory=dict)


_URL_KEYS = "SELECT document_id, url_key FROM listable_documents WHERE document_id = ANY (%s::uuid[])"
RERANK_RETRIES = 3
RETRY_SLEEP_S = 2.0


async def _run(  # noqa: PLR0917 -- one call site
    dsn_api: str,
    queries: Sequence[tuple[str, str]],
    variants: Mapping[str, Variant],
    shipped: SearchSettings,
    client: CachingVoyage,
    ndoc: Mapping[str, int] | None,
    gate: Any,
) -> VariantRuns:
    from es.search.budget import SpendLedger  # noqa: PLC0415
    from es.search.pipeline import PoolConnections, SearchPipeline, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder, QueryEmbeddingCache  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415
    from es_eval.searchruns import ExactDenseRetriever  # noqa: PLC0415

    out = VariantRuns({n: {} for n in variants}, {n: {} for n in variants}, dict.fromkeys(variants, 0),
                      dict.fromkeys(variants, 0), set(), dict.fromkeys(variants, 0.0))  # fmt: skip
    cache = QueryEmbeddingCache(max_entries=100_000, ttl_s=7 * 86_400.0)
    capture = _ScoreCapture()
    async with AsyncConnectionPool(dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True}, open=False) as pool:
        await pool.wait()
        connections = PoolConnections(pool)
        built = {}
        for name, v in variants.items():
            settings = v.settings(shipped)
            lexical: Any = HeadLexicalRetriever(settings.lexical, head_words=v.head_words,
                                                ndoc=ndoc if v.ndoc else None)  # fmt: skip
            from es.search.dense import SqlDenseRetriever  # noqa: PLC0415

            dense: Any = ExactDenseRetriever() if v.exact else SqlDenseRetriever(settings.dense)
            if v.minmax:
                lexical, dense = _Capturing(lexical, capture, "lexical"), _Capturing(dense, capture, "dense")
            reranker = Reranker(lambda: client, gate=gate, settings=settings.rerank)
            embedder = QueryEmbedder(lambda: client, gate=gate, cache=cache)
            fuse = minmax_fuse(capture.scores) if v.minmax else rrf_fuse(v.rrf_k) if v.rrf_k is not None else None
            built[name] = (SearchPipeline(connections, embedder, reranker, settings=settings, lexical=lexical,
                                          dense=dense), fuse, settings.rerank.rerank_enabled)  # fmt: skip
        ledger = SpendLedger()
        for query_id, text in queries:
            for name, v in variants.items():
                pipe, fuse, rerank_on = built[name]
                started = time.perf_counter()

                async def search(pipe: Any = pipe, fuse: Any = fuse, text: str = text, v: Variant = v) -> Any:
                    with _fusion(fuse):
                        found = await pipe.search(SearchRequest(text, mode=v.mode, collapse=v.collapse))
                    await ledger.record(pool.connection, list(found.calls))  # paid, so metered, kept or not
                    return found

                result = await search_whole(search, query_id=query_id, variant=name, mode=v.mode, rerank=rerank_on,
                                            retried=partial(_count, out.retried, name))  # fmt: skip
                out.seconds[name] += time.perf_counter() - started
                out.watermarks.add(result.watermark)
                out.served[name][result.served] = out.served[name].get(result.served, 0) + 1
                out.reranked[name] += bool(result.reranked)
                out.ranked[name][query_id] = [str(i) for i in result.ids]
        ids = sorted({i for lists in out.ranked.values() for ranked in lists.values() for i in ranked})
        rows: list[Any] = []
        async with pool.connection() as conn:
            for start in range(0, len(ids), 1_000):
                rows += await (await conn.execute(_URL_KEYS, [ids[start : start + 1_000]])).fetchall()
    keys = {str(r[0]): str(r[1]) for r in rows}
    out.ranked = {n: {q: [keys[i] for i in ranked] for q, ranked in lists.items()} for n, lists in out.ranked.items()}
    return out


def _count(counter: dict[str, int], name: str) -> None:
    counter[name] += 1


async def search_whole(
    search: Callable[[], Awaitable[Any]], *, query_id: str, variant: str, mode: str, rerank: bool,
    retried: Callable[[], None],
) -> Any:  # fmt: skip
    """One query's search for a variant, tried again up to :data:`RERANK_RETRIES` times while it is not whole (a missed
    embedding or rerank deadline: the late answer fills the cache meanwhile); still degraded after that,
    ``DegradedSearchError``: its list would be scored as the variant's (OPEN FINDINGS 2027-01-01T10:03:49Z)."""
    for attempt in range(RERANK_RETRIES + 1):
        result = await search()
        if whole(result.served, result.reranked, mode=mode, rerank=rerank):
            return result
        if attempt == RERANK_RETRIES:
            raise DegradedSearchError(query_id, variant, result.served, result.reranked, mode=mode, rerank=rerank)
        retried()
        await asyncio.sleep(RETRY_SLEEP_S)
    raise AssertionError("unreachable")  # pragma: no cover


def run_variants(
    dsn_api: str,
    queries: Sequence[tuple[str, str]],
    variants: Mapping[str, Variant],
    shipped: SearchSettings,
    client: CachingVoyage,
    *,
    gate: Any,
    ndoc: Mapping[str, int] | None = None,
) -> VariantRuns:
    """Every (query id, text) through every variant, in turn, at the database's watermark."""
    return asyncio.run(_run(dsn_api, queries, variants, shipped, client, ndoc, gate))


def as_float16(vector: Sequence[float]) -> list[float]:
    """A vector as the recordings keep it (float16, §10.12), returned as plain floats for JSON."""
    return [float(x) for x in np.asarray(vector, dtype=np.float16)]


def read_ndoc(conn: psycopg.Connection[Any]) -> dict[str, int]:
    """Each lexeme's document frequency over every listable row of ``search_text`` (a full ``ts_stat`` pass: what the
    daily job's 10% sample estimates, §5.2.5)."""
    rows = conn.execute(writerside.NDOC).fetchall()
    return {str(word): int(ndoc) for word, ndoc in rows}
