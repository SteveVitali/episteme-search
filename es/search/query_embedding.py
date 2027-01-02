"""The request's Voyage side before the snapshot (spec Part 05 §5.1.3 steps 2 and 3, §5.3.4, §5.11; REQ-A3-07,
REQ-A3-24, REQ-B1-22, REQ-C2-19, REQ-C2-24; I-4, I-9, I-13).

- **Prepare** (step 2): one short read of the active ``space_id``, ``voyage_training_opt_out_at`` and the Voyage
  budget rows (``es.search.budget``), taken before any external call. A database error here, as in a leg, leaves no
  mode to serve: ``RetrievalUnavailableError``, rendered 503 ``service-unavailable`` (§5.11.3).
- **Embed the query** (step 3, ``QueryEmbedder``): ``hybrid`` and ``semantic`` only; ``lexical`` makes no Voyage call
  (§5.2.6). The input is ``q`` in Unicode NFC, trimmed, its inner whitespace collapsed to one space,
  ``input_type = query``. A per-process LRU (10,000 entries, 24 h) keyed by SHA-256 of the normalized text and the
  ``space_id`` holds the vector as 16-bit floats and never the text; a hit makes no call and spends nothing. A miss
  calls Voyage with no transaction open, under a 0.8 s deadline and no retry.
- **Degradation** (§5.11.3): a deadline, an error, a 429, a budget refusal, an unrecorded opt-out or a space change
  serves ``lexical`` (``hybrid`` and ``semantic`` alike, with no rerank call) and adds ``retrieval-degraded``
  (``served: "lexical"``). No filter, removal or window rule is relaxed: degradation only drops the dense leg. (The
  lexical leg's statement timeout in a ``hybrid`` request is the pipeline's, with ``served: "semantic"``; Q-119.)
- **Space identity** (§5.3.1, REQ-A3-07): the encoder embeds only in its own space and refuses a request whose active
  space is another; the space read again in the snapshot must equal the one embedded (``check_space``).

The calls made are returned, never written here: §5.1.3 step 11 meters them through ``SpendLedger`` after the response
is computed.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

import numpy as np
import psycopg

from es.api.problems import ProblemError
from es.clock import SYSTEM_CLOCK, Clock
from es.ingest.tokenizer import voyage_tokenizer
from es.search.budget import BudgetConfig, Stage, VoyageBudget, VoyageCall, new_call_id, read_budget
from es.shell.admission import DB_UNAVAILABLE_RETRY_AFTER_S
from es.vendors.voyage import (
    DIMENSION,
    INPUT_TYPE_QUERY,
    MODEL,
    OUTPUT_DTYPE,
    OptOutGate,
    VoyageClient,
    VoyageMalformedAnswerError,
    VoyageOptOutUnsetError,
    VoyageRateLimitedError,
    VoyageTimeoutError,
)

__all__ = [
    "CACHE_ENTRIES",
    "CACHE_TTL_S",
    "DEADLINE_S",
    "Caller",
    "Degraded",
    "Preparation",
    "QueryEmbedder",
    "QueryEmbedding",
    "QueryEmbeddingCache",
    "QueryVector",
    "RetrievalUnavailableError",
    "check_space",
    "normalize_query",
    "prepare",
    "served_mode",
]

type AsyncConn = psycopg.AsyncConnection[Any]
type Mode = Literal["hybrid", "lexical", "semantic"]

DEADLINE_S = 0.8  # §5.1.4: the query-embedding deadline, no retry
CACHE_ENTRIES = 10_000  # §5.1.4
CACHE_TTL_S = 24 * 3600.0  # §5.1.4
LAUNCH_SPACE_ID = 1  # §5.3.1


class RetrievalUnavailableError(Exception):
    """No mode can be served (a database error in the preparation or a leg): 503 ``service-unavailable``. ``calls``
    holds the Voyage calls already made (a leg failing after the query embedding), which step 11 still meters."""

    def __init__(self, *args: object, calls: tuple[VoyageCall, ...] = ()) -> None:
        super().__init__(*args)
        self.calls = calls

    def problem(self) -> ProblemError:
        return ProblemError(
            "service-unavailable", "The service is briefly unavailable.", retry_after=DB_UNAVAILABLE_RETRY_AFTER_S
        )


# ---- step 2 -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Preparation:
    """§5.1.3 step 2's reading."""

    space_id: int | None  # the active space; None when no row is active
    opt_out_at: datetime | None  # None: unset (or unreadable), and no Voyage call may be sent
    budget: VoyageBudget


