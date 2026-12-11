"""The search report of M1.9 on S1 (spec Part 10 §10.7 "Power", §10.9, §10.14 "Reports"; Part 05 §5.3.5; REQ-D3-03,
REQ-D3-14, REQ-D3-15, REQ-C2-09, REQ-C2-14; GATE-G1 rows 1 to 5's evidence). :func:`build` assembles it from the runs'
``url_key`` lists, the grades and the golden items; :func:`render` writes its Markdown. Pure: no database, no vendor.

Every comparison is paired per query with the seeded bootstrap and reports its tag slices with n and the worst slice.
Only dev and test are read; the reserve stays unread until R6 (§10.7).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict
from typing import Any

from es_eval import golden, metrics, pools, searchgates
from es_eval.searchgates import Comparison, Verdict

__all__ = ["SHIPPED", "build", "render"]

SPLITS = ("dev", "test")
SHIPPED = "production"
DEEP = "deep-detail"
TIME = "time-sensitive"
DEEP_DETAIL_TRAIL = 0.10  # §10.9 "Deep detail": dense recall@100 trailing lexical by more than 0.10 reopens the input
BM25_GAP = 0.03  # §10.9 "BM25 gap": >= 0.03 with a lower bound > 0 opens the pg_textsearch spike
KNOWN_ITEM_MRR = 0.80  # Part 05 §5.2; GATE-G1 row 2: headlines

type Lists = Mapping[str, Mapping[str, Sequence[str]]]  # run -> query id -> url_keys
type Grades = Mapping[str, Mapping[str, int]]


def _ids(items: Sequence[Mapping[str, Any]], split: str | None = None, tag: str | None = None) -> list[str]:
    return sorted(str(i["item_id"]) for i in items
                  if (split is None or i["split"] == split) and (tag is None or tag in i["tags"]))  # fmt: skip


def _mean(values: Collection[float | None]) -> float | None:
    return metrics.mean_defined(values)


def _cmp(c: Comparison) -> dict[str, Any]:
    out = asdict(c)
    out["slices"] = [{"tag": t, "n": n, "mean_delta": m} for t, n, m in c.slices]
    return out


def _verdict(v: Verdict) -> dict[str, Any]:
    return {"adopted": v.adopted, "reason": v.reason}


def _counted(verdict: dict[str, Any], run: Mapping[str, Any]) -> dict[str, Any]:
    """A verdict kept only for a run that counts (§10.8: judged@10 >= 0.95); the rule's own outcome stays visible."""
    if run.get("counts") or not verdict["adopted"]:
        return {**verdict, "rule_met": verdict["adopted"]}
    why = f"the rule holds but the run does not count (judged@10 {run.get('judged_at_10')} < 0.95)"
    return {"adopted": False, "rule_met": True, "reason": why}


