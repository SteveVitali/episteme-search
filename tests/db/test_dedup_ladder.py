"""The ladder over a real database (spec Part 04 §4.8, §4.9, Part 03 §3.7; REQ-A1-04, REQ-A1-06, REQ-A3-02, REQ-A3-08,
REQ-C3-12, REQ-C1-26; M0.7 AC 2, 4 to 8).

Fixture pages of ``dedup.warc.gz`` are read by M0.5's reader, observed by M0.6's S4, keyed by ``url_canon/1`` and
stored as M0.8's P5 will store them (``tests/db/dedup_rows.py``); then ``es.db.dedup.run_ladder`` runs in a
transaction. The stars and election cases use synthetic rows with chosen fingerprints.
"""

from __future__ import annotations

import asyncio
import dataclasses
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

import es.ingest.dedup
from es.config.dedup import DEDUP_1
from es.db.dedup import RUNG_EXACT, RUNG_MINHASH, RUNG_SIMHASH, recapture_reference, register_dedup_vid
from es.ingest.canon import Adopt, Refused, SyndicatesFrom, register_url_canon_vid
from es.ingest.dedup import RecaptureAction, RecaptureClass, classify_recapture, fingerprints, sketch_text
from tests.db.dedup_rows import Stored, ladder, store_page, store_synthetic, store_text
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.dedup_pages import sentences
from tests.support.dedup_records import dedup_observed

type Conn = psycopg.Connection[Any]

RUNG3 = dataclasses.replace(DEDUP_1, version="dedup@1+test-rung3", rung3_enabled=True)
T0 = datetime(2026, 1, 10, 8, tzinfo=UTC)  # synthetic record dates (fixtures carry no observation dates)

LADDER_PAGES = (
    "wire-1", "wire-2", "wire-3", "ap-1", "ap-2", "ap-3", "mirror-original", "mirror-copy", "reprint-original",
    "reprint-comments", "trim-original", "trim-copy", "quote-a", "quote-b", "review-original", "review-rewrite",
    "menu-sections", "menu-topics", "template-1", "template-2", "template-3",
)  # fmt: skip


def groups(conn: Conn, stored: dict[str, Stored]) -> set[frozenset[str]]:
    """The partition the documents form: every group's members by fixture key (singles left out)."""
    by_id = {s.document_id: k for k, s in stored.items()}
    rows = conn.execute(
        "SELECT syndication_group_id, array_agg(document_id) FROM documents WHERE syndication_group_id IS NOT NULL "
        "GROUP BY 1"
    ).fetchall()
    return {frozenset(by_id[d] for d in members) for _, members in rows}


def count(conn: Conn, table: str) -> int:
    row = conn.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608 -- fixed table names
    assert row is not None
    return int(row[0])


# ------------------------------------------------------------------------------------------------ identity (AC 2)


def test_a_canonical_that_differs_from_the_fetched_url_is_stored_once_under_it(db: Database, conn: Conn) -> None:
    first = store_page(conn, "canon-adopt")
    variant = store_page(conn, "canon-adopt-variant")
    amp = store_page(conn, "canon-amp")
    assert first.identity is not None and isinstance(first.identity.link, Adopt)
    assert first.inserted and not variant.inserted and not amp.inserted
    assert first.document_id == variant.document_id == amp.document_id
    row = conn.execute(
        "SELECT url, url_key, fetched_url, p.version FROM documents d JOIN pipeline_versions p "
        "ON p.version_id = d.url_canon_vid WHERE url_key_hash = %s",
        [first.identity.canonical.url_key_hash],
    ).fetchall()
    assert row == [
        (
            "https://www.gazette.example/news/council-vote?id=4",
            "www.gazette.example/news/council-vote?id=4",
            "https://gazette.example/news/council-vote?utm_source=feed&id=4",  # the fetched URL, never rewritten
            "url_canon/1",
        )
    ]
    assert count(conn, "documents") == 1


