"""Envelopes, freshness and notices of Part 01 §1.6.1 to §1.6.3 (REQ-B1-09).

Three shapes, chosen by the registry entry's ``envelope`` member:

- ``single``: ``{data, read_model_watermark, freshness?, notices}``;
- ``list``: a Relay connection in snake_case, ``{edges, page_info, read_model_watermark, freshness?, notices}``;
- ``public``: ``{data}`` only, for EP-16 and EP-17, which read no snapshot (§1.4.5; ADR-011).

``read_model_watermark`` is supplied by the caller (its source is the ingest clock read in the request's snapshot,
M1.6a). ``freshness`` is present exactly on the endpoints that carry documents. ``Notices`` merges every cause of one
code into one entry, so each code appears at most once; a notice never changes the status code.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer

__all__ = [
    "NOTICE_CODES",
    "Connection",
    "Edge",
    "EnvelopeKind",
    "Freshness",
    "Notice",
    "Notices",
    "PageInfo",
    "PublicEnvelope",
    "SingleEnvelope",
    "UtcTimestamp",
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


def _rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# §1.5.2's form (RFC 3339, UTC, `Z`, seconds); a naive time is refused. M1.1b owns the timestamp rules and their
# OpenAPI lint.
UtcTimestamp = Annotated[AwareDatetime, PlainSerializer(_rfc3339, return_type=str)]


def _absent(value: object) -> bool:
    """An optional member (``freshness?``, ``path?``, ``details?``) is left out, not sent as null."""
    return value is None


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Freshness(_Wire):
    """§1.6.2: how far ingest is complete, and the window's start read in the same snapshot."""

    ingested_through: UtcTimestamp
    window_start: UtcTimestamp


class Notice(_Wire):
    """§1.6.3: ``{code, message, path?, details?}``. ``message`` is a server template, never document text."""

    code: str
    message: str
    path: str | None = Field(default=None, exclude_if=_absent)
    details: dict[str, Any] | None = Field(default=None, exclude_if=_absent)


class SingleEnvelope[DataT](_Wire):
    data: DataT
    read_model_watermark: int = Field(ge=0)
    freshness: Freshness | None = Field(default=None, exclude_if=_absent)
    notices: list[Notice]


class Edge[NodeT](_Wire):
    node: NodeT
    cursor: str


class PageInfo(_Wire):
    has_next_page: bool
    has_previous_page: bool
    start_cursor: str | None
    end_cursor: str | None


class Connection[NodeT](_Wire):
    edges: list[Edge[NodeT]]
    page_info: PageInfo
    read_model_watermark: int = Field(ge=0)
    freshness: Freshness | None = Field(default=None, exclude_if=_absent)
    notices: list[Notice]


class PublicEnvelope[DataT](_Wire):
    data: DataT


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
