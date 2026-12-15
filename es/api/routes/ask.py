"""EP-06 ``POST /v1/ask``, the JSON answer (spec Part 01 §1.11.2; Part 06 §6.5, §6.6, §6.12; Part 08 §8.6; REQ-B1-26,
REQ-B2-33, REQ-B2-34, REQ-C4-32; I-1, I-2, I-9, I-11).

The body is a question and filters, nothing else: a system prompt, an instruction or a model parameter is an unknown
member, which strict input refuses. The handler admits the turn (``es.shell.generation.admit_ask``), runs it
(``es.llm.ask.answer``) and renders it.

**Quota.** The entry has two metering variants and no ``variant_of``: ``admit_ask`` takes the ``search_daily`` unit and
``call_claude`` the ``ask_daily`` one. The usage event is ``called`` when Claude was called and ``no_call`` otherwise;
a problem refunds both and writes none.

**Labels.** ``ai_generated`` and ``model`` say whether Claude wrote anything in the response, and which model, as the
response named it. ``provenance.derived_from`` is exactly the cited documents.

``Accept`` must admit JSON (406 ``not-acceptable``). The stream of §1.11.3 is M3.6's.
"""

from __future__ import annotations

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
from es.api.strict import EndpointRequest, StrictModel
from es.api.wire import GENERATED, NEVER, USER, GenerationTime, open_set
from es.ids import IdPrefix, format_id
from es.llm.refusals import ASK_REFUSALS
from es.search.ask import Exclusion
from es.search.pipeline import SearchRequest
from es.shell.admission import AdmissionContext

if TYPE_CHECKING:
    from es.llm.ask import AskTurn

__all__ = ["ENTRY", "AskBody", "AskData", "AskRequestModel", "accepts_json"]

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


# ---- rendering -------------------------------------------------------------------------------------------------------


def _answer(turn: AskTurn) -> AskAnswer | None:
    if not turn.units:
        return None
    sentences = [
        AskSentence(
            text=unit.text,
            citations=[
                Citation(ref_type="document", ref_id=format_id(IdPrefix.DOCUMENT, i), ref_version=1)
                for i in unit.citations
            ],
            citation_verdict=None,
        )
        for unit in turn.units
    ]
    return AskAnswer(text=" ".join(s.text for s in sentences), sentences=sentences)


def rendered(question: str, turn: AskTurn) -> AskData:
    """The response's ``data``: the pack with its cited documents first, and the labels of §6.12."""
    cited = [format_id(IdPrefix.DOCUMENT, i) for i in turn.cited]
    documents = [AskDocument(**dict(card), cited=card.document_id in cited) for card in turn.cards]
    called = turn.model is not None
    return AskData(
        turn_id=format_id(IdPrefix.TURN, turn.turn_id),
        question=question,
        answer=_answer(turn),
        refusal=(
            AskRefusal(reason=turn.refusal.reason, branch=turn.refusal.branch, redirect=turn.refusal.redirect)
            if turn.refusal
            else None
        ),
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


def accepts_json(accept: str | None) -> bool:
    """Whether an ``Accept`` header admits ``application/json``: the most specific range that covers it decides, and a
    quality of 0 refuses (RFC 9110 §12.5.1). An absent or empty header admits anything."""
    if accept is None or not accept.strip():
        return True
    best = (-1, 0.0)
    for element in accept.split(","):
        media, _, parameters = element.partition(";")
        specificity = {"application/json": 2, "application/*": 1, "*/*": 0}.get(media.strip().lower())
        if specificity is not None:
            best = max(best, (specificity, _quality(parameters)))
    return best[1] > 0


async def ask(ctx: AdmissionContext) -> SingleEnvelope[AskData]:
    # Imported here: the shell reads the registry's types, and the registry imports this module; the worker imports the
    # registry too, and not the Claude SDK, which the turn needs.
    from es.llm.ask import answer  # noqa: PLC0415
    from es.shell.generation import admit_ask  # noqa: PLC0415
    from es.shell.metering import rerank_allowance  # noqa: PLC0415

    body: AskBody = ctx.parsed.body  # type: ignore[union-attr]
    if not accepts_json(ctx.headers.get("accept")):
        raise ProblemError("not-acceptable", "This endpoint answers application/json.")
    svc = services(ctx)
    ctx.extras[METERING_VARIANT] = NO_CALL.variant
    unit = await admit_ask(ctx, svc.llm_suspension, svc.clock)
    try:
        async with svc.connections.connection() as conn:
            resolved = await resolve_sources(conn, body.sources, body.exclude_sources)
    except psycopg.Error as exc:
        raise unavailable() from exc
    search = SearchRequest(
        body.question, "hybrid", body.published_after, body.published_before, resolved.sources, resolved.exclude,
        caller=caller_of(ctx), allowance=rerank_allowance(ctx),
    )  # fmt: skip
    turn = await answer(svc, body.question, search, body.max_documents, unit)
    if turn.model is not None:
        ctx.extras[METERING_VARIANT] = CALLED.variant
    _notices(ctx, body, resolved, turn)
    result = turn.candidates.result
    return SingleEnvelope[AskData](
        data=rendered(body.question, turn),
        read_model_watermark=result.watermark,
        freshness=freshness(result.window_start, result.ingested_through, turn.generated_at),
        notices=ctx.notices.as_list(),
    )


ENTRY = EndpointEntry(
    endpoint_id=6,
    method="POST",
    path="/v1/ask",
    success_status=200,
    scope=Scope.ASK_QUERY,
    metering=(CALLED, NO_CALL),
    mcp_tool=None,  # ``ask_news`` is M4a.6's
    idempotent_post=True,
    request_model=AskRequestModel,
    response_model=SingleEnvelope[AskData],
    handler=ask,
    envelope=EnvelopeKind.SINGLE,
    carries_documents=True,
    summary="Ask a question about the news",
)
