"""Ids at the API (spec Part 01 §1.5.1; REQ-B1-11; M1.1a AC-6), on a template-clone database (§11.4.2): an Episteme
adapter document keeps Episteme's ``doc_`` id, and a merged-away id resolves to its survivor with ``document-merged``.
The format regex test is M0.2's (``tests/unit/test_ids.py``) and ``tests/unit/test_api_strict.py``'s round trip."""

from __future__ import annotations

from uuid import UUID

from es import ids
from es.api.envelope import Notices
from es.api.merged import MERGED_MESSAGE, resolve_merged
from es.ids import ID_PATTERN, IdPrefix, format_id
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import load_fixture_registry, run
from tests.support.pipeline_docs import episteme_observation, feed, group_rows, rows, syndicated_copies


def test_an_adapter_document_keeps_epistemes_id(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        supplied = ids.derived_uuid7(1_796_083_200_000, "episteme:kept-id")
        wire = f"doc_{supplied}"  # the id as Episteme serves it
        await feed(
            db.dsn,
            [episteme_observation("https://gazette.example/news/kept-id", "kept-id")],
            FakeVoyage(),
            adapter_id=2,
        )
        stored = await rows(db.dsn, "SELECT document_id, adapter_id FROM documents WHERE adapter_id = 2")
        assert stored == [(supplied, 2)]
        assert format_id(IdPrefix.DOCUMENT, stored[0][0]) == wire
        assert ID_PATTERN.fullmatch(wire)

    run(body())


def test_a_merged_away_id_resolves_to_its_survivor_with_one_notice(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        fake = FakeVoyage()
        await feed(db.dsn, syndicated_copies(), fake)
        canonical, member, grouped = await group_rows(db.dsn)
        old_url = next(r[1] for r in grouped if r[0] == member)
        await feed(db.dsn, [episteme_observation(old_url, "api-merge")], fake, adapter_id=2)
        survivor = ids.derived_uuid7(1_796_083_200_000, "episteme:api-merge")
        unknown = UUID("01900000-0000-7000-8000-000000000000")
        notices = Notices()
        async with await connect(db.dsn) as conn:
            resolved = await resolve_merged(conn, [member, canonical, unknown, member], notices, parameter="ids")
        assert resolved == [survivor, canonical, unknown, survivor]  # order kept; non-aliases unchanged
        (notice,) = notices.as_list()
        assert notice.model_dump(mode="json") == {
            "code": "document-merged", "message": MERGED_MESSAGE, "path": "ids",
            "details": {"ids": [format_id(IdPrefix.DOCUMENT, member)]},  # the ids as requested, once
        }  # fmt: skip

        quiet = Notices()
        async with await connect(db.dsn) as conn:
            assert await resolve_merged(conn, [canonical], quiet) == [canonical]
            assert await resolve_merged(conn, [], quiet) == []
        assert len(quiet) == 0

    run(body())
