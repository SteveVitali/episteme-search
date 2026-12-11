"""GS-T's growth to the derived n (§10.7 "Power"; REQ-D3-03; M1.9 pass 6, ADR-038; D-M1.9-11).

Sigma of the first judged runs, re-read on Opus's labels of the gate-deciding unions, is 0.1961 > 0.13, so GS-T grows
to n = ((1.645 + 0.842) * sigma / 0.03)^2 = 265 items (the operator's ruling of 2026-12-10T23:23:52Z: grow before
M3.9). The frozen 120 items are kept as they are; the growth adds 145 at the 60/20/20 shares of 265 (87 dev, 29 test,
29 reserve).

- ``grow gs-t draft``: anchors drawn past every GS-T anchor drawn so far (``searcheval.drawn_gs_t``), by the main
  draw's rules and held-out outlets (``drafting.top_up_splits`` with the topic cap of n), about 1.6 a kept item
  (``drafting.growth_want``); Luna drafts one query an anchor under the main draw's style prompts; the drafts join
  the drafts file, the plan and the sessions go to their own report. Reviews: ``es-eval review --only`` that report,
  then ``es-eval label`` and ``import --reviews`` (an Opus sitting).
- ``grow gs-t select``: the reviewed growth drafts kept (``drafting.kept_items``; an edit that copies its anchor is
  dropped) and the growth chosen (``drafting.select_growth``), written outside git for ``es-eval runs``, ``judge``
  and ``unions``.
- ``grow gs-t freeze``: the chosen items with Luna's pool grades (provisional, as the frozen items' are; Opus's union
  labels decide the gates, §10.8 "Luna fails") appended to ``eval/golden/gs-t.jsonl`` (:func:`grow_items`); the file
  is written only if the grown set validates.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from es.clock import Clock
from es_eval import drafting, golden, judges, pools, reference, searcheval, searchruns
from es_eval.audit import DEEP_DETAIL_WORDS, Purpose, read_documents
from es_eval.drafting import Anchor
from es_eval.fingerprint import Prompt
from es_eval.keys import read_environment_file
from es_eval.spend import PlannedCall

__all__ = ["GROW_LABEL", "RUN_STEPS", "add_commands", "grow_items", "growth_drafts"]

REPO = Path(__file__).resolve().parents[2]
REPORTS = REPO / "eval" / "reports"
GS_T = REPO / "eval" / "golden" / "gs-t.jsonl"
DRAFTS = REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl"
GROW_LABEL = "grow"  # the growth draw's seeded label (``drafting.top_up_splits``)
_KEYS_TO_IDS = "SELECT url_key, document_id FROM listable_documents WHERE url_key = ANY (%s)"


def growth_drafts(drafts: Sequence[drafting.Draft], planned: Sequence[Sequence[str]]) -> list[drafting.Draft]:
    """The drafts of the growth's planned anchors (its report's ``planned`` rows: url_key, split, style)."""
    wanted = {drafting.draft_id("GS-T", Anchor(str(row[0]), "", "", 0, "")) for row in planned}
    return [d for d in drafts if d.draft_id in wanted]


def grow_items(
    frozen: Sequence[Mapping[str, Any]],
    chosen: Sequence[Mapping[str, Any]],
    grades: Mapping[str, Mapping[str, int]],
    *,
    labeler: str,
    labelled_at: str,
    protected: Collection[str],
) -> list[dict[str, Any]]:
    """The grown set's items: the frozen items unchanged, and each chosen item with its grades (query id -> url_key
    -> grade, copies already given their member's grade) under ``labeler`` at ``labelled_at``; sorted by id as the
    frozen file is. ``protected`` are the ids the set held before the growth (``grow gs-t select`` records them): none
    may be chosen, and every one must be in ``frozen``. A rerun replaces chosen items already appended, keeping their
    ``labelled_at`` when their grades are unchanged, so it rewrites the same file. ``ValueError`` when a chosen item is
    a protected one, a protected item is missing, a chosen item has no grades (judge its pool first) or repeats a
    frozen item's anchor."""
    ids = {str(item["item_id"]) for item in chosen}
    clash = sorted(ids & set(protected))
    if clash:
        raise ValueError(f"{len(clash)} chosen item(s) are items of the set before the growth: {clash[:3]}")
    present = {str(item["item_id"]): item for item in frozen}
    gone = sorted(set(protected) - set(present))
    if gone:
        raise ValueError(f"{len(gone)} item(s) of the set before the growth are missing from it: {gone[:3]}")
    kept = [dict(item) for item in frozen if str(item["item_id"]) not in ids]
    missing = sorted(i for i in ids if not grades.get(i))
    if missing:
        raise ValueError(f"{len(missing)} chosen item(s) have no grades; judge their pools first: {missing[:3]}")
    anchors = {a for item in kept for a in item["anchors"]}
    repeated = sorted(str(item["item_id"]) for item in chosen if set(item["anchors"]) & anchors)
    if repeated:
        raise ValueError(f"{len(repeated)} chosen item(s) repeat a frozen item's anchor: {repeated[:3]}")
    added = []
    for item in chosen:
        labels = {"grades": dict(sorted(grades[str(item["item_id"])].items()))}
        earlier = present.get(str(item["item_id"]))
        stamp = earlier["labelled_at"] if earlier and earlier.get("labels") == labels else labelled_at
        added.append({**dict(item), "labels": labels, "labeler": labeler, "labelled_at": stamp})
    return sorted([*kept, *added], key=lambda item: str(item["item_id"]))


