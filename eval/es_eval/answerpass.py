"""What M3.9's passes will ask the vendors for, and what that may cost (spec Part 10 §10.7, §10.10 "Reference labels",
"Runs", §10.14 "The rule"; REQ-D3-26; Q-27; M3.9, ADR-055, ADR-057).

``pass_one`` is the plan: one :class:`Step` for each session, at token caps that the session may not pass and at the
usage expected of it. ``es-eval answers estimate`` prints it against the ledger and the stop rule, for the operator's
go. It reads no key, builds no client and writes nothing. ``within`` then holds each paid step of ``es_eval.passone`` to
that go (:data:`GO_USD`).

§10.10's labels cover 24 answers and 15 summaries, and the pilot makes 10 of each. The others are R1's own dev items,
run by Batch in pass 1. R1 asks the same requests again in pass 2 and finds the stored replies (``es_eval.answerrun``),
so they are paid for once.

``pass_two`` is pass 2's plan (ADR-057): the rest of R1, R2 and R3 with prompt version 2, the judge's calibration and
its runs, both labelers on the judge's flags, and Luna's relevance top-ups. What R1 still needs is counted from the
frozen sets and the items pass 1 ran (its committed report). ``es-eval answers estimate --pass 2`` prints it; lines B
and C and Voyage's line are printed beside it, outside the plan.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from es.clock import Clock
from es.config.llm import Route
from es_eval import spend
from es_eval.answerrun import admit, claude_plan
from es_eval.drafting import drafts_needed
from es_eval.golden import SIZES, read_golden_file
from es_eval.judges import ROLES
from es_eval.spend import PlannedCall

__all__ = [
    "COMPETENCE",
    "FLAGS_STEP",
    "GO_TWO_USD",
    "GO_USD",
    "LABELLED",
    "PILOT",
    "RUN_STEPS",
    "Step",
    "add_commands",
    "expected_usd",
    "pass_one",
    "pass_two",
    "print_beside",
    "print_estimate",
    "projected",
    "within",
    "within_two",
]

PILOT: Final = 10  # Asks, and as many summaries (§10.10 "Runs")
LABELLED: Final[Mapping[str, int]] = {"ask": 24, "summary": 15}  # §10.10 "Set"
COMPETENCE: Final = 40
REVIEW_GROUP: Final = 10  # GA drafts in one review request, as in an Opus review packet (§10.8)
GA_U_DRAFTS: Final = SIZES["GA-U"] + 4  # both labelers must agree on an item, so some drafts fall
GO_USD: Final = Decimal("17.39")  # the operator's go for pass 1 (LEDGER GATE DECISIONS, 2026-12-16T01:27:02Z)
GO_TWO_USD: Final = Decimal("12.32")  # the operator's go for pass 2, at the printed worst case
GO_TWO_AT: Final = "2026-12-21T17:14:25Z"  # when it was given (LEDGER GATE DECISIONS): pass 2's rows are the later ones
# USD a product call is expected to cost, streamed: the middle of what was measured at effort low (Part 06, "Measured
# cost per call"). Batch is half.
CLAUDE_USD: Final[Mapping[str, Decimal]] = {"ask": Decimal("0.039"), "summary": Decimal("0.0135")}
# §10.14's lines that are paid after pass 1: pass 2's and R6's.
LATER: Final = ("4", "5", "7", "8", "9", "13")
# ... and after pass 2: R6's Claude line, and line 13 for the flags of R6 (what pass 2 takes of it is subtracted).
AFTER_PASS_TWO: Final = ("9", "13")

REPO: Final = Path(__file__).resolve().parents[2]
GOLDEN: Final = REPO / "eval" / "golden"
PILOT_REPORT: Final = REPO / "eval" / "reports" / "m3.9-pilot.json"
ASK_SETS: Final = ("ga", "ga-n", "ga-u", "ga-x")
R1_STREAMED: Final = 20  # §10.10 "Runs": R1 streams 20 Asks and records them for CI; the pilot streamed 10 of them
R23_ADVERSARIAL: Final = 4  # GA-X's non-reserve items (LEDGER GATE DECISIONS 2026-12-16T05:45:57Z: the reserve kept)
R23_RUNS: Final = 2
PERTURBATIONS: Final = 200  # §10.10 "The judge": about 200 for Terra
FLAGGED: Final = (20, 30)  # answers whose judge flags both labelers label at GATE-G2: expected, at most (ADR-057)
# Expected input and output tokens of one request, and the caps (at least twice the output): an answer, a summary, a
# perturbed sentence. Pass 1 measured the labelers' requests (ledger, line 11 and 12: 3,473 / 761 to 962 an answer,
# 1,815 / 387 to 521 a summary, 1,569 / 321 to 382 a perturbation); the judge, at effort low, is taken to use no more.
ANSWER: Final = (3_500, 900)
ANSWER_CAP: Final = (8_000, 2_000)
SUMMARY: Final = (1_800, 500)
SUMMARY_CAP: Final = (5_000, 1_500)
PERTURBED: Final = (1_600, 400)
# 5,000 since LEDGER GATE DECISIONS 2026-12-21T19:50:20Z: two of the 200 perturbations read 4,057 and 4,061 tokens
PERTURBED_CAP: Final = (5_000, 1_000)
FLAG: Final = ANSWER  # a labeler labels the whole answer a flag is in, as for line 11
FLAG_CAP: Final = (8_000, 3_000)
POOL: Final = (6_000, 400)  # one query and its documents for Luna (M1.9's ``rel-1`` rows: 5,779 to 8,966 / 314 to 506)
POOL_CAP: Final = (24_000, 1_000)
TOP_UP: Final = (60, 212)  # GS-T dev and test queries whose reranked top 10 needs Luna: expected, at most (ADR-057)
GS_M_SEEDS: Final = 30  # D-M2.1-1: the judged top 10 of each GS-M seed (§10.7 "GS-M similar")
CONDITIONAL: Final = ("B", "C")
FLAGS_STEP: Final = "label the judge's flags"  # the step both labelers' sessions on Terra's flags are held to


@dataclass(frozen=True)
class Step:
    what: str
    worst: PlannedCall
    tokens: tuple[int, int] | None = None  # expected input and output of one call
    usd: Decimal | None = None  # or the expected cost of the step, where tokens do not give it
    usual_count: int | None = None  # the calls expected, where fewer than ``worst.count`` are


def _openai(
    what: str, line: str, role: str, count: int, *, cap: tuple[int, int], usual: tuple[int, int],
    usual_count: int | None = None,
) -> Step:  # fmt: skip
    """A step of one role. The drafter answers one call at a time; everything else goes by Batch."""
    call = PlannedCall(line, ROLES[role].provider, ROLES[role].model, *cap, count, batch=role != "drafting")
    return Step(what, call, usual, usual_count=usual_count)


# Both passes' estimates were printed for the operator's go with prompt version 1's S (929); version 2 ships since
# (ADR-059), and the estimates stay as they were approved.
PRINTED_PROMPT_VERSION: Final = 1


def _claude(what: str, line: str, route: Route, count: int, *, batch: bool) -> Step:
    usd = CLAUDE_USD[route] * count / (2 if batch else 1)
    return Step(what, claude_plan(line, route, count, batch=batch, prompt_version=PRINTED_PROMPT_VERSION), usd=usd)


def _again(count: int) -> int:
    """Batch turns that are run again to read their replies and find another pack (M3.9 pass 1, finding 1): one in
    ten is allowed for."""
    return -(-count // 10)


def pass_one() -> tuple[Step, ...]:
    """Pass 1's sessions in their order. The labelers' expected tokens are those behind §10.14's lines 11, 12 and 15
    (18_F3 F5), and each output cap is at least twice that."""
    reviewed = drafts_needed("GA") + drafts_needed("GA-N")
    steps = [
        _openai("draft GA, GA-N and GA-U", "1", "drafting", reviewed + GA_U_DRAFTS,
                cap=(16_000, 4_000), usual=(3_000, 400)),
        _openai("review the GA and GA-N drafts", "14", "label-astra", -(-reviewed // REVIEW_GROUP),
                cap=(30_000, 8_000), usual=(19_000, 2_500)),
    ]  # fmt: skip
    for role in ("label-sol", "label-astra"):
        steps.append(_openai("confirm GA-U", "15", role, GA_U_DRAFTS, cap=(8_000, 3_000), usual=(5_500, 1_400)))
    steps += [
        _claude("pilot: Asks, streamed", "6", "ask", PILOT, batch=False),
        _claude("pilot: summaries, streamed", "6", "summary", PILOT, batch=False),
        _claude("R1's first Asks, to label", "7", "ask", LABELLED["ask"] - PILOT, batch=True),
        _claude("R1's first summaries, to label", "7", "summary", LABELLED["summary"] - PILOT, batch=True),
    ]
    for role in ("label-sol", "label-astra"):
        steps += [
            _openai("label the answers", "11", role, LABELLED["ask"], cap=(8_000, 6_000), usual=(5_500, 3_000)),
            _openai("label the summaries", "11", role, LABELLED["summary"], cap=(5_000, 3_000), usual=(1_500, 1_500)),
            _openai("competence check", "12", role, COMPETENCE, cap=(4_000, 2_500), usual=(1_500, 900)),
        ]
    return tuple(steps)


def non_reserve(name: str) -> int:
    """The items of a frozen set that R1 runs: every one outside the reserve (§10.7, §10.10 "Runs")."""
    return sum(item["split"] != "reserve" for item in read_golden_file(GOLDEN / f"{name}.jsonl").items)


def ran_in_pass_one(report: Path = PILOT_REPORT) -> dict[str, int]:
    """R1's Asks and summaries that pass 1 ran (the pilot's and R1's first), from its committed report."""
    items = [row["item_id"] for row in json.loads(report.read_text(encoding="utf-8"))["per_item"]]
    summaries = sum(item.startswith("gsum-") for item in items)
    return {"ask": len(items) - summaries, "summary": summaries}


