"""GS-U, the post-snapshot set (§10.7, §10.8; M1.9 pass 5, ADR-037; D-M1.9-7).

GS-U's 24 queries ask about developments first reported in the 7 days after S1 ends, so S1 holds nothing relevant to
them (§10.7: "nothing relevant", confirmed by Luna and Opus; Luna failed calibration and the operator ruled on
2026-12-10 that Opus alone confirms, ADR-036, ADR-037).

- The anchors come from a second evaluation database, built like S1 (``es-eval s1 create`` and ``s1 build`` at S1's
  pinned commit) over one seeded CC-NEWS file a day of GS-U's days, its window ending where those days end. It is
  never part of S1's corpus; its texts are copies under §10.6's 97-day bound.
- ``draw`` (:func:`post_candidates`, ``drafting.draw_post_anchors``): LLM-eligible documents published on S1's days 22
  to 28 (``golden.POST_SNAPSHOT_DAYS``), with the outlet holdout, scope quotas and topic cap of GS-T's draw.
- ``draft``: Luna drafts one query an anchor under ``draft-gs-u-1`` (GS-T's schema); a draft copying its anchor is
  dropped (``searcheval.copies_anchor``). The drafts then run on S1 through ``es-eval runs``.
- ``export``: each draft's confirmation union, the top 10 of §10.8's five runs (:func:`confirmation_union`), as Opus
  packets for ``es-eval label``; denied and unreadable documents are left out, never sent.
- ``freeze``: a draft stands when Opus judged every readable member of its union and graded none 2 or more
  (``pools.gs_u_stands`` with no Luna grade); the first 24 standing drafts in draw order become
  ``eval/golden/gs-u.jsonl`` (:func:`select_standing`), so a disagreeing draft is replaced by the next one drawn.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from es.clock import Clock
from es_eval import drafting, golden, pools, reference, searcheval, searchruns
from es_eval.audit import JUDGE_WORDS, Purpose, read_documents
from es_eval.drafting import Anchor
from es_eval.fingerprint import Prompt
from es_eval.keys import read_environment_file
from es_eval.spend import PlannedCall

__all__ = [
    "CONFIRM_DEPTH",
    "DRAFTS",
    "DRAFT_PROMPT",
    "RUN_STEPS",
    "add_commands",
    "confirmation_union",
    "gs_u_items",
    "post_candidates",
    "post_day",
    "select_standing",
]

SET = "GS-U"
DRAFT_PROMPT = "draft-gs-u-1"
DRAFTS = 48  # about two drafts a kept item: a draft S1 answers is replaced (§10.8 "a disagreeing item is replaced")
CONFIRM_DEPTH = 10  # the top 10 of each of §10.8's five runs
REQUIRED = "required.json"  # each draft's readable union members, by url_key (outside git, beside the packets)
DRAFT_MAX_INPUT = 8_000
DRAFT_MAX_OUTPUT = 4_000
REPO = Path(__file__).resolve().parents[2]
GS_U = REPO / "eval" / "golden" / "gs-u.jsonl"
REPORTS = REPO / "eval" / "reports"
CONFIRMED_BY = "Opus alone (Luna fails; the operator's ruling of 2026-12-10, ADR-037)"
LABELER = f"reference:{golden.REFERENCE_MODEL}@{searchruns.RELEVANCE_PROMPT}"


def post_day(published_at: datetime, first_day: date) -> int | None:
    """The S1-relative day (22 to 28) of a publication instant in GS-U's days, or None outside them."""
    day = (published_at.astimezone(UTC).date() - first_day).days + 1
    return day if day in golden.POST_SNAPSHOT_DAYS else None


def post_candidates(
    rows: Iterable[tuple[UUID, str, str, str, datetime]], first_day: date
) -> tuple[list[Anchor], dict[str, UUID]]:
    """GS-U's drafting anchors from ``searcheval``'s candidate rows (LLM-eligible documents of the post-snapshot
    database): those published on GS-U's days, and their document ids by ``url_key``."""
    anchors: list[Anchor] = []
    ids: dict[str, UUID] = {}
    for document_id, url_key, outlet, scope, published in rows:
        day = post_day(published, first_day)
        if day is None:
            continue
        anchors.append(Anchor(url_key, outlet, scope, day, searcheval.topic_of(url_key)))
        ids[url_key] = document_id
    return anchors, ids