def test_a_cross_domain_or_root_canonical_keeps_the_fetched_identity(db: Database, conn: Conn) -> None:
    cross = store_page(conn, "canon-cross")
    assert cross.identity is not None and isinstance(cross.identity.link, SyndicatesFrom)
    assert cross.ladder.url_key == "tribune.test/wire/ferry-strike"  # the tracking parameter dropped
    assert cross.ladder.syndicates_from_key == "wire-desk.example/stories/ferry-strike"
    amp_cross = store_page(conn, "canon-amp-cross")
    assert amp_cross.identity is not None and isinstance(amp_cross.identity.link, SyndicatesFrom)
    assert amp_cross.ladder.url_key == "amp.tribune.test/a/park-plan"
    root = store_page(conn, "canon-root")
    assert root.identity is not None and isinstance(root.identity.link, Refused)
    assert root.ladder.url_key == "gazette.example/news/school-board"
    assert count(conn, "documents") == 3


def test_every_stored_identity_registers_its_canonicalizer_version(db: Database) -> None:
    async def body() -> tuple[int, int, int]:
        async with await connect(db.dsn) as aconn:
            a = await register_url_canon_vid(aconn, "url_canon/1")
            b = await register_url_canon_vid(aconn, "url_canon/1")
            c = await register_url_canon_vid(aconn, "url_canon/1+idp.0123abcd")
            with pytest.raises(ValueError, match="not a url_canon/1 version"):
                await register_url_canon_vid(aconn, "url_canon/2")
            return a, b, c

    a, b, c = asyncio.run(body())
    assert a == b != c


# ------------------------------------------------------------------------------- rung 3 off: the launch ladder


@pytest.fixture
def no_minhash(monkeypatch: pytest.MonkeyPatch) -> None:
    """While rung 3 is off, no MinHash value is computed: any computation fails the test."""

    def refuse(*_: object, **__: object) -> tuple[int, ...]:
        raise AssertionError("a MinHash was computed while rung 3 is off")

    monkeypatch.setattr(es.ingest.dedup, "minhash_bands", refuse)


def test_the_launch_ladder_groups_copies_and_nothing_else(db: Database, conn: Conn, no_minhash: None) -> None:
    """AC 4 and 5: the wire story on three domains and the AP story on three stations form one group each, the mirror
    links by rung 1; menu pages, template pages and every rung-3-only pair stay single; no pair is compared by rung 3
    and no sketch or review pair is written."""
    stored: dict[str, Stored] = {}
    outcomes = {}
    for key in LADDER_PAGES:
        stored[key] = store_page(conn, key)
        outcomes[key] = ladder(db.dsn, stored[key])
    assert groups(conn, stored) == {
        frozenset({"wire-1", "wire-2", "wire-3"}),
        frozenset({"ap-1", "ap-2", "ap-3"}),
        frozenset({"mirror-original", "mirror-copy"}),
    }
    assert outcomes["wire-2"].matched is not None and outcomes["wire-2"].matched.rung == RUNG_EXACT
    assert outcomes["wire-3"].matched is not None and outcomes["wire-3"].matched.rung == RUNG_SIMHASH
    assert outcomes["mirror-copy"].matched is not None and outcomes["mirror-copy"].matched.rung == RUNG_EXACT
    assert all(o.matched is None or o.matched.rung != RUNG_MINHASH for o in outcomes.values())
    assert sum(o.compared for o in outcomes.values()) == 0
    assert not any(o.sketch_written for o in outcomes.values())
    assert count(conn, "dedup_sketches") == 0 and count(conn, "dedup_review_pairs") == 0
    # the two menu pages carry the same navigation: only the guard rule (title plus description) keeps them apart
    observed = dedup_observed()
    menus = observed["menu-sections"], observed["menu-topics"]
    assert all(m.guard_failed for m in menus)
    assert menus[0].observation.body_text == menus[1].observation.body_text


def test_a_group_has_one_canonical_and_its_search_rows_follow(db: Database, conn: Conn) -> None:
    stored = {k: store_page(conn, k) for k in ("ap-1", "ap-2", "ap-3")}
    for s in stored.values():
        ladder(db.dsn, s)
    docs = conn.execute(
        "SELECT d.document_id, d.syndication_group_id, d.is_group_canonical, s.syndication_group_id, "
        "s.is_group_canonical, t.syndication_group_id, t.is_group_canonical, g.canonical_document_id, g.member_count "
        "FROM documents d JOIN search_docs s USING (document_id) JOIN search_text t USING (document_id) "
        "JOIN syndication_groups g ON g.group_id = d.syndication_group_id"
    ).fetchall()
    assert len(docs) == 3
    assert {r[1] for r in docs} == {r[3] for r in docs} == {r[5] for r in docs} and len({r[1] for r in docs}) == 1
    assert all(r[2] == r[4] == r[6] for r in docs)  # sync_search_rows mirrored the flag
    assert [r[0] for r in docs if r[2]] == [docs[0][7]]  # exactly one canonical, the group's
    assert {r[8] for r in docs} == {3}


