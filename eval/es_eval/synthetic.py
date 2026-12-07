"""The seeded synthetic corpus of the early measurement (spec Part 05 §5.12.2 "Data"; REQ-C2-29; Q-78; S-324).

One seed gives one corpus, byte for byte, and one ``corpus_hash`` (the hash of its 10,000-document chunks, in order), at
any size and with any number of worker processes. Nothing here is article text: every word is a pseudo-word of the
synthetic vocabulary below (consonant-vowel syllables over ``bdfgklmnprtvz`` and ``aou``), which the english text
search configuration keeps as itself (no stop word, no stemmed suffix), or one of 46 english function words, which it
drops (``tests/db/test_synthetic_load.py`` checks both lists whole).

- **Size**: the design point of Part 10 §10.2, 1.06 M documents, all inside the 90-day default window.
- **Lengths** (07_C2 F11, in whitespace words, 42% of them function words): body words log-normal with median 538
  and mean 752 (p90 about 1,540); headline 12.6 words on average; a description of about 25 words on 94.9% of
  documents.
- **Vocabulary**: Zipf-Mandelbrot over 100,000 words. The query words of each class are drawn log-uniformly in a band
  of expected document frequency (``QUERY_BANDS``), tuned so that one-, two- and three-keyword AND queries reach about
  07_C2 F5's matches ranked (``F5_TARGETS``); the benchmark prints the achieved counts.
- **Vectors** (07_C2 F8): 1,024 dimensions, 5,000 Zipf stories a million documents, each alive for one to seven days;
  a document is normalise(mean + story centre + noise) with Matryoshka-like decaying per-dimension variance, so the
  expected cosine is 0.75 within a story and 0.30 across; a query is its story's centre plus noise.

``load`` writes the corpus into a migrated database the way the publishing code stores a document (``live``, an
``ingest_seq``, its text rows and vectors), and ``sync_search_rows`` alone lists the search rows (REQ-C2-11).
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import struct
import uuid
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from time import perf_counter
from typing import Any

import numpy as np
import psycopg

from es.ids import outlet_id
from es.vendors.voyage import DIMENSION
from es.worker.lexeme_df import rebuild

__all__ = [
    "CHUNK",
    "DESIGN_POINT",
    "F5_TARGETS",
    "FUNCTION_WORDS",
    "QUERY_BANDS",
    "Corpus",
    "Query",
    "SynthDoc",
    "corpus_hash",
    "load",
    "vocabulary",
]

DESIGN_POINT = 1_060_000  # Part 10 §10.2: 11,800 documents a day at the 90-day default window
CHUNK = 10_000  # the unit of generation, hashing and parallel loading
SPAN_S = int(89.5 * 86_400)  # every document is published inside the 90-day window for the whole run
MIN_AGE_S = 3_600

BODY_MEDIAN, BODY_SIGMA = 538, 0.818  # 07_C2 F11: p50 538, mean 752 = 538 · exp(σ²/2)
BODY_MIN, BODY_MAX = 50, 12_000
TITLE_WORDS = (6, 6.6)  # 6 + Poisson(6.6): mean 12.6 (F11)
DESCRIPTION_WORDS = (10, 15.0)  # mean 25.0 (F11)
DESCRIPTION_SHARE = 0.949

VOCABULARY, ZIPF_S, ZIPF_Q = 100_000, 1.0, 2.7
CONSONANTS, VOWELS = "bdfgklmnprtvz", "aou"
VOCABULARY_SEED = 11  # fixes which pseudo-word takes which rank
# Function words (english stop words, which to_tsvector drops), in frequency order, at about their share of news text,
# so a body of F11's word count holds a realistic number of lexemes and ``tsv_head`` stays inline (§10.2's 1,111 B).
FUNCTION_WORDS = (
    "the",
    "of",
    "to",
    "and",
    "a",
    "in",
    "that",
    "is",
    "for",
    "on",
    "was",
    "with",
    "he",
    "it",
    "as",
    "at",
    "by",
    "from",
    "his",
    "an",
    "be",
    "has",
    "have",
    "are",
    "were",
    "but",
    "not",
    "they",
    "which",
    "this",
    "had",
    "will",
    "their",
    "or",
    "its",
    "who",
    "been",
    "into",
    "after",
    "she",
    "her",
    "more",
    "about",
    "when",
    "than",
    "there",
)
FUNCTION_SHARE = 0.42

STORIES_PER_MILLION, STORY_DAYS = 5_000, (1, 7)
OUTLETS = 150  # 07_C2 F5: 150 Zipf-distributed outlets
MEAN_SHARE, STORY_SHARE, NOISE_SHARE = 0.30, 0.45, 0.25  # cosine 0.75 within a story, 0.30 across (F8)
DECAY = 128  # the variance of dimension d is proportional to 1 / (1 + d / DECAY)

# Expected share of documents holding a query word, per class (one-, two-, three-keyword), and F5's matches ranked
# (p50, p95; capped at 5,001) that the bands aim at. F5 has no one-keyword class: its broad queries were all capped.
QUERY_BANDS: dict[int, tuple[float, float]] = {1: (0.01, 0.08), 2: (0.016, 0.13), 3: (0.014, 0.20)}
F5_TARGETS: dict[int, tuple[int, int]] = {1: (5_001, 5_001), 2: (3_007, 5_001), 3: (629, 5_001)}


def vocabulary(size: int = VOCABULARY) -> list[str]:
    """The pseudo-words in rank order: every two-syllable word first, then three, then four (shorter words are the
    frequent ones), each length shuffled by a fixed seed."""
    syllables = [c + v for c in CONSONANTS for v in VOWELS]
    rng = np.random.default_rng(VOCABULARY_SEED)
    words: list[str] = []
    for n in (2, 3, 4):
        count = len(syllables) ** n
        take = min(count, size - len(words))
        picks = rng.choice(count, size=take, replace=False) if take < count else rng.permutation(count)
        for pick in picks.tolist():
            word, rest = "", pick
            for _ in range(n):
                rest, s = divmod(rest, len(syllables))
                word += syllables[s]
            words.append(word)
        if len(words) == size:
            break
    return words


def _zipf(n: int, s: float, q: float) -> np.ndarray:
    weights = 1.0 / np.power(np.arange(n, dtype=np.float64) + 1.0 + q, s)
    return weights / weights.sum()


@dataclass(frozen=True, slots=True)
class SynthDoc:
    n: int
    document_id: uuid.UUID
    age_s: int  # seconds before the load's anchor instant
    outlet: int
    story: int
    title: str
    description: str | None
    body: str

    def line(self) -> bytes:
        """The staging row (COPY text format: the words need no escaping) and the hashed form."""
        description = r"\N" if self.description is None else self.description
        words = len(self.body.split(" "))
        return f"{self.n}\t{self.document_id}\t{self.age_s}\t{self.outlet}\t{words}\t{self.title}\t{description}\t{self.body}\n".encode()  # noqa: E501


@dataclass(frozen=True, slots=True)
class Query:
    """One benchmark query: its words (one to three) and the dense vector of its story (unit length)."""

    words: tuple[str, ...]
    story: int
    vector: np.ndarray = field(compare=False, repr=False)

    @property
    def text(self) -> str:
        return " ".join(self.words)


@dataclass(frozen=True)
class Corpus:
    """The corpus of ``documents`` documents for ``seed``."""

    documents: int = DESIGN_POINT
    seed: int = 1

    @property
    def chunks(self) -> int:
        return math.ceil(self.documents / CHUNK)

    @property
    def stories(self) -> int:
        return max(20, round(self.documents * STORIES_PER_MILLION / 1_000_000))

    @cached_property
    def words(self) -> np.ndarray:
        return np.array(vocabulary(), dtype=object)

    @cached_property
    def word_cdf(self) -> np.ndarray:
        return np.cumsum(_zipf(VOCABULARY, ZIPF_S, ZIPF_Q))

    @cached_property
    def function_words(self) -> tuple[np.ndarray, np.ndarray]:
        return np.array(FUNCTION_WORDS, dtype=object), np.cumsum(_zipf(len(FUNCTION_WORDS), 1.0, 1.0))

    @cached_property
    def scale(self) -> np.ndarray:
        """Per-dimension standard deviations, normalised so that the variances sum to 1."""
        var = 1.0 / (1.0 + np.arange(DIMENSION) / DECAY)
        return np.sqrt(var / var.sum())

    @cached_property
    def _story_table(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Story popularity CDF, start ages, durations (seconds) and centres (float32), from the seed alone."""
        rng = np.random.default_rng([self.seed, 1])
        cdf = np.cumsum(_zipf(self.stories, 1.0, 0.0))
        duration = rng.uniform(STORY_DAYS[0], STORY_DAYS[1], self.stories) * 86_400
        start = MIN_AGE_S + duration + rng.random(self.stories) * (SPAN_S - MIN_AGE_S - duration)
        centres = rng.standard_normal((self.stories, DIMENSION)) * self.scale * math.sqrt(STORY_SHARE)
        return cdf, start, duration, centres.astype(np.float32)

    @cached_property
    def mean(self) -> np.ndarray:
        rng = np.random.default_rng([self.seed, 2])
        direction = rng.standard_normal(DIMENSION) * self.scale
        mean: np.ndarray = (direction / np.linalg.norm(direction) * math.sqrt(MEAN_SHARE)).astype(np.float32)
        return mean

    def _vectors(self, rng: np.random.Generator, stories: np.ndarray) -> np.ndarray:
        centres = self._story_table[3]
        noise = rng.standard_normal((len(stories), DIMENSION)) * self.scale * math.sqrt(NOISE_SHARE)
        v: np.ndarray = self.mean + centres[stories] + noise
        unit: np.ndarray = v / np.linalg.norm(v, axis=1, keepdims=True)
        return unit

    def document_id(self, n: int) -> uuid.UUID:
        digest = bytearray(hashlib.blake2b(f"{self.seed}:{n}".encode(), digest_size=16).digest())
        digest[6] = (digest[6] & 0x0F) | 0x40  # a version-4 layout: ids carry no time
        digest[8] = (digest[8] & 0x3F) | 0x80
        return uuid.UUID(bytes=bytes(digest))

    def chunk(self, c: int) -> tuple[list[SynthDoc], np.ndarray]:
        """Documents ``c·CHUNK`` up to the next chunk, and their vectors (float16, unit length before rounding)."""
        first, last = c * CHUNK, min(self.documents, (c + 1) * CHUNK)
        m = last - first
        rng = np.random.default_rng([self.seed, 100 + c])
        body = np.clip(np.rint(BODY_MEDIAN * np.exp(rng.standard_normal(m) * BODY_SIGMA)), BODY_MIN, BODY_MAX)
        title = TITLE_WORDS[0] + rng.poisson(TITLE_WORDS[1], m)
        has_description = rng.random(m) < DESCRIPTION_SHARE
        description = np.where(has_description, DESCRIPTION_WORDS[0] + rng.poisson(DESCRIPTION_WORDS[1], m), 0)
        lengths = (title + description + body).astype(np.int64)
        total = int(lengths.sum())
        tokens = self.words[np.searchsorted(self.word_cdf, rng.random(total), side="right")]
        function, function_cdf = self.function_words
        is_function = rng.random(total) < FUNCTION_SHARE
        picks = np.searchsorted(function_cdf, rng.random(int(is_function.sum())), side="right")
        tokens[is_function] = function[np.minimum(picks, len(FUNCTION_WORDS) - 1)]
        cdf, start, duration, _ = self._story_table
        stories = np.minimum(np.searchsorted(cdf, rng.random(m), side="right"), self.stories - 1)
        ages = np.rint(start[stories] - rng.random(m) * duration[stories]).astype(np.int64)
        outlets = np.searchsorted(np.cumsum(_zipf(OUTLETS, 1.0, 0.0)), rng.random(m), side="right")
        vectors = self._vectors(rng, stories).astype(np.float16)
        docs: list[SynthDoc] = []
        at = 0
        for i in range(m):
            t, d, b = int(title[i]), int(description[i]), int(body[i])
            words = tokens[at : at + t + d + b].tolist()
            at += t + d + b
            docs.append(
                SynthDoc(
                    first + i,
                    self.document_id(first + i),
                    int(ages[i]),
                    int(min(outlets[i], OUTLETS - 1)),
                    int(stories[i]),
                    " ".join(words[:t]),
                    " ".join(words[t : t + d]) if d else None,
                    " ".join(words[t + d :]),
                )
            )
        return docs, vectors

    def chunk_digest(self, docs: Sequence[SynthDoc], vectors: np.ndarray) -> bytes:
        h = hashlib.sha256()
        for doc in docs:
            h.update(doc.line())
        h.update(vectors.astype("<f2").tobytes())
        return h.digest()

    # ---- queries ------------------------------------------------------------------------------------------------

    @cached_property
    def word_share(self) -> np.ndarray:
        """The expected share of documents holding each word, over a sample of document lengths."""
        rng = np.random.default_rng([self.seed, 3])
        lengths = np.clip(np.rint(BODY_MEDIAN * np.exp(rng.standard_normal(2_000) * BODY_SIGMA)), BODY_MIN, BODY_MAX)
        lengths += TITLE_WORDS[0] + TITLE_WORDS[1] + DESCRIPTION_SHARE * (DESCRIPTION_WORDS[0] + DESCRIPTION_WORDS[1])
        lengths *= 1 - FUNCTION_SHARE  # content words only
        p = _zipf(VOCABULARY, ZIPF_S, ZIPF_Q)
        return np.asarray(1.0 - np.mean(np.exp(np.outer(lengths, np.log1p(-p))), axis=0))

    def queries(self, keywords: int, count: int, *, stream: int = 0) -> list[Query]:
        """``count`` queries of ``keywords`` distinct words drawn log-uniformly in the class's band, each with a story
        (popularity-weighted) and that story's query vector. ``stream`` separates independent query sets."""
        low, high = QUERY_BANDS[keywords]
        rng = np.random.default_rng([self.seed, 10 + keywords, stream])
        descending = -self.word_share  # word_share falls with rank, so its negation rises
        cdf = self._story_table[0]
        stories = np.minimum(np.searchsorted(cdf, rng.random(count), side="right"), self.stories - 1)
        vectors = self._vectors(rng, stories).astype(np.float16)
        out: list[Query] = []
        for i in range(count):
            chosen: list[str] = []
            while len(chosen) < keywords:
                target = math.exp(rng.uniform(math.log(low), math.log(high)))
                rank = min(int(np.searchsorted(descending, -target)), VOCABULARY - 1)
                word = str(self.words[rank])
                if word not in chosen:
                    chosen.append(word)
            out.append(Query(tuple(chosen), int(stories[i]), vectors[i]))
        return out


