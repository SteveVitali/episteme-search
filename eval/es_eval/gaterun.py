"""M1.9 pass 4's ``es-eval`` commands (spec Part 10 §10.7 to §10.9): ``repeat`` (Luna's second judgment of the
reference pairs, §10.8 "Luna repeat agreement"), ``calibrate`` (§10.8's figures against the Opus reference, the
report and the calibration book's record, REQ-D3-10, REQ-F3-10, REQ-F3-11). The logic is ``es_eval.calibration`` and
``es_eval.searchgates``; only ``repeat`` calls a vendor (Luna, in Batch, through ``es_eval.judges``' gates, §10.14
line 3).
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from es.clock import Clock
from es.config.search import SEARCH_FILE
from es_eval import calibration, golden, judges, pools, reference, searchgates, searchruns, writerside
from es_eval.audit import Purpose, read_documents
from es_eval.fingerprint import CalibrationBook, JudgeKey, Prompt
from es_eval.keys import read_environment_file
from es_eval.spend import PlannedCall
from es_eval.variants import Variant

__all__ = [
    "GROUPS",
    "RUN_STEPS",
    "add_commands",
    "calibration_report",
    "keywords_at",
    "known_item_queries",
    "rare_keyword_positions",
    "read_labels",
    "render_calibration",
    "variant_queries",
]

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "eval" / "manifests" / "s1.jsonl"
GS_T = REPO / "eval" / "golden" / "gs-t.jsonl"
SLICE = REPO / "eval" / "reports" / "m1.9-reference-slice.json"
REPORTS = REPO / "eval" / "reports"
JUDGE_EFFORT = "low"  # §10.8: judges run at effort low
LUNA = "gpt-6-luna"


def add_commands(commands: Any) -> None:  # noqa: PLR0915 -- one parser per step of pass 4
    rep = commands.add_parser("repeat", help="Luna's second judgment of the reference pairs (paid; §10.8; M1.9)")
    rep.add_argument("--golden", type=Path, default=GS_T)
    rep.add_argument("--slice", type=Path, default=SLICE, help="`es-eval slice` report (the reference pairs)")
    rep.add_argument("--dsn", required=True)
    rep.add_argument("--env-file", required=True, type=Path)
    rep.add_argument("--manifest", type=Path, default=MANIFEST)
    rep.add_argument("--seed", required=True, type=int, help="the repeat's call order (not the first judgment's)")
    rep.add_argument("--run-id", required=True)
    rep.add_argument("--grades", required=True, type=Path, help="the repeat's grades (outside git; resumed)")
    rep.add_argument("--report", type=Path, default=REPORTS / "m1.9-judging-repeat.json")

    cal = commands.add_parser("calibrate", help="Luna against the Opus reference: §10.8's figures (M1.9)")
    cal.add_argument("--golden", type=Path, default=GS_T)
    cal.add_argument("--reference", required=True, type=Path, help="`es-eval import` labels of the reference slice")
    cal.add_argument("--retest", required=True, type=Path, help="`es-eval import` labels of the retest")
    cal.add_argument("--luna", required=True, type=Path, help="Luna's pool grades (`es-eval judge`)")
    cal.add_argument("--repeat", required=True, type=Path, help="Luna's repeat grades (`es-eval repeat`)")
    cal.add_argument("--judging", required=True, nargs="+", type=Path, help="the judging reports (returned models)")
    cal.add_argument("--seed", required=True, type=int)
    cal.add_argument("--run-id", required=True)
    cal.add_argument("--gate-queries", type=int, default=96, help="the gate's queries (dev + test at M1 and M3)")
    cal.add_argument("--book", type=Path, default=None, help="the calibration book (default: eval/calibration.jsonl)")
    cal.add_argument("--report", type=Path, default=REPORTS / "m1.9-calibration.json")

    top = commands.add_parser("topup", help="new runs' top 20 join GS-T's pools; Luna judges the new members (paid)")
    top.add_argument("--golden", type=Path, default=GS_T)
    top.add_argument("--runs", required=True, nargs="+", type=Path, help="ranked url_key lists: {run: {query: keys}}")
    top.add_argument("--pools", required=True, type=Path, help="the pools so far (`es-eval judge` or a top-up)")
    top.add_argument("--grades", required=True, nargs="+", type=Path, help="every grade so far (none is paid twice)")
    top.add_argument("--dsn", required=True)
    top.add_argument("--env-file", required=True, type=Path)
    top.add_argument("--manifest", type=Path, default=MANIFEST)
    top.add_argument("--seed", required=True, type=int)
    top.add_argument("--run-id", required=True)
    top.add_argument("--out-pools", required=True, type=Path)
    top.add_argument("--out-grades", required=True, type=Path, help="the new grades (outside git; resumed)")
    top.add_argument("--report", required=True, type=Path)

    bm = commands.add_parser("bm25", help="the offline bm25s baseline on S1 over GS-T's queries (§10.9; M1.9)")
    bm.add_argument("--golden", type=Path, default=GS_T)
    bm.add_argument("--splits", nargs="+", default=["dev", "test"])
    bm.add_argument("--dsn", required=True)
    bm.add_argument("--manifest", type=Path, default=MANIFEST)
    bm.add_argument("--out", required=True, type=Path, help="{'bm25': {query: url_keys}} (outside git)")

    gt = commands.add_parser("gates", help="sigma and n, rho, known-item MRR and §10.9's checks from the runs (M1.9)")
    gt.add_argument("--gs-t", type=Path, default=GS_T)
    gt.add_argument("--gs-k", type=Path, default=REPO / "eval" / "golden" / "gs-k.jsonl")
    gt.add_argument("--first-runs", required=True, type=Path, help="the pool runs (sigma from the first judged runs)")
    gt.add_argument("--gs-t-runs", required=True, type=Path, help="`es-eval variants` lists of GS-T")
    gt.add_argument("--gs-k-runs", required=True, type=Path, help="`es-eval variants` lists of GS-K")
    gt.add_argument("--bm25", required=True, type=Path)
    gt.add_argument("--pools", required=True, type=Path)
    gt.add_argument("--grades", required=True, nargs="+", type=Path, help="the tuning pools' grades (Luna's)")
    gt.add_argument("--opus", nargs="+", type=Path, default=None,
                    help="`es-eval import` labels of the reference slice and the gate unions (§10.8)")  # fmt: skip
    gt.add_argument("--calibration", type=Path, default=REPORTS / "m1.9-calibration.json")
    gt.add_argument("--dsn", required=True)
    gt.add_argument("--seed", required=True, type=int)
    gt.add_argument("--report", type=Path, default=REPORTS / "m1.9-search-gates.json")
    gt.add_argument("--shipped-config", type=Path, default=SEARCH_FILE,
                    help="the search settings file the variant runs were made under (their `production`)")  # fmt: skip

    un = commands.add_parser("unions", help="Opus packets for GS-T's gate-deciding unions when Luna fails (§10.8)")
    un.add_argument("--golden", type=Path, default=GS_T)
    un.add_argument("--splits", nargs="+", default=["dev", "test"], help="the gate queries (the reserve at R6)")
    un.add_argument("--r6", action="store_true", help="R6's row 9: admits --splits reserve (ADR-094)")
    un.add_argument("--runs", type=Path, default=None, help="the first judged runs ({run: {query: url_keys}})")
    un.add_argument("--pools", required=True, type=Path, help="the pools (copies, denied and unreadable documents)")
    un.add_argument("--reference", required=True, nargs="+", type=Path, help="Opus's labels so far (not asked twice)")
    un.add_argument("--dsn", required=True)
    un.add_argument("--manifest", type=Path, default=MANIFEST)
    un.add_argument("--seed", required=True, type=int)
    un.add_argument("--out", required=True, type=Path, help="the packets' directory (outside git: article text)")
    un.add_argument("--bm25", type=Path, default=None,
                    help="`es-eval bm25` lists: label bm25s's top 10 instead (§10.9 BM25 gap; D-M1.9-10)")  # fmt: skip
    un.add_argument("--prefix", default=None, help="the packets' name (default union, or bm25 with --bm25)")
    un.add_argument("--union-out", type=Path, default=None,
                    help="write the pairs here (outside git); the report holds their counts and sha256")  # fmt: skip
    un.add_argument("--report", type=Path, default=None,
                    help="default m1.9-gate-unions.json, or m1.9-bm25-unions.json with --bm25")  # fmt: skip

    me = commands.add_parser("measure", help="Appendix G's M1.9 measurements (tokens a word, Voyage latency, pools)")
    me.add_argument("--dsn", required=True)
    me.add_argument("--first", type=int, default=10_000, help="the first documents by ingest order (§5.13 item 3)")
    me.add_argument("--variants", required=True, nargs="+", type=Path, help="`es-eval variants` reports (latency)")
    me.add_argument("--judging", required=True, nargs="+", type=Path, help="`es-eval judge`/`topup` reports")
    me.add_argument("--report", type=Path, default=REPORTS / "m1.9-measurements.json")

    nd = commands.add_parser("ndoc", help="each lexeme's document frequency on S1 (outside git; M1.9)")
    nd.add_argument("--dsn", required=True)
    nd.add_argument("--out", required=True, type=Path)

    var = commands.add_parser("variants", help="§10.9's runs and variants on S1 through the pipeline (Voyage; M1.9)")
    var.add_argument("--golden", required=True, type=Path)
    var.add_argument("--group", required=True, choices=sorted(GROUPS))
    var.add_argument("--only", nargs="*", default=None, help="the group's variants to run (default: all)")
    var.add_argument("--splits", nargs="+", default=["dev", "test"], help="never the reserve before R6 (§10.7)")
    var.add_argument("--r6", action="store_true", help="R6's row 9: admits --splits reserve (ADR-094)")
    var.add_argument("--limit", type=int, default=None, help="the first n queries (a trial)")
    var.add_argument("--dsn", required=True)
    var.add_argument("--dsn-api", required=True)
    var.add_argument("--env-file", required=True, type=Path)
    var.add_argument("--manifest", type=Path, default=MANIFEST)
    var.add_argument("--ndoc", type=Path, default=None, help="`es-eval ndoc` output (relaxation's built frequencies)")
    var.add_argument("--cache", required=True, type=Path, help="the vectors and rerank scores (outside git)")
    var.add_argument("--out", required=True, type=Path, help="the ranked url_key lists (outside git)")
    var.add_argument("--report", required=True, type=Path)


def read_labels(path: Path) -> list[tuple[str, str, int]]:
    """``es-eval import`` labels or ``es-eval judge`` grades, as (query id, url_key, grade)."""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [(str(r["query_id"]), str(r["url_key"]), int(r["grade"])) for r in rows]


def _by_query(rows: Sequence[tuple[str, str, int]]) -> dict[str, dict[str, int]]:
    grades: dict[str, dict[str, int]] = {}
    for query_id, url_key, grade in rows:
        grades.setdefault(query_id, {})[url_key] = grade
    return grades


def _prompt() -> Prompt:
    version = searchruns.RELEVANCE_PROMPT
    return Prompt(version, (REPO / "eval" / "prompts" / f"{version}.md").read_text(encoding="utf-8"))


def _manifest_pins(path: Path) -> tuple[int, str]:
    from es_eval import s1, searcheval  # noqa: PLC0415 -- the manifest readers

    header, _rows = s1.read_manifest(path)
    return int(header["read_model_watermark"]), searcheval.manifest_digest(path)


_KEYS_TO_IDS = "SELECT url_key, document_id FROM listable_documents WHERE url_key = ANY (%s)"


def _repeat(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    """Every reference pair judged again by Luna in fresh calls (the same views, another seeded grouping and order),
    so repeat agreement measures Luna against itself (§10.8)."""
    watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    items = {str(item["item_id"]): item for item in golden.read_golden_file(args.golden).items}
    pairs: dict[str, list[str]] = json.loads(args.slice.read_text(encoding="utf-8"))["slice"]
    pooled = {q: pools.Pool(q, judge=list(keys), copies={}, denied=set()) for q, keys in pairs.items()}
    done = _by_query(read_labels(args.grades)) if args.grades.exists() else {}
    prompt = _prompt()
    rounds: list[int] = []
    with psycopg.connect(args.dsn, autocommit=True) as conn:

        def read_views(keys: Any) -> dict[str, Any]:
            ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [list(keys)]).fetchall()}
            views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)
            by_id = {i: k for k, i in ids.items()}
            return {by_id[i]: view for i, view in views.items()}

        def open_judge(n: int) -> judges.JudgeSession:
            rounds.append(n)
            return judges.open_session(
                run_id=f"{args.run_id}-r{len(rounds)}", role="relevance", prompt=prompt, schema_name="relevance_grades",
                schema=searchruns.JUDGE_SCHEMA,
                plan=PlannedCall("3", "openai", LUNA, JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, count=n, batch=True),
                connect=lambda: judges.openai_transport(environment), watermark=watermark, calibrating=True,
                clock=clock,
            )  # fmt: skip

        reference._outside_git(args.grades.parent)

        def save(judged: searchruns.Judged) -> None:
            searchruns.write_jsonl(args.grades, [{"query_id": q, "url_key": k, "grade": g}
                                                 for q, grades in sorted(judged.grades.items())
                                                 for k, g in sorted(grades.items())])  # fmt: skip

        judged = searchruns.judge_pools(items, pooled, read_views, open_judge, seed=args.seed, done=done, save=save)
    save(judged)
    graded = sum(len(g) for g in judged.grades.values())
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "what": "Luna's repeat judgment of the reference pairs (§10.8 'Luna repeat agreement')",
              "golden_sha256": searchruns.file_sha256(args.golden), "slice_sha256": searchruns.file_sha256(args.slice),
              "pairs": sum(map(len, pairs.values())), "queries": len(pairs), "seed": args.seed,
              "prompt_version": prompt.version, "prompt_sha256": prompt.sha256, "judged": graded,
              "unreadable": sum(len(v) for v in judged.unreadable.values()), "failed_calls": judged.failed_calls,
              "already_judged": sum(len(v) for v in done.values()), "sessions": judged.sessions,
              "grades_sha256": searchruns.file_sha256(args.grades), "grades_where": "outside git (§10.6)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"repeat: {report['pairs']} pairs over {len(pairs)} queries; {graded} graded, {judged.failed_calls} failed "
          f"call(s) after retry, {report['unreadable']} unreadable")  # fmt: skip
    return 0 if judged.failed_calls == 0 else 1


JUDGE_MAX_INPUT = 45_000  # as ``es_eval.commands``: the prompt, the query and 10 documents of up to 2,000 words
JUDGE_MAX_OUTPUT = 6_000


def returned_model(reports: Sequence[Mapping[str, Any]]) -> str:
    """The one model string every judging session of Luna's grades answered with; more than one is refused, since a
    calibration records the returned model the run then requires (§10.8 "Change of judge")."""
    found = {m for r in reports for s in r.get("sessions", []) for m in s.get("model_returned", [])}
    if len(found) != 1:
        raise ValueError(f"the judging sessions returned {sorted(found)}; calibration needs one returned model")
    return str(found.pop())


def calibration_report(
    cal: calibration.Calibration,
    plan: calibration.LabelPlan,
    *,
    missing: Mapping[str, Sequence[tuple[str, str]]],
    inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """§10.8's report: every figure with its threshold and check, per-tag κ, the interval's design effect, the switch
    (``LabelPlan``) and the banner; the figures are inter-model agreement, not accuracy."""
    t = calibration.THRESHOLDS
    f = cal.figures
    rows = [
        ("binary_kappa", "binary κ (grade ≥ 2)", f["binary_kappa"], f"≥ {t['binary_kappa']}"),
        ("binary_kappa_lower", "90% query-cluster bootstrap lower bound of binary κ", f["binary_kappa_lower_90"],
         f"≥ {t['binary_kappa_lower']}"),
        ("quadratic_kappa", "quadratic-weighted κ", f["quadratic_kappa"], f"≥ {t['quadratic_kappa']}"),
        ("bias", "mean grade bias (Luna - Opus)", f["bias"], f"within ±{t['bias']}"),
        ("retest_kappa", "Opus retest κ (binary)", f["retest_kappa"], f"≥ {t['retest_kappa']}"),
        ("retest_gap", "Luna's binary κ against the Opus retest κ", f["binary_kappa"] - f["retest_kappa"],
         f"at most {t['retest_gap']} below"),
        ("repeat_agreement", "Luna repeat agreement (same grade twice)", f["repeat_agreement"],
         f"≥ {t['repeat_agreement']}"),
    ]  # fmt: skip
    return {
        "banner": golden.BANNER,
        "kind": "inter-model agreement (Luna against the Opus reference), not accuracy",
        "judge": {"role": "relevance", "model": LUNA, "effort": JUDGE_EFFORT, **inputs["judge"]},
        "reference": "Claude Opus 5.5 at xhigh in sessions (reference:claude-opus-5.5-xhigh@rel-1)",
        "figures": dict(f),
        "checks": [
            {"figure": key, "what": what, "value": value, "threshold": threshold, "holds": cal.checks[key]}
            for key, what, value, threshold in rows
        ],
        "passes": cal.passes,
        "opus_stable": cal.opus_stable,
        "interval": {
            "design_effect": f["design_effect"],
            "icc_assumed": f["icc_assumed"],
            "binary_kappa_se_bootstrap": f["binary_kappa_se"],
        },
        "per_tag": {tag: dict(v) for tag, v in cal.per_tag.items()},
        "switch": {
            "gate_labeler": plan.gate_labeler,
            "opus_packets": plan.opus_packets,
            "luna_labels_gate": plan.luna_labels_gate,
            "luna_keeps_tuning": plan.luna_keeps_tuning,
            "void": plan.void,
            "reason": plan.reason,
            "fallback_taken": plan.gate_labeler != "judge",
        },
        "unpaired": {name: [list(p) for p in pairs] for name, pairs in missing.items()},
        "inputs": dict(inputs["files"]),
    }


def render_calibration(report: Mapping[str, Any]) -> str:
    """The report as Markdown (no article text: ids, figures and thresholds only)."""
    f = report["figures"]
    lines = [
        "# M1.9 — Luna's relevance calibration against the Opus reference (S1)",
        "",
        f"**{report['banner']}.** These figures are {report['kind']}.",
        "",
        f"- Judge: `{report['judge']['model']}` (returned `{report['judge']['model_returned']}`), prompt "
        f"`{report['judge']['prompt_version']}` (sha256 `{report['judge']['prompt_sha256'][:12]}`), effort "
        f"`{report['judge']['effort']}`.",
        f"- Reference: {report['reference']}; {f['pairs']} pairs over {f['queries']} GS-T queries; retest "
        f"{f['retest_pairs']} pairs; Luna's repeat {f['repeat_pairs']} pairs.",
        f"- Bootstrap: {f['resamples']} query-cluster resamples, seed {f['seed']}.",
        "",
        "| figure | value | threshold | holds |",
        "|---|---|---|---|",
    ]
    lines += [f"| {c['what']} | {c['value']:.3f} | {c['threshold']} | {'yes' if c['holds'] else 'no'} |"
              for c in report["checks"]]  # fmt: skip
    i = report["interval"]
    switch = report["switch"]
    lines += [
        "",
        f"Interval: cluster design effect {i['design_effect']:.2f} at the assumed intra-class correlation "
        f"{i['icc_assumed']}; the bootstrap standard error of binary κ is {i['binary_kappa_se_bootstrap']:.3f}.",
        "",
        f"**Verdict: Luna {'passes' if report['passes'] else 'fails'}.** {switch['reason']}.",
        "The fallback (Opus labels the gate-deciding unions, REQ-F3-11) was "
        + ("taken." if switch["fallback_taken"] else "not taken."),
        "",
        "Binary κ per tag (pairs):",
        "",
    ]
    lines += [f"- `{tag}`: {v['binary_kappa']:.3f} ({int(v['pairs'])})" for tag, v in sorted(report["per_tag"].items())]
    unpaired = {name: len(v) for name, v in report["unpaired"].items() if v}
    lines += ["", f"Unpaired reference pairs: {unpaired or 'none'}.", ""]
    return "\n".join(lines)


def _calibrate(args: argparse.Namespace, clock: Clock) -> int:
    """§10.8's calibration from the labels kept outside git; the report and its record in the calibration book."""
    items = golden.read_golden_file(args.golden).items
    tags = {str(item["item_id"]): list(item["tags"]) for item in items}
    reference_rows = read_labels(args.reference)
    luna = _by_query(read_labels(args.luna))
    judge_pairs, judge_missing = searchgates.calibration_pairs(reference_rows, luna)
    retest_pairs, retest_missing = searchgates.calibration_pairs(
        [(q, k, g) for q, k, g in read_labels(args.retest)], _by_query(reference_rows)
    )
    repeat_pairs, repeat_missing = searchgates.calibration_pairs(
        [(q, k, g) for q, k, g in read_labels(args.repeat)], luna
    )
    cal = calibration.calibrate(judge_pairs, retest_pairs, repeat_pairs, seed=args.seed, tags=tags)
    plan = calibration.label_plan(cal, args.gate_queries)
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.judging]
    model_returned = returned_model(reports)
    prompt = _prompt()
    inputs = {
        "judge": {"prompt_version": prompt.version, "prompt_sha256": prompt.sha256, "model_returned": model_returned},
        "files": {name: searchruns.file_sha256(path) for name, path in
                  (("reference", args.reference), ("retest", args.retest), ("luna", args.luna),
                   ("repeat", args.repeat), ("golden", args.golden))},
    }  # fmt: skip
    missing = {"luna": judge_missing, "retest": retest_missing, "repeat": repeat_missing}
    report = calibration_report(cal, plan, missing=missing, inputs=inputs)
    key = JudgeKey.of("relevance", LUNA, prompt, JUDGE_EFFORT)
    book = CalibrationBook(args.book) if args.book is not None else CalibrationBook()
    record = calibration.record(book, clock, key, cal, model_returned=model_returned, run_id=args.run_id)
    report["record"] = {
        "verdict": record.verdict,
        "at": record.at,
        "run_id": record.run_id,
        "book": "eval/calibration.jsonl",
    }
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.report.with_suffix(".md").write_text(render_calibration(report), encoding="utf-8")
    checks = ", ".join(f"{c['figure']} {'ok' if c['holds'] else 'FAIL'}" for c in report["checks"])
    print(f"calibrate: {len(judge_pairs)} pairs; {checks}; verdict {record.verdict}; {plan.reason}")
    return 0