# ----------------------------------------------------------------------------------- rung 3 on, in a test (AC 6)


def test_rung_3_switched_on_links_reprints_and_trims_and_records_the_rest(db: Database, conn: Conn) -> None:
    stored: dict[str, Stored] = {}
    outcomes = {}
    for key in LADDER_PAGES:
        stored[key] = store_page(conn, key, config=RUNG3)
        outcomes[key] = ladder(db.dsn, stored[key], RUNG3)
    assert groups(conn, stored) == {
        frozenset({"wire-1", "wire-2", "wire-3"}),
        frozenset({"ap-1", "ap-2", "ap-3"}),
        frozenset({"mirror-original", "mirror-copy"}),
        frozenset({"reprint-original", "reprint-comments"}),  # containment
        frozenset({"trim-original", "trim-copy"}),
    }
    reprint = outcomes["reprint-comments"].matched
    assert reprint is not None and reprint.rung == RUNG_MINHASH
    assert outcomes["trim-copy"].matched is not None and outcomes["trim-copy"].matched.rung == RUNG_MINHASH
    # two originals sharing a long quote: not linked, counted
    assert outcomes["quote-b"].matched is None and outcomes["quote-b"].common_source_overlap == 1
    # a rewrite: one review pair, never linked, with the version that decided it
    assert outcomes["review-rewrite"].matched is None and outcomes["review-rewrite"].review_pairs == 1
    pairs = conn.execute(
        "SELECT document_id, other_document_id, resemblance, containment, p.component, p.version "
        "FROM dedup_review_pairs r JOIN pipeline_versions p ON p.version_id = r.dedup_vid"
    ).fetchall()
    assert len(pairs) == 1
    doc, other, resemblance, containment, component, version = pairs[0]
    assert (doc, other) == (stored["review-rewrite"].document_id, stored["review-original"].document_id)
    assert 0.5 <= max(resemblance, containment) < 0.8 and (component, version) == ("dedup", "dedup@1+test-rung3")
    # sketches: one per full-text document; the guard-failed menu pages (teaser-only) have none
    sketched = {r[0] for r in conn.execute("SELECT document_id FROM dedup_sketches").fetchall()}
    assert sketched == {s.document_id for k, s in stored.items() if not k.startswith("menu-")}
    assert all(len(r[0]) == 16 for r in conn.execute("SELECT minhash_bands FROM dedup_sketches").fetchall())
    # one outlet's template pages are never compared with each other
    assert outcomes["template-2"].compared == outcomes["template-3"].compared == 0


def test_rung_3_compares_only_cross_outlet_pairs_within_the_crawl_window(db: Database, conn: Conn) -> None:
    original = store_page(conn, "reprint-original", config=RUNG3, crawled_at=T0)
    ladder(db.dsn, original, RUNG3)
    same_outlet = store_page(conn, "reprint-comments", config=RUNG3, domain="gazette.example", crawled_at=T0)
    assert ladder(db.dsn, same_outlet, RUNG3).compared == 0
    late = store_page(
        conn, "reprint-comments", config=RUNG3, crawled_at=T0 + timedelta(days=7, hours=1), url_suffix="?v=2"
    )
    assert ladder(db.dsn, late, RUNG3).compared == 0  # crawled more than 7 days apart (record dates)
    inside = store_page(conn, "reprint-comments", config=RUNG3, crawled_at=T0 + timedelta(days=6), url_suffix="?v=3")
    outcome = ladder(db.dsn, inside, RUNG3)
    # the original only: the copy stored under gazette.example and the late copy are exact (rung 1) matches, which
    # rung 3 does not judge again
    assert outcome.compared == 1
    assert (original.document_id, RUNG_MINHASH) in [(m.document_id, m.rung) for m in outcome.matches]