def corpus_hash(corpus: Corpus) -> str:
    """The corpus's identity: SHA-256 over the chunk digests in order (what ``load`` records too)."""
    h = hashlib.sha256()
    for c in range(corpus.chunks):
        h.update(corpus.chunk_digest(*corpus.chunk(c)))
    return h.hexdigest()


# ---- loading --------------------------------------------------------------------------------------------------

type Conn = psycopg.Connection[Any]

_STAGE = """
CREATE UNLOGGED TABLE synth_docs (n integer NOT NULL, document_id uuid NOT NULL, age_s integer NOT NULL,
  outlet smallint NOT NULL, words integer NOT NULL, title text NOT NULL, description text, body text NOT NULL);
CREATE UNLOGGED TABLE synth_vec (n integer NOT NULL, emb halfvec(1024) NOT NULL);
CREATE UNLOGGED TABLE synth_outlets (outlet smallint NOT NULL, outlet_id uuid NOT NULL, domain text NOT NULL);
"""
_PUBLISHED = "%(anchor)s::timestamptz - make_interval(secs => s.age_s)"
_DOCUMENTS = f"""
INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at, indexed_at,
                       ingest_seq, simhash64, word_count, status, content_class, ai_input, ai_input_basis,
                       published_at_basis, adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256,
                       url_key_hash, url_key, url, title, publisher_description)
SELECT s.document_id, o.outlet_id, %(registry)s, {_PUBLISHED}, {_PUBLISHED}, {_PUBLISHED}, %(anchor)s, s.n + 1,
       hashtextextended(s.document_id::text, 0), s.words, 'live', 'fulltext', 'allow', 'default', 'metadata', 1,
       %(v0)s, %(v1)s, %(v2)s, sha256(convert_to(s.body, 'UTF8')),
       substring(sha256(convert_to(o.domain || '/' || s.n, 'UTF8')) FROM 1 FOR 16), o.domain || '/' || s.n,
       'https://' || o.domain || '/' || s.n, s.title, s.description
FROM synth_docs s JOIN synth_outlets o USING (outlet)
"""  # noqa: S608 -- constant fragments only
_TEXTS = "INSERT INTO document_texts (document_id, body) SELECT document_id, body FROM synth_docs"
_EMBEDDINGS = """
INSERT INTO doc_embeddings (document_id, input_tokens, space_id, source_sha256, source_simhash64, emb)
SELECT s.document_id, least(512, ceil(s.words * 1.3))::integer, %(space)s, sha256(convert_to(s.body, 'UTF8')),
       hashtextextended(s.document_id::text, 0), v.emb
FROM synth_docs s JOIN synth_vec v USING (n)
"""
_SEARCH_DOCS = f"""
INSERT INTO search_docs (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input,
                         teaser_only, space_id, code)
SELECT {_PUBLISHED}, s.document_id, o.outlet_id, NULL, true, true, false, %(space)s,
       binary_quantize(v.emb)::bit(1024)
FROM synth_docs s JOIN synth_outlets o USING (outlet) JOIN synth_vec v USING (n) WHERE s.n %% %(parts)s = %(part)s
"""  # noqa: S608 -- constant fragments only
# es.ingest.texts.TSVECTOR_SQL over the staging columns: headline A, description B, body (or its first 120 words) D.
_HEAD = "array_to_string((string_to_array(s.body, ' '))[1:120], ' ')"
_TSV = (
    "setweight(to_tsvector('english', s.title), 'A') || "
    "setweight(to_tsvector('english', coalesce(s.description, '')), 'B') || setweight(to_tsvector('english', {}), 'D')"
)
_SEARCH_TEXT = f"""
INSERT INTO search_text (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, tsv_head, tsv)
SELECT {_PUBLISHED}, s.document_id, o.outlet_id, NULL, true, {_TSV.format(_HEAD)}, {_TSV.format("s.body")}
FROM synth_docs s JOIN synth_outlets o USING (outlet) WHERE s.n %% %(parts)s = %(part)s
"""  # noqa: S608 -- constant fragments only
_SYNC = (
    "SELECT sync_search_rows(array_agg(document_id)) FROM synth_docs "
    "WHERE n >= %(first)s AND n < %(first)s + 50000 AND n %% %(parts)s = %(part)s"
)
_GIN = "CREATE INDEX search_text_tsv ON search_text USING gin (tsv)"  # 0001's definition, built once after the load
_SIZES = """
SELECT c.relname, pg_relation_size(c.oid), pg_total_relation_size(c.oid)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'i', 'm')
  AND (c.relname IN ('search_docs', 'search_text', 'doc_embeddings', 'documents', 'document_texts')
       OR c.oid IN (SELECT indexrelid FROM pg_index
                    WHERE indrelid IN ('search_docs'::regclass, 'search_text'::regclass, 'documents'::regclass)))
"""


