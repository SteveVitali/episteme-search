"""Collapse, fusion, recency and the final order, as pure functions (M1.6a AC-3, AC-4, AC-6; REQ-A3-03, REQ-A3-05,
REQ-C2-12, REQ-C2-13, REQ-C2-14, REQ-C2-25; spec Part 05 §5.5, §5.6, §5.7.3).

Synthetic ids and instants only; the snapshot work (the canonicals, ``copy_count``) is
``tests/db/test_search_pipeline.py``'s.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.config.search import (
    FusionSettings,
    RecencySettings,
    RerankSettings,
    SearchConfigError,
    load_search_settings,
)
from es.search.collapse import Candidate, Key, collapse, key_of, representative
from es.search.fuse import MAX_MEMBERS, RESERVED, Fused, Selection, contribution, fuse, select
from es.search.pipeline import SCORE_FLOOR, order
from es.search.recency import Recency
from es.search.rerank import NOT_RUN, RerankOutcome

T0 = datetime(2026, 6, 1, 12, tzinfo=UTC)  # synthetic
_IDS = itertools.count(1)


def uid() -> UUID:
    return UUID(int=next(_IDS))


class Row:
    """A leg row (the shape ``LexicalHit`` and ``DenseHit`` share)."""

    def __init__(self, document_id: UUID, group: UUID | None = None, canonical: bool = False, age_h: float = 0) -> None:
        self.document_id = document_id
        self.syndication_group_id = group
        self.is_group_canonical = canonical
        self.published_at = T0 - timedelta(hours=age_h)


# ---- collapse (§5.5) ----------------------------------------------------------------------------------------


def test_the_key_is_the_group_or_the_document_and_always_the_document_with_collapse_off() -> None:
    group, doc = uid(), uid()
    assert key_of(Row(doc, group), collapse=True) == Key(True, group)
    assert key_of(Row(doc), collapse=True) == Key(False, doc)
    assert key_of(Row(doc, group), collapse=False) == Key(False, doc)
    assert Key(True, doc) != Key(False, doc)  # a group id never meets a document id


def test_each_list_keeps_the_first_row_of_a_key_and_renumbers_its_ranks() -> None:
    group = uid()
    a, b, c, d = (Row(uid(), group), Row(uid()), Row(uid(), group), Row(uid()))
    kept = collapse([a, b, c, d], collapse=True)
    assert [(k.rank, k.member.document_id) for k in kept] == [
        (1, a.document_id),
        (2, b.document_id),
        (3, d.document_id),
    ]
    every = collapse([a, b, c, d], collapse=False)
    assert [k.member.document_id for k in every] == [r.document_id for r in (a, b, c, d)]


def test_the_representative_is_the_canonical_else_the_larger_contribution_then_earliest_then_id() -> None:
    older, newer, canonical = Candidate(uid(), None, T0 - timedelta(days=2)), Candidate(uid(), None, T0), None
    assert representative([(5, newer), (9, older)], canonical) == older
    assert representative([(9, newer), (5, older)], canonical) == newer
    assert representative([(7, newer), (7, older)], canonical) == older  # a tie: the earliest published_at
    low, high = sorted((uid(), uid()))
    twin_a, twin_b = Candidate(high, None, T0), Candidate(low, None, T0)
    assert representative([(7, twin_a), (7, twin_b)], None) == twin_b  # then document_id
    chosen = Candidate(uid(), None, T0 - timedelta(days=9))
    assert representative([(9, newer)], chosen) == chosen  # the canonical that passed the filters wins
    with pytest.raises(ValueError, match="no representative"):
        representative([], None)


# ---- fusion and the window (§5.6.1, §5.6.2) ------------------------------------------------------------------


def test_rrf_is_integer_with_k_60_and_the_weights() -> None:
    assert contribution(1, 1) == 1_000_000_000 // 61 == 16_393_442
    assert contribution(3, 2) == 2 * (1_000_000_000 // 63)
    with pytest.raises(ValueError, match="ranks start at 1"):
        contribution(0, 1)
    shared, only_l, only_v = uid(), uid(), uid()
    lexical = collapse([Row(shared), Row(only_l)], collapse=True)
    dense = collapse([Row(only_v), Row(shared)], collapse=True)
    fused = {f.representative.document_id: f for f in fuse(lexical, dense, {}, (1, 1))}
    assert fused[shared].f == contribution(1, 1) + contribution(2, 1)
    assert (fused[shared].lexical_rank, fused[shared].dense_rank) == (1, 2)
    assert fused[only_l].f == contribution(2, 1) and fused[only_l].dense_rank is None
    weighted = {f.representative.document_id: f.f for f in fuse(lexical, dense, {}, (3, 1))}
    assert weighted[only_l] == 3 * contribution(2, 1)


def test_fused_order_is_f_descending_then_the_representatives_id() -> None:
    low, high = sorted((uid(), uid()))
    lexical = collapse([Row(high)], collapse=True)
    dense = collapse([Row(low)], collapse=True)
    assert [f.representative.document_id for f in fuse(lexical, dense, {}, (1, 1))] == [low, high]  # equal f


def test_a_groups_representative_is_its_canonical_when_it_passed_the_filters() -> None:
    group = uid()
    member, canonical = Row(uid(), group), Candidate(uid(), group, T0 - timedelta(days=1))
    lexical = collapse([member], collapse=True)
    [fused] = fuse(lexical, (), {group: canonical}, (1, 1))
    assert fused.representative == canonical
    [plain] = fuse(lexical, (), {}, (1, 1))
    assert plain.representative.document_id == member.document_id


def test_without_its_canonical_a_group_is_represented_by_the_member_with_the_larger_contribution_across_legs() -> None:
    """L keeps member A at rank 5 and V keeps member B at rank 2 (the canonical failed the filters): B represents the
    group, and f sums both legs' terms; with the weights reversed against V, A does."""
    group = uid()
    a, b = Row(uid(), group), Row(uid(), group, age_h=48)  # B is older: the tie rule cannot pick it by contribution
    lexical = collapse([*(Row(uid()) for _ in range(4)), a], collapse=True)
    dense = collapse([Row(uid()), b], collapse=True)
    [grouped] = [f for f in fuse(lexical, dense, {}, (1, 1)) if f.key == Key(True, group)]
    assert grouped.representative.document_id == b.document_id
    assert (grouped.lexical_rank, grouped.dense_rank) == (5, 2)
    assert grouped.f == contribution(5, 1) + contribution(2, 1)
    [weighted] = [f for f in fuse(lexical, dense, {}, (3, 1)) if f.key == Key(True, group)]
    assert weighted.representative.document_id == a.document_id  # 3·⌊10⁹/65⌋ > ⌊10⁹/62⌋


