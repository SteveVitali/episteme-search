"""The anchor draw and the kept items of drafting (spec Part 10 §10.7 "Drafting", "Shares", "Chronological", "Scope";
REQ-D3-03; M1.8b AC-2), and the operator's environment file (§10.15 "Keys"). Tier 1: no database, no vendor."""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from es_eval import drafting, golden
from es_eval.drafting import Anchor, Draft, drafts_needed, draw_anchors, kept_items
from es_eval.keys import read_environment_file

SCOPES = {"local": 6, "state": 3, "national": 4}  # outlets per scope class


def _candidates(per_day: int = 3) -> list[Anchor]:
    """Synthetic candidates: every outlet publishes ``per_day`` documents on each of S1's 21 days, over 8 topics."""
    found: list[Anchor] = []
    for scope, outlets in SCOPES.items():
        for o in range(outlets):
            for day in range(1, 22):
                for k in range(per_day):
                    n = len(found)
                    found.append(Anchor(f"{scope}{o}.example/{day}/{k}", f"{scope}{o}.example", scope, day,
                                        f"topic:t{n % 8}", eligible=(n % 17 != 0)))  # fmt: skip
    return found


def test_drafts_needed_is_about_1_6_a_kept_item() -> None:
    assert drafts_needed("GS-T") == 192 and drafts_needed("GA") == 80 and drafts_needed("GA-N") == 7  # ≈ 280 in all


def test_the_draw_follows_shares_days_holdout_scope_and_topic_cap() -> None:
    drawn = draw_anchors(_candidates(), "GS-T", seed=7)
    splits = Counter(split for _a, split in drawn)
    assert splits == {"dev": 72, "test": 24, "reserve": 24}  # 60/20/20 of 120
    assert len({a.url_key for a, _s in drawn}) == 120 and all(a.eligible for a, _s in drawn)
    dev = [a for a, s in drawn if s == "dev"]
    held = [a for a, s in drawn if s != "dev"]
    assert all(a.day <= 14 for a in dev) and all(a.day >= 15 for a in held)  # chronological
    assert not {a.outlet for a in dev} & {a.outlet for a in held}  # held-out outlets: never in dev
    assert {a.scope for a in held} == set(SCOPES)  # a held-out outlet in every scope class
    assert sum(a.scope == "local" for a, _s in drawn) >= 0.30 * 120
    assert max(Counter(a.topic for a, _s in drawn).values()) <= 0.25 * 120
    assert draw_anchors(_candidates(), "GS-T", seed=7) == drawn and draw_anchors(_candidates(), "GS-T", seed=8) != drawn


def test_the_draw_refuses_when_the_rules_cannot_be_met() -> None:
    with pytest.raises(ValueError, match="anchors can be drawn"):
        draw_anchors(_candidates()[:40], "GS-T", seed=1)


def test_the_scope_quotas_keep_local_at_least_30_percent() -> None:
    quotas = drafting._quotas(120)
    assert sum(quotas.values()) == 120 and quotas["local"] >= 36
    assert drafting._quotas(10)["local"] >= 3


def test_kept_items_drop_rejects_apply_edits_and_validate() -> None:
    anchor = Anchor("local0.example/3/0", "local0.example", "local", 3, "topic:t1")
    out = {"query": "harbor ferry schedule", "narrative": "Relevant: the schedule.", "as_of": "2026-09-04",
           "style": "keyword", "tags": ["local"]}  # fmt: skip
    drafts = [Draft(f"gs-t-d00{i}", "GS-T", anchor, "dev", out, "judge:gpt-6-luna@draft-1") for i in (1, 2, 3, 4)]
    reviews = {
        "gs-t-d001": {"verdict": "accept"},
        "gs-t-d002": {"verdict": "reject"},
        "gs-t-d003": {"verdict": "edit", "text": "harbor ferry winter schedule", "narrative": "Edited."},
    }
    items = kept_items(drafts, reviews, date(2026, 9, 1), "2026-09-25T12:00:00Z")  # fmt: skip
    assert [i["item_id"] for i in items] == ["gs-t-001", "gs-t-003"]  # rejected and unreviewed: dropped
    assert (items[1]["text"], items[1]["narrative"]) == ("harbor ferry winter schedule", "Edited.")
    assert items[0]["provisional"] and items[0]["labels"] == {} and items[0]["anchor_date"] == "2026-09-03"
    header = {"kind": "header", "schema": golden.SCHEMA, "set": "GS-T", "version": 1, "snapshot": "S1-fixture",
              "manifest_sha256": "0" * 63 + "1", "s1_first_day": "2026-09-01", "stage": "draft",
              "banner": golden.BANNER}  # fmt: skip
    problems = golden.validate_golden_file(golden.GoldenFile(header, items))
    assert [p.rule for p in problems] == ["reserve-share"]  # items schema-valid; two dev items hold no reserve yet


