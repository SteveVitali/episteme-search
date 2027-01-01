"""The lexical leg on Postgres (M1.4 AC 2 to 5 and 7; REQ-C2-03, REQ-C2-04, REQ-C2-05, REQ-C2-06, REQ-A3-04;
spec Part 05 §5.2, §5.4).

Documents are synthetic (``tests/db/search_rows.py``), their vectors built by the publishing code's own builders. The
window start is read from the database as a request reads it (``now() - (SELECT search_window())``), never cached.
"""

from __future__ import annotations

import itertools
import random
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from hypothesis import HealthCheck, given, seed, settings
from hypothesis import strategies as st

from es.obs.metrics import METRICS
from es.search.lexical import (
    LIST_LENGTH,
    RANK_CAP,
    RANK_CAP_METRIC,
    RELAXATION_METRIC,
    RELAXED_ROWS_METRIC,
    LexicalFilters,
    LexicalResult,
    SqlLexicalRetriever,
    at_least,
    quote,
)
from es.worker.kinds import REGISTRY
from es.worker.lexeme_df import rebuild
from tests.db.jobs import connect
from tests.db.search_rows import Doc, bulk, outlet, remove, store
from tests.support.database import Database
from tests.support.pipeline import job, run

type Conn = psycopg.Connection[Any]

BODY = "Officials met on Monday and spoke with residents for about an hour."  # no query word of these tests


def _now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now()").fetchone()
    assert row is not None
    value: datetime = row[0]
    return value


def _window_start(conn: Conn) -> datetime:
    row = conn.execute("SELECT now() - (SELECT search_window())").fetchone()
    assert row is not None
    value: datetime = row[0]
    return value


def _retrieve(db: Database, q: str, filters: LexicalFilters, retriever: SqlLexicalRetriever | None = None) -> Any:
    async def body() -> LexicalResult:
        async with await connect(db.dsn) as conn:
            return await (retriever or SqlLexicalRetriever()).retrieve(conn, q, filters)

    return run(body())


def _ids(result: LexicalResult) -> list[UUID]:
    return [h.document_id for h in result.hits]


@pytest.fixture
def now(conn: Conn) -> datetime:
    return _now(conn)


@pytest.fixture
def window(conn: Conn) -> LexicalFilters:
    return LexicalFilters(window_start=_window_start(conn))


# ---- AC-2: parsing, matching, ranking ---------------------------------------------------------------------------


def test_a_phrase_matches_only_its_words_in_order(conn: Conn, db: Database, now: datetime, window: Any) -> None:
    o = outlet(conn, "phrase.example")
    phrase, loose = store(
        conn,
        o,
        [
            Doc("Supreme Court hears water rights case", now - timedelta(hours=2), BODY),
            Doc("Court official named to supreme panel", now - timedelta(hours=1), BODY),
        ],
    )
    result = _retrieve(db, '"supreme court"', window)
    assert result.parsed.text == "'suprem' <-> 'court'"
    assert _ids(result) == [phrase] and loose not in _ids(result)
    assert [lv.level for lv in result.levels] == [1]  # no free lexemes: never relaxed


def test_a_negated_term_excludes_and_or_unites(conn: Conn, db: Database, now: datetime, window: Any) -> None:
    o = outlet(conn, "negation.example")
    house, senate, fire, storm = store(
        conn,
        o,
        [
            Doc("House budget vote passes", now - timedelta(hours=4), BODY),
            Doc("Senate budget vote fails", now - timedelta(hours=3), BODY),
            Doc("Wildfire spreads east", now - timedelta(hours=2), BODY),
            Doc("Hurricane makes landfall", now - timedelta(hours=1), BODY),
        ],
    )
    assert _ids(_retrieve(db, "budget vote -senate", window)) == [house]
    assert set(_ids(_retrieve(db, "wildfire or hurricane", window))) == {fire, storm}
    assert senate not in _ids(_retrieve(db, "budget -senate", window))