def test_a_rare_identifier_at_lexical_rank_3_only_enters_the_window_by_its_reserved_slot() -> None:
    """REQ-A3-05, REQ-C2-13: 80 documents both legs find outrank it in fused order (≈ rank 67), yet it is reranked."""
    both = [uid() for _ in range(80)]
    rare = uid()
    lexical_rows = [Row(both[0]), Row(both[1]), Row(rare), *(Row(d) for d in both[2:])]
    lexical, dense = collapse(lexical_rows, collapse=True), collapse([Row(d) for d in both], collapse=True)
    fused = fuse(lexical, dense, {}, (1, 1))
    fused_rank = [f.representative.document_id for f in fused].index(rare) + 1
    assert fused_rank > 50
    selection = select(fused, lexical, dense, 50)
    assert rare in {f.representative.document_id for f in selection.window} and len(selection.window) == 50
    without_reserve = select(fused, (), (), 50)
    assert rare not in {f.representative.document_id for f in without_reserve.window}


def test_the_window_is_the_top_10_of_each_list_deduplicated_then_fused_order_and_members_reach_100() -> None:
    lexical_ids, dense_ids = [uid() for _ in range(150)], [uid() for _ in range(150)]
    lexical = collapse([Row(d) for d in lexical_ids], collapse=True)
    dense = collapse([Row(d) for d in [*lexical_ids[:5], *dense_ids]], collapse=True)  # V's top 5 are L's
    fused = fuse(lexical, dense, {}, (1, 1))
    selection = select(fused, lexical, dense, 20)
    window = {f.representative.document_id for f in selection.window}
    assert set(lexical_ids[:RESERVED]) | set(lexical_ids[:5] + dense_ids[:5]) <= window
    assert len(window) == 20  # 10 of L, the 5 new of V's top 10, then fused order
    assert [f.representative.document_id for f in selection.window] == [
        f.representative.document_id for f in fused if f.representative.document_id in window
    ]  # the window keeps fused order
    assert len(selection.members) == MAX_MEMBERS and selection.members[:20] == selection.window
    rest = [f for f in fused if f.representative.document_id not in window][: MAX_MEMBERS - 20]
    assert list(selection.members[20:]) == rest
    small = collapse([Row(uid()) for _ in range(3)], collapse=True)
    few = select(fuse(small, (), {}, (1, 1)), small, (), 50)
    assert len(few.window) == len(few.members) == 3


