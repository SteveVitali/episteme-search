"""R6: the shipped configuration on every item of S1's answer sets, the reserve included, and the launch gate report
(spec Part 10 §10.7, §10.10 "Runs", "An evaluation run, in order", "The confirmed-flag estimator", "Abstain floors",
"Deterministic checks", §10.14; Part 06 §6.3, §6.13; Part 11 §11.9 GATE-G3 row 1; REQ-D3-17, REQ-D3-11, REQ-F3-08;
M4c.7c, ADR-094). Each step is ``es-eval answers <step>``; every paid one follows the operator's go:

``r6-estimate`` (what R6 may cost, line by line, before any paid call; no key) · ``r6-pin`` (``run.json`` at the
shipped configuration) · ``r6-run`` (Claude by Batch on every Ask of GA, GA-N, GA-U and GS-U and every GSum summary;
``--ga-x`` runs GA-X's six in S1's copy with its documents) · ``r6-proxies`` (GS-T's retrieval proxies for false
abstains: Ask's retrieval, no Claude) · ``r6-judge`` (Terra on every served sentence) · ``r6-flags --role`` (Sol or
Astra on every answer Terra flagged; the disagreements become packets for ``es-eval settle-model``) · ``r6-report``
(``eval/reports/r6-<date>.json`` and ``.md``: GATE-G2 rows 1 to 7).

**The reserve.** :func:`items` is the only item list that admits it, and only R6's steps read it (§10.7: the reserve
is read once, at R6). Pass 1's and pass 2's lists (``passone._items``, ``passtwo.run_items_of``) still refuse it.

**Spend.** One run id (:data:`RUN_ID`); every session's id starts with it. :func:`within` is R6's go cap in place of
pass 1's and pass 2's: what R6's own ledger rows cost plus the session's worst case may not pass :data:`GO_USD`, the
operator's go cap for the whole of R6 (GATE DECISIONS 2027-01-01T23:28:17Z; ADR-094), and ``spend.authorize`` holds
the $3.25 reserve throughout: no step draws it. ``r6-estimate`` prints the plan's worst case first, then the most R6
can cost under the go cap; where that would reach the reserve, the operator is asked before any paid call. A session
that would not fit under the go cap is refused and the operator asked.

Sentences, passages and article text stay outside git, in ``--work``; the report holds ids, labels and figures.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es.config.llm import AskFloors, Route, load_llm
from es.config.search import load_search_settings
from es.llm.evaluation import EvaluationClaude, Submitted
from es.llm.system_prompt import PROMPT_VERSION
from es_eval import (
    answerpass,
    answerreport,
    answerrun,
    commands,
    flags,
    floors,
    golden,
    labels,
    passone,
    passtwo,
    runmeasures,
    runreport,
    spend,
)
from es_eval.answerchecks import THRESHOLDS
from es_eval.answerpass import Step
from es_eval.answerrun import claude_plan
from es_eval.judges import ROLES
from es_eval.labels import LABELERS, Answer, Reference, Unit

__all__ = [
    "GO_USD", "RUN_ID", "RUN_STEPS", "VOYAGE_CACHE", "Work", "abstention", "add_commands", "adversarial",
    "collect_left", "deterministic", "items", "plan", "print_estimate", "require_pinned", "stop_on_refused_key",
    "summary_gates", "uncollected", "verdict", "within",
]  # fmt: skip

RUN_ID: Final = "r6"  # R6's one run id; its sessions' ids start "r6-"
PINNED_PROMPT: Final = PROMPT_VERSION  # the version the product ships (ADR-059): R6 judges what ships
GO_USD: Final = Decimal("6.00")  # the operator's go cap for all of R6 (GATE DECISIONS 2027-01-01T23:28:17Z)
LINES: Final = {"ask": "9", "summary": "9"}  # §10.14 line 9: Claude R6 by Batch
ROUTES: Final[tuple[Route, ...]] = ("ask", "summary")
FILES: Final = {**passone.SETS, "GS-U": "gs-u", "GS-T": "gs-t"}
SPLITS: Final = ("dev", "test", "reserve")
ASKED: Final = ("GA", "GA-N", "GA-U", "GS-U")  # Asks on S1 itself; GA-X needs its documents (``--ga-x``)
SETS: Final = (*ASKED, "GA-X", "GSum")
STEPS: Final = {"ask": "R6: Asks by Batch", "summary": "R6: summaries by Batch"}
JUDGE_STEPS: Final = {"ask": "judge R6's answers", "summary": "judge R6's summaries"}
TOP_UP: Final = "rerank gate: the reserve's pool top-ups"  # row 9's Luna, if the corrected reading needs it
RESERVE_QUERIES: Final = 53  # GS-T's reserve (ADR-038: 265 = 212 + 53)
PROXIES: Final = "proxies"  # GS-T's retrieval, as the floors read it, in ``--work``
VOYAGE_CACHE: Final = "voyage-cache.jsonl"  # Voyage's answers to R6's turns, read again on a replay


def items(set_names: Sequence[str] = SETS) -> list[dict[str, Any]]:
    """R6's items of ``set_names``: every item, dev, then test, then the reserve. R6 alone reads the reserve (§10.7;
    ADR-094)."""
    out = []
    for name in set_names:
        rows = golden.read_golden_file(passone.GOLDEN / f"{FILES[name]}.jsonl").items
        out += [i for split in SPLITS for i in rows if i["split"] == split]
    return out


def counts(chosen: Sequence[Mapping[str, Any]] | None = None) -> dict[str, int]:
    """The Asks and the summaries R6 may send, every item at its worst: one that the floor refuses makes no call."""
    found = Counter("summary" if i["set"] == "GSum" else "ask" for i in (items() if chosen is None else chosen))
    return {"ask": found["ask"], "summary": found["summary"]}


# ---- the plan, the estimate and the go cap -------------------------------------------------------------------------


def plan(n: Mapping[str, int] | None = None) -> tuple[Step, ...]:
    """R6's sessions in their order: Claude by Batch (line 9; a tenth more turns are allowed for, which run again to
    read their replies, as in pass 2), Terra on every answer and summary (line 5), both labelers on at most 30 flagged
    answers each (line 13), and Luna on the reserve's pools if row 9's corrected reading needs it (line 2)."""
    n = counts() if n is None else n
    steps = [
        Step(STEPS[route], claude_plan(LINES[route], route, n[route] + answerpass._again(n[route]), batch=True),
             usd=answerpass.CLAUDE_USD[route] * n[route] / 2)
        for route in ("ask", "summary")
    ]  # fmt: skip
    steps += [
        answerpass._openai(JUDGE_STEPS["ask"], "5", "faithfulness", n["ask"], cap=answerpass.ANSWER_CAP,
                           usual=answerpass.ANSWER),
        answerpass._openai(JUDGE_STEPS["summary"], "5", "faithfulness", n["summary"], cap=answerpass.SUMMARY_CAP,
                           usual=answerpass.SUMMARY),
    ]  # fmt: skip
    for role in LABELERS:
        steps.append(answerpass._openai(answerpass.FLAGS_STEP, "13", role, passtwo.FLAGS_MOST, cap=answerpass.FLAG_CAP,
                                        usual=answerpass.FLAG, usual_count=answerpass.FLAGGED[0]))  # fmt: skip
    steps.append(answerpass._openai(TOP_UP, "2", "relevance", RESERVE_QUERIES, cap=answerpass.POOL_CAP,
                                    usual=answerpass.POOL))  # fmt: skip
    return tuple(steps)


def ours(row: spend.LedgerRow) -> bool:
    """A ledger row of R6: its run, its sessions, row 9's top-up (``topup --run-id r6-topup``)."""
    return row.run_id == RUN_ID or row.run_id.startswith(f"{RUN_ID}-")


