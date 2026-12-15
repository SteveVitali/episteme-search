"""Merge-map resolution at library level (Part 01 §1.5.1, §1.6.3; REQ-B1-11): a requested document id that was merged
away is answered by its survivor, and the response carries one ``document-merged`` notice listing the ids as requested.
EP-02 and EP-03 use ``resolve_merged``; EP-04, whose anchor is resolved inside ``es.search.similar``, adds the same
notice through ``add_merged_notice`` (M2.1).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

from es.api.envelope import Notices
from es.db.aliases import survivors_of
from es.ids import IdPrefix, format_id

__all__ = ["MERGED_MESSAGE", "add_merged_notice", "resolve_merged"]

MERGED_MESSAGE = "A requested id was merged into another document; the surviving document is served."


async def resolve_merged(
    conn: psycopg.AsyncConnection[Any], requested: Sequence[UUID], notices: Notices, *, parameter: str | None = None
) -> list[UUID]:
    """``requested`` with each merged-away id replaced by its survivor, in order. When any was replaced, adds the
    ``document-merged`` notice whose ``details.ids`` are those ids as requested; ``parameter`` names the request
    parameter they came from."""
    survivors = await survivors_of(conn, requested)
    add_merged_notice(notices, [i for i in requested if i in survivors], parameter=parameter)
    return [survivors.get(i, i) for i in requested]


def add_merged_notice(notices: Notices, merged: Sequence[UUID], *, parameter: str | None) -> None:
    """The one ``document-merged`` notice: the merged-away ids as requested, once each, in request order."""
    if merged:
        ids = [format_id(IdPrefix.DOCUMENT, i) for i in dict.fromkeys(merged)]
        notices.add("document-merged", MERGED_MESSAGE, path=parameter, details={"ids": ids})