def read_pools(path: Path, members: Mapping[str, pools.Member] | None = None) -> dict[str, pools.Pool]:
    """The pools file as ``Pool`` objects; with ``members``, each judged member is again its group's representative,
    so a later copy of the group joins as a copy (§10.8 "Copies"), not as a new member."""
    found = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for q, p in found.items():
        pool = pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                          denied=set(p["denied"]) | set(p.get("unreadable", [])))  # fmt: skip
        for key in pool.judge:
            member = (members or {}).get(key)
            if member is not None and member.group is not None and member.copy_link:
                pool._rep.setdefault(member.group, key)
        out[q] = pool
    return out


def write_pools(path: Path, pooled: Mapping[str, pools.Pool], unreadable: Mapping[str, Sequence[str]]) -> None:
    reference._outside_git(path.parent)
    rows = {
        q: {
            "judge": p.judge,
            "copies": p.copies,
            "denied": sorted(p.denied),
            "unreadable": sorted(unreadable.get(q, [])),
        }
        for q, p in sorted(pooled.items())
    }
    path.write_text(json.dumps(rows, sort_keys=True) + "\n", encoding="utf-8")


def top_up(
    pooled: Mapping[str, pools.Pool],
    runs: Sequence[Mapping[str, Mapping[str, Sequence[str]]]],
    members: Mapping[str, pools.Member],
) -> dict[str, list[str]]:
    """Each run's top 20 into its query's pool (``pools.top_up``); returns the new members to judge by query."""
    added: dict[str, list[str]] = {}
    for lists in runs:
        for _name, by_query in sorted(lists.items()):
            for q, ranked in sorted(by_query.items()):
                if q in pooled:
                    added.setdefault(q, []).extend(pools.top_up(pooled[q], ranked, members))
    return {q: keys for q, keys in added.items() if keys}