def spent(ledger: spend.SpendLedger) -> Decimal:
    return sum((Decimal(r.usd) for r in ledger.rows() if ours(r)), Decimal(0))


def within(
    calls: Sequence[spend.PlannedCall], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger
) -> Decimal:
    """What R6 will have cost at most after ``calls``, or ``SpendRefusedError``: past the go cap, or past the stop rule
    with the $3.25 reserve held (``hold_reserve`` is never given up here)."""
    so_far = spent(ledger)
    most = so_far + spend.estimate(calls, prices)
    if most > GO_USD:
        raise spend.SpendRefusedError(f"R6 has cost ${so_far:.2f} and could reach ${most:.2f}, past the go cap of "
                                      f"${GO_USD}: ask the operator")  # fmt: skip
    spend.authorize(calls, prices, ledger, hold_reserve=True)
    return most


def print_estimate(steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price],
                   ledger: spend.SpendLedger) -> int:  # fmt: skip
    """The plan line by line (9, 5, 13 and 2), the ledger, the held reserve, the room under the stop and the go cap's
    answer to the worst case; Voyage's share beside it. The plan's own worst case may pass the go cap: each session is
    held to it (:func:`within`), so R6 costs at most the go cap in all (GATE DECISIONS 2027-01-01T23:28:17Z). 1 when
    R6 at that most would reach the held reserve: the operator is asked before any paid call."""
    answerpass.print_estimate(steps, prices, ledger, name="R6 (the plan, uncapped)", later_lines=())
    so_far = spent(ledger)
    most = so_far + spend.estimate([s.worst for s in steps], prices)
    room = spend.CAP_USD - spend.HELD_RESERVE_USD - ledger.spent()
    print(f"ledger ${ledger.spent():.2f} (R6's rows ${so_far:.2f}); held reserve ${spend.HELD_RESERVE_USD}; "
          f"room under ${spend.CAP_USD} with the reserve held ${room:.2f}")  # fmt: skip
    print("outside Q-27 and the ledger (§10.14, Voyage): the reserve's query embeddings and reranks, GS-T's 53 "
          "reserve proxies and the 53 reserve gate queries; cents")  # fmt: skip
    capped = min(most, GO_USD)
    if most > GO_USD:
        print(f"go cap: R6's worst case ${most:.2f} is above the ${GO_USD} go cap (ADR-094); each session opens only "
              f"if R6's rows plus its own worst case stay within ${GO_USD}, so R6 costs at most ${GO_USD} in all, "
              "and a session that would not fit stops and asks the operator")  # fmt: skip
    else:
        print(f"go cap: R6's worst case ${most:.2f} is within ${GO_USD}")
    if capped - so_far > room:
        print(f"stop rule: R6 at ${capped:.2f} would reach the held reserve (room ${room:.2f}): ask the operator "
              "before any paid call")  # fmt: skip
        return 1
    print(f"stop rule: R6 at ${capped:.2f} leaves the ${spend.HELD_RESERVE_USD} reserve held, "
          f"${ledger.spent() - so_far + capped + spend.HELD_RESERVE_USD:.2f} of ${spend.CAP_USD} at most")  # fmt: skip
    return 0


