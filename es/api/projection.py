"""The one display projection (spec Part 02 §2.1, §2.3; Part 01 §1.9; REQ-B2-01, REQ-B2-03, REQ-B2-06, REQ-B2-37,
REQ-B2-42, REQ-B1-15, REQ-B1-16, REQ-A3-11).

Documents reach the outside world only through this module: one read of ``listable_documents`` (Part 03 §3.5.4) and
one set of response models, ``DocumentCard`` and ``Document``, shared by REST, SSE, MCP, webhook payloads, the console
and problem bodies. No model has a member that could carry a body, a lede, passages, raw HTML, an image URL or a
vector; each member declares exactly one verbatim class of §1.9.3.

- ``blurb`` is §2.3's display function. The switch ``display_publisher_description`` is read from ``policy_config``
  at request time (``read_display_policy``) and ships off, so ``publisher_blurb`` is null and present (REQ-B1-16).
- ``display_check`` is the response check ``create_app`` installs: a document object whose blurb the request's own
  policy read did not allow, or whose summary contradicts its ``summary_status`` (§1.9.2), withholds the response as
  ``contract-violation``. A request that read no policy may show no blurb (fail closed).
- ``display_schema_violations`` is the schema half (§11.5.1 row 4, REQ-B2-03): over every response member of the
  OpenAPI document it refuses a member named for body text, a float array, an image URL, a ``link`` member other than
  a URL, a ``metadata`` or ``publisher_blurb`` member outside §1.9.4's catalog, and a member of a projection model
  outside §2.1's table. ``es.api.openapi.document_violations`` runs it at start-up and in the contract suite.

The summary cache read is M2.1's (the one validity read): until then no summary is ``available``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from es.api.wire import (
    GENERATED,
    LINK,
    METADATA,
    NEVER,
    PUBLISHER_BLURB,
    VERBATIM,
    CrawlTime,
    GenerationTime,
    IndexTime,
    PublisherTime,
    Verbatim,
    WindowTime,
    open_set,
)
from es.ids import IdPrefix, format_id

__all__ = [
    "BLURB_CAP_MAX",
    "COPIES_MAX",
    "DISPLAY_MEMBERS",
    "DisplayPolicy",
    "Document",
    "DocumentCard",
    "Provenance",
    "SourceRef",
    "Summary",
    "blurb",
    "display_check",
    "display_schema_violations",
    "load_cards",
    "load_document",
    "read_display_policy",
]

BLURB_CAP_MAX = 300  # §2.3: the declared description is stored cut to 300 characters; a larger cap is refused
COPIES_MAX = 20  # §1.9.1: `syndication.copies`, at most 20
ELLIPSIS = "…"
_TRAILING = ",;:-\u2013\u2014"  # punctuation left dangling before the ellipsis: comma, colon, hyphen, en and em dash


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(_Wire):
    source_id: str = Field(json_schema_extra=NEVER)
    name: str = Field(json_schema_extra=METADATA)
    domain: str = Field(json_schema_extra=NEVER)  # registrable, lowercase


class LogicalRef(_Wire):
    logical_id: str = Field(json_schema_extra=NEVER)


class _ProvenanceBase(_Wire):
    """Episteme's seven members, unchanged (§1.9.1)."""

    source_id: str | None = Field(json_schema_extra=NEVER)
    source_version: int | None = Field(json_schema_extra=NEVER)  # always null here
    derivation: Literal["observed", "extracted", "resolved", "inferred", "generated"] = Field(json_schema_extra=NEVER)
    method_kind: Literal["llm", "deterministic", "classical_ml", "human", "statistical"] = Field(
        json_schema_extra=NEVER
    )
    derived_from: list[LogicalRef] = Field(json_schema_extra=NEVER)
    citation_verdict: str | None = Field(json_schema_extra=NEVER)


class Provenance(_ProvenanceBase):
    """A document's provenance: ``retrieved_at`` is its ``crawled_at`` (the crawl clock, §1.5.2)."""

    retrieved_at: CrawlTime | None = Field(json_schema_extra=NEVER)


class SummaryProvenance(_ProvenanceBase):
    """Generated text's provenance: the same seven members, ``retrieved_at`` on the generation clock (§1.5.2)."""

    retrieved_at: GenerationTime | None = Field(json_schema_extra=NEVER)