def test_ranking_reads_the_head_vector_and_ties_break_newest_then_id(
    conn: Conn, db: Database, now: datetime, window: Any
) -> None:
    o = outlet(conn, "rank.example")
    filler = " ".join(f"word{i}" for i in range(130))  # past the 120-word head
    deep, head_old, head_new = store(
        conn,
        o,
        [
            Doc("Report", now - timedelta(hours=1), f"{filler} glacier"),  # matches on tsv, ranks 0 on tsv_head
            Doc("Glacier report", now - timedelta(hours=3), BODY),
            Doc("Glacier report", now - timedelta(hours=2), BODY),
        ],
    )
    result = _retrieve(db, "glacier", window)
    assert _ids(result) == [head_new, head_old, deep]
    assert result.hits[2].rank == 0 and result.hits[0].rank == result.hits[1].rank > 0
    # Equal rank and equal date: document_id ascending, whatever the insertion order (the higher id goes in first).
    same = now - timedelta(minutes=30)
    high, low = UUID("8f000000-0000-7000-8000-000000000002"), UUID("8f000000-0000-7000-8000-000000000001")
    store(
        conn, o, [Doc("Tundra report", same, BODY, document_id=high), Doc("Tundra report", same, BODY, document_id=low)]
    )
    assert _ids(_retrieve(db, "tundra", window)) == [low, high]


def test_the_list_holds_at_most_200_rows_and_counts_every_match(conn: Conn, db: Database, now: datetime) -> None:
    bulk(conn, outlet(conn, "many.example"), 250, title="Harbor crossing", newest=now - timedelta(minutes=1))
    result = _retrieve(db, "harbor", LexicalFilters(window_start=_window_start(conn)))
    assert len(result.hits) == LIST_LENGTH and result.levels[0].matched == 250
    published = [h.published_at for h in result.hits]
    assert published == sorted(published, reverse=True)  # equal rank: newest first


@pytest.mark.parametrize("q", ["", "the and of", "-only", "a or -b", "-alpha -beta"])
def test_an_empty_or_unusable_query_runs_no_match_query(  # noqa: PLR0917 -- pytest fixtures
    conn: Conn, db: Database, now: datetime, window: Any, monkeypatch: pytest.MonkeyPatch, q: str
) -> None:
    store(conn, outlet(conn, "empty.example"), [Doc("Alpha beta only", now - timedelta(hours=1), BODY)])

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a match query ran")

    monkeypatch.setattr(SqlLexicalRetriever, "_level", refuse)
    result = _retrieve(db, q, window)
    assert result.hits == () and result.levels == ()


# ---- AC-3 and AC-5: the relaxation -------------------------------------------------------------------------------

HEADLINE = "City council approves downtown transit plan after heated public hearing on Tuesday"  # 12 words
STORED = "City council approves new downtown transit plan after long public hearing"


def test_a_12_word_headline_with_no_and_match_finds_its_article(
    conn: Conn, db: Database, now: datetime, window: Any
) -> None:
    assert len(HEADLINE.split()) == 12
    o = outlet(conn, "relax.example")
    target, *_others = store(
        conn,
        o,
        [
            Doc(STORED, now - timedelta(days=1), BODY),
            Doc("Council members debate parking fees", now - timedelta(hours=5), BODY),
            Doc("Tuesday weather: heated afternoon", now - timedelta(hours=4), BODY),
        ],
    )
    assert conn.execute("SELECT count(*) FROM lexeme_df").fetchone() == (0,)  # every lexeme counts 0
    before = METRICS.snapshot()
    result = _retrieve(db, HEADLINE, window)
    assert result.levels[0].matched == 0 and result.relaxed
    assert _ids(result)[0] == target
    assert {h.level for h in result.hits} == {2}
    after = METRICS.snapshot()
    assert after[RELAXATION_METRIC] == before[RELAXATION_METRIC] + 1
    assert after[RELAXED_ROWS_METRIC] == before[RELAXED_ROWS_METRIC] + len(result.hits)


