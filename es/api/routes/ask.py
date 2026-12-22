"""EP-06 ``POST /v1/ask``, as JSON or as a stream (spec Part 01 §1.4.1, §1.11.2, §1.11.3; Part 06 §6.5 to §6.7, §6.12;
Part 08 §8.6; REQ-B1-26, REQ-B1-27, REQ-B2-33, REQ-B2-34, REQ-C4-13, REQ-C4-32; I-1, I-2, I-9, I-11).

The body is a question and filters, nothing else: a system prompt, an instruction or a model parameter is an unknown
member, which strict input refuses. The handler takes the account's ``ask`` lease, so a second Ask is refused before
anything is charged, admits the turn (``es.shell.generation.admit_ask``), runs it (``es.llm.ask.answer``) and renders
it.

**JSON or a stream.** ``Accept`` alone decides (``negotiated``). Both run the same turn under the same deadline. The
stream tells it as it goes (``es.api.sse``): ``turn`` at once, ``documents`` before Claude is called, a ``sentence``
for each unit that passed the gate, ``refusal`` for a refusal or a partial answer, then ``done`` with the JSON body.
``done`` is the last word: it may hold fewer sentences than were sent, and none after ``model_declined``. A refusal of
the request itself comes before the stream opens, as an ordinary problem.

**Quota.** The entry has two metering variants and no ``variant_of``: ``admit_ask`` takes the ``search_daily`` unit and
``call_claude`` the ``ask_daily`` one. The usage event is ``called`` when the turn holds its ``ask_daily`` unit, which
it does from its first call to Claude, and ``no_call`` otherwise; a problem refunds both and writes none. A client that
leaves a stream is charged as the turn stood.

**Labels.** ``ai_generated`` and ``model`` say whether Claude wrote anything in the response, and which model, as the
response named it. ``provenance.derived_from`` is exactly the cited documents.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Final, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.problems import ProblemError
from es.api.projection import DocumentCard, LogicalRef, SummaryProvenance
from es.api.registry import METERING_VARIANT, EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.search import (
    MAX_SOURCES,
    Bound,
    Resolved,
    SourceValue,
    caller_of,
    freshness,
    later_than_after,
    notice_dicts,
    parameter_notices,
    resolve_sources,
)
from es.api.services import services, unavailable
from es.api.sse import EVENT_STREAM, Emit, EventStream
from es.api.strict import EndpointRequest, StrictModel
from es.api.wire import GENERATED, NEVER, USER, GenerationTime, open_set
from es.ids import IdPrefix, format_id
from es.llm.refusals import ASK_REFUSALS, Refusal
from es.search.ask import Exclusion
from es.search.budget import new_call_id
from es.search.pipeline import SearchRequest
from es.shell.admission import STARTED, AdmissionContext

if TYPE_CHECKING:
    from es.llm.ask import AskTurn
    from es.llm.gate import Unit

__all__ = ["ASK_PROGRESS", "ENTRY", "JSON", "AskBody", "AskData", "AskRequestModel", "negotiated"]

JSON: Final = "application/json"
# A caller's progress hook on the request's context (``es.llm.ask.Progress``): MCP's ask_news sets it (Part 07 §7.12).
ASK_PROGRESS: Final = "ask_progress"

CALLED = Metering("called", Quota.ASK_DAILY, EndpointClass.SYNTHESIS)
NO_CALL = Metering("no_call", Quota.SEARCH_DAILY, EndpointClass.SYNTHESIS)
MAX_DOCUMENTS: Final = 8  # §1.11.2
DEFAULT_DOCUMENTS: Final = 6

_EXCLUDED: Final = {
    Exclusion.AI_INPUT: "Relevant documents were left out because their publishers opted out of AI use.",
    Exclusion.TEASER_ONLY: "Relevant documents were left out because only a teaser is stored.",
}


# ---- the request ---------------------------------------------------------------------------------------------------


class AskBody(StrictModel):
    question: str = Field(min_length=1, max_length=1000)
    published_after: Bound | None = None
    published_before: Bound | None = None
    sources: list[SourceValue] | None = Field(default=None, min_length=1, max_length=MAX_SOURCES)
    exclude_sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    max_documents: int = Field(default=DEFAULT_DOCUMENTS, ge=1, le=MAX_DOCUMENTS)

    @field_validator("published_before")
    @classmethod
    def _later(cls, value: datetime | None, info: ValidationInfo) -> datetime | None:
        return later_than_after(value, info)


class AskRequestModel(EndpointRequest):
    body: AskBody


# ---- the response (§1.11.2) ------------------------------------------------------------------------------------------


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(_Wire):
    ref_type: Literal["document"] = Field(json_schema_extra=NEVER)
    ref_id: str = Field(json_schema_extra=NEVER)
    ref_version: Literal[1] = Field(json_schema_extra=NEVER)


class AskSentence(_Wire):
    text: str = Field(json_schema_extra=GENERATED)  # passed the output gate (es.llm.gate)
    citations: list[Citation] = Field(min_length=1, json_schema_extra=NEVER)
    citation_verdict: str | None = Field(json_schema_extra=NEVER)


class AskAnswer(_Wire):
    text: str = Field(json_schema_extra=GENERATED)
    sentences: list[AskSentence] = Field(min_length=1, json_schema_extra=NEVER)


class AskRefusal(_Wire):
    reason: Annotated[str, open_set([r.reason for r in ASK_REFUSALS])] = Field(json_schema_extra=NEVER)
    branch: Literal["epistemic", "policy"] = Field(json_schema_extra=NEVER)
    redirect: str | None = Field(json_schema_extra=NEVER)


class CitationHealth(_Wire):
    sentences_checked: int = Field(ge=0, json_schema_extra=NEVER)
    sentences_flagged: int = Field(ge=0, json_schema_extra=NEVER)
    unsupported_sentence_rate: float = Field(ge=0, le=1, json_schema_extra=NEVER)


class AskDocument(DocumentCard):
    """``DocumentCard & {cited}``: one document of the context pack."""

    cited: bool = Field(json_schema_extra=NEVER)


class AskData(_Wire):
    turn_id: str = Field(json_schema_extra=NEVER)
    question: str = Field(json_schema_extra=USER)
    answer: AskAnswer | None = Field(json_schema_extra=NEVER)
    refusal: AskRefusal | None = Field(json_schema_extra=NEVER)
    citation_health: CitationHealth = Field(json_schema_extra=NEVER)
    documents: list[AskDocument] = Field(max_length=MAX_DOCUMENTS, json_schema_extra=NEVER)
    ai_generated: bool = Field(json_schema_extra=NEVER)
    model: str | None = Field(json_schema_extra=NEVER)
    generated_at: GenerationTime = Field(json_schema_extra=NEVER)
    provenance: SummaryProvenance = Field(json_schema_extra=NEVER)


# ---- the stream's events (§1.11.3; ``refusal`` is ``AskRefusal``) ----------------------------------------------------


class AskTurnEvent(_Wire):
    turn_id: str = Field(json_schema_extra=NEVER)
    question: str = Field(json_schema_extra=USER)


class AskDocumentsEvent(_Wire):
    documents: list[DocumentCard] = Field(max_length=MAX_DOCUMENTS, json_schema_extra=NEVER)


class AskSentenceEvent(AskSentence):
    index: int = Field(ge=0, json_schema_extra=NEVER)


@dataclass(frozen=True)
class _Events:
    """``es.llm.ask.TurnEvents`` on a stream."""

    emit: Emit

    def documents(self, cards: Sequence[DocumentCard]) -> None:
        self.emit("documents", AskDocumentsEvent(documents=list(cards)))

    def sentence(self, index: int, unit: Unit) -> None:
        self.emit("sentence", AskSentenceEvent(**dict(_sentence(unit)), index=index))


# ---- rendering -------------------------------------------------------------------------------------------------------


def _sentence(unit: Unit) -> AskSentence:
    return AskSentence(
        text=unit.text,
        citations=[
            Citation(ref_type="document", ref_id=format_id(IdPrefix.DOCUMENT, i), ref_version=1) for i in unit.citations
        ],
        citation_verdict=None,
    )


def _answer(turn: AskTurn) -> AskAnswer | None:
    if not turn.units:
        return None
    sentences = [_sentence(unit) for unit in turn.units]
    return AskAnswer(text=" ".join(s.text for s in sentences), sentences=sentences)


def _refusal(refusal: Refusal) -> AskRefusal:
    return AskRefusal(reason=refusal.reason, branch=refusal.branch, redirect=refusal.redirect)


def rendered(question: str, turn: AskTurn) -> AskData:
    """The response's ``data``: the pack with its cited documents first, and the labels of §6.12."""
    cited = [format_id(IdPrefix.DOCUMENT, i) for i in turn.cited]
    documents = [AskDocument(**dict(card), cited=card.document_id in cited) for card in turn.cards]
    called = turn.model is not None
    return AskData(
        turn_id=format_id(IdPrefix.TURN, turn.turn_id),
        question=question,
        answer=_answer(turn),
        refusal=_refusal(turn.refusal) if turn.refusal else None,
        citation_health=CitationHealth(
            sentences_checked=turn.checked,
            sentences_flagged=turn.flagged,
            unsupported_sentence_rate=round(turn.flagged / turn.checked, 4) if turn.checked else 0.0,
        ),
        documents=sorted(documents, key=lambda d: not d.cited),  # stable: each group stays in rank order
        ai_generated=called,
        model=turn.model,
        generated_at=turn.generated_at,
        provenance=SummaryProvenance(
            source_id=None, source_version=None, retrieved_at=turn.generated_at, derivation="generated",
            method_kind="llm" if called else "deterministic", derived_from=[LogicalRef(logical_id=i) for i in cited],
            citation_verdict=None,
        ),
    )  # fmt: skip