def _copy_header() -> bytes:
    return b"PGCOPY\n\xff\r\n\x00" + struct.pack(">ii", 0, 0)


_VEC_ROW = np.dtype(
    [
        ("fields", ">i2"),
        ("len_n", ">i4"),
        ("n", ">i4"),
        ("len_v", ">i4"),
        ("dim", ">i2"),
        ("unused", ">i2"),
        ("v", ">f2", (DIMENSION,)),
    ]
)


def vector_rows(first: int, vectors: np.ndarray) -> bytes:
    """Binary COPY tuples ``(n integer, emb halfvec)``: pgvector's halfvec wire form is int16 dim, int16 unused, then
    the IEEE half values, all big-endian."""
    rows = np.zeros(len(vectors), dtype=_VEC_ROW)
    rows["fields"], rows["len_n"], rows["len_v"], rows["dim"] = 2, 4, 4 + 2 * DIMENSION, DIMENSION
    rows["n"] = np.arange(first, first + len(vectors))
    rows["v"] = vectors
    return rows.tobytes()


def _stage(dsn: str, corpus: Corpus, chunks: Sequence[int]) -> dict[int, bytes]:
    """Generate ``chunks`` and COPY them into the staging tables; returns each chunk's digest."""
    digests: dict[int, bytes] = {}
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        for c in chunks:
            docs, vectors = corpus.chunk(c)
            digests[c] = corpus.chunk_digest(docs, vectors)
            with cur.copy("COPY synth_docs FROM STDIN") as copy:
                copy.write(b"".join(d.line() for d in docs))
            with cur.copy("COPY synth_vec (n, emb) FROM STDIN (FORMAT BINARY)") as copy:
                copy.write(_copy_header() + vector_rows(c * CHUNK, vectors) + struct.pack(">h", -1))
    return digests


