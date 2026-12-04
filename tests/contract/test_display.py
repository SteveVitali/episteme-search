"""§11.5.1 row 4's content half and Part 02 §2.1's table (REQ-B2-01, REQ-B2-03, REQ-B2-37, REQ-B2-42; M1.3 AC-1 to
AC-3; M1.1b's ``test_verbatim.py`` holds the declaration half).

The schema test enumerates every response model of the application's OpenAPI document (the registry's, and the
projection's ``DocumentCard`` and ``Document`` behind the fixture document surfaces until M2.1 registers EP-02 and
EP-03) and fails on a member fed from the body, lede, passages or raw HTML; on a float array; on an image, thumbnail or
``og:image`` URL; and on a member of a projection model outside §2.1's table. Each case is planted and fails, and an
application whose model breaks a rule does not start; a response whose blurb the policy did not allow is withheld as
``contract-violation`` with the switch off and on.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from pydantic import Field

import es.api.projection
from es.api.app import create_app
from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.openapi import document_violations, response_fields
from es.api.projection import DISPLAY_MEMBERS, ELLIPSIS, Document, DocumentCard
from es.api.registry import REGISTRY, EndpointEntry
from es.api.wire import LINK, NEVER
from tests.fakes.voyage import FakeVoyage
from tests.pipeline.conftest import archive, client, sleeps, test_clock
from tests.support.api import client as api_client
from tests.support.api import fixture_keys
from tests.support.canary import display_entries, ingest_canary_file, serve_canary_file, set_policy_values
from tests.support.canary_pages import DESCRIPTION_SOURCE, SNIPPET, canary_pages
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import run

__all__ = ["archive", "client", "sleeps", "test_clock"]  # the pipeline layer's fixtures, used here


def _app_doc() -> tuple[dict[str, Any], tuple[EndpointEntry, ...]]:
    entries = (*REGISTRY, *display_entries("postgresql://unused"))
    return copy.deepcopy(create_app(registry=entries, keys=fixture_keys()).openapi()), entries


def test_every_response_model_is_enumerated_and_passes() -> None:
    doc, entries = _app_doc()
    owners = {owner for owner, _, _ in response_fields(doc)}
    assert set(DISPLAY_MEMBERS) <= owners  # every projection model, nested ones included
    assert {"Problem", "InvalidParam", "VersionItem", "OpenApiDocument"} <= owners  # and the registry's models
    assert document_violations(doc, entries) == []


def test_the_projection_models_hold_exactly_section_2_1_s_members() -> None:
    """REQ-B2-03: the members of every projection model in the document are §2.1's table, no more and no fewer."""
    doc, _ = _app_doc()
    by_owner: dict[str, set[str]] = {}
    for owner, name, _ in response_fields(doc):
        by_owner.setdefault(owner, set()).add(name)
    for model, members in DISPLAY_MEMBERS.items():
        if model in by_owner:
            assert by_owner[model] == members, model


def _plant(doc: dict[str, Any], model: str, name: str, member: dict[str, Any]) -> list[str]:
    doc["components"]["schemas"][model]["properties"][name] = member
    entries = (*REGISTRY, *display_entries("postgresql://unused"))
    return [f for f in document_violations(doc, entries) if f.startswith(f"{model}.{name}")]


@pytest.mark.parametrize("name", ["body", "lede", "passages", "highlights", "raw_html", "snippet", "full_text"])
def test_a_member_fed_from_the_body_fails(name: str) -> None:
    doc, _ = _app_doc()
    found = _plant(doc, "Document", name, {"type": "string", "x-episteme-verbatim": "never"})
    assert any("fed from the body" in f for f in found), found


@pytest.mark.parametrize(
    "member",
    [
        {"type": "array", "items": {"type": "number"}},
        {"anyOf": [{"type": "array", "items": {"type": "number"}}, {"type": "null"}]},
        {"type": "array", "items": {"anyOf": [{"type": "number"}, {"type": "null"}]}},
    ],
    ids=["array", "nullable-array", "nullable-items"],
)
def test_a_float_array_fails(member: dict[str, Any]) -> None:
    doc, _ = _app_doc()
    found = _plant(doc, "DocumentCard", "vector", {**member, "x-episteme-verbatim": "never"})
    assert any("float array" in f for f in found), found


def test_an_integer_array_is_not_a_vector() -> None:
    doc, _ = _app_doc()
    member = {"type": "array", "items": {"type": "integer"}, "x-episteme-verbatim": "never"}
    found = _plant(doc, "Problem", "codes", member)
    assert not any("float array" in f for f in found)


@pytest.mark.parametrize("name", ["image_url", "thumbnail", "og_image", "thumbnail_url", "lead_photo"])
def test_an_image_url_fails(name: str) -> None:
    doc, _ = _app_doc()
    found = _plant(doc, "DocumentCard", name, {"type": "string", "format": "uri", "x-episteme-verbatim": "link"})
    assert any("image" in f for f in found), found
    assert any("class link outside" in f for f in found), found


def test_a_member_outside_the_table_fails_and_a_text_class_outside_the_catalog_fails() -> None:
    doc, _ = _app_doc()
    found = _plant(doc, "DocumentCard", "kicker", {"type": "string", "x-episteme-verbatim": "never"})
    assert found == ["DocumentCard.kicker: a member outside §2.1's table"]
    doc, _ = _app_doc()
    found = _plant(doc, "Problem", "headline_text", {"type": "string", "x-episteme-verbatim": "metadata"})
    assert any("class metadata outside §1.9.4's catalog" in f for f in found), found


class LeakyCard(DocumentCard):
    """A projection model that grew a body member: the application refuses to start (§2.1 "Failure", at build)."""

    body: str = Field(json_schema_extra=NEVER)


