"""GS-T's growth to the derived n (M1.9 pass 6, ADR-038; §10.7 "Power"; REQ-D3-03): what is drawn past, what the
freeze appends, and that the frozen items never change."""

from __future__ import annotations

import json
from typing import Any

import pytest
from es_eval import drafting, golden, growth, searcheval
from es_eval.drafting import Anchor


def _anchor(key: str) -> Anchor:
    return Anchor(key, key.split("/", maxsplit=1)[0], "local", 3, "topic:t")


def test_every_anchor_drawn_so_far_is_excluded_from_the_growth_draw() -> None:
    """The main draw's planned anchors, every drafted anchor, and each top-up's planned, copied and untagged anchors
    (a dropped draft's anchor is still drawn: drawing it again would pay for a draft the review never sees)."""
    candidates = [_anchor(f"o{i}.example/a") for i in range(8)]
    main = [candidates[0]]
    drafted = [drafting.draft_id("GS-T", candidates[1])]
    reports: list[dict[str, Any]] = [
        {"copied": [drafting.draft_id("GS-T", candidates[2])]},
        {
            "planned": [[candidates[3].url_key, "dev", "keyword"]],
            "untagged": [drafting.draft_id("GS-T", candidates[4])],
        },
    ]
    drawn = searcheval.drawn_gs_t(candidates, main, drafted, reports)
    assert {a.url_key for a in drawn} == {candidates[i].url_key for i in range(5)}


def test_growth_drafts_are_the_drafts_its_report_planned() -> None:
    a, b = _anchor("x.example/1"), _anchor("y.example/2")
    drafts = [drafting.Draft(drafting.draft_id("GS-T", x), "GS-T", x, "dev", {}, "judge:x@p") for x in (a, b)]
    assert growth.growth_drafts(drafts, [[b.url_key, "dev", "keyword"]]) == [drafts[1]]


def _item(item_id: str, split: str, anchor: str, **extra: Any) -> dict[str, Any]:
    return {"item_id": item_id, "split": split, "anchors": [anchor], "labels": {}, "labeler": "judge:gpt-6-luna@rel-1",
            "labelled_at": "2026-12-09T17:35:44Z", **extra}  # fmt: skip


def test_the_grown_freeze_appends_graded_items_and_keeps_the_frozen_ones_byte_for_byte() -> None:
    frozen = [_item("gs-t-b", "dev", "f/1", labels={"grades": {"k": 2}}), _item("gs-t-d", "test", "f/2")]
    chosen = [_item("gs-t-a", "dev", "g/1"), _item("gs-t-c", "reserve", "g/2")]
    grades = {"gs-t-a": {"z": 0, "y": 3}, "gs-t-c": {"w": 1}}
    base = ["gs-t-b", "gs-t-d"]  # the set's ids before the growth
    items = growth.grow_items(frozen, chosen, grades, labeler="judge:gpt-6-luna@rel-1", labelled_at="T", protected=base)
    assert [i["item_id"] for i in items] == ["gs-t-a", "gs-t-b", "gs-t-c", "gs-t-d"]  # sorted by id, as frozen
    by_id = {i["item_id"]: i for i in items}
    for f in frozen:  # never changed
        assert json.dumps(by_id[f["item_id"]], sort_keys=True) == json.dumps(f, sort_keys=True)
    assert by_id["gs-t-a"]["labels"] == {"grades": {"y": 3, "z": 0}} and by_id["gs-t-a"]["labelled_at"] == "T"
    again = growth.grow_items(items, chosen, grades, labeler="judge:gpt-6-luna@rel-1", labelled_at="U", protected=base)
    assert again == items  # a rerun replaces the appended items, never adds them twice, and keeps their stamps
    with pytest.raises(ValueError, match="items of the set before the growth"):
        growth.grow_items(
            frozen, [_item("gs-t-b", "dev", "f/1")], {"gs-t-b": {"k": 1}}, labeler="x", labelled_at="T", protected=base
        )  # a frozen item is never replaced
    with pytest.raises(ValueError, match="missing from it"):
        growth.grow_items(frozen[:1], chosen, grades, labeler="x", labelled_at="T", protected=base)
    with pytest.raises(ValueError, match="no grades"):
        growth.grow_items(frozen, chosen, {"gs-t-a": {"z": 0}}, labeler="x", labelled_at="T", protected=base)
    with pytest.raises(ValueError, match="repeat a frozen item's anchor"):
        growth.grow_items(
            frozen, [_item("gs-t-e", "dev", "f/1")], {"gs-t-e": {"k": 1}}, labeler="x", labelled_at="T", protected=base
        )


def _golden_item(i: int, split: str) -> dict[str, Any]:
    style = ("keyword", "entity", "question", "agent")[i % 4]
    day = 3 if split == "dev" else 17
    outlet = f"o{i % 7}.example" if split == "dev" else f"h{i % 5}.example"
    return {"item_id": f"gs-t-{i:04d}", "set": "GS-T", "text": "q", "narrative": "n", "as_of": f"2026-11-{9 + day}",
            "anchors": [f"{outlet}/{i}"], "anchor_outlet": outlet, "anchor_scope": "local",
            "anchor_date": f"2026-11-{9 + day}",
            "tags": [f"style:{style}", "time-sensitive", "rare-identifier", "deep-detail", "local", "broad",
                     f"topic:t{i % 9}"],
            "split": split, "labeler": "judge:gpt-6-luna@rel-1", "provisional": True, "labels": {"grades": {"k": 2}},
            "labelled_at": "2026-12-11T00:00:00Z"}  # fmt: skip


def _golden(n: int) -> golden.GoldenFile:
    shares = golden.split_shares(n)
    splits = ["dev"] * shares["dev"] + ["test"] * shares["test"] + ["reserve"] * shares["reserve"]
    header = {"kind": "header", "schema": golden.SCHEMA, "set": "GS-T", "version": 1, "snapshot": "S1",
              "manifest_sha256": "0" * 64, "s1_first_day": "2026-11-10", "stage": "frozen",
              "banner": golden.BANNER}  # fmt: skip
    return golden.GoldenFile(header, [_golden_item(i, s) for i, s in enumerate(splits)])


def test_the_validator_accepts_gs_t_grown_to_n_at_its_shares_and_refuses_a_shrink() -> None:
    """§10.7: GS-T may grow to the derived n (``golden.GROWS``), at 60/20/20 of n; it never shrinks under 120."""
    assert golden.split_shares(265) == {"dev": 159, "test": 53, "reserve": 53}
    assert golden.validate_golden_file(_golden(265)) == []  # the grown file is valid as a whole
    short = [p for p in golden.validate_golden_file(_golden(115)) if p.rule == "composition"]
    assert any("plans at least 120" in p.message for p in short)
    grown = _golden(265)
    grown.items[0]["split"] = "test"  # 158/54/53 is not 60/20/20 of 265
    assert any("60/20/20 of 265" in p.message for p in golden.validate_golden_file(grown))
