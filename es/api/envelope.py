"""Envelopes, freshness and notices of Part 01 §1.6.1 to §1.6.3 (REQ-B1-09).

Three shapes, chosen by the registry entry's ``envelope`` member:

- ``single``: ``{data, read_model_watermark, freshness?, notices}``;
- ``list``: a Relay connection in snake_case, ``{edges, page_info, read_model_watermark, freshness?, notices}``;
- ``public``: no snapshot envelope, for EP-16 (``{data}``, §1.4.5) and EP-17 (the OpenAPI document itself, §1.4.6),
  which read no snapshot (ADR-011, ADR-012).

``read_model_watermark`` is supplied by the caller (its source is the ingest clock read in the request's snapshot,
M1.6a). ``freshness`` is present exactly on the endpoints that carry documents. ``Notices`` merges every cause of one
code into one entry, so each code appears at most once; a notice never changes the status code. Every member declares
its verbatim class and every timestamp its clock (``es.api.wire``).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from es.api.wire import NEVER, CrawlTime, WindowTime, open_set

__all__ = [
    "NOTICE_CODES",
    "Connection",
    "Edge",
    "EnvelopeKind",
    "Freshness",
    "Notice",
    "NoticeCode",
    "Notices",
    "PageInfo",
    "PublicEnvelope",
    "SingleEnvelope",
    "envelope_violations",
]


class EnvelopeKind(StrEnum):
    SINGLE = "single"
    LIST = "list"
    PUBLIC = "public"


# §1.6.3's table, in its order. An open set: a later ticket adds a code here and to the snapshot (§11.5.1 row 5).
NOTICE_CODES: tuple[str, ...] = (
    "retrieval-degraded",
    "rerank-skipped",
    "unknown-source",
    "window-clamped",
    "ids-not-found",
    "document-merged",
    "ai-input-excluded",
    "teaser-only-excluded",
    "monitor-preview",
    "monitor-match-cap-reached",
    "credential-rotating",
    "credential-expiring",
    "terms-update",
    "service-notice",
)

# A notice code on the wire: §1.6.3's open set (§1.4.4), documented as an enum a client must tolerate growing.
NoticeCode = Annotated[str, open_set(NOTICE_CODES)]


def _absent(value: object) -> bool:
    """An optional member (``freshness?``, ``path?``, ``details?``) is left out, not sent as null."""
    return value is None


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Freshness(_Wire):
    """§1.6.2: how far ingest is complete (the crawl clock), and the window's start read in the same snapshot."""

    ingested_through: CrawlTime = Field(json_schema_extra=NEVER)
    window_start: WindowTime = Field(json_schema_extra=NEVER)


class Notice(_Wire):
    """§1.6.3: ``{code, message, path?, details?}``. ``message`` is a server template, never document text."""

    code: NoticeCode = Field(json_schema_extra=NEVER)
    message: str = Field(json_schema_extra=NEVER)
    path: str | None = Field(default=None, exclude_if=_absent, json_schema_extra=NEVER)
    details: dict[str, Any] | None = Field(default=None, exclude_if=_absent, json_schema_extra=NEVER)


class SingleEnvelope[DataT](_Wire):
    data: DataT = Field(json_schema_extra=NEVER)
    read_model_watermark: int = Field(ge=0, json_schema_extra=NEVER)
    freshness: Freshness | None = Field(default=None, exclude_if=_absent, json_schema_extra=NEVER)
    notices: list[Notice] = Field(json_schema_extra=NEVER)


class Edge[NodeT](_Wire):
    node: NodeT = Field(json_schema_extra=NEVER)
    cursor: str = Field(json_schema_extra=NEVER)


class PageInfo(_Wire):
    has_next_page: bool = Field(json_schema_extra=NEVER)
    has_previous_page: bool = Field(json_schema_extra=NEVER)
    start_cursor: str | None = Field(json_schema_extra=NEVER)
    end_cursor: str | None = Field(json_schema_extra=NEVER)


class Connection[NodeT](_Wire):
    edges: list[Edge[NodeT]] = Field(json_schema_extra=NEVER)
    page_info: PageInfo = Field(json_schema_extra=NEVER)
    read_model_watermark: int = Field(ge=0, json_schema_extra=NEVER)
    freshness: Freshness | None = Field(default=None, exclude_if=_absent, json_schema_extra=NEVER)
    notices: list[Notice] = Field(json_schema_extra=NEVER)


class PublicEnvelope[DataT](_Wire):
    data: DataT = Field(json_schema_extra=NEVER)


def envelope_violations(kind: EnvelopeKind, carries_documents: bool, body: Mapping[str, Any]) -> list[str]:
    """The §1.6 rules a rendered body breaks: the presence of ``freshness``, codes unique, codes known, an empty page's
    null cursors. Checked on every response before it is sent; a break withholds it (``contract-violation``)."""
    found: list[str] = []
    if kind is EnvelopeKind.PUBLIC:
        return found
    has_freshness = body.get("freshness") is not None
    if carries_documents and not has_freshness:
        found.append("a response that carries documents lacks freshness")
    if not carries_documents and "freshness" in body:
        found.append("a response that carries no documents has freshness")
    codes = [n["code"] for n in body.get("notices", [])]
    if len(codes) != len(set(codes)):
        found.append("a notice code appears more than once")
    unknown = sorted(set(codes) - set(NOTICE_CODES))
    if unknown:
        found.append(f"unregistered notice codes {unknown}")
    if kind is EnvelopeKind.LIST and not body.get("edges"):
        info = body.get("page_info", {})
        if info.get("start_cursor") is not None or info.get("end_cursor") is not None:
            found.append("an empty page has a cursor")
    return found


def _merge_details(code: str, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    merged = dict(old)
    for key, value in new.items():
        if key not in merged or merged[key] == value:
            merged[key] = value
        elif isinstance(value, list) and isinstance(merged[key], list):
            merged[key] = merged[key] + [v for v in value if v not in merged[key]]
        elif isinstance(value, int) and isinstance(merged[key], int) and not isinstance(value, bool):
            merged[key] = merged[key] + value
        else:
            raise ValueError(f"{code}: two causes disagree on details.{key}")
    return merged


class Notices:
    """The request's notices: one entry per code; a second cause of a code merges into the first (lists joined without
    repeats, counts added); when the causes name different parameters the entry names none."""

    def __init__(self) -> None:
        self._by_code: dict[str, Notice] = {}

    def add(self, code: str, message: str, *, path: str | None = None, details: dict[str, Any] | None = None) -> None:
        if code not in NOTICE_CODES:
            raise ValueError(f"unregistered notice code {code!r}")
        old = self._by_code.get(code)
        if old is None:
            self._by_code[code] = Notice(code=code, message=message, path=path, details=details)
            return
        merged_details = old.details
        if details is not None:
            merged_details = details if old.details is None else _merge_details(code, old.details, details)
        message = old.message if message == old.message else f"{old.message} {message}"
        self._by_code[code] = Notice(
            code=code, message=message, path=old.path if old.path == path else None, details=merged_details
        )

    def __len__(self) -> int:
        return len(self._by_code)

    def as_list(self) -> list[Notice]:
        return list(self._by_code.values())