class ImageCard(DocumentCard):
    image_url: str = Field(json_schema_extra=LINK)


@pytest.mark.parametrize("model", [LeakyCard, ImageCard])
def test_an_application_whose_response_model_breaks_the_rules_does_not_start(model: type[DocumentCard]) -> None:
    _, entries = _app_doc()
    read = entries[-2]
    envelope = SingleEnvelope[model]  # type: ignore[valid-type]
    broken = EndpointEntry(
        read.endpoint_id, read.method, read.path, read.success_status, read.scope, read.metering, read.mcp_tool,
        read.idempotent_post, read.request_model, envelope, read.handler, EnvelopeKind.SINGLE,
        carries_documents=True,
    )  # fmt: skip
    with pytest.raises(RuntimeError, match="the OpenAPI document breaks its rules"):
        create_app(registry=(*REGISTRY, broken), keys=fixture_keys())


def test_document_extends_the_card_with_section_1_9_1_s_members() -> None:
    assert set(Document.model_fields) - set(DocumentCard.model_fields) == {
        "modified_at", "indexed_at", "window_expires_at", "word_count",
    }  # fmt: skip


@pytest.mark.parametrize("switch", [False, True], ids=["switch-off", "switch-on"])
def test_a_blurb_the_policy_did_not_allow_is_withheld_as_contract_violation(
    db: Database, archive: FixtureServer, client: Any, monkeypatch: pytest.MonkeyPatch, switch: bool
) -> None:
    """§2.1 "Failure": a projection that let a description through while the switch is off (or past the cap while it
    is on) answers 500 ``contract-violation``, never the description. The fault is planted in the blurb function."""
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    run(set_policy_values(db.dsn, {"display_publisher_description": switch, "blurb_cap_chars": 50}))
    app = create_app(registry=(*REGISTRY, *display_entries(db.dsn)), keys=fixture_keys())
    c = api_client(app)
    ids = [d["document_id"] for d in c.get("/v1/documents", params={"ids": _ids(db)}).json()["data"]["documents"]]
    assert ids and c.get(f"/v1/documents/{ids[0]}").status_code == 200
    monkeypatch.setattr(es.api.projection, "blurb", lambda description, **_: "x" * 80 if switch else "leaked")
    for response in (c.get(f"/v1/documents/{ids[0]}"), c.get("/v1/documents", params={"ids": ",".join(ids)})):
        assert response.status_code == 500
        assert response.json()["type"].endswith("/contract-violation")
        assert "leaked" not in response.text and "x" * 80 not in response.text


def _ids(db: Database) -> str:
    with db.connect() as conn:
        return ",".join(f"doc_{r[0]}" for r in conn.execute("SELECT document_id FROM listable_documents").fetchall())


def _blurbs(c: Any, ids: str) -> dict[str, Any]:
    response = c.get("/v1/documents", params={"ids": ids})
    assert response.status_code == 200, response.text
    cards = response.json()["data"]["documents"]
    assert all("publisher_blurb" in card for card in cards)  # null while off, never absent
    return {card["url"].rsplit("/", 1)[-1]: card["publisher_blurb"] for card in cards}


def _cut_of(blurb: str, description: str, limit: int) -> bool:
    """``blurb`` is ``description`` cut at a word boundary within ``limit``, the ellipsis inside it."""
    kept = blurb.removesuffix(ELLIPSIS)
    return blurb.endswith(ELLIPSIS) and len(blurb) <= limit and description.startswith(kept) and (
        description[len(kept)].isspace() or description[len(kept)] in ",;:-"
    )  # fmt: skip


def test_each_description_source_and_snippet_directive_reaches_the_blurb(
    db: Database, archive: FixtureServer, client: Any
) -> None:
    """AC-5 end to end (REQ-B2-06, §2.3): the stored description of each source and the page's snippet directive (meta
    robots or ``X-Robots-Tag``) decide each document's blurb through the projection's one read; the outlet's
    ``blurb_off`` withholds every blurb of that outlet."""
    serve_canary_file(archive)
    run(ingest_canary_file(db.dsn, client, FakeVoyage()))
    c = api_client(create_app(registry=(*REGISTRY, *display_entries(db.dsn)), keys=fixture_keys()))
    ids = _ids(db)
    assert set(_blurbs(c, ids).values()) == {None}  # the shipped default: the switch off
    run(set_policy_values(db.dsn, {"display_publisher_description": True}))
    shown = _blurbs(c, ids)
    pages = {p.key: p for p in canary_pages()}
    for key, source in DESCRIPTION_SOURCE.items():  # JSON-LD, then OpenGraph, then the meta; none shows nothing
        assert shown[key] == (pages[key].description if source else None), key
        assert "outranked" not in (shown[key] or "")
    assert shown["disp-nosnippet"] is None and shown["disp-max0"] is None
    assert shown["disp-unlimited"] == pages["disp-unlimited"].description
    for key in ("disp-max40", "disp-header25"):
        limit = SNIPPET[key]
        assert limit is not None and shown[key] is not None
        assert _cut_of(shown[key], pages[key].description, limit), (key, shown[key])
    flagged = run(_flag_blurb_off(db, "gazette.example"))
    assert flagged.documents_reresolved > 0
    after = _blurbs(c, ids)
    for key, page in pages.items():
        if page.url.startswith("https://gazette.example/"):
            assert after[key] is None, key
        else:
            assert after[key] == shown[key], key  # other outlets are untouched


async def _flag_blurb_off(db: Database, domain: str) -> Any:
    from es.registry.flags import set_outlet_flag
    from tests.db.jobs import connect

    async with await connect(db.dsn_as("es_api")) as conn:
        return await set_outlet_flag(conn, domain, "blurb_off", True, actor="test", reason="fixture")
