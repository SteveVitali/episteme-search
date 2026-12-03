"""``extraction_vid`` registers through M0.4's ``pipeline_versions`` helper (spec §3.2.1 "Versions", Part 04 §4.6;
REQ-C3-07; M0.6 deliverable 2, AC 3)."""

from __future__ import annotations

import asyncio

from es.extract.client import EXTRACTION_COMPONENT, register_extraction_vid
from es.sources.ccnews.extraction import EXTRACTION_VID
from tests.db.jobs import connect
from tests.support.database import Database


def test_the_extraction_vid_is_registered_once_and_a_new_vid_gets_a_new_row(db: Database) -> None:
    async def body() -> tuple[int, int, int]:
        async with await connect(db.dsn) as conn:
            first = await register_extraction_vid(conn, EXTRACTION_VID)
            again = await register_extraction_vid(conn, EXTRACTION_VID)
            other = await register_extraction_vid(conn, "trafilatura-2.0.0/default-v2")
            return first, again, other

    first, again, other = asyncio.run(body())
    assert first == again != other
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT version_id, version FROM pipeline_versions WHERE component = %s ORDER BY version_id",
            [EXTRACTION_COMPONENT],
        ).fetchall()
    assert rows == [(first, "trafilatura-2.0.0/default-v1"), (other, "trafilatura-2.0.0/default-v2")]
    assert EXTRACTION_COMPONENT == "extraction"