def _topup(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    """The pools grow by every new run's top 20 (§10.8 "Unjudged": new runs top up the pool); Luna grades only the new
    members, under its passing calibration (``judges.open_session`` refuses otherwise)."""
    watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    items = {str(item["item_id"]): item for item in golden.read_golden_file(args.golden).items}
    runs = [json.loads(path.read_text(encoding="utf-8")) for path in args.runs]
    prior = _by_query([row for path in args.grades for row in read_labels(path)])
    resumed = _by_query(read_labels(args.out_grades)) if args.out_grades.exists() else {}
    done = {q: {**prior.get(q, {}), **resumed.get(q, {})} for q in set(prior) | set(resumed)}
    prompt = _prompt()
    rounds: list[int] = []
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        before = json.loads(args.pools.read_text(encoding="utf-8"))
        keys = sorted(
            {k for p in before.values() for k in p["judge"]}
            | {k for lists in runs for by_q in lists.values() for ks in by_q.values() for k in ks[:20]}
        )
        members = pools.read_members(conn, keys)
        pooled = read_pools(args.pools, members)
        added = top_up(pooled, runs, members)

        def read_views(wanted: Any) -> dict[str, Any]:
            ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [list(wanted)]).fetchall()}
            views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)
            by_id = {i: k for k, i in ids.items()}
            return {by_id[i]: view for i, view in views.items()}

        def open_judge(n: int) -> judges.JudgeSession:
            rounds.append(n)
            return judges.open_session(
                run_id=f"{args.run_id}-r{len(rounds)}", role="relevance", prompt=prompt, schema_name="relevance_grades",
                schema=searchruns.JUDGE_SCHEMA,
                plan=PlannedCall("2", "openai", LUNA, JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, count=n, batch=True),
                connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
            )  # fmt: skip

        def save(judged: searchruns.Judged) -> None:  # only this top-up's grades; the earlier files stay as they are
            rows = [
                {"query_id": q, "url_key": k, "grade": g}
                for q, by_k in sorted(judged.grades.items())
                for k, g in sorted(by_k.items())
                if k not in prior.get(q, {})
            ]
            searchruns.write_jsonl(args.out_grades, rows)

        reference._outside_git(args.out_grades.parent)
        todo = {q: pooled[q] for q in added}
        judged = searchruns.judge_pools(items, todo, read_views, open_judge, seed=args.seed, done=done, save=save)
    save(judged)
    unreadable = {q: list(p.get("unreadable", [])) for q, p in before.items()}
    for q, keys_ in judged.unreadable.items():
        unreadable[q] = sorted(set(unreadable.get(q, [])) | set(keys_))
    write_pools(args.out_pools, pooled, unreadable)
    new_grades = read_labels(args.out_grades) if args.out_grades.exists() else []
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "what": "the pools topped up by the pass-4 runs' top 20 (§10.8 'Unjudged')",
              "runs": {path.name: sorted(json.loads(path.read_text(encoding="utf-8"))) for path in args.runs},
              "queries_topped_up": len(added), "added": sum(map(len, added.values())), "judged": len(new_grades),
              "grades": {str(g): sum(1 for _q, _k, x in new_grades if x == g) for g in (0, 1, 2, 3)},
              "unreadable": sum(len(v) for v in judged.unreadable.values()), "failed_calls": judged.failed_calls,
              "seed": args.seed, "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
              "sessions": judged.sessions, "labels": "Luna's grades under its passing calibration (§10.8)",
              "grades_sha256": searchruns.file_sha256(args.out_grades) if args.out_grades.exists() else None,
              "pools_sha256": searchruns.file_sha256(args.out_pools), "where": "outside git (§10.6)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"topup: {report['added']} new member(s) over {len(added)} queries; {len(new_grades)} graded; "
          f"{judged.failed_calls} failed call(s); {report['unreadable']} unreadable")  # fmt: skip
    return 0 if judged.failed_calls == 0 else 1