def test_the_environment_file_is_read_and_nothing_else(tmp_path: Path) -> None:
    path = tmp_path / "eval.env"
    path.write_text(
        "# evaluation keys\n\nexport ES_EVAL_OPENAI_API_KEY='sk-test-one'\nES_EVAL_VOYAGE_API_KEY = \"pa-two\"\n"
        "MALFORMED LINE\nEMPTY=\n",
        encoding="utf-8",
    )
    assert read_environment_file(path) == {
        "ES_EVAL_OPENAI_API_KEY": "sk-test-one", "ES_EVAL_VOYAGE_API_KEY": "pa-two", "EMPTY": "",
    }  # fmt: skip


def test_the_draw_keeps_a_dominant_topic_under_the_cap() -> None:
    """Half the candidates share one topic; the draw still holds it to 25% of the set."""
    skewed = [Anchor(a.url_key, a.outlet, a.scope, a.day, "topic:t0" if i % 2 else a.topic, a.eligible)
              for i, a in enumerate(_candidates(per_day=6))]  # fmt: skip
    drawn = draw_anchors(skewed, "GS-T", seed=3)
    assert Counter(a.topic for a, _s in drawn)["topic:t0"] == 30  # exactly the cap: 25% of 120


def test_styles_are_planned_per_split_in_the_style_proportions() -> None:
    drawn = draw_anchors(_candidates(), "GS-T", seed=7, n=drafts_needed("GS-T"))
    planned = drafting.assign_styles(drawn, seed=1)
    assert [(a, s) for a, s, _style in planned] == sorted(drawn, key=lambda d: ("dev", "test", "reserve").index(d[1]))
    styles = Counter(style for _a, _s, style in planned)
    assert sum(styles.values()) == 192 and abs(styles["keyword"] - styles["entity"]) <= 2  # rounding per split
    assert min(styles["keyword"], styles["entity"]) > styles["question"] > styles["agent"]
    dev = Counter(style for _a, s, style in planned if s == "dev")
    assert dev == {"keyword": 33, "entity": 34, "question": 29, "agent": 19}  # 115 dev anchors at 35:35:30:20


COMMON = ["time-sensitive", "rare-identifier", "local", "broad"]  # every kept item carries these four minimum tags


def _kept(n_per: int, deep: int = 2) -> list[dict[str, Any]]:
    """Kept items: ``n_per`` of each style in each split, half of them local; the first ``deep`` of each are
    deep-detail (a scarce tag: 2 of 30 of each style and split, 24 of 360 in all)."""
    items: list[dict[str, Any]] = []
    for split in ("dev", "test", "reserve"):
        for style in ("keyword", "entity", "question", "agent"):
            for i in range(n_per):
                tags = [f"style:{style}", *COMMON, *(["deep-detail"] if i < deep else [])]
                items.append({"item_id": f"gs-t-{split}-{style}-{i}", "split": split, "tags": tags,
                              "anchor_scope": "local" if i % 2 else "national"})  # fmt: skip
    return items


def test_the_selector_meets_the_shares_and_the_styles_or_names_the_shortfall() -> None:
    chosen = drafting.select_items(_kept(30), "GS-T", seed=4)
    assert Counter(item["split"] for item in chosen) == {"dev": 72, "test": 24, "reserve": 24}
    styles = Counter(t for item in chosen for t in item["tags"] if t.startswith("style:"))
    assert styles == {"style:keyword": 35, "style:entity": 35, "style:question": 30, "style:agent": 20}
    assert drafting.select_items(_kept(30), "GS-T", seed=4) == chosen
    with pytest.raises(ValueError, match="cannot make the frozen set"):
        drafting.select_items(_kept(5), "GS-T", seed=4)  # too few kept: draft more


