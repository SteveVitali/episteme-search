"""GS-M's labels (D-M2.1-1; Part 10 §10.7 "GS-M similar", §10.9's "Similar documents" row; REQ-D3-15; M3.9, ADR-058).

For each of GS-M's 30 seeds, the judged documents are the union of two top 10s on S1 at its watermark:

- EP-04's, from the product's §5.8 code (``gsm.run_seeds``);
- the **headline-lexical variant**'s: the product's ``lexical`` search for the seed's headline, with the seed's
  syndication group (or the seed alone) left out, as §5.8 leaves it out.

Luna grades the union with ``rel-1`` (§10.14 line 2; ADR-057 decision 8): the seed's headline and description are
the item's query, and what counts as relevant is coverage of the same story. Luna failed its calibration (M1.9,
ADR-036), so these labels are provisional, as the report says; Luna labels no gate input, and §10.9's GS-M row is a
revisit trigger, not a gate. The labels and the variant's lists stay outside git; ``es-eval gsm --labels --variant``
scores them into the report."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es_eval import gsm

__all__ = ["LABELER", "RUN_STEPS", "add_commands", "seed_item", "variant_lists"]

LABELER: Final = "judge:gpt-6-luna@rel-1 (provisional: Luna failed calibration, §10.8)"
NARRATIVE: Final = (
    "a document about the same news story or event as the seed article quoted above (the same subject, from any "
    "outlet); a related but different story is a 1"
)
_SEED_ROWS = """
SELECT url_key, document_id, syndication_group_id, title, publisher_description
  FROM listable_documents WHERE url_key = ANY (%s)
"""
_GROUP_KEYS = "SELECT url_key FROM listable_documents WHERE syndication_group_id = %s"


def seed_item(url_key: str, headline: str, description: str | None) -> dict[str, Any]:
    """The judge's item for a seed: its headline and description are the query."""
    text = f"Articles like this one: {headline}" + (f" ({description})" if description else "")
    return {"item_id": url_key, "text": text, "narrative": NARRATIVE, "tags": []}


