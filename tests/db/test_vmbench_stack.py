"""The benchmark job's plan end to end against the application (spec Part 10 §10.13; Part 05 §5.12.2 "The benchmark
job"; REQ-C2-26; M4c.9, ADR-081). ``es_eval.vmbench.run_plan`` drives the application as production builds it
(``tests.support.ask.ask_world``: admission, metering, the search pipeline and the Ask) over HTTP with one key of an
account on plan ``bench``; Claude and Voyage are the fakes, so nothing here reaches a vendor (I-5). The report it
writes is schema-valid and holds every §10.13 row of the plan; the latencies are this machine's and mean nothing
(§11.4.1: latency on the VM only)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import httpx
from es_eval import vmbench
from es_eval.vmbench import Plan, Query

from es.config.search import load_search_settings
from tests.support.ask import ask_world, reply
from tests.support.database import Database
from tests.support.pipeline import run

_BODY = ("The Lakemont board approved {n} extra sailings a week, a spokesperson said. Riders had asked for a later "
         "evening boat since 2019, and the harbor office expects the timetable to change in March.")  # fmt: skip


def test_one_benchmark_run_through_the_application_writes_a_valid_report(db: Database) -> None:
    world = ask_world(db, {f"d{n}": {"body": _BODY.format(n=n)} for n in range(1, 14)})
    shipped = load_search_settings().rerank
    assert shipped.rerank_enabled is True  # the shipped setting since M4c.7c (ADR-097); the job refuses it (ADR-081)
    world.app.state.es.services.pipeline.reranker.settings = replace(shipped, rerank_enabled=False)
    with db.connect() as conn:
        conn.execute("UPDATE accounts SET plan = 'bench' WHERE account_id = %s", [world.account])
    for _ in range(2):
        world.claude.replies.append(reply("The board approved extra sailings. [D1]"))
    queries = [Query("GS-T", "gst-1", "Lakemont harbor ferry timetable"), Query("GS-T", "gst-2", "evening boat"),
               Query("GS-K", "gsk-1", "Lakemont harbor ferry timetable changed"), Query("GS-K", "gsk-2", "sailings"),
               Query("broad", "broad-1", "harbor ferry")]  # fmt: skip
    asks = [Query("GA", "ga-1", "Lakemont harbor ferry timetable changed?"), Query("GA", "ga-2", "More sailings?")]
    plan = Plan(queries, asks, concurrency=(1, 2), corpus_documents=13)

    async def body() -> Any:
        transport = httpx.ASGITransport(app=world.app, client=("testclient", 50000))  # as tests.support.api.client
        headers = {"Authorization": f"Bearer {world.key}"}
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers) as client:
            return await vmbench.run_plan(client, plan, public=client)

    result = run(body())
    report = vmbench.build_report(result, plan, generated_at="2026-01-31T00:00:00Z")
    assert vmbench.validate(report) == []

    rows = {(r["bench"], r["set"], r["mode"], r["pass"], r["concurrency"], r["via"]): r for r in report["rows"]}
    for n in ("first", "warm-1", "warm-2"):
        for c in (1,) if n == "first" else (1, 2):
            for s in ("GS-T", "GS-K"):
                for mode in ("semantic", "hybrid", "lexical"):
                    assert rows["search", s, mode, n, c, "loopback"]["outcomes"]["ok"] == 2, (s, mode, n, c)
            for mode in ("hybrid", "lexical"):
                assert rows["search", "broad", mode, n, c, "loopback"]["n"] == 1
            assert rows["page2", "GS-T", "hybrid", n, c, "loopback"]["outcomes"]["ok"] == 2  # 13 documents: 2 pages
            for bench in ("similar", "document"):
                assert rows[bench, "seeds", bench, n, c, "loopback"]["outcomes"]["ok"] == len(result.seeds)
    assert len(result.seeds) >= 1
    assert not any(k[2] == "hybrid+rerank" for k in rows)  # the reranked pass is not run (ADR-081)
    assert report["voyage"]["rerank"]["not_run"] == vmbench.RERANK_NOT_RUN and report["voyage"]["query_embedding"]["n"]
    assert rows["search", "GS-T", "lexical", "warm-public", 1, "public"]["n"] == 2
    assert [a["outcome"] for a in result.asks] == ["ok", "ok"]
    assert all(a["first_sentence_ms"] is not None for a in result.asks)
    assert report["ask"]["first_sentence"]["n"] == 2

    # What it made: through the service only, and the service's vendors are the fakes.
    assert report["calls"]["ask"] == 2 and report["calls"]["search"] > 0
    assert len(world.claude.bodies()) == 2
    assert world.embed.calls and not world.rerank.calls  # a deployment with rerank_enabled = false: no rerank call
    assert {g["leg"] for g in report["graduation"]} == {"dense", "lexical"}
    assert report["graduation_tickets"] == []  # 13 documents, no BM25 reading
