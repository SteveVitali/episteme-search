"""The benchmark's outcomes (M1.11a deliverable 1, AC-1; spec Part 05 §5.12.2 "Measured"; REQ-C2-29): every timed
request ends as one outcome, classified by its underlying cause, counted per row with its share, with the percentiles
over the ``ok`` requests and over all of them; the report's JSON and Markdown carry the counts, and the
recommendations name every row with a request that did not end ``ok``. No database here (``tests/db`` runs ``measure``
with injected failures)."""

from __future__ import annotations

import asyncio
from typing import Any

import psycopg
import pytest
from es_eval import bench
from es_eval.bench import NotServed, SetupError, Timed, outcome, summary

from es.search.query_embedding import RetrievalUnavailableError


def _raised(error: BaseException, *, wrap: bool = False) -> BaseException:
    """``error`` as raised (with a traceback), optionally re-raised as the pipeline does (``from``)."""
    try:
        try:
            raise error
        except psycopg.Error as exc:
            if wrap:
                raise RetrievalUnavailableError(type(exc).__name__) from exc
            raise
    except Exception as exc:
        return exc


@pytest.mark.parametrize(
    ("error", "wrap", "expected"),
    [
        (psycopg.errors.QueryCanceled("canceling statement due to statement timeout"), False, "timeout"),
        (psycopg.errors.QueryCanceled("canceling statement due to statement timeout"), True, "timeout"),
        (psycopg.errors.IdleInTransactionSessionTimeout("terminating connection"), False, "unavailable"),
        (psycopg.errors.IdleInTransactionSessionTimeout("terminating connection"), True, "unavailable"),
        (psycopg.errors.AdminShutdown("terminating connection due to administrator command"), False, "unavailable"),
        (psycopg.OperationalError("the connection is closed"), False, "unavailable"),  # client-side, no SQLSTATE
        (psycopg.errors.TransactionTimeout("terminating connection"), False, "unavailable"),
        (psycopg.errors.DeadlockDetected("deadlock detected"), False, "refused"),  # the connection stays usable
        (psycopg.errors.LockNotAvailable("could not obtain lock"), False, "refused"),
        (psycopg.errors.DeadlockDetected("deadlock detected"), True, "unavailable"),  # RetrievalUnavailableError
        (psycopg.errors.DataError("invalid input"), False, "refused"),
        (psycopg.errors.DataError("invalid input"), True, "unavailable"),  # RetrievalUnavailableError, another cause
    ],
)
def test_the_underlying_cause_decides_the_outcome(error: BaseException, wrap: bool, expected: str) -> None:
    assert outcome(_raised(error, wrap=wrap)) == expected


def test_a_request_served_in_another_mode_is_refused_and_ok_is_ok() -> None:
    assert outcome(NotServed("served lexical")) == "refused"
    assert outcome(RuntimeError("anything else")) == "refused"
    assert outcome(None) == "ok"


def test_a_failed_request_is_an_outcome_at_its_elapsed_time_but_a_setup_failure_stops() -> None:
    async def fails(watch: Any) -> None:
        raise _raised(psycopg.errors.QueryCanceled("statement timeout"), wrap=True)

    async def setup(watch: Any) -> None:
        raise SetupError("no active space")

    timed = asyncio.run(bench._request(fails))
    assert timed.outcome == "timeout" and timed.cause == "QueryCanceled" and timed.ms >= 0 and timed.value is None
    with pytest.raises(SetupError):
        asyncio.run(bench._request(setup))


def test_a_row_counts_each_outcome_and_gives_both_percentile_forms() -> None:
    results = [Timed(10.0 * i) for i in range(1, 18)] + [
        Timed(5_000.0, "timeout", cause="QueryCanceled"),
        Timed(30_000.0, "unavailable", cause="IdleInTransactionSessionTimeout"),
        Timed(40.0, "refused", cause="NotServed"),
    ]
    row = summary("hybrid steps 2-9, second connection free", results, step="pipeline")
    assert row["n"] == 20 and row["step"] == "pipeline"
    assert row["outcomes"] == {"ok": 17, "timeout": 1, "unavailable": 1, "refused": 1}
    assert row["shares"] == {"ok": 0.85, "timeout": 0.05, "unavailable": 0.05, "refused": 0.05}
    assert (row["p50_ms"], row["p95_ms"], row["max_ms"]) == (90.0, 170.0, 170.0)  # the 17 ok requests
    assert (row["p50_all_ms"], row["p95_all_ms"], row["max_all_ms"]) == (90.0, 5_000.0, 30_000.0)  # all 20
    assert row["causes"] == {"IdleInTransactionSessionTimeout": 1, "NotServed": 1, "QueryCanceled": 1}
    nothing_ok = summary("x", [Timed(5_000.0, "timeout")])
    assert nothing_ok["p95_ms"] is None and nothing_ok["p95_all_ms"] == 5_000.0
    assert summary("bare numbers are ok requests", [1.0, 2.0])["outcomes"]["ok"] == 2