def test_and_hits_stay_first_and_phrases_and_negations_stay_hard(
    conn: Conn, db: Database, now: datetime, window: Any
) -> None:
    o = outlet(conn, "hard.example")
    exact, partial, sued, no_phrase = store(
        conn,
        o,
        [
            # Every lexeme, but a weak head (the words sit deep in a long body): AND's only hit, ranked low.
            Doc("Update", now - timedelta(days=3), " ".join(["filler"] * 130) + " council transit budget plan"
                " public hearing"),
            Doc("Council transit budget public hearing", now - timedelta(days=1), BODY),  # 3 of 4 free + phrase
            Doc("Council transit budget public hearing lawsuit", now - timedelta(hours=5), BODY),  # negated
            Doc("Council transit budget hearing", now - timedelta(hours=4), BODY),  # no phrase
        ],
    )  # fmt: skip
    result = _retrieve(db, 'council transit budget plan "public hearing" -lawsuit', window)
    assert result.parsed.free == ("council", "transit", "budget", "plan")
    assert _ids(result) == [exact, partial]
    assert [h.level for h in result.hits] == [1, 2]
    assert result.hits[0].rank < result.hits[1].rank  # level-1 hits first whatever their rank
    assert sued not in _ids(result) and no_phrase not in _ids(result)


def test_the_relaxed_rows_fill_the_list_only_up_to_200(conn: Conn, db: Database, now: datetime) -> None:
    """Level 2 may return 200 rows of its own; appended after level 1's, the list is cut at 200 (§5.2.4)."""
    o = outlet(conn, "fill.example")
    level1 = store(conn, o, [Doc("Alpha bravo charlie", now - timedelta(hours=h), BODY) for h in range(1, 6)])
    bulk(conn, o, 250, title="Alpha bravo", newest=now - timedelta(days=1))  # two of the three words: level 2 only
    result = _retrieve(db, "alpha bravo charlie", LexicalFilters(window_start=_window_start(conn)))
    assert len(result.hits) == LIST_LENGTH and result.relaxed
    assert set(_ids(result)[:5]) == set(level1) and {h.level for h in result.hits[5:]} == {2}
    assert result.levels[1].rows == LIST_LENGTH - 5 and result.levels[1].matched == 250


def test_no_relaxation_with_or_with_fewer_than_3_free_lexemes_or_20_and_hits(
    conn: Conn, db: Database, now: datetime, window: Any
) -> None:
    o = outlet(conn, "norelax.example")
    store(conn, o, [Doc("Ferry schedule changes", now - timedelta(hours=1), BODY)])
    assert _retrieve(db, "ferry schedule winter", window).relaxed  # 3 free lexemes, no AND hit
    assert not _retrieve(db, "ferry winter", window).relaxed  # 2 free lexemes
    assert not _retrieve(db, "ferry or schedule or winter", window).relaxed  # a query with or
    bulk(conn, o, 20, title="Ferry schedule winter", newest=now - timedelta(hours=2))
    assert not _retrieve(db, "ferry schedule winter", window).relaxed  # 20 AND hits


def test_the_relaxation_keeps_the_rarest_lexemes_by_lexeme_df(
    conn: Conn, db: Database, now: datetime, window: Any
) -> None:
    o = outlet(conn, "rare.example")
    # Nine free lexemes; n' = 8 keeps all but the most frequent, and k = 5 of 8.
    words = ["anchor", "beacon", "cobble", "dredge", "estuary", "fathom", "gravel", "harbor", "inlet"]
    has_common = store(conn, o, [Doc(" ".join([*words[:4], "inlet"]), now - timedelta(hours=2), BODY)])[0]
    rare_five = store(conn, o, [Doc(" ".join(words[:5]), now - timedelta(hours=1), BODY)])[0]
    q = " ".join(words)
    stemmed = _retrieve(db, q, window).parsed.free
    assert len(stemmed) == 9 and "inlet" in stemmed and "cobbl" in stemmed  # lexemes, as lexeme_df holds them
    conn.execute(
        "INSERT INTO lexeme_df (word, ndoc, built_at) SELECT w, CASE w WHEN 'inlet' THEN 1000 ELSE 1 END, now() "
        "FROM unnest(%s::text[]) w",
        [list(stemmed)],
    )
    result = _retrieve(db, q, window)
    # 'inlet' is the most frequent: dropped, so the document needing it for a fifth lexeme does not match.
    assert _ids(result) == [rare_five] and has_common not in _ids(result)
    conn.execute("DELETE FROM lexeme_df")  # empty: lexeme order; 'inlet' is ninth alphabetically too
    assert _ids(_retrieve(db, q, window)) == [rare_five]


# ---- AC-4: the rank cap ---------------------------------------------------------------------------------------