def variant_lists(found: Mapping[str, Sequence[str]], excluded: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Each seed's variant top 10: its headline's lexical results without the seed's own group."""
    return {seed: [k for k in keys if k not in set(excluded.get(seed, ()))][: gsm.TOP] for seed, keys in found.items()}


async def _variant(
    dsn: str, seeds: Mapping[str, tuple[str, Sequence[str]]]
) -> dict[str, list[str]]:  # pragma: no cover
    import psycopg  # noqa: PLC0415

    from es.config.search import load_search_settings  # noqa: PLC0415
    from es.search.pipeline import SearchPipeline, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415

    def refuse() -> Any:
        raise RuntimeError("the lexical variant makes no Voyage call")

    settings = load_search_settings()
    connections = gsm._Connections(dsn)
    pipeline = SearchPipeline(connections, QueryEmbedder(refuse), Reranker(refuse, settings=settings.rerank),
                              settings=settings)  # fmt: skip
    found: dict[str, list[str]] = {}
    for seed, (headline, _excluded) in seeds.items():
        result = await pipeline.search(SearchRequest(headline, mode="lexical"))
        if result.served != "lexical":
            raise RuntimeError(f"{seed}: served {result.served}, not lexical")
        ids = [item.document_id for item in result.items[: gsm.TOP + 20]]
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            keys: dict[UUID, str] = dict(await (await conn.execute(gsm._KEYS, [ids])).fetchall())
        found[seed] = [keys[i] for i in ids if i in keys]
    return variant_lists(found, {seed: excluded for seed, (_h, excluded) in seeds.items()})


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Luna: M3.9's run
    import psycopg  # noqa: PLC0415

    from es_eval import answerpass, judges, pools, reference, searchruns, spend  # noqa: PLC0415
    from es_eval.audit import Purpose, read_documents  # noqa: PLC0415
    from es_eval.gaterun import JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, LUNA, _prompt  # noqa: PLC0415
    from es_eval.keys import read_environment_file  # noqa: PLC0415
    from es_eval.spend import PlannedCall  # noqa: PLC0415

    record = json.loads(args.seeds.read_text(encoding="utf-8"))
    reference._outside_git(args.work)
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        rows = conn.execute(_SEED_ROWS, [[s["url_key"] for s in record["seeds"]]]).fetchall()
        [watermark] = conn.execute("SELECT seq FROM ingest_clock").fetchone() or (0,)
        group = {r[0]: ([k for (k,) in conn.execute(_GROUP_KEYS, [r[2]]).fetchall()] if r[2] else [r[0]]) for r in rows}
    if watermark != record["watermark"]:
        raise SystemExit(f"S1 is at {watermark}, the seeds at {record['watermark']}")
    items = {r[0]: seed_item(r[0], r[3], r[4]) for r in rows}
    ranked, _counts = asyncio.run(gsm.run_seeds(args.dsn, record["seeds"]))
    base = {seed: [k for k, _s in got] for seed, got in ranked.items() if isinstance(got, list)}
    variant = asyncio.run(_variant(args.dsn, {r[0]: (r[3], [*group[r[0]], r[0]]) for r in rows}))
    (args.work / "gsm-variant.json").write_text(json.dumps(variant, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    pooled = {s: pools.Pool(s, judge=list(dict.fromkeys([*base.get(s, []), *variant.get(s, [])])), copies={},
                            denied=set()) for s in items}  # fmt: skip
    grades_path = args.work / "gsm-grades.jsonl"
    done = gsm_grades(grades_path)
    environment = read_environment_file(args.env_file)
    prompt, rounds = _prompt(), []

    with psycopg.connect(args.dsn, autocommit=True) as conn:

        def read_views(wanted: Any) -> dict[str, Any]:
            ids: dict[str, UUID] = {str(k): i for k, i in conn.execute(
                "SELECT url_key, document_id FROM listable_documents WHERE url_key = ANY (%s)", [list(wanted)]
            ).fetchall()}  # fmt: skip
            views = read_documents(conn, list(ids.values()), watermark, Purpose.RELEVANCE)
            by_id = {i: k for k, i in ids.items()}
            return {by_id[i]: view for i, view in views.items()}

        def open_judge(n: int) -> judges.JudgeSession:
            rounds.append(n)
            plan = PlannedCall("2", "openai", LUNA, JUDGE_MAX_INPUT, JUDGE_MAX_OUTPUT, count=n, batch=True)
            answerpass.within_two([plan], spend.read_prices(), spend.SpendLedger())  # the operator's go first
            return judges.open_session(
                run_id=f"m3.9-p2-gsm-r{len(rounds)}-{clock.now():%H%M%S}", role="relevance", prompt=prompt,
                schema_name="relevance_grades", schema=searchruns.JUDGE_SCHEMA, plan=plan,
                connect=lambda: judges.openai_transport(environment), watermark=watermark, clock=clock,
                # Luna has no passing record (§10.8 "Luna fails"): as for M1.9's tuning pools (``commands._judge``), the
                # session opens without one, on the operator's go for ADR-057's line 2, and its labels are provisional
                calibrating=True,
            )  # fmt: skip

        def save(judged: searchruns.Judged) -> None:
            rows_ = [{"query_id": q, "url_key": k, "grade": g} for q, by_k in sorted(judged.grades.items())
                     for k, g in sorted(by_k.items())]  # fmt: skip
            searchruns.write_jsonl(grades_path, rows_)

        judged = searchruns.judge_pools(items, pooled, read_views, open_judge, seed=args.seed, done=done, save=save)
    save(judged)
    labels = {"labelers": [LABELER], "grades": gsm_grades(grades_path), "sessions": judged.sessions,
              "unreadable": judged.unreadable, "failed_calls": judged.failed_calls}  # fmt: skip
    (args.work / "gsm-labels.json").write_text(json.dumps(labels, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    pairs = sum(len(p.judge) for p in pooled.values())
    print(f"gsm-label: {len(items)} seeds, {pairs} pairs; failed calls {judged.failed_calls}; "
          f"unreadable {sum(map(len, judged.unreadable.values()))}")  # fmt: skip
    return 0 if not judged.failed_calls else 1


def gsm_grades(path: Path) -> dict[str, dict[str, int]]:
    """The grades kept so far, by seed."""
    if not path.exists():
        return {}
    out: dict[str, dict[str, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out.setdefault(str(row["query_id"]), {})[str(row["url_key"])] = int(row["grade"])
    return out


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"gsm-label": _run}


def add_commands(steps: Any) -> None:
    """GS-M's labelling step (Luna, line 2)."""
    step = steps.add_parser("gsm-label", help="GS-M's top 10 and its headline-lexical variant judged by Luna (paid)")
    step.add_argument("--work", type=Path, required=True, help="the step's files, outside git")
    step.add_argument("--dsn", required=True, help="S1 as es_owner")
    step.add_argument("--dsn-api", default=None, help="unused (the runner's common argument)")
    step.add_argument("--post-dsn", default=None, help="unused (the runner's common argument)")
    step.add_argument("--env-file", type=Path, required=True, help="the operator's evaluation environment file")
    step.add_argument("--seeds", type=Path, default=gsm.SEEDS)
    step.add_argument("--seed", type=int, default=20261221)
