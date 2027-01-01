"""M1.8b's ``es-eval`` commands (spec Part 10 §10.6 to §10.8): ``s1 create|build|manifest|rematerialize``, ``plan``,
``export``, ``label`` and ``import``. The tools behind them are ``es_eval.s1``, ``es_eval.golden``,
``es_eval.reference``; M1.9 runs them. ``s1 create``, ``plan`` and ``import`` are offline; ``s1 build`` and
``s1 rematerialize`` read the archive, and ``s1 build`` embeds, only on the build machine (§11.4.6), with the
operator's evaluation environment file; ``label`` starts the operator's Claude Code sessions (HUMAN-H5).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from es.clock import Clock
from es.extract.service import DEFAULT_SOCKET
from es_eval import calibration, drafting, golden, judges, pools, reference, s1, searcheval, searchruns, store
from es_eval.audit import DEEP_DETAIL_WORDS, JUDGE_WORDS, Purpose, read_documents
from es_eval.drafting import Anchor
from es_eval.fingerprint import Prompt
from es_eval.keys import read_environment_file
from es_eval.s1 import Pins
from es_eval.spend import PlannedCall

__all__ = ["add_commands", "command"]

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "eval" / "manifests" / "s1.jsonl"
# A drafting call's worst case (the stop rule prices it): the prompt and one 2,000-word view, and the strict JSON
# answer with Luna's low-effort reasoning (§10.14 line 1).
DRAFT_MAX_INPUT = 8_000
DRAFT_MAX_OUTPUT = 4_000
# A judge call's worst case (§10.14 line 2): the prompt, the query and 10 documents of up to 2,000 words (a deep-detail
# query's view), and the strict grades with Luna's low-effort reasoning.
JUDGE_MAX_INPUT = 45_000
JUDGE_MAX_OUTPUT = 6_000


def add_commands(commands: Any) -> None:
    sone = commands.add_parser("s1", help="snapshot S1: the evaluation database, its build and manifest (§10.6)")
    steps = sone.add_subparsers(dest="s1_command", required=True)
    create = steps.add_parser("create", help="create, migrate and seed the evaluation database; then stop")
    create.add_argument("--dsn", required=True, help="the evaluation database's connection string (dbname included)")
    create.add_argument("--first-day", required=True, type=date.fromisoformat, help="S1's first UTC day")
    build = steps.add_parser("build", help="the product's ingest and embed stage into the evaluation database")
    build.add_argument("--dsn", required=True)
    build.add_argument("--files", required=True, type=Path, help="a file listing S1's CC-NEWS WARC paths, one a line")
    build.add_argument("--env-file", required=True, type=Path, help="the operator's evaluation environment file")
    build.add_argument("--work", type=Path, default=None, help="pins and payload digests (default: the user cache)")
    build.add_argument("--extract-socket", type=Path, default=DEFAULT_SOCKET, help="the extract service's socket")
    for name in ("--commit", "--extraction-vid"):
        build.add_argument(name, required=True)
    for name in ("--registry-version", "--space-id"):
        build.add_argument(name, required=True, type=int)
    manifest = steps.add_parser("manifest", help="write the text-free manifest (git: eval/manifests/)")
    manifest.add_argument("--dsn", required=True)
    manifest.add_argument("--work", type=Path, default=None)
    manifest.add_argument("--out", type=Path, default=MANIFEST)
    _add_repair_commands(steps)
    remat = steps.add_parser("rematerialize", help="read the manifest's records again and compare (REQ-D3-01)")
    remat.add_argument("--manifest", type=Path, default=MANIFEST)
    remat.add_argument("--dir", type=Path, default=None, help="the 97-day text store (default: the user cache)")
    remat.add_argument("--extract-socket", type=Path, default=DEFAULT_SOCKET, help="the extract service's socket")
    remat.add_argument("--sample", type=int, default=None, help="a seeded sample of this many records (default: all)")
    remat.add_argument("--seed", type=int, default=0, help="the sample's seed")

    planned = commands.add_parser("plan", help="the evaluation plan of golden files: split fields and counts")
    planned.add_argument("paths", nargs="+", type=Path)

    export = commands.add_parser("export", help="write reference packets (no run, rank, score or judge data)")
    export.add_argument("--dsn", required=True)
    export.add_argument("--golden", required=True, type=Path, help="the golden file holding the queries")
    export.add_argument("--pool", required=True, type=Path, help="JSON: query id -> url_keys to label")
    export.add_argument("--watermark", required=True, type=int)
    export.add_argument("--prompt", required=True, type=Path, help="the reference prompt's text")
    export.add_argument("--prompt-version", required=True)
    export.add_argument("--seed", required=True, type=int)
    export.add_argument("--out", required=True, type=Path, help="the packets' directory (outside git)")
    export.add_argument("--prefix", default="ref", help="the packets' name prefix (``retest`` for the retest)")

    label = commands.add_parser("label", help="one fresh Opus session per packet (HUMAN-H5); resumable, stoppable")
    label.add_argument("--packets", required=True, type=Path)
    label.add_argument("--results", required=True, type=Path)
    label.add_argument("--marker", type=Path, default=reference.MARKER)
    label.add_argument("--limit", type=int, default=None)

    imported = commands.add_parser("import", help="read schema-valid session results; write labels and the record")
    imported.add_argument("--packets", required=True, type=Path)
    imported.add_argument("--results", required=True, type=Path)
    imported.add_argument("--labels", required=True, type=Path, help="JSONL of reference labels (no text)")
    imported.add_argument("--record", required=True, type=Path, help="JSONL run record: model, effort, packet hash")
    imported.add_argument("--reviews", action="store_true", help="draft-review packets: write the reviews by draft id")
    _add_run_commands(commands)
    _add_pool_commands(commands)


def _add_repair_commands(steps: Any) -> None:
    """M1.9a's ``s1 repair`` and ``s1 compare`` (ADR-031)."""
    repaired = steps.add_parser("repair", help="embed S1's orphans with the fixed code (M1.9a, ADR-031; paid)")
    repaired.add_argument("--dsn", required=True)
    repaired.add_argument("--env-file", type=Path, default=None, help="the operator's evaluation environment file")
    repaired.add_argument(
        "--fix-commit", required=True, help="the commit of ADR-031's fix; must be an ancestor of HEAD"
    )
    repaired.add_argument("--work", type=Path, default=None, help="where the repair record is kept (the user cache)")
    repaired.add_argument("--max-usd", type=float, default=s1.REPAIR_MAX_USD, help="stop before passing this spend")
    repaired.add_argument("--plan", action="store_true", help="count and project only: no call, nothing written")
    compared = steps.add_parser("compare", help="rows added, removed and changed (by field) between two manifests")
    compared.add_argument("old", type=Path)
    compared.add_argument("new", type=Path)