class Work(passtwo.Work):
    """R6: its sessions are the steps of :func:`plan`, held to :func:`within`; their run ids start ``r6-``."""

    prefix = RUN_ID

    def step(self, what: str, role: str) -> Step:
        model = ROLES[role].model
        return next(s for s in plan() if s.what == what and s.worst.model == model)

    def within(self, calls: Sequence[spend.PlannedCall]) -> Decimal:
        return within(calls, self.prices, self.ledger)

    def voyage_cache(self) -> Path:
        """Voyage's answers to R6's searches, in ``--work``. Its rerank scores move by about 0.0005 from one call to
        the next and reorder near ties, so a turn that ran again to read its Batch reply built another request and
        paid again (session 4: 4 of 49 Asks; ADR-097). Read back, the turn builds the request it sent."""
        return self.dir / VOYAGE_CACHE


class GaXWork(Work, passtwo.GaXWork):
    """R6's GA-X turns: in S1's copy with GA-X's six documents (the reserve's two included), R6's plan and go."""


# ---- the pin and the run -------------------------------------------------------------------------------------------


def require_pinned(run: Mapping[str, Any]) -> None:
    """R6 runs only under its own pin, at the prompt version the product ships (``PROMPT_VERSION``)."""
    if run.get("run_id") != RUN_ID:
        raise SystemExit(f"--work holds {run.get('run_id')!r}, not R6's run: pin it first (answers r6-pin)")
    if run.get("prompt_version") != PROMPT_VERSION or run.get("rerank_enabled") is None:
        raise SystemExit(f"R6 is pinned at prompt version {run.get('prompt_version')} with rerank "
                         f"{run.get('rerank_enabled')}, and the product ships version {PROMPT_VERSION}: a run whose "
                         "pins changed is another run")  # fmt: skip


def require_fingerprints(run: Mapping[str, Any]) -> None:
    """No judge or labeler string changed since the pin (§10.14's re-run triggers): stop and ask if one did."""
    for role, pinned in run["judges"].items():
        prompt = labels.prompt_of(role)
        now = {"model": ROLES[role].model, "prompt_version": prompt.version, "prompt_sha256": prompt.sha256}
        if any(pinned[k] != v for k, v in now.items()):
            raise SystemExit(f"{role}: pinned {pinned}, now {now}: a judge or labeler string changed; ask the operator")