class Summary(_Wire):
    text: str = Field(json_schema_extra=GENERATED)  # passed the guard of §2.2 before any cache (M3.7)
    generated_at: GenerationTime = Field(json_schema_extra=NEVER)
    ai_generated: Literal[True] = Field(json_schema_extra=NEVER)
    model: str = Field(json_schema_extra=NEVER)
    provenance: SummaryProvenance = Field(json_schema_extra=NEVER)


class Rights(_Wire):
    ai_input: Literal["allow", "deny"] = Field(json_schema_extra=NEVER)  # the effective value (§2.5)


class Syndication(_Wire):
    group_id: str = Field(json_schema_extra=NEVER)
    copy_count: int = Field(ge=1, json_schema_extra=NEVER)


class Copy(_Wire):
    document_id: str = Field(json_schema_extra=NEVER)
    url: str = Field(json_schema_extra=LINK)
    source: SourceRef = Field(json_schema_extra=NEVER)


class DocumentSyndication(Syndication):
    copies: list[Copy] = Field(max_length=COPIES_MAX, json_schema_extra=NEVER)


SummaryStatus = Literal["available", "not_generated", "ai_input_denied", "text_unavailable"]
DateBasis = Annotated[str, open_set(("metadata", "url", "crawl"))]


class DocumentCard(_Wire):
    document_id: str = Field(json_schema_extra=NEVER)
    url: str = Field(json_schema_extra=LINK)
    title: str = Field(max_length=300, json_schema_extra=METADATA)
    source: SourceRef = Field(json_schema_extra=NEVER)
    published_at: PublisherTime = Field(json_schema_extra=NEVER)
    published_at_basis: DateBasis = Field(json_schema_extra=NEVER)
    crawled_at: CrawlTime = Field(json_schema_extra=NEVER)
    authors: list[str] = Field(json_schema_extra=METADATA)
    section: str | None = Field(json_schema_extra=METADATA)
    language: str = Field(json_schema_extra=NEVER)
    publisher_blurb: str | None = Field(max_length=BLURB_CAP_MAX, json_schema_extra=PUBLISHER_BLURB)
    summary: Summary | None = Field(json_schema_extra=NEVER)
    summary_status: SummaryStatus = Field(json_schema_extra=NEVER)
    syndication: Syndication | None = Field(json_schema_extra=NEVER)
    rights: Rights = Field(json_schema_extra=NEVER)
    provenance: Provenance = Field(json_schema_extra=NEVER)


class Document(DocumentCard):
    modified_at: PublisherTime | None = Field(json_schema_extra=NEVER)
    indexed_at: IndexTime = Field(json_schema_extra=NEVER)
    window_expires_at: WindowTime = Field(json_schema_extra=NEVER)
    word_count: int = Field(ge=0, json_schema_extra=NEVER)
    syndication: DocumentSyndication | None = Field(json_schema_extra=NEVER)


# §2.1's table as member names, per projection model (§1.9.1's members): the contract test and the start-up lint
# refuse any other member of these models (REQ-B2-03). A later surface adds a model here with the members §1.9 gives.
DISPLAY_MEMBERS: Mapping[str, frozenset[str]] = {
    "SourceRef": frozenset({"source_id", "name", "domain"}),
    "LogicalRef": frozenset({"logical_id"}),
    **dict.fromkeys(
        ("Provenance", "SummaryProvenance"),
        frozenset({"source_id", "source_version", "retrieved_at", "derivation", "method_kind", "derived_from",
                   "citation_verdict"}),
    ),
    "Summary": frozenset({"text", "generated_at", "ai_generated", "model", "provenance"}),
    "Rights": frozenset({"ai_input"}),
    "Syndication": frozenset({"group_id", "copy_count"}),
    "DocumentSyndication": frozenset({"group_id", "copy_count", "copies"}),
    "Copy": frozenset({"document_id", "url", "source"}),
    "DocumentCard": frozenset(
        {
            "document_id", "url", "title", "source", "published_at", "published_at_basis", "crawled_at", "authors",
            "section", "language", "publisher_blurb", "summary", "summary_status", "syndication", "rights",
            "provenance",
        }
    ),
    "Document": frozenset(
        {
            "document_id", "url", "title", "source", "published_at", "published_at_basis", "crawled_at", "authors",
            "section", "language", "publisher_blurb", "summary", "summary_status", "syndication", "rights",
            "provenance", "modified_at", "indexed_at", "window_expires_at", "word_count",
        }
    ),
    # EP-01's hit (M1.6b): DocumentCard & {rank, score} (§1.9.1).
    "SearchHit": frozenset(
        {
            "document_id", "url", "title", "source", "published_at", "published_at_basis", "crawled_at", "authors",
            "section", "language", "publisher_blurb", "summary", "summary_status", "syndication", "rights",
            "provenance", "rank", "score",
        }
    ),
    # EP-06's pack member (M3.5): DocumentCard & {cited} (§1.11.2).
    "AskDocument": frozenset(
        {
            "document_id", "url", "title", "source", "published_at", "published_at_basis", "crawled_at", "authors",
            "section", "language", "publisher_blurb", "summary", "summary_status", "syndication", "rights",
            "provenance", "cited",
        }
    ),
}  # fmt: skip