_PREPARE = """
SELECT (SELECT space_id FROM embedding_spaces WHERE status = 'active'),
       (SELECT value FROM policy_config WHERE key = 'voyage_training_opt_out_at')
"""


def _opt_out(value: object) -> datetime | None:
    """The stored ``YYYY-MM-DDTHH:MM:SSZ`` (``es.ops.policy``); anything else reads as unset, so the gate fails
    closed."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


async def prepare(
    conn: AsyncConn, config: BudgetConfig, clock: Clock = SYSTEM_CLOCK, *, line_closed: bool = False
) -> Preparation:
    """Step 2: the active space, the opt-out date and the budget rows, before any external call."""
    try:
        row = await (await conn.execute(_PREPARE)).fetchone()
        budget = await read_budget(conn, config, clock.now(), line_closed=line_closed)
    except psycopg.Error as exc:
        raise RetrievalUnavailableError(type(exc).__name__) from exc
    space_id, opt_out = (row[0], row[1]) if row is not None else (None, None)
    return Preparation(None if space_id is None else int(space_id), _opt_out(opt_out), budget)


# ---- step 3 -------------------------------------------------------------------------------------------------


def normalize_query(q: str) -> str:
    """§5.3.4: NFC, trimmed, inner whitespace collapsed to one space."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", q)).strip()


def cache_key(normalized: str, space_id: int) -> bytes:
    return hashlib.sha256(normalized.encode("utf-8") + b"\x00" + str(space_id).encode("ascii")).digest()


@dataclass
class QueryEmbeddingCache:
    """The per-process LRU of §5.3.4: key → (expiry on the monotonic clock, float16 vector). No text is held."""

    max_entries: int = CACHE_ENTRIES
    ttl_s: float = CACHE_TTL_S
    monotonic: Callable[[], float] = time.monotonic
    _entries: OrderedDict[bytes, tuple[float, np.ndarray]] = field(default_factory=OrderedDict, repr=False)

    def get(self, key: bytes) -> np.ndarray | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry[0] <= self.monotonic():
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key: bytes, vector: np.ndarray) -> None:
        self._entries[key] = (self.monotonic() + self.ttl_s, vector)
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True, slots=True)
class QueryVector:
    space_id: int
    vector: np.ndarray  # float16, DIMENSION long

    def literal(self) -> str:
        """The vector as a ``halfvec`` text literal."""
        return "[" + ",".join(repr(float(x)) for x in self.vector) + "]"


Reason = Literal["deadline", "error", "rate_limited", "budget", "opt_out", "space_changed", "lexical_timeout"]


@dataclass(frozen=True, slots=True)
class Degraded:
    """Why a leg is not served (§5.11.3): the dense leg, so ``lexical`` is served (the first row); or, for a
    ``hybrid`` request whose lexical leg hit the statement timeout, the lexical leg, so ``semantic`` is served from the
    dense leg of the same snapshot (``es.search.pipeline``; Q-119, ADR-098)."""

    reason: Reason
    served: Literal["lexical", "semantic"] = "lexical"
    code: str = "retrieval-degraded"

    @property
    def message(self) -> str:
        """§1.6.3's template: the leg that was unavailable and the mode served."""
        leg = "semantic" if self.served == "lexical" else "lexical"
        return f"The {leg} leg was unavailable, so {self.served} results were served."

    @property
    def details(self) -> dict[str, str]:
        return {"served": self.served}


@dataclass(frozen=True, slots=True)
class QueryEmbedding:
    """Step 3's outcome: a vector or a degradation, the calls to meter (step 11), and whether the cache answered."""

    vector: QueryVector | None = None
    degraded: Degraded | None = None
    calls: tuple[VoyageCall, ...] = ()
    cache_hit: bool = False


def served_mode(requested: Mode, embedding: QueryEmbedding | None) -> Mode:
    """The mode served: ``lexical`` as asked, or whenever the query embedding did not give a vector."""
    if requested == "lexical" or embedding is None or embedding.vector is None:
        return "lexical"
    return requested


def check_space(embedding: QueryEmbedding, snapshot_space_id: int | None) -> QueryEmbedding:
    """§5.1.3: a space read in the snapshot (step 4) other than the one embedded is served as an embedding failure
    (O1); the calls made are still metered."""
    if embedding.vector is None or embedding.vector.space_id == snapshot_space_id:
        return embedding
    return replace(embedding, vector=None, degraded=Degraded("space_changed"))


@dataclass(frozen=True, slots=True)
class Caller:
    account_id: UUID | None = None
    key_id: UUID | None = None
    request_id: UUID | None = None


