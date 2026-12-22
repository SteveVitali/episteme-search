"""EP-05 ``POST /v1/documents/{document_id}/summary`` (spec Part 01 §1.11.1; Part 06 §6.8, §6.10, §6.12; Part 08 §8.6;
REQ-B1-25, REQ-B1-17, REQ-B1-18, REQ-B2-33, REQ-C4-14, REQ-C4-32; I-1, I-2, I-9, I-11).

The request has no members: the body is empty or ``{}``. ``es.llm.summarize.summarize`` finds or generates the summary;
the handler charges and renders it.

**Quota.** The entry has two metering variants and no ``variant_of``. A hit takes one ``read_daily`` unit, also after a
wait for another request's generation. A generation takes one ``summary_daily`` unit before it claims the row. A
problem gives it back and writes no usage event, with one exception: a 409 that this request's own paid call produced
keeps the unit and writes its event (``Outcome.PAID_CONFLICT``). A negative answer from the cache charges nothing.

**Labels.** ``summary`` is the member every document card shows (``es.api.summaries.rendered``): ``ai_generated``, the
model that served it, and provenance derived from the document. EP-05 is the only way a summary comes to exist.
"""

from __future__ import annotations

from typing import Final, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.problems import ProblemError
from es.api.projection import Summary
from es.api.registry import METERING_VARIANT, EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.documents import DocumentPath
from es.api.routes.search import caller_of
from es.api.services import services, unavailable
from es.api.strict import EndpointRequest, StrictModel
from es.api.summaries import rendered
from es.api.wire import NEVER
from es.ids import IdPrefix, format_id
from es.shell.admission import AdmissionContext

__all__ = ["ENTRY", "SummaryData", "SummaryRequest"]

GENERATED: Final = Metering("generated", Quota.SUMMARY_DAILY, EndpointClass.SYNTHESIS)
HIT: Final = Metering("hit", Quota.READ_DAILY, EndpointClass.LIVE_READ)

_DETAILS: Final = {
    "ai_input_denied": "The publisher does not allow AI use of this document.",
    "text_unavailable": "Only a teaser of this document is stored.",
    "not_summarizable": "The text of this document cannot be summarized.",
    "quality_gate_failed": "No summary of this document passed the quality checks.",
}


class SummaryBody(StrictModel):
    """``{}``."""


class SummaryRequest(EndpointRequest):
    path: DocumentPath
    body: SummaryBody | None = None


class SummaryData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(json_schema_extra=NEVER)
    summary: Summary = Field(json_schema_extra=NEVER)
    cache: Literal["hit", "generated"] = Field(json_schema_extra=NEVER)


async def summary(ctx: AdmissionContext) -> SingleEnvelope[SummaryData]:
    # Imported here: the shell reads the registry's types, and the registry imports this module; the worker imports the
    # registry too, and not the Claude SDK, which a generation needs.
    from es.llm.summarize import Refused, summarize  # noqa: PLC0415
    from es.shell.generation import generation_unit  # noqa: PLC0415
    from es.shell.metering import Outcome, meter_state  # noqa: PLC0415

    requested = ctx.parsed.path.document_id  # type: ignore[union-attr]
    svc, unit = services(ctx), generation_unit(ctx, Quota.SUMMARY_DAILY)
    ctx.extras[METERING_VARIANT] = GENERATED.variant
    try:
        found = await summarize(svc, requested, unit, caller_of(ctx), ctx.notices)
        if isinstance(found, Refused):
            state = meter_state(ctx)
            if found.paid and state is not None:
                state.select(Outcome.PAID_CONFLICT)
            raise ProblemError("summary-not-available", _DETAILS[found.reason], extensions={"reason": found.reason})
        if not found.generated:
            ctx.extras[METERING_VARIANT] = HIT.variant
            await unit.metering.charge(ctx, Quota.READ_DAILY)
    except psycopg.Error as exc:
        raise unavailable() from exc
    shown = rendered(found.row)
    if shown is None:
        raise RuntimeError("a ready summary without its text or its time")
    return SingleEnvelope[SummaryData](
        data=SummaryData(
            document_id=format_id(IdPrefix.DOCUMENT, found.row.document_id),
            summary=shown,
            cache="generated" if found.generated else "hit",
        ),
        read_model_watermark=found.watermark,
        notices=ctx.notices.as_list(),
    )


ENTRY = EndpointEntry(
    endpoint_id=5,
    method="POST",
    path="/v1/documents/{document_id}/summary",
    success_status=200,
    scope=Scope.SUMMARIZE_DOCUMENTS,
    metering=(GENERATED, HIT),
    mcp_tool="summarize_document",
    idempotent_post=True,
    request_model=SummaryRequest,
    response_model=SingleEnvelope[SummaryData],
    handler=summary,
    envelope=EnvelopeKind.SINGLE,
    summary="Summarize one document",
)