def test_rung_3_compares_a_candidate_crawled_after_the_new_document(db: Database, conn: Conn) -> None:
    """A backfilled capture: the window reaches forward as well as back."""
    later = store_page(conn, "reprint-original", config=RUNG3, crawled_at=T0 + timedelta(days=5))
    ladder(db.dsn, later, RUNG3)
    earlier = store_page(conn, "reprint-comments", config=RUNG3, crawled_at=T0)
    outcome = ladder(db.dsn, earlier, RUNG3)
    assert outcome.compared == 1
    assert outcome.matched is not None and outcome.matched.document_id == later.document_id


def test_rung_3_does_not_judge_a_pair_a_lower_rung_matched(db: Database, conn: Conn) -> None:
    """A cross-outlet exact copy sharing every band links by rung 1; rung 3 still writes the sketch but does not
    compare the pair again."""
    original = store_page(conn, "reprint-original", config=RUNG3, domain="gazette.example")
    ladder(db.dsn, original, RUNG3)
    copy = store_page(conn, "reprint-original", config=RUNG3, domain="capitol-bulletin.test", url_suffix="?copy=1")
    outcome = ladder(db.dsn, copy, RUNG3)
    assert outcome.matched is not None and outcome.matched.rung == RUNG_EXACT
    assert [m.document_id for m in outcome.matches] == [original.document_id]
    assert outcome.compared == 0 and outcome.sketch_written


def test_the_hint_relaxes_rung_3s_thresholds_toward_the_named_origin(db: Database, conn: Conn) -> None:
    """A pair below the plain thresholds (resemblance 0.62, containment 0.78) links when the new document's
    ``rel=canonical`` names the candidate (the thresholds times 0.85), and is only a review pair otherwise."""
    lead = sentences("hint-original", 20)
    origin_body = " ".join(lead)
    copy_body = " ".join(lead[:16] + sentences("hint-copy-0", 5))
    origin = store_text(conn, "origin", origin_body, domain="gazette.example", crawled_at=T0, config=RUNG3)
    ladder(db.dsn, origin, RUNG3)
    plain = store_text(conn, "plain", copy_body, domain="capitol-bulletin.test", crawled_at=T0, config=RUNG3)
    unhinted = ladder(db.dsn, plain, RUNG3)
    assert unhinted.matched is None and unhinted.review_pairs == 1
    hinted_doc = store_text(
        conn,
        "hinted",
        " ".join(lead[:16] + sentences("hint-copy-1", 5)),  # another tail, so the plain copy is no exact match
        domain="licensed-ledger.test",
        crawled_at=T0,
        config=RUNG3,
        syndicates_from_key=origin.ladder.url_key,
    )
    hinted = ladder(db.dsn, hinted_doc, RUNG3)
    assert hinted.matched is not None and hinted.matched.document_id == origin.document_id
    assert hinted.matched.rung == RUNG_MINHASH


def test_rung_3_honours_its_candidate_cap(db: Database, conn: Conn) -> None:
    capped = dataclasses.replace(RUNG3, version="dedup@1+test-cap", rung3_candidate_cap=1)
    for domain in ("gazette.example", "capitol-bulletin.test"):
        ladder(
            db.dsn,
            store_page(conn, "reprint-original", config=capped, domain=domain, url_suffix=f"?d={domain}"),
            capped,
        )
    outcome = ladder(db.dsn, store_page(conn, "reprint-comments", config=capped), capped)
    assert outcome.compared == 1


# --------------------------------------------------------------------------------------- stars and election (AC 7)


def test_a_join_never_makes_a_hub(db: Database, conn: Conn) -> None:
    a = store_synthetic(conn, "a", simhash64=0, published_at=T0, crawled_at=T0)
    assert ladder(db.dsn, a).matched is None
    b = store_synthetic(conn, "b", simhash64=0b111, published_at=T0, crawled_at=T0)
    group = ladder(db.dsn, b).group_id
    c = store_synthetic(conn, "c", simhash64=0b111111, published_at=T0, crawled_at=T0)  # 3 from b, 6 from a
    out_c = ladder(db.dsn, c)
    assert out_c.matched is not None and out_c.matched.document_id == b.document_id
    assert out_c.group_id == group  # c joined b's group; b did not become a hub of a new one
    assert count(conn, "syndication_groups") == 1
    assert groups(conn, {"a": a, "b": b, "c": c}) == {frozenset({"a", "b", "c"})}