# ---- runs and variants (§10.9) -------------------------------------------------------------------------------------

_SHIPPED = Variant()
_NEUTRAL = {"recency": "neutral"}
BASE = {
    "production": _SHIPPED,  # the shipped configuration: hybrid, rerank as configured, recency as configured
    "hybrid": Variant(rerank=False, **_NEUTRAL),  # type: ignore[arg-type]
    "hybrid_rerank": Variant(rerank=True, **_NEUTRAL),  # type: ignore[arg-type]
    "lexical": Variant(mode="lexical", rerank=False, **_NEUTRAL),  # type: ignore[arg-type]
    "dense": Variant(mode="semantic", rerank=False, **_NEUTRAL),  # type: ignore[arg-type]  # binary top C, rescored
    "dense_exact": Variant(mode="semantic", rerank=False, exact=True, **_NEUTRAL),  # type: ignore[arg-type]
}
GROUPS: dict[str, dict[str, Variant]] = {
    "base": BASE,
    "rho": {f"dense_c{c}": Variant(mode="semantic", rerank=False, candidates=c, recency="neutral")
            for c in (400, 600, 800, 1000)},
    "fusion": {
        **{f"production_{n}": v for n, v in (("k20", Variant(rrf_k=20)), ("k100", Variant(rrf_k=100)),
                                             ("w2-1", Variant(weights=(2, 1))), ("w1-2", Variant(weights=(1, 2))),
                                             ("minmax", Variant(minmax=True)))},
        **{f"hybrid_{n}": replace(v, rerank=False, recency="neutral") for n, v in (
            ("k20", Variant(rrf_k=20)), ("k100", Variant(rrf_k=100)), ("w2-1", Variant(weights=(2, 1))),
            ("w1-2", Variant(weights=(1, 2))), ("minmax", Variant(minmax=True)))},
    },
    "recency": {f"recency_{floor}_{hours}h": Variant(recency=(floor, float(hours)))
                for floor in (0.6, 0.75, 0.9) for hours in (24, 72, 168, 336)},
    "relax": {"relax_hits10": Variant(relax=(10, "3/5")), "relax_hits40": Variant(relax=(40, "3/5")),
              "relax_1-2": Variant(relax=(20, "1/2")), "relax_4-5": Variant(relax=(20, "4/5")),
              "relax_ndoc": Variant(ndoc=True)},
    "head": {f"head_{n}": Variant(head_words=n) for n in (60, 120, 200, 400)},
}  # fmt: skip

