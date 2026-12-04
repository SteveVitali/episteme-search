"""The query embedding and its cache, the encoder's space and the degradation it reports (M1.5 AC-3, AC-4, AC-8;
REQ-C2-24, REQ-A3-07, REQ-A3-24, REQ-B1-22, REQ-C2-19; spec Part 05 §5.3.4, §5.11.3)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import numpy as np
import pytest

from es.clock import FakeClock
from es.search import query_embedding
from es.search.budget import BUDGETS, BudgetConfig, BudgetRow, Stage, VoyageBudget
from es.search.query_embedding import (
    CACHE_ENTRIES,
    CACHE_TTL_S,
    DEADLINE_S,
    Caller,
    Degraded,
    Preparation,
    QueryEmbedder,
    QueryEmbedding,
    QueryEmbeddingCache,
    QueryVector,
    RetrievalUnavailableError,
    cache_key,
    check_space,
    normalize_query,
    served_mode,
)
from es.vendors.voyage import DIMENSION, MODEL
from tests.fakes.voyage import FakeVoyage

RECORDED = datetime(2026, 1, 1, tzinfo=UTC)  # synthetic


def prep(*, left: int = 10_000_000, opt_out: datetime | None = RECORDED, space: int | None = 1) -> Preparation:
    rows = {name: BudgetRow(name, date(2026, 1, 1), left, 0, 0) for name in BUDGETS}
    return Preparation(space, opt_out, VoyageBudget(rows, BudgetConfig.from_quotas()))


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def embedder(fake: FakeVoyage, **kwargs: Any) -> QueryEmbedder:
    return QueryEmbedder(lambda: fake, clock=FakeClock(RECORDED), **kwargs)


def test_normalization_is_nfc_trimmed_and_collapsed() -> None:
    assert normalize_query("  Café   ferry\t\nschedule  ") == "Café ferry schedule"
    assert normalize_query("a\u00a0b") == "a b"


def test_cache_keys_hash_text_and_space_and_hold_no_text() -> None:
    assert cache_key("ferry", 1) != cache_key("ferry", 2) != cache_key("ferries", 1)
    assert len(cache_key("ferry", 1)) == 32 and b"ferry" not in cache_key("ferry", 1)


def test_a_hit_makes_no_call_and_spends_nothing() -> None:
    """AC-4: the second identical query, even spelled with other whitespace, is answered from the cache."""
    fake = FakeVoyage()
    e = embedder(fake)
    first = run(e.embed("ferry  schedule", prep()))
    second = run(e.embed(" ferry schedule ", prep()))
    assert len(fake.calls_to("embed")) == 1
    assert first.vector is not None and not first.cache_hit and len(first.calls) == 1
    assert second.cache_hit and second.calls == () and second.vector is not None
    assert np.array_equal(first.vector.vector, second.vector.vector)
    assert second.vector.vector.dtype == np.float16 and second.vector.vector.shape == (DIMENSION,)
    (call,) = fake.calls_to("embed")
    assert call.inputs["input_type"] == "query" and call.inputs["texts"] == ["ferry schedule"]
    assert call.inputs["timeout"] == DEADLINE_S


def test_a_shared_cache_never_answers_one_space_with_anothers_vector() -> None:
    """§5.3.1: a query uses one space; the key carries ``space_id``, so the next space's encoder misses."""
    fake, cache = FakeVoyage(), QueryEmbeddingCache()
    run(embedder(fake, cache=cache, space_id=1).embed("ferry", prep(space=1)))
    out = run(embedder(fake, cache=cache, space_id=2).embed("ferry", prep(space=2)))
    assert not out.cache_hit and len(fake.calls_to("embed")) == 2 and len(cache) == 2


def test_the_cache_is_an_lru_with_a_24_hour_life() -> None:
    now = [0.0]
    cache = QueryEmbeddingCache(max_entries=2, monotonic=lambda: now[0])
    v = np.zeros(DIMENSION, dtype=np.float16)
    cache.put(b"a", v)
    cache.put(b"b", v)
    assert cache.get(b"a") is not None  # a is now the most recent
    cache.put(b"c", v)
    assert cache.get(b"b") is None and cache.get(b"a") is not None and len(cache) == 2
    now[0] = CACHE_TTL_S + 1
    assert cache.get(b"a") is None
    assert CACHE_ENTRIES == 10_000 and CACHE_TTL_S == 86_400
    assert all(isinstance(k, bytes) and isinstance(val[1], np.ndarray) for k, val in cache._entries.items())


