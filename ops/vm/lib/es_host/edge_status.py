"""The edge-status interface (Part 09 §9.6 ``status``, §9.11's edge rows; ADR-075 decision 4): what ``es-edge`` (M4c.4a)
writes and the host half of the ops check reads.

``es-edge.timer`` (every 15 s) replaces ``/var/lib/es/edge/status.json`` by an atomic rename with one JSON object:

==================  ===================================================================================================
``written_at``      ISO-8601 UTC, when this file was written; older than ``STALE_AFTER`` reads as ``es-edge`` stopped
``mode``            ``open`` or ``shut`` (§9.6 ``shut``, ``resume``)
``mode_since``      ISO-8601 UTC, when ``mode`` last changed
``shut_by``         while ``shut``: ``manual`` (``es-edge shut``) or ``ceiling`` (the month's ceiling, §9.7); else null
``month``           ``YYYY-MM``, the UTC month ``month_bytes`` counts
``month_bytes``     bytes sent by the VM this month, the egress meter of §9.7 (``web_tx``); ``egress-half`` at 30 GiB,
                    ``egress-shut`` when the ceiling shuts the port
``ceiling_bytes``   this month's ceiling: 60 GiB, or what ``resume --ceiling`` set (§9.7)
``counters``        cumulative drop counters of the nftables table since its last load: ``d_syn``, ``d_conn``,
                    ``d_total`` (``edge-flood``: their sum rising by more than 10,000 within 5 minutes)
``conntrack``       ``count`` and ``max`` of the connection-tracking table (``edge-flood`` above 80% of ``max``)
``blocks``          the host blocks in force: ``cidr``, ``since`` and ``until`` (ISO-8601 UTC); §9.6 caps one at 30 days
``top_sources``     from 30 GiB on: the ten clients with the most reply bytes on tracked connections, ``address`` and
                    ``reply_bytes`` (§9.7: ``egress-half`` names them, so that one can be blocked before the shut);
                    empty below it
==================  ===================================================================================================

``shut_by``, ``ceiling_bytes`` and ``top_sources`` are ADR-076's (M4c.4a). Further members are allowed and ignored
here. The file names no client address outside ``blocks`` (ranges the operator blocked) and ``top_sources`` (a month
past half its ceiling). Standard library only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

__all__ = ["EDGE_STATUS", "STALE_AFTER", "Block", "EdgeStatus", "EdgeStatusError", "parse_edge_status"]

EDGE_STATUS = Path("/var/lib/es/edge/status.json")
STALE_AFTER = timedelta(minutes=2)  # eight missed ticks of a 15-second timer
COUNTERS = ("d_syn", "d_conn", "d_total")


class EdgeStatusError(ValueError):
    """The file is not the interface's shape. The message names the member, never a value."""


@dataclass(frozen=True)
class Block:
    cidr: str
    since: datetime
    until: datetime


@dataclass(frozen=True)
class EdgeStatus:
    written_at: datetime
    mode: str
    mode_since: datetime
    month: str
    month_bytes: int
    drops: int  # d_syn + d_conn + d_total
    conntrack_count: int
    conntrack_max: int
    blocks: tuple[Block, ...]
    shut_by: str | None
    ceiling_bytes: int
    top_sources: tuple[str, ...]  # addresses, the most reply bytes first


def _instant(value: object, name: str) -> datetime:
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        at = None
    if at is None or at.utcoffset() is None:
        raise EdgeStatusError(f"{name} is not an ISO-8601 time with its offset")
    return at.astimezone(UTC)


def _count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise EdgeStatusError(f"{name} is not a non-negative integer")
    return value


def parse_edge_status(raw: bytes | str) -> EdgeStatus:
    try:
        body = json.loads(raw)
    except ValueError:
        raise EdgeStatusError("the edge status is not JSON") from None
    if not isinstance(body, dict):
        raise EdgeStatusError("the edge status is not an object")
    try:
        counters, conntrack, blocks = body["counters"], body["conntrack"], body["blocks"]
        if body["mode"] not in ("open", "shut") or not isinstance(body["month"], str):
            raise EdgeStatusError("mode or month")
        if body["shut_by"] not in ((None,) if body["mode"] == "open" else ("manual", "ceiling")):
            raise EdgeStatusError("shut_by does not match mode")
        top = body["top_sources"]
        if not isinstance(counters, dict) or not isinstance(conntrack, dict) or not isinstance(blocks, list):
            raise EdgeStatusError("counters, conntrack or blocks")
        if not isinstance(top, list) or not all(isinstance(s, dict) and isinstance(s["address"], str) for s in top):
            raise EdgeStatusError("top_sources")
        return EdgeStatus(
            written_at=_instant(body["written_at"], "written_at"),
            mode=body["mode"],
            mode_since=_instant(body["mode_since"], "mode_since"),
            month=body["month"],
            month_bytes=_count(body["month_bytes"], "month_bytes"),
            drops=sum(_count(counters[c], c) for c in COUNTERS),
            conntrack_count=_count(conntrack["count"], "conntrack.count"),
            conntrack_max=_count(conntrack["max"], "conntrack.max"),
            blocks=tuple(
                Block(str(b["cidr"]), _instant(b["since"], "blocks.since"), _instant(b["until"], "blocks.until"))
                for b in blocks
            ),
            shut_by=body["shut_by"],
            ceiling_bytes=_count(body["ceiling_bytes"], "ceiling_bytes"),
            top_sources=tuple(s["address"] for s in top),
        )
    except (KeyError, TypeError):
        raise EdgeStatusError("a member of the interface is missing") from None
