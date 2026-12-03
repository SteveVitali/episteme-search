"""P6: the embedding stage and publication, on the client seam (spec Part 04 §4.12, Part 05 §5.3, Part 03 §3.5.1,
§3.10; REQ-C2-07, REQ-C3-14; ADR-009).

**Space 1** is §5.3.1's launch space: ``voyage``, ``voyage-4-lite``, 1,024 dimensions, ``float``, the input template
``title\\n\\ndescription\\n\\nbody|cap=512|v1`` stored exactly as printed (each ``\\n`` a backslash and an ``n``), and
the digest SHA-256 of the five joined by line feeds. ``migrate_and_gate``'s seed step inserts it ``active``;
``active_space`` refuses a stored row that differs.

**An ``embed`` job** (``{"document_ids": [...]}``, M0.3's key counter, enqueued by P5) reads its documents that still
need a vector (``pending``, or ``live`` without one; ``embed_failed_at`` not set; ``rights_signals`` not null), builds
each input with the shared builder (a teaser-only document: headline and teaser only, so no transient body can reach
the client), calls the client outside any transaction, then commits one fenced transaction: the clock first (§3.4),
§3.10's locking read, which drops a document deleted, no longer publishable, or changed (``body_sha256`` or
``content_class``: a fulltext turned teaser keeps its body hash) since the read, then
``doc_embeddings`` (``input_tokens`` = the document's share of the reported usage, in proportion to the local token
counts), ``search_docs.space_id`` and ``code = binary_quantize(emb)``, and publication.

Out of scope here and M1.5's (REQ-C3-15): the opt-out gate, request sizing, pacing, retries with jitter, 400
bisection, spend rows, budgets and the free-token counter. The production registry carries no ``embed`` kind until
then, so its jobs stay queued and their documents ``pending``, as the opt-out gate requires.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from es.ingest.publish import publish, take_clock
from es.ingest.texts import DocumentText, embedding_input
from es.ingest.tokenizer import VoyageTokenizer, voyage_tokenizer
from es.vendors.voyage import DIMENSION, INPUT_TYPE_DOCUMENT, MODEL, OUTPUT_DTYPE, VoyageClient
from es.worker.queue import InvalidPayloadError, LockStage

if TYPE_CHECKING:
    from es.worker.kinds import Handler
    from es.worker.worker import JobContext

__all__ = ["SPACE_1", "Space", "active_space", "make_embed_handler", "seed_space_sync", "token_shares"]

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


def make_embed_handler(
    client_factory: Callable[[], VoyageClient],
    tokenizer: Callable[[], VoyageTokenizer] = voyage_tokenizer,
) -> Handler:
    async def handle(ctx: JobContext) -> None:
        wanted = _ids(ctx.job.payload)
        async with ctx.pool.connection() as conn:
            space = await active_space(conn)
            rows = await (await conn.execute(_NEEDS, [wanted])).fetchall()
        tok = tokenizer()
        cuts = [
            embedding_input(DocumentText(r[1], r[2], r[6] if r[3] == "fulltext" else None, r[3] != "fulltext"), tok)
            for r in rows
        ]
        vectors: Sequence[Sequence[float]] = ()
        shares: list[int] = []
        if rows:
            client = client_factory()
            result = await asyncio.to_thread(
                client.embed,
                [c.text for c in cuts],
                model=space.model,
                input_type=INPUT_TYPE_DOCUMENT,
                output_dimension=space.dimension,
                output_dtype=space.output_dtype,
            )
            vectors, shares = result.vectors, token_shares(result.total_tokens, [c.tokens for c in cuts])
        read = {r[0]: (bytes(r[4]), int(r[5]), vectors[i], shares[i], r[3]) for i, r in enumerate(rows)}
        async with ctx.step() as step:
            conn = step.conn
            clock = await take_clock(conn, len(read), step)
            step.take(LockStage.ROWS)
            locked = await (await conn.execute(_LOCK, [sorted(read)])).fetchall()
            # Changed since the read (body, class: a fulltext turned teaser keeps its body hash) or no longer
            # publishable: dropped, so no vector of an input the document no longer has is written (I-4).
            kept = [d for d, sha, cls, ok in locked if ok and (bytes(sha), cls) == (read[d][0], read[d][4])]
            for doc in kept:
                sha, simhash, vector, tokens, _ = read[doc]
                params = {"doc": doc, "space": space.space_id, "qv": _literal(vector), "tokens": tokens}
                await conn.execute(_VECTOR, params | {"sha": sha, "simhash": simhash})
                await conn.execute(_CODE, params)
            await publish(conn, kept, clock)
            await step.finish()

    return handle