# The anchor's headline, and each whitespace token of it with its english lexeme (none for a stop word).
_TITLES = "SELECT url_key, title FROM listable_documents WHERE url_key = ANY (%s) AND ingest_seq <= %s"
_LEXEMES = """
SELECT n, w, (SELECT min(lexeme) FROM unnest(to_tsvector('english', w)))
  FROM unnest(regexp_split_to_array(btrim(%s), '\\s+')) WITH ORDINALITY AS t(w, n)
"""
RARE_KEYWORDS = 3
_PUNCTUATION = "\"'()[]{}.,;:!?-\u2013\u2014\u201c\u201d\u2018\u2019|*"  # stripped from a keyword's ends


def rare_keywords(
    tokens: Sequence[tuple[int, str, str | None]], ndoc: Mapping[str, int], k: int = RARE_KEYWORDS
) -> str:
    """A GS-K ``rare-keywords`` query (§10.7): the ``k`` headline words whose lexemes are rarest on S1 (fewest
    documents, then the lexeme; one word a lexeme; stop words carry none), kept in headline order and stripped of
    surrounding punctuation, so no word reads as a search operator."""
    words = {n: word for n, word, _lexeme in tokens}
    return keywords_at(words, rare_keyword_positions(tokens, ndoc, k))


def rare_keyword_positions(
    tokens: Sequence[tuple[int, str, str | None]], ndoc: Mapping[str, int], k: int = RARE_KEYWORDS
) -> list[int]:
    """The headline positions (1-based, whitespace-split) of :func:`rare_keywords`' words, in headline order: what the
    CI slice keeps instead of the query (M1.10 rebuilds it from the materialized headline with :func:`keywords_at`)."""
    first: dict[str, int] = {}
    for n, word, lexeme in tokens:
        if lexeme and word.strip(_PUNCTUATION) and lexeme not in first:
            first[lexeme] = n
    chosen = sorted(first, key=lambda lexeme: (ndoc.get(lexeme, 0), lexeme))[:k]
    return sorted(first[lexeme] for lexeme in chosen)


