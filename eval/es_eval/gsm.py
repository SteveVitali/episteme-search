"""GS-M: similar documents on S1 (spec Part 10 §10.7 "GS-M similar", §10.9's "Similar documents" row; REQ-D3-15;
M2.1 AC10, AC11).

``es-eval gsm`` runs the product's §5.8 code (``es.search.SimilarDocuments``, EP-04's steps 1 to 3) for each of
GS-M's 30 seeds (``eval/reports/m1.9-gs-m-seeds.json``) on the S1 database at a pinned, clean commit, and writes the
report: per seed its split, scope and the top 10 as ``url_key`` and score; P@5 (grade >= 2), nDCG@10 and
``judged@10`` over the labelled seeds by split; §10.9's revisit verdict; the labelers and versions; and the
"model-labelled, not human-validated" banner (REQ-F3-08's rule). It holds no article text, title or headline
(REQ-D3-02's rule), only ``url_key``s and numbers.

The labels (``--labels``) are the judged top 10 of each seed, ``{"labelers": [...], "grades": {seed url_key:
{url_key: grade}}}``. Without them (M2.1: the labelling run is M3.9's, D-M2.1-1) every metric is null, ``judged@10``
is 0 and the verdict reads ``undecided: unlabelled``. The run makes no vendor call: the anchors' vectors are stored,
and nothing here imports a vendor client. It checks that S1's ``spend_calls`` and ``eval/ledger.jsonl`` gained no
row and records both counts.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from es.clock import Clock
from es.ids import url_key_hash
from es.search.similar import AnchorNotFoundError, NoEmbeddingError, SimilarDocuments, SimilarRequest
from es_eval import golden, metrics, s1, spend

__all__ = [
    "BANNER",
    "REOPEN_P5",
    "RUN_STEPS",
    "add_commands",
    "render",
    "report",
    "run_seeds",
    "verdict",
]

REPO = Path(__file__).resolve().parents[2]
SEEDS = REPO / "eval" / "reports" / "m1.9-gs-m-seeds.json"
REPORT = REPO / "eval" / "reports" / "m2.1-gs-m.json"
BANNER = golden.BANNER
TOP = 10
REOPEN_P5 = 0.6  # §10.9: P@5 (grade >= 2) below 0.6 reopens §5.8
VARIANT_MARGIN = 0.05  # §10.9: a headline-lexical variant winning by >= 0.05 nDCG@10 reopens §5.8
SPLITS = ("dev", "test", "reserve")

type AsyncConn = psycopg.AsyncConnection[Any]
type Ranked = list[tuple[str, float]]


class _Connections:
    """``es.search.pipeline.Connections`` over one fresh autocommit connection a call (no second one is needed)."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConn]:
        async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            yield conn

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:  # pragma: no cover -- §5.8 takes one connection
        yield None


_BY_KEY = "SELECT document_id FROM listable_documents WHERE url_key_hash = %s"
_KEYS = "SELECT document_id, url_key FROM listable_documents WHERE document_id = ANY (%s::uuid[])"
_WATERMARK = "SELECT seq FROM ingest_clock"
_SPEND = "SELECT count(*) FROM spend_calls"


async def run_seeds(dsn: str, seeds: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Ranked | str], dict[str, int]]:
    """Each seed's top 10 as ``(url_key, score)`` (or the reason it has none: ``not-listable``, ``no-embedding``),
    and the database's counts around the run (watermark, ``spend_calls`` rows before and after)."""
    similar = SimilarDocuments(_Connections(dsn))
    found: dict[str, Ranked | str] = {}
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        spend_before = (await (await conn.execute(_SPEND)).fetchone() or (0,))[0]
        watermark = (await (await conn.execute(_WATERMARK)).fetchone() or (0,))[0]
        for seed in seeds:
            key = seed["url_key"]
            row = await (await conn.execute(_BY_KEY, [url_key_hash(key)])).fetchone()
            if row is None:
                found[key] = "not-listable"
                continue
            try:
                result = await similar.find(SimilarRequest(row[0]))
            except AnchorNotFoundError:
                found[key] = "not-listable"
                continue
            except NoEmbeddingError:
                found[key] = "no-embedding"
                continue
            top = result.items[:TOP]
            ids: list[UUID] = [item.document_id for item in top]
            keys: dict[UUID, str] = {r[0]: r[1] for r in await (await conn.execute(_KEYS, [ids])).fetchall()}
            found[key] = [(keys[item.document_id], round(item.score, 4)) for item in top if item.document_id in keys]
        spend_after = (await (await conn.execute(_SPEND)).fetchone() or (0,))[0]
    return found, {"watermark": int(watermark), "spend_calls_before": spend_before, "spend_calls_after": spend_after}