def _notices(ctx: AdmissionContext, body: AskBody, resolved: Resolved, turn: AskTurn) -> None:
    result = turn.candidates.result
    for n in notice_dicts(result, parameter_notices(body, resolved, result.window_start)):
        ctx.notices.add(n["code"], n["message"], path=n.get("path"), details=n.get("details"))
    for cause, count in turn.excluded.items():
        ctx.notices.add(cause.value, _EXCLUDED[cause], details={"count": count})


# ---- the handler -----------------------------------------------------------------------------------------------------


def _quality(parameters: str) -> float:
    for parameter in parameters.split(";"):
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "q":
            try:
                return float(value)
            except ValueError:
                return 0.0
    return 1.0


def _preference(accept: str, media_type: str) -> tuple[float, int]:
    """The quality an ``Accept`` header gives ``media_type`` and how specific the range was that decided it: the most
    specific one that covers the type (RFC 9110 §12.5.1). Quality 0 where none does."""
    ranks = {media_type: 2, f"{media_type.partition('/')[0]}/*": 1, "*/*": 0}
    best = (-1, 0.0)
    for element in accept.split(","):
        media, _, parameters = element.partition(";")
        specificity = ranks.get(media.strip().lower())
        if specificity is not None:
            best = max(best, (specificity, _quality(parameters)))
    return best[1], best[0]