def test_a_join_locks_the_group_before_the_matched_document(db: Database, conn: Conn) -> None:
    """``purge_documents``' order: the group's row, then the document's. While another transaction holds the matched
    documents, a joining ladder already holds their group."""
    a = store_synthetic(conn, "a", simhash64=0, published_at=T0, crawled_at=T0)
    ladder(db.dsn, a)
    b = store_synthetic(conn, "b", simhash64=0b1, published_at=T0, crawled_at=T0)
    group = ladder(db.dsn, b).group_id
    c = store_synthetic(conn, "c", simhash64=0b11, published_at=T0, crawled_at=T0)
    result: dict[str, Any] = {}

    def run() -> None:
        try:
            result["outcome"] = ladder(db.dsn, c)
        except Exception as error:  # reported by the assertion below
            result["error"] = error

    with db.connect(autocommit=False) as holder, db.connect(autocommit=False) as probe:
        holder.execute(
            "SELECT 1 FROM documents WHERE document_id = ANY (%s) FOR UPDATE", [[a.document_id, b.document_id]]
        )
        worker = threading.Thread(target=run)
        worker.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            row = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ).fetchone()
            if row is not None and row[0] > 0:
                break
            time.sleep(0.02)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            probe.execute("SELECT 1 FROM syndication_groups WHERE group_id = %s FOR UPDATE NOWAIT", [group])
        probe.rollback()
        holder.rollback()
        worker.join(10)
    assert "error" not in result, result.get("error")
    assert result["outcome"].group_id == group


def test_the_canonical_follows_the_election_key(db: Database, conn: Conn) -> None:
    first = store_synthetic(conn, "first", simhash64=0, published_at=T0 + timedelta(hours=2), crawled_at=T0)
    ladder(db.dsn, first)
    earlier = store_synthetic(conn, "earlier", simhash64=1, published_at=T0, crawled_at=T0 + timedelta(hours=3))
    group = ladder(db.dsn, earlier).group_id

    def canonical() -> UUID:
        row = conn.execute(
            "SELECT canonical_document_id FROM syndication_groups WHERE group_id = %s", [group]
        ).fetchone()
        assert row is not None
        flagged = conn.execute(
            "SELECT document_id FROM documents WHERE is_group_canonical AND syndication_group_id = %s", [group]
        ).fetchall()
        assert [r[0] for r in flagged] == [row[0]]
        return UUID(str(row[0]))

    assert canonical() == earlier.document_id  # earliest published_at
    tie = store_synthetic(conn, "tie", simhash64=3, published_at=T0, crawled_at=T0 + timedelta(hours=1))
    ladder(db.dsn, tie)
    assert canonical() == tie.document_id  # same published_at, earlier crawled_at
    same = store_synthetic(conn, "same", simhash64=7, published_at=T0, crawled_at=T0 + timedelta(hours=1))
    ladder(db.dsn, same)
    assert canonical() == min(tie.document_id, same.document_id)  # then the smaller document_id


def test_among_several_matches_the_lowest_rung_then_the_smallest_key_wins(db: Database, conn: Conn) -> None:
    exact = store_synthetic(conn, "exact", simhash64=0, published_at=T0 + timedelta(days=1), crawled_at=T0,
                            body_sha256=b"\x01" * 32)  # fmt: skip
    ladder(db.dsn, exact)
    near = store_synthetic(conn, "near", simhash64=1, published_at=T0, crawled_at=T0, domain="tribune.test")
    ladder(db.dsn, near)
    newcomer = store_synthetic(conn, "new", simhash64=0, published_at=T0, crawled_at=T0, domain="capitol-bulletin.test",
                               body_sha256=b"\x01" * 32)  # fmt: skip
    out = ladder(db.dsn, newcomer)
    assert [(m.document_id, m.rung) for m in out.matches] == [
        (exact.document_id, RUNG_EXACT),
        (near.document_id, RUNG_SIMHASH),
    ]
    assert out.matched is not None and out.matched.document_id == exact.document_id  # rung 1 beats an earlier rung 2
    late = store_synthetic(conn, "late", simhash64=0b11000, published_at=T0 + timedelta(days=3), crawled_at=T0)
    ladder(db.dsn, late)
    early = store_synthetic(conn, "early", simhash64=0b1100000, published_at=T0 - timedelta(days=1), crawled_at=T0)
    ladder(db.dsn, early)
    probe = store_synthetic(conn, "probe", simhash64=0b1111000, published_at=T0, crawled_at=T0, domain="tribune.test")
    picked = ladder(db.dsn, probe)
    rung2 = [m for m in picked.matches if m.document_id in {late.document_id, early.document_id}]
    assert len(rung2) == 2
    assert picked.matched is not None and picked.matched.document_id == early.document_id  # smaller election key