def verdict(p5: float | None, variant_margin: float | None = None) -> str:
    """§10.9's similar-documents row: reopen §5.8 when P@5 < 0.6 or a headline-lexical variant wins by >= 0.05
    nDCG@10; undecided with no labels."""
    if p5 is None:
        return "undecided: unlabelled"
    if p5 < REOPEN_P5:
        return "reopen §5.8: P@5 below 0.6"
    if variant_margin is not None and variant_margin >= VARIANT_MARGIN:
        return "reopen §5.8: a headline-lexical variant wins by >= 0.05 nDCG@10"
    return "keep §5.8"


@dataclass
class _Split:
    n: int = 0
    labelled: int = 0
    p5: list[float] = field(default_factory=list)
    ndcg: list[float] = field(default_factory=list)
    judged: list[float] = field(default_factory=list)


def _mean(values: Sequence[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _variant(
    gate: Sequence[Mapping[str, Any]], variant: Mapping[str, Sequence[str]] | None,
    grades: Mapping[str, Mapping[str, int]],
) -> dict[str, Any] | None:  # fmt: skip
    """The headline-lexical variant against EP-04 on the labelled dev + test seeds: mean nDCG@10 of each, the margin
    (variant minus EP-04) and the variant's judged@10."""
    if variant is None or not gate:
        return None
    seeds = [r["url_key"] for r in gate]
    ndcg = [metrics.ndcg_at_10(list(variant.get(s, ())), grades[s]) for s in seeds]
    judged = [metrics.judged_at_10(list(variant.get(s, ())), grades[s]) for s in seeds]
    base = _mean([r["ndcg10"] for r in gate])
    mine = _mean(ndcg)
    return {"seeds": len(seeds), "ndcg10": mine, "ep04_ndcg10": base, "judged10": _mean(judged),
            "margin": None if mine is None or base is None else round(mine - base, 4),
            "what": "the product's lexical search for the seed's headline, the seed's group left out"}  # fmt: skip


def report(
    seeds: Sequence[Mapping[str, Any]],
    ranked: Mapping[str, Ranked | str],
    labels: Mapping[str, Any] | None,
    pins: Mapping[str, Any],
    variant: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """The GS-M report (no article text): per seed and per split, with the verdict on dev + test. ``variant`` holds
    the headline-lexical variant's top 10 of each seed (M3.9, ``es_eval.gsmlabel``), scored on the same labels."""
    grades: Mapping[str, Mapping[str, int]] = (labels or {}).get("grades", {})
    rows: list[dict[str, Any]] = []
    by_split = {s: _Split() for s in SPLITS}
    for seed in seeds:
        key, split = seed["url_key"], seed["split"]
        served = ranked.get(key, "not-run")
        keys = [k for k, _ in served] if isinstance(served, list) else []
        graded = grades.get(key)
        row: dict[str, Any] = {"url_key": key, "split": split, "scope": seed["scope"], "topic": seed["topic"]}
        row["top10"] = served if isinstance(served, str) else [{"url_key": k, "score": s} for k, s in served]
        row["p5"] = row["ndcg10"] = None
        row["judged10"] = metrics.judged_at_10(keys, graded) if graded is not None else 0.0
        stats = by_split[split]
        stats.n += 1
        if graded is not None and isinstance(served, list):
            row["p5"], row["ndcg10"] = metrics.precision_at_5(keys, graded), metrics.ndcg_at_10(keys, graded)
            stats.labelled += 1
            stats.p5.append(row["p5"])
            stats.ndcg.append(row["ndcg10"])
        stats.judged.append(row["judged10"])
        rows.append(row)
    splits = {
        s: {"n": v.n, "labelled": v.labelled, "p5": _mean(v.p5), "ndcg10": _mean(v.ndcg), "judged10": _mean(v.judged)}
        for s, v in by_split.items()
    }
    gate = [r for r in rows if r["split"] in ("dev", "test") and r["p5"] is not None]
    p5 = _mean([r["p5"] for r in gate])
    compared = _variant(gate, variant, grades)
    return {
        "banner": BANNER,
        "set": "GS-M",
        "rule": "§10.9 Similar documents: P@5 (grade >= 2) < 0.6, or a headline-lexical variant winning by >= 0.05 "
        "nDCG@10, reopens §5.8",
        "verdict": verdict(p5, None if compared is None else compared["margin"]),
        "p5_dev_test": p5,
        "ndcg10_dev_test": _mean([r["ndcg10"] for r in gate]),
        "n": len(rows),
        "n_labelled": sum(v.labelled for v in by_split.values()),
        "splits": splits,
        "labelers": list((labels or {}).get("labelers", [])) or "none",
        "headline_lexical_variant": compared
        if compared is not None
        else "not run: no labels to compare it on (M3.9 runs it with the labels)",
        "gap": None
        if labels
        else "GS-M has no labels: the judged top 10 of each seed is M3.9's labelling run "
        "(D-M2.1-1); every metric is null and judged@10 is 0",
        "pins": dict(pins),
        "seeds": rows,
    }


def _f(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def render(rep: Mapping[str, Any]) -> str:
    """The report as Markdown: the banner first, numbers and url_keys only."""
    pins = rep["pins"]
    lines = [
        f"# GS-M similar documents ({rep['banner']})",
        "",
        f"> {rep['banner']}",
        "",
        f"- Rule: {rep['rule']}.",
        f"- **Verdict: {rep['verdict']}.**",
        f"- P@5 (grade >= 2), dev + test: {_f(rep['p5_dev_test'])}; nDCG@10: {_f(rep['ndcg10_dev_test'])}.",
        f"- n: {rep['n']} seeds, {rep['n_labelled']} labelled. Labelers: {rep['labelers']}.",
        f"- Headline-lexical variant: {rep['headline_lexical_variant']}.",
    ]
    if rep["gap"]:
        lines.append(f"- **Gap:** {rep['gap']}.")
    lines += [
        f"- Pins: commit `{pins['commit']}`; S1 manifest `{pins['manifest_sha256']}`; watermark {pins['watermark']} "
        f"(the seeds' draw: {pins.get('seeds_watermark')}; the same: {pins.get('watermark_matches_seeds')}); "
        f"dense settings {pins['dense']}.",
        f"- Paid calls: {pins['paid_calls']} (S1 `spend_calls` {pins['spend_calls_before']} → "
        f"{pins['spend_calls_after']}; `eval/ledger.jsonl` {pins['ledger_rows_before']} → "
        f"{pins['ledger_rows_after']}).",
        "",
        "| split | n | labelled | P@5 | nDCG@10 | judged@10 |",
        "|---|---|---|---|---|---|",
    ]
    for split, v in rep["splits"].items():
        lines.append(f"| {split} | {v['n']} | {v['labelled']} | {_f(v['p5'])} | {_f(v['ndcg10'])} | "
                     f"{_f(v['judged10'])} |")  # fmt: skip
    lines += ["", "| seed url_key | split | served | top score | P@5 | nDCG@10 |", "|---|---|---|---|---|---|"]
    for row in rep["seeds"]:
        top = row["top10"]
        served, best = (len(top), _f(top[0]["score"]) if top else "n/a") if isinstance(top, list) else (top, "n/a")
        lines.append(f"| `{row['url_key']}` | {row['split']} | {served} | {best} | {_f(row['p5'])} | "
                     f"{_f(row['ndcg10'])} |")  # fmt: skip
    return "\n".join(lines) + "\n"


def _ledger_rows() -> int:
    path = spend.LEDGER_FILE
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _gsm(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads S1: M2.1's run
    from es.config.search import load_search_settings  # noqa: PLC0415

    commit = s1.current_commit(REPO)
    record = json.loads(args.seeds.read_text(encoding="utf-8"))
    labels = json.loads(args.labels.read_text(encoding="utf-8")) if args.labels else None
    variant = json.loads(args.variant.read_text(encoding="utf-8")) if args.variant else None
    ledger_before = _ledger_rows()
    ranked, counts = asyncio.run(run_seeds(args.dsn, record["seeds"]))
    ledger_after = _ledger_rows()
    paid = (counts["spend_calls_after"] - counts["spend_calls_before"]) + (ledger_after - ledger_before)
    dense = load_search_settings().dense
    pins = {
        "commit": commit, "manifest_sha256": record["manifest_sha256"], "seed": record["seed"],
        "seeds_watermark": record.get("watermark"), "watermark": counts["watermark"],
        "watermark_matches_seeds": counts["watermark"] == record.get("watermark"),
        "dense": {"candidates": dense.candidates},
        "spend_calls_before": counts["spend_calls_before"], "spend_calls_after": counts["spend_calls_after"],
        "ledger_rows_before": ledger_before, "ledger_rows_after": ledger_after, "paid_calls": paid,
    }  # fmt: skip
    rep = report(record["seeds"], ranked, labels, pins, variant)
    args.report.write_text(json.dumps(rep, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    args.report.with_suffix(".md").write_text(render(rep), encoding="utf-8")
    print(f"gsm: {rep['n']} seed(s), {rep['n_labelled']} labelled; verdict {rep['verdict']}; paid calls {paid}")
    if rep["gap"]:
        print(f"gsm: gap: {rep['gap']}")
    return 1 if paid else 0


RUN_STEPS = {"gsm": _gsm}


def add_commands(commands: Any) -> None:
    gsm = commands.add_parser("gsm", help="GS-M: EP-04's similar documents on S1, P@5 and nDCG@10 (no vendor; M2.1)")
    gsm.add_argument("--dsn", required=True, help="the S1 database")
    gsm.add_argument("--seeds", type=Path, default=SEEDS)
    gsm.add_argument("--labels", type=Path, default=None, help="the judged top 10 of each seed (M3.9)")
    gsm.add_argument("--variant", type=Path, default=None, help="the headline-lexical variant's top 10s (M3.9)")
    gsm.add_argument("--report", type=Path, default=REPORT)
