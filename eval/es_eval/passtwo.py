"""M3.9's pass 2, step by step (spec Part 10 §10.9, §10.10 "Runs", "The judge", "The confirmed-flag estimator",
"Abstain floors", §10.12 "Recordings", §10.14; Part 06 §6.13; REQ-D3-11, REQ-D3-13, REQ-D3-16, REQ-C4-27; ADR-057,
ADR-058). Each step is ``es-eval answers <step>``, after the operator's go on pass 2's printed estimate:

``r1`` (the rest of R1: ten Asks streamed, the others and the summaries by Batch) · ``ga-x`` (GA-X's items in an
evaluation database that holds S1 and GA-X's documents) · ``r23`` (prompt version 2, R2 and R3) · ``calibrate`` (the
judge on the labelled items and the perturbations) · ``judge`` (the judge on every other served answer) · ``flags``
(both labelers on the answers the judge flags) · ``report`` (the run reports, the calibration report and GATE-G2's
table).

**State** is in ``--work``, outside git, as in pass 1: R1 goes on in pass 1's directory (its run ``m3.9-p1-r1``); R2
and R3 each have their own directory under it, so that neither replays the other's replies.

**Spend.** A session takes its line and token caps from ``answerpass.pass_two``; ``answerpass.within_two`` refuses it
past the operator's go of $12.32, counting every ledger row written since the go; the stop rule stands beside that."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es.config.llm import load_llm
from es.llm import builder
from es_eval import answerpass, answerreport, commands, golden, judgecal, labels, passone, spend
from es_eval.fingerprint import CalibrationBook, CalibrationRecord, JudgeKey, Prompt
from es_eval.judges import ROLES, JudgeSession, open_session, openai_transport
from es_eval.labels import LABELERS, Answer, Label, Reference, Sentence, Unit

REPORTS: Final = passone.REPORTS

__all__ = [
    "ASK_SETS", "RUN_STEPS", "Work", "add_commands", "answers_of", "calibration_report", "prompt_version", "r1_split",
    "r23_items",
]  # fmt: skip

PREFIX: Final = "m3.9-p2"  # the run ids of pass 2's sessions and runs
LINES_R1: Final = {"ask": "7", "summary": "7"}
LINES_R23: Final = {"ask": "8", "summary": "8"}
ASK_SETS: Final = ("GA", "GA-N", "GA-U")  # R1's Asks on S1 itself; GA-X needs its documents (``ga-x``)
STREAMED: Final = answerpass.R1_STREAMED - answerpass.PILOT


class Work(passone.Work):
    """Pass 2: its sessions are the steps of ``answerpass.pass_two``, held to the operator's go for pass 2."""

    def step(self, what: str, role: str) -> answerpass.Step:
        model = ROLES[role].model
        return next(s for s in answerpass.pass_two() if s.what == what and s.worst.model == model)

    def within(self, plan: Sequence[spend.PlannedCall]) -> Decimal:
        return answerpass.within_two(plan, self.prices, self.ledger)

    def session(
        self, what: str, role: str, count: int, prompt: Prompt, *, schema_name: str, schema: Mapping[str, Any],
        watermark: int | None = None, calibrating: bool = False,
    ) -> JudgeSession:  # fmt: skip
        """A session of ``count`` calls at its step's caps. Only the judge's calibration runs uncalibrated; the
        labelers passed their competence check in pass 1."""
        plan = replace(self.step(what, role).worst, count=count)
        self.within([plan])
        return open_session(
            run_id=f"{PREFIX}-{what.split(maxsplit=1)[0].strip(':')}-{role}-{self.clock.now():%H%M%S}", role=role,
            prompt=prompt, schema_name=schema_name, schema=schema, plan=plan,
            connect=lambda: openai_transport(self.environment), watermark=watermark, calibrating=calibrating,
            prices=self.prices, ledger=self.ledger, clock=self.clock,
        )  # fmt: skip


# ---- R1: what pass 1 left ------------------------------------------------------------------------------------------


