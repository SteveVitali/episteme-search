"""The Ask turn (spec Part 06 §6.5 "The Ask turn in order", steps 4 to 9, §6.7; REQ-C4-03, REQ-C4-05, REQ-C4-08 to
REQ-C4-10, REQ-D1-13; I-1, I-2, I-3, I-13).

``answer`` runs one admitted turn to its end: retrieval and the walk, the pack, the abstain test, the input cap, the
Claude slot and the one Claude call, the gate over its stream, the refusal mapping, and the pack's cards. The route
around it (``es.api.routes.ask``) owns admission, the account's lease, the quota unit and the wire shape. No database
connection is held while a vendor is called.

**Deadline.** A turn ends ``margin_s`` before ``ask_deadline_s`` after its receipt, with a 503 when it has no outcome
then. Its call ends a margin earlier, so a slow stream is cut while what it served can still be answered.

**Progress.** A caller may pass ``progress``, called with a fixed stage name as the turn reaches it: ``retrieving``
at its start, ``generating`` as Claude's call opens, ``checking citations`` when the reply has ended (the last checks
of its units against the cards). MCP's ``ask_news`` sends them as ``notifications/progress`` (Part 07 §7.12); the
names are server strings, never content, and the call never waits.

**Events.** A streamed turn passes a ``TurnEvents``: the pack's cards before the call, and each sentence the moment it
passes. What ``answer`` returns is the last word on both. A sentence that cites a document the cards did not hold is
dropped, because its reader could not resolve it.

A document can be removed while the turn runs. Each unit's citations are checked against ``listable_documents`` just
before it is served, and the cards are read last: a pack document that is then gone, denied or without its text leaves
``cards``, and a unit citing it is dropped, so every citation names a document the response holds.

Only counts, ids and codes are logged: never the question, article text or the reply (§6.11).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, Protocol
from uuid import UUID

import psycopg

from es.api.problems import ProblemError
from es.api.projection import DocumentCard, load_cards, read_display_policy
from es.api.services import ApiServices, unavailable
from es.api.summaries import cached_summaries
from es.config.llm import LlmSettings, load_llm
from es.db.guard_k import guard_k
from es.ids import IdPrefix, parse_id
from es.llm.builder import (
    ClaudeRequest,
    DocumentBlock,
    InputOverCapError,
    build,
    bytes_left,
    fit,
    read_documents,
    uncounted,
)
from es.llm.calls import open_call
from es.llm.client import AccountUnit, BudgetContext, Claude, ClaudeCallError
from es.llm.gate import AskGate, Unit
from es.llm.pack import Pack, abstains, build_pack, shortened, trim_tail
from es.llm.refusals import (
    LOW_CONFIDENCE,
    NO_CONTEXT,
    RETRY_AFTER_S,
    TRUNCATED,
    Refusal,
    ask_refusal,
    unanswered,
)
from es.obs.metrics import METRICS
from es.search.ask import AskCandidates, Exclusion, all_listable, retrieve_for_ask
from es.search.pipeline import SearchRequest
from es.search.query_embedding import RetrievalUnavailableError
from es.shell.closing import result_of

__all__ = [
    "CHECKING",
    "FIRST_SENTENCE_MS",
    "FIRST_SENTENCE_TURNS",
    "GENERATING",
    "RETRIEVING",
    "TEXT_TO_SENTENCE_MS",
    "AskTurn",
    "Progress",
    "TurnEvents",
    "answer",
]

log = logging.getLogger("es.llm.ask")

FIRST_SENTENCE_TURNS: Final = "ask_first_sentence_turns"
FIRST_SENTENCE_MS: Final = "ask_first_sentence_ms_total"
TEXT_TO_SENTENCE_MS: Final = "ask_first_text_to_first_sentence_ms_total"
METRICS.declare(FIRST_SENTENCE_TURNS, "Ask turns that served a sentence (Part 06 §6.13)")
METRICS.declare(FIRST_SENTENCE_MS, "milliseconds from receipt to the first served sentence, over those turns")
METRICS.declare(TEXT_TO_SENTENCE_MS, "milliseconds from the first text to the first served sentence, over those turns")


# The stages a turn reports (Part 07 §7.12): fixed strings, never content.
RETRIEVING: Final = "retrieving"
GENERATING: Final = "generating"
CHECKING: Final = "checking citations"

Progress = Callable[[str], None]


def _report(progress: Progress | None, stage: str) -> None:
    if progress is not None:
        progress(stage)


class TurnEvents(Protocol):
    """What a streamed turn says before it ends (§1.11.3). Neither call waits."""

    def documents(self, cards: Sequence[DocumentCard]) -> None: ...
    def sentence(self, index: int, unit: Unit) -> None: ...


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
    """The chosen documents' text, and the guard's k."""
    async with svc.connections.connection() as conn:
        return await read_documents(conn, ids), await guard_k(conn)


@dataclass
class _Clock:
    """When the turn was received and when its first text came: the two times REQ-C4-09 and §6.13 measure from."""

    turn_id: UUID
    received_at: float
    first_text_at: float | None = None

    def text(self) -> None:
        if self.first_text_at is None:
            self.first_text_at = time.monotonic()

    def first_sentence(self) -> None:
        now = time.monotonic()
        since_receipt = round((now - self.received_at) * 1000)
        since_text = round((now - (self.first_text_at or now)) * 1000)
        METRICS.add_all({FIRST_SENTENCE_TURNS: 1, FIRST_SENTENCE_MS: since_receipt, TEXT_TO_SENTENCE_MS: since_text})
        log.info(
            "ask turn %s: first sentence %d ms after receipt, %d ms after the first text", self.turn_id, since_receipt,
            since_text,
        )  # fmt: skip


async def _call(
    svc: ApiServices, claude: Claude, pack: Pack, ctx: BudgetContext, *, question: str, settings: LlmSettings, k: int,
    clock: _Clock, ends_at: float, events: TurnEvents | None, progress: Progress | None = None,
) -> tuple[Pack, AskGate, _Reply]:  # fmt: skip
    """Steps 6 to 9: what the input cap left of the pack, the gate after the whole reply, and how the reply ended."""

    def request(documents: Sequence[DocumentBlock]) -> ClaudeRequest:
        return build("ask", settings, documents, question=question)

    try:
        fitted, kept = await fit(pack.sent, request, claude.counter(ctx))
        pack = pack.head(len(kept))
    except InputOverCapError:  # the first document alone: cut to what the byte bound holds, so it is not counted again
        bare = request([replace(pack.members[0].sent, body="")])
        pack = shortened(pack.head(1), bytes_left(bare))
        fitted, _ = await fit(pack.sent, request, uncounted)
    gate = AskGate(pack, k)
    shown = set(pack.ids)
    if events is not None:
        cards = await _cards(svc, pack.ids)
        events.documents(cards)
        shown = _ids(cards)

    async def serve(units: Iterable[Unit]) -> None:
        for unit in units:
            async with svc.connections.connection() as conn:
                listable = await all_listable(conn, unit.citations)
            if not listable or not shown.issuperset(unit.citations):
                gate.withdraw()
                continue
            gate.serve(unit)
            if len(gate.served) == 1:
                clock.first_sentence()
            if events is not None:
                events.sentence(len(gate.served) - 1, unit)

    until = min(time.monotonic() + svc.limits.ask.whole_s, ends_at - svc.limits.margin_s)
    broken: ClaudeCallError | None = None
    async with await svc.leases.slot(clock.turn_id):
        _report(progress, GENERATING)
        try:
            call = await open_call(claude, fitted, ctx, svc.limits.ask, until)
        except ClaudeCallError as exc:
            log.warning("ask turn %s: no answer from Claude (%s)", clock.turn_id, exc.code)
            raise unanswered(exc) from None
        async with call:
            try:
                async for event in call:
                    if event.type == "content_block_delta" and event.delta.type == "text_delta":
                        clock.text()
                        await serve(gate.feed(event.delta.text))
            except ClaudeCallError as exc:
                broken = exc
    stream = call.stream
    _report(progress, CHECKING)
    if stream.stop_reason != "refusal":  # it takes back the whole reply, so its cut last line is no sentence
        await serve(gate.finish(truncated=broken is not None or stream.stop_reason in TRUNCATED))
    return pack, gate, _Reply(stream.stop_reason, stream.model, broken)


async def _cards(svc: ApiServices, ids: Sequence[UUID]) -> tuple[DocumentCard, ...]:
    """The pack's cards as they may be shown now, without one that lost its place in a pack during the turn."""
    async with svc.connections.connection() as conn, conn.transaction():
        policy = await read_display_policy(conn)
        summaries = await cached_summaries(conn, ids, await svc.summary_versions.read(conn))
        cards = await load_cards(conn, ids, policy, summaries)
    return tuple(c for c in cards if c.rights.ai_input == "allow" and c.summary_status != "text_unavailable")


