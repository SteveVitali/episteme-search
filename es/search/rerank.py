"""The rerank stage (spec Part 05 §5.6.3, §5.1.3 steps 7 and 8, §5.11; REQ-C2-15; REQ-C2-16's rerank stage and
REQ-D2-03's "rerank stops first"; I-4, I-13).

- **Input** (step 7, ``read_inputs``): the window's representatives through ``listable_documents``, the one read path
  that joins ``document_texts`` (§5.1.3's statement; the ``read-relations`` lint's one named exception). A document
  missing here leaves the window. Each text is headline, description and body lead joined by line feeds (teaser-only:
  headline and teaser), cut at 256 tokens by §5.3.2's tokenizer (``es.ingest.texts.rerank_text``). Documents with
  ``ai_input = deny`` are included (Q-63). The text goes only to Voyage.
- **Order of checks** (``Reranker.check``, before the read): ``rerank_enabled`` (off is a product setting: no notice);
  ``hybrid`` or ``semantic`` served; a non-empty window; the opt-out date; the Voyage budget, which refuses rerank
  first, while room is below the embedding reserve (§5.11.1); one ``rerank_daily`` unit (M3.1: the pipeline takes it
  through the request's ``RerankAllowance`` just before the call, Part 08 §8.6; reason ``quota`` beyond it); then the
  call.
- **The call** (step 8, ``Reranker.rerank``): ``rerank-3-lite``, ``q`` as typed, no transaction open, 1.0 s from the
  start of the call, no retry.
- **Failure**: a timeout, an error, or a response that does not score every document sent leaves the fused order, with
  ``rerank-skipped`` (``reason`` ``unavailable``; ``budget`` when the budget refused). An incomplete response was
  billed, so it is metered as settled; a timeout after sending is metered ``orphaned`` at its estimated tokens
  (§5.11.2).

The calls made are returned, never written here: step 11 meters them through ``es.search.budget.SpendLedger``.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.config.search import RerankSettings, load_search_settings
from es.ingest.texts import DocumentText, rerank_text
from es.ingest.tokenizer import VoyageTokenizer, voyage_tokenizer
from es.obs.metrics import METRICS
from es.search.budget import Stage, VoyageCall, new_call_id
from es.search.query_embedding import Caller, Mode, Preparation
from es.vendors.voyage import (
    RERANK_MODEL,
    OptOutGate,
    VoyageClient,
    VoyageMalformedAnswerError,
    VoyageTimeoutError,
)

__all__ = [
    "DEADLINE_S",
    "INPUT_SQL",
    "NOT_RUN",
    "RerankAllowance",
    "RerankOutcome",
    "RerankSkipped",
    "Reranker",
    "SkipReason",
    "read_inputs",
]

type AsyncConn = psycopg.AsyncConnection[Any]
type SkipReason = Literal["unavailable", "budget", "quota"]
RERANK_ELIGIBLE = "rerank_eligible_pages_total"
RERANK_BUDGET_REFUSED = "rerank_budget_refused_pages_total"
METRICS.declare(RERANK_ELIGIBLE, "pages a rerank could serve: enabled, not lexical, a non-empty window (§11.11.1)")
METRICS.declare(RERANK_BUDGET_REFUSED, "of those, pages whose rerank the Voyage budget refused (§11.11.1 rerank money)")

DEADLINE_S = 1.0  # §5.1.4: the rerank deadline, no retry

# §5.1.3 step 7's statement, verbatim.
INPUT_SQL = (
    "SELECT d.document_id, d.title, d.publisher_description, left(t.body, 4000) FROM listable_documents d "
    "LEFT JOIN document_texts t USING (document_id) WHERE d.document_id = ANY (%(ids)s::uuid[])"
)


async def read_inputs(conn: AsyncConn, ids: Sequence[UUID]) -> dict[UUID, DocumentText]:
    """Step 7: the window's texts, in the caller's snapshot. A document without a ``document_texts`` row (teaser-only)
    gives headline and teaser only."""
    if not ids:
        return {}
    rows = await (await conn.execute(INPUT_SQL, {"ids": list(ids)})).fetchall()
    return {r[0]: DocumentText(r[1], r[2], r[3], r[3] is None) for r in rows}


@dataclass(frozen=True, slots=True)
class RerankSkipped:
    """The ``rerank-skipped`` notice (§5.11.3; Part 01 §1.6.3's template)."""

    reason: SkipReason
    code: str = "rerank-skipped"
    message: str = "Results are in fused order."

    @property
    def details(self) -> dict[str, str]:
        return {"reason": self.reason}


@dataclass(frozen=True, slots=True)
class RerankOutcome:
    """The stage's result: ``relevance`` per document sent (``relevance_score`` clamped to 0 to 1) when reranked, else
    None and the fused order stands; the notice, if any; the calls to meter; the ids sent, in order."""

    relevance: Mapping[UUID, float] | None = None
    skipped: RerankSkipped | None = None
    calls: tuple[VoyageCall, ...] = ()
    sent: tuple[UUID, ...] = ()

    @property
    def reranked(self) -> bool:
        return self.relevance is not None

    @property
    def settled(self) -> bool:
        """A call was billed and is metered ``settled`` (§5.11.2), so its ``rerank_daily`` unit stays (§5.11.1)."""
        return any(not call.orphaned for call in self.calls)


class RerankAllowance(Protocol):
    """The caller's ``rerank_daily`` (M3.1's ``es.shell.metering.RerankAllowance``). ``take`` returns None when the
    unit is taken, else the skip reason (``quota``: used up; ``unavailable``: the counter could not be read)."""

    async def take(self) -> SkipReason | None: ...

    async def give_back(self) -> None: ...


NOT_RUN = RerankOutcome()  # off, served lexical, or an empty window: no call and no notice


class Reranker:
    """The process's rerank stage. ``client_factory`` builds the process's client (FakeVoyage in tests); ``gate`` is
    the process's opt-out gate, shared with the query encoder in production."""

    def __init__(
        self,
        client_factory: Callable[[], VoyageClient],
        *,
        gate: OptOutGate | None = None,
        settings: RerankSettings | None = None,
        clock: Clock = SYSTEM_CLOCK,
        deadline_s: float = DEADLINE_S,
        tokenizer: Callable[[], VoyageTokenizer] = voyage_tokenizer,
        call_id: Callable[[], UUID] | None = None,
    ) -> None:
        self._factory = client_factory
        self._client: VoyageClient | None = None
        self.gate = gate if gate is not None else OptOutGate()
        self.settings = settings if settings is not None else load_search_settings().rerank
        self._clock = clock
        self._deadline = deadline_s
        self._tokenizer = tokenizer
        self._call_id = call_id or (lambda: new_call_id(clock))

    def _texts(self, documents: Sequence[tuple[UUID, DocumentText]]) -> tuple[VoyageTokenizer, list[str]]:
        tokenizer = self._tokenizer()
        return tokenizer, [rerank_text(doc, tokenizer) for _, doc in documents]

    def check(self, served: Mode, window: int, prep: Preparation) -> RerankOutcome | None:
        """§5.6.3's checks before the call, in order. None: read the texts and call; an outcome: the stage ends."""
        if not self.settings.rerank_enabled or served == "lexical" or window == 0:
            return NOT_RUN
        METRICS.add(RERANK_ELIGIBLE)  # §11.11.1 "Rerank money": refused on > 10% of eligible pages for a month
        self.gate.observe(prep.opt_out_at)
        if prep.opt_out_at is None:
            return RerankOutcome(skipped=RerankSkipped("unavailable"))
        if not prep.budget.allows(Stage.RERANK):  # the first stage to yield (§5.11.1)
            METRICS.add(RERANK_BUDGET_REFUSED)
            return RerankOutcome(skipped=RerankSkipped("budget"))
        return None  # then the rerank_daily unit, taken just before the call (SearchPipeline._rerank, M3.1)

    async def rerank(  # noqa: PLR0911 -- one return per outcome of §5.6.3's failure row
        self, q: str, documents: Sequence[tuple[UUID, DocumentText]], caller: Caller | None = None
    ) -> RerankOutcome:
        """Step 8: one call, no transaction open, under the deadline. Never raises for a Voyage fault."""
        if not documents:
            return NOT_RUN
        ids = tuple(document_id for document_id, _ in documents)
        try:  # tokenizing up to W texts of 4,000 characters runs off the event loop
            tokenizer, texts = await asyncio.to_thread(self._texts, documents)
        except Exception:  # no tokenizer, no input: the call is not made
            return RerankOutcome(skipped=RerankSkipped("unavailable"))
        who, at = caller or Caller(), self._clock.now()

        def call(tokens: int, *, orphaned: bool = False) -> VoyageCall:
            return VoyageCall(
                self._call_id(), Stage.RERANK, RERANK_MODEL, tokens, at, orphaned=orphaned,
                account_id=who.account_id, key_id=who.key_id, request_id=who.request_id, document_ids=ids,
            )  # fmt: skip

        def unavailable(*calls: VoyageCall) -> RerankOutcome:
            return RerankOutcome(skipped=RerankSkipped("unavailable"), calls=calls, sent=ids)

        try:
            if self._client is None:
                self._client = self._factory()
        except Exception:  # the client cannot be built: nothing was sent
            return unavailable()
        client = self._client
        try:
            async with asyncio.timeout(self._deadline):
                result = await asyncio.to_thread(client.rerank, q, texts, model=RERANK_MODEL, timeout=self._deadline)
        except (TimeoutError, VoyageTimeoutError) as exc:
            if getattr(exc, "sent", True):  # the vendor may bill it: orphaned at its estimate (§5.11.2)
                return unavailable(call(_estimate(tokenizer, q, texts), orphaned=True))
            return unavailable()
        except VoyageMalformedAnswerError as exc:  # answered 2xx, so billed: settled (§5.6.3), at its usage if readable
            return unavailable(call(exc.tokens if exc.tokens is not None else _estimate(tokenizer, q, texts)))
        except Exception:  # 429, 5xx, a refused gate, any other fault: no retry, never a 5xx of the search
            return unavailable()
        if len(result.scores) != len(texts) or not all(math.isfinite(s) for s in result.scores):
            return unavailable(call(result.total_tokens))  # incomplete, but billed: settled (§5.6.3)
        relevance = {document_id: min(1.0, max(0.0, s)) for document_id, s in zip(ids, result.scores, strict=True)}
        return RerankOutcome(relevance=relevance, calls=(call(result.total_tokens),), sent=ids)


def _estimate(tokenizer: VoyageTokenizer, q: str, texts: Sequence[str]) -> int:
    """A rerank call's tokens as Voyage counts them: the query once per document, plus the documents (07_C2 D9:
    "50 x (15 + 253)"); the character counts if the tokenizer fails here, so the ledger errs high (§5.11.2)."""
    try:
        counts = tokenizer.counts([q, *texts])
    except Exception:
        counts = [len(q), *(len(text) for text in texts)]
    return counts[0] * len(texts) + sum(counts[1:])