def test_the_selector_takes_the_scarce_minimum_tags_first_or_names_the_short_tag() -> None:
    """§10.7 "Tag minimums" (M1.9): 24 of 360 kept items are deep-detail (at least 20 wanted); a tag-blind choice of
    120 would keep about 8 of them, the selector keeps all 24, and with 16 it names the short tag."""
    chosen = drafting.select_items(_kept(30), "GS-T", seed=4)
    assert sum("deep-detail" in item["tags"] for item in chosen) == 24
    short = [item for item in _kept(30) if not ("deep-detail" in item["tags"] and item["split"] == "reserve")]
    with pytest.raises(ValueError, match="deep-detail: 16 items, at least 20"):
        drafting.select_items(short, "GS-T", seed=4)


def test_ga_and_ga_n_drafts_are_reviewed_by_astra_not_claude_and_not_the_drafter() -> None:
    """§10.7 (Q-104; REQ-D3-03): GS-T goes to Opus; GA and GA-N to Astra, the ``label-astra`` role, an OpenAI model that
    is neither the drafter's nor a Claude model, and whose session takes the Answer-label payloads review sends."""
    from es_eval.audit import Purpose
    from es_eval.judges import ROLES

    assert drafting.REVIEWERS == {"GS-T": "opus", "GA": "astra", "GA-N": "astra"}
    reviewer = ROLES[f"label-{drafting.REVIEWERS['GA']}"]
    assert reviewer.provider == "openai" and reviewer.model == "gpt-6.2-astra"
    assert reviewer.model != ROLES["drafting"].model and f"judge:{ROLES['drafting'].model}" == drafting.DRAFTER
    assert not reviewer.model.startswith("claude") and reviewer.purpose is Purpose.ANSWER_LABEL


# ---- the reserve top-up (M1.9, ADR-030: dropped copies can leave the kept drafts under 20% reserve) ---------------


def test_reserve_short_counts_what_20_percent_needs() -> None:
    assert drafting.reserve_short(["dev"] * 106 + ["test"] * 36 + ["reserve"] * 35) == 1  # S1's first run: 35 of 177
    assert drafting.reserve_short(["dev"] * 106 + ["test"] * 36 + ["reserve"] * 36) == 0  # 36 of 178: 20.2%
    assert drafting.reserve_short(["dev"] * 8) == 2 and drafting.reserve_short([]) == 0
    assert drafting.reserve_short(["dev"] * 3 + ["reserve"]) == 0  # exactly 20%


def test_the_top_up_draws_new_held_out_test_day_anchors_deterministically() -> None:
    candidates = _candidates()
    drawn = draw_anchors(candidates, "GS-T", seed=7, n=drafts_needed("GS-T"))
    anchors = [a for a, _s in drawn]
    extras = drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=anchors, want=3)
    held_outlets = {a.outlet for a, s in drawn if s != "dev"}
    assert [s for _a, s in extras] == ["reserve"] * 3
    assert all(a.day >= 15 and a.outlet in held_outlets and a.eligible for a, _s in extras)  # the same test pool
    assert not {a.url_key for a, _s in extras} & {a.url_key for a in anchors}  # none drawn twice
    assert drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=anchors, want=3) == extras  # a rerun: same
    again = drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=anchors + [a for a, _s in extras], want=3,
                                    round_=2)  # fmt: skip
    assert not {a.url_key for a, _s in again} & {a.url_key for a, _s in extras}  # round 2 draws past round 1
    assert draw_anchors(candidates, "GS-T", seed=7, n=drafts_needed("GS-T")) == drawn  # the draw itself is unchanged


def test_a_rerun_excludes_earlier_top_up_anchors_kept_or_dropped() -> None:
    candidates = _candidates()
    anchors = [a for a, _s in draw_anchors(candidates, "GS-T", seed=7, n=drafts_needed("GS-T"))]
    first = [a for a, _s in drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=anchors, want=2)]
    kept = drafting.Draft(drafting.draft_id("GS-T", first[0]), "GS-T", first[0], "reserve", {}, "judge:x@p")
    copied = [drafting.draft_id("GS-T", first[1])]
    drawn = drafting.drawn_so_far(candidates, "GS-T", anchors, [kept], copied)  # a rerun rebuilds only the main draw
    assert {a.url_key for a in drawn} == {a.url_key for a in anchors} | {a.url_key for a in first}
    again = drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=drawn, want=2)
    assert not {a.url_key for a, _s in again} & {a.url_key for a in first}  # the rerun draws past them