def _estimate(text: str) -> int:
    """The query's token count for an orphaned call: the tokenizer's, or the character count when the tokenizer
    cannot be read (never fewer tokens than characters' worth, so the ledger errs high, §5.11.2; never a 5xx)."""
    try:
        return voyage_tokenizer().counts([text])[0]
    except Exception:
        return len(text)


class QueryEmbedder:
    """The query encoder of one space (the launch space by default). ``client_factory`` builds the process's client;
    ``gate`` is the process's opt-out gate, fed from each preparation."""

    def __init__(
        self,
        client_factory: Callable[[], VoyageClient],
        *,
        gate: OptOutGate | None = None,
        cache: QueryEmbeddingCache | None = None,
        clock: Clock = SYSTEM_CLOCK,
        space_id: int = LAUNCH_SPACE_ID,
        deadline_s: float = DEADLINE_S,
        call_id: Callable[[], UUID] | None = None,
    ) -> None:
        self._factory = client_factory
        self._client: VoyageClient | None = None
        self.gate = gate if gate is not None else OptOutGate()
        self.cache = cache if cache is not None else QueryEmbeddingCache()  # an empty cache is falsy
        self._clock = clock
        self.space_id = space_id
        self._deadline = deadline_s
        self._call_id = call_id or (lambda: new_call_id(clock))

    async def for_mode(
        self, mode: Mode, q: str, prep: Preparation, caller: Caller | None = None
    ) -> QueryEmbedding | None:
        """Step 3 by mode (§5.2.6): ``lexical`` makes no Voyage call and has no embedding (REQ-C2-19)."""
        if mode == "lexical":
            return None
        return await self.embed(q, prep, caller)

    def _degraded(self, reason: Reason, calls: tuple[VoyageCall, ...] = ()) -> QueryEmbedding:
        return QueryEmbedding(degraded=Degraded(reason), calls=calls)

    async def embed(  # noqa: PLR0911 -- one return per row of §5.11.3's first line, in its order
        self, q: str, prep: Preparation, caller: Caller | None = None
    ) -> QueryEmbedding:
        """Step 3 for a ``hybrid`` or ``semantic`` request. Never raises for a Voyage fault: it degrades."""
        self.gate.observe(prep.opt_out_at)
        if prep.opt_out_at is None:
            return self._degraded("opt_out")
        if prep.space_id != self.space_id:  # the encoder refuses any other space (§5.3.1)
            return self._degraded("space_changed")
        text = normalize_query(q)
        key = cache_key(text, self.space_id)
        cached = self.cache.get(key)
        if cached is not None:
            return QueryEmbedding(vector=QueryVector(self.space_id, cached), cache_hit=True)
        if not prep.budget.allows(Stage.QUERY_EMBEDDING):
            return self._degraded("budget")
        who = caller or Caller()
        at = self._clock.now()

        def call(tokens: int, *, orphaned: bool = False) -> VoyageCall:
            return VoyageCall(
                self._call_id(), Stage.QUERY_EMBEDDING, MODEL, tokens, at, orphaned=orphaned,
                account_id=who.account_id, key_id=who.key_id, request_id=who.request_id,
            )  # fmt: skip

        if self._client is None:
            self._client = self._factory()
        client = self._client
        try:
            async with asyncio.timeout(self._deadline):
                result = await asyncio.to_thread(
                    client.embed, [text], model=MODEL, input_type=INPUT_TYPE_QUERY,
                    output_dimension=DIMENSION, output_dtype=OUTPUT_DTYPE, timeout=self._deadline,
                )  # fmt: skip
        except (TimeoutError, VoyageTimeoutError) as exc:
            if getattr(exc, "sent", True):  # the vendor may bill it: orphaned at its estimate (§5.11.2)
                return self._degraded("deadline", (call(_estimate(text), orphaned=True),))
            return self._degraded("deadline")
        except VoyageMalformedAnswerError as exc:  # answered 2xx, so billed: metered, then degraded
            tokens = exc.tokens
            return self._degraded(
                "error", (call(_estimate(text) if tokens is None else tokens, orphaned=tokens is None),)
            )
        except VoyageRateLimitedError:
            return self._degraded("rate_limited")
        except VoyageOptOutUnsetError:
            return self._degraded("opt_out")
        except Exception:  # any other vendor or client fault: never a 5xx of the search (§5.11.3)
            return self._degraded("error")
        if len(result.vectors) != 1 or len(result.vectors[0]) != DIMENSION:
            return self._degraded("error", (call(result.total_tokens),))
        vector = np.asarray(result.vectors[0], dtype=np.float16)
        self.cache.put(key, vector)
        return QueryEmbedding(vector=QueryVector(self.space_id, vector), calls=(call(result.total_tokens),))