# ---- the blurb (§2.3) ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DisplayPolicy:
    """The two ``policy_config`` keys the display reads, at request time."""

    display_publisher_description: bool
    blurb_cap_chars: int


OFF = DisplayPolicy(display_publisher_description=False, blurb_cap_chars=0)


def _cut(text: str, cap: int) -> str | None:
    """``text`` cut to ``cap`` characters at a word boundary, the ellipsis included in the cap; None if nothing is
    left."""
    text = text.strip()
    if len(text) <= cap:
        return text or None
    room = cap - len(ELLIPSIS)
    if room <= 0:
        return None
    head = text[:room]
    if not text[room].isspace() and not head[-1].isspace():  # the cut falls inside a word: drop that word
        head = head.rsplit(None, 1)[0] if any(c.isspace() for c in head) else ""
    head = head.rstrip().rstrip(_TRAILING).rstrip()
    return f"{head}{ELLIPSIS}" if head else None


def blurb(
    description: str | None, *, blurb_off: bool, blurb_allowed: bool, blurb_max_chars: int | None, cfg: DisplayPolicy
) -> str | None:
    """§2.3's ``blurb(doc, outlet, cfg)``: null while the switch is off, without a description, under an outlet's or a
    document's off switch, or under ``nosnippet``; otherwise the description cut to the smaller of the configured cap
    and the page's ``max-snippet`` (a null ``blurb_max_chars`` sets no limit)."""
    if not cfg.display_publisher_description:
        return None
    if description is None or blurb_off or not blurb_allowed:
        return None
    cap = min(cfg.blurb_cap_chars, BLURB_CAP_MAX)
    if blurb_max_chars is not None:
        cap = min(cap, blurb_max_chars)
    if cap <= 0:
        return None
    return _cut(description, cap)


_policy_read: ContextVar[DisplayPolicy | None] = ContextVar("es_display_policy", default=None)


async def read_display_policy(conn: psycopg.AsyncConnection[Any]) -> DisplayPolicy:
    """The switch and the cap from ``policy_config`` now (the keys are read at request time, §2.3). A missing or
    malformed key reads as off (fail closed). The value is remembered for this request's ``display_check``."""
    rows = await (
        await conn.execute(
            "SELECT key, value FROM policy_config WHERE key IN ('display_publisher_description', 'blurb_cap_chars')"
        )
    ).fetchall()
    values = dict(rows)
    on, cap = values.get("display_publisher_description"), values.get("blurb_cap_chars")
    policy = OFF
    if isinstance(on, bool) and isinstance(cap, int) and not isinstance(cap, bool):
        policy = DisplayPolicy(on, cap)
    _policy_read.set(policy)
    return policy


# ---- the one read of listable_documents (Part 03 §3.5.4) ----------------------------------------------------------

_CARDS = """
SELECT d.document_id, d.url, d.title, d.authors, d.section, d.language, d.published_at,
       d.published_at_basis::text AS published_at_basis, d.crawled_at, d.modified_at, d.indexed_at,
       d.window_expires_at, d.word_count, d.content_class::text AS content_class, d.ai_input::text AS ai_input,
       d.publisher_description, d.blurb_allowed, d.blurb_max_chars, d.syndication_group_id,
       o.outlet_id, o.name AS outlet_name, o.domain, o.blurb_off,
       (SELECT count(*) FROM listable_documents g
         WHERE g.syndication_group_id = d.syndication_group_id)::integer AS copy_count
  FROM listable_documents d JOIN outlets o USING (outlet_id)
 WHERE d.document_id = ANY (%s)
"""
_COPIES = """
SELECT c.document_id, c.url, o.outlet_id, o.name AS outlet_name, o.domain
  FROM listable_documents c JOIN outlets o USING (outlet_id)
 WHERE c.syndication_group_id = %s AND c.document_id <> %s
 ORDER BY c.published_at, c.document_id LIMIT %s
"""