# ---- the commands (read S1, call Luna; M1.9's run) ----------------------------------------------------------------


def add_commands(commands: Any) -> None:
    grow = commands.add_parser("grow", help="GS-T grown to the derived n (§10.7 'Power'; M1.9 pass 6)")
    grow.add_argument("set", choices=["gs-t"])
    steps = grow.add_subparsers(dest="step", required=True)
    dr = steps.add_parser("draft", help="Luna's drafts from anchors past every one drawn so far (paid)")
    dr.add_argument("--dsn", required=True)
    dr.add_argument("--env-file", required=True, type=Path)
    dr.add_argument("--manifest", type=Path, default=REPO / "eval" / "manifests" / "s1.jsonl")
    dr.add_argument("--seed", required=True, type=int)
    dr.add_argument("--n", required=True, type=int, help="the derived n (`es-eval gates`: power.n)")
    dr.add_argument("--golden", type=Path, default=GS_T, help="the frozen GS-T")
    dr.add_argument("--out", type=Path, default=DRAFTS)
    dr.add_argument("--main-report", type=Path, default=REPORTS / "m1.9-drafting-gs-t.json")
    dr.add_argument("--earlier", nargs="*", type=Path, default=[REPORTS / "m1.9-drafting-gs-t-deep.json"],
                    help="the other top-ups' drafting reports (their anchors are not drawn again)")  # fmt: skip
    dr.add_argument("--report", type=Path, default=REPORTS / "m1.9-drafting-gs-t-grow.json")
    se = steps.add_parser("select", help="the growth items from the reviewed drafts (outside git; no vendor call)")
    se.add_argument("--dsn", required=True)
    se.add_argument("--manifest", type=Path, default=REPO / "eval" / "manifests" / "s1.jsonl")
    se.add_argument("--golden", type=Path, default=GS_T)
    se.add_argument("--drafts", type=Path, default=DRAFTS)
    se.add_argument("--drafting-report", nargs="+", type=Path, default=[REPORTS / "m1.9-drafting-gs-t-grow.json"],
                    help="the growth's drafting reports (a later `grow draft` writes its own: pass each)")  # fmt: skip
    se.add_argument("--main-report", type=Path, default=REPORTS / "m1.9-drafting-gs-t.json")
    se.add_argument("--reviews", required=True, nargs="+", type=Path, help="`es-eval import --reviews` outputs")
    se.add_argument("--seed", required=True, type=int)
    se.add_argument("--n", required=True, type=int)
    se.add_argument("--out", required=True, type=Path, help="the chosen items (a golden file outside git)")
    se.add_argument("--report", type=Path, default=REPORTS / "m1.9-grow-gs-t-select.json")
    fr = steps.add_parser("freeze", help="the chosen items with Luna's grades appended to the frozen GS-T")
    fr.add_argument("--golden", type=Path, default=GS_T)
    fr.add_argument("--selected", required=True, type=Path, help="`grow gs-t select` output")
    fr.add_argument("--grades", required=True, type=Path, help="`es-eval judge` grades of the chosen items")
    fr.add_argument("--pools", required=True, type=Path, help="`es-eval judge` pools of the chosen items")
    fr.add_argument("--select-report", type=Path, default=REPORTS / "m1.9-grow-gs-t-select.json",
                    help="`grow gs-t select` report: the set's ids before the growth (never replaced)")  # fmt: skip
    fr.add_argument("--report", type=Path, default=REPORTS / "m1.9-grow-gs-t.json")


def _pins(manifest: Path) -> tuple[date, int, str]:
    from es_eval import commands  # noqa: PLC0415 -- the manifest pins (commands imports this module's siblings)

    return commands._manifest_pins(manifest)


