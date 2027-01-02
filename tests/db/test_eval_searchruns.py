"""M1.9 pass 2's pools on S1 (``es_eval.searchruns``; spec Part 10 §10.8 "Pools and grades", §10.9 rho; REQ-D3-06;
ADR-034).

The six runs are configurations of the product's pipeline: every run but ``production`` holds recency neutral, and the
rerank flag is the run's. ``dense_exact`` is the exact cosine scan with no candidate stage: it matches a numpy brute
force over every stored vector under the same filters. Luna judges each pooled document once, 10 a call, in Batch;
a call that does not grade each of its documents exactly once goes again in the next round, a document the audit will
not read is never sent, grades already paid for are not sent again, and the grades are saved after every round,
including one that failed. Synthetic text (I-6); fakes only.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import psycopg
import pytest
from es_eval import audit, pools, searchruns, spend, vendors
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import Prompt
from es_eval.judges import BatchFailedError, open_session
from es_eval.spend import PlannedCall, SpendLedger

from es.config.search import SearchSettings
from es.search.lexical import LexicalFilters
from es.search.query_embedding import QueryVector
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, store
from tests.db.test_dense_leg import assert_matches, build, reference, unit
from tests.support.database import Database
from tests.support.eval_record import write_passing_record
from tests.support.pipeline import run
from tests.support.search import as_api, search_services

type Conn = psycopg.Connection[Any]

FILLER = "The council met on Tuesday and spoke with residents for about an hour about the bridge and the river."


def test_every_run_but_production_holds_recency_neutral_and_takes_its_rerank_flag() -> None:
    shipped = SearchSettings()
    got = {name: searchruns.settings_for(spec, shipped) for name, spec in searchruns.RUN_PLAN.items()}
    assert tuple(searchruns.RUN_PLAN) == (*pools.RUNS, pools.UNCOLLAPSED)
    assert got["production"] == shipped  # the shipped configuration, recency and rerank flag as they are
    assert all(s.recency.recency_floor == 1.0 for name, s in got.items() if name != "production")
    assert {name: s.rerank.rerank_enabled for name, s in got.items() if name != "production"} == {
        "lexical": False, "dense_exact": False, "hybrid": False, "hybrid_rerank": True, "uncollapsed": False,
    }  # fmt: skip
    plan = searchruns.RUN_PLAN
    assert plan["dense_exact"].exact and plan["dense_exact"].mode == "semantic" and not plan["uncollapsed"].collapse
    assert all(spec.collapse for name, spec in plan.items() if name != "uncollapsed")


@pytest.mark.parametrize("ai_eligible", [False, True])
def test_the_exact_dense_leg_is_the_brute_force_scan_with_no_candidate_stage(
    conn: Conn, db: Database, ai_eligible: bool
) -> None:
    corpus = build(conn, 31)
    gen = np.random.default_rng(7)
    everything = len(corpus.rows)  # C as large as the corpus: no candidate stage
    for q in (unit(gen), unit(gen)):
        f = LexicalFilters(corpus.window_start, corpus.now - timedelta(hours=60), corpus.now - timedelta(hours=5),
                           None, (corpus.outlets[0],), ai_eligible)  # fmt: skip

        async def body(q: np.ndarray = q, f: LexicalFilters = f) -> Any:
            async with await connect(db.dsn) as aconn:
                return await searchruns.ExactDenseRetriever().retrieve(aconn, QueryVector(1, q), f, active_space_id=1)

        result = run(body())
        expected, _rescored = reference(corpus, q, f, everything)
        trace = result.trace
        assert trace is not None and trace.step == "dense.exact"
        exact = replace(result, trace=replace(trace, step="dense.rescore", candidates=everything,
                                              rescored=len(expected)))  # fmt: skip
        assert_matches(exact, (expected, len(expected)), everything)  # exactly the brute force's documents and order

        async def other_space(q: np.ndarray = q, f: LexicalFilters = f) -> Any:
            async with await connect(db.dsn) as aconn:
                return await searchruns.ExactDenseRetriever().retrieve(aconn, QueryVector(2, q), f, active_space_id=1)

        assert run(other_space()).hits == ()  # a vector of another space reads nothing


def test_the_runs_read_one_watermark_and_return_url_keys_per_run(
    db: Any, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(searchruns, "_URL_KEY_CHUNK", 2)  # 5 ids map in 3 chunks (S1's 18,000 outlast one statement)
    when = conn.execute("SELECT now() - interval '2 days'").fetchone()
    assert when is not None
    source = outlet(conn, "river.example")
    store(conn, source, [Doc(f"Bridge repairs {n}", when[0], f"bridge {FILLER} {n}", url_key=f"river.example/b/{n}")
                         for n in range(5)])  # fmt: skip
    services = search_services(db.dsn)
    built: list[tuple[float, bool, bool]] = []

    def factory(_connections: Any, settings: Any, cache: Any, spec: searchruns.RunSpec) -> Any:
        built.append((settings.recency.recency_floor, settings.rerank.rerank_enabled, spec.exact))
        assert cache is not None  # one vector a query, shared by every run
        return services.pipeline

    lexical_only = {name: replace(spec, mode="lexical") for name, spec in searchruns.RUN_PLAN.items()}
    runs = searchruns.run_queries(as_api(db.dsn), [("gs-t-1", "bridge repairs")], factory, SearchSettings(),
                                  lexical_only)  # fmt: skip
    assert len(built) == 6 and built[1][2] and built[4][0] == SearchSettings().recency.recency_floor
    assert set(runs.ranked) == set(searchruns.RUN_PLAN) and len(runs.watermarks) == 1
    assert sorted(runs.ranked["lexical"]["gs-t-1"]) == [f"river.example/b/{n}" for n in range(5)]  # url_keys, no ids
    assert runs.served["lexical"] == {"lexical": 1}


def test_a_degraded_search_stops_the_runs_and_is_never_kept_as_the_runs_list(db: Any, conn: Conn) -> None:
    """OPEN FINDINGS 2027-01-01T10:03:49Z: a hybrid search answered by the lexical leg alone (no vector) stops the
    runs, named; nothing is returned for the gates to read."""
    when = conn.execute("SELECT now() - interval '2 days'").fetchone()
    assert when is not None
    source = outlet(conn, "river.example")
    store(conn, source, [Doc("Bridge repairs", when[0], f"bridge {FILLER}", url_key="river.example/b/0")])
    services = search_services(db.dsn)

    class NoVector:  # the pipeline, as a search whose embedding failed serves it: lexical only
        async def search(self, request: Any) -> Any:
            return await services.pipeline.search(replace(request, mode="lexical"))

    plan = {"hybrid": searchruns.RUN_PLAN["hybrid"]}
    with pytest.raises(searchruns.DegradedSearchError, match=r"hybrid: query gs-t-1 served lexical"):
        searchruns.run_queries(as_api(db.dsn), [("gs-t-1", "bridge repairs")], lambda *_: NoVector(), SearchSettings(),
                               plan)  # fmt: skip


# ---- Luna's judgments --------------------------------------------------------------------------------------------


def _view(n: int, words: int = 900) -> audit.DocumentView:
    body = " ".join(f"w{i}" for i in range(words))
    view = audit.DocumentView(uuid4(), False, "River", datetime(2026, 11, 11, tzinfo=UTC), f"Story {n}", None, body,
                              7, "")  # fmt: skip
    return replace(view, digest=audit._view_digest(view), _seal=audit._SEAL)


_DOC = re.compile(r"\[document ([0-9a-f-]{36})\]")


def test_luna_grades_each_pooled_document_once_retries_a_bad_call_and_never_reads_the_unreadable(
    tmp_path: Path,
) -> None:
    views = {f"river.example/{q}/{n}": _view(n) for q in ("a", "b") for n in range(12)}
    items = {"gs-t-a": {"item_id": "gs-t-a", "text": "bridge", "narrative": "the bridge", "tags": ["deep-detail"]},
             "gs-t-b": {"item_id": "gs-t-b", "text": "river", "narrative": "the river", "tags": []}}  # fmt: skip
    pooled = {q: pools.Pool(f"gs-t-{q}", judge=[f"river.example/{q}/{n}" for n in range(12)]) for q in ("a", "b")}
    pooled = {f"gs-t-{q}": p for q, p in pooled.items()}
    unreadable = "river.example/b/11"  # denied or rights-restricted: the audit will not read it
    asked: list[list[str]] = []

    def read_views(keys: Any) -> dict[str, audit.DocumentView]:
        asked.append(list(keys))
        return {k: views[k] for k in keys if k != unreadable}

    sent: list[int] = []

    def answer(body: Any) -> dict[str, Any]:
        ids = _DOC.findall(body["input"])
        sent.append(len(ids))
        if len(sent) == 1:  # the first call grades one document too few: it goes again in the next round
            ids = ids[1:]
        return {"grades": [{"document_id": i, "grade": int(i[-1], 16) % 4} for i in ids]}

    fake = FakeOpenAI(returned="gpt-6-luna", answer=answer)
    record = write_passing_record(tmp_path)
    opened: list[int] = []

    def open_judge(n: int) -> Any:
        opened.append(n)
        return open_session(
            run_id=f"t-judge-r{len(opened)}", role="relevance", prompt=Prompt("rel-1", "Grade."),
            schema_name="relevance_grades", schema=searchruns.JUDGE_SCHEMA,
            plan=PlannedCall("2", "openai", "gpt-6-luna", 45_000, 6_000, count=n, batch=True), connect=lambda: fake,
            record=vendors.load_record(record), ledger=SpendLedger(tmp_path / "ledger.jsonl"),
            prices=spend.read_prices(record), calibrating=True,
        )  # fmt: skip

    saved: list[int] = []
    judged = searchruns.judge_pools(items, pooled, read_views, open_judge, seed=3,
                                    save=lambda j: saved.append(sum(map(len, j.grades.values()))))  # fmt: skip
    assert opened == [4, 1]  # 12 + 11 readable documents in calls of 10: 2 + 2 calls; one went again
    assert sum(map(len, judged.grades.values())) == 23 and judged.failed_calls == 0
    assert judged.unreadable == {"gs-t-b": [unreadable]} and unreadable not in judged.grades["gs-t-b"]
    assert str(views[unreadable].document_id) not in str(fake.requests)  # never sent
    assert str(views["river.example/b/10"].document_id) in str(fake.requests)  # its readable neighbour was
    assert all(g in (0, 1, 2, 3) for grades in judged.grades.values() for g in grades.values())
    assert saved[-1] == 23 and len(saved) == 2  # saved after each round
    deep = [r["input"] for r in fake.requests if "bridge" in r["input"]]
    assert all("w899" in text for text in deep)  # a deep-detail query's view runs to 2,000 words
    assert all("w899" not in r["input"] and "w599" in r["input"] for r in fake.requests if "river\n" in r["input"])
    assert all(r["store"] is False and r["reasoning"]["effort"] == "low" for r in fake.requests)
    assert max(sent) <= pools.CALL_SIZE

    again = searchruns.judge_pools(items, pooled, read_views, open_judge, seed=3, done=judged.grades)
    assert opened == [4, 1] and again.grades == judged.grades  # nothing left to judge: no session, no call

    fake.batch_end, fake.answered = "expired", 2  # the Batch ends after answering 2 of 4 calls
    kept: list[int] = []
    with pytest.raises(BatchFailedError):
        searchruns.judge_pools(items, pooled, read_views, open_judge, seed=3,
                               save=lambda j: kept.append(sum(map(len, j.grades.values()))))  # fmt: skip
    assert kept and kept[-1] > 0  # the paid answers of the failed Batch were saved before it raised


def test_a_query_with_an_unreadable_pool_sends_nothing(tmp_path: Path) -> None:
    items = {"gs-t-a": {"item_id": "gs-t-a", "text": "q", "narrative": "n", "tags": []}}
    pooled = {"gs-t-a": pools.Pool("gs-t-a", judge=["river.example/a/0"])}
    opened: list[int] = []

    def open_judge(n: int) -> Any:
        opened.append(n)
        raise AssertionError("no call is planned")

    judged = searchruns.judge_pools(items, pooled, lambda _k: {}, open_judge, seed=1)
    assert opened == [] and judged.unreadable == {"gs-t-a": ["river.example/a/0"]} and judged.grades == {}


def test_an_unreadable_judged_member_hands_its_group_to_a_readable_copy(tmp_path: Path) -> None:
    """Review of pass 2: a group's judged member on a restricted outlet (unreadable) once left its readable copies
    unjudged; now its first readable copy is judged in its place and the member and the other copies inherit."""
    member, blocked, copy = "wire.example/m", "wire.example/c1", "wire.example/c2"
    views = {copy: _view(1), "river.example/x": _view(2)}
    pool = pools.Pool("gs-t-a", judge=[member, "river.example/x"], copies={blocked: member, copy: member},
                      _rep={"g": member})  # fmt: skip
    items = {"gs-t-a": {"item_id": "gs-t-a", "text": "q", "narrative": "n", "tags": []}}
    fake = FakeOpenAI(returned="gpt-6-luna", answer=lambda body: {
        "grades": [{"document_id": i, "grade": 3} for i in _DOC.findall(body["input"])]})  # fmt: skip
    record = write_passing_record(tmp_path)

    def open_judge(n: int) -> Any:
        return open_session(
            run_id="t-promote", role="relevance", prompt=Prompt("rel-1", "Grade."), schema_name="relevance_grades",
            schema=searchruns.JUDGE_SCHEMA, connect=lambda: fake, record=vendors.load_record(record),
            plan=PlannedCall("2", "openai", "gpt-6-luna", 45_000, 6_000, count=n, batch=True),
            ledger=SpendLedger(tmp_path / "ledger.jsonl"), prices=spend.read_prices(record), calibrating=True,
        )  # fmt: skip

    judged = searchruns.judge_pools(items, {"gs-t-a": pool}, lambda keys: {k: views[k] for k in keys if k in views},
                                    open_judge, seed=1)  # fmt: skip
    assert pool.judge == [copy, "river.example/x"] and pool.copies == {blocked: copy, member: copy}
    assert judged.unreadable == {} and judged.grades["gs-t-a"] == {copy: 3, "river.example/x": 3}
    assert pools.grades_with_copies(pool, judged.grades["gs-t-a"]) == {
        copy: 3, "river.example/x": 3, blocked: 3, member: 3}  # fmt: skip
    assert pool.add("wire.example/c3", pools.Member("wire.example/c3", "g")) is False
    assert pool.copies["wire.example/c3"] == copy  # a later top-up's copy joins the stand-in