def test_the_top_up_keeps_the_topic_cap_over_everything_drawn() -> None:
    candidates = [a for a in _candidates() if a.topic == "topic:t0" or a.day <= 14]  # held-out days: one topic only
    drawn = [Anchor(f"x{i}.example/1", f"x{i}.example", "local", 1, "topic:t0") for i in range(30)]  # cap: 30 of 120
    with pytest.raises(ValueError, match="anchors can be drawn"):
        drafting.top_up_reserve(candidates, "GS-T", seed=7, drawn=drawn, want=1)


def test_top_up_styles_fill_the_reserve_style_furthest_under_its_share() -> None:
    a = [Anchor(f"o.example/{i}", "o.example", "local", 16, "topic:t1") for i in range(4)]
    planned = [(a[0], "reserve", "keyword"), (a[1], "reserve", "keyword"), (a[2], "dev", "agent")]
    styled = drafting.top_up_styles(planned, [a[3]])
    assert styled == [(a[3], "reserve", "entity")]  # entity (35) is furthest under; keyword already holds two


# ---- the deep-detail top-up (M1.9 pass 2, ADR-034: 4 of 178 GS-T drafts were deep-detail, 20 wanted) ------------


def test_the_split_top_up_draws_admitted_anchors_from_each_splits_own_pool() -> None:
    candidates = _candidates()
    drawn = draw_anchors(candidates, "GS-T", seed=7, n=drafts_needed("GS-T"))
    anchors = [a for a, _s in drawn]
    held_outlets = {a.outlet for a, s in drawn if s != "dev"}
    admit = {a.url_key for a in candidates if not a.url_key.endswith("/2")}  # two of three documents are long
    want = {"dev": 4, "test": 2, "reserve": 3}
    extras = drafting.top_up_splits(candidates, "GS-T", seed=7, drawn=anchors, want=want, admit=admit, label="deep")
    assert Counter(s for _a, s in extras) == want
    assert all(a.url_key in admit and a.eligible for a, _s in extras)  # admitted, LLM-eligible anchors only
    assert all(a.day <= 14 and a.outlet not in held_outlets for a, s in extras if s == "dev")
    assert all(a.day >= 15 and a.outlet in held_outlets for a, s in extras if s != "dev")  # the held-out test pool
    assert not {a.url_key for a, _s in extras} & {a.url_key for a in anchors}  # none drawn twice
    assert drafting.top_up_splits(candidates, "GS-T", seed=7, drawn=anchors, want=want, admit=admit,
                                  label="deep") == extras  # fmt: skip
    with pytest.raises(ValueError, match="anchors can be drawn"):
        drafting.top_up_splits(candidates, "GS-T", seed=7, drawn=anchors, want={"dev": 4}, admit=set(), label="deep")
    other = drafting.top_up_splits(
        candidates, "GS-T", seed=99, drawn=anchors, want=want, admit=admit, label="deep", held_seed=7
    )  # a top-up seeded apart from the draw keeps the draw's held-out outlets
    assert all((a.outlet in held_outlets) == (s != "dev") for a, s in other) and other != extras


def test_review_packets_take_a_count_a_prefix_and_the_deep_view(tmp_path: Path) -> None:
    import json
    from dataclasses import replace
    from datetime import UTC, datetime
    from uuid import uuid4

    from es_eval import audit
    from es_eval.fingerprint import Prompt

    body = " ".join(f"w{i}" for i in range(900))
    drafts, views = [], {}
    for n in range(5):
        anchor = Anchor(f"river.example/news/{n}", "river.example", "local", 2, "topic:news")
        view = audit.DocumentView(uuid4(), False, "River", datetime(2026, 11, 11, tzinfo=UTC), f"Story {n}", None,
                                  body, 1, "")  # fmt: skip
        views[anchor.url_key] = replace(view, digest=audit._view_digest(view), _seal=audit._SEAL)
        output = {"query": f"q{n}", "narrative": "n", "style": "keyword"}
        drafts.append(Draft(drafting.draft_id("GS-T", anchor), "GS-T", anchor, "dev", output, "judge:gpt-6-luna@p"))
    paths = drafting.review_packets(drafts, views, Prompt("review-gs-t-deep-1", "Review."), directory=tmp_path,
                                    packets=2, prefix="review-deep", words=audit.DEEP_DETAIL_WORDS)  # fmt: skip
    assert [p.name for p in paths] == ["review-deep-001.json", "review-deep-002.json"]  # type: ignore[union-attr]
    first = json.loads(paths[0].read_text(encoding="utf-8"))  # type: ignore[union-attr]
    assert "w899" in first["input"] and len(first["drafts"]) == 3  # past word 600: the deep view
    short = drafting.review_packets(drafts[:1], views, Prompt("review-gs-t-1", "Review."), directory=tmp_path / "s")
    assert "w599" in short[0].read_text(encoding="utf-8") and "w600" not in short[0].read_text(encoding="utf-8")  # type: ignore[union-attr]


