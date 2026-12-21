"""The abstain floors (Part 10 §10.10 "Abstain floors"; Part 06 §6.3; REQ-D3-16, REQ-C4-05; Q-80; M3.9). No Claude
call: Ask's own retrieval and pack fill run for every item, and the floors are read from the scores they leave.

- ``ask.min_rerank_score``: the largest value with at most 2% false abstains on GA's dev items. On 30 items 2% allows
  none, so it is the lowest among them of a pack's best rerank score (an item abstains when every scored member is
  below the floor).
- ``ask.min_dense_cosine``: likewise the lowest top dense cosine among GA's dev items, whatever the lexical leg matched.
- ``ask.min_pack_score``: the 2nd percentile of the rerank scores of the pack members graded 2 or more: GS-T dev's
  members by Opus's grades (§10.8 "Luna fails") and GA dev's anchors (grade 3, the documents its answers come from).

They are confirmed on test, and the report counts false abstains (GA and GS-T, the retrieval proxies) and true abstains
(GA-U and GS-U) on both of §6.3's paths: with rerank (the rerank floor) and without it (no word matched and the cosine
under the dense floor). The configured values are rounded down to 4 places for the two abstain floors, so no dev item
moves, and to the nearest 4 places for the trim. The report holds ids and figures, no text."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final
from uuid import UUID

import numpy as np

from es.clock import Clock
from es.config.llm import AskFloors
from es.llm.builder import DocumentBlock
from es.llm.pack import Pack, PackMember, abstains, trim_tail
from es_eval import gaterun, golden, pools, searchruns
from es_eval.gaterun import REPO

__all__ = [
    "ANSWERABLE",
    "PERCENTILE",
    "RUN_STEPS",
    "UNANSWERABLE",
    "Retrieved",
    "add_commands",
    "configured",
    "confirm",
    "floor_values",
    "would_abstain",
]

ANSWERABLE: Final = ("GA", "GS-T")  # false abstains: GA plus GS-T's retrieval proxies (§10.10)
UNANSWERABLE: Final = ("GA-U", "GS-U")  # true abstains
PERCENTILE: Final = 2.0
PLACES: Final = 4
FILES: Final = {"GA": "ga", "GA-U": "ga-u", "GS-U": "gs-u", "GS-T": "gs-t"}
RETRIEVED: Final = "floors-retrieved.json"


@dataclass(frozen=True)
class Retrieved:
    """One item's retrieval as Ask's turn sees it before any call: the pack's members (url_keys) in order with their
    rerank scores, whether rerank ran, the lexical leg's matches and the dense leg's best cosine."""

    item_id: str
    set: str
    split: str
    reranked: bool
    members: tuple[str, ...]
    relevances: tuple[float | None, ...]
    lexical_matches: int
    top_cosine: float | None

    @property
    def best(self) -> float | None:
        scored = [r for r in self.relevances if r is not None]
        return max(scored) if scored else None


def _pack(item: Retrieved) -> Pack:
    stub = DocumentBlock(UUID(int=0), "allow", "", date(2026, 1, 1), "", None, "")
    members = [PackMember(replace(stub, document_id=UUID(int=n + 1)), replace(stub, document_id=UUID(int=n + 1)), r)
               for n, r in enumerate(item.relevances)]  # fmt: skip
    return Pack(tuple(members))


def would_abstain(item: Retrieved, floors: AskFloors, *, reranked: bool | None = None) -> bool:
    """§6.3's test, the product's own function (``es.llm.pack.abstains``), on the item's pack; ``reranked=False``
    reads the path without rerank (the scores are then absent, as they would be)."""
    path = item.reranked if reranked is None else reranked
    pack = _pack(item if path else replace(item, relevances=tuple(None for _ in item.relevances)))
    return abstains(pack, floors, reranked=path, lexical_matches=item.lexical_matches, top_cosine=item.top_cosine)


def floor_values(dev: Sequence[Retrieved], graded_scores: Sequence[float]) -> dict[str, Any]:
    """The three floors from GA's dev items and the graded members' scores, unrounded."""
    if not dev or not graded_scores:
        raise ValueError("the floors read GA's dev items and at least one graded pack member")
    best = [i.best for i in dev]
    cosines = [i.top_cosine for i in dev]
    if any(b is None for b in best) or any(c is None for c in cosines):
        missing = [i.item_id for i in dev if i.best is None or i.top_cosine is None]
        raise ValueError(f"GA dev items with no reranked member or no dense hit: {missing}")
    return {
        "min_rerank_score": min(b for b in best if b is not None),
        "min_dense_cosine": min(c for c in cosines if c is not None),
        "min_pack_score": float(np.percentile(np.asarray(graded_scores, dtype=float), PERCENTILE)),
        "dev_items": len(dev), "graded_members": len(graded_scores),
    }  # fmt: skip


def configured(values: Mapping[str, Any]) -> AskFloors:
    """The values written to ``config/llm.toml``: the abstain floors rounded down (no dev item moves), the trim to the
    nearest."""
    down = 10**PLACES
    return AskFloors(
        min_rerank_score=math.floor(values["min_rerank_score"] * down) / down,
        min_dense_cosine=math.floor(values["min_dense_cosine"] * down) / down,
        min_pack_score=round(values["min_pack_score"], PLACES),
    )


def confirm(items: Sequence[Retrieved], floors: AskFloors) -> dict[str, Any]:
    """False abstains (answerable sets) and true abstains (unanswerable) by set and split, on both of §6.3's paths;
    and how many members the trim would take."""
    out: dict[str, Any] = {}
    for name in (*ANSWERABLE, *UNANSWERABLE):
        for split in ("dev", "test"):
            chosen = [i for i in items if i.set == name and i.split == split]
            if not chosen:
                continue
            rerank = [i.item_id for i in chosen if would_abstain(i, floors, reranked=True)]
            fused = [i.item_id for i in chosen if would_abstain(i, floors, reranked=False)]
            trimmed = sum(len(i.members) - len(trim_tail(_pack(i), floors).members) for i in chosen)
            key = "false_abstains" if name in ANSWERABLE else "true_abstains"
            out[f"{name} {split}"] = {
                "items": len(chosen), "kind": key,
                "with_rerank": {"n": len(rerank), "rate": len(rerank) / len(chosen), "items": rerank},
                "without_rerank": {"n": len(fused), "rate": len(fused) / len(chosen), "items": fused},
                "trimmed_members": trimmed,
            }  # fmt: skip
    return out


def graded_scores(items: Sequence[Retrieved], grades: Mapping[str, Mapping[str, int]],
                  anchors: Mapping[str, Sequence[str]]) -> list[float]:  # fmt: skip
    """The rerank scores of GS-T dev's pack members Opus graded 2 or more and of GA dev's anchors in their packs."""
    out = []
    for item in items:
        if item.split != "dev" or item.set not in ("GS-T", "GA"):
            continue
        good = (
            {k for k, g in grades.get(item.item_id, {}).items() if g >= 2}
            if item.set == "GS-T"
            else set(anchors.get(item.item_id, ()))
        )
        out += [r for k, r in zip(item.members, item.relevances, strict=True) if k in good and r is not None]
    return out


# ---- the step -------------------------------------------------------------------------------------------------------


async def _retrieve_all(args: argparse.Namespace, items: Sequence[Mapping[str, Any]], done: dict[str, Any],
                        save: Callable[[], None]) -> dict[str, int]:  # fmt: skip  # pragma: no cover -- Voyage
    import psycopg  # noqa: PLC0415

    from es.config.search import load_search_settings  # noqa: PLC0415
    from es.llm.builder import read_documents  # noqa: PLC0415
    from es.llm.pack import build_pack  # noqa: PLC0415
    from es.search.ask import retrieve_for_ask  # noqa: PLC0415
    from es.search.pipeline import SearchPipeline, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415
    from es_eval import answerrun, s1  # noqa: PLC0415
    from es_eval.gsm import _Connections  # noqa: PLC0415
    from es_eval.keys import read_environment_file  # noqa: PLC0415
    from es_eval.variants import CachingVoyage  # noqa: PLC0415

    settings = load_search_settings()
    # The rerank floors are read where rerank runs: on, whatever the shipped default (the dense floor is the same).
    settings = replace(settings, rerank=replace(settings.rerank, rerank_enabled=True))
    gate = OptOutGate()
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        opt_out = conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        gate.observe(datetime.fromisoformat(str((opt_out.fetchone() or [""])[0])))
        [watermark] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
    environment = read_environment_file(args.env_file)
    client = CachingVoyage(lambda: s1.voyage_eval_client(environment, gate), args.cache)
    connections = _Connections(args.dsn_api)
    reranker = Reranker(lambda: client, gate=gate, settings=settings.rerank)
    pipeline = SearchPipeline(connections, QueryEmbedder(lambda: client, gate=gate), reranker, settings=settings)
    for item in items:
        if item["item_id"] in done:
            continue
        request = SearchRequest(
            str(item["text"]), mode="hybrid", caller=answerrun._caller("m3.9-floors", item["item_id"])
        )
        found = await retrieve_for_ask(pipeline, connections, request, 6)
        if found.result.watermark != watermark:
            raise RuntimeError(f"{item['item_id']}: read at {found.result.watermark}, not S1's {watermark}")
        async with connections.connection() as conn:
            documents = await read_documents(conn, [c.document_id for c in found.chosen])
            keys = dict(await (await conn.execute(
                "SELECT document_id, url_key FROM listable_documents WHERE document_id = ANY (%s)",
                [[d.document_id for d in documents]])).fetchall())  # fmt: skip
        pack = build_pack(documents, {c.document_id: c.relevance for c in found.chosen})
        done[item["item_id"]] = asdict(Retrieved(
            str(item["item_id"]), str(item["set"]), str(item["split"]), found.result.reranked,
            tuple(str(keys[m.document_id]) for m in pack.members), tuple(m.relevance for m in pack.members),
            found.lexical_matches, found.top_cosine,
        ))  # fmt: skip
        save()
    return {"watermark": int(watermark), **{f"{k}_calls": v for k, v in client.calls.items()},
            **{f"{k}_tokens": v for k, v in client.tokens.items()}}  # fmt: skip


def _read(row: Mapping[str, Any]) -> Retrieved:
    return Retrieved(
        str(row["item_id"]), str(row["set"]), str(row["split"]), bool(row["reranked"]), tuple(row["members"]),
        tuple(row["relevances"]), int(row["lexical_matches"]), row["top_cosine"],
    )  # fmt: skip


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: M3.9's run
    sets = {name: golden.read_golden_file(REPO / "eval" / "golden" / f"{file}.jsonl").items
            for name, file in FILES.items()}  # fmt: skip
    items = [dict(i, set=name) for name, found in sets.items() for i in found if i["split"] in ("dev", "test")]
    path = args.work / RETRIEVED
    done: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def save() -> None:
        path.write_text(json.dumps(done, sort_keys=True) + "\n", encoding="utf-8")

    started = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    this_run = asyncio.run(_retrieve_all(args, items, done, save))
    spent = args.work / "floors-voyage.json"  # every run's Voyage use, summed: a re-run from the cache adds nothing
    before = json.loads(spent.read_text(encoding="utf-8")) if spent.exists() else {}
    voyage = {k: v if k == "watermark" else before.get(k, 0) + v for k, v in this_run.items()}
    spent.write_text(json.dumps(voyage, sort_keys=True) + "\n", encoding="utf-8")
    retrieved = [_read(done[i["item_id"]]) for i in items]
    found = json.loads(args.pools.read_text(encoding="utf-8"))
    pooled = {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                            denied=set(p["denied"]) | set(p.get("unreadable", [])))
              for q, p in found.items()}  # fmt: skip
    judged = gaterun._by_query([row for p in args.opus for row in gaterun.read_labels(p)])
    grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in judged.items()}
    anchors = {str(i["item_id"]): list(i["anchors"]) for i in sets["GA"]}
    values = floor_values([r for r in retrieved if r.set == "GA" and r.split == "dev"],
                          graded_scores(retrieved, grades, anchors))  # fmt: skip
    floors = configured(values)
    report = {
        "banner": golden.BANNER, "what": "the abstain floors (§10.10, §6.3; REQ-D3-16)", "started": started,
        "finished": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "claude_calls": 0,
        "values": values, "configured": asdict(floors), "percentile": PERCENTILE, "places": PLACES,
        "confirmation": confirm(retrieved, floors), "voyage": voyage,
        "items": {name: sum(1 for i in items if i["set"] == name) for name in FILES},
        "rerank_in_calibration": "on (the rerank floors are read where rerank runs)",
        "golden_sha256": {f"{file}.jsonl": searchruns.file_sha256(REPO / "eval" / "golden" / f"{file}.jsonl")
                          for file in FILES.values()},
        "labels_sha256": {p.name: searchruns.file_sha256(p) for p in (args.pools, *args.opus)},
    }  # fmt: skip
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    confirmed = confirm(retrieved, floors)
    print(json.dumps({"configured": asdict(floors), "voyage": voyage,
                      "confirmation": {k: (v["with_rerank"]["n"], v["without_rerank"]["n"], v["items"])
                                       for k, v in confirmed.items()}}, indent=1))  # fmt: skip
    return 0


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"floors": _run}


def add_commands(steps: Any) -> None:
    """The floors' step: Ask's retrieval and pack fill, no Claude call."""
    step = steps.add_parser("floors", help="the abstain floors from retrieval scores (Voyage, no Claude)")
    step.add_argument("--work", type=Path, required=True, help="the step's files, outside git")
    step.add_argument("--dsn", required=True, help="S1 as es_owner")
    step.add_argument("--dsn-api", required=True, help="S1 as es_api")
    step.add_argument("--post-dsn", default=None, help="unused (the runner's common argument)")
    step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
    step.add_argument("--cache", type=Path, required=True, help="Voyage vectors and rerank scores (outside git)")
    step.add_argument("--pools", type=Path, required=True, help="GS-T's pools (copies, denied, unreadable)")
    step.add_argument("--opus", type=Path, nargs="+", required=True, help="Opus's GS-T labels")
    step.add_argument("--out", type=Path, default=REPO / "eval" / "reports" / "m3.9-abstain-floors.json")