def pass_two(ran: Mapping[str, int] | None = None) -> tuple[Step, ...]:
    """Pass 2's sessions in their order (ADR-057). The judge's expected tokens are the labelers' measured ones in
    pass 1, its output caps at least twice them; the labelers' are line 11's."""
    ran = ran_in_pass_one() if ran is None else ran
    asks = sum(non_reserve(name) for name in ASK_SETS) - ran["ask"]
    summaries = non_reserve("gsum") - ran["summary"]
    streamed = R1_STREAMED - PILOT
    r23 = R23_RUNS * (sum(i["split"] == "dev" for i in read_golden_file(GOLDEN / "ga.jsonl").items) + R23_ADVERSARIAL)
    steps = [
        _claude("R1: Asks, streamed", "7", "ask", streamed, batch=False),
        _claude("R1: the other Asks", "7", "ask", asks - streamed + _again(asks - streamed), batch=True),
        _claude("R1: the other summaries", "7", "summary", summaries + _again(summaries), batch=True),
        _claude("R2 and R3: Asks, prompt v2", "8", "ask", r23 + _again(r23), batch=True),
        _openai("calibrate the judge: answers", "4", "faithfulness", LABELLED["ask"], cap=ANSWER_CAP, usual=ANSWER),
        _openai("calibrate the judge: summaries", "4", "faithfulness", LABELLED["summary"], cap=SUMMARY_CAP,
                usual=SUMMARY),
        _openai("calibrate the judge: perturbed", "4", "faithfulness", PERTURBATIONS, cap=PERTURBED_CAP,
                usual=PERTURBED),
        _openai("judge R1's other answers", "5", "faithfulness", asks + ran["ask"] - LABELLED["ask"], cap=ANSWER_CAP,
                usual=ANSWER),
        _openai("judge R1's other summaries", "5", "faithfulness", summaries + ran["summary"] - LABELLED["summary"],
                cap=SUMMARY_CAP, usual=SUMMARY),
        _openai("judge R2 and R3", "5", "faithfulness", r23, cap=ANSWER_CAP, usual=ANSWER),
    ]  # fmt: skip
    for role in ("label-sol", "label-astra"):
        steps.append(_openai(FLAGS_STEP, "13", role, FLAGGED[1], cap=FLAG_CAP, usual=FLAG,
                             usual_count=FLAGGED[0]))  # fmt: skip
    steps += [
        _openai("GS-M: judge each seed's top 10", "2", "relevance", GS_M_SEEDS, cap=POOL_CAP, usual=POOL),
        _openai("rerank gate: pool top-ups", "2", "relevance", TOP_UP[1], cap=POOL_CAP, usual=POOL,
                usual_count=TOP_UP[0]),
    ]  # fmt: skip
    return tuple(steps)


