"""§6.13's four counted measures of an answer run, again from what the run kept (Part 10 §10.10 "Deterministic";
REQ-C4-27; M3.9 deliverable 7). No vendor call: each Ask turn's request is built again from its pack's ids, its recorded
reply is found by the request's key (``es.llm.evaluation.request_key``), and the reply goes through the product's gate
(``answerchecks.judge_ask``); ``answerchecks.counts`` then gives the measures against their thresholds.

A turn that abstained before its call has no reply and is not counted (it has no unit). A turn whose request is not
found among the replies is named, never guessed."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es.guard import GATE_RULES_VERSION
from es.llm.gate import Drop
from es.llm.pack import Pack
from es_eval import answerchecks, answerrun

__all__ = ["RUN_STEPS", "SUMMARY", "add_commands", "ask_rows", "measures", "number_drop_causes"]

SUMMARY: Final = "Summarize the document."  # a summary turn's question in ``turns.json``


def ask_rows(turns: Mapping[str, Mapping[str, Any]], items: Sequence[str] | None = None) -> list[Mapping[str, Any]]:
    """The Ask turns that reached Claude (a pack, not a summary), of ``items`` when given, in id order."""
    chosen = sorted(turns) if items is None else [i for i in items if i in turns]
    return [turns[i] for i in chosen if turns[i]["pack"] and turns[i]["question"] != SUMMARY]


def number_drop_causes(item_id: str, judged: answerchecks.JudgedAsk, pack: Pack) -> list[dict[str, Any]]:
    """Each number drop of a reply, and whether every digit token its cited documents lack is in the name of an outlet
    of the pack. Since Q-106 a cited document's outlet name supports its digits (§6.5, §10.10 check 2), so such a drop
    names an outlet the unit does not cite; before it, the reading that led to Q-106."""
    by_id = {m.document_id: m.stored for m in pack.members}
    outlets = set[str]().union(*(answerchecks.number_tokens(m.stored.outlet) for m in pack.members))
    out = []
    for unit in judged.units:
        if unit.verdict != Drop.NUMBER or unit.text is None:
            continue
        lacking = answerchecks._unsupported(unit.text, [by_id[c] for c in unit.citations if c in by_id])
        out.append({"item_id": item_id, "outlet_name": bool(lacking) and lacking <= outlets})
    return out


def measures(judged: Sequence[answerchecks.JudgedAsk], missing: Sequence[str],
             causes: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:  # fmt: skip
    """``answerchecks.counts`` with the turns whose reply was not found named beside it, and the number drops by cause
    with the rate they leave once those of an outlet's name are set aside (a reading, not the measure)."""
    found = answerchecks.counts(judged)
    named = sum(c["outlet_name"] for c in causes)
    units = found["units"]
    return found | {
        "missing_replies": list(missing), "thresholds": dict(answerchecks.THRESHOLDS),
        "number_drops_by_cause": {"outlet_name": named, "other": len(causes) - named,
                                  "items": [dict(c) for c in causes]},
        "number_drops_without_outlet_names": (found["drops"][str(Drop.NUMBER)] - named) / units if units else 0.0,
    }  # fmt: skip


async def _judged(dsn: str, rows: Sequence[Mapping[str, Any]], replies: Mapping[str, Any], prompt_version: int,
                  ) -> tuple[list[answerchecks.JudgedAsk], list[str], list[dict[str, Any]]]:  # fmt: skip
    # pragma: no cover -- reads the runs' database
    import psycopg  # noqa: PLC0415

    from es.config.llm import load_llm  # noqa: PLC0415
    from es.db.guard_k import guard_k  # noqa: PLC0415
    from es.llm.builder import build, read_documents  # noqa: PLC0415
    from es.llm.evaluation import request_key  # noqa: PLC0415
    from es.llm.pack import build_pack  # noqa: PLC0415

    settings = load_llm()
    judged, missing, causes = [], [], []
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        k = await guard_k(conn)
        for row in rows:
            stored = await read_documents(conn, [UUID(i) for i in row["pack"]])
            pack = build_pack(stored, {})
            request = build("ask", settings, pack.sent, question=row["question"], prompt_version=prompt_version)
            reply = replies.get(request_key(request))
            if reply is None:
                missing.append(str(row["item_id"]))
                continue
            judged.append(answerchecks.judge_ask(reply.text, pack, k, stop_reason=reply.stop_reason))
            causes += number_drop_causes(str(row["item_id"]), judged[-1], pack)
    return judged, missing, causes


def _run(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads the runs outside git
    out: dict[str, Any] = {}
    for work in args.work:
        run = json.loads((work / "run.json").read_text(encoding="utf-8"))
        turns = json.loads((work / "turns.json").read_text(encoding="utf-8"))
        replies = answerrun.read_replies(work / "replies.json")
        chosen = None if args.items is None else json.loads(args.items.read_text(encoding="utf-8"))
        rows = ask_rows(turns, chosen)
        judged, missing, causes = asyncio.run(_judged(args.dsn, rows, replies, int(run["prompt_version"])))
        out[run["run_id"]] = {
            "prompt_version": run["prompt_version"], "asks": len(rows), "gate_rules_version": GATE_RULES_VERSION,
        } | measures(judged, missing, causes)  # fmt: skip
        found = out[run["run_id"]]
        print(f"{run['run_id']} (v{run['prompt_version']}): {len(rows)} Asks, {found['units']} units, "
              f"missing {len(missing)}; {json.dumps(found['measures'])}; holds {found['holds']}")  # fmt: skip
    if args.out is not None:
        args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"measures": _run}


def add_commands(steps: Any) -> None:
    """The measures' step: no vendor call."""
    step = steps.add_parser("measures", help="§6.13's four counted measures of runs (no vendor)")
    step.add_argument("--work", type=Path, nargs="+", required=True, help="the runs' directories, outside git")
    step.add_argument("--dsn", required=True, help="the database the runs read (es_eval_s1x holds S1 and GA-X)")
    step.add_argument("--dsn-api", default=None, help="unused (the runner's common argument)")
    step.add_argument("--post-dsn", default=None, help="unused (the runner's common argument)")
    step.add_argument("--env-file", type=Path, default=None, help="unused: no vendor call")
    step.add_argument("--items", type=Path, default=None, help="a JSON list of item ids to count (default: all)")
    step.add_argument("--out", type=Path, default=None)