def _measured(non_ok: bool) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for pass_no in (1, 2):
        names: list[tuple[str, dict[str, Any]]] = [
            ("lexical leg, all classes", {"step": "lexical"}),
            *[(f"lexical leg, {k}-keyword", {"step": "lexical", "keywords": k}) for k in (1, 2, 3)],
            *[(f"dense leg, C = {c}", {"step": "dense", "candidates": c}) for c in bench.CANDIDATES],
            ("both legs in parallel", {"step": "legs_parallel"}),
            ("both legs in series", {"step": "legs_series"}),
            ("hybrid steps 2-9, second connection free", {"step": "pipeline", "serial_count": 0}),
            ("hybrid steps 2-9, no free connection", {"step": "pipeline", "serial_count": 20}),
        ]
        for name, extra in names:
            results: list[Timed] = [Timed(100.0)] * 19
            if non_ok and pass_no == 1 and name == "lexical leg, 1-keyword":
                results.append(Timed(5_000.0, "timeout", cause="QueryCanceled"))
            else:
                results.append(Timed(100.0))
            rows.append(summary(name, results, **extra) | {"pass": pass_no})
    cold = summary(
        "dense leg, doc_embeddings out of cache, C = 200", [100.0] * 5, evicted=True, blocks_read=1, blocks_hit=1
    )
    matched = {"1": [5_001] * 19, "2": [3_000] * 20, "3": [600] * 20}
    plans = [
        {"query": "zolo", "document_count": 99, "execution_ms": 12.0, "shared_hit": 3, "shared_read": 0,
         "scans": ["Bitmap Heap Scan", "Bitmap Index Scan:search_text_tsv"], "outcome": "ok", "pass1_ms": 13.0},
        {"query": "gana", "outcome": "timeout", "cause": "QueryCanceled", "pass1_ms": 5_000.0},
    ]  # fmt: skip
    return {"rows": rows, "cold": cold, "matched": matched, "queries": {"1": 20, "2": 20, "3": 20}, "plans": plans}


def test_the_report_carries_the_outcome_counts_and_names_the_rows_that_were_not_all_ok() -> None:
    report = bench.build_report("2026-12-08", {"class": "e2-standard-2"}, {"documents": 1, "seed": 1,
                                "corpus_hash": "ab" * 32}, _measured(non_ok=True))  # fmt: skip
    one = next(r for r in report["measurements"]["rows"] if r["name"] == "lexical leg, 1-keyword" and r["pass"] == 1)
    assert one["outcomes"]["timeout"] == 1 and one["shares"]["timeout"] == 0.05
    assert report["recommendations"]["non_ok"] == [
        {
            "row": "lexical leg, 1-keyword",
            "pass": 1,
            "outcomes": {"ok": 19, "timeout": 1, "unavailable": 0, "refused": 0},
            "shares": {"ok": 0.95, "timeout": 0.05, "unavailable": 0.0, "refused": 0.0},
            "causes": {"QueryCanceled": 1},
        }
    ]
    assert report["match_counts"]["1"]["n"] == 19  # matches of the ok requests only
    assert any(f["kind"] == "outcomes" and f["item"] == "lexical leg, 1-keyword" for f in report["findings"])
    assert report["lexical_tail"]["adr"].startswith("docs/adr/ADR-026-") and report["plans"][0]["query"] == "zolo"
    markdown = bench.render_markdown(report)
    assert "| lexical leg, 1-keyword | 1 | 20 | 19 / 1 / 0 / 0 |" in markdown
    assert "timeout 1 of 20 requests (QueryCanceled 1)" in markdown
    assert "| zolo | 99 | 13.0 | 12.0 | 3 / 0 | Bitmap Heap Scan, Bitmap Index Scan:search_text_tsv |" in markdown
    assert "| gana | | 5000.0 | timeout | |  |" in markdown and "Cause: with a frequency" in markdown


def test_with_every_request_ok_no_row_is_named() -> None:
    report = bench.build_report("2026-12-08", {"class": "x"}, {"documents": 1, "seed": 1, "corpus_hash": "ab" * 32},
                                _measured(non_ok=False))  # fmt: skip
    assert report["recommendations"]["non_ok"] == []
    assert not [f for f in report["findings"] if f["kind"] == "outcomes"]


def test_a_budget_is_read_against_the_p95_over_all_requests() -> None:
    """A row whose ok requests are fast but whose timeouts are not misses its budget: the all-requests p95 counts."""
    measured = _measured(non_ok=False)
    measured["rows"] = [
        r if r["name"] != "dense leg, C = 200" or r["pass"] != 2
        else summary("dense leg, C = 200", [Timed(100.0)] * 18 + [Timed(5_000.0, "timeout")] * 2, step="dense",
                     candidates=200) | {"pass": 2}
        for r in measured["rows"]
    ]  # fmt: skip
    steps = {b["step"]: b for b in bench.recommendations(measured)["step_budgets"]}
    assert steps["dense, C = 200"]["p95_ms"] == 5_000.0 and not steps["dense, C = 200"]["within"]
    assert {"fix": "dense-graduation"} in bench.recommendations(measured)["order_of_fixes"]
