"""The relevance pool builder (spec Part 10 §10.8 "Pools and grades"; REQ-D3-06; M1.8b AC-3). Tier 1."""

from __future__ import annotations

import pytest
from es_eval.metrics import ndcg_at_10
from es_eval.pools import (
    RUNS,
    UNCOLLAPSED,
    Member,
    build_pool,
    counts,
    grades_with_copies,
    gs_u_stands,
    judge_calls,
    run_judged_at_10,
    top_up,
)


def _runs() -> dict[str, list[str]]:
    runs = {name: [f"{name}-{i}" for i in range(30)] for name in RUNS}
    runs["lexical"][:3] = ["shared", "copy-a", "denied"]
    runs["hybrid"][:2] = ["shared", "copy-b"]
    runs[UNCOLLAPSED] = [f"unc-{i}" for i in range(15)]
    return runs


MEMBERS = {
    "copy-a": Member("copy-a", group="story"),
    "copy-b": Member("copy-b", group="story"),
    "rewrite": Member("rewrite", group="story", copy_link=False),
    "denied": Member("denied", denied=True),
}


def test_the_pool_is_the_top_20_of_five_runs_and_the_uncollapsed_top_10() -> None:
    pool = build_pool("gst-001", _runs(), MEMBERS)
    pooled = set(pool.judge) | set(pool.copies) | pool.denied
    for name in RUNS:
        assert set(_runs()[name][:20]) <= pooled and not set(_runs()[name][20:]) & pooled  # depth 20
    assert {f"unc-{i}" for i in range(10)} <= pooled and "unc-10" not in pooled  # depth 10
    assert len(pool.judge) == len(set(pool.judge))  # each document once
    assert pool.judge[:2] == ["shared", "copy-a"]  # pool order: the runs in §10.8's order


def test_copies_inherit_and_denied_documents_are_never_sent() -> None:
    pool = build_pool("gst-001", _runs(), MEMBERS)
    assert pool.copies == {"copy-b": "copy-a"} and "copy-b" not in pool.judge  # rung 1 or 2: one judged a group
    assert pool.denied == {"denied"} and "denied" not in pool.judge
    assert top_up(pool, ["rewrite", "copy-b", "new"], MEMBERS) == ["rewrite", "new"]  # a rewrite is judged itself
    grades = grades_with_copies(pool, {"copy-a": 3, "shared": 1, "denied": 2})
    assert grades["copy-b"] == 3 and "denied" not in grades  # the denied document stays unjudged
    assert "unc-0" not in grades  # unjudged: absent, condensed away by the metrics


def test_a_run_counts_at_a_judged_at_10_of_0_95_over_its_queries() -> None:
    """REQ-D3-06: the rule is the run's: one unjudged document in one query's top 10 is 0.99 over 10 queries."""
    grades = {f"d{i}": 1 for i in range(10)}
    whole: tuple[list[str], dict[str, int], set[str]] = ([f"d{i}" for i in range(10)], grades, set())
    one_gap: tuple[list[str], dict[str, int], set[str]] = (
        ["u", *[f"d{i}" for i in range(9)]],
        grades,
        set(),
    )  # this query alone: 0.9
    assert run_judged_at_10([whole] * 9 + [one_gap]) == pytest.approx(0.99) and counts([whole] * 9 + [one_gap])
    assert counts([whole, one_gap])  # (1.0 + 0.9) / 2: exactly 0.95 counts
    assert counts([(["denied", *[f"d{i}" for i in range(10)]], grades, {"denied"})])  # denied: condensed away
    assert not counts([one_gap, one_gap])
    with pytest.raises(ValueError, match="at least one query"):
        counts([])


def test_a_new_run_tops_the_pool_up_with_its_unjudged_documents() -> None:
    pool = build_pool("gst-001", _runs(), MEMBERS)
    added = top_up(pool, ["shared", "fresh-1", "denied", "fresh-2", *[f"x{i}" for i in range(30)]], MEMBERS)
    assert added[:2] == ["fresh-1", "fresh-2"] and len(added) == 18  # its top 20, less what the pool holds
    assert top_up(pool, ["fresh-1"], MEMBERS) == []


def test_a_gs_u_item_stands_only_if_both_find_nothing_relevant() -> None:
    assert gs_u_stands({"a": 1, "b": 0}, {"a": 1, "c": 1})
    assert not gs_u_stands({"a": 2}, {"a": 0}) and not gs_u_stands({"a": 0}, {"b": 3})


def test_judge_calls_are_ten_documents_in_seeded_random_order() -> None:
    keys = [f"k{i}" for i in range(25)]
    calls = judge_calls(keys, seed=9)
    flat = [key for call in calls for key in call]
    assert [len(call) for call in calls] == [10, 10, 5] and sorted(flat) == sorted(keys)
    assert calls == judge_calls(keys, seed=9) and flat != keys  # seeded, never rank order
    assert judge_calls(keys, seed=10) != calls


def test_a_pool_needs_every_run() -> None:
    runs = _runs()
    del runs["production"]
    with pytest.raises(ValueError, match="production"):
        build_pool("gst-001", runs, MEMBERS)


def test_the_condensed_metric_on_a_pooled_query() -> None:
    pool = build_pool("gst-001", _runs(), MEMBERS)
    grades = grades_with_copies(pool, {"shared": 3, "copy-a": 2})
    served = ["denied", "copy-b", "unjudged", "shared"]
    assert ndcg_at_10(served, grades, pool.denied) == pytest.approx(ndcg_at_10(["copy-b", "shared"], grades))
