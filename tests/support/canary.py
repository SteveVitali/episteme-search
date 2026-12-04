"""The harness the canary suite (``tests/canary/``, spec §11.5.2) and the K4 conformance test (REQ-B1-15) share:

- ``ingest_canary_file`` runs ``canary.warc.gz`` (``tests/support/canary_pages.py``) through P1 to P6 on the fixture
  archive, with S4 in process and FakeVoyage, so every document canary class sits where the pipeline puts it;
- ``set_blurb_switch`` turns the blurb switch on or off through the audited write function, citing a fixture ruling
  (``TEST_RULINGS``: the committed register allows only ``false``, so a test can turn the switch on only this way);
- ``display_entries`` are fixture-only registry entries shaped as EP-02 (one ``Document``) and EP-03 (cards by id),
  whose handlers serve the fixture documents through the one projection (``es.api.projection``); they stand for the
  document surfaces until M2.1 registers them and never enter ``es.api.registry.REGISTRY``;
- ``classified_strings`` walks a response body beside its OpenAPI schema and yields every string with the verbatim
  class its member declares (§1.9.3), which K4 and the canary matrix read.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any
from uuid import UUID

import psycopg
from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import EnvelopeKind, Freshness, SingleEnvelope
from es.api.projection import Document, DocumentCard, load_cards, load_document, read_display_policy
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.wire import NEVER, VERBATIM
from es.config.policy import Ruling
from es.ids import IdPrefix
from es.ops.policy import set_policy
from es.shell.admission import AdmissionContext
from es.sources.ccnews.adapter import unit_of
from es.sources.ccnews.reader import parse_member
from es.sources.ccnews.records import RecordInput, from_capture
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import age_delta, ccnews_source, load_fixture_registry, run_embeds, run_source
from tests.support.warcgen import CANARY_FILES, FIXTURES, MANIFEST

__all__ = [
    "TEST_RULINGS",
    "canary_records",
    "classified_strings",
    "display_entries",
    "ingest_canary_file",
    "serve_canary_file",
    "set_blurb_switch",
    "set_policy_values",
]

# Fixture rulings: let a test move the ruled keys through the audited path (never in config/): the switch both ways,
# verbatim_guard_k to either edge of its range.
TEST_RULINGS = {
    "T-1": Ruling("T-1", "display_publisher_description", (True, False), "fixture: both switch states"),
    "T-2": Ruling("T-2", "verbatim_guard_k", (1, 10, 50), "fixture: the edges of k's range"),
}
_RULING_FOR = {r.key: r.ruling_id for r in TEST_RULINGS.values()}


def serve_canary_file(archive: FixtureServer) -> None:
    for name, path in CANARY_FILES.items():
        archive.put(path, (FIXTURES / "warc" / name).read_bytes())


async def ingest_canary_file(dsn: str, client: Any, fake: FakeVoyage) -> None:
    """P1 to P6 over ``canary.warc.gz``, then the embedding stage on ``fake``."""
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    await run_source(dsn, ccnews_source(client, delta=delta), unit_of(CANARY_FILES["canary.warc.gz"]))
    await run_embeds(dsn, fake)


def canary_records() -> list[RecordInput]:
    """Every response record of ``canary.warc.gz`` as the reader reads it, in file order."""
    name = "canary.warc.gz"
    data = (FIXTURES / "warc" / name).read_bytes()
    entries = json.loads((FIXTURES / MANIFEST).read_text())["files"][f"warc/{name}"]["records"]
    out = []
    for seq, entry in enumerate(e for e in entries if e["type"] == "response"):
        capture = parse_member(
            CANARY_FILES[name], entry["offset"], data[entry["offset"] : entry["offset"] + entry["length"]]
        )
        assert capture is not None, entry
        out.append(from_capture(capture, seq))
    return out


async def set_policy_values(dsn: str, values: Mapping[str, Any]) -> None:
    """Each key to its value through the audited write (a key already at its value is left alone)."""
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        for key, value in values.items():
            row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s", [key])).fetchone()
            if row is not None and type(row[0]) is type(value) and row[0] == value:
                continue
            await set_policy(
                conn, key, value, actor="test", reason="fixture: policy state", ruling=_RULING_FOR.get(key),
                rulings=TEST_RULINGS,
            )  # fmt: skip


async def set_blurb_switch(dsn: str, on: bool) -> None:
    """The blurb switch to ``on`` through the audited write."""
    await set_policy_values(dsn, {"display_publisher_description": on})


# ---- fixture document surfaces --------------------------------------------------------------------------------


class _DocPath(StrictModel):
    document_id: TypedId(IdPrefix.DOCUMENT)  # type: ignore[valid-type]


class _DocRequest(EndpointRequest):
    path: _DocPath


class _IdsQuery(StrictModel):
    ids: list[TypedId(IdPrefix.DOCUMENT)] = Field(min_length=1, max_length=100)  # type: ignore[valid-type]


class _IdsRequest(EndpointRequest):
    query: _IdsQuery


class DocumentCards(BaseModel):
    """A fixture list shape (EP-03's real envelope is M2.1's)."""

    model_config = ConfigDict(extra="forbid")
    documents: list[DocumentCard] = Field(json_schema_extra=NEVER)


def _parsed(ctx: AdmissionContext) -> Any:
    assert ctx.parsed is not None  # step 8 ran before the handler
    return ctx.parsed


def _id(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value).split("_", 1)[-1])


def display_entries(dsn: str) -> tuple[EndpointEntry, EndpointEntry]:
    """EP-02- and EP-03-shaped fixture entries over ``dsn`` (each request opens its own connection)."""

    async def one(ctx: AdmissionContext) -> SingleEnvelope[Document]:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            policy = await read_display_policy(conn)
            document = await load_document(conn, _id(_parsed(ctx).path.document_id), policy)
            freshness = await _freshness(conn)
        if document is None:
            from es.api.problems import not_found

            raise not_found()
        return SingleEnvelope[Document](data=document, read_model_watermark=1, freshness=freshness, notices=[])

    async def many(ctx: AdmissionContext) -> SingleEnvelope[DocumentCards]:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            policy = await read_display_policy(conn)
            cards = await load_cards(conn, [_id(i) for i in _parsed(ctx).query.ids], policy)
            freshness = await _freshness(conn)
        return SingleEnvelope[DocumentCards](
            data=DocumentCards(documents=cards), read_model_watermark=1, freshness=freshness, notices=[]
        )

    metering = (Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),)
    read = EndpointEntry(
        2, "GET", "/v1/documents/{document_id}", 200, Scope.READ_DOCUMENTS, metering, None, False, _DocRequest,
        SingleEnvelope[Document], one, EnvelopeKind.SINGLE, carries_documents=True,
    )  # fmt: skip
    listed = EndpointEntry(
        3, "GET", "/v1/documents", 200, Scope.READ_DOCUMENTS, metering, None, False, _IdsRequest,
        SingleEnvelope[DocumentCards], many, EnvelopeKind.SINGLE, carries_documents=True,
    )  # fmt: skip
    return read, listed


async def _freshness(conn: psycopg.AsyncConnection[Any]) -> Freshness:
    row = await (await conn.execute("SELECT now(), now() - (SELECT search_window())")).fetchone()
    assert row is not None
    return Freshness(ingested_through=row[0], window_start=row[1])


# ---- strings by verbatim class ----------------------------------------------------------------------------------


def _resolve(doc: Mapping[str, Any], node: Any) -> Any:
    while isinstance(node, dict) and isinstance(node.get("$ref"), str):
        target: Any = doc
        for token in node["$ref"][2:].split("/"):
            target = target[token]
        node = {**{k: v for k, v in node.items() if k != "$ref"}, **target}
    return node


def _branch(doc: Mapping[str, Any], node: Mapping[str, Any], value: Any) -> Mapping[str, Any]:
    """The branch of a union a non-null value takes (the projection's unions are ``X | null``)."""
    for key in ("anyOf", "oneOf"):
        branches = [_resolve(doc, b) for b in node.get(key, [])]
        live = [b for b in branches if b.get("type") != "null"]
        if live and value is not None:
            return {**{k: v for k, v in node.items() if k != key}, **live[0]}
    return node


def classified_strings(
    doc: Mapping[str, Any], method: str, path: str, status: int, body: Any
) -> Iterator[tuple[str, str, str]]:
    """Every string in ``body`` as ``(class, where, text)``: the class of the member that holds it (array items and
    map values inherit it). A member without a class reads ``never``, so the K4 check covers it."""
    responses = doc["paths"][path][method.lower()]["responses"]
    response = _resolve(doc, responses.get(str(status)) or responses[f"{str(status)[0]}XX"])
    schema = next(iter(response["content"].values()))["schema"]

    def walk(node: Any, value: Any, cls: str, where: str) -> Iterator[tuple[str, str, str]]:
        node = _branch(doc, _resolve(doc, node if isinstance(node, dict) else {}), value)
        if isinstance(value, str):
            yield cls, where, value
        elif isinstance(value, dict):
            members = node.get("properties", {})
            for key, item in value.items():
                member = members.get(key) or node.get("additionalProperties")
                member = _resolve(doc, member if isinstance(member, dict) else {})
                yield from walk(member, item, member.get(VERBATIM, cls) if key in members else cls, f"{where}.{key}")
        elif isinstance(value, list):
            for i, item in enumerate(value):
                yield from walk(node.get("items"), item, cls, f"{where}[{i}]")

    yield from walk(schema, body, "never", "")


def strings(found: Sequence[tuple[str, str, str]], *classes: str) -> list[str]:
    return [text for cls, _, text in found if cls in classes]