def _ids(cards: Iterable[DocumentCard]) -> set[UUID]:
    return {parse_id(card.document_id, IdPrefix.DOCUMENT) for card in cards}


async def answer(
    svc: ApiServices, question: str, search: SearchRequest, max_documents: int, unit: AccountUnit, *, turn_id: UUID,
    received_at: float, events: TurnEvents | None = None, progress: Progress | None = None,
) -> AskTurn:  # fmt: skip
    """One admitted turn, received at ``received_at`` (``time.monotonic``). Raises ``ProblemError``: 503 when
    retrieval, the database or Claude gives nothing to answer with, when every Claude slot is held, when the deadline
    passes or when the budget cannot admit the call; 429 when another turn took the account's last ``unit``.

    A turn that is cut has unwound when this returns, unless the deadline cut it and the database does not answer: then
    the problem goes out in time, and the turn frees what it holds when it can."""
    ends_at = received_at + svc.limits.ask_deadline_s - svc.limits.margin_s
    work = _turn(
        svc, question, search, max_documents, unit, clock=_Clock(turn_id, received_at), ends_at=ends_at, events=events,
        progress=progress,
    )  # fmt: skip
    turn = svc.closing.start(work, shared=True)  # the response's check asks which display policy the turn read
    try:
        async with asyncio.timeout(max(0.0, ends_at - time.monotonic())):
            return await result_of(turn)
    except TimeoutError:
        log.warning("ask turn %s: no outcome by the deadline", turn_id)
        await svc.closing.stop(turn, svc.limits.margin_s / 2)
        raise ProblemError(
            "service-unavailable", "The question was not answered in time.", retry_after=RETRY_AFTER_S
        ) from None
    except asyncio.CancelledError:
        await svc.closing.stop(turn)
        raise


async def _turn(
    svc: ApiServices, question: str, search: SearchRequest, max_documents: int, unit: AccountUnit, *, clock: _Clock,
    ends_at: float, events: TurnEvents | None, progress: Progress | None = None,
) -> AskTurn:  # fmt: skip
    settings, turn_id = load_llm(), clock.turn_id
    _report(progress, RETRIEVING)
    # It ends by its own limits, which are short: a turn cut meanwhile leaves no Voyage call unrecorded.
    candidates = await svc.closing.run(_retrieve(svc, search, max_documents))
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
    ctx = BudgetContext(caller.request_id, caller.account_id, caller.key_id, svc.limits.ask.whole_s, turn_id, unit)
    try:
        pack, gate, reply = await _call(
            svc, svc.claude, trim_tail(pack, settings.floors), ctx, question=question, settings=settings, k=k,
            clock=clock, ends_at=ends_at, events=events, progress=progress,
        )  # fmt: skip
        cards = await _cards(svc, pack.ids)
    except psycopg.Error as exc:
        raise unavailable() from exc
    gate.retract(_ids(cards))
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