def _stamp(clock: Clock) -> str:
    return clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _draft(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    from es_eval.commands import DRAFT_MAX_INPUT, DRAFT_MAX_OUTPUT  # noqa: PLC0415

    first_day, manifest_watermark, digest = _pins(args.manifest)
    watermark = searcheval.draw_watermark(args.main_report, manifest_watermark)
    environment = read_environment_file(args.env_file)
    main = json.loads(args.main_report.read_text(encoding="utf-8"))
    frozen = golden.read_golden_file(args.golden)
    if frozen.header["manifest_sha256"] != digest:
        print("grow: the frozen GS-T was made on another snapshot")
        return 2
    recorded = json.loads(args.report.read_text(encoding="utf-8")) if args.report.exists() else {}
    try:
        kept_want, draft_want = drafting.growth_want((str(i["split"]) for i in frozen.items), args.n)
    except ValueError as exc:
        print(f"grow draft: {exc}")
        return 2
    earlier = [main, *(json.loads(p.read_text(encoding="utf-8")) for p in args.earlier)]
    with psycopg.connect(args.dsn) as conn:
        candidates, ids, planned_main = searcheval.plan_gs_t(conn, first_day, watermark, int(main["seed"]))
        drafted = {str(item["item_id"]) for item in golden.read_golden_file(args.out).items}
        drawn = searcheval.drawn_gs_t(candidates, [a for a, _s, _t in planned_main], drafted, earlier)
        everyone = {a.url_key for a in candidates if a.eligible}
        planned = searcheval.plan_deep_top_up(candidates, drawn, everyone, draft_want, seed=args.seed,
                                              report=args.report, held_seed=int(main["seed"]), label=GROW_LABEL,
                                              size=args.n)  # fmt: skip
        read = read_documents(conn, [ids[a.url_key] for a, _s, _t in planned], watermark, Purpose.DRAFTING)
    views = {a.url_key: read[ids[a.url_key]] for a, _s, _t in planned}

    def open_style_session(style: str, n: int) -> judges.JudgeSession:
        version = searcheval.DRAFT_PROMPTS[style]
        prompt = Prompt(version, (searcheval.PROMPTS / f"{version}.md").read_text(encoding="utf-8"))
        return judges.open_session(
            run_id=f"m1.9-draft-gs-t-grow-{style}", role="drafting", prompt=prompt, schema_name="gs_t_draft",
            schema=drafting.DRAFT_SCHEMAS["GS-T"],
            plan=PlannedCall("1", "openai", "gpt-6-luna", DRAFT_MAX_INPUT, DRAFT_MAX_OUTPUT, count=n),
            connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
        )  # fmt: skip

    header = searcheval.golden_header("GS-T", "draft", digest, first_day, labelled=False)
    extra = {"set": "GS-T", "what": "GS-T's growth to the derived n (§10.7 'Power'; ADR-038)", "n": args.n,
             "frozen": len(frozen.items), "kept_want": kept_want, "want": draft_want, "seed": args.seed,
             "held_seed": int(main["seed"]), "drawn_before": len(drawn), "candidates": len(candidates),
             "watermark": watermark, "manifest_sha256": digest, "words": DEEP_DETAIL_WORDS,
             "planned": [[a.url_key, s, t] for a, s, t in planned]}  # fmt: skip
    if recorded.get("planned"):  # a resumed run drafts the recorded plan; its record of the draw stands
        extra.update({k: recorded[k] for k in ("n", "frozen", "kept_want", "want", "seed", "drawn_before")
                      if k in recorded})  # fmt: skip
    run = searcheval.draft_gs_t(
        planned, views, open_style_session, out=args.out, report=args.report, header=header, first_day=first_day,
        now=lambda: _stamp(clock), words=DEEP_DETAIL_WORDS, extra=extra,
    )  # fmt: skip
    planned_ids = {drafting.draft_id("GS-T", a) for a, _s, _t in planned}
    kept = planned_ids & set(run.drafts)
    splits = Counter(run.drafts[i].split for i in kept)
    problems = golden.validate_file(args.out)
    print(f"grow draft: {len(kept)} kept of {len(planned)} drawn ({dict(sorted(splits.items()))}), "
          f"{len(planned_ids & set(run.copied))} copied; validator: {len(problems)} problem(s)")  # fmt: skip
    for problem in problems:
        print(f"grow draft: {problem}")
    return 1 if problems else 0


def _select(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    first_day, manifest_watermark, digest = _pins(args.manifest)
    watermark = searcheval.draw_watermark(args.main_report, manifest_watermark)
    frozen = golden.read_golden_file(args.golden)
    drafted = golden.read_golden_file(args.drafts)
    planned = [row for p in args.drafting_report for row in json.loads(p.read_text(encoding="utf-8"))["planned"]]
    drafts = growth_drafts(searcheval.drafts_from_items(drafted.items, first_day), planned)
    reviews: dict[str, dict[str, Any]] = {}
    for path in args.reviews:
        reviews.update(json.loads(path.read_text(encoding="utf-8")))
    unreviewed = sorted(d.draft_id for d in drafts if d.draft_id not in reviews)
    if unreviewed:
        print(f"grow select: {len(unreviewed)} growth draft(s) have no review; label their packets first")
        return 2
    kept = drafting.kept_items(drafts, reviews, first_day, _stamp(clock))
    with psycopg.connect(args.dsn) as conn:
        keys = sorted({str(item["anchors"][0]) for item in kept})
        ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [keys]).fetchall()}
        read = read_documents(conn, list(ids.values()), watermark, Purpose.DRAFTING)
    views = {k: read[i] for k, i in ids.items() if i in read}
    copied = sorted(str(item["item_id"]) for item in kept
                    if searcheval.copies_anchor({"query": item["text"], "narrative": item["narrative"]},
                                                views[item["anchors"][0]]))  # fmt: skip
    usable = [item for item in kept if item["item_id"] not in copied]
    try:
        chosen = drafting.select_growth(usable, frozen.items, "GS-T", args.n, seed=args.seed)
    except ValueError as exc:
        print(f"grow select: {exc}")
        return 1
    reference._outside_git(args.out.parent)
    searcheval.write_golden(args.out, {**drafted.header, "banner": golden.BANNER}, chosen)
    tags = Counter(t for item in chosen for t in item["tags"] if not t.startswith("topic:"))
    report = {"banner": golden.BANNER, "set": "GS-T", "n": args.n, "seed": args.seed, "manifest_sha256": digest,
              "frozen": len(frozen.items), "frozen_ids": sorted(str(i["item_id"]) for i in frozen.items),
              "frozen_sha256": searchruns.file_sha256(args.golden), "growth_drafts": len(drafts),
              "verdicts": dict(Counter(str(reviews[d.draft_id]["verdict"]) for d in drafts)), "kept": len(kept),
              "copied_after_edit": copied, "chosen": len(chosen),
              "splits": dict(Counter(str(item["split"]) for item in chosen)), "tags": dict(sorted(tags.items())),
              "chosen_ids": [str(item["item_id"]) for item in chosen],
              "selected_sha256": searchruns.file_sha256(args.out), "selected_where": "outside git"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"grow select: {len(chosen)} chosen of {len(kept)} kept ({len(copied)} copied after an edit); "
          f"splits {report['splits']}")  # fmt: skip
    return 0