def expected_usd(step: Step, prices: Mapping[tuple[str, str], spend.Price]) -> Decimal:
    if step.usd is not None:
        return step.usd
    if step.tokens is None:
        raise ValueError(f"{step.what}: no expected usage")
    tokens_in, tokens_out = step.tokens
    count = step.worst.count if step.usual_count is None else step.usual_count
    usual = replace(step.worst, max_input_tokens=tokens_in, max_output_tokens=tokens_out, count=count)
    return spend.estimate([usual], prices)


def projected(
    steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price], spent: Decimal,
    later_lines: Sequence[str] = LATER,
) -> Decimal:  # fmt: skip
    """What evaluation will have cost after R6 with the reserve untouched and held: the ledger, these steps as
    expected, and §10.14's later lines at their budget, less what these steps take from them."""
    ahead = sum((expected_usd(s, prices) for s in steps if s.worst.line in later_lines), Decimal(0))
    later = sum((line.usd for line in spend.LINES if line.id in later_lines), Decimal(0))
    return spent + sum((expected_usd(s, prices) for s in steps), Decimal(0)) + later - ahead + spend.HELD_RESERVE_USD


def print_estimate(
    steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger, *,
    name: str = "pass 1", later_lines: Sequence[str] = LATER,
) -> int:  # fmt: skip
    """The plan step by step and line by line, then the stop rule's answer to its worst case. 1 when it is refused."""
    lines: defaultdict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    print(f"{'line':>4}  {'step':<31} {'model':<16} {'calls':>5}  {'mode':<6} {'expected':>8} {'at most':>8}")
    for step in steps:
        call, usual, most = step.worst, expected_usd(step, prices), spend.estimate([step.worst], prices)
        lines[call.line][0] += usual
        lines[call.line][1] += most
        mode = "batch" if call.batch else "direct"
        print(f"{call.line:>4}  {step.what:<31} {call.model:<16} {call.count:>5}  {mode:<6} {usual:>8.2f} {most:>8.2f}")
    budget = {line.id: line.usd for line in spend.LINES}
    shares = [f"{n} {lines[n][0]:.2f} / {lines[n][1]:.2f} / {budget[n]:.2f}" for n in sorted(lines, key=int)]
    print(f"by line of §10.14 (expected / at most / the line's budget): {'; '.join(shares)}")
    usual = sum((a for a, _ in lines.values()), Decimal(0))
    spent = ledger.spent()
    most = spend.estimate([s.worst for s in steps], prices)
    print(f"{name}: expected ${usual:.2f}, at most ${most:.2f}; spent so far ${spent:.2f}")
    print(f"projected after R6, the ${spend.HELD_RESERVE_USD} reserve held: "
          f"${projected(steps, prices, spent, later_lines):.2f} of ${spend.CAP_USD}")  # fmt: skip
    try:
        found = admit([s.worst for s in steps], prices, ledger)
    except spend.SpendRefusedError as exc:
        print(f"stop rule: {exc}")
        return 1
    print(f"stop rule: admitted at its worst, ${found.figures['total']:.2f} of ${spend.CAP_USD} with the reserve held; "
          f"cuts: {', '.join(found.cuts) or 'none'}")  # fmt: skip
    return 0