def test_groups_are_never_merged(db: Database, conn: Conn) -> None:
    docs = []
    for key, simhash64, hours in (("p", 0, 0), ("q", 0b1, 1), ("r", 0b111111, 2), ("s", 0b1111111, 3)):
        docs.append(
            store_synthetic(conn, key, simhash64=simhash64, published_at=T0 + timedelta(hours=hours), crawled_at=T0)
        )
        ladder(db.dsn, docs[-1])
    p, q, r, s = docs
    assert count(conn, "syndication_groups") == 2
    bridge = store_synthetic(
        conn, "t", simhash64=0b111, published_at=T0 + timedelta(hours=4), crawled_at=T0
    )  # 2 from q, 3 from r
    out = ladder(db.dsn, bridge)
    assert {m.document_id for m in out.matches} >= {q.document_id, r.document_id}
    assert count(conn, "syndication_groups") == 2
    stored = {"p": p, "q": q, "r": r, "s": s, "t": bridge}
    assert groups(conn, stored) == {frozenset({"p", "q", "t"}), frozenset({"r", "s"})}
    again = ladder(db.dsn, bridge)  # a re-run leaves a member where it is
    assert again.group_id == out.group_id and groups(conn, stored) == {
        frozenset({"p", "q", "t"}),
        frozenset({"r", "s"}),
    }


def test_rung_2_never_links_a_short_text(db: Database, conn: Conn) -> None:
    """A text under 20 prose shingles stores a hash prefix as its Simhash: a near value is chance, never a link."""
    long = store_synthetic(conn, "long", simhash64=0, published_at=T0, crawled_at=T0)
    ladder(db.dsn, long)
    short = store_synthetic(conn, "short", simhash64=1, published_at=T0, crawled_at=T0, domain="tribune.test", prose=19)
    assert ladder(db.dsn, short).matches == []
    enough = store_synthetic(
        conn, "enough", simhash64=1, published_at=T0, crawled_at=T0, domain="tribune.test", prose=20
    )
    matched = ladder(db.dsn, enough).matches
    assert (long.document_id, RUNG_SIMHASH) in [(m.document_id, m.rung) for m in matched]


def test_a_rerun_leaves_a_member_where_it_is(db: Database, conn: Conn) -> None:
    """A re-delivered document already in a group does not move, even when a better match has appeared since."""
    first = store_synthetic(conn, "first", simhash64=0, published_at=T0, crawled_at=T0)
    ladder(db.dsn, first)
    member = store_synthetic(conn, "member", simhash64=1, published_at=T0, crawled_at=T0, body_sha256=b"\x02" * 32)
    group = ladder(db.dsn, member).group_id
    earlier = T0 - timedelta(days=1)
    twin = b"\x02" * 32
    store_synthetic(
        conn, "twin", simhash64=1, published_at=earlier, crawled_at=T0, domain="tribune.test", body_sha256=twin
    )
    again = ladder(db.dsn, member)  # rung 1 to the ungrouped twin would win, but the member stays
    assert again.matches[0].rung == RUNG_EXACT and again.group_id == group
    assert count(conn, "syndication_groups") == 1


def test_a_removed_document_is_not_a_candidate(db: Database, conn: Conn) -> None:
    gone = store_synthetic(conn, "gone", simhash64=0, published_at=T0, crawled_at=T0)
    with conn.transaction():  # the remove transition with its sync (the one-writer guard, M1.4)
        conn.execute(
            "UPDATE documents SET status = 'removed', removed_at = now() WHERE document_id = %s", [gone.document_id]
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[gone.document_id]])
    newcomer = store_synthetic(conn, "after", simhash64=0, published_at=T0, crawled_at=T0, domain="tribune.test")
    assert ladder(db.dsn, newcomer).matches == []


def test_the_ladder_runs_after_the_documents_insert(db: Database, conn: Conn) -> None:
    stored = store_synthetic(conn, "x", simhash64=0, published_at=T0, crawled_at=T0)
    conn.execute("DELETE FROM documents WHERE document_id = %s", [stored.document_id])
    with pytest.raises(LookupError):
        ladder(db.dsn, stored)