def _freeze_drafts() -> list[Draft]:
    """360 drafts, 30 of each style in each split, every one with the minimum tags (2 of each 30 deep-detail)."""
    drafts = []
    for split in ("dev", "test", "reserve"):
        for style in ("keyword", "entity", "question", "agent"):
            for i in range(30):
                anchor = Anchor(f"local{i % 6}.example/{split}/{style}/{i}", f"local{i % 6}.example", "local", 3,
                                f"topic:t{i % 8}")  # fmt: skip
                tags = [*COMMON, *(["deep-detail"] if i < 2 else [])]
                output = {"query": f"{style} {i} query", "narrative": "Relevant: it.", "as_of": "2026-09-04",
                          "style": style, "tags": tags}  # fmt: skip
                drafts.append(Draft(drafting.draft_id("GS-T", anchor), "GS-T", anchor, split, output, "judge:x@p"))
    return drafts


def test_the_freeze_refuses_unreviewed_drafts_drops_edited_copies_and_attaches_grades() -> None:
    """ADR-034: the freeze waits for every review, drops an edited item that now copies its anchor (§10.6), then
    selects §10.7's 120; Luna's grades ride on the chosen items under the judge's labeler, still provisional."""
    from es_eval import searcheval

    drafts = _freeze_drafts()
    reviews: dict[str, dict[str, Any]] = {d.draft_id: {"verdict": "accept"} for d in drafts}
    with pytest.raises(ValueError, match="1 draft"):
        searcheval.freeze_gs_t(drafts, {k: v for k, v in list(reviews.items())[1:]}, date(2026, 9, 1), seed=4,
                               labelled_at="2026-12-09T00:00:00Z", copies=lambda _item: False)  # fmt: skip
    edited = drafts[0].draft_id  # deep-detail: the selector takes every one, so only the drop keeps it out
    reviews[edited] = {"verdict": "edit", "text": "the anchor's own headline", "narrative": "Relevant: it."}
    reviews[drafts[6].draft_id] = {"verdict": "reject"}
    grades = {d.draft_id.replace("-d", "-"): {"a.example/1": 3, "a.example/2": 0} for d in drafts}
    done = searcheval.freeze_gs_t(drafts, reviews, date(2026, 9, 1), seed=4, labelled_at="2026-12-09T00:00:00Z",
                                  copies=lambda item: item["text"] == "the anchor's own headline", grades=grades,
                                  labeler="judge:gpt-6-luna@rel-1")  # fmt: skip
    assert done.kept == 359 and done.copied == [edited.replace("-d", "-")]
    assert len(done.items) == 120 and edited.replace("-d", "-") not in {i["item_id"] for i in done.items}
    assert done.verdicts[drafts[6].draft_id] == "reject" and done.verdicts[edited] == "edit"
    first = done.items[0]
    assert first["labels"] == {"grades": {"a.example/1": 3, "a.example/2": 0}}
    assert first["labeler"] == "judge:gpt-6-luna@rel-1" and first["provisional"]  # provisional until calibration
    with pytest.raises(ValueError, match="no grades"):
        searcheval.freeze_gs_t(drafts, reviews, date(2026, 9, 1), seed=4, labelled_at="2026-12-09T00:00:00Z",
                               copies=lambda _item: False, grades={})  # fmt: skip


