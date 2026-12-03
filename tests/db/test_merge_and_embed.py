"""The §3.3 merge, adapter rights, and the embedding stage on FakeVoyage (M0.8 AC 7, 8, 9, 14; REQ-C1-05, REQ-B2-41,
REQ-C2-07, REQ-C3-14, REQ-B2-07, REQ-A3-08): documents enter through the pipeline itself (a list source over authored
observations, aged), never through hand-written rows."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

from es import ids
from es.domain.observation import Observation
from es.domain.rights import Channel, RightsSignal
from es.ingest.publish import REFUSED_METRIC, publish, take_clock
from es.ingest.signals import Kind
from es.ingest.write import REKEYED_METRIC
from es.obs.metrics import METRICS
from es.sources.episteme.adapter import ChangeEntry, observation_of
from es.sources.port import WorkUnit
from tests.db.jobs import connect
from tests.fakes.episteme_feed import version_fields
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import Aged, ListSource, age_delta, load_fixture_registry, run, run_embeds, run_source
from tests.support.warcgen import page

_UNITS = iter(range(1, 10_000))


async def _feed(
    dsn: str, observations: list[Observation], fake: FakeVoyage, *, adapter_id: int = 1, embed: bool = True
) -> None:
    """``observations`` as one unit of ``adapter_id`` through P1 to P5, then (``embed``) every queued embed job."""
    async with await connect(dsn) as conn:
        delta = await age_delta(conn)
    n = next(_UNITS)
    if adapter_id == 1:
        unit = WorkUnit(1, "", f"list:{n:04d}", {"month": "2026/01", "last_path": f"list:{n:04d}"}, None)
    else:
        unit = WorkUnit(2, "corpus", f"episteme:corpus:{n}:{n}", {"change_seq": n}, None)
    await run_source(dsn, Aged(ListSource([observations], adapter_id), delta), unit)
    if embed:
        await run_embeds(dsn, fake)


async def _rows(dsn: str, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql, params)).fetchall())


def _episteme(url: str, key: str, *, version: int = 1, ai_input: str = "allow") -> Observation:
    doc = ids.derived_uuid7(1_796_083_200_000, f"episteme:{key}")
    body = page(key, url).body_text
    fields = version_fields(
        url, f"Episteme {key}", body, fetch_time=(CRAWLED_AT + timedelta(hours=version)).isoformat()
    )
    obs = observation_of(ChangeEntry(version, "document", doc, version), fields | {"rights": {"aiInput": ai_input}})
    assert isinstance(obs, Observation)
    return obs


def _copies() -> list[Observation]:
    """One story on two outlets, the same body: rung 1 links them into one group."""
    a = page("merge-story", "https://gazette.example/news/merge-story")
    b = page("merge-copy", "https://tribune.test/news/merge-copy")
    return [observation(a, offset=1), observation(b, offset=2, body_text=a.body_text)]


async def _group(dsn: str) -> tuple[UUID, UUID, list[tuple[Any, ...]]]:
    rows = await _rows(
        dsn,
        "SELECT document_id, url, is_group_canonical, syndication_group_id, adapter_id FROM documents "
        "WHERE syndication_group_id IS NOT NULL ORDER BY is_group_canonical DESC, url",
    )
    return rows[0][0], rows[1][0], rows


def _merge_case(db: Database, which: int) -> None:
    fake = FakeVoyage()

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await _feed(db.dsn, _copies(), fake)
        canonical, member, rows = await _group(db.dsn)
        old = (canonical, member)[which]
        old_url = next(r[1] for r in rows if r[0] == old)
        await _feed(db.dsn, [_episteme(old_url, f"merge-{which}")], fake, adapter_id=2)
        survivor = ids.derived_uuid7(1_796_083_200_000, f"episteme:merge-{which}")
        _c, _m, after = await _group(db.dsn)
        assert {r[0] for r in after} == ({canonical, member} - {old}) | {survivor}
        assert sum(1 for r in after if r[2]) == 1  # exactly one canonical
        (group,) = {r[3] for r in after}
        (elected,) = await _rows(db.dsn, "SELECT canonical_document_id, member_count FROM syndication_groups")
        assert elected[0] in {r[0] for r in after if r[2]} and elected[1] == 2
        assert await _rows(db.dsn, "SELECT 1 FROM documents WHERE document_id = %s", [old]) == []
        assert await _rows(db.dsn, "SELECT survivor_id, reason FROM document_aliases WHERE alias_id = %s", [old]) == [
            (survivor, "merged")
        ]
        # The alias resolves to the survivor, listable (§3.10 read by alias).
        assert await _rows(
            db.dsn,
            "SELECT d.document_id FROM document_aliases a JOIN listable_documents d ON d.document_id = a.survivor_id "
            "WHERE a.alias_id = %s",
            [old],
        ) == [(survivor,)]
        assert group is not None
        # The alias cascades when the survivor is deleted.
        await _rows(db.dsn, "SELECT purge_documents(%s::uuid[])", [[survivor]])
        assert await _rows(db.dsn, "SELECT * FROM document_aliases") == []

    run(body())


def test_a_merge_onto_the_canonical_member_leaves_one_canonical_and_an_alias(db: Database) -> None:
    _merge_case(db, 0)


def test_a_merge_onto_a_non_canonical_member_leaves_one_canonical_and_an_alias(db: Database) -> None:
    _merge_case(db, 1)


def test_an_episteme_deny_is_never_loosened(db: Database) -> None:
    """REQ-B2-41: the most restrictive of the adapter's block and this service's own reads, across versions and a
    merge."""
    fake = FakeVoyage()

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        url = "https://gazette.example/news/episteme-deny"
        await _feed(db.dsn, [_episteme(url, "deny", ai_input="deny")], fake, adapter_id=2)
        await _feed(db.dsn, [_episteme(url, "deny", version=2, ai_input="allow")], fake, adapter_id=2)
        rights = "SELECT ai_input::text, ai_input_basis::text FROM documents WHERE url = %s"
        assert await _rows(db.dsn, rights, [url]) == [("deny", "adapter_rights")]
        # Merging an Episteme allow onto a CC-NEWS noai page keeps the page's deny.
        noai = page("episteme-noai", "https://tribune.test/news/episteme-noai")
        signal = RightsSignal(Kind.ROBOTS, "noai", Channel.META, CRAWLED_AT)
        await _feed(db.dsn, [observation(noai, offset=3, page_signals=(signal,))], fake)
        await _feed(db.dsn, [_episteme(noai.url, "noai-merge", ai_input="allow")], fake, adapter_id=2)
        assert await _rows(db.dsn, rights + " AND adapter_id = 2", [noai.url]) == [("deny", "page_signal")]
        # Merging an Episteme deny onto a CC-NEWS allow denies.
        free = page("episteme-free", "https://capitol-bulletin.test/releases/episteme-free")
        await _feed(db.dsn, [observation(free, offset=4)], fake)
        assert await _rows(db.dsn, rights, [free.url]) == [("allow", "default")]
        await _feed(db.dsn, [_episteme(free.url, "free-merge", ai_input="deny")], fake, adapter_id=2)
        assert await _rows(db.dsn, rights, [free.url]) == [("deny", "adapter_rights")]

    run(body())


def test_space_1_is_the_launch_space(db: Database) -> None:
    template = "title\\n\\ndescription\\n\\nbody|cap=512|v1"  # a backslash and an n, as §5.3.1 prints it
    digest = hashlib.sha256("\n".join(["voyage", "voyage-4-lite", "1024", "float", template]).encode()).digest()

    async def body() -> None:
        rows = await _rows(
            db.dsn,
            "SELECT space_id, provider, model, dimension, output_dtype, input_template_version, digest, status::text "
            "FROM embedding_spaces",
        )
        assert rows == [(1, "voyage", "voyage-4-lite", 1024, "float", template, digest, "active")]
        assert len(template) == 39 and "\n" not in template

    run(body())


def test_publication_refuses_a_document_whose_rights_signals_is_null(db: Database) -> None:
    """REQ-B2-07: neither the embed stage nor publication takes a row without rights_signals."""
    fake = FakeVoyage()
    lone = page("null-rights", "https://gazette.example/news/null-rights")

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
            delta = await age_delta(conn)
        unit = WorkUnit(1, "", "list:null", {"month": "2026/01", "last_path": "list:null"}, None)
        await run_source(db.dsn, Aged(ListSource([[observation(lone, offset=9)]]), delta), unit)
        (doc,) = await _rows(db.dsn, "SELECT document_id FROM documents")
        await _rows(db.dsn, "UPDATE documents SET rights_signals = NULL RETURNING 1")
        await run_embeds(db.dsn, fake)
        assert fake.calls == [] and await _rows(db.dsn, "SELECT * FROM doc_embeddings") == []
        before = METRICS.snapshot()[REFUSED_METRIC]
        async with await connect(db.dsn) as conn, conn.transaction():
            clock = await take_clock(conn, 1)
            assert await publish(conn, [doc[0]], clock) == []
        assert METRICS.snapshot()[REFUSED_METRIC] == before + 1
        assert await _rows(db.dsn, "SELECT status::text, ingest_seq FROM documents") == [("pending", None)]

    run(body())


def test_recaptures_keep_the_voyage_call_count_flat_unless_material(db: Database) -> None:
    """REQ-A3-08 (D-M0.7-1) and §4.9's material effects: an identical or cosmetic recapture writes no text and calls
    Voyage no more; a later material one replaces the text, clears the vector and the summary, re-embeds and takes a
    new clock value; an older capture only lowers first_seen_at."""
    fake = FakeVoyage()
    story = page("recap-story", "https://gazette.example/news/recap-story")
    rewrite = page("recap-rewrite", story.url).body_text
    later, earlier = CRAWLED_AT + timedelta(hours=6), CRAWLED_AT - timedelta(days=10)
    observed = {  # M0.7's recapture pages are invented-lexicon text, which admission refuses as not English
        "recapture-base": observation(story, offset=1),
        "recapture-identical": replace(observation(story, offset=2), crawled_at=later),
        "recapture-cosmetic": replace(
            observation(story, offset=3, body_text=story.body_text + " Updated."), crawled_at=later
        ),
        "recapture-material": replace(observation(story, offset=4, body_text=rewrite), crawled_at=later),
        "recapture-older": replace(observation(story, offset=5, body_text=rewrite), crawled_at=earlier),
    }

    def calls() -> int:
        return len(fake.calls_to("embed"))

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await _feed(db.dsn, [observed["recapture-base"]], fake)
        (doc, seq, first_seen) = (await _rows(db.dsn, "SELECT document_id, ingest_seq, first_seen_at FROM documents"))[
            0
        ]
        assert calls() == 1 and seq is not None
        for key in ("recapture-identical", "recapture-cosmetic"):
            await _feed(db.dsn, [observed[key]], fake)
            assert calls() == 1
        assert await _rows(db.dsn, "SELECT first_seen_at FROM documents") == [(first_seen,)]  # a later capture: kept
        await _rows(
            db.dsn,
            "INSERT INTO summaries (document_id, prompt_version, guard_version, state, source_sha256, model, text) "
            "VALUES (%s, 1, 1, 'ready', '\\x00', 'fake', 'A summary.') RETURNING 1",
            [doc],
        )
        material = observed["recapture-material"]
        await _feed(db.dsn, [material], fake)
        assert calls() == 2
        (text,) = await _rows(db.dsn, "SELECT body FROM document_texts")
        assert text[0] == material.body_text
        assert await _rows(db.dsn, "SELECT * FROM summaries") == []
        (offset, new_seq, crawled) = (
            await _rows(db.dsn, "SELECT origin_offset, ingest_seq, crawled_at FROM documents")
        )[0]
        assert offset == material.origin.origin_ref[1] and new_seq > seq and crawled > first_seen
        assert await _rows(db.dsn, "SELECT space_id FROM search_docs") == [(1,)]
        await _feed(db.dsn, [observed["recapture-older"]], fake)
        assert calls() == 2
        (older_first,) = (await _rows(db.dsn, "SELECT first_seen_at FROM documents"))[0]
        assert older_first < first_seen

    run(body())


def test_one_url_twice_in_a_batch_applies_both_in_source_order(db: Database) -> None:
    """Review H1: two material captures of one live document in one batch republish it once (one clock value)."""
    fake = FakeVoyage()
    story = page("twice-story", "https://gazette.example/news/twice-story")
    first, second = (page(k, story.url).body_text for k in ("twice-one", "twice-two"))
    later = CRAWLED_AT + timedelta(hours=6)

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await _feed(db.dsn, [observation(story, offset=1)], fake)
        ((seq,),) = await _rows(db.dsn, "SELECT ingest_seq FROM documents")
        batch = [
            replace(observation(story, offset=2, body_text=first), crawled_at=later),
            replace(observation(story, offset=3, body_text=second), crawled_at=later + timedelta(hours=1)),
        ]
        await _feed(db.dsn, batch, fake, embed=False)  # the batch itself republishes the live document
        ((text, offset, status, new_seq),) = await _rows(
            db.dsn,
            "SELECT t.body, d.origin_offset, d.status::text, d.ingest_seq FROM documents d JOIN document_texts t "
            "USING (document_id)",
        )
        assert (text, offset, status) == (second, 3, "live") and new_seq > seq
        assert await _rows(db.dsn, "SELECT state::text FROM ingest_files ORDER BY file_id") == [("done",), ("done",)]

    run(body())


def test_the_embed_stage_drops_a_document_that_turned_teaser_or_was_removed_after_its_read(db: Database) -> None:
    """Review H2: the vector is written only when the locking read still sees the input it was built from."""
    stories = [page(k, f"https://gazette.example/news/{k}") for k in ("race-teaser", "race-removed", "race-kept")]

    class Racing(FakeVoyage):
        def embed(self, texts: Any, **kwargs: Any) -> Any:  # the change commits while the client is out
            import psycopg

            with psycopg.connect(db.dsn, autocommit=True) as conn:
                conn.execute(
                    "UPDATE documents SET content_class = 'teaser_only', teaser_reason = 'paywall' "
                    "WHERE url_key LIKE %s",
                    ["%race-teaser"],
                )
                conn.execute("UPDATE documents SET status = 'removed' WHERE url_key LIKE %s", ["%race-removed"])
            return super().embed(texts, **kwargs)

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await _feed(db.dsn, [observation(s, offset=i + 1) for i, s in enumerate(stories)], Racing())
        rows = await _rows(
            db.dsn,
            "SELECT d.url_key, d.status::text, s.space_id, e.document_id IS NOT NULL FROM documents d "
            "JOIN search_docs s USING (document_id) LEFT JOIN doc_embeddings e USING (document_id) ORDER BY 1",
        )
        assert [r[1:] for r in rows] == [("live", 1, True), ("removed", None, False), ("pending", None, False)]

    run(body())


def test_an_episteme_id_under_a_new_url_key_is_set_aside_not_failed(db: Database) -> None:
    """Review M2 (D-M0.8-4): the unit completes; the stored document keeps its key; the observation is counted."""
    fake = FakeVoyage()
    first = _episteme("https://gazette.example/news/rekey-a", "rekey")
    moved = replace(
        _episteme("https://gazette.example/news/rekey-a", "rekey", version=2),
        canonical_url="https://gazette.example/news/rekey-b",
        fetched_url="https://gazette.example/news/rekey-b",
    )

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await _feed(db.dsn, [first], fake, adapter_id=2)
        before = METRICS.snapshot()[REKEYED_METRIC]
        await _feed(db.dsn, [moved], fake, adapter_id=2)
        assert METRICS.snapshot()[REKEYED_METRIC] == before + 1
        assert await _rows(db.dsn, "SELECT url_key, origin_version FROM documents") == [
            ("gazette.example/news/rekey-a", 1)
        ]
        assert {r[0] for r in await _rows(db.dsn, "SELECT state::text FROM ingest_files")} == {"done"}

    run(body())