# ---- recency (§5.6.4) ----------------------------------------------------------------------------------------

SETTINGS = RecencySettings()


@pytest.mark.parametrize(("age", "expected"), [(0, 1.0), (72, 0.875), (24 * 7, 0.80), (24 * 30, 0.75)])
def test_the_multiplier_follows_its_half_life(age: float, expected: float) -> None:
    assert Recency(SETTINGS, T0).m(T0 - timedelta(hours=age)) == pytest.approx(expected, abs=0.005)


def test_recency_is_off_with_a_date_bound_sort_newest_similar_or_no_ingested_through() -> None:
    old = T0 - timedelta(days=20)
    on = Recency.for_request(SETTINGS, T0, date_bound=False, sort_newest=False)
    assert on.m(old) < 0.76 and not on.off
    for off in (
        Recency.for_request(SETTINGS, T0, date_bound=True, sort_newest=False),
        Recency.for_request(SETTINGS, T0, date_bound=False, sort_newest=True),
        Recency.for_request(SETTINGS, T0, date_bound=False, sort_newest=False, similar=True),
        Recency.for_request(SETTINGS, None, date_bound=False, sort_newest=False),
    ):
        assert off.m(old) == 1.0
    assert on.m(T0 + timedelta(hours=5)) == 1.0  # age is never negative
    tuned = Recency(RecencySettings(0.5, 24), T0)
    assert tuned.m(T0 - timedelta(hours=24)) == pytest.approx(0.75)  # its parameters are configuration


# ---- final order and score (§5.6.5, §5.7.3) ------------------------------------------------------------------


def _members(fs: list[int], ages: list[float] | None = None) -> Selection:
    ages = ages or [0.0] * len(fs)
    items = [Fused(Key(False, d), f, Candidate(d, None, T0 - timedelta(hours=a))) for d, f, a in
             zip((uid() for _ in fs), fs, ages, strict=True)]  # fmt: skip
    items.sort(key=lambda x: (-x.f, x.representative.document_id))
    return Selection(tuple(items[:3]), tuple(items))


def test_unreranked_members_order_by_f_times_m_and_score_m_f_over_f_max() -> None:
    selection = _members([1000, 900, 800, 700], ages=[24 * 30, 0, 0, 0])
    recency = Recency(SETTINGS, T0)
    items = order(selection, NOT_RUN, recency, {})
    assert [i.fused for i in items] == [900, 800, 1000, 700]  # the 30-day-old best match: 1000 · 0.7502 ≈ 750
    assert items[0].score == 0.9 and items[2].score == round(1000 * recency.m(items[2].published_at) / 1000, 4)
    assert all(i.relevance is None for i in items)