def test_the_reference_slice_takes_the_whole_top_10_union_then_a_seeded_judged_tail() -> None:
    """§10.8: about 18 documents a query; the top 10 of the fused and the reranked runs all go in (a copy stands for
    its judged member), then other judged pool documents; a denied or ungraded document never does."""
    from es_eval import pools, searchruns

    judge = [f"d{i}" for i in range(30)]
    pool = pools.Pool("q1", judge=judge, copies={"c1": "d0"}, denied={"x"})
    graded = {k: 1 for k in judge if k != "d29"}
    ranked = {"hybrid": ["c1", *judge[1:10], "d10"], "hybrid_rerank": [f"d{i}" for i in range(5, 15)],
              "lexical": ["d28"]}  # fmt: skip
    chosen = searchruns.slice_documents(pool, ranked, graded, seed=7)
    assert chosen[:15] == [f"d{i}" for i in range(15)]  # c1 → d0; hybrid's top 10, then the reranked run's new 5
    assert len(chosen) == 18 and len(set(chosen)) == 18 and "d29" not in chosen and "x" not in chosen
    assert searchruns.slice_documents(pool, ranked, graded, seed=7) == chosen
    assert searchruns.slice_documents(pool, ranked, graded, seed=8)[14:] != chosen[14:]
    wide = {"hybrid": judge[:10], "hybrid_rerank": judge[10:20]}
    assert searchruns.slice_documents(pool, wide, graded, seed=7) == judge[:20]  # the union, even past 18


def test_reference_packets_show_each_query_the_view_luna_saw(tmp_path: Path) -> None:
    """§10.8: a deep-detail query's reference packet shows 2,000 words, as Luna's call did; any other query 600."""
    import json
    from dataclasses import replace
    from datetime import UTC, datetime
    from uuid import uuid4

    from es_eval import audit, reference
    from es_eval.fingerprint import Prompt

    body = " ".join(f"w{i}" for i in range(900))
    view = audit.DocumentView(uuid4(), False, "River", datetime(2026, 11, 11, tzinfo=UTC), "Story", None, body, 1, "")
    view = replace(view, digest=audit._view_digest(view), _seal=audit._SEAL)
    keys = {view.document_id: "river.example/1"}
    batches = [(reference.Query(q, "story", "n"), [view], keys) for q in ("gs-t-deep", "gs-t-plain")]
    words = {"gs-t-deep": audit.DEEP_DETAIL_WORDS, "gs-t-plain": audit.JUDGE_WORDS}
    written = reference.export(batches, Prompt("rel-1", "Grade."), tmp_path, seed=1, words=words)
    shown = {}
    for packet_id in written:
        packet = json.loads((tmp_path / f"{packet_id}.json").read_text(encoding="utf-8"))
        [query_id] = packet["query_ids"]
        shown[query_id] = "w899" in packet["input"], "w599" in packet["input"]
    assert shown == {"gs-t-deep": (True, True), "gs-t-plain": (False, True)}


def test_a_run_that_fell_back_or_skipped_its_rerank_is_named() -> None:
    """Review of pass 2: a query embedding that fails serves lexical, and a skipped rerank leaves the reranked run
    equal to the fused one; ``es-eval runs`` exits non-zero on either, before pools are built from the wrong runs."""
    from es_eval import searchruns

    plan = searchruns.RUN_PLAN
    served: dict[str, dict[str, int]] = {name: {str(spec.mode): 3} for name, spec in plan.items()}
    reranked = {"hybrid_rerank": 3, "production": 3}
    assert searchruns.fallbacks(searchruns.Runs({}, served, reranked=reranked), 3) == []
    served["dense_exact"] = {"semantic": 2, "lexical": 1}
    found = searchruns.fallbacks(searchruns.Runs({}, served, reranked={**reranked, "production": 2}), 3)
    assert found == [
        "dense_exact: 1 of 3 queries served ['lexical'], not semantic",
        "production: reranked 2 of 3 queries",
    ]
    assert (
        searchruns.fallbacks(searchruns.Runs({}, served, reranked={"hybrid_rerank": 3}), 3, shipped_rerank=False)[1:]
        == []
    )


# ---- GS-T's growth to the derived n (M1.9 pass 6, ADR-038: sigma 0.1961 > 0.13, n = 265 against 120) -------------


def test_growth_want_fills_each_split_to_n_shares_at_1_6_drafts_a_kept_item() -> None:
    frozen = ["dev"] * 72 + ["test"] * 24 + ["reserve"] * 24
    kept, drafts = drafting.growth_want(frozen, 265)
    assert kept == {"dev": 87, "test": 29, "reserve": 29}  # 159/53/53 is 60/20/20 of 265
    assert drafts == {"dev": 140, "test": 47, "reserve": 47}  # ceil(1.6 a kept item), split by split
    assert drafting.growth_want(frozen, 120)[0] == {"dev": 0, "test": 0, "reserve": 0}  # n not past the set: nothing
    with pytest.raises(ValueError, match="more dev"):
        drafting.growth_want(frozen, 100)  # a set never shrinks