@dataclass
class LoadReport:
    documents: int
    seed: int
    corpus_hash: str
    anchor: datetime
    seconds: dict[str, float] = field(default_factory=dict)
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)  # relation → (main fork, total) bytes


def _version(conn: Conn, component: str) -> int:
    row = conn.execute(
        "INSERT INTO pipeline_versions (component, version) VALUES (%s, 'synthetic-early-vm') "
        "ON CONFLICT (component, version) DO UPDATE SET component = excluded.component RETURNING version_id",
        [component],
    ).fetchone()
    if row is None:
        raise RuntimeError(f"pipeline_versions returned no row for {component}")
    return int(row[0])


def _prepare(conn: Conn, anchor: datetime) -> dict[str, Any]:
    """Refuse a database that holds documents; write the registry version, the pipeline versions and the 150
    outlets; create the staging tables. Returns the statements' parameters."""
    if conn.execute("SELECT EXISTS (SELECT 1 FROM listable_documents)").fetchone() == (True,):
        raise RuntimeError("the database already holds documents: load into a fresh migrated database")
    space = conn.execute("SELECT space_id FROM embedding_spaces WHERE status = 'active'").fetchone()
    if space is None:
        raise RuntimeError("no active embedding space: run the migrate service first")
    conn.execute(
        "INSERT INTO outlet_registry_versions (registry_version, file_sha256, row_count, note) "
        "VALUES (1, sha256('synthetic early-vm registry'::bytea), %s, 'synthetic') ON CONFLICT DO NOTHING",
        [OUTLETS],
    )
    params: dict[str, Any] = {"anchor": anchor, "registry": 1, "space": space[0]}
    params |= {f"v{i}": _version(conn, c) for i, c in enumerate(("url_canon", "extraction", "rights"))}
    conn.execute("DROP TABLE IF EXISTS synth_docs, synth_vec, synth_outlets")
    conn.execute(_STAGE)
    for o in range(OUTLETS):
        domain = f"o{o:03d}.synthetic.invalid"
        conn.execute(
            "INSERT INTO outlets (outlet_id, registry_version, scope, rights_class, in_scope, domain, source_key, "
            "name, language, entry_source, rights_evidence) VALUES (%s, 1, 'national', 'llm_input_ok', true, %s, "
            "'domain:' || %s, %s, 'en', 'synthetic', 'synthetic')",
            [outlet_id(domain), domain, domain, f"Synthetic outlet {o}"],
        )
        conn.execute("INSERT INTO synth_outlets VALUES (%s, %s, %s)", [o, outlet_id(domain), domain])
    return params


