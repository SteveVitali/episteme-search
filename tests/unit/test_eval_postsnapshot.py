"""GS-U, the post-snapshot set (spec Part 10 §10.7 "GS-U post-snapshot", "Splits", "Exempt"; §10.8 "GS-U
confirmation", "Luna fails"; D-M1.9-7; ADR-037): the post-snapshot days, the draw without a day cut, the confirmation
union over the five runs, Opus-alone standing with replacement, and the items the validator accepts. Tier 1."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from es_eval import drafting, golden, pools, postsnapshot, searcheval

FIRST = date(2026, 11, 10)


def test_post_days_are_the_seven_days_after_s1_and_nothing_else() -> None:
    def at(day: int) -> datetime:
        return datetime.combine(FIRST + timedelta(days=day - 1), datetime.min.time(), UTC) + timedelta(hours=12)

    assert [postsnapshot.post_day(at(d), FIRST) for d in (21, 22, 28, 29)] == [None, 22, 28, None]
    rows = [(uuid4(), f"a.example/news/{d}/story-{d}", "a.example", "local", at(d)) for d in (20, 22, 25, 29)]
    anchors, ids = postsnapshot.post_candidates(rows, FIRST)
    assert [a.day for a in anchors] == [22, 25] and set(ids) == {a.url_key for a in anchors}
    assert anchors[0].topic == "topic:news"


def _anchors() -> list[drafting.Anchor]:
    out = []
    for i in range(240):
        scope = ("local", "national", "state")[i % 3]
        out.append(drafting.Anchor(f"o{i % 12}.example/t{i % 7}/s{i}", f"o{i % 12}.example", scope, 22 + i % 7,
                                   f"topic:t{i % 7}"))  # fmt: skip
    return out


def test_the_post_draw_holds_outlets_out_spans_every_post_day_and_is_seeded() -> None:
    drawn = drafting.draw_post_anchors(_anchors(), "GS-U", seed=5, n=48)
    assert drawn == drafting.draw_post_anchors(_anchors(), "GS-U", seed=5, n=48)
    assert len(drawn) == 48 and len({a.url_key for a, _ in drawn}) == 48
    splits = [s for _, s in drawn]
    assert splits.count("dev") == 29 and splits.count("test") + splits.count("reserve") == 19
    dev_outlets = {a.outlet for a, s in drawn if s == "dev"}
    assert not dev_outlets & {a.outlet for a, s in drawn if s != "dev"}
    assert {a.day for a, _ in drawn} <= set(golden.POST_SNAPSHOT_DAYS)
    assert {a.day for a, s in drawn if s == "dev"} == set(golden.POST_SNAPSHOT_DAYS)  # no day cut
    topics: dict[str, int] = {}
    for a, _ in drawn:
        topics[a.topic] = topics.get(a.topic, 0) + 1
    assert max(topics.values()) <= int(0.25 * 48)
    more = [{"test": 4, "reserve": 4}, {"dev": 2}]
    longer = drafting.draw_post_anchors(_anchors(), "GS-U", seed=5, n=48, more=more)
    assert longer[:48] == drawn and len({a.url_key for a, _ in longer}) == 58
    assert [s for _, s in longer[48:]] == ["test"] * 4 + ["reserve"] * 4 + ["dev"] * 2
    assert not dev_outlets & {a.outlet for a, s in longer[48:] if s != "dev"}
    assert all(a.outlet in dev_outlets or s != "dev" for a, s in longer[48:])
    assert longer[:56] == drafting.draw_post_anchors(_anchors(), "GS-U", seed=5, n=48, more=more[:1])


def test_the_confirmation_union_is_the_top_10_of_the_five_runs_only() -> None:
    ranked: dict[str, dict[str, list[str]]] = {run: {"q": [f"{run}-{i}" for i in range(20)]} for run in pools.RUNS}
    ranked["hybrid"]["q"] = ["lexical-0", *ranked["hybrid"]["q"]]
    ranked[pools.UNCOLLAPSED] = {"q": ["never"]}
    union = postsnapshot.confirmation_union(ranked, ["q", "absent"])
    assert union["absent"] == []
    assert len(union["q"]) == 49 and "never" not in union["q"] and union["q"][0] == "lexical-0"
    assert "lexical-9" in union["q"] and "lexical-10" not in union["q"] and "hybrid-9" not in union["q"]


def test_a_draft_stands_on_opus_alone_and_a_disagreeing_one_is_replaced_by_the_next_drawn() -> None:
    order = ["a", "b", "c", "d", "e"]
    required = {"a": ["x", "y"], "b": ["x"], "c": ["x", "z"], "d": [], "e": ["x"]}
    opus = {"a": {"x": 1, "y": 0}, "b": {"x": 2}, "c": {"x": 0}, "e": {"x": 1}}
    splits = dict.fromkeys(order, "dev")
    topics = {q: f"topic:{q}" for q in order}
    kept, why = postsnapshot.select_standing(order, required, opus, topics=topics, splits=splits, n=5)
    assert kept == ["a", "d", "e"]  # dev holds 3 of 5 (60/20/20)
    assert why == {"b": "s1-relevant", "c": "unjudged"}
    flipped = {**opus, "a": {"x": 1, "y": 3}}
    assert postsnapshot.select_standing(order, required, flipped, topics=topics, splits=splits, n=5)[0] == ["d", "e"]
    missing = {q: v for q, v in required.items() if q != "d"}  # never exported: no confirmation at all
    kept, why = postsnapshot.select_standing(order, missing, opus, topics=topics, splits=splits, n=5)
    assert kept == ["a", "e"] and why["d"] == "unconfirmed"


def test_each_split_fills_to_its_share_in_draw_order_under_the_topic_cap() -> None:
    order = [f"d{i}" for i in range(9)] + ["t0", "r0", "t1", "t2", "r1", "r2"]
    splits = {q: {"d": "dev", "t": "test", "r": "reserve"}[q[0]] for q in order}
    required = {q: ["x"] for q in order}
    opus = {q: {"x": 0} for q in order}
    topics = {q: f"topic:{q}" for q in order}
    kept, why = postsnapshot.select_standing(order, required, opus, topics=topics, splits=splits, n=10)
    assert [q for q in kept if q.startswith("d")] == ["d0", "d1", "d2", "d3", "d4", "d5"]  # 6 dev, then surplus
    assert {why[q] for q in ("d6", "d7", "d8")} == {"surplus"}
    assert [q for q in kept if q[0] == "t"] == ["t0", "t1"] and [q for q in kept if q[0] == "r"] == ["r0", "r1"]
    assert why["t2"] == "surplus" and why["r2"] == "surplus"
    one_topic = dict.fromkeys(order, "topic:news")
    kept, why = postsnapshot.select_standing(order, required, opus, topics=one_topic, splits=splits, n=10)
    assert kept == ["d0", "d1"] and why["t0"] == "topic-cap"  # 25% of 10


def _draft_items(n: int) -> list[dict[str, Any]]:
    items = []
    for i in range(n):
        held = i >= 15
        split = "dev" if not held else ("reserve" if i >= 20 else "test")
        anchor_date = (FIRST + timedelta(days=21 + i % 7)).isoformat()
        items.append({
            "item_id": f"gs-u-d{i:010x}", "set": "GS-U", "text": f"query {i}", "narrative": "what counts",
            "as_of": anchor_date, "anchors": [f"{'h' if held else 'o'}{i % 5}.example/news/{i}"],
            "anchor_outlet": f"{'h' if held else 'o'}{i % 5}.example", "anchor_scope": "local",
            "anchor_date": anchor_date, "tags": ["style:keyword", f"topic:t{i % 5}"], "split": split,
            "labeler": "judge:gpt-6-luna@draft-gs-u-1", "provisional": True, "labels": {},
            "labelled_at": "2026-12-11T00:00:00Z",
        })  # fmt: skip
    return items


def test_kept_drafts_become_items_the_validator_accepts(tmp_path: Path) -> None:
    drafts = _draft_items(30)
    kept = [str(d["item_id"]) for d in drafts[:24]]
    opus = {q: {"s1.example/a": 1, "s1.example/b": 0} for q in kept}
    items = postsnapshot.gs_u_items(drafts, kept, opus, "2026-12-11T01:00:00Z")
    assert len(items) == 24 and all(i["item_id"].startswith("gs-u-") and "-d" not in i["item_id"] for i in items)
    assert {i["labeler"] for i in items} == {"reference:claude-opus-5.5-xhigh@rel-1"}
    assert all(i["provisional"] is False and max(i["labels"]["grades"].values()) < 2 for i in items)
    header = searcheval.golden_header("GS-U", "frozen", "0" * 64, FIRST, labelled=True)
    path = tmp_path / "gs-u.jsonl"
    searcheval.write_golden(path, header, items)
    assert golden.validate_file(path) == []
    assert json.loads(path.read_text().splitlines()[1])["set"] == "GS-U"
    inside = [{**items[0], "anchor_date": (FIRST + timedelta(days=20)).isoformat()}, *items[1:]]
    searcheval.write_golden(path, header, inside)
    assert any(p.rule == "chronological" for p in golden.validate_file(path))


def test_gs_u_drafts_use_gs_t_s_schema_and_their_own_prompt() -> None:
    assert drafting.DRAFT_SCHEMAS["GS-U"] == drafting.DRAFT_SCHEMAS["GS-T"]
    prompt = (searcheval.PROMPTS / f"{postsnapshot.DRAFT_PROMPT}.md").read_text(encoding="utf-8")
    assert "set GS-U" in prompt and "first time" in prompt