def test_the_growth_top_up_caps_topics_at_the_grown_size() -> None:
    """The topic cap is a share of the set's size: a grown GS-T's top-up counts it over n, not over the planned 120."""
    candidates = [a for a in _candidates() if a.topic == "topic:t0"]  # one topic only
    drawn = [Anchor(f"x{i}.example/1", f"x{i}.example", "local", 1, "topic:t0") for i in range(30)]  # 30 of 120
    with pytest.raises(ValueError, match="anchors can be drawn"):
        drafting.top_up_splits(candidates, "GS-T", seed=7, drawn=drawn, want={"dev": 1}, admit={a.url_key for a in
                               candidates}, label="grow")  # fmt: skip
    more = drafting.top_up_splits(candidates, "GS-T", seed=7, drawn=drawn, want={"dev": 5},
                                  admit={a.url_key for a in candidates}, label="grow", size=265)  # fmt: skip
    assert len(more) == 5  # 35 of 265 is under 25%


def _frozen(n_dev: int = 18, n_test: int = 6, n_reserve: int = 6) -> list[dict[str, Any]]:
    """A frozen set at 60/20/20, styles in §10.7's proportions per split, the minimum tags carried by every item."""
    items: list[dict[str, Any]] = []
    for split, n in (("dev", n_dev), ("test", n_test), ("reserve", n_reserve)):
        styles = drafting._largest_remainder(n, golden.FAMILIES["GS-T"])
        k = 0
        for style, count in styles.items():
            for _ in range(count):
                items.append({"item_id": f"gs-t-f{split}{k:03d}", "split": split, "anchors": [f"f/{split}/{k}"],
                              "tags": [style, *COMMON, "deep-detail", f"topic:f{k % 6}"],
                              "anchor_scope": "local"})  # fmt: skip
                k += 1
    return items


def _growth_kept(per_style: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for split in ("dev", "test", "reserve"):
        for style in ("keyword", "entity", "question", "agent"):
            for i in range(per_style):
                items.append({"item_id": f"gs-t-g{split}{style}{i:03d}", "split": split, "anchors": [f"g/{split}/{i}"],
                              "tags": [f"style:{style}", *COMMON, f"topic:g{i % 9}"],
                              "anchor_scope": "local" if i % 2 else "national"})  # fmt: skip
    return items


def test_the_growth_selector_tops_up_each_split_and_style_to_n_without_touching_the_frozen() -> None:
    frozen = _frozen(72, 24, 24)
    assert not golden.composition_problems(golden.GoldenFile({}, frozen), "GS-T")
    chosen = drafting.select_growth(_growth_kept(60), frozen, "GS-T", 265, seed=3)
    assert Counter(item["split"] for item in chosen) == {"dev": 87, "test": 29, "reserve": 29}
    grown = [*frozen, *chosen]
    assert Counter(item["split"] for item in grown) == golden.split_shares(265)
    assert not golden.composition_problems(golden.GoldenFile({}, grown), "GS-T")
    for split, want in golden.split_shares(265).items():  # each style at its share of the grown split
        styles = Counter(t for item in grown if item["split"] == split for t in item["tags"] if t.startswith("style:"))
        assert styles == drafting._largest_remainder(want, golden.FAMILIES["GS-T"])
    assert drafting.select_growth(_growth_kept(60), frozen, "GS-T", 265, seed=3) == chosen  # seeded
    assert not {i["item_id"] for i in chosen} & {i["item_id"] for i in frozen}
    with pytest.raises(ValueError, match="dev items, 87 wanted"):
        drafting.select_growth(_growth_kept(20), frozen, "GS-T", 265, seed=3)  # too few kept: draft more


def test_the_growth_selector_names_a_topic_past_the_cap() -> None:
    frozen = _frozen(72, 24, 24)
    kept = [{**item, "tags": [t for t in item["tags"] if not t.startswith("topic:")] + ["topic:one"]}
            for item in _growth_kept(60)]  # fmt: skip
    with pytest.raises(ValueError, match="topic:one"):
        drafting.select_growth(kept, frozen, "GS-T", 265, seed=3)  # 145 of 265 on one topic