def confirmation_union(
    ranked: Mapping[str, Mapping[str, Sequence[str]]], queries: Iterable[str], depth: int = CONFIRM_DEPTH
) -> dict[str, list[str]]:
    """Each query's confirmation union: the ``url_key``s in the top ``depth`` of any of §10.8's five runs, in first-seen
    order (run by run)."""
    union: dict[str, list[str]] = {}
    for q in queries:
        seen: dict[str, None] = {}
        for run in pools.RUNS:
            for key in list(ranked.get(run, {}).get(q, ()))[:depth]:
                seen.setdefault(key, None)
        union[q] = list(seen)
    return union


def select_standing(
    order: Sequence[str],
    required: Mapping[str, Sequence[str]],
    opus: Mapping[str, Mapping[str, int]],
    *,
    topics: Mapping[str, str],
    splits: Mapping[str, str],
    n: int = golden.SIZES[SET],
) -> tuple[list[str], dict[str, str]]:
    """GS-U's items: in draw order, each split filled to §10.7's shares of ``n`` (60/20/20, ``golden.split_shares``)
    with drafts that stand; and why each other draft is not kept. ``unconfirmed``: the draft has no confirmation
    union (``required`` lacks it); ``unjudged``: a readable member has no Opus grade; ``s1-relevant``: Opus graded a
    member 2 or more; ``surplus``: its split is full; ``topic-cap``: its ``topic:`` tag already holds 25% of ``n``.
    A draft stands only on Opus's grades (Luna fails; the operator's ruling): ``pools.gs_u_stands`` with no Luna
    grade. An empty union (S1 ranks nothing for the query in any run) stands."""
    quota = golden.split_shares(n)
    kept: list[str] = []
    why: dict[str, str] = {}
    by_split: Counter[str] = Counter()
    by_topic: Counter[str] = Counter()
    cap = math.floor(golden.TOPIC_CAP * n)
    for q in order:
        grades = opus.get(q, {})
        topic, split = topics.get(q, "topic:none"), splits[q]
        if q not in required:
            why[q] = "unconfirmed"
        elif any(key not in grades for key in required[q]):
            why[q] = "unjudged"
        elif not pools.gs_u_stands({}, grades):
            why[q] = "s1-relevant"
        elif by_split[split] >= quota.get(split, 0):
            why[q] = "surplus"
        elif by_topic[topic] >= cap:
            why[q] = "topic-cap"
        else:
            kept.append(q)
            by_split[split] += 1
            by_topic[topic] += 1
    return kept, why


def gs_u_items(
    drafts: Sequence[Mapping[str, Any]], kept: Sequence[str], opus: Mapping[str, Mapping[str, int]], labelled_at: str
) -> list[dict[str, Any]]:
    """GS-U's golden items from the kept drafts (``searcheval.draft_items`` shape): the draft's query, narrative and
    anchor fields, Opus's union grades as the labels, labelled by the reference model, not provisional."""
    by_id = {str(d["item_id"]): d for d in drafts}
    items = []
    for q in kept:
        d = by_id[q]
        grades = dict(sorted(opus.get(q, {}).items()))
        items.append({**d, "item_id": q.replace("-d", "-", 1), "set": SET, "labeler": LABELER, "provisional": False,
                      "labels": {"grades": grades}, "labelled_at": labelled_at})  # fmt: skip
    return sorted(items, key=lambda item: str(item["item_id"]))


# ---- the commands (read the databases, call Luna; M1.9's run) ------------------------------------------------------