def r1_split(
    asks: Sequence[Mapping[str, Any]], done: Mapping[str, Any], chosen: Sequence[str] | None
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], list[str]]:
    """R1's Asks still to run, as (streamed, by Batch), and the streamed ids. The streamed ones are the first
    :data:`STREAMED` that pass 1 left, chosen once: an R1 started again streams the same items."""
    left = [i for i in asks if i["item_id"] not in done]
    ids = list(chosen) if chosen is not None else [i["item_id"] for i in left[:STREAMED]]
    return [i for i in left if i["item_id"] in ids], [i for i in left if i["item_id"] not in ids], ids


def _r1(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """The rest of R1 on S1: ``--streamed`` runs its ten streamed Asks, else the other Asks and the summaries go by
    Batch."""
    work = Work(args, clock)
    done = work.read("turns")
    asks = [i for name in ASK_SETS for i in passone._items(name)]
    chosen = work.read("r1-streamed").get("items")
    streamed, rest, ids = r1_split(asks, done, chosen)
    if chosen is None:
        work.write("r1-streamed", {"items": ids, "at": work.now})
    documents = [i for i in passone._items("GSum") if i["item_id"] not in done]
    if args.streamed:
        return passone.run_items(work, streamed[: args.limit], [], batch=False, lines=LINES_R1, what="R1 streamed",
                                 within=work.within)  # fmt: skip
    return passone.run_items(work, rest[: args.limit], documents[: args.limit], batch=True, lines=LINES_R1,
                             what="R1 by Batch", within=work.within)  # fmt: skip


# ---- prompt version 2: R2 and R3 (§6.13; REQ-C4-27) -----------------------------------------------------------------

R23: Final = ("r2", "r3")
PROMPT_TWO: Final = 2


def _pin(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M3.9's run
    """R2's or R3's ``run.json`` in ``--work`` (the run's own directory): prompt version 2, at a clean commit."""
    run = args.work.name
    if run not in R23:
        raise ValueError(f"--work names the run's directory, one of {', '.join(R23)}")
    return passone.pin_run(Work(args, clock), f"{PREFIX}-{run}", PROMPT_TWO)


@contextmanager
def prompt_version(version: int) -> Iterator[None]:
    """The product's Ask built at ``version``, for one run in this process (ADR-058). ``es.llm.ask`` builds every
    request through ``build``; the version the product ships stays ``PROMPT_VERSION`` until a run report decides."""
    from es.llm import ask  # noqa: PLC0415

    names = vars(ask)  # the module's own namespace: its functions read ``build`` from it
    shipped = names["build"]
    names["build"] = partial(builder.build, prompt_version=version)
    try:
        yield
    finally:
        names["build"] = shipped


def r23_items() -> list[dict[str, Any]]:
    """R2's and R3's items on S1: GA's dev answerable items (§10.10 "Runs"; GA-X's four are ``ga-x``'s)."""
    return [i for i in passone._items("GA") if i["split"] == "dev"]


def _r23(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Claude: M3.9's run
    """R2 or R3 (``--work`` is the run's directory) by Batch, at the run's pinned prompt version."""
    work = Work(args, clock)
    run = work.read("run")
    if run.get("prompt_version") != PROMPT_TWO:
        raise ValueError("pin the run first (answers pin2): R2 and R3 run prompt version 2")
    done = work.read("turns")
    todo = [i for i in r23_items() if i["item_id"] not in done][: args.limit]
    with prompt_version(run["prompt_version"]):
        return passone.run_items(work, todo, [], batch=True, lines=LINES_R23, what=run["run_id"],
                                 within=work.within)  # fmt: skip


# ---- the judge's calibration (REQ-D3-11) ----------------------------------------------------------------------------

SETS: Final = ("GA", "GA-N", "GA-U", "GA-X", "GSum")
COMPETENCE_SEED: Final = 20261216  # pass 1's: Terra's 200 perturbations begin with the labelers' 40
JUDGE_FILE: Final = "judge"  # the judge's labels in a run's directory: judge-faithfulness.json


def answers_of(turns: Mapping[str, Mapping[str, Any]], items: Sequence[Mapping[str, Any]]) -> list[Answer]:
    """Every turn of ``items`` that served a sentence, as an :class:`Answer`, in the items' order. A GSum item is a
    summary."""
    out = []
    for item in items:
        row = turns.get(item["item_id"])
        if row is None or not row["sentences"]:
            continue
        said = tuple(Sentence(text, tuple(map(UUID, cited))) for text, cited in row["sentences"])
        out.append(Answer(item["item_id"], row["question"], said, summary=item["set"] == "GSum"))
    return out


def run_items_of(sets: Sequence[str] = SETS) -> list[dict[str, Any]]:
    """R1's items: every non-reserve item of ``sets``, dev before test."""
    return [i for name in sets for i in passone._items(name)]


def labelled(work: passone.Work) -> list[Answer]:
    """The answers and summaries that both labelers labelled in pass 1 (§10.10 "Set": 24 and 15)."""
    both = set.intersection(*(set(passone._labelled(work, role)[1]) for role in LABELERS))
    return [a for a in answers_of(work.read("turns"), run_items_of()) if a.item_id in both]


def _judged(work: passone.Work, name: str = JUDGE_FILE) -> tuple[dict[Unit, Label], dict[str, int]]:
    return passone._labelled(work, labels.JUDGE, name)


def _judge(
    work: Work, what: str, answers: Sequence[Answer], views: Mapping[UUID, Any], *, name: str, calibrating: bool,
    hidden: Sequence[str],
) -> None:  # pragma: no cover -- Terra: M3.9's run  # fmt: skip
    """Terra's labels of ``answers`` not yet judged, in one Batch, added to ``<name>-faithfulness.json``; each session's
    returned model and effort to ``judge-sessions.json``."""
    found, complete = _judged(work, name)
    todo = [a for a in answers if a.item_id not in complete][: work.args.limit]
    if not todo:
        return
    session = work.session(what, labels.JUDGE, len(todo), labels.prompt_of(labels.JUDGE), schema_name="labels",
                           schema=labels.ANSWER_SCHEMA, watermark=work.watermark, calibrating=calibrating)  # fmt: skip
    got, whole = labels.label_all(session, todo, views, seed=work.args.seed, hidden=hidden)
    labels.write_labels(work.dir / f"{name}-{labels.JUDGE}.json", found | got, complete | whole)
    passone._used(session)
    sessions = work.read("judge-sessions")
    sessions[session.run_id] = session.report() | {
        "what": what, "effort": session.effort, "returned": sorted({c.model_returned for c in session.calls}),
    }  # fmt: skip
    work.write("judge-sessions", sessions)


def _calibrate(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Terra: M3.9's run
    """Terra on the 24 labelled answers, the 15 labelled summaries and 200 perturbations, then §10.10's figures against
    the two labelers' consensus (the 4 unsettled sentences left out), the report and the calibration book's record."""
    work = Work(args, clock)
    answers = labelled(work)
    by_role = {role: passone._labelled(work, role)[0] for role in LABELERS}
    reference, left = labels.consensus(answers, by_role, _settlements(work))
    made = passone._perturbed(work, COMPETENCE_SEED, n=judgecal.PERTURBATIONS, answers=answers)
    perturbed = [p.answer for p in made]
    views = passone._cited(work, [*answers, *perturbed])
    hidden = (passone._run_id(work), load_llm().model)
    for what, chosen in (("calibrate the judge: answers", [a for a in answers if not a.summary]),
                         ("calibrate the judge: summaries", [a for a in answers if a.summary]),
                         ("calibrate the judge: perturbed", perturbed)):  # fmt: skip
        _judge(work, what, chosen, views, name="judge-cal", calibrating=True, hidden=hidden)
    judge, complete = _judged(work, "judge-cal")
    if len(complete) < len(answers) + len(perturbed):
        print(f"the judge labelled {len(complete)} of {len(answers) + len(perturbed)} items: run the step again")
        return 1
    found = judgecal.calibrate(judge, reference, [p.item_id for p in made], by_role)
    record = _record(work, found)
    report = calibration_report(
        found, made, reference, left, sessions=work.read("judge-sessions"), record=record, at=work.now
    )
    _write_report(REPORTS / "m3.9-judge-calibration.json", report)
    print(json.dumps({k: found.figures[k] for k in ("sensitivity", "specificity", "citation_agreement", "checks")},
                     indent=1))  # fmt: skip
    return 0 if found.passes else 1


def _settlements(work: passone.Work) -> list[labels.Settlement]:
    """The operator's settlements of HUMAN-H7, if any are in its directory (none while it is deferred)."""
    path = work.dir / "h7" / "settlements.jsonl"
    return labels.read_settlements(path) if path.exists() else []


def _record(work: Work, found: judgecal.JudgeCalibration) -> CalibrationRecord:
    """The outcome in the calibration book under the judge's fingerprint: one returned model over every session."""
    sessions = [s for s in work.read("judge-sessions").values() if s["what"].startswith("calibrate")]
    returned = {m for s in sessions for m in s["returned"]}
    efforts = {s["effort"] for s in sessions}
    if len(returned) != 1 or len(efforts) != 1:
        raise ValueError(f"the judge answered as {sorted(returned)} at {sorted(efforts)}: one model, one calibration")
    role = ROLES[labels.JUDGE]
    key = JudgeKey.of(role.name, role.model, labels.prompt_of(labels.JUDGE), efforts.pop())
    run_ids = sorted(work.read("judge-sessions"))
    return CalibrationBook().append(
        work.clock, key, model_returned=returned.pop(), verdict="pass" if found.passes else "fail",
        run_id=run_ids[-1], figures=found.figures,
    )  # fmt: skip


def calibration_report(
    found: judgecal.JudgeCalibration, made: Sequence[judgecal.Perturbation], reference: Mapping[Unit, Reference],
    left: Sequence[Unit], *, sessions: Mapping[str, Any], record: CalibrationRecord, at: str,
) -> dict[str, Any]:  # fmt: skip
    """REQ-D3-11's report: the figures, what they were measured on, the fingerprint, and no text."""
    return {
        "what": "The faithfulness judge's calibration (§10.10 'The judge'; REQ-D3-11), before any Ask gate figure",
        "at": at, "banner": golden.BANNER, "known_limitation": answerreport.LIMITATION,
        "figures": found.figures, "passes": found.passes,
        "fingerprint": {"role": record.role, "model_requested": record.model_requested,
                        "model_returned": record.model_returned, "prompt_version": record.prompt_version,
                        "prompt_sha256": record.prompt_sha256, "effort": record.effort, "verdict": record.verdict},
        "natural": {"sentences": len(reference), "by_label": _tally(r.label.label for r in reference.values()),
                    "labeler": sorted({r.labeler for r in reference.values()}),
                    "left_out_unsettled": [list(u) for u in left],
                    "left_out_why": "HUMAN-H7 deferred by the operator (LEDGER GATE DECISIONS 2026-12-21T16:41:58Z): "
                                    "a sentence still unsettled leaves the judge's calibration (§10.10)"},
        "perturbations": {"n": len(made), "by_kind": _tally(p.kind for p in made), "seed": COMPETENCE_SEED,
                          "first_40": "the labelers' competence check of pass 1"},
        "sessions": [{k: s[k] for k in ("what", "effort", "returned")} | {"run_id": run_id}
                     for run_id, s in sorted(sessions.items()) if s["what"].startswith("calibrate")],
    }  # fmt: skip


def _tally(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def _write_report(path: Path, report: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---- the commands ----------------------------------------------------------------------------------------------------

RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {
    "r1": _r1, "pin2": _pin, "r23": _r23, "calibrate": _calibrate,
}  # fmt: skip
_HELP: Final = {
    "r1": "the rest of R1 (paid)", "pin2": "R2's or R3's run.json (no vendor)", "r23": "R2 or R3 by Batch (paid)",
    "calibrate": "the judge's calibration (paid)",
}  # fmt: skip


def add_commands(steps: Any) -> None:
    """Pass 2's steps beside pass 1's."""
    for name in RUN_STEPS:
        step = steps.add_parser(name, help=_HELP[name])
        step.add_argument("--work", type=Path, required=True, help="the pass's files, outside git")
        step.add_argument("--dsn", required=True, help="S1 as es_owner")
        step.add_argument("--dsn-api", required=True, help="S1 as es_api")
        step.add_argument("--post-dsn", required=True, help="the post-snapshot database as es_owner")
        step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
        step.add_argument("--manifest", type=Path, default=commands.MANIFEST)
        step.add_argument("--seed", type=int, default=20261221)
        step.add_argument("--limit", type=int, default=None, help="send only the first items of the step")
        if name == "r1":
            step.add_argument("--streamed", action="store_true", help="the ten streamed Asks")
        if name in ("flags",):
            step.add_argument("--role", required=True, choices=LABELERS)