def _source(row: Mapping[str, Any]) -> SourceRef:
    return SourceRef(
        source_id=format_id(IdPrefix.SOURCE, row["outlet_id"]), name=row["outlet_name"], domain=row["domain"]
    )


def _summary_status(row: Mapping[str, Any], summary: Summary | None) -> SummaryStatus:
    """§1.9.2: the first that holds."""
    if row["ai_input"] == "deny":
        return "ai_input_denied"
    if row["content_class"] == "teaser_only":
        return "text_unavailable"
    return "available" if summary is not None else "not_generated"


def _card_members(row: Mapping[str, Any], cfg: DisplayPolicy, summary: Summary | None) -> dict[str, Any]:
    status = _summary_status(row, summary)
    group = row["syndication_group_id"]
    shown = blurb(
        row["publisher_description"], blurb_off=row["blurb_off"], blurb_allowed=row["blurb_allowed"],
        blurb_max_chars=row["blurb_max_chars"], cfg=cfg,
    )  # fmt: skip
    provenance = Provenance(
        source_id=format_id(IdPrefix.SOURCE, row["outlet_id"]), source_version=None, retrieved_at=row["crawled_at"],
        derivation="extracted", method_kind="deterministic", derived_from=[], citation_verdict=None,
    )  # fmt: skip
    return {
        "document_id": format_id(IdPrefix.DOCUMENT, row["document_id"]),
        "url": row["url"],
        "title": row["title"],
        "source": _source(row),
        "published_at": row["published_at"],
        "published_at_basis": row["published_at_basis"],
        "crawled_at": row["crawled_at"],
        "authors": list(row["authors"] or ()),
        "section": row["section"],
        "language": row["language"],
        "publisher_blurb": shown,
        "summary": summary if status == "available" else None,
        "summary_status": status,
        "syndication": None
        if group is None
        else {"group_id": format_id(IdPrefix.SYNDICATION_GROUP, group), "copy_count": row["copy_count"]},
        "rights": Rights(ai_input=row["ai_input"]),
        "provenance": provenance,
    }