def build(  # noqa: PLR0915 -- one report, every section of §10.9
    *,
    gs_t: Sequence[Mapping[str, Any]],
    gs_k: Sequence[Mapping[str, Any]],
    first_runs: Lists,
    runs_t: Lists,
    runs_k: Lists,
    bm25: Mapping[str, Sequence[str]],
    grades: Grades,
    denied: Mapping[str, Collection[str]],
    group_of: Mapping[str, str | None],
    seed: int,
    shipped: Mapping[str, Any],
    gate_grades: Grades | None = None,
) -> dict[str, Any]:
    """The report. ``grades`` are the tuning pools' (Luna's, §10.8 "Luna keeps the tuning pools"). ``gate_grades``,
    when given, are the Opus labels of the gate-deciding unions (§10.8 "Luna fails"; REQ-F3-11): then sigma and GS-T's
    part of rho read only them (with GS-K's construction labels, Luna labels no gate input), the BM25 gap and the
    deep-detail trigger read the Opus label where there is one and Luna's elsewhere, and the tuning comparisons keep
    Luna's grades. Without them every section reads ``grades`` (Luna passed, or no union sitting yet)."""
    gate_g: Grades = grades if gate_grades is None else gate_grades
    trigger_g: Grades = (
        grades
        if gate_grades is None
        else {q: {**grades.get(q, {}), **gate_grades.get(q, {})} for q in sorted(set(grades) | set(gate_grades))}
    )
    tags = {str(i["item_id"]): list(i["tags"]) for i in gs_t}
    dev, test = _ids(gs_t, "dev"), _ids(gs_t, "test")
    gate = dev + test
    targets = searchgates.gs_k_relevant(gs_k)
    k_tags = {str(i["item_id"]): list(i["tags"]) for i in gs_k}
    k_dev, k_test = _ids(gs_k, "dev"), _ids(gs_k, "test")

    def ndcg(lists: Mapping[str, Sequence[str]]) -> dict[str, float]:
        return searchgates.per_query({q: lists[q] for q in gate if q in lists}, grades, denied)

    def mrr(lists: Mapping[str, Sequence[str]]) -> dict[str, float]:
        return {q: metrics.mrr_at_10(lists[q], targets[q]) for q in k_dev + k_test if q in lists}

    def both(base: Mapping[str, float], variant: Mapping[str, float], ids: tuple[list[str], list[str]],
             t: Mapping[str, Sequence[str]]) -> tuple[Comparison, Comparison]:  # fmt: skip
        return (searchgates.compare(base, variant, ids[0], t, split="dev", seed=seed),
                searchgates.compare(base, variant, ids[1], t, split="test", seed=seed))  # fmt: skip

    # sigma and n (§10.7 "Power"): the first judged runs, over the gate queries (dev + test).
    deltas = searchgates.sigma_deltas(first_runs["hybrid"], first_runs["hybrid_rerank"], gate_g, gate, denied)
    power = metrics.power(list(deltas.values()), planned=len(gs_t))
    judge_power = None
    if gate_grades is not None:  # Luna's provisional reading beside it, for the record (it decides nothing)
        judge_deltas = searchgates.sigma_deltas(first_runs["hybrid"], first_runs["hybrid_rerank"], grades, gate, denied)
        jp = metrics.power(list(judge_deltas.values()), planned=len(gs_t))
        judge_power = {"sigma": jp.sigma, "n": jp.n, "queries": len(judge_deltas)}

    # The runs of the shipped code on S1 (pass 4), scored.
    table = {}
    for name, lists in sorted(runs_t.items()):
        scored = ndcg(lists)
        judged = [(lists[q], grades.get(q, {}), denied.get(q, ())) for q in gate if q in lists]
        table[name] = {
            "ndcg_at_10": {
                s: _mean([scored[q] for q in ids if q in scored]) for s, ids in (("dev", dev), ("test", test))
            },
            "recall_at_100": _mean([metrics.recall_at_100(lists[q], grades.get(q, {}), denied.get(q, ()))
                                    for q in gate if q in lists]),
            "judged_at_10": pools.run_judged_at_10(judged) if judged else None,
            "counts": pools.counts(judged) if judged else False,
            "duplicate_slot_rate": _mean([metrics.duplicate_slot_rate(lists[q], group_of) for q in gate if q in lists]),
            "queries": len(scored),
        }  # fmt: skip
    k_table: dict[str, Any] = {}
    for name, lists in sorted(runs_k.items()):
        scores = mrr(lists)
        k_table[name] = {
            "mrr_at_10": _mean(list(scores.values())),
            "mrr_at_10_by_mode": {f"mode:{mode}": _mean([scores[q] for q in scores if f"mode:{mode}" in k_tags[q]])
                                  for mode in golden.KNOWN_ITEM_MODES},
            "known_item_recall_at_100": _mean([metrics.known_item_recall_at_100(lists[q], targets[q]) for q in scores]),
            "queries": len(scores),
        }  # fmt: skip

    # rho (§10.9; Part 05 §5.3.5): GS-T (grade >= 2) and GS-K (the known items), the ladder until 0.97.
    def rho_at(c: int) -> float:
        name = "dense" if c == 200 else f"dense_c{c}"
        b_t, e_t = searchgates.rho_values({q: runs_t[name][q] for q in gate}, runs_t["dense_exact"], gate_g, denied, {})
        b_k, e_k = searchgates.rho_values(runs_k[name], runs_k["dense_exact"], gate_g, denied, targets)
        return metrics.rho(b_t + b_k, e_t + e_k)

    available = [c for c in metrics.C_LADDER if ("dense" if c == 200 else f"dense_c{c}") in runs_t
                 and ("dense" if c == 200 else f"dense_c{c}") in runs_k]  # fmt: skip
    steps = metrics.rho_ladder(rho_at, [c for c in metrics.C_LADDER if c in available])
    by_set = {}
    sets: tuple[tuple[str, Mapping[str, Mapping[str, Sequence[str]]], Sequence[str], Mapping[str, Any]], ...] = (
        ("GS-T", runs_t, gate, {}),
        ("GS-K", runs_k, k_dev + k_test, targets),
    )
    for label, by_variant, ids, tg in sets:
        b, e = searchgates.rho_values(
            {q: by_variant["dense"][q] for q in ids}, by_variant["dense_exact"], gate_g, denied, tg
        )
        by_set[label] = {"rho_at_200": metrics.rho(b, e), "queries": sum(x is not None for x in e),
                         "binary_recall": _mean(b), "exact_recall": _mean(e)}  # fmt: skip
    rho = {"steps": [asdict(s) for s in steps], "by_set_at_200": by_set,
           "shipped_c": next((s.c for s in steps if s.passes), None),
           "ladder_complete": bool(steps) and (steps[-1].passes or steps[-1].c == metrics.C_LADDER[-1]),
           "needs": None if (steps and (steps[-1].passes or steps[-1].c == metrics.C_LADDER[-1]))
           else f"dense_c{metrics.C_LADDER[len(steps)]}"}  # fmt: skip

    base_t = ndcg(runs_t[SHIPPED])
    base_k = mrr(runs_k[SHIPPED])

    # BM25 gap (offline bm25s, collapsed by group as the product's lists are) and deep detail.
    bm = {q: searchgates.collapse_by_group(bm25[q], group_of) for q in gate if q in bm25}
    lexical_lists = {q: runs_t["lexical"][q] for q in gate if q in runs_t["lexical"]}
    lexical = searchgates.per_query(lexical_lists, trigger_g, denied)
    bm_scored = searchgates.per_query(bm, trigger_g, denied)
    gap = both(lexical, bm_scored, (dev, test), tags)
    gap_all = searchgates.compare(lexical, bm_scored, gate, tags, split="dev+test", seed=seed)
    bm_judged = [(bm[q], trigger_g.get(q, {}), denied.get(q, ())) for q in bm]
    lexical_judged = [(keys, trigger_g.get(q, {}), denied.get(q, ())) for q, keys in lexical_lists.items()]
    deep_ids = _ids(gs_t, tag=DEEP)
    deep_ids = [q for q in deep_ids if q in gate]

    def recall(name: str, ids: Sequence[str]) -> float | None:
        return _mean([metrics.recall_at_100(runs_t[name][q], trigger_g.get(q, {}), denied.get(q, ())) for q in ids])

    deep = {"queries": len(deep_ids), "dense_recall_at_100": recall("dense", deep_ids),
            "lexical_recall_at_100": recall("lexical", deep_ids)}  # fmt: skip
    trail = (deep["lexical_recall_at_100"] or 0.0) - (deep["dense_recall_at_100"] or 0.0)
    deep["trail"] = trail
    deep["reopens_embedding_input"] = trail > DEEP_DETAIL_TRAIL

    # Fusion variants (dev, confirmed on test, >= +0.02), under the shipped configuration and on fused order alone.
    fusion = {}
    for name in sorted(n for n in runs_t if n.startswith(("production_", "hybrid_")) and n != "hybrid_rerank"):
        base = base_t if name.startswith("production_") else ndcg(runs_t["hybrid"])
        d, t = both(base, ndcg(runs_t[name]), (dev, test), tags)
        fusion[name] = {"dev": _cmp(d), "test": _cmp(t),
                        "verdict": _counted(_verdict(searchgates.fusion_verdict(d, t)), table[name])}  # fmt: skip

    # The recency grid (the dev time-sensitive slice; dev overall; test).
    time_dev = [q for q in dev if TIME in tags[q]]
    recency = {}
    for name in sorted(n for n in runs_t if n.startswith("recency_")):
        variant = ndcg(runs_t[name])
        slice_dev = searchgates.compare(base_t, variant, time_dev, tags, split="dev time-sensitive", seed=seed)
        d, t = both(base_t, variant, (dev, test), tags)
        rule = _verdict(searchgates.recency_verdict(slice_dev, d, t))
        recency[name] = {"time_sensitive_dev": _cmp(slice_dev), "dev": _cmp(d), "test": _cmp(t),
                         "verdict": _counted(rule, table[name])}  # fmt: skip
    best_recency = max((n for n in recency if recency[n]["verdict"]["adopted"]),
                       key=lambda n: recency[n]["time_sensitive_dev"]["delta"], default=None)  # fmt: skip

    # Relaxation and head length (dev GS-T + GS-K, holding on test).
    tuning = {}
    for name in sorted(n for n in runs_t if n.startswith(("relax_", "head_"))):
        if name not in runs_k:
            continue
        t_pair = both(base_t, ndcg(runs_t[name]), (dev, test), tags)
        k_pair = both(base_k, mrr(runs_k[name]), (k_dev, k_test), k_tags)
        rule = _verdict(searchgates.tuning_verdict(t_pair, k_pair))
        tuning[name] = {"gs_t": {"dev": _cmp(t_pair[0]), "test": _cmp(t_pair[1])},
                        "gs_k": {"dev": _cmp(k_pair[0]), "test": _cmp(k_pair[1])},
                        "verdict": _counted(rule, table[name])}  # fmt: skip

    headline = k_table.get(SHIPPED, {}).get("mrr_at_10_by_mode", {}).get("mode:headline")
    adopted = {
        "fusion": sorted(n for n, v in fusion.items() if v["verdict"]["adopted"] and n.startswith("production_")),
        "recency": best_recency,
        "relaxation": sorted(n for n, v in tuning.items() if n.startswith("relax_") and v["verdict"]["adopted"]),
        "head": sorted(n for n, v in tuning.items() if n.startswith("head_") and v["verdict"]["adopted"]),
        "c": rho["shipped_c"],
    }
    return {
        "banner": golden.BANNER,
        "snapshot": "S1",
        "splits_read": list(SPLITS),
        "reserve": "unread until R6 (§10.7)",
        "shipped": dict(shipped),
        "power": {"sigma": power.sigma, "n": power.n, "planned": power.planned, "grows": power.grows,
                  "size": power.size, "queries": len(deltas), "delta": metrics.GATE_DELTA,
                  "growth_above": metrics.SIGMA_GROWTH, "runs": "hybrid_rerank - hybrid, the first judged runs",
                  "labels": "judge" if gate_grades is None else "reference", "judge_reading": judge_power},
        "labels_by_section": {
            "power": "judge" if gate_grades is None else "reference",
            "rho": "judge + construction" if gate_grades is None else "reference + construction",
            "known_item": "construction",
            "bm25_gap_deep_detail": "judge" if gate_grades is None else "reference where labelled, else judge",
            "tuning": "judge",
        },
        "runs_gs_t": table,
        "runs_gs_k": k_table,
        "known_item": {"headline_mrr_at_10": headline, "threshold": KNOWN_ITEM_MRR,
                       "passes": headline is not None and headline >= KNOWN_ITEM_MRR,
                       "overall_mrr_at_10": k_table.get(SHIPPED, {}).get("mrr_at_10")},
        "rho": rho,
        "bm25_gap": {"dev": _cmp(gap[0]), "test": _cmp(gap[1]), "dev_test": _cmp(gap_all),
                     "bm25_judged_at_10": pools.run_judged_at_10(bm_judged) if bm_judged else None,
                     "lexical_judged_at_10": pools.run_judged_at_10(lexical_judged) if lexical_judged else None,
                     "bm25_counts": bool(bm_judged) and pools.counts(bm_judged),
                     "rule_met": gap_all.delta >= BM25_GAP and gap_all.lower > 0,
                     "opens_pg_textsearch_spike": (bool(bm_judged) and pools.counts(bm_judged)
                                                   and gap_all.delta >= BM25_GAP and gap_all.lower > 0)},
        "deep_detail": deep,
        "fusion": fusion,
        "recency": recency,
        "relaxation_head": tuning,
        "adopted": adopted,
    }  # fmt: skip