def add_commands(commands: Any) -> None:
    gu = commands.add_parser("gs-u", help="GS-U, the post-snapshot set: draft, export, freeze (§10.7; M1.9)")
    steps = gu.add_subparsers(dest="step", required=True)
    dr = steps.add_parser("draft", help="Luna's drafts from the post-snapshot database's anchors (paid)")
    dr.add_argument("--post-dsn", required=True, help="the post-snapshot evaluation database as es_owner")
    dr.add_argument("--env-file", required=True, type=Path)
    dr.add_argument("--manifest", type=Path, default=None, help="S1's manifest (its first day and digest)")
    dr.add_argument("--seed", required=True, type=int)
    dr.add_argument("--n", type=int, default=DRAFTS)
    dr.add_argument(
        "--more",
        action="append",
        default=[],
        type=_round,
        help="a later round's anchors by split, e.g. test=4,reserve=4 (repeat; never redraws earlier ones)",
    )
    dr.add_argument("--out", required=True, type=Path, help="the drafts (a stage-draft golden file)")
    dr.add_argument("--report", type=Path, default=REPORTS / "m1.9-drafting-gs-u.json")
    ex = steps.add_parser("export", help="Opus packets of each draft's confirmation union on S1 (no vendor call)")
    ex.add_argument("--drafts", required=True, type=Path)
    ex.add_argument("--runs", required=True, type=Path, help="`es-eval runs` output for the drafts")
    ex.add_argument("--dsn", required=True, help="S1 as es_owner")
    ex.add_argument("--manifest", type=Path, default=None)
    ex.add_argument("--seed", required=True, type=int)
    ex.add_argument("--out", required=True, type=Path, help="the packets' directory (outside git: article text)")
    ex.add_argument("--labelled", nargs="*", default=[], type=Path, help="Opus's GS-U labels so far (not asked twice)")
    ex.add_argument("--prefix", default="gsu", help="the packets' name (gsu, then gsu2 for a later round)")
    ex.add_argument("--report", type=Path, default=REPORTS / "m1.9-gs-u-confirmation.json")
    fr = steps.add_parser("freeze", help="the first 24 drafts Opus finds nothing relevant for, as gs-u.jsonl")
    fr.add_argument("--drafts", required=True, type=Path)
    fr.add_argument("--confirmation", type=Path, default=REPORTS / "m1.9-gs-u-confirmation.json")
    fr.add_argument("--required", required=True, type=Path, help=f"the export's {REQUIRED} (beside the packets)")
    fr.add_argument("--drafting-report", type=Path, default=REPORTS / "m1.9-drafting-gs-u.json")
    fr.add_argument("--opus", required=True, nargs="+", type=Path, help="`es-eval import` labels of the packets")
    fr.add_argument("--out", type=Path, default=GS_U)
    fr.add_argument("--report", type=Path, default=REPORTS / "m1.9-gs-u.json")


def _round(text: str) -> dict[str, int]:
    """``test=4,reserve=4`` as a later round's anchors by split."""
    out = {}
    for part in text.split(","):
        split, _, count = part.partition("=")
        if split not in ("dev", "test", "reserve") or not count.isdigit():
            raise argparse.ArgumentTypeError(f"{text!r}: split=count pairs of dev, test and reserve")
        out[split] = int(count)
    return out


def _s1_pins(manifest: Path | None) -> tuple[date, int, str]:
    from es_eval import commands  # noqa: PLC0415 -- the manifest pins (commands imports this module's siblings)

    return commands._manifest_pins(manifest or commands.MANIFEST)