async def _rows(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> dict[UUID, dict[str, Any]]:
    async with conn.cursor(row_factory=dict_row) as cur:
        rows = await (await cur.execute(_CARDS, [list(ids)])).fetchall()
    return {r["document_id"]: r for r in rows}


async def load_cards(
    conn: psycopg.AsyncConnection[Any],
    ids: Sequence[UUID],
    cfg: DisplayPolicy,
    summaries: Mapping[UUID, Summary] | None = None,
) -> list[DocumentCard]:
    """The listable documents among ``ids`` as cards, in the order given (an id that is not listable is left out).
    ``summaries`` holds the valid cache rows (M2.1's validity read)."""
    rows = await _rows(conn, ids)
    found = (rows[i] for i in ids if i in rows)
    return [DocumentCard(**_card_members(r, cfg, (summaries or {}).get(r["document_id"]))) for r in found]


async def load_document(
    conn: psycopg.AsyncConnection[Any], document_id: UUID, cfg: DisplayPolicy, summary: Summary | None = None
) -> Document | None:
    """One listable document with its §1.9.1 ``Document`` members and at most 20 copies, or None."""
    row = (await _rows(conn, [document_id])).get(document_id)
    if row is None:
        return None
    members = _card_members(row, cfg, summary)
    if row["syndication_group_id"] is not None:
        async with conn.cursor(row_factory=dict_row) as cur:
            copies = await (
                await cur.execute(_COPIES, [row["syndication_group_id"], document_id, COPIES_MAX])
            ).fetchall()
        members["syndication"] |= {
            "copies": [
                Copy(document_id=format_id(IdPrefix.DOCUMENT, c["document_id"]), url=c["url"], source=_source(c))
                for c in copies
            ]
        }
    return Document(
        **members, modified_at=row["modified_at"], indexed_at=row["indexed_at"],
        window_expires_at=row["window_expires_at"], word_count=row["word_count"],
    )  # fmt: skip


# ---- the response check (contract-violation) ----------------------------------------------------------------------


def _document_objects(node: Any, path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every rendered document card in a body, at any depth: an object with a ``publisher_blurb`` member and a string
    ``document_id`` (a schema that merely describes the members, as EP-17's document does, holds objects there)."""
    if isinstance(node, dict):
        if "publisher_blurb" in node and isinstance(node.get("document_id"), str):
            yield path, node
        for key, value in node.items():
            yield from _document_objects(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _document_objects(value, f"{path}[{i}]")


def display_check(entry: Any, body: dict[str, Any]) -> list[str]:
    """§2.1 "Failure" for the display rules a schema cannot state: a blurb only when this request read the switch on,
    within the cap it read; ``summary`` non-null exactly when ``summary_status`` is ``available`` and never for a
    document that denies AI input (§1.9.2). ``entry`` is the registry entry (unused: the rules hold everywhere)."""
    policy = _policy_read.get()
    found: list[str] = []
    for path, doc in _document_objects(body):
        shown = doc.get("publisher_blurb")
        if shown is not None:
            if policy is None or not policy.display_publisher_description:
                found.append(f"display: {path}.publisher_blurb is set while the switch is off")
            elif len(shown) > min(policy.blurb_cap_chars, BLURB_CAP_MAX):
                found.append(f"display: {path}.publisher_blurb exceeds the cap")
        status, rights = doc.get("summary_status"), doc.get("rights") or {}
        if (doc.get("summary") is not None) != (status == "available"):
            found.append(f"display: {path}.summary does not match summary_status")
        if rights.get("ai_input") == "deny" and status != "ai_input_denied":
            found.append(f"display: {path}: a document denying AI input is not ai_input_denied")
    return found


# ---- the schema lint (§11.5.1 row 4; REQ-B2-01, -03, -37, -42) ---------------------------------------------------

# A member named for article text: the body, a lede, passages, highlights, snippets or raw HTML (§2.1 "never").
_BODY_NAME = re.compile(
    r"^(body|bodies|lede|ledes|passages?|highlights?|snippets?|excerpts?|html|raw_html|full_?text|article_text|"
    r"content_text|paragraphs?)$|_(body|lede|html|snippet|passage|excerpt|paragraphs?)$"
)
# An image, thumbnail or og:image URL (REQ-B2-42), whatever its class.
_IMAGE_NAME = re.compile(
    r"(^|_)(images?|thumbnails?|thumbs?|photos?|pictures?|logos?|icons?|favicons?|og)(_|$)|og:image"
)
# §1.9.4: the members that may hold publisher text or a link, by class.
_CLASS_MEMBERS: Mapping[str, frozenset[str]] = {
    Verbatim.METADATA.value: frozenset({"title", "authors", "section", "name"}),
    Verbatim.PUBLISHER_BLURB.value: frozenset({"publisher_blurb"}),
    Verbatim.LINK.value: frozenset({"url"}),
}


def _is_number(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    kinds = node.get("type")
    if kinds == "number" or (isinstance(kinds, list) and "number" in kinds):
        return True
    return any(_is_number(b) for key in ("anyOf", "oneOf", "allOf") for b in node.get(key, []))


def display_schema_violations(
    fields: Iterator[tuple[str, str, dict[str, Any]]], nodes: Iterator[tuple[str, dict[str, Any]]]
) -> list[str]:
    """Row 4's content half over ``fields`` (every response member: owner, name, member schema) and ``nodes`` (every
    response schema node, at any depth; ``es.api.openapi.response_fields`` and ``response_schema_nodes``)."""
    found: list[str] = []
    for owner, name, member in fields:
        where, cls = f"{owner}.{name}", member.get(VERBATIM)
        if _BODY_NAME.search(name):
            found.append(f"{where}: a member fed from the body (§2.1: never)")
        if _IMAGE_NAME.search(name.lower()):
            found.append(f"{where}: an image, thumbnail or og:image member (§2.1: never; REQ-B2-42)")
        allowed = _CLASS_MEMBERS.get(str(cls))
        if allowed is not None and name not in allowed:
            found.append(f"{where}: class {cls} outside §1.9.4's catalog ({sorted(allowed)})")
        table = DISPLAY_MEMBERS.get(owner)
        if table is not None and name not in table:
            found.append(f"{where}: a member outside §2.1's table")
    for where, node in nodes:
        if node.get("type") == "array" and _is_number(node.get("items")):
            found.append(f"{where}: a float array (§2.1: no vector; REQ-B2-37)")
    return found