def keywords_at(words: Mapping[int, str], positions: Sequence[int]) -> str:
    """The query of those headline positions: each word stripped of surrounding punctuation, in headline order."""
    return " ".join(words[n].strip(_PUNCTUATION) for n in sorted(positions))


def known_item_queries(
    conn: psycopg.Connection[Any], items: Sequence[Mapping[str, Any]], ndoc: Mapping[str, int], watermark: int
) -> list[tuple[str, str]]:
    """GS-K's queries, computed at run time from the anchors in S1 and never written (§10.6): the headline, or its 3
    rarest keywords."""
    anchors = [str(item["anchors"][0]) for item in items]
    titles = dict(conn.execute(_TITLES, [anchors, watermark]).fetchall())
    queries = []
    for item in items:
        title = str(titles[item["anchors"][0]])
        if item["labels"]["mode"] == "headline":
            queries.append((str(item["item_id"]), title))
        else:
            tokens = conn.execute(_LEXEMES, [title]).fetchall()
            queries.append((str(item["item_id"]), rare_keywords(tokens, ndoc)))
    return queries


def variant_queries(
    items: Sequence[Mapping[str, Any]], splits: Sequence[str], *, r6: bool = False
) -> list[Mapping[str, Any]]:
    """The items a variant run reads: the named splits only, never the reserve, which stays unread until R6 (§10.7).
    ``r6`` is R6's own admission (``--r6``; ADR-094): the rerank gate's row 9 with the reserve reads it, once."""
    if "reserve" in splits and not r6:
        raise ValueError("the reserve is read at R6 only (§10.7)")
    return [item for item in items if item["split"] in splits]