def within(
    plan: Sequence[PlannedCall], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger, prefix: str
) -> Decimal:
    """What pass 1 will have cost at most after ``plan``, or ``SpendRefusedError`` past the operator's go. The pass's
    ledger rows are those whose run id starts with ``prefix``. A step may take what another left, never more in all."""
    spent = sum((Decimal(row.usd) for row in ledger.rows() if row.run_id.startswith(prefix)), Decimal(0))
    most = spent + spend.estimate(plan, prices)
    if most > GO_USD:
        raise spend.SpendRefusedError(f"pass 1 has cost ${spent:.2f} and could reach ${most:.2f}, past the go of "
                                      f"${GO_USD}: ask the operator")  # fmt: skip
    return most


def within_two(
    plan: Sequence[PlannedCall], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger
) -> Decimal:
    """What pass 2 will have cost at most after ``plan``, or ``SpendRefusedError`` past the operator's go. Pass 2's
    ledger rows are those written after the go (R1's keep its run id from pass 1), whatever their run id."""
    spent = sum((Decimal(row.usd) for row in ledger.rows() if row.at >= GO_TWO_AT), Decimal(0))
    most = spent + spend.estimate(plan, prices)
    if most > GO_TWO_USD:
        raise spend.SpendRefusedError(f"pass 2 has cost ${spent:.2f} and could reach ${most:.2f}, past the go of "
                                      f"${GO_TWO_USD}: ask the operator")  # fmt: skip
    return most


