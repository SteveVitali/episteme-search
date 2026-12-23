"""P6: the embedding stage, publication and the 6-hour sweep (spec Part 04 §4.12, Part 05 §5.3, §5.11, Part 03 §3.5.1,
§3.10; REQ-C3-15, REQ-C2-07, REQ-C3-14, REQ-C2-16, REQ-D2-03, REQ-B2-26; ADR-009, ADR-017).

**Space 1** is §5.3.1's launch space: ``voyage``, ``voyage-4-lite``, 1,024 dimensions, ``float``, the input template
``title\\n\\ndescription\\n\\nbody|cap=512|v1`` stored exactly as printed (each ``\\n`` a backslash and an ``n``), and
the digest SHA-256 of the five joined by line feeds. ``migrate_and_gate``'s seed step inserts it ``active``;
``active_space`` refuses a stored row that differs.

**An ``embed`` job** (``{"document_ids": [...]}``, at most 128, M0.3's key counter, enqueued by P5) follows §4.12:

1. One short read: the active space, the opt-out date, the Voyage budget rows, the free-token counter, whether a
   backfill is open (§4.14) and the job's documents that still need a vector (``pending``, or ``live`` without one;
   ``embed_failed_at`` not set; ``rights_signals`` not null), in ``first_seen_at`` order.
2. **Opt-out gate.** While ``voyage_training_opt_out_at`` is unset no call is made and the job is retried later
   (``voyage_opt_out_unset``); the documents stay ``pending`` until the sweep publishes them lexical-only.
3. Each input is built by the shared builder (a teaser-only document: headline and teaser only, so no transient body
   reaches Voyage) and the batch is cut into requests of at most 128 documents and 100,000 estimated tokens
   (characters ÷ 5).
4. Before each request the **budget** is read again: ``voyage_month``, ``variable_month`` and, unless a backfill is
   open, ``voyage_day`` must hold the request's estimated cost after free tokens. A refusal stops embedding with an
   alert (``voyage_budget``, retried by the queue); the documents go lexical-only through the sweep.
5. **Pacing**: at most 4 M tokens and 200 requests a minute in this process. **Retries**: a 429, a 5xx or a timeout
   is tried again with full jitter (base 1 s, cap 60 s), 6 tries in all; then the queue retries the job. A **400**
   bisects the request; a document that still fails alone gets ``embed_failed_at``.
6. Every call is recorded once it returns (``SpendLedger``: a ``spend_calls`` row, feature ``embed_documents``, its
   cost committed, the free tokens drawn down; a timeout after sending is ``orphaned`` at its local token count), with
   no transaction open around the call.
7. Each request's vectors are written in one fenced transaction: the clock first (§3.4), §3.10's locking read, which
   drops a document deleted, no longer publishable or changed (``body_sha256`` or ``content_class``) since the read,
   then ``doc_embeddings`` (``ON CONFLICT (document_id) DO UPDATE``; ``input_tokens`` = the document's share of the
   reported usage, in proportion to the local token counts), ``search_docs.space_id`` and
   ``code = binary_quantize(emb)``, and publication. A second run over the same documents finds none needing a vector
   and calls nothing.

**``embed_stall``** (every 15 minutes, §3.8.1) is §3.5.1's 6-hour sweep. It runs three clauses in order:

1. **Lexical-only.** A ``pending`` document whose run of ``embed`` jobs began more than 6 hours ago, or whose
   ``embed_failed_at`` is set, is published lexical-only (the clock, ``ingest_seq``, ``indexed_at``,
   ``sync_search_rows``); a vector that arrives later bumps ``ingest_seq`` again. The run's first job (§3.5.1 as
   amended by Q-107; ADR-060) is the newest surviving ``embed`` job listing the document that is ``cancelled``, else
   the oldest surviving one: a replacement, by this sweep or by a recapture's batch, continues the run, so an outage
   that ends each job before its 6 hours does not keep the document from search; only the operator's cancel
   starts a run again.
2. **Orphans** (ADR-031). A ``pending`` document that needs a vector and sits in no ``embed`` job's payload, in any
   state, gets an ordinary ``embed`` job through ``enqueue_embed`` (batches of 128), so its 6-hour age starts at that
   job's ``created_at``. The pre-ADR-031 ``enqueue_embed`` defect made them; a lifted suppression that restores a
   never-published document to ``pending`` after its job was purged makes one too.
3. **The backlog** (ADR-048; D-M1.5-1). A document that needs a vector, that no ``queued`` or ``running`` ``embed`` job
   holds, and whose newest ``embed`` job ended ``dead``, ``succeeded`` or (at least an hour ago) ``failed``, or was
   purged, gets a new ``embed`` job, one request's worth at a time, while the embed slot's own opt-out and budget check
   would admit that request. A document behind a ``cancelled`` job is only counted: the cancel was the operator's act.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar
from uuid import UUID

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.config.prices import Prices, load_prices
from es.ingest.publish import publish, take_clock
from es.ingest.texts import DocumentText, embedding_input
from es.ingest.tokenizer import Cut, VoyageTokenizer, voyage_tokenizer
from es.obs.metrics import METRICS
from es.search.budget import (
    BudgetConfig,
    SpendLedger,
    Stage,
    VoyageCall,
    new_call_id,
    read_budget,
    read_free_tokens,
)
from es.search.query_embedding import prepare
from es.vendors.voyage import (
    DIMENSION,
    INPUT_TYPE_DOCUMENT,
    MODEL,
    OUTPUT_DTYPE,
    EmbedResult,
    OptOutGate,
    VoyageBadRequestError,
    VoyageClient,
    VoyageMalformedAnswerError,
    VoyageOptOutUnsetError,
    VoyageRateLimitedError,
    VoyageServerError,
    VoyageTimeoutError,
)
from es.worker.queue import InvalidPayloadError, LockStage, RetryableJobError, enqueue_embed

if TYPE_CHECKING:
    from es.worker.kinds import Handler
    from es.worker.worker import JobContext

__all__ = [
    "EMBEDDED_OR_FAILED_SQL",
    "HELD_PENDING_SQL",
    "MAX_REQUEST_DOCUMENTS",
    "MAX_REQUEST_TOKENS",
    "NEEDS_A_VECTOR_SQL",
    "NEEDS_SQL",
    "ORPHANS_SQL",
    "ORPHAN_BATCH",
    "SPACE_1",
    "EmbedStage",
    "Pacer",
    "Space",
    "VoyageBudgetRefusedError",
    "active_space",
    "backfill_open",
    "embedding_cut",
    "enqueue_orphans",
    "estimated_tokens",
    "make_embed_handler",
    "make_embed_stall_handler",
    "seed_space_sync",
    "split_requests",
    "token_shares",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]


@dataclass(frozen=True)
class Space:
    space_id: int
    provider: str
    model: str
    dimension: int
    output_dtype: str
    input_template_version: str

    @property
    def digest(self) -> bytes:
        parts = (self.provider, self.model, str(self.dimension), self.output_dtype, self.input_template_version)
        return hashlib.sha256("\n".join(parts).encode("utf-8")).digest()


SPACE_1 = Space(1, "voyage", MODEL, DIMENSION, OUTPUT_DTYPE, r"title\n\ndescription\n\nbody|cap=512|v1")

_SEED = """
INSERT INTO embedding_spaces (space_id, provider, model, dimension, output_dtype, input_template_version, digest,
                              status, activated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', now()) ON CONFLICT (space_id) DO NOTHING
"""
_READ = "SELECT digest, status::text FROM embedding_spaces WHERE space_id = %s"


class SpaceMismatchError(RuntimeError):
    """The stored space row is not §5.3.1's."""


def seed_space_sync(conn: psycopg.Connection[Any], space: Space = SPACE_1) -> str:
    """Insert the launch space once; refuse a stored row with another digest."""
    s = space
    conn.execute(
        _SEED, [s.space_id, s.provider, s.model, s.dimension, s.output_dtype, s.input_template_version, s.digest]
    )
    row = conn.execute(_READ, [s.space_id]).fetchone()
    if row is None or bytes(row[0]) != s.digest:
        raise SpaceMismatchError(f"embedding_spaces row {s.space_id} is not §5.3.1's")
    return f"space {s.space_id} {row[1]}"


async def active_space(conn: AsyncConn, space: Space = SPACE_1) -> Space:
    row = await (await conn.execute(_READ, [space.space_id])).fetchone()
    if row is None or bytes(row[0]) != space.digest or row[1] != "active":
        raise SpaceMismatchError(f"embedding space {space.space_id} is missing, not active, or not §5.3.1's")
    return space


def token_shares(total: int, local: Sequence[int]) -> list[int]:
    """The batch's reported usage split in proportion to local token counts, by largest remainder (sums to total)."""
    weight = sum(local)
    if weight == 0:
        return [total // len(local) + (1 if i < total % len(local) else 0) for i in range(len(local))]
    exact = [total * n / weight for n in local]
    shares = [int(x) for x in exact]
    order = sorted(range(len(local)), key=lambda i: (-(exact[i] - shares[i]), i))
    for i in order[: total - sum(shares)]:
        shares[i] += 1
    return shares


_NEEDS = """
SELECT d.document_id, d.title, d.publisher_description, d.content_class::text, d.body_sha256, d.simhash64, t.body
  FROM documents d JOIN search_docs s USING (document_id) LEFT JOIN document_texts t USING (document_id)
 WHERE d.document_id = ANY (%s) AND d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL
   AND (d.status = 'pending' OR (d.status = 'live' AND s.space_id IS NULL))
 ORDER BY d.first_seen_at, d.document_id
"""
_LOCK = """
SELECT document_id, body_sha256, content_class::text, status IN ('pending', 'live') AND rights_signals IS NOT NULL
  FROM documents WHERE document_id = ANY (%s) ORDER BY document_id FOR NO KEY UPDATE
"""
_VECTOR = """
INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64)
VALUES (%(doc)s, %(space)s, %(qv)s::halfvec(1024), %(tokens)s, %(sha)s, %(simhash)s)
ON CONFLICT (document_id) DO UPDATE SET space_id = excluded.space_id, emb = excluded.emb,
  input_tokens = excluded.input_tokens, source_sha256 = excluded.source_sha256,
  source_simhash64 = excluded.source_simhash64, embedded_at = now()
"""
_CODE = """
UPDATE search_docs SET space_id = %(space)s, code = binary_quantize(%(qv)s::halfvec(1024))::bit(1024)
WHERE document_id = %(doc)s
"""


def _ids(payload: dict[str, Any]) -> list[UUID]:
    try:
        return [UUID(str(i)) for i in payload["document_ids"]]
    except KeyError, TypeError, ValueError:
        raise InvalidPayloadError() from None


def _literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


# ---- §4.12's limits -----------------------------------------------------------------------------------------

MAX_REQUEST_DOCUMENTS = 128
MAX_REQUEST_TOKENS = 100_000  # estimated as characters ÷ 5
CHARS_PER_TOKEN = 5
PACE_TOKENS_PER_MINUTE = 4_000_000
PACE_REQUESTS_PER_MINUTE = 200
TRIES = 6
BACKOFF_BASE_S = 1.0
BACKOFF_CAP_S = 60.0

FAILED_METRIC = "embed_documents_failed"
OPT_OUT_METRIC = "embed_opt_out_unset"
SWEPT_METRIC = "embed_published_lexical_only"
ORPHAN_METRIC = "embed_orphans_enqueued"
BACKLOG_METRIC = "embed_backlog_enqueued"
CANCELLED_METRIC = "embed_held_by_cancelled"
METRICS.declare(FAILED_METRIC, "documents given embed_failed_at after a 400 bisection (Part 04 §4.12)")
METRICS.declare(OPT_OUT_METRIC, "embed jobs that made no call because the training opt-out is unset (Part 02 §2.10)")
METRICS.declare(SWEPT_METRIC, "pending documents published lexical-only by the 6-hour sweep (Part 03 §3.5.1)")
METRICS.declare(ORPHAN_METRIC, "pending documents in no embed job, given one by the sweep (Part 03 §3.5.1; ADR-031)")
METRICS.declare(BACKLOG_METRIC, "documents without a vector given a new embed job after a finished one (ADR-048)")
METRICS.declare(
    CANCELLED_METRIC,
    "documents without a vector left behind a cancelled embed job, counted again at every sweep (ADR-048)",
)


class VoyageBudgetRefusedError(RetryableJobError):
    """The budget refused the next request (§5.11.1, third row): embedding stops and alerts."""

    code: ClassVar[str | None] = "voyage_budget"


def estimated_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def split_requests[T](items: Sequence[T], texts: Sequence[str]) -> list[list[T]]:
    """Consecutive requests of at most 128 items and 100,000 estimated tokens; an item over the token limit alone is a
    request of its own (its input is already cut at 512 tokens, so none is in practice)."""
    requests: list[list[T]] = []
    current: list[T] = []
    tokens = 0
    for item, text in zip(items, texts, strict=True):
        cost = estimated_tokens(text)
        if current and (len(current) == MAX_REQUEST_DOCUMENTS or tokens + cost > MAX_REQUEST_TOKENS):
            requests.append(current)
            current, tokens = [], 0
        current.append(item)
        tokens += cost
    if current:
        requests.append(current)
    return requests


@dataclass
class Pacer:
    """§4.12's pacing for one process: at most ``tokens`` estimated tokens and ``requests`` requests in any 60 s."""

    tokens: int = PACE_TOKENS_PER_MINUTE
    requests: int = PACE_REQUESTS_PER_MINUTE
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    _sent: deque[tuple[float, int]] = field(default_factory=deque, repr=False)

    async def acquire(self, tokens: int) -> None:
        while True:
            now = self.monotonic()
            while self._sent and self._sent[0][0] <= now - 60.0:
                self._sent.popleft()
            used = sum(n for _, n in self._sent)
            if not self._sent or (len(self._sent) < self.requests and used + tokens <= self.tokens):
                self._sent.append((now, tokens))
                return
            await self.sleep(max(self._sent[0][0] + 60.0 - now, 0.001))


_BACKFILL_OPEN = """
SELECT EXISTS (SELECT 1 FROM jobs WHERE kind = 'ingest_file' AND priority = %(backfill)s
                AND state IN ('queued', 'running'))
    OR EXISTS (SELECT 1 FROM jobs j JOIN ingest_files f ON f.path = j.natural_key
                 JOIN documents d ON d.origin_file_id = f.file_id
                WHERE j.kind = 'ingest_file' AND j.priority = %(backfill)s
                  AND d.status IN ('pending', 'live') AND d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM doc_embeddings e WHERE e.document_id = d.document_id))
"""
BACKFILL_PRIORITY = 100  # es.ops.admin: the seed's ingest_file jobs (Part 04 §4.14)


async def backfill_open(conn: AsyncConn) -> bool:
    """§4.14 "Open": a backfill file (an ``ingest_file`` job at the seed's priority) is not finished, or a document of
    one awaits a first vector (``embed_failed_at`` excepted)."""
    row = await (await conn.execute(_BACKFILL_OPEN, {"backfill": BACKFILL_PRIORITY})).fetchone()
    return bool(row and row[0])


# ---- the stage ----------------------------------------------------------------------------------------------


@dataclass
class EmbedStage:
    """What the handler shares across jobs in one process: the client, the gate, the spend line, the pacer."""

    client_factory: Callable[[], VoyageClient]
    tokenizer: Callable[[], VoyageTokenizer] = voyage_tokenizer
    gate: OptOutGate = field(default_factory=OptOutGate)
    ledger: SpendLedger = field(default_factory=SpendLedger)
    pacer: Pacer = field(default_factory=Pacer)
    budget_config: BudgetConfig = field(default_factory=BudgetConfig.from_quotas)
    prices: Prices = field(default_factory=load_prices)
    clock: Clock = SYSTEM_CLOCK
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    rng: random.Random = field(default_factory=random.Random)
    _client: VoyageClient | None = field(default=None, repr=False)

    def client(self) -> VoyageClient:
        if self._client is None:
            self._client = self.client_factory()
        return self._client


@dataclass(frozen=True)
class _Doc:
    document_id: UUID
    sha: bytes
    simhash: int
    content_class: str
    cut: Cut


def make_embed_handler(
    client_factory: Callable[[], VoyageClient],
    tokenizer: Callable[[], VoyageTokenizer] = voyage_tokenizer,
    *,
    stage: EmbedStage | None = None,
) -> Handler:
    st = stage or EmbedStage(client_factory, tokenizer)

    async def handle(ctx: JobContext) -> None:
        wanted = _ids(ctx.job.payload)
        async with ctx.pool.connection() as conn:
            space = await active_space(conn)
            prep = await prepare(conn, st.budget_config, st.clock, line_closed=st.ledger.closed)
            free = await read_free_tokens(conn)
            backfill = await backfill_open(conn)
            rows = await (await conn.execute(_NEEDS, [wanted])).fetchall()
        st.gate.observe(prep.opt_out_at)
        if not rows:  # nothing needs a vector (a second run over the same documents): no call, no row
            async with ctx.step() as step:
                await step.finish()
            return
        if prep.opt_out_at is None:  # §4.12: no Voyage call until the opt-out is recorded; documents stay pending
            METRICS.add(OPT_OUT_METRIC)
            raise VoyageOptOutUnsetError()
        tok = st.tokenizer()
        docs = [_Doc(r[0], bytes(r[4]), int(r[5]), r[3], embedding_input(_text(r), tok)) for r in rows]
        price = st.prices.model(space.model)
        requests = split_requests(docs, [d.cut.text for d in docs])
        for n, request in enumerate(requests, 1):
            estimate = sum(estimated_tokens(d.cut.text) for d in request)
            async with ctx.pool.connection() as conn:
                budget = await read_budget(conn, st.budget_config, st.clock.now(), line_closed=st.ledger.closed)
            if not budget.allows(
                Stage.DOCUMENT_EMBEDDING,
                estimated_cost=price.input_cost(max(0, estimate - free)),
                backfill_open=backfill,
            ):
                log.error(
                    "ALERT voyage_budget: embed job %d: the Voyage budget refused the next batch; embedding stops",
                    ctx.job.job_id,
                )
                raise VoyageBudgetRefusedError()
            embedded, failed, used = await _bisect(st, ctx, space, request, backfill)
            free = max(0, free - used)
            await _write(ctx, space, embedded, failed, last=n == len(requests))

    return handle


def _text(row: Sequence[Any]) -> DocumentText:
    """A ``_NEEDS`` row's input fields: a teaser-only document gives headline and teaser only (I-4)."""
    fulltext = row[3] == "fulltext"
    return DocumentText(row[1], row[2], row[6] if fulltext else None, not fulltext)


NEEDS_SQL = _NEEDS  # step 1's read of the documents that still need a vector (``es-eval s1 repair`` projects with it)


def embedding_cut(row: Sequence[Any], tokenizer: VoyageTokenizer) -> Cut:
    """The input the stage would send for a :data:`NEEDS_SQL` row, cut as step 3 cuts it (no call, no text kept)."""
    return embedding_input(_text(row), tokenizer)


async def _call(st: EmbedStage, ctx: JobContext, space: Space, docs: Sequence[_Doc], backfill: bool) -> EmbedResult:
    """One request with §4.12's retries. Each call that may have been billed is recorded."""
    texts = [d.cut.text for d in docs]
    ids = tuple(d.document_id for d in docs)

    def call(tokens: int, at: datetime, *, orphaned: bool = False) -> VoyageCall:
        return VoyageCall(
            new_call_id(st.clock), Stage.DOCUMENT_EMBEDDING, space.model, tokens, at,
            orphaned=orphaned, backfill=backfill, document_ids=ids,
        )  # fmt: skip

    last: Exception | None = None
    for attempt in range(TRIES):
        if attempt:
            await st.sleep(st.rng.uniform(0, min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** (attempt - 1))))
        if st.ledger.closed:  # a lost spend write closes the line: no further call, retries and halves included
            raise VoyageBudgetRefusedError()
        await st.pacer.acquire(sum(estimated_tokens(t) for t in texts))
        at = st.clock.now()
        try:
            result = await asyncio.to_thread(
                st.client().embed, texts, model=space.model, input_type=INPUT_TYPE_DOCUMENT,
                output_dimension=space.dimension, output_dtype=space.output_dtype,
            )  # fmt: skip
        except VoyageTimeoutError as exc:
            if exc.sent:  # the vendor may bill it: orphaned at the local token count (§5.11.2)
                await _record(st, ctx, call(sum(d.cut.tokens for d in docs), at, orphaned=True))
            last = exc
            continue
        except VoyageMalformedAnswerError as exc:  # answered 2xx, so billed: its usage, else orphaned at the count
            local = sum(d.cut.tokens for d in docs)
            await _record(st, ctx, call(local if exc.tokens is None else exc.tokens, at, orphaned=exc.tokens is None))
            last = exc
            continue
        except (VoyageRateLimitedError, VoyageServerError) as exc:
            last = exc
            continue
        await _record(st, ctx, call(result.total_tokens, at))
        if len(result.vectors) != len(docs):  # a client that did not check the count (the fake): already metered
            last = VoyageMalformedAnswerError(result.total_tokens)
            continue
        return result
    if last is None:  # unreachable: TRIES >= 1
        raise VoyageServerError()
    raise last


async def _record(st: EmbedStage, ctx: JobContext, call: VoyageCall) -> None:
    await st.ledger.record(ctx.pool.connection, [call])


async def _bisect(
    st: EmbedStage, ctx: JobContext, space: Space, docs: Sequence[_Doc], backfill: bool
) -> tuple[list[tuple[_Doc, Sequence[float], int]], list[_Doc], int]:
    """The request, bisected on a 400 (§4.12): ``(embedded with vector and token share, failed alone, tokens used)``."""
    try:
        result = await _call(st, ctx, space, docs, backfill)
    except VoyageBadRequestError:
        if len(docs) == 1:
            return [], list(docs), 0
        mid = len(docs) // 2
        left = await _bisect(st, ctx, space, docs[:mid], backfill)
        right = await _bisect(st, ctx, space, docs[mid:], backfill)
        return left[0] + right[0], left[1] + right[1], left[2] + right[2]
    shares = token_shares(result.total_tokens, [d.cut.tokens for d in docs])
    return list(zip(docs, result.vectors, shares, strict=True)), [], result.total_tokens


async def _write(
    ctx: JobContext,
    space: Space,
    embedded: Sequence[tuple[_Doc, Sequence[float], int]],
    failed: Sequence[_Doc],
    *,
    last: bool,
) -> None:
    """One request's vectors, publication and failures in one fenced transaction; the job's last request finishes
    the job in it."""
    read = {d.document_id: (d, vector, tokens) for d, vector, tokens in embedded}
    async with ctx.step() as step:
        conn = step.conn
        clock = await take_clock(conn, len(read), step)
        step.take(LockStage.ROWS)
        locked = await (await conn.execute(_LOCK, [sorted(read)])).fetchall() if read else []
        # Changed since the read (body, class: a fulltext turned teaser keeps its body hash) or no longer
        # publishable: dropped, so no vector of an input the document no longer has is written (I-4).
        kept = [
            d for d, sha, cls, ok in locked if ok and (bytes(sha), cls) == (read[d][0].sha, read[d][0].content_class)
        ]
        for doc_id in kept:
            doc, vector, tokens = read[doc_id]
            params = {"doc": doc_id, "space": space.space_id, "qv": _literal(vector), "tokens": tokens}
            await conn.execute(_VECTOR, params | {"sha": doc.sha, "simhash": doc.simhash})
            await conn.execute(_CODE, params)
        await publish(conn, kept, clock)
        if failed:
            await conn.execute(
                "UPDATE documents SET embed_failed_at = now() WHERE document_id = ANY (%s) AND embed_failed_at IS NULL",
                [[d.document_id for d in failed]],
            )
            METRICS.add(FAILED_METRIC, len(failed))
        if last:
            await step.finish()


# ---- the 6-hour sweep (§3.5.1) ------------------------------------------------------------------------------

STALL_AFTER = "6 hours"  # assumed (§3.5.1)
# The age is the ``created_at`` of the first job of the document's run (§3.5.1 as amended by Q-107; ADR-060, which
# replaces ADR-048 decision 9), read from the surviving ``embed`` jobs that list it, in any state: the newest
# ``cancelled`` one if there is one (the operator's cancel starts a run; the sweep never replaces it), else the oldest
# one (every other job without a vector is followed by a new one, the sweep's or a recapture's, which continues the
# run; a purged job has left it). In (``created_at``, ``job_id``) order the first job's ``created_at`` is the largest
# ``cancelled`` value, else the smallest; ``job_id`` only breaks ties between equal values, so it is not read.
_STALE = """
WITH held AS (
  SELECT i.id::uuid AS document_id
    FROM jobs j CROSS JOIN LATERAL jsonb_array_elements_text(j.payload -> 'document_ids') AS i (id)
   WHERE j.kind = 'embed' GROUP BY 1
  HAVING coalesce(max(j.created_at) FILTER (WHERE j.state = 'cancelled'), min(j.created_at))
         < now() - interval '6 hours')
SELECT d.document_id FROM documents d
 WHERE d.status = 'pending' AND d.rights_signals IS NOT NULL
   AND (d.embed_failed_at IS NOT NULL OR d.document_id IN (SELECT document_id FROM held))
 ORDER BY d.document_id LIMIT %s
"""
SWEEP_BATCH = 1000


# An orphan (ADR-031): a pending document that needs a vector (§4.12) and sits in no embed job's payload, in any state.
# One definition, read by the sweep and by ``es-eval s1 repair`` (M1.9a). ``first_seen_at`` order is the enqueue order.
ORPHANS_SQL = """
WITH held AS (
  SELECT DISTINCT (jsonb_array_elements_text(payload -> 'document_ids'))::uuid AS document_id
    FROM jobs WHERE kind = 'embed')
SELECT d.document_id FROM documents d
 WHERE d.status = 'pending' AND d.rights_signals IS NOT NULL AND d.embed_failed_at IS NULL
   AND NOT EXISTS (SELECT 1 FROM held h WHERE h.document_id = d.document_id)
 ORDER BY d.first_seen_at, d.document_id LIMIT %s
"""
ORPHAN_BATCH = 128  # §4.12: an embed job holds at most 128 documents
# ``es-eval s1 repair``'s reads (M1.9a), kept beside the orphan query on the writer side. §4.12's "Needs a vector",
# split: (every such document, the pending ones a live embed job holds); a halted repair leaves its own orphans in
# queued jobs and a rerun drains them, while any other document needing a vector stops the repair.
NEEDS_A_VECTOR_SQL = """
SELECT count(*),
       count(*) FILTER (WHERE d.status = 'pending' AND EXISTS (
         SELECT 1 FROM jobs j WHERE j.kind = 'embed' AND j.state IN ('queued', 'running')
            AND j.payload -> 'document_ids' ? d.document_id::text))
  FROM documents d JOIN search_docs s USING (document_id)
 WHERE d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL
   AND (d.status = 'pending' OR (d.status = 'live' AND s.space_id IS NULL))
"""
HELD_PENDING_SQL = """
SELECT d.document_id FROM documents d
 WHERE d.status = 'pending' AND d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL
   AND EXISTS (SELECT 1 FROM jobs j WHERE j.kind = 'embed' AND j.state IN ('queued', 'running')
                  AND j.payload -> 'document_ids' ? d.document_id::text)
"""
# Of the given documents: (with a vector, without one but with embed_failed_at, with neither).
EMBEDDED_OR_FAILED_SQL = """
SELECT count(*) FILTER (WHERE e.document_id IS NOT NULL),
       count(*) FILTER (WHERE e.document_id IS NULL AND d.embed_failed_at IS NOT NULL),
       count(*) FILTER (WHERE e.document_id IS NULL AND d.embed_failed_at IS NULL)
  FROM documents d LEFT JOIN doc_embeddings e USING (document_id) WHERE d.document_id = ANY (%s)
"""


async def enqueue_orphans(conn: AsyncConn, *, priority: int = 100) -> tuple[int, list[str]]:
    """Give every orphan an ``embed`` job through ``enqueue_embed``, ``ORPHAN_BATCH`` a job, in the caller's
    transaction. Returns (orphans placed, the new jobs' keys)."""
    placed, keys = 0, list[str]()
    while True:
        ids = [r[0] for r in await (await conn.execute(ORPHANS_SQL, [ORPHAN_BATCH])).fetchall()]
        if not ids:
            return placed, keys
        result = await enqueue_embed(conn, ids, priority=priority)
        placed += len(ids)
        if result.natural_key is None:  # unreachable for orphans (no job holds them); never loop on it
            return placed, keys
        keys.append(result.natural_key)
        if len(ids) < ORPHAN_BATCH:
            return placed, keys


# The backlog (ADR-048): a document that needs a vector and that no live ``embed`` job holds, with the state of the
# newest job that does (``created_at``, then ``job_id``; NULL when none is left). ``needing`` is §4.12's "Needs a
# vector" in two branches, so each can read its partial index (``documents_pending``, ``search_docs_unembedded``).
def _unheld(jobs: str = "", documents: str = "") -> str:
    """The read's common part; ``jobs`` and ``documents`` are constant predicates that narrow it to one batch."""
    return f"""
WITH holders AS (
  SELECT j.job_id, j.state, j.created_at, j.finished_at, i.id::uuid AS document_id
    FROM jobs j CROSS JOIN LATERAL jsonb_array_elements_text(j.payload -> 'document_ids') AS i (id)
   WHERE j.kind = 'embed' {jobs}),
newest AS (
  SELECT DISTINCT ON (document_id) document_id, state, finished_at,
         bool_or(state IN ('queued', 'running')) OVER (PARTITION BY document_id) AS held
    FROM holders ORDER BY document_id, created_at DESC, job_id DESC),
needing AS (
  SELECT d.document_id, d.first_seen_at FROM documents d JOIN search_docs s USING (document_id)
   WHERE d.status = 'pending' AND d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL {documents}
  UNION ALL
  SELECT d.document_id, d.first_seen_at FROM search_docs s JOIN documents d USING (document_id)
   WHERE s.space_id IS NULL AND d.status = 'live' AND d.embed_failed_at IS NULL AND d.rights_signals IS NOT NULL
         {documents}),
unheld AS (
  SELECT n.document_id, n.first_seen_at, h.state, h.finished_at
    FROM needing n LEFT JOIN newest h USING (document_id) WHERE h.held IS NOT TRUE)
"""  # noqa: S608 -- constants; every value is a bound parameter


# Which of them get a new job (GATE DECISIONS 2026-12-15T07:30:03Z). The hour keeps a refused key or account from being
# called again every 15 minutes.
_REPLACED = """
SELECT document_id FROM unheld
 WHERE state IS NULL OR state IN ('dead', 'succeeded')
    OR (state = 'failed' AND finished_at <= now() - interval '1 hour')
 ORDER BY first_seen_at, document_id
"""
_BACKLOG = _unheld() + _REPLACED
# The same question about one batch: only the jobs that list one of its documents are expanded.
_STILL_UNHELD = (
    _unheld("AND j.payload -> 'document_ids' ?| %(texts)s::text[]", "AND d.document_id = ANY (%(ids)s::uuid[])")
    + _REPLACED
)
_CANCELLED = f"{_unheld()} SELECT count(*) FROM unheld WHERE state = 'cancelled'"  # noqa: S608 -- a constant


@dataclass(frozen=True)
class _Admitted:
    """The request the stage would build first from a chunk of the backlog, which its own check would now admit."""

    document_ids: list[UUID]
    left: list[UUID]  # the chunk's documents past the request's token limit: the next batch's first
    tokens: int
    cost: int  # micro-USD, after free tokens


async def _admit(
    st: EmbedStage, conn: AsyncConn, chunk: Sequence[UUID], enqueued: Sequence[_Admitted]
) -> _Admitted | None:
    """The first request over ``chunk`` (at most 128 documents), or None when the embed slot would refuse it. The
    question is the handler's own (the opt-out, the budget rows, the line, the free tokens, an open backfill), asked
    without counting a refusal. Nothing is committed by enqueueing, so the batches this sweep already ``enqueued`` are
    added to the cost and taken from the free tokens here."""
    prep = await prepare(conn, st.budget_config, st.clock, line_closed=st.ledger.closed)
    if prep.opt_out_at is None:
        return None
    free = await read_free_tokens(conn)
    backfill = await backfill_open(conn)
    rows = await (await conn.execute(_NEEDS, [list(chunk)])).fetchall()  # the stage's own read of what it would embed
    if not rows:  # every document changed since the sweep's read
        return _Admitted([], [], 0, 0)
    tok = st.tokenizer()
    texts = {r[0]: embedding_input(_text(r), tok).text for r in rows}
    request = split_requests(list(texts), list(texts.values()))[0]
    tokens = sum(estimated_tokens(texts[d]) for d in request)
    free = max(0, free - sum(b.tokens for b in enqueued))
    cost = st.prices.model(SPACE_1.model).input_cost(max(0, tokens - free))
    if not prep.budget.allows(
        Stage.DOCUMENT_EMBEDDING,
        estimated_cost=sum(b.cost for b in enqueued) + cost,
        backfill_open=backfill,
        counted=False,
    ):
        return None
    return _Admitted(request, list(texts)[len(request) :], tokens, cost)


async def _enqueue_backlog(ctx: JobContext, st: EmbedStage) -> None:
    """Give the backlog new ``embed`` jobs, one admitted request each, until none is left or the slot would refuse the
    next. The backlog is read once a sweep; the budget and the texts are read before each fenced step. The step takes
    the ingest clock, so no ingest batch can commit a job for the same documents, and then reads again which of the
    batch are still unheld."""
    async with ctx.pool.connection() as conn:
        waiting = [r[0] for r in await (await conn.execute(_BACKLOG)).fetchall()]
    enqueued: list[_Admitted] = []
    placed = 0
    try:
        while waiting:
            chunk = waiting[:MAX_REQUEST_DOCUMENTS]
            async with ctx.pool.connection() as conn:
                batch = await _admit(st, conn, chunk, enqueued)
            if batch is None:
                return
            waiting[: len(chunk)] = batch.left
            if not batch.document_ids:
                continue
            async with ctx.step() as step:
                await take_clock(step.conn, 0, step)
                params = {"ids": batch.document_ids, "texts": [str(d) for d in batch.document_ids]}
                ids = [r[0] for r in await (await step.conn.execute(_STILL_UNHELD, params)).fetchall()]
                if ids:
                    await enqueue_embed(step.conn, ids)
            if ids:
                enqueued.append(batch)
                placed += len(ids)
    finally:  # the batches already committed are reported even when a later one raises
        if placed:
            METRICS.add(BACKLOG_METRIC, placed)
            log.warning("embed_stall: %d document(s) without a vector got a new embed job", placed)


def make_embed_stall_handler(stage: EmbedStage) -> Handler:
    """The ``embed_stall`` handler on the embed handler's own ``stage``, so its precheck and the stage's check read the
    same budget configuration, prices, spend line and tokenizer."""

    async def embed_stall(ctx: JobContext) -> None:
        """Publish lexical-only every ``pending`` document past the sweep's age, ``SWEEP_BATCH`` per transaction; then
        give every orphan an ``embed`` job (counted and warned, never published here); then the backlog's."""
        while True:
            async with ctx.step() as step:
                ids = [r[0] for r in await (await step.conn.execute(_STALE, [SWEEP_BATCH])).fetchall()]
                clock = await take_clock(step.conn, len(ids), step)
                step.take(LockStage.ROWS)
                published = await publish(step.conn, ids, clock)
                METRICS.add(SWEPT_METRIC, len(published))
                if len(ids) < SWEEP_BATCH:
                    break
        async with ctx.step() as step:
            orphans, _keys = await enqueue_orphans(step.conn)
            if orphans:
                METRICS.add(ORPHAN_METRIC, orphans)
                log.warning("embed_stall: %d pending document(s) were in no embed job; enqueued for embedding", orphans)
        await _enqueue_backlog(ctx, stage)
        async with ctx.step() as step:
            row = await (await step.conn.execute(_CANCELLED)).fetchone()
            if row and row[0]:
                METRICS.add(CANCELLED_METRIC, row[0])
                log.warning("embed_stall: %d document(s) without a vector wait behind a cancelled embed job", row[0])
            await step.finish()

    return embed_stall
