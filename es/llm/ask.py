"""The Ask turn (spec Part 06 §6.5 "The Ask turn in order", steps 4 to 9; REQ-C4-03, REQ-C4-05, REQ-C4-08, REQ-C4-10;
I-1, I-2, I-3, I-13).

``answer`` runs one admitted turn to its end: retrieval and the walk, the pack, the abstain test, the input cap, the
one Claude call, the gate over its stream, the refusal mapping, and the pack's cards. The route around it
(``es.api.routes.ask``) owns admission, the quota unit and the wire shape. No database connection is held while a
vendor is called.

A document can be removed while the turn runs. Each unit's citations are checked against ``listable_documents`` just
before it is served, and the cards are read last: a pack document that is then gone, denied or without its text leaves
``cards``, and a unit citing it is dropped, so every citation names a document the response holds.

Only counts, ids and codes are logged: never the question, article text or the reply (§6.11).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final
from uuid import UUID

import psycopg

from es.api.projection import DocumentCard, load_cards, read_display_policy
from es.api.services import ApiServices, unavailable
from es.api.summaries import cached_summaries
from es.config.llm import LlmSettings, load_llm
from es.guard import K
from es.ids import IdPrefix, parse_id
from es.llm.builder import (
    ClaudeRequest,
    DocumentBlock,
    InputOverCapError,
    build,
    bytes_left,
    fit,
    read_documents,
)
from es.llm.client import AccountUnit, BudgetContext, Claude, ClaudeCallError
from es.llm.gate import AskGate, Unit
from es.llm.pack import Pack, abstains, build_pack, shortened, trim_tail
from es.llm.refusals import LOW_CONFIDENCE, NO_CONTEXT, TRUNCATED, Refusal, ask_refusal, unanswered
from es.search.ask import AskCandidates, Exclusion, all_listable, retrieve_for_ask
from es.search.budget import new_call_id
from es.search.pipeline import SearchRequest
from es.search.query_embedding import RetrievalUnavailableError

__all__ = ["CALL_DEADLINE_S", "AskTurn", "answer"]

log = logging.getLogger("es.llm.ask")

CALL_DEADLINE_S: Final = 60.0  # §6.7 "Whole Claude call"; M3.6 enforces the deadlines and the retry
_GUARD_K = "SELECT value FROM policy_config WHERE key = 'verbatim_guard_k'"


@dataclass(frozen=True, slots=True)
class AskTurn:
    """A finished turn. ``units`` is what is served: empty on every refusal but ``low_confidence_partial``. ``cards``
    is the pack as Claude received it, in rank order. ``model`` served the reply, None when there was no call."""

    turn_id: UUID
    candidates: AskCandidates
    excluded: Mapping[Exclusion, int]
    generated_at: datetime
    refusal: Refusal | None
    units: tuple[Unit, ...] = ()
    checked: int = 0
    flagged: int = 0
    cards: tuple[DocumentCard, ...] = ()
    model: str | None = None

    @property
    def cited(self) -> tuple[UUID, ...]:
        """The cited documents, in first-appearance order."""
        return tuple(dict.fromkeys(i for unit in self.units for i in unit.citations))


@dataclass(frozen=True, slots=True)
class _Reply:
    stop_reason: str | None
    model: str | None
    broken: ClaudeCallError | None


async def _retrieve(svc: ApiServices, search: SearchRequest, max_documents: int) -> AskCandidates:
    """Step 4. Every Voyage call made was billed, so it is metered whether or not the retrieval succeeded."""
    try:
        candidates = await retrieve_for_ask(svc.pipeline, svc.connections, search, max_documents)
    except RetrievalUnavailableError as exc:
        await svc.meter(exc.calls)
        raise unavailable() from exc
    await svc.meter(candidates.calls)
    return candidates


async def _read(svc: ApiServices, ids: Sequence[UUID]) -> tuple[list[DocumentBlock], int]:
    """The chosen documents' text, and the guard's k. An absent or malformed k reads as the seed, as no change of it
    is valid without a ruling (Part 02 §2.3)."""
    async with svc.connections.connection() as conn:
        documents = await read_documents(conn, ids)
        row = await (await conn.execute(_GUARD_K)).fetchone()
    k = row[0] if row is not None else K
    return documents, k if isinstance(k, int) and not isinstance(k, bool) and k >= 1 else K


async def _uncounted(request: ClaudeRequest) -> int | None:
    """A count not asked for: ``fit`` then decides by the byte bound."""
    del request
    return None


async def _call(
    svc: ApiServices, claude: Claude, pack: Pack, ctx: BudgetContext, *, question: str, settings: LlmSettings, k: int
) -> tuple[Pack, AskGate, _Reply]:
    """Steps 6 to 9: what the input cap left of the pack, the gate after the whole reply, and how the reply ended."""

    def request(documents: Sequence[DocumentBlock]) -> ClaudeRequest:
        return build("ask", settings, documents, question=question)

    try:
        fitted, kept = await fit(pack.sent, request, claude.counter(ctx))
        pack = pack.head(len(kept))
    except InputOverCapError:  # the first document alone: cut to what the byte bound holds, so it is not counted again
        bare = request([replace(pack.members[0].sent, body="")])
        pack = shortened(pack.head(1), bytes_left(bare))
        fitted, _ = await fit(pack.sent, request, _uncounted)
    gate = AskGate(pack, k)

    async def serve(units: Iterable[Unit]) -> None:
        for unit in units:
            async with svc.connections.connection() as conn:
                listable = await all_listable(conn, unit.citations)
            if listable:
                gate.serve(unit)
            else:
                gate.withdraw()

    try:
        stream = await claude.call_claude(
            route="ask", prompt_rights=fitted.prompt_rights, request=fitted, budget_ctx=ctx
        )
    except ClaudeCallError as exc:
        log.warning("ask turn %s: no answer from Claude (%s)", ctx.turn_id, exc.code)
        raise unanswered(exc) from None
    broken: ClaudeCallError | None = None
    async with stream:
        try:
            async for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    await serve(gate.feed(event.delta.text))
        except ClaudeCallError as exc:
            broken = exc
    await serve(gate.finish(truncated=broken is not None or stream.stop_reason in TRUNCATED))
    return pack, gate, _Reply(stream.stop_reason, stream.model, broken)


async def _cards(svc: ApiServices, ids: Sequence[UUID]) -> tuple[DocumentCard, ...]:
    """The pack's cards as they may be shown now, without one that lost its place in a pack during the turn."""
    async with svc.connections.connection() as conn, conn.transaction():
        policy = await read_display_policy(conn)
        summaries = await cached_summaries(conn, ids, svc.summary_versions)
        cards = await load_cards(conn, ids, policy, summaries)
    return tuple(c for c in cards if c.rights.ai_input == "allow" and c.summary_status != "text_unavailable")


