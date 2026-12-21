"""The abstain floors (§10.10 "Abstain floors", §6.3; REQ-D3-16, REQ-C4-05; Q-80): read from retrieval scores alone,
confirmed on test on both of §6.3's paths, and the configured values are the committed report's."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from es_eval import floors

from es.config.llm import AskFloors

REPO = Path(__file__).resolve().parents[2]


def _item(item_id: str, scores: tuple[float | None, ...], *, cosine: float | None = 0.5, lexical: int = 3,
          set_: str = "GA", split: str = "dev", reranked: bool = True) -> floors.Retrieved:  # fmt: skip
    members = tuple(f"{item_id}/{n}" for n in range(len(scores)))
    return floors.Retrieved(item_id, set_, split, reranked, members, scores, lexical, cosine)


def test_each_abstain_floor_is_the_lowest_dev_value_so_no_dev_item_abstains() -> None:
    dev = [_item("a", (0.9, 0.4), cosine=0.61), _item("b", (0.35, None, 0.2), cosine=0.44), _item("c", (0.8,))]
    found = floors.floor_values(dev, [0.1 * n for n in range(1, 101)])
    assert (found["min_rerank_score"], found["min_dense_cosine"]) == (0.35, 0.44)
    assert found["min_pack_score"] == pytest.approx(0.298)  # the 2nd percentile, numpy's linear rule
    set_floors = floors.configured(found)
    assert not any(floors.would_abstain(i, set_floors, reranked=True) for i in dev)
    assert not any(floors.would_abstain(i, set_floors, reranked=False) for i in [replace_lex(i) for i in dev])


def replace_lex(item: floors.Retrieved) -> floors.Retrieved:
    """The item with no lexical match: only the cosine keeps it from abstaining without rerank."""
    return floors.Retrieved(item.item_id, item.set, item.split, item.reranked, item.members, item.relevances, 0,
                            item.top_cosine)  # fmt: skip


def test_the_configured_abstain_floors_round_down_and_the_trim_to_the_nearest() -> None:
    got = floors.configured({"min_rerank_score": 0.371988, "min_dense_cosine": 0.39945, "min_pack_score": 0.50775})
    assert got == AskFloors(min_rerank_score=0.3719, min_dense_cosine=0.3994, min_pack_score=0.5078)


def test_the_two_paths_are_the_products_own_test() -> None:
    set_floors = AskFloors(min_rerank_score=0.5, min_dense_cosine=0.4, min_pack_score=0.3)
    low = _item("x", (0.45, 0.2), cosine=0.39, lexical=0)
    assert floors.would_abstain(low, set_floors, reranked=True)  # every scored member under 0.5
    assert floors.would_abstain(low, set_floors, reranked=False)  # no word matched and the cosine under 0.4
    worded = _item("y", (0.45,), cosine=0.39, lexical=1)
    assert not floors.would_abstain(worded, set_floors, reranked=False)  # a lexical match keeps it
    assert floors.would_abstain(_item("z", ()), set_floors)  # no context at all


def test_a_dev_item_with_no_rerank_score_or_dense_hit_is_refused() -> None:
    with pytest.raises(ValueError, match="no reranked member or no dense hit"):
        floors.floor_values([_item("a", (None,))], [0.5])


def test_confirm_counts_false_and_true_abstains_by_set_split_and_path() -> None:
    set_floors = AskFloors(min_rerank_score=0.5, min_dense_cosine=0.4, min_pack_score=0.6)
    items = [
        _item("t1", (0.7, 0.55), split="test"),
        _item("t2", (0.3,), split="test", cosine=0.3, lexical=0),
        _item("u1", (0.2,), set_="GS-U", cosine=0.35, lexical=0),
        _item("u2", (0.9,), set_="GS-U", cosine=0.35, lexical=2),
    ]
    found = floors.confirm(items, set_floors)
    assert found["GA test"]["kind"] == "false_abstains"
    assert (found["GA test"]["with_rerank"]["items"], found["GA test"]["without_rerank"]["items"]) == (["t2"], ["t2"])
    assert found["GA test"]["trimmed_members"] == 1  # t1's 0.55 leaves the tail; D1 never does
    assert found["GS-U dev"]["kind"] == "true_abstains"
    assert found["GS-U dev"]["with_rerank"]["n"] == 1 and found["GS-U dev"]["without_rerank"]["n"] == 1


def test_graded_members_are_gs_t_devs_grade_2_and_ga_devs_anchors() -> None:
    items = [
        floors.Retrieved("q1", "GS-T", "dev", True, ("k1", "k2", "k3"), (0.9, 0.5, None), 1, 0.5),
        floors.Retrieved("q2", "GS-T", "test", True, ("k1",), (0.8,), 1, 0.5),
        floors.Retrieved("g1", "GA", "dev", True, ("a1", "a2"), (0.7, 0.6), 1, 0.5),
    ]
    grades = {"q1": {"k1": 3, "k2": 1, "k3": 2}, "q2": {"k1": 3}}
    assert floors.graded_scores(items, grades, {"g1": ["a2"]}) == [0.9, 0.6]


def test_the_configured_floors_are_the_committed_reports() -> None:
    report = REPO / "eval" / "reports" / "m3.9-abstain-floors.json"
    if not report.exists():
        pytest.skip("the floors' report is committed by M3.9's pass 2")
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["claude_calls"] == 0
    with (REPO / "config" / "llm.toml").open("rb") as f:
        ask = tomllib.load(f)["ask"]
    assert {k: ask[k] for k in found["configured"]} == found["configured"]