def test_a_level_ranks_only_the_5000_newest_matches_and_the_cap_is_counted(
    conn: Conn, db: Database, now: datetime
) -> None:
    o = outlet(conn, "cap.example")
    newest = now - timedelta(minutes=1)
    bulk(conn, o, RANK_CAP, title="Zebra crossing", newest=newest)  # newest … newest - 4,999 min
    inside, tied, outside = store(
        conn,
        o,
        [
            # Headline only, as the bulk rows: three times the term, so a better rank than any of them.
            Doc("Zebra zebra zebra crossing", newest - timedelta(minutes=2_500, seconds=30)),
            # Tied in date with the bulk row 4,998 minutes back: the two are the 5,000th and 5,001st newest, and the
            # cap keeps the lower id. This one has the highest id there is, and it went in last.
            Doc("Zebra zebra zebra crossing", newest - timedelta(minutes=RANK_CAP - 2),
                document_id=UUID("ffffffff-ffff-7fff-bfff-ffffffffffff")),
            Doc("Zebra zebra zebra crossing", newest - timedelta(minutes=RANK_CAP + 1)),  # the oldest
        ],
    )  # fmt: skip
    before = METRICS.snapshot()[RANK_CAP_METRIC]
    result = _retrieve(db, "zebra", LexicalFilters(window_start=_window_start(conn)))
    level = result.levels[0]
    assert level.matched == RANK_CAP + 1 and level.capped
    assert METRICS.snapshot()[RANK_CAP_METRIC] == before + 1
    assert result.hits[0].document_id == inside  # the best rank inside the newest 5,000 ranks first
    assert outside not in _ids(result)  # as good a rank, but 5,003rd newest: never ranked
    assert tied not in _ids(result)  # the date tie at the cap goes to the lower id, so the cap is deterministic
    assert len(result.hits) == LIST_LENGTH
    # Below the cap the counter stays still.
    _retrieve(db, "zebra", LexicalFilters(window_start=newest - timedelta(minutes=100)))
    assert METRICS.snapshot()[RANK_CAP_METRIC] == before + 1


# ---- AC-5: the lexeme_df job -----------------------------------------------------------------------------------


def test_the_lexeme_df_job_rebuilds_the_table_in_one_step(conn: Conn, db: Database, now: datetime) -> None:
    kind = REGISTRY.get("lexeme_df")
    assert kind is not None and kind.slot == "maintenance" and kind.schedule is not None
    assert kind.schedule.every == timedelta(days=1)
    o = outlet(conn, "df.example")
    store(conn, o, [Doc("Lighthouse keeper retires", now - timedelta(hours=1), "Lighthouse lamp lighthouse.")])
    store(conn, o, [Doc("Lighthouse tours resume", now - timedelta(hours=2), BODY)], live=False)
    conn.execute("INSERT INTO lexeme_df (word, ndoc, built_at) VALUES ('stale', 7, now() - interval '2 days')")

    async def body() -> None:
        from es.worker.lexeme_df import make_lexeme_df_handler

        async with job(db.dsn, "lexeme_df", "lexeme_df:test") as ctx:
            await make_lexeme_df_handler(100)(ctx)  # the whole table, so the small fixture is deterministic

    run(body())
    rows = dict(conn.execute("SELECT word, ndoc FROM lexeme_df").fetchall())
    full = dict(conn.execute("SELECT word, ndoc FROM ts_stat('SELECT tsv FROM search_text')").fetchall())
    assert rows == full and "stale" not in rows and rows["lighthous"] == 2
    assert conn.execute("SELECT state::text FROM jobs WHERE kind = 'lexeme_df'").fetchone() == ("succeeded",)
    assert conn.execute("SELECT min(built_at) > now() - interval '1 minute' FROM lexeme_df").fetchone() == (True,)


def test_the_rebuild_is_one_transaction_and_the_default_samples_ten_percent(conn: Conn, db: Database) -> None:
    conn.execute("INSERT INTO lexeme_df (word, ndoc, built_at) VALUES ('kept', 3, now())")

    async def failing() -> None:
        async with await connect(db.dsn) as aconn, aconn.transaction():
            await rebuild(aconn, 100)
            raise RuntimeError("the job dies after its insert")

    with pytest.raises(RuntimeError):
        run(failing())
    assert conn.execute("SELECT word FROM lexeme_df").fetchall() == [("kept",)]  # nothing half-done
    with pytest.raises(ValueError, match="percentage"):
        run(rebuild(None, 0))  # type: ignore[arg-type]
    from es.worker import lexeme_df

    assert lexeme_df.SAMPLE_PERCENT == 10