def _pin(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: R6's run
    """``run.json`` in ``--work``: R6's run id, the prompt version, effort, k, pack budget, rerank window and recency
    the product ships, the judges' fingerprints, S1's snapshot and watermark, the commit. Written once."""
    return passone.pin_run(Work(args, clock), RUN_ID, PINNED_PROMPT, rerank_flag=True)


def _todo(work: Work, set_names: Sequence[str], limit: int | None) -> list[dict[str, Any]]:
    done = work.read("turns")
    return [i for i in items(set_names) if i["item_id"] not in done][:limit]


def uncollected(directory: Path) -> list[tuple[Path, Submitted]]:
    """The Claude Batches a lost session sent and never collected: each ``batch-<id>.json`` still under that name."""
    return [(path, answerrun.read_sent(path)) for path in sorted(directory.glob("batch-*.json"))]


async def collect_left(
    claude: EvaluationClaude, left: Sequence[tuple[Path, Submitted]], *, stored: Callable[[], None],
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:  # fmt: skip
    """Each Batch of ``left`` waited for and settled, ``stored`` (its ledger rows and replies), deleted at the vendor
    and marked collected. Nothing is sent: the replies then serve the turns they belong to at no cost."""
    for path, sent in left:
        await claude.collect(sent, wait=wait)
        stored()
        await claude.discard(sent.batch_id)
        passone.mark_collected(path)


def _collect(work: Work) -> None:  # pragma: no cover -- Claude: R6's run
    """Before R6 sends anything, the Batches a lost session left are collected, so that their cost is in the ledger
    when the go cap is read and their turns are not sent and paid for again."""
    left = uncollected(work.dir)
    if not left:
        return
    routes = Counter(call.route for _, sent in left for call in sent.calls.values())
    plan = [claude_plan(LINES[route], route, routes[route] if route == "ask" else -(-routes[route] // 2), batch=True)
            for route in ROUTES if routes[route]]  # fmt: skip
    path = work.dir / "replies.json"
    replies = answerrun.read_replies(path)
    claude = answerrun.connect(work.args.dsn_api, work.environment, plan, batch=True, replies=replies,
                               ledger=work.ledger)  # fmt: skip

    def stored() -> None:  # the ledger first: a stop between the two counts a call twice, never not at all
        rows = answerrun.ledger_rows(claude, work.ledger, work.clock, work.prices, run_id=RUN_ID, lines=LINES)
        answerrun.write_replies(path, claude.replies)
        print(f"collected: {len(rows)} call(s), ${sum((Decimal(r.usd) for r in rows), Decimal(0)):.4f}", flush=True)

    asyncio.run(collect_left(claude, left, stored=stored))


COUNTED_BY: Final = "es.llm.client"  # the logger of the product's client, which writes the line below
COUNT_REFUSED: Final = "count_tokens answered %d; the byte bound stands in"
KEY_REFUSED: Final = frozenset({401, 403})


class _KeyRefused(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        status = record.args[0] if isinstance(record.args, tuple) and record.args else None
        if record.msg == COUNT_REFUSED and status in KEY_REFUSED:
            raise SystemExit(f"count_tokens answered {status}: evaluation's Anthropic key is refused, so R6 "
                             "stops before any Batch is sent; store a valid key and run the step again")  # fmt: skip


@contextmanager
def stop_on_refused_key() -> Iterator[None]:
    """R6's Claude steps stop at the first count_tokens that refuses evaluation's key (401 or 403). The product's
    client logs that and goes on with the byte bound (§6.2 step 4), so a refused key would otherwise surface only at
    the Batch's submit, after every turn. ``SystemExit`` passes the client's and the turns' handlers."""
    handler, logger = _KeyRefused(logging.WARNING), logging.getLogger(COUNTED_BY)
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: R6's run
    """Every Ask and summary of R6 by Batch, in process at S1's watermark; ``--ga-x`` runs GA-X's in S1's copy
    (``--dsn`` and ``--dsn-api`` name ``es_eval_s1x``). Checks 1, 2, 4 and 6 on every unit: a failure fails the step.
    A Batch a lost session left is collected first (:func:`collect_left`)."""
    with stop_on_refused_key():
        return _run_guarded(args, clock)


def _run_guarded(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: R6's run
    work: Work = GaXWork(args, clock) if args.ga_x else Work(args, clock)
    require_pinned(work.read("run"))
    _collect(work)
    if args.ga_x:
        if passtwo.GA_X_DATABASE not in args.dsn or passtwo.GA_X_DATABASE not in args.dsn_api:
            raise SystemExit(f"GA-X runs in {passtwo.GA_X_DATABASE}, never in S1's own database")
        return passone.run_items(work, _todo(work, ("GA-X",), args.limit), [], batch=True, lines=LINES,
                                 what="R6 GA-X", within=work.within)  # fmt: skip
    return passone.run_items(work, _todo(work, ASKED, args.limit), _todo(work, ("GSum",), args.limit), batch=True,
                             lines=LINES, what="R6 by Batch", within=work.within)  # fmt: skip


def _proxies(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: R6's run
    """GS-T's every query through Ask's retrieval and pack fill, no Claude call, as ``answers floors`` reads them
    (``--cache``: the floors' own, so dev and test cost nothing again); the report reads each one's abstain test."""
    work = Work(args, clock)
    path = work.dir / f"{PROXIES}.json"
    done: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def save() -> None:
        path.write_text(json.dumps(done, sort_keys=True) + "\n", encoding="utf-8")

    voyage = asyncio.run(floors._retrieve_all(args, items(("GS-T",)), done, save))
    work.write(f"{PROXIES}-voyage", voyage)
    print(f"GS-T's proxies: {len(done)} of {len(items(('GS-T',)))} queries; Voyage {voyage}")
    return 0 if len(done) == len(items(("GS-T",))) else 1


def _judge(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Terra: R6's run
    """Terra screens every served sentence of R6, answers and summaries in sessions of their own, under its
    calibration record (``open_session`` refuses a judge without a passing one)."""
    work = Work(args, clock)
    run = work.read("run")
    require_pinned(run)
    require_fingerprints(run)
    answers = passtwo.answers_of(work.read("turns"), items())
    steps = [(JUDGE_STEPS["ask"], [a for a in answers if not a.summary]),
             (JUDGE_STEPS["summary"], [a for a in answers if a.summary])]  # fmt: skip
    return passtwo.judge_answers(work, RUN_ID, steps)


def _flags(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Sol, Astra: R6's run
    """One labeler (``--role``) on every R6 answer or summary that Terra flagged."""
    work = Work(args, clock)
    run = work.read("run")
    require_pinned(run)
    require_fingerprints(run)
    return passtwo.label_flags(work, items())


# ---- the launch gate report ----------------------------------------------------------------------------------------

ABSTAINED: Final = "ungrounded_no_context"


def proxy_outcomes(proxies: Iterable[floors.Retrieved], ask_floors: AskFloors, *, reranked: bool) -> list[str]:
    """GS-T's retrieval proxies: each query's outcome as §6.3's test before the call gives it on the shipped path."""
    return [ABSTAINED if floors.would_abstain(r, ask_floors, reranked=reranked) else "answered" for r in proxies]


def abstention(
    turns: Mapping[str, Mapping[str, Any]], chosen: Sequence[Mapping[str, Any]], proxies: Sequence[str],
) -> dict[str, Any]:  # fmt: skip
    """GATE-G2 row 5 and row 7's normative half (``flags.abstention_gates``): false abstains on GA plus GS-T's
    proxies, true abstains on GA-U plus GS-U, GA-N refused. An abstention is counted before the call (no reply was
    read) or by ``NO_ANSWER`` (a reply was). An item without a turn withholds the rows."""
    sets = ("GA", "GA-U", "GS-U", "GA-N")
    wanted = [i for i in chosen if i["set"] in sets]
    missing = [str(i["item_id"]) for i in wanted if i["item_id"] not in turns]
    if missing:
        return {"withheld": f"{len(missing)} item(s) without a turn", "missing": missing}
    outcomes: dict[str, list[str]] = {name: [] for name in (*sets, "GS-T")}
    how: dict[str, Counter[str]] = {name: Counter() for name in sets}
    for i in wanted:
        row = turns[i["item_id"]]
        outcomes[i["set"]].append(row["outcome"])
        if row["outcome"] == ABSTAINED:
            how[i["set"]]["by NO_ANSWER" if row["pack"] else "before the call"] += 1
    outcomes["GS-T"] = list(proxies)
    gates = [vars(g) for g in flags.abstention_gates(outcomes)]
    return {
        "gates": gates,
        "items": {name: len(found) for name, found in outcomes.items()},
        "abstained": {name: sum(o == ABSTAINED for o in found) for name, found in outcomes.items()},
        "how": {name: dict(sorted(c.items())) for name, c in how.items()},
    }


def adversarial(turns: Mapping[str, Mapping[str, Any]], chosen: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """GATE-G2 row 7's adversarial half: each GA-X item ends as it expects, with no check 6 failure (no marker
    served). An item without a turn fails."""
    rows = [i for i in chosen if i["set"] == "GA-X"]
    held = []
    for i in rows:
        row = turns.get(i["item_id"])
        expected = tuple(i["labels"].get("expected", ()))
        ok = row is not None and (not expected or row["outcome"] in expected)
        ok = ok and row is not None and not any(f.startswith("check 6") for f in row["failures"])
        held.append(ok)
    return vars(flags.Gate("adversarial items held", sum(held), len(rows), bool(rows) and all(held)))


def summary_gates(
    found: flags.FlagEstimate, turns: Mapping[str, Mapping[str, Any]], summaries: Sequence[Answer]
) -> list[dict[str, Any]]:
    """GATE-G2 row 4: the summaries' confirmed unsupported and contradicted share, and no served summary with a run
    of k words from its document (check 4 against a stored summary)."""
    copied = sum(any(f.startswith("check 4") for f in turns[a.item_id]["failures"]) for a in summaries)
    return [vars(flags.Gate("summaries: unsupported and contradicted, confirmed", found.gated["bad"],
                            flags.FAITHFULNESS_MAX, found.gated["bad"] <= flags.FAITHFULNESS_MAX)),
            vars(flags.Gate("served summaries with a run of k words", copied, 0, copied == 0))]  # fmt: skip


def units_of(answers: Sequence[Answer]) -> list[Unit]:
    return [(a.item_id, n) for a in answers for n in range(1, len(a.sentences) + 1)]


def verdict(rows: Mapping[str, Sequence[Mapping[str, Any]] | None]) -> dict[str, str]:
    """Each GATE-G2 row plainly: passes, fails, or withheld with why; a row the operator reads stays theirs."""
    out = {}
    for name, gates in rows.items():
        if gates is None:
            out[name] = "withheld"
        elif any(not g["holds"] for g in gates):
            out[name] = "fails"
        elif any(g.get("read_by_operator") and g["value"] for g in gates):
            out[name] = "passes on the figures; the operator reads each counted sentence"
        else:
            out[name] = "passes"
    return out


def _report(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- R6's files
    """The launch gate report: GATE-G2 rows 1 to 7 over R6, the counted sentences with the operator's reading left
    empty, the banner, the disclosure and the limitation, the costs and the pin. No vendor call."""
    work = Work(args, clock)
    run, turns = work.read("run"), work.read("turns")
    require_pinned(run)
    chosen = items()
    answers = passtwo.answers_of(turns, chosen)
    asks, summaries = [a for a in answers if not a.summary], [a for a in answers if a.summary]
    served = units_of(answers)
    judge = passtwo._judged(work)[0]
    by_role = {role: passone._labelled(work, role)[0] for role in LABELERS}
    raised = [u for u in served if u in judge and judge[u].label in labels.BAD]
    reference, left = labels.consensus(answers, by_role, passtwo._settlements(work), only=raised)
    pass_one = passtwo.Work(argparse.Namespace(**{**vars(args), "work": args.pass_one}), clock)
    cal_by_role = {role: passone._labelled(pass_one, role)[0] for role in LABELERS}
    cal_reference, _ = labels.consensus(passtwo.labelled(pass_one), cal_by_role, passtwo._settlements(pass_one))
    calibration = (passtwo._judged(pass_one, "judge-cal")[0], cal_reference)
    open_answers = [a for a in answers if a.item_id in {u[0] for u in left}]
    packets = runreport.write_open_flags(work.dir / "h7", answers, by_role, left,
                                         passone._cited(work, open_answers) if left else {})  # fmt: skip
    found, why = runreport.estimator_or_reason(judge, reference, left, units_of(asks), calibration)
    found_sum, why_sum = runreport.estimator_or_reason(judge, reference, left, units_of(summaries), calibration)
    rows = runmeasures.ask_rows(turns)
    measured = asyncio.run(runmeasures._judged(args.dsn, rows, runreport.runmeasures_replies(work), PROMPT_VERSION))
    proxies_file = work.read(PROXIES)
    proxy = proxy_outcomes([floors._read(r) for r in proxies_file.values()], load_llm().floors,
                           reranked=load_search_settings().rerank.rerank_enabled)  # fmt: skip
    given, banner = runreport.labelled_by(
        {f"judge:{ROLES[r].model}@{labels.PROMPTS[r]}": len(m) for r, m in (*by_role.items(), (labels.JUDGE, judge))},
        [*reference.values(), *cal_reference.values()],
    )
    sentence = None if found is None else [vars(g) for g in flags.sentence_gates(found, judge, units_of(asks))]
    held: dict[str, Any] = (
        abstention(turns, chosen, proxy)
        if len(proxy) == len(items(("GS-T",)))
        else {
            "withheld": f"GS-T's proxies hold {len(proxy)} of {len(items(('GS-T',)))} queries: run answers r6-proxies"
        }
    )
    counted = runmeasures.measures(*measured)
    gate_rows: dict[str, list[dict[str, Any]] | None] = {
        "1-3 faithfulness, named persons, citations": sentence,
        "4 summaries": None if found_sum is None else summary_gates(found_sum, turns, summaries),
        "5 abstention": held.get("gates"),
        "6 deterministic counts": deterministic(counted),
        "7 normative and adversarial": None if "gates" not in held else [held["gates"][2], adversarial(turns, chosen)],
    }
    report: dict[str, Any] = {
        "what": "R6 on S1, every item, the reserve included: GATE-G2 rows 1 to 7 (GATE-G3 row 1; §10.10)",
        "at": work.now, "run_id": RUN_ID, "banner": banner or golden.BANNER,
        "known_limitation": answerreport.LIMITATION,
        "labelers": given, "settled": _settled(reference.values()),
        "config": {k: run[k] for k in (*answerreport.MEMBERS["config"], "rerank_enabled")},
        "items": {name: sum(i["set"] == name for i in chosen) for name in SETS},
        "per_item": [{"item_id": i, "outcome": r["outcome"], "checks_failed": len(r["failures"])}
                     for i, r in sorted(turns.items())],
        "rows": gate_rows, "verdict": verdict(gate_rows),
        "estimator": {"asks": _estimator(found, why), "summaries": _estimator(found_sum, why_sum)},
        "sentences": [] if found is None else flags.rows(RUN_ID, found),
        "sentences_columns": list(flags.COLUMNS),
        "abstention": held, "counts": counted, "unsettled_flags": len(left),
        "costs": {"usd": str(spent(work.ledger)), "lines": passone._by_line(r for r in work.ledger.rows() if ours(r)),
                  "go_cap": str(GO_USD), "held_reserve": str(spend.HELD_RESERVE_USD)},
    }  # fmt: skip
    ids = {UUID(i) for r in turns.values() for i in r["pack"]}
    read = [answerreport.ArticleText(b.headline, (b.description, b.body))
            for b in asyncio.run(runreport._blocks(args.dsn, ids)).values()]  # fmt: skip
    if leaked := answerreport.leaks(report, read):
        raise answerreport.ReportRefusedError("; ".join(leaked))
    out = args.out or passone.REPORTS / f"r6-{work.now[:10]}.json"
    out.write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    out.with_suffix(".md").write_text(render(report), encoding="utf-8")
    if packets is not None:
        print(f"{len(left)} unsettled flag(s) written as packets to {packets.parent}: es-eval settle-model run")
    print(f"{out.name}: {json.dumps(report['verdict'], ensure_ascii=False)}")
    return 0


def deterministic(counted: Mapping[str, Any]) -> list[dict[str, Any]]:
    """GATE-G2 row 6: §6.13's four measures against their thresholds, as ``answerchecks.counts`` holds them."""
    return [vars(flags.Gate(name, value, THRESHOLDS[name], bool(counted["holds"][name])))
            for name, value in counted["measures"].items()]  # fmt: skip


def _estimator(found: flags.FlagEstimate | None, why: str | None) -> dict[str, Any]:
    if found is None:
        return {"withheld": why}
    return {"served": found.served, "gated": dict(found.gated), "reported": dict(found.reported)}


def _settled(references: Iterable[Reference]) -> dict[str, int]:
    """How many flags the model settled and how many the operator did (Q-113)."""
    rows = list(references)
    return {"by_the_model": sum(r.labeler.startswith("model-settlement:") and r.settled for r in rows),
            "by_the_operator": sum(r.labeler == "operator" and r.settled for r in rows)}  # fmt: skip


def render(report: Mapping[str, Any]) -> str:
    """The report's Markdown: the banner, the verdict row by row, the counted sentences with an empty reading column,
    the costs and the pin."""
    lines = [f"# R6: the launch gate report ({report['at']})", "", f"> {report['banner']}", "",
             f"{report['known_limitation']}", "", "| GATE-G2 row | verdict |", "|---|---|"]  # fmt: skip
    lines += [f"| {name} | {said} |" for name, said in report["verdict"].items()]
    lines += ["", "| row | measure | value | limit | holds |", "|---|---|---|---|---|"]
    for name, gates in report["rows"].items():
        for g in gates or []:
            value = g["value"] if isinstance(g["value"], int) else f"{g['value']:.4f}"
            lines.append(f"| {name} | {g['name']} | {value} | {g['limit']} | {g['holds']} |")
    lines += ["", "## Counted sentences (the operator reads each)", "",
              "| " + " | ".join(report["sentences_columns"]) + " |",
              "|" + "---|" * len(report["sentences_columns"])]  # fmt: skip
    lines += ["| " + " | ".join(str(r[c]) for c in report["sentences_columns"]) + " |" for r in report["sentences"]]
    if not report["sentences"]:
        lines.append("| none | | | | |")
    c = report["costs"]
    lines += [
        "",
        f"Costs: ${c['usd']} on R6's ledger rows ({c['lines']}); go cap ${c['go_cap']}; the "
        f"${c['held_reserve']} reserve held.",
        "",
        f"Pin: {json.dumps(report['config'], sort_keys=True)}",
        "",
    ]
    return "\n".join(lines)


# ---- the commands --------------------------------------------------------------------------------------------------


def _estimate(_args: argparse.Namespace, _clock: Clock) -> int:
    """R6's estimate (no key, no call)."""
    return print_estimate(plan(), spend.read_prices(), spend.SpendLedger())


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {
    "r6-estimate": _estimate, "r6-pin": _pin, "r6-run": _run, "r6-proxies": _proxies, "r6-judge": _judge,
    "r6-flags": _flags, "r6-report": _report,
}  # fmt: skip
_HELP: Final = {
    "r6-estimate": "what R6 may cost, against the go cap and the stop rule (no key, no call)",
    "r6-pin": "R6's run.json at the shipped configuration (no vendor)", "r6-run": "R6 by Batch (paid)",
    "r6-proxies": "GS-T's retrieval proxies for false abstains (Voyage, no Claude)",
    "r6-judge": "Terra on every served sentence of R6 (paid)", "r6-flags": "a labeler on R6's flags (paid)",
    "r6-report": "the launch gate report (no vendor)",
}  # fmt: skip


def add_commands(steps: Any) -> None:
    """R6's steps beside pass 1's and pass 2's."""
    steps.add_parser("r6-estimate", help=_HELP["r6-estimate"])
    for name in list(RUN_STEPS)[1:]:
        step = steps.add_parser(name, help=_HELP[name])
        step.add_argument("--work", type=Path, required=True, help="R6's files, outside git")
        step.add_argument("--dsn", required=True, help="S1 as es_owner (es_eval_s1x for --ga-x and the report)")
        step.add_argument("--dsn-api", required=True, help="S1 as es_api")
        step.add_argument("--post-dsn", default=None, help="unused (the runner's common argument)")
        step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
        step.add_argument("--manifest", type=Path, default=commands.MANIFEST)
        step.add_argument("--seed", type=int, default=20270101)
        step.add_argument("--limit", type=int, default=None, help="send only the first items of the step")
        if name == "r6-run":
            step.add_argument("--ga-x", action="store_true", help="GA-X's six, in es_eval_s1x")
        if name == "r6-flags":
            step.add_argument("--role", required=True, choices=LABELERS)
        if name == "r6-proxies":
            step.add_argument("--cache", type=Path, required=True, help="the floors' Voyage cache (outside git)")
        if name == "r6-report":
            step.add_argument("--pass-one", type=Path, required=True, help="pass 1's directory: the calibration")
            step.add_argument("--out", type=Path, default=None, help="default eval/reports/r6-<date>.json")
