"""No degraded search is scored as its variant (OPEN FINDINGS 2027-01-01T10:03:49Z; M4c.7c's guards): a search served
in another mode than its run's, or a rerank run's search that did not rerank, is retried where the runner retries and
then stops the runs with ``DegradedSearchError``, which names it; it is never kept as the run's list. No network."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from es_eval import searchruns, variants
from es_eval.searchruns import DegradedSearchError, whole


def test_a_search_is_whole_in_its_mode_and_reranked_where_its_run_reranks() -> None:
    assert whole("hybrid", True, mode="hybrid", rerank=True)
    assert whole("hybrid", False, mode="hybrid", rerank=False)
    assert whole("lexical", False, mode="lexical", rerank=True)  # a lexical search reranks nothing
    assert not whole("lexical", False, mode="hybrid", rerank=False)  # no vector: fell back to lexical
    assert not whole("hybrid", False, mode="hybrid", rerank=True)  # the rerank deadline passed: fused only
    assert not whole("lexical", False, mode="semantic", rerank=False)


def _results(*served: tuple[str, bool]) -> Any:
    found = iter(SimpleNamespace(served=s, reranked=r) for s, r in served)
    calls: list[int] = []

    async def search() -> Any:
        calls.append(1)
        return next(found)

    return search, calls


def test_the_variants_runner_retries_a_missed_rerank_and_keeps_the_whole_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(variants, "RETRY_SLEEP_S", 0.0)
    search, calls = _results(("hybrid", False), ("hybrid", True))
    retried: list[int] = []
    got = asyncio.run(variants.search_whole(search, query_id="gs-t-1", variant="hybrid_rerank", mode="hybrid",
                                            rerank=True, retried=lambda: retried.append(1)))  # fmt: skip
    assert (got.served, got.reranked, len(calls), len(retried)) == ("hybrid", True, 2, 1)


def test_the_variants_runner_stops_on_a_search_still_degraded_after_its_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(variants, "RETRY_SLEEP_S", 0.0)
    search, calls = _results(*[("lexical", False)] * (variants.RERANK_RETRIES + 1))
    with pytest.raises(DegradedSearchError, match=r"hybrid: query gs-t-7 served lexical, not reranked, not hybrid"):
        asyncio.run(variants.search_whole(search, query_id="gs-t-7", variant="hybrid", mode="hybrid", rerank=False,
                                          retried=lambda: None))  # fmt: skip
    assert len(calls) == variants.RERANK_RETRIES + 1


def test_the_error_names_the_query_and_the_run() -> None:
    exc = DegradedSearchError("gs-t-9", "hybrid_rerank", "hybrid", False, mode="hybrid", rerank=True)
    assert (exc.query_id, exc.run) == ("gs-t-9", "hybrid_rerank")
    assert "not hybrid, reranked" in str(exc) and "ask the operator" in str(exc)
    assert isinstance(exc, RuntimeError) and searchruns.DegradedSearchError is DegradedSearchError