def test_reranked_window_orders_by_relevance_times_m_then_the_tail_in_fused_order() -> None:
    selection = _members([1000, 900, 800, 700, 600])
    window = [f.representative.document_id for f in selection.window]
    outcome = RerankOutcome(relevance={window[0]: 0.2, window[1]: 0.9, window[2]: 0.5}, sent=tuple(window))
    items = order(selection, outcome, Recency(SETTINGS, T0), {})
    assert [i.document_id for i in items[:3]] == [window[1], window[2], window[0]]
    assert [i.score for i in items[:3]] == [0.9, 0.5, 0.2] and items[0].relevance == 0.9
    assert [i.fused for i in items[3:]] == [700, 600]
    assert items[3].score == round(0.99 * 0.2 * 700 / 700, 4) and items[4].score == round(0.99 * 0.2 * 600 / 700, 4)


def test_copy_count_and_the_group_ride_on_each_item() -> None:
    group, doc = uid(), uid()
    selection = Selection((), (Fused(Key(True, group), 10, Candidate(doc, group, T0)),))
    [item] = order(selection, NOT_RUN, Recency(SETTINGS, None), {group: 4})
    assert (item.syndication_group_id, item.copy_count) == (group, 4)
    [plain] = order(_members([5]), NOT_RUN, Recency(SETTINGS, None), {})
    assert plain.copy_count is None and plain.syndication_group_id is None


@given(
    fs=st.lists(st.integers(1, 10**9), min_size=1, max_size=100),
    relevance=st.lists(st.floats(0, 1), min_size=50, max_size=50),
    ages=st.lists(st.floats(0, 24 * 90), min_size=100, max_size=100),
    reranked=st.booleans(),
)
def test_score_never_increases_with_rank_and_lies_in_0_1(
    fs: list[int], relevance: list[float], ages: list[float], reranked: bool
) -> None:
    """REQ-C2-25: in relevance order the score never increases with rank and lies in (0, 1], rounded to 4 places."""
    selection = _members(fs, ages[: len(fs)])
    window = [f.representative.document_id for f in selection.window]
    outcome = RerankOutcome(relevance=dict(zip(window, relevance, strict=False))) if reranked else NOT_RUN
    items = order(selection, outcome, Recency(SETTINGS, T0), {})
    scores = [i.score for i in items]
    assert len(items) == len(fs)
    assert all(SCORE_FLOOR <= s <= 1.0 and round(s, 4) == s for s in scores)
    assert all(a >= b for a, b in itertools.pairwise(scores))


# ---- the settings (§5.1.4) -----------------------------------------------------------------------------------


def test_the_shipped_fusion_rerank_and_recency_settings_are_the_launch_values() -> None:
    shipped = load_search_settings()
    assert shipped.fusion == FusionSettings((1, 1))
    assert shipped.rerank == RerankSettings(False, 50)  # M3.9: the rerank gate failed its worst-slice rule (ADR-058)
    # M1.9's recency grid (§10.9) adopted the 14-day half-life at the assumed floor; the floor and the rest stand
    assert shipped.recency == RecencySettings(0.75, 336)


@pytest.mark.parametrize(
    "build",
    [
        lambda: FusionSettings((1,)),  # type: ignore[arg-type]
        lambda: FusionSettings((0, 1)),
        lambda: FusionSettings((1, True)),
        lambda: RerankSettings(True, 19),
        lambda: RerankSettings(True, 101),
        lambda: RerankSettings(1, 50),  # type: ignore[arg-type]
        lambda: RecencySettings(0.0, 72),
        lambda: RecencySettings(1.5, 72),
        lambda: RecencySettings(0.75, 0),
        lambda: RecencySettings(0.75, True),
    ],
)
def test_an_out_of_range_setting_is_refused(build: object) -> None:
    with pytest.raises(SearchConfigError):
        build()  # type: ignore[operator]