def test_the_block_indexes_serve_the_candidate_query(db: Database, conn: Conn) -> None:
    """REQ-C1-26: EXPLAIN shows the four block indexes (with sequential scans off, as on a large table)."""
    from es.db.dedup import _BLOCK_CANDIDATES, _blocks

    conn.execute("SET enable_seqscan = off")
    plan = "\n".join(
        r[0]
        for r in conn.execute(
            "EXPLAIN " + _BLOCK_CANDIDATES,
            {"id": UUID(int=1), **_blocks(12345)},
        ).fetchall()
    )
    for block in ("documents_simhash_b0", "documents_simhash_b1", "documents_simhash_b2", "documents_simhash_b3"):
        assert block in plan, plan


def test_dedup_vid_registers_the_configured_version(db: Database) -> None:
    async def body() -> tuple[int, int]:
        async with await connect(db.dsn) as aconn:
            return await register_dedup_vid(aconn, DEDUP_1), await register_dedup_vid(aconn, RUNG3)

    a, b = asyncio.run(body())
    assert a != b


# ---------------------------------------------------------------------------------------------- recaptures (AC 8)


def _reference(db: Database, doc: UUID) -> tuple[bytes, int, bool]:
    async def body() -> tuple[bytes, int, bool]:
        async with await connect(db.dsn) as aconn:
            r = await recapture_reference(aconn, doc)
            return r.body_sha256, r.simhash64, r.embedded

    return asyncio.run(body())


def test_recaptures_are_classified_against_the_stored_body_then_the_embedded_capture(db: Database, conn: Conn) -> None:
    base = store_page(conn, "recapture-base")
    stored = conn.execute(
        "SELECT crawled_at, first_seen_at FROM documents WHERE document_id = %s", [base.document_id]
    ).fetchone()
    assert stored is not None

    def classify(key: str) -> tuple[RecaptureClass, RecaptureAction, datetime]:
        extracted = dedup_observed()[key]
        o = extracted.observation
        capture = fingerprints(sketch_text(o.body_text, o.title, o.description, guard_failed=False), DEDUP_1)
        sha, sim, _ = _reference(db, base.document_id)
        r = classify_recapture(capture, o.crawled_at, reference_sha256=sha, reference_simhash64=sim,
                               stored_crawled_at=stored[0], stored_first_seen_at=stored[1], config=DEDUP_1)  # fmt: skip
        return r.cls, r.action, r.first_seen_at

    assert _reference(db, base.document_id)[2] is False  # no vector yet: the stored body
    assert classify("recapture-identical")[:2] == (RecaptureClass.IDENTICAL, RecaptureAction.NONE)
    assert classify("recapture-cosmetic")[:2] == (RecaptureClass.COSMETIC, RecaptureAction.NONE)
    assert classify("recapture-material")[:2] == (RecaptureClass.MATERIAL, RecaptureAction.REPLACE)
    older = classify("recapture-older")
    assert older == (
        RecaptureClass.MATERIAL,
        RecaptureAction.FIRST_SEEN_ONLY,
        dedup_observed()["recapture-older"].observation.crawled_at,
    )
    # Once a capture is embedded, the reference is doc_embeddings' source fingerprints, not the stored body.
    material = dedup_observed()["recapture-material"].observation
    embedded = fingerprints(
        sketch_text(material.body_text, material.title, material.description, guard_failed=False), DEDUP_1
    )
    conn.execute(  # space 1 is §5.3.1's, seeded by migrate_and_gate since M0.8
        "INSERT INTO doc_embeddings (document_id, source_simhash64, input_tokens, space_id, source_sha256, emb) "
        "VALUES (%s, %s, 1, 1, %s, array_fill(0::real, ARRAY[1024])::vector::halfvec)",
        [base.document_id, embedded.simhash64, embedded.body_sha256],
    )
    assert _reference(db, base.document_id) == (embedded.body_sha256, embedded.simhash64, True)
    assert classify("recapture-material")[:2] == (RecaptureClass.IDENTICAL, RecaptureAction.NONE)
    assert classify("recapture-identical")[0] is RecaptureClass.MATERIAL  # the base text is now the outlier
