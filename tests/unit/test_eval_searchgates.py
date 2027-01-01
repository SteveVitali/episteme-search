"""M1.9 pass 4's search-gate tools (spec Part 10 §10.7 "Power", §10.8 "Luna counts only when all hold", §10.9; Part 05
§5.3.5; Appendix G "M1.9"; REQ-D3-03, REQ-D3-10, REQ-D3-14, REQ-D3-15, REQ-C2-09, REQ-C2-14): calibration pairs,
sigma's deltas, rho's per-query recalls, the verdicts of §10.9's checks, the variant settings, the fusion swaps, the
caching Voyage client, GS-K's rare-keyword queries, the top-up and the measurements. Tier 1: no network, no vendor."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from es_eval import gatereport, gaterun, metrics, pools, searchgates, variants
from es_eval.calibration import Pair, calibrate, label_plan
from es_eval.searchgates import Comparison
from es_eval.variants import CachingVoyage, Variant, embed_key, minmax_fuse, rerank_key, rrf_fuse

from es.config.search import SearchSettings
from es.search.collapse import Candidate, Kept, Key
from es.search.fuse import fuse
from es.vendors.voyage import EmbedResult, RerankResult
from tests.fakes.voyage import replay_key

# ---- calibration pairs and the report ------------------------------------------------------------------------------


def test_calibration_pairs_pair_each_reference_label_and_report_the_unpaired() -> None:
    reference = [("q1", "a", 3), ("q1", "b", 0), ("q2", "c", 2)]
    pairs, missing = searchgates.calibration_pairs(reference, {"q1": {"a": 2, "b": 0}})
    assert pairs == [Pair("q1", "a", 2, 3), Pair("q1", "b", 0, 0)]  # a: the other side, b: the reference
    assert missing == [("q2", "c")]  # never silently dropped


def _calibration(luna_shift: int = 0) -> Any:
    judge = [Pair(f"q{i % 8}", f"d{i}", min(3, i % 4 + luna_shift), i % 4) for i in range(80)]
    same = [Pair(p.query_id, p.url_key, p.b, p.b) for p in judge]
    return calibrate(judge, same, same, seed=1, resamples=200)


def test_the_calibration_report_states_each_threshold_and_the_fallback() -> None:
    passing = _calibration()
    report = gaterun.calibration_report(
        passing, label_plan(passing, 96), missing={"luna": []},
        inputs={"judge": {"prompt_version": "rel-1", "prompt_sha256": "0" * 64, "model_returned": "gpt-6-luna"},
                "files": {}},
    )  # fmt: skip
    assert report["banner"] == "model-labelled, not human-validated"
    assert "inter-model agreement" in report["kind"]
    assert {c["figure"] for c in report["checks"]} == {
        "binary_kappa", "binary_kappa_lower", "quadratic_kappa", "bias", "retest_kappa", "retest_gap",
        "repeat_agreement"}  # fmt: skip
    assert report["passes"] and not report["switch"]["fallback_taken"]
    assert "not taken" in gaterun.render_calibration(report)
    failing = _calibration(luna_shift=2)  # Luna grades two above Opus: the bias fails
    plan = label_plan(failing, 96)
    failed = gaterun.calibration_report(
        failing,
        plan,
        missing={},
        inputs={
            "judge": {"prompt_version": "rel-1", "prompt_sha256": "0" * 64, "model_returned": "gpt-6-luna"},
            "files": {},
        },
    )
    assert not failed["passes"] and failed["switch"]["fallback_taken"] and failed["switch"]["opus_packets"] == 144
    assert "was taken" in gaterun.render_calibration(failed)


def test_calibration_refuses_judging_sessions_that_returned_two_models() -> None:
    one = {"sessions": [{"model_returned": ["gpt-6-luna"]}, {"model_returned": ["gpt-6-luna"]}]}
    assert gaterun.returned_model([one]) == "gpt-6-luna"
    with pytest.raises(ValueError, match="one returned model"):
        gaterun.returned_model([one, {"sessions": [{"model_returned": ["gpt-6-luna-2027"]}]}])


# ---- sigma, rho and the comparisons ---------------------------------------------------------------------------------


def test_sigma_deltas_are_reranked_minus_fused_ndcg_per_gate_query() -> None:
    grades = {"q1": {"a": 3, "b": 0}, "q2": {"c": 2}}
    deltas = searchgates.sigma_deltas({"q1": ["b", "a"], "q2": ["c"]}, {"q1": ["a", "b"], "q2": ["c"]}, grades,
                                      ["q1", "q2"])  # fmt: skip
    assert deltas["q2"] == 0.0
    assert deltas["q1"] == pytest.approx(1 - metrics.ndcg_at_10(["b", "a"], grades["q1"]))
    assert metrics.power(list(deltas.values()), planned=120).sigma > 0


def test_rho_values_read_gs_t_grades_and_gs_k_known_items_on_the_same_queries() -> None:
    grades = {"t1": {"a": 2, "b": 3, "c": 0}}
    binary = {"t1": ["a", "c"], "k1": ["x", "z"], "k2": ["n"]}
    exact = {"t1": ["a", "b"], "k1": ["y"], "k2": ["n"]}
    b, e = searchgates.rho_values(binary, exact, grades, {}, {"k1": {"y", "z"}, "k2": {"m"}})
    assert (b, e) == ([1.0, 0.0, 0.5], [1.0, 0.0, 1.0])  # k1: a group member found; k2: neither; t1: 1 of 2
    assert metrics.rho(b, e) == pytest.approx((1.5 / 3) / (2 / 3))


def test_collapse_by_group_keeps_the_first_copy_of_each_group() -> None:
    assert searchgates.collapse_by_group(["a", "b", "c", "d"], {"a": "g", "b": "g", "c": None}) == ["a", "c", "d"]


def test_compare_pairs_per_query_and_finds_the_worst_slice() -> None:
    base = {f"q{i}": 0.5 for i in range(20)}
    variant = {f"q{i}": 0.5 + (0.1 if i < 10 else -0.05) for i in range(20)}
    tags = {f"q{i}": ["all", "low" if i >= 10 else "high"] for i in range(20)}
    c = searchgates.compare(base, variant, list(base), tags, split="dev", seed=3)
    assert c.n == 20 and c.delta == pytest.approx(0.025)
    assert c.worst_slice == "all" and c.worst_slice_holds  # only slices of n >= 15 are ruled
    assert any(name == "low" and n == 10 and d == pytest.approx(-0.05) for name, n, d in c.slices)


def _c(delta: float, *, holds: bool = True) -> Comparison:
    return Comparison("dev", 30, 0.5, 0.5 + delta, delta, delta - 0.01, delta + 0.01, None, None, holds)


def test_fusion_is_adopted_only_at_plus_0_02_confirmed_on_test() -> None:
    assert searchgates.fusion_verdict(_c(0.02), _c(0.0)).adopted
    assert not searchgates.fusion_verdict(_c(0.019), _c(0.05)).adopted
    assert not searchgates.fusion_verdict(_c(0.03), _c(-0.001)).adopted
    assert not searchgates.fusion_verdict(_c(0.03), _c(0.01, holds=False)).adopted


def test_the_recency_grid_rule() -> None:
    assert searchgates.recency_verdict(_c(0.01), _c(-0.005), _c(0.0)).adopted
    assert not searchgates.recency_verdict(_c(0.009), _c(0.0), _c(0.0)).adopted  # the slice gain
    assert not searchgates.recency_verdict(_c(0.02), _c(-0.006), _c(0.0)).adopted  # dev overall
    assert not searchgates.recency_verdict(_c(0.02), _c(0.0), _c(-0.001)).adopted  # worse on test


def test_relaxation_and_head_need_a_dev_gain_that_holds_on_test_without_the_other_falling() -> None:
    assert searchgates.tuning_verdict((_c(0.01), _c(0.001)), (_c(0.0), _c(0.0))).adopted
    assert searchgates.tuning_verdict((_c(0.0), _c(0.0)), (_c(0.02), _c(0.01))).adopted
    assert not searchgates.tuning_verdict((_c(0.009), _c(0.02)), (_c(0.0), _c(0.0))).adopted
    assert not searchgates.tuning_verdict((_c(0.02), _c(0.0)), (_c(0.0), _c(0.0))).adopted  # no gain on test
    assert not searchgates.tuning_verdict((_c(0.02), _c(0.01)), (_c(-0.001), _c(0.0))).adopted  # GS-K falls


# ---- variants -----------------------------------------------------------------------------------------------------


def test_variant_settings_patch_the_shipped_settings() -> None:
    shipped = SearchSettings()
    assert Variant().settings(shipped) == shipped
    s = Variant(rerank=False, recency="neutral", weights=(2, 1), relax=(40, "1/2"), candidates=400).settings(shipped)
    assert (s.rerank.rerank_enabled, s.recency.recency_floor, s.fusion.rrf_weights) == (False, 1.0, (2, 1))
    assert (s.lexical.relax_min_hits, str(s.lexical.relax_fraction), s.dense.candidates) == (40, "1/2", 400)
    grid = Variant(recency=(0.6, 24.0)).settings(shipped).recency
    assert (grid.recency_floor, grid.recency_half_life_h) == (0.6, 24.0)


def test_no_variant_run_reads_the_reserve() -> None:
    items = [{"split": "dev"}, {"split": "test"}, {"split": "reserve"}]
    assert gaterun.variant_queries(items, ["dev", "test"]) == items[:2]
    with pytest.raises(ValueError, match="R6"):
        gaterun.variant_queries(items, ["dev", "reserve"])


def test_only_r6s_admission_reads_the_reserve() -> None:
    items = [{"split": "dev"}, {"split": "test"}, {"split": "reserve"}]
    assert gaterun.variant_queries(items, ["reserve"], r6=True) == items[2:]
    parser = argparse.ArgumentParser()
    gaterun.add_commands(parser.add_subparsers(dest="command"))
    needed = ["--golden", "g", "--dsn", "d", "--dsn-api", "a", "--env-file", "e", "--cache", "c", "--out", "o",
              "--report", "r", "--group", "base"]  # fmt: skip
    assert parser.parse_args(["variants", *needed]).r6 is False  # R6's admission is never the default
    assert parser.parse_args(["variants", *needed, "--r6", "--splits", "reserve"]).r6 is True


def _kept(names: list[str], ids: dict[str, UUID]) -> tuple[Kept, ...]:
    at = datetime(2026, 11, 1, tzinfo=UTC)
    return tuple(Kept(Key(False, ids[n]), r, Candidate(ids[n], None, at)) for r, n in enumerate(names, start=1))


def test_rrf_fuse_at_60_is_the_products_fusion_and_k_changes_the_order() -> None:
    ids = {n: uuid4() for n in "abcdef"}
    lexical, dense = _kept(list("abcd"), ids), _kept(list("efab"), ids)
    product = [f.key for f in fuse(lexical, dense, {}, (1, 1))]
    assert [f.key for f in rrf_fuse(60)(lexical, dense, {}, (1, 1))] == product
    assert [f.f for f in rrf_fuse(20)(lexical, dense, {}, (1, 1))] != [f.f for f in fuse(lexical, dense, {}, (1, 1))]


def test_minmax_fuse_combines_the_normalized_leg_scores() -> None:
    ids = {n: uuid4() for n in "abcde"}
    lexical, dense = _kept(["a", "b", "e"], ids), _kept(["c", "a", "d"], ids)
    scores = {"lexical": {ids["a"]: 0.9, ids["b"]: 0.5, ids["e"]: 0.1},
              "dense": {ids["c"]: 0.8, ids["a"]: 0.75, ids["d"]: 0.7}}  # fmt: skip
    fused = minmax_fuse(scores)(lexical, dense, {}, (1, 1))
    # normalized: lexical a 1, b 0.5, e 0; dense c 1, a 0.5, d 0; half each: a 0.75, c 0.5, b 0.25, d and e 0
    assert [f.representative.document_id for f in fused[:3]] == [ids["a"], ids["c"], ids["b"]]
    weighted = minmax_fuse(scores)(lexical, dense, {}, (1, 3))  # 1:3 toward dense: c 0.75 passes a 0.625
    assert weighted[0].representative.document_id == ids["c"]


class _Real:
    def __init__(self) -> None:
        self.embedded: list[list[str]] = []
        self.reranked: list[list[str]] = []

    def embed(self, texts: list[str], **_kw: Any) -> EmbedResult:
        self.embedded.append(list(texts))
        return EmbedResult(tuple((float(len(t)), 0.0) for t in texts), 7 * len(texts))

    def rerank(self, query: str, documents: list[str], **_kw: Any) -> RerankResult:
        self.reranked.append(list(documents))
        return RerankResult(tuple(len(d) / 10 for d in documents), 3 * len(documents))


def test_the_caching_client_calls_once_per_text_and_pair_and_survives_a_restart(tmp_path: Path) -> None:
    real = _Real()
    path = tmp_path / "cache.jsonl"
    client = CachingVoyage(lambda: real, path)
    kw = {"model": "voyage-4-lite", "input_type": "query", "output_dimension": 2, "output_dtype": "float"}
    first = client.embed(["one"], **kw)  # type: ignore[arg-type]
    again = client.embed(["one"], **kw)  # type: ignore[arg-type]
    assert first.vectors == again.vectors and real.embedded == [["one"]] and again.total_tokens == 0
    client.rerank("q", ["aa", "bbb"], model="rerank-3-lite")
    out = client.rerank("q", ["bbb", "cccc"], model="rerank-3-lite")
    assert real.reranked == [["aa", "bbb"], ["cccc"]]  # only the unscored document is sent
    assert out.scores == (0.3, 0.4) and out.total_tokens == 3
    assert client.calls == {"embed": 1, "rerank": 2} and len(client.latency_ms["rerank"]) == 2
    restarted = CachingVoyage(lambda: pytest.fail("no call after a restart"), path)
    assert restarted.rerank("q", ["aa", "cccc"], model="rerank-3-lite").scores == (0.2, 0.4)
    assert restarted.embed(["one"], **kw).vectors == first.vectors  # type: ignore[arg-type]


def test_recording_keys_are_the_replay_keys() -> None:
    assert embed_key("voyage-4-lite", 1024, "query", "x") == replay_key("voyage-4-lite", 1024, "query", "x")
    assert rerank_key("rerank-3-lite", "q", "d") != rerank_key("rerank-3-lite", "q", "e")
    assert variants.as_float16([0.1, 1 / 3]) == [pytest.approx(0.1, abs=1e-4), pytest.approx(1 / 3, abs=1e-4)]


# ---- GS-K's queries, the top-up and the measurements ---------------------------------------------------------------


def test_rare_keywords_keep_the_three_rarest_headline_words_in_order() -> None:
    tokens = [(1, "The", None), (2, "Mayor's", "mayor"), (3, "zoning", "zone"), (4, "-plan", "plan"),
              (5, "for", None), (6, "Zoning", "zone"), (7, "Burley,", "burley")]  # fmt: skip
    ndoc = {"mayor": 900, "zone": 40, "plan": 300, "burley": 2}
    assert gaterun.rare_keywords(tokens, ndoc) == "zoning plan Burley"  # no leading '-', no comma, one word a lexeme
    assert gaterun.rare_keywords(tokens[:2], ndoc) == "Mayor's"  # fewer than 3: all of them


def test_the_top_up_adds_new_members_and_a_later_copy_joins_its_group(tmp_path: Path) -> None:
    path = tmp_path / "pools.json"
    path.write_text(json.dumps({"q1": {"judge": ["a"], "copies": {}, "denied": [], "unreadable": []}}))
    members = {"a": pools.Member("a", group="g"), "b": pools.Member("b", group="g"), "c": pools.Member("c")}
    pooled = gaterun.read_pools(path, members)
    added = gaterun.top_up(pooled, [{"run": {"q1": ["b", "c", "a"], "q9": ["z"]}}], members)
    assert added == {"q1": ["c"]}  # b copies a's group: it inherits, it is not judged again
    assert pooled["q1"].copies == {"b": "a"}


def test_tokens_a_word_and_latency_summaries() -> None:
    summary = gaterun.tokens_a_word([(130, 100, False), (20, 10, True)])
    assert summary["all"]["tokens_a_word"] == pytest.approx(150 / 110)
    assert summary["full_text"]["tokens_a_document"] == 130 and summary["teaser_only"]["documents"] == 1
    lat = gaterun.latency([100.0, 200.0, 900.0, 1200.0], 1000.0)
    assert lat["p50_ms"] == 200.0 and lat["max_ms"] == 1200.0 and lat["past_deadline"] == 0.25
    assert gaterun.latency([], 800.0) == {"calls": 0}


# ---- the report ----------------------------------------------------------------------------------------------------


def _item(i: int, split: str, tags: list[str]) -> dict[str, Any]:
    return {"item_id": f"t{i}", "split": split, "tags": tags}


def test_the_gates_report_on_a_small_fixture() -> None:
    gs_t = [_item(i, "dev" if i < 4 else "test" if i < 6 else "reserve", ["time-sensitive", "deep-detail"])
            for i in range(7)]  # fmt: skip
    gs_k = [{"item_id": "k1", "split": "dev", "tags": ["mode:headline"], "anchors": ["ka"],
             "labels": {"group": ["ka"]}},
            {"item_id": "k2", "split": "test", "tags": ["mode:rare-keywords"], "anchors": ["kb"],
             "labels": {"group": ["kb", "kc"]}}]  # fmt: skip
    grades = {f"t{i}": {"a": 3, "b": 1, "c": 0} for i in range(7)}
    good, poor = {f"t{i}": ["a", "b", "c"] for i in range(7)}, {f"t{i}": ["c", "b", "a"] for i in range(7)}
    runs_t = {name: good for name in ("production", "hybrid", "lexical", "dense", "dense_exact",
                                       "production_k20", "recency_0.6_24h", "head_200")}  # fmt: skip
    runs_t["hybrid_k20"] = poor
    runs_k = {"production": {"k1": ["ka"], "k2": ["x", "kc"]}, "dense": {"k1": ["ka"], "k2": ["kc"]},
              "dense_exact": {"k1": ["ka"], "k2": ["kb"]}, "lexical": {"k1": ["ka"], "k2": []},
              "head_200": {"k1": ["ka"], "k2": ["kc"]}}  # fmt: skip
    report = gatereport.build(gs_t=gs_t, gs_k=gs_k, first_runs={"hybrid": poor, "hybrid_rerank": good},
                              runs_t=runs_t, runs_k=runs_k, bm25=good, grades=grades, denied={},
                              group_of={}, seed=5, shipped={"dense.candidates": 200})  # fmt: skip
    assert report["power"]["queries"] == 6  # dev and test only: the reserve stays unread
    assert report["rho"]["shipped_c"] == 200 and report["rho"]["steps"][0]["rho"] == pytest.approx(1.0)
    assert report["known_item"]["headline_mrr_at_10"] == 1.0 and report["known_item"]["passes"]
    assert report["runs_gs_k"]["production"]["mrr_at_10_by_mode"]["mode:rare-keywords"] == 0.5
    assert not report["fusion"]["hybrid_k20"]["verdict"]["adopted"]  # it loses on dev
    assert report["relaxation_head"]["head_200"]["gs_k"]["dev"]["delta"] == 0.0
    assert report["adopted"]["c"] == 200 and report["adopted"]["fusion"] == []
    text = gatereport.render(report)
    assert "model-labelled, not human-validated" in text and "Shipped C: 200" in text


def test_gate_unions_take_both_top_10s_by_member_without_labelled_or_denied_pairs() -> None:
    ranked = {
        "hybrid": {"q1": [f"h{i}" for i in range(12)], "q2": ["a", "b"], "q3": ["x"]},
        "hybrid_rerank": {"q1": ["h1", "c9", "h0", "r1"] + [f"r{i}" for i in range(2, 12)], "q2": ["b", "d"]},
        "lexical": {"q1": ["lex"]},
    }
    copies = {"q1": {"c9": "h9"}}  # a copy stands for its judged member
    denied = {"q1": {"h2"}}
    labelled = {"q2": {"a": 2, "b": 0, "d": 1}, "q3": {}}
    union = searchgates.gate_unions(ranked, copies, denied, labelled, ["q1", "q2", "q3"])
    assert union["q1"][:10] == ["h0", "h1", "h3", "h4", "h5", "h6", "h7", "h8", "h9", "r1"]
    assert "h10" not in union["q1"] and "r10" not in union["q1"] and "lex" not in union["q1"]  # top 10s only
    assert union["q1"][10:] == ["r2", "r3", "r4", "r5", "r6", "r7"]  # h2 denied; c9 counted as h9
    assert "q2" not in union  # the reference slice labelled its whole union
    assert union["q3"] == ["x"]


def test_the_writer_side_reads_live_in_one_module_the_read_lints_name() -> None:
    from es_eval import writerside

    from es.search.lexical import LexicalFilters, level_sql
    from tests.lint.reads import ARTICLE_WRITERS

    assert "eval/es_eval/writerside.py".startswith(tuple(ARTICLE_WRITERS))
    for module in ("variants", "gaterun", "searchgates", "gatereport"):  # the rest of the evaluation is request side
        assert not f"eval/es_eval/{module}.py".startswith(tuple(ARTICLE_WRITERS))
    statement = writerside.head_join(level_sql(LexicalFilters(datetime(2026, 11, 1, tzinfo=UTC)), exclude_level1=False))
    assert "JOIN documents d USING (document_id)" in statement and "LEFT JOIN document_texts x" in statement
    assert "listable" in statement  # the level's own bounds are kept
    with pytest.raises(ValueError, match="changed"):
        writerside.head_join("SELECT 1")


def test_a_run_that_does_not_count_is_never_adopted_and_an_unjudged_bm25_is_undecided() -> None:
    from es_eval.gatereport import _counted

    rule_met = {"adopted": True, "reason": "dev +0.03"}
    assert _counted(rule_met, {"counts": True, "judged_at_10": 0.99})["adopted"]
    refused = _counted(rule_met, {"counts": False, "judged_at_10": 0.94})
    assert not refused["adopted"] and refused["rule_met"] and "does not count" in refused["reason"]
    assert _counted({"adopted": False, "reason": "dev -0.01"}, {"counts": False}) == {
        "adopted": False, "reason": "dev -0.01", "rule_met": False,
    }  # fmt: skip

    gs_t = [_item(i, "dev" if i < 4 else "test", ["time-sensitive"]) for i in range(6)]
    gs_k = [{"item_id": "k1", "split": "dev", "tags": ["mode:headline"], "anchors": ["ka"],
             "labels": {"group": ["ka"]}}]  # fmt: skip
    grades = {f"t{i}": {"a": 3, "b": 1, "c": 0} for i in range(6)}
    poor = {f"t{i}": ["c", "b", "a"] for i in range(6)}
    runs_t = {name: poor for name in ("production", "hybrid", "lexical", "dense", "dense_exact")}
    runs_k = {name: {"k1": ["ka"]} for name in ("production", "dense", "dense_exact")}
    bm25 = {f"t{i}": ["a", "x1", "x2", "x3", "x4", "x5", "x6", "x7", "x8", "x9"] for i in range(6)}  # mostly unjudged
    report = gatereport.build(gs_t=gs_t, gs_k=gs_k, first_runs={"hybrid": poor, "hybrid_rerank": poor},
                              runs_t=runs_t, runs_k=runs_k, bm25=bm25, grades=grades, denied={},
                              group_of={}, seed=5, shipped={})  # fmt: skip
    gap = report["bm25_gap"]
    assert gap["rule_met"] and not gap["bm25_counts"] and not gap["opens_pg_textsearch_spike"]
    assert "undecided" in gatereport.render(report)


def test_with_opus_gate_labels_sigma_and_rho_read_only_them_and_tuning_keeps_lunas_grades() -> None:
    """§10.8 "Luna fails" (REQ-F3-11): the gate-deciding readings take the Opus labels of the unions and no Luna grade;
    the triggers take Opus's label where there is one; the tuning comparisons keep Luna's pool grades."""
    gs_t = [_item(i, "dev" if i < 4 else "test", ["time-sensitive", "deep-detail"]) for i in range(6)]
    gs_k = [{"item_id": "k1", "split": "dev", "tags": ["mode:headline"], "anchors": ["ka"],
             "labels": {"group": ["ka"]}}]  # fmt: skip
    luna = {f"t{i}": {"a": 3, "b": 1, "c": 0} for i in range(6)}
    opus = {f"t{i}": {"a": 0, "b": 1, "c": 3} if i < 5 else {"a": 3, "b": 1, "c": 0} for i in range(6)}  # 5 reversed
    first = {"hybrid": {f"t{i}": ["a", "b", "c"] for i in range(6)},
             "hybrid_rerank": {f"t{i}": ["c", "b", "a"] for i in range(6)}}  # fmt: skip
    runs_t = {name: first["hybrid"] for name in ("production", "hybrid", "lexical", "recency_0.6_24h")}
    runs_t["dense"] = {f"t{i}": ["a", "b"] for i in range(6)}  # the binary leg misses c, Opus's relevant document
    runs_t["dense_exact"] = {f"t{i}": ["a", "c"] for i in range(6)}
    runs_k = {name: {"k1": ["ka"]} for name in ("production", "dense", "dense_exact")}
    kwargs: dict[str, Any] = {"gs_t": gs_t, "gs_k": gs_k, "first_runs": first, "runs_t": runs_t, "runs_k": runs_k,
                              "bm25": first["hybrid_rerank"], "grades": luna, "denied": {}, "group_of": {}, "seed": 5,
                              "shipped": {}}  # fmt: skip
    without = gatereport.build(**kwargs)
    with_opus = gatereport.build(**kwargs, gate_grades=opus)
    # sigma: rerank lifts c to the top. Luna says that loses, Opus says it wins.
    assert without["power"]["labels"] == "judge" and without["power"]["judge_reading"] is None
    assert with_opus["power"]["labels"] == "reference"
    assert with_opus["power"]["judge_reading"]["sigma"] == without["power"]["sigma"] == 0.0  # Luna: every Δ alike
    assert with_opus["power"]["sigma"] > 0.0  # Opus: five gains and one loss
    luna_delta = searchgates.sigma_deltas(first["hybrid"], first["hybrid_rerank"], luna, [f"t{i}" for i in range(6)])
    assert all(d < 0 for d in luna_delta.values())
    # rho's GS-T part: the binary leg keeps a (Luna's only relevant document) and misses c (Opus's).
    assert with_opus["rho"]["by_set_at_200"]["GS-T"]["rho_at_200"] == pytest.approx(1 / 6)  # only t5 keeps it
    assert without["rho"]["by_set_at_200"]["GS-T"]["rho_at_200"] == 1.0
    # The BM25 gap reads Opus where labelled: bm25s (c first) beats lexical (a first) under Opus, loses under Luna.
    assert with_opus["bm25_gap"]["dev_test"]["delta"] > 0 > without["bm25_gap"]["dev_test"]["delta"]
    # Tuning keeps Luna's grades: the recency variant's comparison is the same either way.
    assert with_opus["recency"] == without["recency"]
    assert with_opus["labels_by_section"]["tuning"] == "judge"
    assert "Luna fails" in gatereport.render(with_opus) and "Luna fails" not in gatereport.render(without)


def test_bm25_unions_take_the_collapsed_top_10_after_denied_by_member_without_labelled_pairs() -> None:
    """D-M1.9-10: the pairs Opus labels are exactly those the BM25 gap's judged@10 reads (collapsed by group, denied
    documents removed first), less the pairs Opus already labelled."""
    bm25 = {"q1": ["s1", "s2", "d1", *[f"k{i}" for i in range(12)]], "q2": ["a", "b"], "q3": ["z"]}
    group_of = {"s1": "g", "s2": "g"}  # s2 is s1's syndicated copy: the collapsed list keeps s1
    copies = {"q1": {"k0": "m0"}}  # a pool copy stands for its member
    denied = {"q1": {"d1"}}
    labelled = {"q1": {"k1": 2}, "q2": {"a": 0, "b": 1}}
    union = searchgates.bm25_unions(bm25, group_of, copies, denied, labelled, ["q1", "q2", "q3"])
    assert union["q1"] == ["s1", "m0", *[f"k{i}" for i in range(2, 9)]]  # s2 collapsed, d1 out, k1 labelled
    assert "k9" not in union["q1"]  # the top 10 after the denied document: s1, k0 .. k8
    assert "q2" not in union and union["q3"] == ["z"]