async def answer(
    svc: ApiServices, question: str, search: SearchRequest, max_documents: int, unit: AccountUnit
) -> AskTurn:
    """One admitted turn. Raises ``ProblemError``: 503 when retrieval, the database or Claude gives nothing to answer
    with, or the budget cannot admit the call; 429 when another turn took the account's last ``unit``."""
    settings = load_llm()
    turn_id = new_call_id(svc.clock)
    candidates = await _retrieve(svc, search, max_documents)
    try:
        documents, k = await _read(svc, [item.document_id for item in candidates.chosen])
    except psycopg.Error as exc:
        raise unavailable() from exc
    pack = build_pack(documents, {item.document_id: item.relevance for item in candidates.chosen})
    excluded = candidates.exclusions(pack.ids)
    if abstains(
        pack, settings.floors, reranked=candidates.result.reranked,
        lexical_matches=candidates.lexical_matches, top_cosine=candidates.top_cosine,
    ):  # fmt: skip
        log.info("ask turn %s: abstained over %d documents", turn_id, len(pack.members))
        return AskTurn(turn_id, candidates, excluded, svc.clock.now(), NO_CONTEXT)
    if svc.claude is None:
        log.error("ask turn %s: this application was built without a Claude client", turn_id)
        raise unavailable()
    caller = search.caller
    if caller is None:
        raise RuntimeError("an Ask turn needs its caller: its call is billed to the account")
    ctx = BudgetContext(caller.request_id, caller.account_id, caller.key_id, CALL_DEADLINE_S, turn_id, unit)
    try:
        pack, gate, reply = await _call(
            svc, svc.claude, trim_tail(pack, settings.floors), ctx, question=question, settings=settings, k=k
        )
        cards = await _cards(svc, pack.ids)
    except psycopg.Error as exc:
        raise unavailable() from exc
    gate.retract({parse_id(card.document_id, IdPrefix.DOCUMENT) for card in cards})
    refusal = ask_refusal(
        stop_reason=reply.stop_reason, sentinel=gate.sentinel, served=len(gate.served), dropped=gate.flagged,
        broken=reply.broken,
    )  # fmt: skip
    log.info(
        "ask turn %s: %d documents, %d units served, %d dropped, stop %s, %s", turn_id, len(pack.members),
        len(gate.served), gate.flagged, reply.stop_reason, refusal.reason if refusal else "answered",
    )  # fmt: skip
    done = AskTurn(turn_id, candidates, excluded, svc.clock.now(), refusal, cards=cards, model=reply.model)
    if reply.stop_reason == "refusal":  # the provider says to discard partial output, so nothing of it is counted
        return done
    units = tuple(gate.served) if refusal in (None, LOW_CONFIDENCE) else ()
    return replace(done, units=units, checked=gate.checked, flagged=gate.flagged)
