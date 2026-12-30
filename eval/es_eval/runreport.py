"""The run reports of M3.9's R1, R2 and R3 in M3.8's schema (``es_eval.answerreport``; Part 10 §10.14 "Reports",
§10.10; REQ-D3-30, REQ-F3-14, REQ-F3-08; ADR-058). No vendor call.

Each report gives the run's pins, its items' outcomes, §6.13's counts again from the kept replies
(``es_eval.runmeasures``), the name check's figures, the three agreements and, when every flag the judge raised has a
reference, the confirmed-flag estimator with its gates and the table the operator reads. A figure that rests on a label
nobody has settled (HUMAN-H7's 4 sentences, or a flag the two labelers disagree on, which the operator settles) is null
and named under ``not_measured`` with the reason: it is withheld, never guessed. Those flags are written as packets
(``write_open_flags``, outside git, in the run's ``h7`` directory), so ``es-eval settle-model run`` and ``es-eval
settle`` can take them; a reference that rests on a model settlement is counted under ``labelers`` and disclosed after
the banner (:func:`labelled_by`; Q-113)."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es_eval import answerreport, commands, flags, golden, labels, passone, passtwo, runmeasures, spend
from es_eval.judges import ROLES
from es_eval.labels import LABELERS, Answer, Label, Reference, Unit

__all__ = ["RUN_STEPS", "add_commands", "estimator_or_reason", "labelled_by", "served_units", "write_open_flags"]

REPORTS: Final = passone.REPORTS
SETTLE: Final = (
    "the operator settles {n} flag(s) the two labelers disagree on, or the model's three blind reads do "
    "until then (es-eval settle-model; packets outside git, in the run's h7 directory); never guessed"
)


def served_units(answers: Sequence[Answer]) -> list[Unit]:
    """Every served sentence of the run's Asks, as (item id, unit from 1)."""
    return [(a.item_id, n) for a in answers if not a.summary for n in range(1, len(a.sentences) + 1)]


def estimator_or_reason(
    judge: Mapping[Unit, Label], reference: Mapping[Unit, Reference], left: Sequence[Unit], served: Sequence[Unit],
    calibration: tuple[Mapping[Unit, Label], Mapping[Unit, Reference]],
) -> tuple[flags.FlagEstimate | None, str | None]:  # fmt: skip
    """The estimate, or why it is withheld: a flag whose two labels disagree and nobody has settled, or a flag a
    labeler has not labelled."""
    raised = [u for u in served if u in judge and judge[u].label in labels.BAD]
    open_ = [u for u in raised if u in set(left)]
    if open_:
        return None, SETTLE.format(n=len(open_))
    missing = [u for u in raised if u not in reference]
    if missing:
        return None, f"{len(missing)} flag(s) not labelled by both labelers yet"
    return flags.estimate(judge, reference, served=served, calibration=calibration), None


def labelled_by(given: Mapping[str, int], references: Iterable[Reference]) -> tuple[dict[str, int], str | None]:
    """The labelers with how many labels each gave, the model settler's included, and the banner with the disclosure
    after it when a reference rests on a model settlement (REQ-F3-08 as amended)."""
    rows = list(references)
    named = dict(given) | Counter(r.labeler for r in rows if r.labeler.startswith("model-settlement:") and r.settled)
    banner = golden.report_banner([x for x, n in named.items() for _ in range(n)])
    return named, None if banner is None else passtwo.banner_with(banner, rows)


def write_open_flags(
    directory: Path, answers: Sequence[Answer], by_role: Mapping[str, Mapping[Unit, Label]], left: Sequence[Unit],
    views: Mapping[UUID, Any],
) -> Path | None:  # fmt: skip
    """The flags the two labelers disagree on that nobody has settled, as packets for ``settle-model run`` and
    ``settle`` (outside git), added to the packets already there; nothing is written when no flag is new."""
    have = {(p.item_id, p.unit, p.sentence_sha256) for p in labels.read_packets(directory / "disagreements.jsonl")}
    items = {a.item_id: a for a in answers}
    new = [u for u in left if (*u, labels._digest(items[u[0]].sentences[u[1] - 1])) not in have]
    return labels.write_packets(directory, answers, by_role, new, views, add=True) if new else None