def negotiated(accept: str | None) -> str | None:
    """The type to answer in, None when the header admits neither. The higher quality wins; at the same one, the type
    the header names more exactly; else JSON, which is also the answer to an absent or empty header."""
    if accept is None or not accept.strip():
        return JSON
    json, stream = _preference(accept, JSON), _preference(accept, EVENT_STREAM)
    if max(json, stream)[0] <= 0:
        return None
    return EVENT_STREAM if stream > json else JSON


async def ask(ctx: AdmissionContext) -> SingleEnvelope[AskData] | EventStream:
    # Imported here: the shell reads the registry's types, and the registry imports this module; the worker imports the
    # registry too, and not the Claude SDK, which the turn needs.
    from es.llm.ask import answer  # noqa: PLC0415
    from es.shell.generation import admit_ask  # noqa: PLC0415
    from es.shell.metering import rerank_allowance  # noqa: PLC0415

    body: AskBody = ctx.parsed.body  # type: ignore[union-attr]
    media = negotiated(ctx.headers.get("accept"))
    if media is None:
        raise ProblemError("not-acceptable", f"This endpoint answers {JSON} or {EVENT_STREAM}.")
    svc, caller, received_at = services(ctx), caller_of(ctx), ctx.extras[STARTED]
    if caller.account_id is None:
        raise RuntimeError("an Ask needs its account: its lease, its units and its call are the account's")
    turn_id = new_call_id(svc.clock)
    ctx.extras[METERING_VARIANT] = NO_CALL.variant
    try:
        lease = await svc.leases.of_account("ask", caller.account_id, turn_id)
    except psycopg.Error as exc:
        raise unavailable() from exc
    try:
        unit = await admit_ask(ctx, svc.llm_suspension, svc.clock)
        async with svc.connections.connection() as conn:
            resolved = await resolve_sources(conn, body.sources, body.exclude_sources)
    except BaseException as exc:
        await lease.release()
        if isinstance(exc, psycopg.Error):
            raise unavailable() from exc
        raise
    search = SearchRequest(
        body.question, "hybrid", body.published_after, body.published_before, resolved.sources, resolved.exclude,
        caller=caller, allowance=rerank_allowance(ctx),
    )  # fmt: skip

    async def run(emit: Emit | None = None) -> SingleEnvelope[AskData]:
        try:
            if emit is not None:
                emit("turn", AskTurnEvent(turn_id=format_id(IdPrefix.TURN, turn_id), question=body.question))
            turn = await answer(
                svc, body.question, search, body.max_documents, unit, turn_id=turn_id, received_at=received_at,
                events=_Events(emit) if emit is not None else None, progress=ctx.extras.get(ASK_PROGRESS),
            )  # fmt: skip
        finally:  # also for a turn that was cut: what it took decides how it is metered
            if unit.taken is not None:
                ctx.extras[METERING_VARIANT] = CALLED.variant
            await lease.release()
        if emit is not None and turn.refusal is not None:
            emit("refusal", _refusal(turn.refusal))
        _notices(ctx, body, resolved, turn)
        result = turn.candidates.result
        return SingleEnvelope[AskData](
            data=rendered(body.question, turn),
            read_model_watermark=result.watermark,
            freshness=freshness(result.window_start, result.ingested_through, turn.generated_at),
            notices=ctx.notices.as_list(),
        )

    if media == JSON:
        return await run()
    closes_at = received_at + svc.limits.ask_deadline_s
    return EventStream(run, lease.release, closes_at, svc.limits.keep_alive_s, svc.closing)


ENTRY = EndpointEntry(
    endpoint_id=6,
    method="POST",
    path="/v1/ask",
    success_status=200,
    scope=Scope.ASK_QUERY,
    metering=(CALLED, NO_CALL),
    mcp_tool="ask_news",  # Part 07 §7.10 (its progress, deadline and cancellation are M4a.6's)
    idempotent_post=True,
    request_model=AskRequestModel,
    response_model=SingleEnvelope[AskData],
    handler=ask,
    envelope=EnvelopeKind.SINGLE,
    carries_documents=True,
    summary="Ask a question about the news",
    events={
        "turn": AskTurnEvent,
        "documents": AskDocumentsEvent,
        "sentence": AskSentenceEvent,
        "refusal": AskRefusal,
    },
)