def load(
    dsn: str, corpus: Corpus, anchor: datetime, *, workers: int = 2, log: Callable[[str], None] = print
) -> LoadReport:
    """Write ``corpus`` into the migrated, empty database ``dsn`` (as its owner, ``es_owner``), published ``age_s``
    before ``anchor``; returns the corpus hash, the step times and the relation sizes."""
    report = LoadReport(corpus.documents, corpus.seed, "", anchor)

    def step(name: str, action: Callable[[], object]) -> None:
        began = perf_counter()
        action()
        report.seconds[name] = round(perf_counter() - began, 1)
        log(f"load: {name} {report.seconds[name]} s")

    with psycopg.connect(dsn, autocommit=True) as conn:
        params = _prepare(conn, anchor)

        def stage() -> None:
            split = [list(range(w, corpus.chunks, workers)) for w in range(workers)]
            with ProcessPoolExecutor(workers) as pool:
                parts = list(pool.map(_stage, [dsn] * workers, [corpus] * workers, split))
            digests = {c: d for part in parts for c, d in part.items()}
            report.corpus_hash = hashlib.sha256(b"".join(digests[c] for c in range(corpus.chunks))).hexdigest()

        def search_rows() -> None:
            """Each part's two search rows inserted unlisted and listed by ``sync_search_rows`` in one transaction, as
            §3.10's publication batch does, so the mirror equals ``documents`` at every commit."""

            def part(p: int) -> None:
                with psycopg.connect(dsn) as c:  # one transaction
                    part_params = params | {"parts": workers, "part": p}
                    c.execute(_SEARCH_DOCS, part_params)
                    c.execute(_SEARCH_TEXT, part_params)
                    for first in range(0, corpus.documents, 50_000):
                        c.execute(_SYNC, part_params | {"first": first})

            with ThreadPoolExecutor(workers) as pool:
                list(pool.map(part, range(workers)))

        step("generate and stage", stage)
        step("documents", lambda: conn.execute(_DOCUMENTS, params))
        step("document_texts", lambda: conn.execute(_TEXTS))
        step("doc_embeddings", lambda: conn.execute(_EMBEDDINGS, params))
        conn.execute("DROP INDEX search_text_tsv")
        step("search rows", search_rows)
        step("vacuum full", lambda: conn.execute("VACUUM FULL search_docs, search_text"))
        conn.execute("SET maintenance_work_mem = '1GB'")
        step("gin", lambda: conn.execute(_GIN))
        step("analyze", lambda: conn.execute("VACUUM ANALYZE"))
        conn.execute("DROP TABLE synth_docs, synth_vec, synth_outlets")
        step("lexeme_df", lambda: _lexeme_df(dsn))
        conn.execute("CHECKPOINT")
        report.sizes = {str(r[0]): (int(r[1]), int(r[2])) for r in conn.execute(_SIZES).fetchall()}
    return report


def _lexeme_df(dsn: str) -> None:
    """The daily job's own rebuild (``es.worker.lexeme_df``) over its 10% sample, so relaxation orders by rarity."""

    async def run() -> None:
        async with await psycopg.AsyncConnection.connect(dsn) as conn, conn.transaction():
            await rebuild(conn)

    asyncio.run(run())


def stream(corpus: Corpus) -> Iterator[SynthDoc]:
    """Every document in order (tests and the vocabulary scan)."""
    for c in range(corpus.chunks):
        yield from corpus.chunk(c)[0]
