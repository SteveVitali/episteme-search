"""What M3.9's pass 1 will ask the vendors for, and what that may cost (spec Part 10 §10.7, §10.10 "Reference labels",
"Runs", §10.14 "The rule"; REQ-D3-26; Q-27; M3.9, ADR-055).

``pass_one`` is the plan: one :class:`Step` for each session, at token caps that the session may not pass and at the
usage expected of it. ``es-eval answers estimate`` prints it against the ledger and the stop rule, for the operator's
go. It reads no key, builds no client and writes nothing. ``within`` then holds each paid step of ``es_eval.passone`` to
that go (:data:`GO_USD`).

§10.10's labels cover 24 answers and 15 summaries, and the pilot makes 10 of each. The others are R1's own dev items,
run by Batch in pass 1. R1 asks the same requests again in pass 2 and finds the stored replies (``es_eval.answerrun``),
so they are paid for once.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Final

from es.clock import Clock
from es.config.llm import Route
from es_eval import spend
from es_eval.answerrun import admit, claude_plan
from es_eval.drafting import drafts_needed
from es_eval.golden import SIZES
from es_eval.judges import ROLES
from es_eval.spend import PlannedCall

__all__ = [
    "COMPETENCE",
    "GO_USD",
    "LABELLED",
    "PILOT",
    "RUN_STEPS",
    "Step",
    "add_commands",
    "expected_usd",
    "pass_one",
    "print_estimate",
    "projected",
    "within",
]

PILOT: Final = 10  # Asks, and as many summaries (§10.10 "Runs")
LABELLED: Final[Mapping[str, int]] = {"ask": 24, "summary": 15}  # §10.10 "Set"
COMPETENCE: Final = 40
REVIEW_GROUP: Final = 10  # GA drafts in one review request, as in an Opus review packet (§10.8)
GA_U_DRAFTS: Final = SIZES["GA-U"] + 4  # both labelers must agree on an item, so some drafts fall
GO_USD: Final = Decimal("17.39")  # the operator's go for pass 1 (LEDGER GATE DECISIONS, 2026-12-16T01:27:02Z)
# USD a product call is expected to cost, streamed: the middle of what was measured at effort low (Part 06, "Measured
# cost per call"). Batch is half.
CLAUDE_USD: Final[Mapping[str, Decimal]] = {"ask": Decimal("0.039"), "summary": Decimal("0.0135")}
# §10.14's lines that are paid after pass 1: pass 2's and R6's.
LATER: Final = ("4", "5", "7", "8", "9", "13")


@dataclass(frozen=True)
class Step:
    what: str
    worst: PlannedCall
    tokens: tuple[int, int] | None = None  # expected input and output of one call
    usd: Decimal | None = None  # or the expected cost of the step, where tokens do not give it


def _openai(what: str, line: str, role: str, count: int, *, cap: tuple[int, int], usual: tuple[int, int]) -> Step:
    """A step of one role. The drafter answers one call at a time; everything else goes by Batch."""
    call = PlannedCall(line, ROLES[role].provider, ROLES[role].model, *cap, count, batch=role != "drafting")
    return Step(what, call, usual)


def _claude(what: str, line: str, route: Route, count: int, *, batch: bool) -> Step:
    usd = CLAUDE_USD[route] * count / (2 if batch else 1)
    return Step(what, claude_plan(line, route, count, batch=batch), usd=usd)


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


def expected_usd(step: Step, prices: Mapping[tuple[str, str], spend.Price]) -> Decimal:
    if step.usd is not None:
        return step.usd
    if step.tokens is None:
        raise ValueError(f"{step.what}: no expected usage")
    tokens_in, tokens_out = step.tokens
    return spend.estimate([replace(step.worst, max_input_tokens=tokens_in, max_output_tokens=tokens_out)], prices)


def projected(steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price], spent: Decimal) -> Decimal:
    """What evaluation will have cost after R6 with the reserve untouched and held: the ledger, these steps as
    expected, and §10.14's later lines at their budget, less what these steps take from them."""
    ahead = sum((expected_usd(s, prices) for s in steps if s.worst.line in LATER), Decimal(0))
    later = sum((line.usd for line in spend.LINES if line.id in LATER), Decimal(0))
    return spent + sum((expected_usd(s, prices) for s in steps), Decimal(0)) + later - ahead + spend.HELD_RESERVE_USD


def print_estimate(
    steps: Sequence[Step], prices: Mapping[tuple[str, str], spend.Price], ledger: spend.SpendLedger
) -> int:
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
    print(f"pass 1: expected ${usual:.2f}, at most ${spend.estimate([s.worst for s in steps], prices):.2f}; "
          f"spent so far ${spent:.2f}")  # fmt: skip
    print(f"projected after R6, the ${spend.HELD_RESERVE_USD} reserve held: ${projected(steps, prices, spent):.2f} "
          f"of ${spend.CAP_USD}")  # fmt: skip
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


def add_commands(commands: Any) -> Any:
    answers = commands.add_parser("answers", help="the answer evaluation run (§10.10; M3.9)")
    steps = answers.add_subparsers(dest="step", required=True)
    steps.add_parser("estimate", help="what pass 1 may cost, against the stop rule (no key, no call)")
    return steps


def _estimate(_args: argparse.Namespace, _clock: Clock) -> int:
    return print_estimate(pass_one(), spend.read_prices(), spend.SpendLedger())


RUN_STEPS: Final = {"estimate": _estimate}