def _draft(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    from es_eval import judges  # noqa: PLC0415

    first_day, _watermark, digest = _s1_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    with psycopg.connect(args.post_dsn) as conn:
        top = conn.execute("SELECT coalesce(max(ingest_seq), 0) FROM listable_documents").fetchone()
        post_watermark = int(top[0]) if top else 0
        rows = conn.execute(searcheval._CANDIDATES, {"watermark": post_watermark}).fetchall()
        candidates, ids = post_candidates(rows, first_day)
        drawn = drafting.draw_post_anchors(candidates, SET, seed=args.seed, n=args.n, more=args.more)
        read = read_documents(conn, [ids[a.url_key] for a, _s in drawn], post_watermark, Purpose.DRAFTING)
    views = {a.url_key: read[ids[a.url_key]] for a, _s in drawn if ids[a.url_key] in read}
    prompt = Prompt(DRAFT_PROMPT, (searcheval.PROMPTS / f"{DRAFT_PROMPT}.md").read_text(encoding="utf-8"))
    header = searcheval.golden_header(SET, "draft", digest, first_day, labelled=False)
    run = searcheval._read_previous(args.out, args.report, header, first_day)
    done = set(run.drafts) | set(run.copied)
    todo = [(a, s) for a, s in drawn if drafting.draft_id(SET, a) not in done and a.url_key in views]
    extra = {"set": SET, "seed": args.seed, "candidates": len(candidates), "drawn": len(drawn),
             "draw_order": [drafting.draft_id(SET, a) for a, _s in drawn], "post_watermark": post_watermark,
             "unreadable": sorted(a.url_key for a, _s in drawn if a.url_key not in views),
             "manifest_sha256": digest, "prompt": DRAFT_PROMPT, "n": args.n, "more": args.more,
             "splits": dict(sorted(Counter(s for _a, s in drawn).items())),
             "days": dict(sorted(Counter(str(a.day) for a, _s in drawn).items())),
             "scopes": dict(sorted(Counter(a.scope for a, _s in drawn).items()))}  # fmt: skip

    def stamp() -> str:
        return clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")

    if todo:
        session = judges.open_session(
            run_id="m1.9-draft-gs-u", role="drafting", prompt=prompt, schema_name="gs_u_draft",
            schema=drafting.DRAFT_SCHEMAS[SET],
            plan=PlannedCall("1", "openai", "gpt-6-luna", DRAFT_MAX_INPUT, DRAFT_MAX_OUTPUT, count=len(todo)),
            connect=lambda: judges.openai_transport(environment), watermark=post_watermark, clock=clock,
        )  # fmt: skip
        try:
            for anchor, split in todo:
                view = views[anchor.url_key]
                for d in drafting.draft(session, SET, [(anchor, split, view)], words=JUDGE_WORDS):
                    if searcheval.copies_anchor(d.output, view):
                        run.copied.append(d.draft_id)
                    else:
                        run.drafts[d.draft_id], run.stamps[d.draft_id] = d, stamp()
                searcheval._save(run, args.out, args.report, header, first_day, extra=extra)
        finally:
            run.sessions.append({**session.report(), "anchors": len(todo)})
            searcheval._save(run, args.out, args.report, header, first_day, extra=extra)
    print(f"gs-u draft: {len(candidates)} candidates, {len(drawn)} drawn, {len(run.drafts)} drafts, "
          f"{len(run.copied)} copied (dropped)")  # fmt: skip
    return 0


_KEYS_TO_IDS = "SELECT url_key, document_id FROM listable_documents WHERE url_key = ANY (%s)"


def _export(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    from es_eval.gaterun import _by_query, _prompt, read_labels  # noqa: PLC0415 -- the relevance prompt (rel-1)

    _first_day, watermark, digest = _s1_pins(args.manifest)
    items = {str(i["item_id"]): i for i in golden.read_golden_file(args.drafts).items}
    ranked = json.loads(args.runs.read_text(encoding="utf-8"))
    union = confirmation_union(ranked, sorted(items))
    prompt = _prompt()
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        keys = sorted({k for keys in union.values() for k in keys})
        ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [keys]).fetchall()}
        views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)  # denied: never read
    required = {q: [k for k in keys if k in ids and ids[k] in views] for q, keys in union.items()}
    labelled = _by_query([row for path in args.labelled for row in read_labels(path)])
    asked = {q: [k for k in required[q] if k not in labelled.get(q, {})] for q in required}
    batches = []
    for q in sorted(q for q in asked if asked[q]):
        query = reference.Query(q, str(items[q]["text"]), str(items[q]["narrative"]))
        batches.append((query, [views[ids[k]] for k in asked[q]], {ids[k]: k for k in asked[q]}))
    words = {q: searchruns.judge_words(items[q]) for q in union}
    written = reference.export(batches, prompt, args.out, seed=args.seed, prefix=args.prefix, words=words)
    # The members by url_key stay outside git beside the packets (a url_key's slug is headline words); the report
    # holds their counts and the file's digest, which `freeze` checks.
    required_path = args.out / REQUIRED
    required_path.write_text(json.dumps(required, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    report = {"banner": golden.BANNER, "set": SET, "seed": args.seed, "depth": CONFIRM_DEPTH, "runs": list(pools.RUNS),
              "what": "each GS-U draft's confirmation union on S1 (top 10 of the five runs), labelled by Opus alone",
              "manifest_sha256": digest, "watermark": watermark, "drafts_sha256": searchruns.file_sha256(args.drafts),
              "runs_sha256": searchruns.file_sha256(args.runs), "prompt_version": prompt.version,
              "prompt_sha256": prompt.sha256, "queries": len(union), "pairs": sum(len(v) for v in required.values()),
              "asked": sum(len(v) for v in asked.values()), "prefix": args.prefix,
              "required_sha256": searchruns.file_sha256(required_path), "required_where": f"outside git: {REQUIRED}",
              "required_counts": {q: len(v) for q, v in sorted(required.items())},
              "left_out_counts": {q: len(union[q]) - len(required[q]) for q in sorted(union)
                                  if len(union[q]) != len(required[q])},
              "packets": written, "packets_where": "outside git (article text; 97 days from fetch)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"gs-u export: {report['queries']} drafts, {report['pairs']} pairs, {report['asked']} asked in "
          f"{len(written)} packet(s)")  # fmt: skip
    return 0


def _freeze(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- M1.9's run
    from es_eval.gaterun import _by_query, read_labels  # noqa: PLC0415

    drafts = golden.read_golden_file(args.drafts)
    confirmation = json.loads(args.confirmation.read_text(encoding="utf-8"))
    if confirmation["drafts_sha256"] != searchruns.file_sha256(args.drafts):
        print("gs-u freeze: the confirmation was exported from other drafts; run `es-eval runs` and `gs-u export`")
        return 1
    if confirmation["required_sha256"] != searchruns.file_sha256(args.required):
        print(f"gs-u freeze: {args.required} is not the confirmation's {REQUIRED}")
        return 1
    required = json.loads(args.required.read_text(encoding="utf-8"))
    drafting_report = json.loads(args.drafting_report.read_text(encoding="utf-8"))
    present = {str(i["item_id"]) for i in drafts.items}
    order = [q for q in drafting_report["draw_order"] if q in present]
    opus = _by_query([row for path in args.opus for row in read_labels(path)])
    topics = {str(i["item_id"]): next((t for t in i["tags"] if t.startswith("topic:")), "topic:none")
              for i in drafts.items}  # fmt: skip
    splits = {str(i["item_id"]): str(i["split"]) for i in drafts.items}
    kept, why = select_standing(order, required, opus, topics=topics, splits=splits)
    stamp = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    items = gs_u_items(drafts.items, kept, opus, stamp)
    full = len(kept) == golden.SIZES[SET]
    problems: list[golden.Problem] = []
    if full:  # a short set is never written: the report says which splits need another round (--more)
        header = {**drafts.header, "stage": "frozen", "banner": golden.BANNER}
        searcheval.write_golden(args.out, header, items)
        problems = golden.validate_file(args.out)
    else:
        print(f"gs-u freeze: {len(kept)} standing of {golden.SIZES[SET]}; not written: draft another round (--more)")
    report = {"banner": golden.BANNER, "set": SET, "drafts": len(order), "kept": len(kept),
              "reasons": dict(sorted(Counter(why.values()).items())), "not_kept": dict(sorted(why.items())),
              "labeler": LABELER, "confirmed_by": CONFIRMED_BY,
              "splits": dict(sorted(Counter(str(i["split"]) for i in items).items())),
              "scopes": dict(sorted(Counter(str(i["anchor_scope"]) for i in items).items())),
              "days": dict(sorted(Counter(str(i["anchor_date"]) for i in items).items())),
              "max_grade": {str(i["item_id"]): max(i["labels"]["grades"].values(), default=0) for i in items},
              "short_by_split": {k: v - sum(1 for i in items if i["split"] == k)
                                 for k, v in golden.split_shares(golden.SIZES[SET]).items()},
              "golden_sha256": searchruns.file_sha256(args.out) if full else None,
              "problems": [str(p) for p in problems]}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"gs-u freeze: {len(kept)} kept of {len(order)} drafts; {report['reasons']}")
    return 0 if full and not problems else 1


RUN_STEPS: dict[str, Callable[[argparse.Namespace, Clock], int]] = {
    "draft": _draft, "export": _export, "freeze": _freeze,
}  # fmt: skip