# ---- AC-7 (REQ-A3-04): every hard filter inside the candidate query -----------------------------------------------


def test_each_hard_filter_is_applied(conn: Conn, db: Database, now: datetime) -> None:
    a, b = outlet(conn, "filter-a.example"), outlet(conn, "filter-b.example")
    lo = _window_start(conn)
    recent_a, old_b, denied_a, teaser_b = (
        store(conn, a, [Doc("Canal lock repair", now - timedelta(days=1), BODY)])[0],
        store(conn, b, [Doc("Canal lock repair", now - timedelta(days=20), BODY)])[0],
        store(conn, a, [Doc("Canal lock repair", now - timedelta(days=2), BODY, ai_input="deny")])[0],
        store(conn, b, [Doc("Canal lock repair", now - timedelta(days=3), None, "Canal lock teaser")])[0],
    )
    pending = store(conn, a, [Doc("Canal lock repair", now - timedelta(days=1), BODY)], live=False)[0]
    expired = store(conn, a, [Doc("Canal lock repair", lo - timedelta(hours=1), BODY)])[0]
    removed = store(conn, b, [Doc("Canal lock repair", now - timedelta(days=4), BODY)])[0]
    remove(conn, [removed])
    # Level 1 answers "canal lock"; "canal lock weir" has no AND match, so the relaxed level alone answers it (k = 2
    # of 3), under the same filters.
    for q, level in (("canal lock", 1), ("canal lock weir", 2)):

        def found(filters: LexicalFilters, q: str = q, level: int = level) -> set[UUID]:
            result = _retrieve(db, q, filters)
            assert {h.level for h in result.hits} <= {level}
            return set(_ids(result))

        everything = found(LexicalFilters(window_start=lo))
        assert everything == {recent_a, old_b, denied_a, teaser_b}  # not pending, outside the window or removed
        assert pending not in everything and expired not in everything and removed not in everything
        assert found(LexicalFilters(window_start=lo, sources=(a,))) == {recent_a, denied_a}
        assert found(LexicalFilters(window_start=lo, exclude_sources=(a,))) == {old_b, teaser_b}
        assert found(LexicalFilters(window_start=lo, published_after=now - timedelta(days=5))) == {
            recent_a,
            denied_a,
            teaser_b,
        }
        assert found(LexicalFilters(window_start=lo, published_after=lo - timedelta(days=30))) == everything  # I-2
        assert found(LexicalFilters(window_start=lo, published_before=now - timedelta(days=2))) == {old_b, teaser_b}
        assert found(LexicalFilters(window_start=lo, ai_eligible=True)) == {recent_a, old_b}