def print_beside(
    steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger
) -> None:
    """What pass 2's plan leaves out: lines B and C, each on its own go and only if the ledger leaves room after the
    plan at its worst (§10.14), and Voyage's line, outside Q-27 and the ledger."""
    room = spend.CAP_USD - spend.HELD_RESERVE_USD - ledger.spent() - spend.estimate([s.worst for s in steps], prices)
    budget = {line.id: line for line in spend.LINES}
    for line in CONDITIONAL:
        print(f"line {line} ({budget[line].what}): ${budget[line].usd}, not in this plan; "
              "on its own go, if room is left")  # fmt: skip
    print(f"room under the stop rule after this plan at its worst, the reserve held: ${room:.2f}")
    print("outside Q-27 and the ledger (§10.14, Voyage): the rerank configurations, about $0.84; query embeddings; "
          "CI recordings, at most $0.13")  # fmt: skip


def add_commands(commands: Any) -> Any:
    answers = commands.add_parser("answers", help="the answer evaluation run (§10.10; M3.9)")
    steps = answers.add_subparsers(dest="step", required=True)
    estimate = steps.add_parser("estimate", help="what a pass may cost, against the stop rule (no key, no call)")
    estimate.add_argument("--pass", dest="which", type=int, choices=(1, 2), default=2,
                          help="pass 1 (done; as approved) or pass 2 (the default)")  # fmt: skip
    return steps


def _estimate(args: argparse.Namespace, _clock: Clock) -> int:
    prices, ledger = spend.read_prices(), spend.SpendLedger()
    if args.which == 1:
        return print_estimate(pass_one(), prices, ledger)
    steps = pass_two()
    found = print_estimate(steps, prices, ledger, name="pass 2", later_lines=AFTER_PASS_TWO)
    print_beside(steps, prices, ledger)
    return found


RUN_STEPS: Final = {"estimate": _estimate}