_LABELS_LINE = {
    "judge": "Relevance grades are Luna's (`judge:gpt-6-luna@rel-1`); GS-K's labels are by construction.",
    "reference": 'Luna failed calibration (`m1.9-calibration.md`), so §10.8 "Luna fails" applies: sigma and GS-T\'s '
    "part of rho read only the Opus labels of the gate-deciding unions (`reference:claude-opus-5.5-xhigh@rel-1`), "
    "GS-K's labels are by construction, the BM25 gap and deep detail read Opus's label where there is one and Luna's "
    "elsewhere, and the tuning comparisons read Luna's pool grades (Luna keeps the tuning pools).",
}


def _labels_line(by_section: Mapping[str, str] | None) -> str:
    return _LABELS_LINE["reference" if by_section and by_section.get("power") == "reference" else "judge"]


def _f(value: float | None, places: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def render(report: Mapping[str, Any]) -> str:
    p = report["power"]
    rho = report["rho"]
    lines = [
        "# M1.9 — search evaluation on S1: sigma and n, rho, known items and §10.9's checks",
        "",
        f"**{report['banner']}.** " + _labels_line(report.get("labels_by_section")) + " Dev and test only; the "
        "reserve is unread until R6.",
        "",
        "Shipped configuration: " + ", ".join(f"`{k}` {v}" for k, v in sorted(report["shipped"].items())) + ".",
        "",
        "## sigma and n (§10.7, REQ-D3-03)",
        "",
        f"sigma = {_f(p['sigma'])} over {p['queries']} gate queries ({p['runs']}); n = {p['n']} at δ {p['delta']} "
        f"(80% power, one-sided 5%); planned {p['planned']}. "
        + (
            f"sigma passes {p['growth_above']}: GS-T grows to {p['size']}."
            if p["grows"]
            else f"sigma is not above {p['growth_above']}: GS-T stays at {p['planned']}."
        )
        + (
            ""
            if not p.get("judge_reading")
            else f" On Luna's pool grades (provisional, deciding nothing) sigma was {_f(p['judge_reading']['sigma'])}, "
            f"n = {p['judge_reading']['n']}."
        ),
        "",
        "## rho (REQ-C2-09, REQ-D3-14; Part 05 §5.3.5)",
        "",
        "| C | rho | ≥ 0.97 |",
        "|---|---|---|",
    ]
    lines += [f"| {s['c']} | {_f(s['rho'])} | {'yes' if s['passes'] else 'no'} |" for s in rho["steps"]]
    lines += [""] + [f"- {name} at C = 200: rho {_f(v['rho_at_200'])} over {v['queries']} queries (binary recall@100 "
                     f"{_f(v['binary_recall'])}, exact {_f(v['exact_recall'])})."
                     for name, v in sorted(rho["by_set_at_200"].items())]  # fmt: skip
    lines += [
        "",
        f"Shipped C: {rho['shipped_c'] if rho['shipped_c'] is not None else 'none passes'}"
        + ("" if rho["needs"] is None else f" (the next step, {rho['needs']}, is not run yet)")
        + ".",
        "",
    ]
    ki = report["known_item"]
    lines += [
        "## Known items (GATE-G1 row 2; Part 05 §5.2)",
        "",
        f"Headline MRR@10 {_f(ki['headline_mrr_at_10'])} against {ki['threshold']}: "
        f"{'passes' if ki['passes'] else 'fails'}. All GS-K (dev and test): {_f(ki['overall_mrr_at_10'])}.",
        "",
        "| run | MRR@10 | headline | rare keywords | known-item recall@100 | n |",
        "|---|---|---|---|---|---|",
    ]
    for name, v in sorted(report["runs_gs_k"].items()):
        m = v["mrr_at_10_by_mode"]
        by_headline, by_keywords = _f(m.get("mode:headline")), _f(m.get("mode:rare-keywords"))
        lines.append(f"| {name} | {_f(v['mrr_at_10'])} | {by_headline} | {by_keywords} | "
                     f"{_f(v['known_item_recall_at_100'])} | {v['queries']} |")  # fmt: skip
    lines += ["", "## GS-T runs (nDCG@10, recall@100 at grade ≥ 2, judged@10, duplicate-slot rate)", "",
              "| run | nDCG@10 dev | nDCG@10 test | recall@100 | judged@10 | counts | dup. slots |",
              "|---|---|---|---|---|---|---|"]  # fmt: skip
    for name, v in sorted(report["runs_gs_t"].items()):
        lines.append(f"| {name} | {_f(v['ndcg_at_10']['dev'])} | {_f(v['ndcg_at_10']['test'])} | "
                     f"{_f(v['recall_at_100'])} | {_f(v['judged_at_10'], 3)} | {'yes' if v['counts'] else 'no'} | "
                     f"{_f(v['duplicate_slot_rate'], 3)} |")  # fmt: skip
    bm = report["bm25_gap"]
    dd = report["deep_detail"]
    lines += [
        "",
        "## BM25 gap (§10.9; REQ-D3-15)",
        "",
        f"Offline `bm25s` minus `lexical`, nDCG@10 on dev + test: {bm['dev_test']['delta']:+.4f} (one-sided 95% lower "
        f"bound {bm['dev_test']['lower']:+.4f}; dev {bm['dev']['delta']:+.4f}, test {bm['test']['delta']:+.4f}); "
        f"`bm25s` judged@10 {_f(bm['bm25_judged_at_10'], 3)}"
        + ("" if bm.get("lexical_judged_at_10") is None else f", `lexical` {_f(bm['lexical_judged_at_10'], 3)}")
        + ". Revisit verdict: "
        + (
            "the gap opens the `pg_textsearch` spike."
            if bm["opens_pg_textsearch_spike"]
            else "undecided: the gap passes the rule, but `bm25s` does not count (judged@10 below 0.95, §10.8); "
            "its top 10 must be judged first."
            if bm["rule_met"]
            else "no spike (the gap is below 0.03 or its lower bound is not above 0)."
        ),
        "",
        "## Deep detail (§10.9)",
        "",
        f"Over {dd['queries']} deep-detail queries, dense recall@100 {_f(dd['dense_recall_at_100'])} against lexical "
        f"{_f(dd['lexical_recall_at_100'])} (dense trails by {dd['trail']:+.4f}). Revisit verdict: "
        + (
            "the embedding input reopens."
            if dd["reopens_embedding_input"]
            else "the embedding input stands (dense does not trail by more than 0.10)."
        ),
        "",
        "## Fusion variants (dev, confirmed on test; adopted at ≥ +0.02)",
        "",
        "| variant | dev Δ | dev lower | test Δ | worst slice (dev) | adopted | reason |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, v in sorted(report["fusion"].items()):
        d, t = v["dev"], v["test"]
        lines.append(f"| {name} | {d['delta']:+.4f} | {d['lower']:+.4f} | {t['delta']:+.4f} | "
                     f"{d['worst_slice']} {_f(d['worst_slice_delta'])} | {'yes' if v['verdict']['adopted'] else 'no'} "
                     f"| {v['verdict']['reason']} |")  # fmt: skip
    lines += [
        "",
        "## Recency grid (dev time-sensitive slice; ship at ≥ +0.01, dev ≥ -0.005, not worse on test)",
        "",
        "| variant | time-sensitive dev Δ | dev Δ | test Δ | adopted | reason |",
        "|---|---|---|---|---|---|",
    ]
    for name, v in sorted(report["recency"].items()):
        lines.append(f"| {name} | {v['time_sensitive_dev']['delta']:+.4f} (n {v['time_sensitive_dev']['n']}) | "
                     f"{v['dev']['delta']:+.4f} | {v['test']['delta']:+.4f} | "
                     f"{'yes' if v['verdict']['adopted'] else 'no'} | {v['verdict']['reason']} |")  # fmt: skip
    lines += ["", "## Relaxation and head length (dev GS-T + GS-K, holding on test; ≥ +0.01)", "",
              "| variant | GS-T dev Δ | GS-T test Δ | GS-K dev Δ MRR | GS-K test Δ MRR | adopted | reason |",
              "|---|---|---|---|---|---|---|"]  # fmt: skip
    for name, v in sorted(report["relaxation_head"].items()):
        lines.append(f"| {name} | {v['gs_t']['dev']['delta']:+.4f} | {v['gs_t']['test']['delta']:+.4f} | "
                     f"{v['gs_k']['dev']['delta']:+.4f} | {v['gs_k']['test']['delta']:+.4f} | "
                     f"{'yes' if v['verdict']['adopted'] else 'no'} | {v['verdict']['reason']} |")  # fmt: skip
    a = report["adopted"]
    lines += [
        "",
        "## Tuned values (REQ-C2-14; Part 05 §5.13 item 10)",
        "",
        f"- C: {a['c']}",
        f"- Fusion: {a['fusion'] or 'unchanged'}",
        f"- Recency: {a['recency'] or 'unchanged'}",
        f"- Relaxation: {a['relaxation'] or 'unchanged'}",
        f"- Head length: {a['head'] or 'unchanged'}",
        "",
    ]
    return "\n".join(lines)
