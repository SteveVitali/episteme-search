"""REQ-C2-21 (Part 05 §5.10): no `sections` parameter on any endpoint, monitor or tool; `section` stays a nullable
metadata member. The rule is written over the whole registry and its document (``sections_violations``, part of the
start-up lint), so EP-01, EP-04, Ask and Monitors are covered as each registers. Planted here on fixture entries of
those four kinds.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from es.api.app import create_app
from es.api.envelope import EnvelopeKind, Freshness, SingleEnvelope
from es.api.openapi import sections_violations
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.wire import METADATA, NEVER
from es.ids import IdPrefix
from es.shell.admission import AdmissionContext
from tests.support.api import NOW, fixture_entries


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(json_schema_extra=NEVER)
    section: str | None = Field(json_schema_extra=METADATA)


async def _card(ctx: AdmissionContext) -> SingleEnvelope[Card]:
    freshness = Freshness(ingested_through=NOW, window_start=NOW)
    return SingleEnvelope[Card](data=Card(document_id="doc_x", section=None), read_model_watermark=1,
                                freshness=freshness, notices=[])  # fmt: skip


def _query(sections: bool) -> type[StrictModel]:
    members: dict[str, Any] = {"q": (str, Field(max_length=500))}
    if sections:
        members["sections"] = (list[str], Field(default_factory=list))
    from pydantic import create_model

    model: type[StrictModel] = create_model("SearchQuery", __base__=StrictModel, **members)
    return model


def _search(sections: bool) -> EndpointEntry:
    """EP-01's kind: a GET whose query could carry `sections`."""

    class SearchRequest(EndpointRequest):
        query: _query(sections)  # type: ignore[valid-type]

    first = Metering("first_page", Quota.SEARCH_DAILY, EndpointClass.LIVE_READ)
    return EndpointEntry(1, "GET", "/v1/search", 200, Scope.READ_DOCUMENTS, (first,), None, False, SearchRequest,
                         SingleEnvelope[Card], _card, EnvelopeKind.SINGLE, carries_documents=True)  # fmt: skip


def _similar(sections: bool) -> EndpointEntry:
    """EP-04's kind: a document path and a query."""

    class SimilarPath(StrictModel):
        document_id: TypedId(IdPrefix.DOCUMENT)  # type: ignore[valid-type]

    class SimilarRequest(EndpointRequest):
        path: SimilarPath
        query: _query(sections)  # type: ignore[valid-type]

    first = Metering("first_page", Quota.SEARCH_DAILY, EndpointClass.LIVE_READ)
    return EndpointEntry(4, "GET", "/v1/documents/{document_id}/similar", 200, Scope.READ_DOCUMENTS, (first,), None,
                         False, SimilarRequest, SingleEnvelope[Card], _card, EnvelopeKind.SINGLE,
                         carries_documents=True)  # fmt: skip


def _ask(sections: bool) -> EndpointEntry:
    """Ask's kind: a POST body."""
    members: dict[str, Any] = {"question": (str, Field(max_length=500))}
    if sections:
        members["sections"] = (list[str] | None, None)
    from pydantic import create_model

    body = create_model("AskBody", __base__=StrictModel, **members)

    class AskRequest(EndpointRequest):
        body: body  # type: ignore[valid-type]

    metering = (Metering("default", Quota.ASK_DAILY, EndpointClass.SYNTHESIS),)
    return EndpointEntry(6, "POST", "/v1/ask", 200, Scope.ASK_QUERY, metering, None, True, AskRequest,
                         SingleEnvelope[Card], _card, EnvelopeKind.SINGLE, carries_documents=True)  # fmt: skip


def _monitor(sections: bool) -> EndpointEntry:
    """A Monitor's kind: `sections` nested in the monitor's saved query."""
    from pydantic import create_model

    members: dict[str, Any] = {"q": (str, ...)}
    if sections:
        members["sections"] = (list[str], Field(default_factory=list))
    saved = create_model("MonitorSavedQuery", __base__=StrictModel, **members)
    body = create_model("MonitorCreate", __base__=StrictModel, name=(str, ...), query=(saved, ...))

    class CreateRequest(EndpointRequest):
        body: body  # type: ignore[valid-type]

    _, create, _ = fixture_entries()
    return EndpointEntry(8, "POST", "/v1/monitors", 201, Scope.WRITE_MONITORS, create.metering, None, True,
                         CreateRequest, create.response_model, create.handler, EnvelopeKind.SINGLE)  # fmt: skip


KINDS: list[tuple[str, Callable[[bool], EndpointEntry]]] = [
    ("EP-01", _search), ("EP-04", _similar), ("Ask", _ask), ("Monitor", _monitor),
]  # fmt: skip


@pytest.mark.parametrize("make", [m for _, m in KINDS], ids=[n for n, _ in KINDS])
def test_a_planted_sections_parameter_fails_and_its_absence_passes(make: Callable[[bool], EndpointEntry]) -> None:
    clean = create_app(registry=(make(False),))
    assert sections_violations(clean.openapi()) == []
    with pytest.raises(RuntimeError, match=r"a `sections` parameter or member \(§5\.10\)"):
        create_app(registry=(make(True),))


def test_the_production_registry_has_no_sections_parameter() -> None:
    assert sections_violations(create_app().openapi()) == []


@pytest.mark.parametrize(
    ("change", "nullable", "verbatim"),
    [(None, True, "metadata"), ("non-null", False, "metadata"), ("never", True, "never")],
)
def test_section_stays_a_nullable_metadata_member(change: str | None, nullable: bool, verbatim: str) -> None:
    doc = copy.deepcopy(create_app(registry=(_search(False),)).openapi())
    member = doc["components"]["schemas"]["Card"]["properties"]["section"]
    if change == "non-null":
        member.pop("anyOf")
        member["type"] = "string"
    elif change == "never":
        member["x-episteme-verbatim"] = "never"
    found = sections_violations(doc)
    assert (found == []) == (nullable and verbatim == "metadata"), found