def test_unresolved_sources_run_no_match_query(
    conn: Conn, db: Database, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``sources`` present but empty (none resolved, §5.4 O1) answers nothing and widens nothing; no match query runs,
    so neither level nor the relaxation counter moves."""
    store(conn, outlet(conn, "unresolved.example"), [Doc("Canal lock repair", now - timedelta(days=1), BODY)])

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a match query ran")

    monkeypatch.setattr(SqlLexicalRetriever, "_level", refuse)
    before = METRICS.snapshot()[RELAXATION_METRIC]
    result = _retrieve(db, "canal lock weir", LexicalFilters(window_start=_window_start(conn), sources=()))
    assert result.hits == () and result.levels == () and result.parsed.usable
    assert METRICS.snapshot()[RELAXATION_METRIC] == before


def test_both_levels_run_inside_the_callers_snapshot(conn: Conn, db: Database, now: datetime) -> None:
    """The retriever opens no transaction of its own (§5.1.3 step 4): both levels read the caller's REPEATABLE READ
    snapshot, so a row committed after it was taken is in neither level, and the caller's transaction stays open."""
    o = outlet(conn, "snapshot.example")
    store(conn, o, [Doc("Canal lock repair", now - timedelta(days=1), BODY)])

    async def body() -> tuple[LexicalResult, LexicalResult]:
        async with await connect(db.dsn) as reader:
            await reader.set_autocommit(False)
            await reader.set_isolation_level(psycopg.IsolationLevel.REPEATABLE_READ)
            await reader.set_read_only(True)
            row = await (await reader.execute("SELECT now() - (SELECT search_window())")).fetchone()
            assert row is not None
            filters = LexicalFilters(window_start=row[0])
            first = await SqlLexicalRetriever().retrieve(reader, "canal lock weir", filters)
            store(conn, o, [Doc("Canal lock repair", now - timedelta(hours=1), BODY)])  # commits elsewhere
            second = await SqlLexicalRetriever().retrieve(reader, "canal lock weir", filters)
            assert reader.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS
            await reader.rollback()
            return first, second

    first, second = run(body())
    assert first.relaxed and _ids(first) == _ids(second) and len(first.hits) == 1
    assert len(_ids(_retrieve(db, "canal lock weir", LexicalFilters(window_start=_window_start(conn))))) == 2


def test_an_eligible_match_is_never_crowded_out_by_ineligible_ones(conn: Conn, db: Database, now: datetime) -> None:
    """The filters run before the cap and the list length: 5,001 newer matches of another outlet leave the one match
    of the requested outlet ranked."""
    a, b = outlet(conn, "crowd-a.example"), outlet(conn, "crowd-b.example")
    bulk(conn, b, RANK_CAP + 1, title="Quarry blast", newest=now - timedelta(minutes=1))
    only = store(conn, a, [Doc("Quarry blast", now - timedelta(days=10), BODY)])[0]
    result = _retrieve(db, "quarry", LexicalFilters(window_start=_window_start(conn), sources=(a,)))
    assert _ids(result) == [only] and not result.levels[0].capped
    result = _retrieve(db, "quarry", LexicalFilters(window_start=_window_start(conn), exclude_sources=(b,)))
    assert _ids(result) == [only]


VOCABULARY = ["river", "bridge", "council", "storm", "harvest", "museum"]


@pytest.mark.parametrize("corpus_seed", [1, 2])
def test_property_no_ineligible_document_holds_a_rank(
    conn: Conn, db: Database, now: datetime, corpus_seed: int
) -> None:
    """Random corpora and random filters (hypothesis, seeded): every ranked document passes every hard filter, at
    both levels, and every eligible match is ranked: the AND matches, and (a query of 3 or 4 words with fewer than 20
    AND hits) every document holding k of its words (fewer than 200 here, so none is cut)."""
    rng = random.Random(corpus_seed)  # noqa: S311 -- a seeded fixture corpus, not a secret
    outlets = [outlet(conn, f"prop{corpus_seed}-{i}.example") for i in range(3)]
    lo_window = _window_start(conn)
    meta: dict[UUID, dict[str, Any]] = {}
    for _ in range(120):
        o = rng.choice(outlets)
        days = rng.choice([1, 5, 20, 60, 89]) + rng.random()
        published = now - timedelta(days=days) if rng.random() > 0.1 else lo_window - timedelta(days=rng.random())
        words = rng.sample(VOCABULARY, rng.randint(1, 4))
        teaser = rng.random() < 0.2
        ai = "deny" if rng.random() < 0.2 else "allow"
        state = rng.choices(["live", "pending", "removed"], [0.75, 0.1, 0.15])[0]
        (doc_id,) = store(
            conn,
            o,
            [Doc(" ".join(words).title(), published, None if teaser else BODY, "Teaser" if teaser else None, ai)],
            live=state != "pending",
        )
        if state == "removed":
            remove(conn, [doc_id])
        meta[doc_id] = {"outlet": o, "published": published, "words": set(words), "teaser": teaser, "ai": ai,
                        "live": state == "live"}  # fmt: skip

    @seed(corpus_seed)
    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        words=st.lists(st.sampled_from(VOCABULARY), min_size=1, max_size=4, unique=True),
        lo_days=st.sampled_from([None, 3, 30]),
        hi_days=st.sampled_from([None, 2, 15]),
        sources=st.one_of(st.none(), st.lists(st.sampled_from(outlets), max_size=2, unique=True)),
        exclude=st.lists(st.sampled_from(outlets), max_size=2, unique=True),
        ai_eligible=st.booleans(),
    )
    def check(  # noqa: PLR0917 -- hypothesis draws
        words: list[str],
        lo_days: int | None,
        hi_days: int | None,
        sources: list[UUID] | None,
        exclude: list[UUID],
        ai_eligible: bool,
    ) -> None:
        after = None if lo_days is None else now - timedelta(days=lo_days)
        hi = None if hi_days is None else now - timedelta(days=hi_days)
        filters = LexicalFilters(
            lo_window, after, hi, tuple(sources) if sources is not None else None, tuple(exclude), ai_eligible
        )
        lo = filters.lo

        def eligible(m: dict[str, Any]) -> bool:
            return bool(
                m["live"]
                and m["published"] >= lo
                and (hi is None or m["published"] < hi)
                and (sources is None or m["outlet"] in sources)
                and m["outlet"] not in exclude
                and (not ai_eligible or (m["ai"] == "allow" and not m["teaser"]))
            )

        result = _retrieve(db, " ".join(words), filters)
        ranked = _ids(result)
        assert all(eligible(meta[d]) for d in ranked)
        and_hits = {d for d, m in meta.items() if eligible(m) and set(words) <= m["words"]}
        assert {h.document_id for h in result.hits if h.level == 1} == and_hits
        if filters.matches_nothing:  # unresolved sources: no match query at all
            assert result.levels == ()
        elif len(words) >= 3 and len(and_hits) < 20:  # the vocabulary's words stem to distinct lexemes
            k = (3 * len(words) + 4) // 5
            assert result.relaxed
            relaxed[0] += 1
            some = {d for d, m in meta.items() if eligible(m) and len(set(words) & m["words"]) >= k}
            assert {h.document_id for h in result.hits if h.level == 2} == some - and_hits
        else:
            assert not result.relaxed

    relaxed = [0]
    check()
    assert relaxed[0] > 0  # the relaxed level was exercised