def _read_ndoc(path: Path | None) -> dict[str, int] | None:
    return None if path is None else {str(k): int(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}


def _ndoc(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    from es_eval.variants import read_ndoc  # noqa: PLC0415

    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only; Python work between reads
        found = read_ndoc(conn)
    reference._outside_git(args.out.parent)
    args.out.write_text(json.dumps(found, sort_keys=True) + "\n", encoding="utf-8")
    print(f"ndoc: {len(found)} lexemes -> {args.out}")
    return 0


def _variants(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: M1.9's run
    from es.config.search import load_search_settings  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415
    from es_eval import s1  # noqa: PLC0415
    from es_eval.variants import CachingVoyage, run_variants  # noqa: PLC0415

    watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    golden_file = golden.read_golden_file(args.golden)
    items = variant_queries(golden_file.items, args.splits, r6=args.r6)[: args.limit]
    ndoc = _read_ndoc(args.ndoc)
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only; Python work between reads
        opt_out = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        opt_out_at = (opt_out.fetchone() or [None])[0]
        if golden_file.header["set"] == "GS-K":
            if ndoc is None:
                raise SystemExit("variants: GS-K's rare-keyword queries need --ndoc")
            queries = known_item_queries(conn, items, ndoc, watermark)
        else:
            queries = [(str(item["item_id"]), str(item["text"])) for item in items]
    variants = {n: v for n, v in GROUPS[args.group].items() if args.only is None or n in args.only}
    if any(v.ndoc for v in variants.values()) and ndoc is None:
        raise SystemExit("variants: a relaxation variant with built frequencies needs --ndoc")
    gate = OptOutGate()
    reference._outside_git(args.cache.parent)
    client = CachingVoyage(lambda: s1.voyage_eval_client(environment, gate), args.cache)
    started = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        runs = run_variants(args.dsn_api, queries, variants, load_search_settings(), client, gate=gate, ndoc=ndoc)
    except searchruns.DegradedSearchError as exc:  # nothing is written: the operator is asked
        raise SystemExit(f"variants: {exc}") from exc
    reference._outside_git(args.out.parent)
    previous = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
    args.out.write_text(json.dumps({**previous, **runs.ranked}, sort_keys=True) + "\n", encoding="utf-8")
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "watermarks_read": sorted(runs.watermarks), "voyage_training_opt_out_at": opt_out_at,
              "shipped_config_sha256": searchruns.file_sha256(SEARCH_FILE),
              "golden_sha256": searchruns.file_sha256(args.golden), "set": golden_file.header["set"],
              "group": args.group, "splits": args.splits, "queries": len(queries), "started": started,
              "finished": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
              "variants": {n: {**{k: (list(x) if isinstance(x, tuple) else x) for k, x in v.__dict__.items()},
                               "served": runs.served[n], "reranked": runs.reranked[n], "retried": runs.retried[n],
                               "seconds": round(runs.seconds[n], 1)} for n, v in variants.items()},
              "voyage": {"calls": client.calls, "tokens": client.tokens,
                         "latency_ms": {k: sorted(round(x, 1) for x in v) for k, v in client.latency_ms.items()}},
              "ranked_where": "outside git (§10.6)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"variants: {len(queries)} queries x {len(variants)} ({args.group}); watermarks {sorted(runs.watermarks)}; "
        f"Voyage calls {client.calls}, tokens {client.tokens}; reranked {runs.reranked}; retried {runs.retried}"
    )
    return 0 if runs.watermarks == {watermark} else 1


def _bm25(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    from es_eval import bm25  # noqa: PLC0415

    watermark, _digest = _manifest_pins(args.manifest)
    items = variant_queries(golden.read_golden_file(args.golden).items, args.splits)
    # autocommit: tokenizing the corpus in Python outlasts S1's idle-in-transaction timeout
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        ranked = bm25.run(conn, {str(item["item_id"]): str(item["text"]) for item in items}, watermark)
    reference._outside_git(args.out.parent)
    args.out.write_text(json.dumps({"bm25": ranked}, sort_keys=True) + "\n", encoding="utf-8")
    print(f"bm25: {len(ranked)} queries over S1 at watermark {watermark} -> {args.out}")
    return 0


def _gates(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1's groups: M1.9's run
    """The search report from the runs kept outside git: sigma and n, rho, known items, §10.9's checks, tuned values."""
    from es.config.search import load_search_settings  # noqa: PLC0415
    from es_eval import gatereport  # noqa: PLC0415

    gs_t = golden.read_golden_file(args.gs_t).items
    gs_k = golden.read_golden_file(args.gs_k).items
    runs_t = json.loads(args.gs_t_runs.read_text(encoding="utf-8"))
    runs_k = json.loads(args.gs_k_runs.read_text(encoding="utf-8"))
    first = json.loads(args.first_runs.read_text(encoding="utf-8"))
    bm25 = json.loads(args.bm25.read_text(encoding="utf-8"))["bm25"]
    judged = _by_query([row for path in args.grades for row in read_labels(path)])
    found = json.loads(args.pools.read_text(encoding="utf-8"))
    pooled = {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                            denied=set(p["denied"]) | set(p.get("unreadable", [])))
              for q, p in found.items()}  # fmt: skip
    grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in judged.items()}
    gate_grades = None
    if args.opus:
        opus = _by_query([row for path in args.opus for row in read_labels(path)])
        gate_grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in opus.items()}
    denied = {q: set(p.denied) for q, p in pooled.items()}
    keys = sorted({k for lists in (runs_t, runs_k, {"bm25": bm25}) for by_q in lists.values()
                   for ks in by_q.values() for k in ks})  # fmt: skip
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only; Python work between reads
        members = pools.read_members(conn, keys)
    group_of = {k: m.group for k, m in members.items()}
    settings = load_search_settings(args.shipped_config)  # the configuration the runs were made under
    shipped = {"dense.candidates": settings.dense.candidates, "fusion.rrf_weights": list(settings.fusion.rrf_weights),
               "fusion.rrf_k": 60, "rerank.rerank_enabled": settings.rerank.rerank_enabled,
               "rerank.rerank_window": settings.rerank.rerank_window,
               "recency.recency_floor": settings.recency.recency_floor,
               "recency.recency_half_life_h": settings.recency.recency_half_life_h,
               "lexical.relax_min_hits": settings.lexical.relax_min_hits,
               "lexical.relax_fraction": str(settings.lexical.relax_fraction), "head_words": 120}  # fmt: skip
    report = gatereport.build(
        gs_t=gs_t,
        gs_k=gs_k,
        first_runs=first,
        runs_t=runs_t,
        runs_k=runs_k,
        bm25=bm25,
        grades=grades,
        denied=denied,
        group_of=group_of,
        seed=args.seed,
        shipped=shipped,
        gate_grades=gate_grades,
    )
    cal = json.loads(args.calibration.read_text(encoding="utf-8")) if args.calibration.exists() else None
    report["labels"] = {"calibration": None if cal is None else {"passes": cal["passes"], "switch": cal["switch"]},
                        "grades_sha256": {p.name: searchruns.file_sha256(p) for p in args.grades},
                        "opus_sha256": {p.name: searchruns.file_sha256(p) for p in args.opus or ()},
                        "pools_sha256": searchruns.file_sha256(args.pools)}  # fmt: skip
    report["inputs_sha256"] = {
        p.name: searchruns.file_sha256(p)
        for p in (args.first_runs, args.gs_t_runs, args.gs_k_runs, args.bm25, args.gs_t, args.gs_k)
    }
    report["seed"] = args.seed
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.report.with_suffix(".md").write_text(gatereport.render(report), encoding="utf-8")
    p = report["power"]
    print(f"gates: sigma {p['sigma']:.4f} n {p['n']} grows {p['grows']}; rho steps {report['rho']['steps']}; "
          "known-item "
          f"headline MRR@10 {report['known_item']['headline_mrr_at_10']}; adopted {report['adopted']}")  # fmt: skip
    return 0


# The first documents by ingest order with their embedding's reported tokens (§5.13 item 3; Part 10 §10.1).


def tokens_a_word(rows: Sequence[tuple[int, int, bool]]) -> dict[str, Any]:
    """From (input tokens, words of the cut input, teaser-only) per document: tokens a word over all and by class, and
    tokens a document (§10.1's 349 assumed at 1.3 tokens a word)."""

    def summary(chosen: Sequence[tuple[int, int, bool]]) -> dict[str, Any]:
        tokens, words = sum(r[0] for r in chosen), sum(r[1] for r in chosen)
        return {"documents": len(chosen), "tokens": tokens, "words": words,
                "tokens_a_word": tokens / words if words else None,
                "tokens_a_document": tokens / len(chosen) if chosen else None}  # fmt: skip

    return {"all": summary(rows), "full_text": summary([r for r in rows if not r[2]]),
            "teaser_only": summary([r for r in rows if r[2]])}  # fmt: skip


def latency(values: Sequence[float], deadline_ms: float) -> dict[str, Any]:
    """p50, p95, p99 and max of the real calls in ms, and the share past the deadline."""
    if not values:
        return {"calls": 0}
    ordered = sorted(values)

    def pct(p: float) -> float:
        return ordered[min(len(ordered) - 1, max(0, round(p / 100 * len(ordered) + 0.5) - 1))]

    return {
        "calls": len(ordered),
        "p50_ms": pct(50),
        "p95_ms": pct(95),
        "p99_ms": pct(99),
        "max_ms": ordered[-1],
        "deadline_ms": deadline_ms,
        "past_deadline": sum(v > deadline_ms for v in ordered) / len(ordered),
    }


def _measure(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    from es.ingest.texts import DocumentText, embedding_input  # noqa: PLC0415
    from es.ingest.tokenizer import voyage_tokenizer  # noqa: PLC0415
    from es.search.query_embedding import DEADLINE_S as EMBED_DEADLINE  # noqa: PLC0415
    from es.search.rerank import DEADLINE_S as RERANK_DEADLINE  # noqa: PLC0415

    tokenizer = voyage_tokenizer()
    rows = []
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only; Python work between reads
        for title, description, body, teaser, tokens in conn.execute(writerside.FIRST_DOCS, [args.first]).fetchall():
            doc = DocumentText(title, description, None if teaser else body, bool(teaser))
            rows.append((int(tokens), len(embedding_input(doc, tokenizer).text.split()), bool(teaser)))
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.variants]
    embed = [x for r in reports for x in r["voyage"]["latency_ms"]["embed"]]
    rerank = [x for r in reports for x in r["voyage"]["latency_ms"]["rerank"]]
    judging = [json.loads(path.read_text(encoding="utf-8")) for path in args.judging]
    sessions = [s for r in judging for s in r.get("sessions", [])]
    calls = sum(int(s["calls"]) for s in sessions)
    report: dict[str, Any] = {
        "banner": golden.BANNER, "snapshot": "S1",
        "tokens_a_word": {"first": args.first, **tokens_a_word(rows), "assumed": 1.3,
                          "what": "Voyage's reported input tokens over the words of the cut embedding input"},
        "voyage_latency": {"query_embedding": latency(embed, EMBED_DEADLINE * 1000),
                           "rerank": latency(rerank, RERANK_DEADLINE * 1000),
                           "where": "the build machine (residential network), not the VM: M4c.7 measures from the VM",
                           "note": "every real call of the pass-4 runs; rerank calls send only the window's unscored "
                                   "documents, so many carry fewer than 50"},
        "pools": {path.name: r.get("pool_size") for path, r in zip(args.judging, judging, strict=True)
                  if r.get("pool_size")},
        "luna_tokens": {"calls": calls, "input_tokens": sum(int(s["input_tokens"]) for s in sessions),
                        "output_tokens": sum(int(s["output_tokens"]) for s in sessions),
                        "input_a_call": sum(int(s["input_tokens"]) for s in sessions) / calls if calls else None,
                        "output_a_call": sum(int(s["output_tokens"]) for s in sessions) / calls if calls else None,
                        "documents_a_call": 10, "reports": [p.name for p in args.judging]},
    }  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    t = report["tokens_a_word"]["all"]
    print(f"measure: {t['documents']} documents, {t['tokens_a_word']:.3f} tokens a word, "
          f"{t['tokens_a_document']:.1f} tokens a document; "
          f"Voyage embed {report['voyage_latency']['query_embedding']}; "
          f"rerank {report['voyage_latency']['rerank']}; Luna {calls} calls")  # fmt: skip
    return 0


def _unions(args: argparse.Namespace, _clock: Clock) -> int:  # noqa: PLR0915  # pragma: no cover -- M1.9's run
    """The gate-deciding unions as Opus session packets (§10.8 "Luna fails": Opus labels them, Luna labels no gate
    input), with the pairs the reference slice already labelled left out."""
    mode = "union" if args.bm25 is None else "bm25"
    prefix = args.prefix or mode
    out_report = args.report or REPORTS / ("m1.9-gate-unions.json" if args.bm25 is None else "m1.9-bm25-unions.json")
    if args.bm25 is None and args.runs is None:
        raise SystemExit("unions: the gate unions need --runs")
    reference._outside_git(args.out)
    if args.union_out is not None:
        reference._outside_git(args.union_out.parent)
    watermark, digest = _manifest_pins(args.manifest)
    chosen = variant_queries(golden.read_golden_file(args.golden).items, args.splits, r6=args.r6)
    items = {str(i["item_id"]): i for i in chosen}
    ranked = {} if args.runs is None else json.loads(args.runs.read_text(encoding="utf-8"))
    found = json.loads(args.pools.read_text(encoding="utf-8"))
    copies = {q: dict(p["copies"]) for q, p in found.items()}
    denied = {q: set(p["denied"]) | set(p.get("unreadable", [])) for q, p in found.items()}
    labelled = _by_query([row for path in args.reference for row in read_labels(path)])
    prompt = _prompt()
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        if args.bm25 is None:
            union = searchgates.gate_unions(ranked, copies, denied, labelled, sorted(items))
            what = "the gate-deciding unions (top 10 of hybrid and hybrid_rerank) Opus labels when Luna fails"
            lists = {"runs_sha256": searchruns.file_sha256(args.runs)}
        else:  # the report's collapsed bm25s lists, so the packets hold exactly the pairs its judged@10 reads
            bm25 = json.loads(args.bm25.read_text(encoding="utf-8"))["bm25"]
            listed = sorted({k for q in items for k in bm25.get(q, [])})
            group_of = {k: m.group for k, m in pools.read_members(conn, listed).items()}
            union = searchgates.bm25_unions(bm25, group_of, copies, denied, labelled, sorted(items))
            what = "bm25s's top 10 (collapsed by group) without an Opus label, for §10.9's BM25 gap (D-M1.9-10)"
            lists = {"bm25_sha256": searchruns.file_sha256(args.bm25)}
        keys = sorted({k for keys in union.values() for k in keys})
        ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [keys]).fetchall()}
        views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)
    unreadable = {q: [k for k in keys if k not in ids or ids[k] not in views] for q, keys in union.items()}
    batches = []
    for q, url_keys in sorted(union.items()):
        readable = [k for k in url_keys if k in ids and ids[k] in views]
        query = reference.Query(q, str(items[q]["text"]), str(items[q]["narrative"]))
        batches.append((query, [views[ids[k]] for k in readable], {ids[k]: k for k in readable}))
    words = {q: searchruns.judge_words(items[q]) for q in union}
    written = reference.export(batches, prompt, args.out, seed=args.seed, prefix=prefix, words=words)
    already = {q: len(labelled.get(q, {})) for q in sorted(items)}
    report = {"banner": golden.BANNER, "set": "GS-T", "splits": list(args.splits), "seed": args.seed,
              "what": what, "manifest_sha256": digest, "watermark": watermark,
              "golden_sha256": searchruns.file_sha256(args.golden), **lists,
              "reference_sha256": {p.name: searchruns.file_sha256(p) for p in args.reference},
              "prompt_version": prompt.version,
              "prompt_sha256": prompt.sha256, "gate_queries": len(items), "queries": len(union),
              "pairs": sum(len(b[1]) for b in batches),
              "unreadable": {q: v for q, v in unreadable.items() if v},
              "already_labelled_queries": sum(1 for v in already.values() if v), "packets": written,
              "packets_where": "outside git (article text; 97 days from fetch)"}  # fmt: skip
    if args.union_out is None:
        report["union"] = union
    else:  # url_keys can carry headline slugs: the committed report holds counts and the file's digest (§10.6)
        kept_aside = report.pop("unreadable")
        args.union_out.write_text(json.dumps({"union": union, "unreadable": kept_aside}, indent=1, sort_keys=True)
                                  + "\n", encoding="utf-8")  # fmt: skip
        report["union_counts"] = {q: len(keys) for q, keys in sorted(union.items())}
        report["unreadable_counts"] = {q: len(keys) for q, keys in sorted(kept_aside.items())}
        report["union_sha256"] = searchruns.file_sha256(args.union_out)
        report["union_where"] = "outside git, beside the packets"
    out_report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"unions: {report['queries']} of {len(items)} gate queries, {report['pairs']} pairs in {len(written)} "
          f"packet(s); {report['already_labelled_queries']} queries already in the reference slice")  # fmt: skip
    return 0


RUN_STEPS: dict[str, Callable[[argparse.Namespace, Clock], int]] = {
    "repeat": _repeat, "calibrate": _calibrate, "ndoc": _ndoc, "variants": _variants, "topup": _topup,
    "bm25": _bm25, "gates": _gates, "measure": _measure, "unions": _unions,
}  # fmt: skip