def _ledger(run_id: str, sessions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [r for r in spend.SpendLedger().rows() if r.run_id == run_id]
    usd = sum((Decimal(r.usd) for r in rows), Decimal(0)) + sum((Decimal(str(s["usd"])) for s in sessions), Decimal(0))
    lines = passone._by_line(rows)
    return {"usd": str(usd), "lines": lines | {"judge and labelers": str(sum(
        (Decimal(str(s["usd"])) for s in sessions), Decimal(0)))}}  # fmt: skip


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads the runs and S1's copy
    from es_eval.answerreport import ArticleText  # noqa: PLC0415

    work = passtwo.Work(args, clock)
    run, turns = work.read("run"), work.read("turns")
    answers = passtwo.answers_of(turns, passtwo.run_items_of())
    asks = [a for a in answers if not a.summary]
    served = served_units(asks)
    judge = {**passtwo._judged(work, "judge-cal")[0], **passtwo._judged(work)[0]}
    by_role = {role: passone._labelled(work, role)[0] for role in LABELERS}
    raised = [u for u in served if u in judge and judge[u].label in labels.BAD]
    reference, left = labels.consensus(asks, by_role, passtwo._settlements(work), only=raised)
    pass_one = passtwo.Work(argparse.Namespace(**{**vars(args), "work": args.pass_one}), clock)
    cal_answers = passtwo.labelled(pass_one)
    cal_by_role = {role: passone._labelled(pass_one, role)[0] for role in LABELERS}
    cal_reference, _ = labels.consensus(cal_answers, cal_by_role, passtwo._settlements(pass_one))
    calibration = (passtwo._judged(pass_one, "judge-cal")[0], cal_reference)
    found, why = estimator_or_reason(judge, reference, left, served, calibration)
    open_asks = [a for a in asks if a.item_id in {u[0] for u in left}]
    packets = write_open_flags(work.dir / "h7", asks, by_role, left, passone._cited(work, open_asks) if left else {})
    rows = runmeasures.ask_rows(turns)
    judged, missing, causes = asyncio.run(runmeasures._judged(args.dsn, rows, runmeasures_replies(work),
                                                              int(run["prompt_version"])))  # fmt: skip
    counts = runmeasures.measures(judged, missing, causes)
    names = asyncio.run(_names(args.dsn, asks, judge, served))
    sessions = [*work.read("judge-sessions").values(), *work.read("sessions").values()]
    given, banner = labelled_by(
        {f"judge:{ROLES[r].model}@{labels.PROMPTS[r]}": len(m) for r, m in (*by_role.items(), (labels.JUDGE, judge))},
        [*reference.values(), *cal_reference.values()],
    )
    withheld: dict[str, str] = {
        "bootstrap": "an answer run compares no paired variant; its rates are over sentences",
        "judged_at_10": "a search measure; an answer run has none",
        "delta": "no paired variant in this run",
        "worst_slice": "the slices are the sets' confirmed rates, which need the estimator" if found is None else "",
    }
    gates: list[dict[str, Any]] = []
    if found is not None:
        gates = [vars(g) for g in flags.sentence_gates(found, judge, served)]
    else:
        withheld |= {"estimator": why or "", "gates": why or ""}
    withheld["gates.abstention"] = (
        "GS-U's items made no Claude call in R1 to R3 (ADR-056's sets), so their NO_ANSWER is unmeasured; the floors' "
        "share alone is in m3.9-abstain-floors.json"
    )
    slices = [] if found is None else _slices(asks, found)
    report = {
        "schema": answerreport.SCHEMA, "run_id": run["run_id"],
        "config": {name: run[name] for name in answerreport.MEMBERS["config"]},
        "banner": banner,
        "known_limitation": answerreport.LIMITATION, "labelers": given,
        "per_item": [{"item_id": i, "outcome": r["outcome"], "checks_failed": len(r["failures"])}
                     for i, r in sorted(turns.items())],
        "slices": slices,
        "worst_slice": max(slices, key=lambda s: s["value"]) | {"worst": "highest"} if slices else None,
        "bootstrap": None, "judged_at_10": None, "delta": None,
        "agreement": {"sol-astra": labels.agreement(*by_role.values()),
                      "terra-sol": labels.agreement(judge, by_role[LABELERS[0]]),
                      "terra-astra": labels.agreement(judge, by_role[LABELERS[1]])},
        "estimator": None if found is None else {"gated": dict(found.gated), "reported": dict(found.reported)},
        "sentences": [] if found is None else flags.rows(run["run_id"], found),
        "gates": gates, "counts": counts, "names": names,
        "costs": _ledger(run["run_id"], sessions),
        "not_measured": {k: v for k, v in withheld.items() if v} | {"unsettled_flags": len(left)},
    }  # fmt: skip
    ids = {UUID(i) for r in turns.values() for i in r["pack"]}
    read = [ArticleText(b.headline, (b.description, b.body)) for b in asyncio.run(_blocks(args.dsn, ids)).values()]
    out = REPORTS / f"{run['run_id']}.json"
    answerreport.write(out, report, read)
    if packets is not None:
        print(f"{len(left)} unsettled flag(s) written as packets to {packets.parent}: es-eval settle-model run")
    print(f"{out.name}: {len(served)} sentences, {len(raised)} flagged, {len(left)} unsettled; estimator "
          f"{'withheld: ' + str(why) if found is None else dict(found.gated)}")  # fmt: skip
    return 0


def runmeasures_replies(work: passone.Work) -> Mapping[str, Any]:
    from es_eval import answerrun  # noqa: PLC0415

    return answerrun.read_replies(work.dir / "replies.json")


def _slices(asks: Sequence[Answer], found: flags.FlagEstimate) -> list[dict[str, Any]]:
    """The confirmed unsupported-or-contradicted share of each set's served sentences."""
    by_set: dict[str, list[Unit]] = {}
    for a in asks:
        name = "GA-X" if a.item_id.startswith("ga-x-") else a.item_id.split("-")[0].upper()
        by_set.setdefault(name, []).extend((a.item_id, n) for n in range(1, len(a.sentences) + 1))
    bad = {u for u, r in found.confirmed.items() if r.label.label in labels.BAD}
    return [
        {"slice": s, "n": len(us), "value": sum(u in bad for u in us) / len(us)} for s, us in sorted(by_set.items())
    ]


async def _blocks(dsn: str, ids: set[UUID]) -> dict[UUID, Any]:  # pragma: no cover -- reads the run's database
    import psycopg  # noqa: PLC0415

    from es.llm.builder import read_documents  # noqa: PLC0415

    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        return {b.document_id: b for b in await read_documents(conn, list(ids))}


async def _names(
    dsn: str, asks: Sequence[Answer], judge: Mapping[Unit, Label], served: Sequence[Unit]
) -> dict[str, int]:
    # pragma: no cover -- reads the run's database
    from es_eval.answerchecks import name_flags  # noqa: PLC0415

    blocks = await _blocks(dsn, {c for a in asks for s in a.sentences for c in s.citations})
    raised = [(a.item_id, n) for a in asks for n, s in enumerate(a.sentences, start=1)
              if name_flags(s.text, [blocks[c] for c in s.citations if c in blocks])]  # fmt: skip
    return flags.name_figures(raised, judge, served)


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"run-report": _run}


def add_commands(steps: Any) -> None:
    """A run's report (no vendor call)."""
    step = steps.add_parser("run-report", help="a run's report in M3.8's schema (no vendor)")
    step.add_argument("--work", type=Path, required=True, help="the run's directory, outside git")
    step.add_argument("--pass-one", type=Path, required=True, help="pass 1's directory: the calibration's labels")
    step.add_argument("--dsn", required=True, help="the runs' database (es_eval_s1x holds S1 and GA-X)")
    step.add_argument("--dsn-api", default=None, help="unused (the runner's common argument)")
    step.add_argument("--post-dsn", default=None, help="unused (the runner's common argument)")
    step.add_argument("--env-file", type=Path, default=None, help="unused: no vendor call")
    step.add_argument("--manifest", type=Path, default=commands.MANIFEST)
    step.add_argument("--seed", type=int, default=20261221)
    step.add_argument("--limit", type=int, default=None)