# ---- Q-118: the relaxed query by halves matches and ranks as the OR of every combination ------------------------

WORDS = ("alpha", "bravo", "delta", "golf", "hotel", "kilo", "lima", "oscar")  # each its own english lexeme


def _combinations(k: int, lexemes: list[str]) -> str:
    """§5.2.4 step 3's literal form: the OR of every k-lexeme AND combination."""
    return " | ".join(f"( {' & '.join(c)} )" for c in itertools.combinations(lexemes, k))


def _rows(conn: Conn, tq: str) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT document_id, ts_rank(tsv_head, %(tq)s::tsquery, 1), ts_rank(tsv, %(tq)s::tsquery)"
        " FROM search_text WHERE tsv @@ %(tq)s::tsquery ORDER BY document_id",
        {"tq": tq},
    ).fetchall()


def test_the_relaxed_query_by_halves_matches_and_ranks_as_every_combination(conn: Conn, now: datetime) -> None:
    """Q-118 (ADR-093): for every n' from 3 to 8 and every k, :func:`at_least` and the OR of the combinations give the
    same rows with bit-identical ``ts_rank`` on Postgres, alone and under a phrase and a negation (the hard parts)."""
    rng = random.Random(118)  # noqa: S311 -- a seeded fixture corpus, not a secret
    o = outlet(conn, "halves.example")
    docs = []
    for i in range(160):
        held = rng.sample(WORDS, rng.randint(1, len(WORDS)))
        filler = ["filler"] * rng.randint(0, 40)
        title = " ".join(held[: rng.randint(0, len(held))]) or "Update"
        body = " ".join(filler + held + (["public", "hearing"] if i % 3 else ["lawsuit"]))
        docs.append(Doc(title, now - timedelta(hours=i + 1), body))
    store(conn, o, docs)
    compared = 0
    for n in range(3, len(WORDS) + 1):
        kept = [quote(w) for w in WORDS[:n]]
        for k in range(1, n + 1):
            halves, combos = at_least(k, kept), _combinations(k, kept)
            for hard in ("", " & ( 'public' <-> 'hear' ) & ( !'lawsuit' )"):
                expected = _rows(conn, f"( {combos} ){hard}")
                assert _rows(conn, f"( {halves} ){hard}") == expected, (n, k, hard)
                compared += len(expected)
    assert compared > 1000  # the seed gives both queries rows to rank