def _freeze(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- M1.9's run
    from es_eval.commands import _read_grades, _read_pools  # noqa: PLC0415

    frozen = golden.read_golden_file(args.golden)
    selected = golden.read_golden_file(args.selected)
    if selected.header["manifest_sha256"] != frozen.header["manifest_sha256"]:
        print("grow freeze: the chosen items were drafted on another snapshot")
        return 2
    judged = _read_grades(args.grades)
    pooled = _read_pools(args.pools)
    grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else g for q, g in judged.items()}
    try:
        labeler = f"judge:gpt-6-luna@{searchruns.RELEVANCE_PROMPT}"
        protected = json.loads(args.select_report.read_text(encoding="utf-8"))["frozen_ids"]
        items = grow_items(frozen.items, selected.items, grades, labeler=labeler, labelled_at=_stamp(clock),
                           protected=protected)  # fmt: skip
    except ValueError as exc:
        print(f"grow freeze: {exc}")
        return 1
    problems = golden.validate_golden_file(golden.GoldenFile(frozen.header, items))
    if problems:
        for problem in problems:
            print(f"grow freeze: {problem}")
        print("grow freeze: the grown set does not validate; the frozen file is unchanged")
        return 1
    before = searchruns.file_sha256(args.golden)
    searcheval.write_golden(args.golden, frozen.header, items)
    tags = Counter(t for item in items for t in item["tags"] if not t.startswith("topic:"))
    report = {"banner": golden.BANNER, "set": "GS-T", "what": "GS-T grown to the derived n (§10.7 'Power'; ADR-038)",
              "frozen_before": len(frozen.items), "added": len(selected.items), "items": len(items),
              "splits": dict(Counter(str(item["split"]) for item in items)), "tags": dict(sorted(tags.items())),
              "labels": "Luna's pool grades on the added items (provisional, as on the frozen ones; §10.8 'Luna "
                        "fails': the gates read Opus's union labels)",
              "golden_sha256_before": before, "golden_sha256": searchruns.file_sha256(args.golden),
              "grades_sha256": searchruns.file_sha256(args.grades), "pools_sha256": searchruns.file_sha256(args.pools),
              "selected_sha256": searchruns.file_sha256(args.selected), "problems": []}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"grow freeze: {len(items)} items ({report['splits']}); validator clean")
    return 0


RUN_STEPS: dict[str, Callable[[argparse.Namespace, Clock], int]] = {
    "draft": _draft, "select": _select, "freeze": _freeze,
}  # fmt: skip
