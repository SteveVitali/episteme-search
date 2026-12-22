"""θ, the monitors' semantic threshold (spec Part 07 §7.1's θ table; REQ-C5-06; M4a.2, ADR-062).

One cosine threshold per embedding space, ``embedding_spaces.monitor_theta``, set once by this procedure:

- **Inputs**: the GS-T queries (Part 10 §10.7) and one day of window documents with their vectors in the active space.
  A query's *candidates* are that day's listable documents its hybrid monitor would match on the semantic leg alone:
  not matched by the head's lexical leg (``tsv_head @@ query_tsq``), ranked by cosine (:func:`read_candidates`).
- **Calibrate**: for each query, the cosine at which it would make 5 semantic-only matches that day (its fifth
  candidate's); θ is the median (:func:`calibrate`). A query with fewer than 5 candidates gives no cosine and is
  counted as such.
- **Check**: 100 semantic-only matches at θ, drawn in a seeded order across the queries, are graded by the Luna
  labeler of Part 10 §10.8; precision is the share at grade ≥ 2. A document that denies AI use is neither sent nor
  judged (§10.15): it is left out of the draw (:func:`draw`).
- **Adjust**: precision below 0.7 raises θ by 0.02 and checks again; a document graded once is not sent again. The
  procedure ends at the first θ that passes, or with no θ once no candidate is left at or above it (:func:`procedure`).

The report (:func:`report_markdown`, and its JSON) is marked model-labelled, not human-validated. :func:`write_theta`
writes θ for the active space with an ``audit_log`` row naming the report's digest, in one transaction; it is the
command's last step and is taken only on ``--write``, after the report is written. The real run embeds the queries on
Voyage and grades on Luna (``es-eval theta``; M4c.7 or after opening, §7.1 "When"); the tests run the procedure on fake
vectors and a fake labeler, with no vendor call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from es.clock import Clock
from es.db.audit import write_audit_sync
from es_eval.audit import RELEVANCE_SENDABLE_SQL

__all__ = [
    "LABEL",
    "MATCHES",
    "PRECISION",
    "SAMPLE",
    "STEP",
    "Candidate",
    "Check",
    "Grader",
    "ThetaReport",
    "add_commands",
    "calibrate",
    "command",
    "draw",
    "procedure",
    "read_candidates",
    "report_json",
    "report_markdown",
    "write_theta",
]

MATCHES = 5  # §7.1 Calibrate: the cosine at which a query would make 5 semantic-only matches that day
SAMPLE = 100  # §7.1 Check: 100 semantic-only matches at θ
PRECISION = 0.7  # §7.1 Adjust and GATE-G3
STEP = 0.02  # §7.1 Adjust
GOOD = 2  # §10.8: a grade of 2 or 3 counts as relevant
LABEL = "model-labelled, not human-validated"
ACTION = "monitor_theta.set"

type Conn = psycopg.Connection[Any]
# The labeler: url_keys by query id → their grades (0 to 3) by query id and url_key. A key it does not grade is
# unjudged (an unreadable document) and counts neither way.
type Grader = Callable[[Mapping[str, Sequence[str]]], Mapping[str, Mapping[str, int]]]


@dataclass(frozen=True)
class Candidate:
    query_id: str
    url_key: str
    cosine: float
    denied: bool = False


@dataclass(frozen=True)
class Check:
    theta: float
    eligible: int  # semantic-only matches at θ that may be sent (no denied document)
    denied: int  # at θ, left out under §10.15
    judged: int
    relevant: int

    @property
    def precision(self) -> float | None:
        return self.relevant / self.judged if self.judged else None


@dataclass
class ThetaReport:
    day: str
    space_id: int | None
    seed: int
    queries: int
    calibrated: int  # queries with at least MATCHES candidates
    calibrated_theta: float | None
    theta: float | None  # the θ that passed; None: no θ (the leg stays off)
    checks: list[Check] = field(default_factory=list)
    label: str = LABEL

    def as_json(self) -> dict[str, Any]:
        body = asdict(self)
        body["checks"] = [{**asdict(c), "precision": c.precision} for c in self.checks]
        return body


def calibrate(candidates: Sequence[Candidate], k: int = MATCHES) -> tuple[float | None, int]:
    """θ before the check, and how many queries gave a cosine: per query, its ``k``-th highest cosine; the median."""
    by_query: dict[str, list[float]] = {}
    for c in candidates:
        by_query.setdefault(c.query_id, []).append(c.cosine)
    kth = [sorted(cosines, reverse=True)[k - 1] for cosines in by_query.values() if len(cosines) >= k]
    return (round(statistics.median(kth), 4) if kth else None), len(kth)


def draw(candidates: Sequence[Candidate], theta: float, seed: int, n: int = SAMPLE) -> tuple[list[Candidate], int]:
    """At most ``n`` semantic-only matches at ``theta`` in a seeded order (the same seed draws the same ones), and the
    number of denied documents left out (never drawn, so never sent or judged)."""
    at = sorted((c for c in candidates if c.cosine >= theta), key=lambda c: (c.query_id, c.url_key))
    eligible = [c for c in at if not c.denied]
    random.Random(seed).shuffle(eligible)  # noqa: S311 -- a reproducible draw, not a secret
    return eligible[:n], len(at) - len(eligible)


def procedure(
    candidates: Sequence[Candidate],
    grade: Grader,
    *,
    seed: int,
    day: date,
    space_id: int | None,
    n: int = SAMPLE,
    calibration: tuple[float | None, int] | None = None,
    queries: int | None = None,
) -> ThetaReport:
    """§7.1's calibrate, check and adjust over ``candidates``, grading through ``grade``. ``candidates`` must hold every
    semantic-only match at or above the calibrated θ (a cut list would draw only the nearest, and overstate
    precision); ``calibration`` is θ and its query count when they were computed on another read (the command's:
    each query's nearest five), else they are computed from ``candidates``."""
    theta, calibrated = calibration if calibration is not None else calibrate(candidates)
    queries = queries if queries is not None else len({c.query_id for c in candidates})
    report = ThetaReport(day.isoformat(), space_id, seed, queries, calibrated, theta, None)
    graded: dict[tuple[str, str], int] = {}
    top = max((c.cosine for c in candidates), default=0.0)
    while theta is not None and theta <= top:
        drawn, denied = draw(candidates, theta, seed, n)
        todo: dict[str, list[str]] = {}
        for c in drawn:
            if (c.query_id, c.url_key) not in graded:
                todo.setdefault(c.query_id, []).append(c.url_key)
        if todo:
            for query_id, grades in grade(todo).items():
                graded.update({(query_id, key): int(g) for key, g in grades.items() if key in todo.get(query_id, ())})
        judged = [graded[(c.query_id, c.url_key)] for c in drawn if (c.query_id, c.url_key) in graded]
        check = Check(theta, len(drawn), denied, len(judged), sum(g >= GOOD for g in judged))
        report.checks.append(check)
        if check.precision is not None and check.precision >= PRECISION:
            report.theta = theta
            return report
        theta = round(theta + STEP, 4)
    return report


# ``denied``: not sendable under §10.15, as ``es_eval.audit`` reads for relevance (``RELEVANCE_SENDABLE_SQL``); such a
# document is never drawn. The day is a UTC day
# whatever the session's time zone (I-12).
_CANDIDATES = f"""
SELECT d.url_key, (1 - (e.emb <=> %(v)s::halfvec(1024)))::float8, NOT {RELEVANCE_SENDABLE_SQL}
FROM listable_documents d
JOIN doc_embeddings e USING (document_id)
JOIN search_text t USING (document_id)
WHERE e.space_id = (SELECT space_id FROM embedding_spaces WHERE status = 'active')
  AND d.published_at >= (%(day)s::date)::timestamp AT TIME ZONE 'UTC'
  AND d.published_at < (%(day)s::date + 1)::timestamp AT TIME ZONE 'UTC'
  AND NOT t.tsv_head @@ websearch_to_tsquery('english', %(q)s)
  AND (%(floor)s::float8 IS NULL OR e.emb <=> %(v)s::halfvec(1024) <= 1 - %(floor)s::float8)
ORDER BY e.emb <=> %(v)s::halfvec(1024), d.url_key
LIMIT %(limit)s
"""  # noqa: S608 -- a constant only


def read_candidates(
    conn: Conn,
    queries: Mapping[str, tuple[str, str]],
    day: date,
    *,
    limit: int | None = None,
    floor: float | None = None,
) -> list[Candidate]:
    """Each query's semantic-only candidates of ``day`` (UTC, by ``published_at``), nearest first: at most ``limit``
    of them (None: all), and only those at cosine ``floor`` or above (None: any). ``queries`` maps a query id to its
    text and its vector (a ``halfvec`` literal in the active space). The command reads each query's nearest
    :data:`MATCHES` to calibrate, then every candidate at or above the calibrated θ to check."""
    out: list[Candidate] = []
    for query_id, (q, vector) in sorted(queries.items()):
        params = {"v": vector, "day": day, "q": q, "limit": limit, "floor": floor}
        rows = conn.execute(_CANDIDATES, params).fetchall()
        out += [Candidate(query_id, str(key), float(cos), bool(denied)) for key, cos, denied in rows]
    return out


def report_markdown(report: ThetaReport) -> str:
    """The committed calibration report (§7.1 "When"): figures only, no query text, no document."""
    lines = [
        "# Monitor θ calibration report",
        "",
        f"**{LABEL}.** Grades are Luna's (Part 10 §10.8); no human validated them.",
        "",
        f"- day: {report.day}; space: {report.space_id}; seed: {report.seed}",
        f"- queries: {report.queries}; with {MATCHES} semantic-only matches: {report.calibrated}",
        f"- calibrated θ (median): {report.calibrated_theta}",
        f"- θ: {report.theta if report.theta is not None else 'none: precision never reached 0.7, the leg stays off'}",
        "",
        "| θ | eligible | denied (not sent) | judged | relevant | precision |",
        "|---|---|---|---|---|---|",
    ]
    for c in report.checks:
        precision = "n/a" if c.precision is None else f"{c.precision:.3f}"
        lines.append(f"| {c.theta:.4f} | {c.eligible} | {c.denied} | {c.judged} | {c.relevant} | {precision} |")
    return "\n".join(lines) + "\n"


def report_json(report: ThetaReport) -> str:
    return json.dumps(report.as_json(), indent=1, sort_keys=True) + "\n"


_SET = """
WITH old AS (SELECT space_id, monitor_theta FROM embedding_spaces WHERE status = 'active' FOR UPDATE)
UPDATE embedding_spaces s SET monitor_theta = %s FROM old WHERE s.space_id = old.space_id
RETURNING old.space_id, old.monitor_theta
"""


def write_theta(conn: Conn, theta: float, report_sha256: str, actor: str) -> int:
    """θ for the active space, with its ``audit_log`` row (the old and new θ and the report's digest), in one
    transaction. Returns the space id; raises ``LookupError`` when no space is active."""
    if not 0.0 < theta <= 1.0:
        raise ValueError("θ is a cosine in (0, 1]")
    with conn.transaction():
        row = conn.execute(_SET, [theta]).fetchone()
        if row is None:
            raise LookupError("no active embedding space")
        space_id, old = int(row[0]), row[1]
        write_audit_sync(
            conn, actor=actor, action=ACTION, object_kind="embedding_space", object_id=str(space_id),
            old={"monitor_theta": None if old is None else float(old)},
            new={"monitor_theta": theta, "calibration_report_sha256": report_sha256},
        )  # fmt: skip
    return space_id


# ---- es-eval theta ---------------------------------------------------------------------------------------------------


def add_commands(commands: Any) -> None:
    run = commands.add_parser("theta", help="θ for the monitors' semantic leg (§7.1; Voyage and Luna: M4c.7)")
    run.add_argument("--golden", required=True, type=Path, help="the frozen GS-T")
    run.add_argument("--dsn", required=True, help="the evaluation database (its active space, vectors and text)")
    run.add_argument("--env-file", required=True, type=Path)
    run.add_argument("--manifest", required=True, type=Path)
    run.add_argument("--day", required=True, type=date.fromisoformat, help="the day of window documents (UTC)")
    run.add_argument("--seed", required=True, type=int)
    run.add_argument("--run-id", required=True)
    run.add_argument("--report", required=True, type=Path, help="the report's JSON; its markdown beside it (.md)")
    run.add_argument("--write", action="store_true", help="then write θ for the active space, audited")
    run.add_argument("--actor", default="operator", help="the audit row's actor")


def command(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage and Luna: M4c.7's run
    import asyncio  # noqa: PLC0415

    from es.search.budget import BudgetConfig  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder, prepare  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415
    from es_eval import golden, judges, pools, s1, searcheval, searchruns  # noqa: PLC0415
    from es_eval.audit import Purpose, read_documents  # noqa: PLC0415
    from es_eval.commands import _KEYS_TO_IDS, JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, _manifest_pins  # noqa: PLC0415
    from es_eval.fingerprint import Prompt  # noqa: PLC0415
    from es_eval.keys import read_environment_file  # noqa: PLC0415
    from es_eval.spend import PlannedCall  # noqa: PLC0415

    _first_day, watermark, _digest = _manifest_pins(args.manifest)
    environment = read_environment_file(args.env_file)
    items = {str(item["item_id"]): item for item in golden.read_golden_file(args.golden).items}
    gate = OptOutGate()
    embedder = QueryEmbedder(lambda: s1.voyage_eval_client(environment, gate), gate=gate)

    async def vectors() -> dict[str, tuple[str, str]]:
        out: dict[str, tuple[str, str]] = {}
        async with await psycopg.AsyncConnection.connect(args.dsn, autocommit=True) as aconn:
            for query_id, item in sorted(items.items()):
                prep = await prepare(aconn, BudgetConfig.from_quotas(), clock)
                found = await embedder.embed(str(item["text"]), prep)
                if found.vector is not None:
                    out[query_id] = (str(item["text"]), found.vector.literal())
        return out

    queries = asyncio.run(vectors())
    prompt = Prompt(searchruns.RELEVANCE_PROMPT,
                    (searcheval.PROMPTS / f"{searchruns.RELEVANCE_PROMPT}.md").read_text(encoding="utf-8"))  # fmt: skip
    rounds: list[int] = []
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        space = conn.execute("SELECT space_id FROM embedding_spaces WHERE status = 'active'").fetchone()
        calibration = calibrate(read_candidates(conn, queries, args.day, limit=MATCHES))
        floor = calibration[0]
        candidates = [] if floor is None else read_candidates(conn, queries, args.day, floor=floor)

        def read_views(keys: Any) -> dict[str, Any]:
            ids = {str(k): i for k, i in conn.execute(_KEYS_TO_IDS, [list(keys)]).fetchall()}
            views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)
            return {k: views[i] for k, i in ids.items() if i in views}

        def open_judge(n: int) -> judges.JudgeSession:
            rounds.append(n)
            return judges.open_session(
                run_id=f"{args.run_id}-r{len(rounds)}", role="relevance", prompt=prompt, schema_name="relevance_grades",
                schema=searchruns.JUDGE_SCHEMA,
                plan=PlannedCall("2", "openai", "gpt-6-luna", JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, count=n, batch=True),
                connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
            )  # fmt: skip

        def grade(todo: Mapping[str, Sequence[str]]) -> Mapping[str, Mapping[str, int]]:
            pooled = {q: pools.Pool(q, judge=list(keys)) for q, keys in todo.items()}
            return searchruns.judge_pools(items, pooled, read_views, open_judge, seed=args.seed).grades

        space_id = None if space is None else int(space[0])
        report = procedure(candidates, grade, seed=args.seed, day=args.day, space_id=space_id,
                           calibration=calibration, queries=len(queries))  # fmt: skip
        args.report.write_text(report_json(report), encoding="utf-8")
        args.report.with_suffix(".md").write_text(report_markdown(report), encoding="utf-8")
        print(f"theta: calibrated {report.calibrated_theta}, θ {report.theta}; {len(report.checks)} check(s)")
        if args.write and report.theta is not None:
            digest = hashlib.sha256(args.report.read_bytes()).hexdigest()
            print(f"theta: written for space {write_theta(conn, report.theta, digest, args.actor)}")
    return 0 if report.theta is not None else 1