def test_the_calls_are_returned_for_metering_with_the_caller() -> None:
    fake = FakeVoyage()
    who = Caller(UUID(int=1), UUID(int=2), UUID(int=3))
    out = run(embedder(fake).embed("harbor ferry", prep(), who))
    (call,) = out.calls
    assert call.feature is Stage.QUERY_EMBEDDING and call.model == MODEL and not call.orphaned
    assert call.tokens == sum(fake.token_counts) > 0
    assert (call.account_id, call.key_id, call.request_id) == (who.account_id, who.key_id, who.request_id)
    assert call.document_ids == () and call.at == RECORDED


@pytest.mark.parametrize(
    ("p", "reason"),
    [
        (prep(opt_out=None), "opt_out"),
        (prep(space=2), "space_changed"),
        (prep(space=None), "space_changed"),
        (prep(left=1_999), "budget"),
    ],
)
def test_no_call_is_made_when_the_gate_the_space_or_the_budget_refuses(p: Preparation, reason: str) -> None:
    fake = FakeVoyage()
    out = run(embedder(fake).embed("ferry", p))
    assert out.vector is None and out.degraded == Degraded(reason)  # type: ignore[arg-type]
    assert fake.calls == [] and out.calls == ()
    assert served_mode("hybrid", out) == served_mode("semantic", out) == "lexical"
    assert (out.degraded.code, out.degraded.details) == ("retrieval-degraded", {"served": "lexical"})


@pytest.mark.parametrize(
    ("fault", "reason", "orphaned"),
    [("timeout", "deadline", True), ("429", "rate_limited", False), ("5xx", "error", False), ("400", "error", False)],
)
def test_a_vendor_fault_degrades_once_with_no_retry(fault: str, reason: str, orphaned: bool) -> None:
    fake = FakeVoyage()
    fake.fail_next(fault)
    out = run(embedder(fake).embed("ferry schedule", prep()))
    assert len(fake.calls_to("embed")) == 1  # never retried on the request path (§5.11.3)
    assert out.vector is None and out.degraded is not None and out.degraded.reason == reason
    assert [c.orphaned for c in out.calls] == ([True] if orphaned else [])
    if orphaned:  # recorded at its estimated tokens: the vendor may bill it (§5.11.2)
        assert out.calls[0].tokens == fake.token_counts[0]


def test_a_malformed_answer_is_metered_and_degrades() -> None:
    fake = FakeVoyage()
    fake.fail_next("malformed")
    out = run(embedder(fake).embed("ferry schedule", prep()))
    assert out.degraded == Degraded("error") and [c.orphaned for c in out.calls] == [True]


def test_a_deadline_without_a_tokenizer_still_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    """§5.11.3: a deadline is served lexical, never a 500, even if the tokenizer file cannot be read."""

    def missing() -> Any:
        raise FileNotFoundError("tokenizer")

    monkeypatch.setattr(query_embedding, "voyage_tokenizer", missing)
    fake = FakeVoyage()
    fake.fail_next("timeout")
    out = run(embedder(fake).embed("ferry schedule", prep()))
    assert out.degraded == Degraded("deadline") and [c.tokens for c in out.calls] == [len("ferry schedule")]


def test_the_deadline_bounds_a_slow_call() -> None:
    fake = FakeVoyage(before_call=lambda: time.sleep(0.5))

    async def timed() -> tuple[QueryEmbedding, float]:
        started = time.monotonic()
        out = await embedder(fake, deadline_s=0.05).embed("slow", prep())
        return out, time.monotonic() - started

    out, elapsed = run(timed())
    assert elapsed < 0.4  # the request goes on at the deadline; the thread's late answer is discarded
    assert out.degraded == Degraded("deadline") and [c.orphaned for c in out.calls] == [True]


def test_lexical_mode_makes_no_call_and_served_mode_follows_the_outcome() -> None:
    """REQ-C2-19: ``retrieval=lexical`` records zero calls."""
    fake = FakeVoyage()
    e = embedder(fake)
    assert run(e.for_mode("lexical", "ferry", prep())) is None
    assert fake.calls == []
    assert served_mode("lexical", None) == "lexical"
    hit = run(e.for_mode("semantic", "ferry", prep()))
    assert served_mode("semantic", hit) == "semantic" and served_mode("hybrid", hit) == "hybrid"


def test_a_space_changed_between_embedding_and_snapshot_is_an_embedding_failure() -> None:
    """§5.1.3 (O1), AC-3: a query uses one space."""
    vector = QueryVector(1, np.zeros(DIMENSION, dtype=np.float16))
    embedding = QueryEmbedding(vector=vector, calls=())
    assert check_space(embedding, 1) is embedding
    changed = check_space(embedding, 2)
    assert changed.vector is None and changed.degraded == Degraded("space_changed")


def test_no_mode_possible_is_503_service_unavailable() -> None:
    problem = RetrievalUnavailableError("OperationalError").problem()
    assert (problem.spec.slug, problem.status) == ("service-unavailable", 503)