def _add_run_commands(commands: Any) -> None:
    """M1.9's steps on S1 (``es_eval.searcheval``): GS-T drafting, the review packets and the determinism check."""
    drafted = commands.add_parser("draft", help="GS-T drafts by Luna from S1's anchors (paid; M1.9)")
    drafted.add_argument("set", choices=["gs-t"])
    drafted.add_argument("--dsn", required=True)
    drafted.add_argument("--env-file", required=True, type=Path, help="the operator's evaluation environment file")
    drafted.add_argument("--manifest", type=Path, default=MANIFEST)
    drafted.add_argument("--seed", required=True, type=int)
    drafted.add_argument("--out", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    drafted.add_argument("--report", type=Path, default=REPO / "eval" / "reports" / "m1.9-drafting-gs-t.json")

    drawn = commands.add_parser("draw", help="GS-K's known items, or GS-M's seeds, from S1 (no vendor call; M1.9)")
    drawn.add_argument("set", choices=["gs-k", "gs-m"])
    drawn.add_argument("--dsn", required=True)
    drawn.add_argument("--manifest", type=Path, default=MANIFEST)
    drawn.add_argument("--seed", required=True, type=int)
    drawn.add_argument(
        "--out",
        type=Path,
        default=None,
        help="default: eval/golden/gs-k.jsonl, or the seeds record eval/reports/m1.9-gs-m-seeds.json",
    )

    deep = commands.add_parser("draft-deep", help="GS-T's deep-detail top-up drafts by Luna (paid; M1.9, ADR-034)")
    deep.add_argument("set", choices=["gs-t"])
    deep.add_argument("--dsn", required=True)
    deep.add_argument("--env-file", required=True, type=Path, help="the operator's evaluation environment file")
    deep.add_argument("--manifest", type=Path, default=MANIFEST)
    deep.add_argument("--seed", required=True, type=int)
    for split in ("dev", "test", "reserve"):
        deep.add_argument(f"--{split}", required=True, type=int, help=f"deep-detail anchors to draw for {split}")
    deep.add_argument("--min-words", type=int, default=searcheval.DEEP_MIN_WORDS)
    deep.add_argument("--out", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    deep.add_argument("--main-report", type=Path, default=REPO / "eval" / "reports" / "m1.9-drafting-gs-t.json")
    deep.add_argument("--report", type=Path, default=REPO / "eval" / "reports" / "m1.9-drafting-gs-t-deep.json")

    review = commands.add_parser("review", help="export the GS-T draft-review packets for `es-eval label` (M1.9)")
    review.add_argument("--dsn", required=True)
    review.add_argument("--drafts", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    review.add_argument("--manifest", type=Path, default=MANIFEST)
    review.add_argument("--out", required=True, type=Path, help="the packets' directory (outside git)")
    review.add_argument("--only", type=Path, default=None, help="a drafting report: review only the drafts it planned")
    review.add_argument("--prompt", default=searcheval.REVIEW_PROMPT, help="the review prompt's version")
    review.add_argument("--packets", type=int, default=drafting.REVIEW_PACKETS)
    review.add_argument("--prefix", default="review")
    review.add_argument("--words", type=int, default=JUDGE_WORDS, choices=[JUDGE_WORDS, DEEP_DETAIL_WORDS])

    repin = commands.add_parser("repin", help="re-pin the GS-T drafts to a rewritten manifest, never redrawn (M1.9a)")
    repin.add_argument("set", choices=["gs-t"])
    repin.add_argument("--dsn", required=True)
    repin.add_argument("--manifest", type=Path, default=MANIFEST)
    repin.add_argument("--drafts", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    repin.add_argument("--report", type=Path, default=REPO / "eval" / "reports" / "m1.9-drafting-gs-t.json")

    det = commands.add_parser("determinism", help="S1 headlines through the pipeline twice (REQ-D3-01; M1.9)")
    det.add_argument("--dsn", required=True, help="the evaluation database as es_owner (reads the sample)")
    det.add_argument("--dsn-api", required=True, help="the evaluation database as es_api (the pipeline's role)")
    det.add_argument("--env-file", required=True, type=Path)
    det.add_argument("--manifest", type=Path, default=MANIFEST)
    det.add_argument("--n", type=int, default=100)
    det.add_argument("--seed", required=True, type=int)
    det.add_argument("--out", type=Path, default=REPO / "eval" / "reports" / "m1.9-determinism.json")


def _add_pool_commands(commands: Any) -> None:
    """M1.9 pass 2's steps (``es_eval.searchruns``): the kept items, the runs and Luna's judgments of their pools."""
    kept = commands.add_parser("kept", help="the reviewed GS-T drafts as items (outside git), before the freeze (M1.9)")
    kept.add_argument("set", choices=["gs-t"])
    kept.add_argument("--drafts", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    kept.add_argument("--reviews", required=True, nargs="+", type=Path, help="`es-eval import --reviews` outputs")
    kept.add_argument("--out", required=True, type=Path)

    ran = commands.add_parser("runs", help="§10.8's runs of a golden file's queries on S1 (Voyage; M1.9)")
    ran.add_argument("--golden", required=True, type=Path, help="the queries: a golden file (header and items)")
    ran.add_argument("--dsn", required=True, help="the evaluation database as es_owner (the opt-out date)")
    ran.add_argument("--dsn-api", required=True, help="the evaluation database as es_api (the pipeline's role)")
    ran.add_argument("--env-file", required=True, type=Path)
    ran.add_argument("--manifest", type=Path, default=MANIFEST)
    ran.add_argument("--out", required=True, type=Path, help="the ranked url_key lists (outside git)")
    ran.add_argument("--report", required=True, type=Path)

    judged = commands.add_parser("judge", help="Luna's grades of the runs' pools, in Batch (paid; M1.9)")
    judged.add_argument("--golden", required=True, type=Path)
    judged.add_argument("--runs", required=True, type=Path, help="`es-eval runs` output")
    judged.add_argument("--dsn", required=True)
    judged.add_argument("--env-file", required=True, type=Path)
    judged.add_argument("--manifest", type=Path, default=MANIFEST)
    judged.add_argument("--seed", required=True, type=int)
    judged.add_argument("--run-id", required=True, help="the ledger's run id (one a judging run)")
    judged.add_argument("--grades", required=True, type=Path, help="Luna's grades (outside git; resumed when present)")
    judged.add_argument("--pools", required=True, type=Path, help="the pools (outside git)")
    judged.add_argument("--report", required=True, type=Path)

    frozen = commands.add_parser("freeze", help="GS-T frozen from the reviewed drafts, with Luna's grades (M1.9)")
    frozen.add_argument("set", choices=["gs-t"])
    frozen.add_argument("--dsn", required=True)
    frozen.add_argument("--drafts", type=Path, default=REPO / "eval" / "golden" / "drafts" / "gs-t.jsonl")
    frozen.add_argument("--reviews", required=True, nargs="+", type=Path, help="`es-eval import --reviews` outputs")
    frozen.add_argument("--manifest", type=Path, default=MANIFEST)
    frozen.add_argument("--main-report", type=Path, default=REPO / "eval" / "reports" / "m1.9-drafting-gs-t.json")
    frozen.add_argument("--seed", required=True, type=int)
    frozen.add_argument("--grades", type=Path, default=None, help="`es-eval judge` grades (outside git)")
    frozen.add_argument("--pools", type=Path, default=None, help="`es-eval judge` pools (outside git)")
    frozen.add_argument("--out", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    frozen.add_argument("--report", type=Path, default=REPO / "eval" / "reports" / "m1.9-freeze-gs-t.json")

    sliced = commands.add_parser("slice", help="the reference slice and retest packets of frozen GS-T (M1.9)")
    sliced.add_argument("set", choices=["gs-t"])
    sliced.add_argument("--golden", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    sliced.add_argument("--runs", required=True, type=Path)
    sliced.add_argument("--pools", required=True, type=Path)
    sliced.add_argument("--grades", required=True, type=Path)
    sliced.add_argument("--dsn", required=True)
    sliced.add_argument("--manifest", type=Path, default=MANIFEST)
    sliced.add_argument("--seed", required=True, type=int)
    sliced.add_argument("--out", required=True, type=Path, help="the reference packets' directory (outside git)")
    sliced.add_argument("--retest-out", required=True, type=Path, help="the retest packets' directory (outside git)")
    sliced.add_argument("--report", type=Path, default=REPO / "eval" / "reports" / "m1.9-reference-slice.json")


def _read_grades(path: Path) -> dict[str, dict[str, int]]:
    grades: dict[str, dict[str, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        grades.setdefault(str(row["query_id"]), {})[str(row["url_key"])] = int(row["grade"])
    return grades


def _read_pools(path: Path) -> dict[str, pools.Pool]:
    found = json.loads(path.read_text(encoding="utf-8"))
    return {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                          denied=set(p["denied"]) | set(p.get("unreadable", [])))
            for q, p in found.items()}  # fmt: skip


def _work(args: argparse.Namespace) -> Path:
    return args.work or s1.default_work_dir()


def _s1(args: argparse.Namespace) -> int:
    if args.s1_command == "create":
        for line in s1.create(args.dsn, args.first_day):
            print(f"s1 create: {line}")
        return 0
    if args.s1_command == "manifest":
        work = _work(args)
        pins = Pins(**json.loads((work / "pins.json").read_text(encoding="utf-8")))
        with psycopg.connect(args.dsn) as conn:
            header = s1.write_manifest(conn, work / "digests.jsonl", args.out, pins, s1.read_repair(work))
        print(f"s1 manifest: {header['documents']} documents, watermark {header['read_model_watermark']} -> {args.out}")
        return 0
    if args.s1_command == "compare":
        _old_header, old_rows = s1.read_manifest(args.old)
        _new_header, new_rows = s1.read_manifest(args.new)
        print(json.dumps(s1.manifest_changes(old_rows, new_rows), sort_keys=True))
        return 0
    if args.s1_command == "repair":
        return _repair(args)
    if args.s1_command == "build":  # pragma: no cover -- the archive, the extract service and Voyage: M1.9
        pins = Pins(args.commit, args.extraction_vid, args.registry_version, args.space_id)
        work = _work(args)
        work.mkdir(parents=True, exist_ok=True)
        (work / "pins.json").write_text(json.dumps(pins.__dict__, sort_keys=True), encoding="utf-8")
        environment = read_environment_file(args.env_file)
        files = [line.strip() for line in args.files.read_text(encoding="utf-8").splitlines() if line.strip()]
        result = s1.build(
            args.dsn, files, pins, commit=s1.current_commit(REPO), digests=work / "digests.jsonl",
            **s1.production_inputs(lambda gate: s1.voyage_eval_client(environment, gate), args.extract_socket),
        )  # fmt: skip
        print(f"s1 build: {len(result.files_run)} file(s) run, {len(result.files_skipped)} already done, "
              f"{result.embed_jobs} embed job(s), {result.documents} listable documents")  # fmt: skip
        return 0
    header, rows = s1.read_manifest(args.manifest)  # pragma: no cover -- reads the archive
    inputs = s1.production_inputs(None, args.extract_socket)  # pragma: no cover
    sample = s1.sample_rows(rows, args.sample, args.seed)  # pragma: no cover
    done = s1.rematerialize(sample, inputs["client"], store.text_store(args.dir), inputs["extract"],
                            inputs["pipeline"]())  # pragma: no cover  # fmt: skip
    print(f"s1 rematerialize: {done.checked} of {header['documents']} records (seed {args.seed}); "
          f"reproduced: {done.reproduced}; "
          f"missing {len(done.url_keys_missing)}, extra {len(done.url_keys_extra)}, "
          f"body mismatch {len(done.body_mismatch)}")  # pragma: no cover  # fmt: skip
    return 0 if done.reproduced else 1  # pragma: no cover


def _repair(args: argparse.Namespace, voyage: Callable[[Any], Any] | None = None) -> int:
    """``s1 repair`` (M1.9a): ``--plan`` counts and projects with no call; otherwise the repair runs, refused unless the
    working tree is clean and holds ``--fix-commit``. ``voyage`` replaces the real client (tests)."""
    with psycopg.connect(args.dsn) as conn:
        plan = s1.plan_repair(conn)
    print(f"s1 repair: {plan.orphans} orphan(s), {plan.others} other document(s) needing a vector, {plan.held} "
          f"pending in a live embed job; projected {plan.tokens} tokens (estimate {plan.estimated_tokens}), "
          f"${plan.usd:.4f}")  # fmt: skip
    if args.plan:
        return 0
    if plan.usd > args.max_usd:  # the operator's stop: no call when the projection is over the cap
        raise s1.S1BuildError(f"refused: the projection ${plan.usd:.4f} is over ${args.max_usd:.2f}; stop and ask")
    head = s1.require_fix(REPO, args.fix_commit)
    if voyage is None:  # pragma: no cover -- the real client: M1.9a's run
        environment = read_environment_file(args.env_file)

        def voyage(gate: Any) -> Any:
            return s1.voyage_eval_client(environment, gate)

    result = s1.repair(args.dsn, voyage=voyage, commit=head, work=_work(args), cap_usd=args.max_usd,
                       at=lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
    print(f"s1 repair: {result.orphans} orphan(s) in {len(result.keys)} embed job(s); embedded {result.embedded}, "
          f"failed {result.failed}; {result.calls} call(s), {result.tokens} tokens, ${result.usd:.6f}")  # fmt: skip
    return 0


def _repin(args: argparse.Namespace, _clock: Clock) -> int:
    """``es-eval repin gs-t`` (M1.9a): the drafts re-pinned to the rewritten manifest, never redrawn."""
    _header, rows = s1.read_manifest(args.manifest)
    with psycopg.connect(args.dsn) as conn:
        done = searcheval.repin_drafts(conn, args.drafts, args.report, args.manifest, (r["url_key"] for r in rows))
    print(f"repin: {done['anchors']} anchor(s) checked; manifest_sha256 {done['manifest_sha256']} "
          f"(changed: {done['changed']}); previous {done['previous_manifest_sha256']}")  # fmt: skip
    return 0


def _plan(paths: list[Path]) -> int:
    plans = {str(path): golden.plan(golden.read_golden_file(path)) for path in paths}
    print(json.dumps(plans, indent=2, sort_keys=True))
    return 1 if any(p["problems"] for p in plans.values()) else 0


def _export(args: argparse.Namespace) -> int:
    queries = {item["item_id"]: item for item in golden.read_golden_file(args.golden).items}
    pool: dict[str, list[str]] = json.loads(args.pool.read_text(encoding="utf-8"))
    prompt = Prompt(args.prompt_version, args.prompt.read_text(encoding="utf-8"))
    batches = []
    with psycopg.connect(args.dsn) as conn:
        for query_id, url_keys in sorted(pool.items()):
            rows = conn.execute(
                "SELECT document_id, url_key FROM listable_documents WHERE url_key = ANY (%s)", [url_keys]
            ).fetchall()
            keys: dict[UUID, str] = {row[0]: row[1] for row in rows}
            views = read_documents(conn, list(keys), args.watermark, Purpose.RELEVANCE)  # denied: never read
            item = queries[query_id]
            query = reference.Query(query_id, item["text"], item["narrative"])
            batches.append((query, list(views.values()), keys))
    written = reference.export(batches, prompt, args.out, seed=args.seed, prefix=args.prefix)
    print(f"export: {len(written)} packet(s) -> {args.out}")
    return 0


def _manifest_pins(path: Path) -> tuple[date, int, str]:
    header, _rows = s1.read_manifest(path)
    return (
        date.fromisoformat(header["first_day"]),
        int(header["read_model_watermark"]),
        searcheval.manifest_digest(path),
    )


def _draft(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    first_day, manifest_watermark, digest = _manifest_pins(args.manifest)
    # A repaired S1 moves the manifest's watermark; the draw keeps the one its report recorded (M1.9a, ADR-031).
    watermark = searcheval.draw_watermark(args.report, manifest_watermark)
    environment = read_environment_file(args.env_file)
    with psycopg.connect(args.dsn) as conn:
        candidates, ids, planned = searcheval.plan_gs_t(conn, first_day, watermark, args.seed)
        read = read_documents(conn, [ids[a.url_key] for a, _s, _t in planned], watermark, Purpose.DRAFTING)
    views = {a.url_key: read[ids[a.url_key]] for a, _s, _t in planned}

    def open_style_session(style: str, n: int) -> judges.JudgeSession:
        version = searcheval.DRAFT_PROMPTS[style]
        prompt = Prompt(version, (searcheval.PROMPTS / f"{version}.md").read_text(encoding="utf-8"))
        return judges.open_session(
            run_id=f"m1.9-draft-gs-t-{style}", role="drafting", prompt=prompt, schema_name="gs_t_draft",
            schema=drafting.DRAFT_SCHEMAS["GS-T"],
            plan=PlannedCall("1", "openai", "gpt-6-luna", DRAFT_MAX_INPUT, DRAFT_MAX_OUTPUT, count=n),
            connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
        )  # fmt: skip

    header = searcheval.golden_header("GS-T", "draft", digest, first_day, labelled=False)

    def planned_ids() -> list[str]:
        return [drafting.draft_id("GS-T", a) for a, _s, _t in planned]

    record = searcheval.draw_record(args.report, args.out, planned_ids())
    extra = {"set": "GS-T", "seed": args.seed, "candidates": len(candidates), **record,
             "watermark": watermark, "manifest_sha256": digest, "words": DEEP_DETAIL_WORDS}  # fmt: skip

    def drafted() -> searcheval.DraftingRun:
        return searcheval.draft_gs_t(
            planned, views, open_style_session, out=args.out, report=args.report, header=header,
            first_day=first_day, now=lambda: clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), words=DEEP_DETAIL_WORDS,
            extra=extra,
        )  # fmt: skip

    run = drafted()
    # Dropped copies can leave the kept drafts under 20% reserve: draw more reserve anchors from the same held-out
    # pool and draft them, at most three rounds; a rerun tops up the same anchors (ADR-030).
    for round_ in range(1, 4):
        short = drafting.reserve_short(d.split for d in run.drafts.values())
        if not short:
            break
        taken = drafting.drawn_so_far(candidates, "GS-T", [a for a, _s, _t in planned], run.drafts.values(), run.copied)
        extras = drafting.top_up_reserve(candidates, "GS-T", seed=args.seed, drawn=taken, want=short, round_=round_)
        with psycopg.connect(args.dsn) as conn:
            more = read_documents(conn, [ids[a.url_key] for a, _s in extras], watermark, Purpose.DRAFTING)
        views.update({a.url_key: more[ids[a.url_key]] for a, _s in extras})
        planned += drafting.top_up_styles(planned, [a for a, _s in extras])
        extra.update({**searcheval.draw_record(args.report, args.out, planned_ids()),
                      "top_up_rounds": max(round_, record["top_up_rounds"])})  # fmt: skip
        run = drafted()
    if short := drafting.reserve_short(d.split for d in run.drafts.values()):
        print(f"draft: the reserve is still {short} item(s) short after three top-up rounds")
    problems = golden.validate_file(args.out)
    print(f"draft: {len(run.drafts)} kept of {len(planned)} drawn, {len(run.copied)} dropped for copying the anchor; "
          f"validator: {len(problems)} problem(s)")  # fmt: skip
    for problem in problems:
        print(f"draft: {problem}")
    return 1 if problems else 0


def _kept(args: argparse.Namespace, clock: Clock) -> int:
    """``es-eval kept gs-t``: the accepted and edited drafts as items (``drafting.kept_items``), written outside git
    for the runs and the judging that precede the freeze; every draft must have its review."""
    drafted = golden.read_golden_file(args.drafts)
    first_day = date.fromisoformat(drafted.header["s1_first_day"])
    drafts = searcheval.drafts_from_items(drafted.items, first_day)
    reviews: dict[str, dict[str, Any]] = {}
    for path in args.reviews:
        reviews.update(json.loads(path.read_text(encoding="utf-8")))
    stamp = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    items = drafting.kept_items([d for d in drafts if d.draft_id in reviews], reviews, first_day, stamp)
    header = {**drafted.header, "banner": golden.BANNER}
    reference._outside_git(args.out.parent)
    searcheval.write_golden(args.out, header, sorted(items, key=lambda item: str(item["item_id"])))
    print(f"kept: {len(items)} of {len(reviews)} reviewed draft(s); {len(drafts) - len(reviews)} not yet reviewed")
    return 0


def _shipped_settings() -> Any:
    from es.config.search import load_search_settings  # noqa: PLC0415 -- the product's settings, read at run time

    return load_search_settings()


def _runs(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: M1.9's run
    from es.search.pipeline import SearchPipeline  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415

    _first_day, watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    queries = [(str(item["item_id"]), str(item["text"])) for item in golden.read_golden_file(args.golden).items]
    with psycopg.connect(args.dsn) as conn:
        opt_out = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        opt_out_at = (opt_out.fetchone() or [None])[0]

    def factory(connections: Any, settings: Any, cache: Any, spec: searchruns.RunSpec) -> Any:
        gate = OptOutGate()
        client = s1.voyage_eval_client(environment, gate)
        reranker = Reranker(lambda: client, gate=gate, settings=settings.rerank)
        embedder = QueryEmbedder(lambda: client, gate=gate, cache=cache)
        dense = searchruns.ExactDenseRetriever() if spec.exact else None
        return SearchPipeline(connections, embedder, reranker, settings=settings, dense=dense)

    shipped = _shipped_settings()
    started = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        runs = searchruns.run_queries(args.dsn_api, queries, factory, shipped)
    except searchruns.DegradedSearchError as exc:  # nothing is written: the operator is asked
        raise SystemExit(f"runs: {exc}") from exc
    reference._outside_git(args.out.parent)
    args.out.write_text(json.dumps(runs.ranked, sort_keys=True) + "\n", encoding="utf-8")
    plan = {name: {**spec.__dict__, "served": runs.served[name], "reranked": runs.reranked.get(name, 0),
                   "rerank_enabled": searchruns.settings_for(spec, shipped).rerank.rerank_enabled,
                   "recency_floor": searchruns.settings_for(spec, shipped).recency.recency_floor}
            for name, spec in searchruns.RUN_PLAN.items()}  # fmt: skip
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "watermarks_read": sorted(runs.watermarks), "voyage_training_opt_out_at": opt_out_at,
              "golden_sha256": searchruns.file_sha256(args.golden), "queries": len(queries), "started": started,
              "finished": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "runs": plan,
              "voyage_calls": runs.voyage_calls, "voyage_tokens": runs.voyage_tokens,
              "ranked_sha256": searchruns.file_sha256(args.out), "ranked_where": "outside git (§10.6)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"runs: {len(queries)} queries x {len(searchruns.RUN_PLAN)} runs; watermarks {sorted(runs.watermarks)}; "
        f"served {json.dumps(runs.served, sort_keys=True)}; Voyage {runs.voyage_calls} {runs.voyage_tokens} tokens"
    )
    wrong = searchruns.fallbacks(runs, len(queries), shipped_rerank=shipped.rerank.rerank_enabled)
    for problem in wrong:
        print(f"runs: {problem}")
    return 0 if runs.watermarks == {watermark} and not wrong else 1


_KEYS_TO_IDS = "SELECT url_key, document_id FROM listable_documents WHERE url_key = ANY (%s)"


def _judge(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    _first_day, watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    items = {str(item["item_id"]): item for item in golden.read_golden_file(args.golden).items}
    ranked = json.loads(args.runs.read_text(encoding="utf-8"))
    ranked = {name: {q: keys for q, keys in lists.items() if q in items} for name, lists in ranked.items()}
    prompt = Prompt(searchruns.RELEVANCE_PROMPT,
                    (searcheval.PROMPTS / f"{searchruns.RELEVANCE_PROMPT}.md").read_text(encoding="utf-8"))  # fmt: skip
    done: dict[str, dict[str, int]] = {}
    if args.grades.exists():
        for line in args.grades.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.setdefault(row["query_id"], {})[row["url_key"]] = int(row["grade"])
    rounds: list[int] = []
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # reads only; a Batch wait holds no transaction
        pooled_keys = sorted({k for lists in ranked.values() for keys in lists.values() for k in keys[:20]})
        members = pools.read_members(conn, pooled_keys)
        pooled = searchruns.pool_queries(ranked, members)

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
                plan=PlannedCall("2", "openai", "gpt-6-luna", JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, count=n, batch=True),
                connect=lambda: judges.openai_transport(environment), watermark=watermark, calibrating=True,
                clock=clock,
            )  # fmt: skip

        reference._outside_git(args.grades.parent)

        def save(judged: searchruns.Judged) -> None:  # after every round: no paid grade is lost
            searchruns.write_jsonl(args.grades, [{"query_id": q, "url_key": k, "grade": g}
                                                 for q, grades in sorted(judged.grades.items())
                                                 for k, g in sorted(grades.items())])  # fmt: skip

        judged = searchruns.judge_pools(items, pooled, read_views, open_judge, seed=args.seed, done=done, save=save)
    save(judged)
    args.pools.write_text(json.dumps({q: {"judge": p.judge, "copies": p.copies, "denied": sorted(p.denied),
                                          "unreadable": judged.unreadable.get(q, [])}
                                      for q, p in sorted(pooled.items())}, sort_keys=True) + "\n",
                          encoding="utf-8")  # fmt: skip
    graded = [g for grades in judged.grades.values() for g in grades.values()]
    sizes = sorted(len(p.judge) for p in pooled.values())
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "golden_sha256": searchruns.file_sha256(args.golden), "runs_sha256": searchruns.file_sha256(args.runs),
              "queries": len(pooled), "seed": args.seed, "prompt_version": prompt.version,
              "prompt_sha256": prompt.sha256, "pooled_to_judge": sum(sizes),
              "pool_size": {"min": sizes[0], "median": sizes[len(sizes) // 2], "max": sizes[-1]} if sizes else {},
              "copies": sum(len(p.copies) for p in pooled.values()),
              "denied": sum(len(p.denied) for p in pooled.values()),
              "unreadable": sum(len(v) for v in judged.unreadable.values()), "judged": len(graded),
              "grades": {str(g): graded.count(g) for g in (0, 1, 2, 3)}, "failed_calls": judged.failed_calls,
              "already_judged": sum(len(v) for v in done.values()), "sessions": judged.sessions,
              "provisional": "calibration input: Luna's labels count only after calibration passes (§10.8)",
              "grades_sha256": searchruns.file_sha256(args.grades), "grades_where": "outside git (§10.6)",
              "pools_sha256": searchruns.file_sha256(args.pools)}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"judge: {len(pooled)} pools, {sum(sizes)} to judge, {len(graded)} graded, {judged.failed_calls} failed "
          f"call(s) after retry, {report['unreadable']} unreadable; grades {report['grades']}")  # fmt: skip
    return 0


def _freeze(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    """``es-eval freeze gs-t``: the frozen GS-T (ADR-034), Luna's grades on its items when given."""
    drafted = golden.read_golden_file(args.drafts)
    first_day, manifest_watermark, digest = _manifest_pins(args.manifest)
    watermark = searcheval.draw_watermark(args.main_report, manifest_watermark)
    drafts = searcheval.drafts_from_items(drafted.items, first_day)
    reviews: dict[str, dict[str, Any]] = {}
    for path in args.reviews:
        reviews.update(json.loads(path.read_text(encoding="utf-8")))
    with psycopg.connect(args.dsn) as conn:
        keys = sorted({d.anchor.url_key for d in drafts})
        ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [keys]).fetchall()}
        read = read_documents(conn, list(ids.values()), watermark, Purpose.DRAFTING)
    views = {k: read[i] for k, i in ids.items() if i in read}

    def copies(item: dict[str, Any]) -> bool:
        return searcheval.copies_anchor({"query": item["text"], "narrative": item["narrative"]},
                                        views[item["anchors"][0]])  # fmt: skip

    if (args.grades is None) != (args.pools is None):
        print("freeze: --grades and --pools go together (copies inherit and unreadable documents drop by the pools)")
        return 2
    grades = None
    if args.grades is not None:
        judged = _read_grades(args.grades)
        pooled = _read_pools(args.pools)
        grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else g for q, g in judged.items()}
    stamp = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    labeler = f"judge:gpt-6-luna@{searchruns.RELEVANCE_PROMPT}"
    done = searcheval.freeze_gs_t(drafts, reviews, first_day, seed=args.seed, labelled_at=stamp, copies=copies,
                                  grades=grades, labeler=labeler)  # fmt: skip
    searcheval.write_golden(args.out, searcheval.golden_header("GS-T", "frozen", digest, first_day, labelled=True),
                            done.items)  # fmt: skip
    problems = golden.validate_file(args.out)
    tags = Counter(t for item in done.items for t in item["tags"] if not t.startswith("topic:"))
    report = {"banner": golden.BANNER, "set": "GS-T", "seed": args.seed, "manifest_sha256": digest,
              "drafts": len(drafts), "verdicts": dict(Counter(done.verdicts.values())), "kept": done.kept,
              "copied_after_edit": done.copied, "frozen": len(done.items),
              "splits": dict(Counter(str(item["split"]) for item in done.items)), "tags": dict(sorted(tags.items())),
              "labels": "Luna's grades (provisional until calibration)" if grades is not None else "none yet",
              "golden_sha256": searchruns.file_sha256(args.out), "problems": [str(p) for p in problems]}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"freeze: {len(done.items)} of {done.kept} kept ({len(done.copied)} copied after an edit); splits "
          f"{report['splits']}; validator: {len(problems)} problem(s)")  # fmt: skip
    for problem in problems:
        print(f"freeze: {problem}")
    return 1 if problems else 0


def _slice(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    """``es-eval slice gs-t``: §10.8's reference slice (40 queries) and its retest (80 pairs), as packets."""
    _first_day, watermark, digest = _manifest_pins(args.manifest)
    items = {str(item["item_id"]): item for item in golden.read_golden_file(args.golden).items}
    ranked = json.loads(args.runs.read_text(encoding="utf-8"))
    pooled, grades = _read_pools(args.pools), _read_grades(args.grades)
    chosen = calibration.reference_queries(list(items.values()), seed=args.seed)
    pairs = {q: searchruns.slice_documents(pooled[q], {name: lists.get(q, []) for name, lists in ranked.items()},
                                           grades.get(q, {}), seed=args.seed) for q in chosen}  # fmt: skip
    retest = calibration.retest_pairs([(q, k) for q, keys in pairs.items() for k in keys], seed=args.seed)
    prompt = Prompt(searchruns.RELEVANCE_PROMPT,
                    (searcheval.PROMPTS / f"{searchruns.RELEVANCE_PROMPT}.md").read_text(encoding="utf-8"))  # fmt: skip
    words = {q: searchruns.judge_words(items[q]) for q in chosen}
    with psycopg.connect(args.dsn) as conn:
        keys = sorted({k for keys in pairs.values() for k in keys})
        ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [keys]).fetchall()}
        views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)

    def batches(wanted: dict[str, list[str]]) -> list[Any]:
        out = []
        for q, url_keys in sorted(wanted.items()):
            item = items[q]
            by_id = {ids[k]: k for k in url_keys}
            out.append((reference.Query(q, str(item["text"]), str(item["narrative"])),
                        [views[ids[k]] for k in url_keys], by_id))  # fmt: skip
        return out

    retested: dict[str, list[str]] = {}
    for q, k in retest:
        retested.setdefault(q, []).append(k)
    written = reference.export(batches(pairs), prompt, args.out, seed=args.seed, prefix="ref", words=words)
    rewritten = reference.export(batches(retested), prompt, args.retest_out, seed=args.seed, prefix="retest",
                                 words=words)  # fmt: skip
    report = {"banner": golden.BANNER, "set": "GS-T", "seed": args.seed, "manifest_sha256": digest,
              "watermark": watermark, "golden_sha256": searchruns.file_sha256(args.golden),
              "prompt_version": prompt.version, "prompt_sha256": prompt.sha256, "queries": len(pairs),
              "pairs": sum(map(len, pairs.values())), "slice": pairs, "packets": written,
              "retest_pairs": [[q, k] for q, k in retest], "retest_packets": rewritten,
              "packets_where": "outside git (article text; 97 days from fetch)"}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"slice: {len(pairs)} queries, {report['pairs']} pairs in {len(written)} packet(s); retest {len(retest)} "
          f"pairs in {len(rewritten)} packet(s)")  # fmt: skip
    return 0


DRAW_OUT = {"gs-k": REPO / "eval" / "golden" / "gs-k.jsonl", "gs-m": REPO / "eval" / "reports" / "m1.9-gs-m-seeds.json"}


def draw_out(set_name: str, out: Path | None) -> Path:
    """``es-eval draw``'s output: ``--out`` when given, else GS-K's golden file or GS-M's seeds record (ADR-035)."""
    return out or DRAW_OUT[set_name]


def _draw(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    """``es-eval draw gs-k``: 400 anchors drawn at S1's watermark (the manifest's), labelled by construction.
    ``es-eval draw gs-m``: GS-M's 30 seeds at the same watermark, a text-free record with no labels (ADR-035)."""
    if args.set == "gs-m":
        return _draw_gs_m(args)
    out = draw_out(args.set, args.out)
    first_day, watermark, digest = _manifest_pins(args.manifest)
    with psycopg.connect(args.dsn) as conn:
        candidates, _ids = searcheval.anchor_candidates(conn, first_day, watermark)
        drawn = drafting.draw_anchors(candidates, "GS-K", seed=args.seed)
        groups = searcheval.syndication_groups(conn, [a.url_key for a, _s in drawn], watermark)
    stamp = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    items = searcheval.gs_k_items(drawn, groups, first_day, seed=args.seed, labelled_at=stamp)
    header = searcheval.golden_header("GS-K", "frozen", digest, first_day, labelled=False)
    searcheval.write_golden(out, header, items)
    problems = golden.validate_file(out)
    grouped = sum(len(item["labels"]["group"]) > 1 for item in items)
    print(f"draw: {len(items)} GS-K item(s) at watermark {watermark}, {grouped} in a syndication group of two or more; "
          f"validator: {len(problems)} problem(s)")  # fmt: skip
    for problem in problems:
        print(f"draw: {problem}")
    return 1 if problems else 0


def _draw_gs_m(args: argparse.Namespace) -> int:  # pragma: no cover -- reads S1: M1.9's run
    first_day, watermark, digest = _manifest_pins(args.manifest)
    with psycopg.connect(args.dsn) as conn:
        candidates, _ids = searcheval.anchor_candidates(conn, first_day, watermark)
    seeds = searcheval.gs_m_seeds(drafting.draw_anchors(candidates, "GS-M", seed=args.seed), first_day)
    out = draw_out(args.set, args.out)
    record = {"banner": golden.BANNER,
              "banner_note": "the seeds hold no model labels; the banner is carried as AC-11 asks of every report",
              "set": "GS-M", "snapshot": searcheval.SNAPSHOT, "manifest_sha256": digest, "watermark": watermark,
              "seed": args.seed, "seeds": seeds, "splits": dict(Counter(str(s["split"]) for s in seeds)),
              "scopes": dict(Counter(str(s["scope"]) for s in seeds)),
              "labels": "none: the judged top 10 of EP-04's similar documents, at M2.1 (D-M1.9-3)"}  # fmt: skip
    out.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"draw: {len(seeds)} GS-M seed(s) at watermark {watermark}; splits {record['splits']}; "
          f"scopes {record['scopes']}")  # fmt: skip
    return 0


def _draft_deep(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M1.9's run
    """GS-T's deep-detail top-up (ADR-034): long anchors drawn per split past every anchor drawn so far, at the GS-T
    draw's watermark; one deep-detail session a style; drafts appended to the drafts file, its own report."""
    first_day, manifest_watermark, digest = _manifest_pins(args.manifest)
    watermark = searcheval.draw_watermark(args.main_report, manifest_watermark)
    environment = read_environment_file(args.env_file)
    main = json.loads(args.main_report.read_text(encoding="utf-8"))
    with psycopg.connect(args.dsn) as conn:
        candidates, ids, planned_main = searcheval.plan_gs_t(conn, first_day, watermark, int(main["seed"]))
        known = {str(item["item_id"]) for item in golden.read_golden_file(args.out).items} | set(main["copied"])
        drawn = [a for a, _s, _t in planned_main] + [a for a in candidates if drafting.draft_id("GS-T", a) in known]
        long_keys = searcheval.long_anchors(conn, watermark, args.min_words)
        want = {"dev": args.dev, "test": args.test, "reserve": args.reserve}
        planned = searcheval.plan_deep_top_up(candidates, drawn, long_keys, want, seed=args.seed, report=args.report,
                                              held_seed=int(main["seed"]))  # fmt: skip
        read = read_documents(conn, [ids[a.url_key] for a, _s, _t in planned], watermark, Purpose.DRAFTING)
    views = {a.url_key: read[ids[a.url_key]] for a, _s, _t in planned}

    def open_style_session(style: str, n: int) -> judges.JudgeSession:
        version = searcheval.DEEP_PROMPTS[style]
        prompt = Prompt(version, (searcheval.PROMPTS / f"{version}.md").read_text(encoding="utf-8"))
        return judges.open_session(
            run_id=f"m1.9-draft-gs-t-deep-{style}", role="drafting", prompt=prompt, schema_name="gs_t_draft",
            schema=drafting.DRAFT_SCHEMAS["GS-T"],
            plan=PlannedCall("1", "openai", "gpt-6-luna", DRAFT_MAX_INPUT, DRAFT_MAX_OUTPUT, count=n),
            connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
        )  # fmt: skip

    header = searcheval.golden_header("GS-T", "draft", digest, first_day, labelled=False)
    extra = {"set": "GS-T", "tag": searcheval.DEEP_TAG, "seed": args.seed, "want": want, "min_words": args.min_words,
             "long_candidates": len(long_keys), "watermark": watermark, "manifest_sha256": digest,
             "words": DEEP_DETAIL_WORDS, "planned": [[a.url_key, s, t] for a, s, t in planned]}  # fmt: skip
    run = searcheval.draft_gs_t(
        planned, views, open_style_session, out=args.out, report=args.report, header=header, first_day=first_day,
        now=lambda: clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), words=DEEP_DETAIL_WORDS, extra=extra,
        require_tag=searcheval.DEEP_TAG,
    )  # fmt: skip
    planned_ids = {drafting.draft_id("GS-T", a) for a, _s, _t in planned}
    kept = sorted(planned_ids & set(run.drafts))
    problems = golden.validate_file(args.out)
    print(f"draft-deep: {len(kept)} kept of {len(planned)} drawn, {len(planned_ids & set(run.copied))} copied, "
          f"{len(planned_ids & set(run.untagged))} untagged; validator: {len(problems)} problem(s)")  # fmt: skip
    for problem in problems:
        print(f"draft-deep: {problem}")
    return 1 if problems else 0


def _review(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    first_day, watermark, _digest = _manifest_pins(args.manifest)
    drafts = searcheval.drafts_from_items(golden.read_golden_file(args.drafts).items, first_day)
    if args.only is not None:  # a later batch: the drafts its report planned (the deep-detail top-up, ADR-034)
        planned = json.loads(args.only.read_text(encoding="utf-8"))["planned"]
        wanted = {drafting.draft_id("GS-T", Anchor(key, "", "", 0, "")) for key, _split, _style in planned}
        drafts = [d for d in drafts if d.draft_id in wanted]
    keys = [d.anchor.url_key for d in drafts]
    with psycopg.connect(args.dsn) as conn:
        rows = conn.execute("SELECT document_id, url_key FROM listable_documents WHERE url_key = ANY (%s)", [keys])
        by_id = {row[0]: row[1] for row in rows.fetchall()}
        views = read_documents(conn, list(by_id), watermark, Purpose.RELEVANCE)
    by_key = {by_id[i]: view for i, view in views.items()}
    version = args.prompt
    prompt = Prompt(version, (searcheval.PROMPTS / f"{version}.md").read_text(encoding="utf-8"))
    written = drafting.review_packets(drafts, by_key, prompt, directory=args.out, packets=args.packets,
                                      prefix=args.prefix, words=args.words)  # fmt: skip
    print(f"review: {len(written)} packet(s) for {len(drafts)} draft(s) -> {args.out}")
    return 0


def _determinism(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- Voyage: M1.9's run
    from es.search.pipeline import SearchPipeline  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415

    _first_day, watermark, digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    with psycopg.connect(args.dsn) as conn:
        queries = searcheval.headline_sample(conn, watermark, args.n, args.seed)
        opt_out = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        opt_out_at = (opt_out.fetchone() or [None])[0]

    def factory(connections: Any, settings: Any, cache: Any) -> Any:
        gate = OptOutGate()
        client = s1.voyage_eval_client(environment, gate)
        reranker = Reranker(lambda: client, gate=gate, settings=settings.rerank)
        embedder = QueryEmbedder(lambda: client, gate=gate, cache=cache)
        return SearchPipeline(connections, embedder, reranker, settings=settings)

    # REQ-D3-01 reads runs 0 and 2: lexical, and hybrid on one query vector. Run 1 (each run embeds) measures Voyage's
    # call-to-call variance and run 3 adds rerank's; both are reported, not required (ADR-028, note of 2026-12-09).
    plan = searcheval.DETERMINISM_PLAN
    runs = [searcheval.determinism(args.dsn_api, queries, factory, mode=step.mode, rerank=step.rerank,
                                   share_embedding=step.shared) for step in plan]  # fmt: skip
    report = {"banner": golden.BANNER, "snapshot": "S1", "manifest_sha256": digest, "watermark": watermark,
              "seed": args.seed, "voyage_training_opt_out_at": opt_out_at,
              "queries": len(queries), "query_source": "S1 headlines, seeded, read at run time (not stored)",
              "runs": [{**r.__dict__, "holds": r.holds, "required": step.required}
                       for r, step in zip(runs, plan, strict=True)]}  # fmt: skip
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True, default=dict) + "\n", encoding="utf-8")
    for r in runs:
        print(f"determinism: {r.mode} rerank={r.rerank} shared_embedding={r.shared_embedding}: "
              f"{r.identical} of {r.queries} identical; served {r.served}")  # fmt: skip
    print(f"determinism: every run at S1's watermark {watermark}: {all(r.watermarks == (watermark,) for r in runs)}")
    return 0 if searcheval.determinism_passes(runs, plan, watermark) else 1


RUN_STEPS: dict[str, Callable[[argparse.Namespace, Clock], int]] = {
    "draw": _draw, "kept": _kept, "runs": _runs, "judge": _judge, "draft": _draft, "draft-deep": _draft_deep,
    "review": _review, "determinism": _determinism, "repin": _repin, "freeze": _freeze, "slice": _slice,
}  # fmt: skip


def command(args: argparse.Namespace, clock: Clock) -> int:
    if args.command == "s1":
        return _s1(args)
    if args.command == "plan":
        return _plan(args.paths)
    if args.command == "export":
        return _export(args)
    if args.command == "label":
        run = reference.label(args.packets, args.results, marker=args.marker, limit=args.limit, clock=clock)
        print(f"label: {len(run.labelled)} labelled, {len(run.skipped)} already done, {len(run.failed)} kept aside "
              f"(.err, run again next pass), stopped: {run.stopped}")  # fmt: skip
        if run.error is not None:
            print(f"label: stopped on a failed session, rerun to resume: {run.error}")
        return 1 if run.failed else 0
    args.labels.parent.mkdir(parents=True, exist_ok=True)
    if args.reviews:
        reviews, records = reference.import_reviews(args.packets, args.results)
        args.labels.write_text(json.dumps(reviews, sort_keys=True, indent=1) + "\n", encoding="utf-8")
        reference.write_records(args.record, records)
        print(f"import: {len(reviews)} review(s) from {len(records)} packet(s)")
        return 0
    labels, records = reference.import_results(args.packets, args.results)
    args.labels.write_text("".join(json.dumps(label.__dict__, sort_keys=True) + "\n" for label in labels),
                           encoding="utf-8")  # fmt: skip
    reference.write_records(args.record, records)
    print(f"import: {len(labels)} label(s) from {len(records)} packet(s)")
    return 0
