"""The rerank stage without a database (M1.6a AC-5, AC-7; REQ-C2-15; REQ-C2-16's rerank stage; REQ-D2-03's "rerank
stops first"; spec Part 05 §5.6.3, §5.11).

The order of checks, the input (≤ 256 tokens a document, teaser-only: headline and teaser), the 1.0 s deadline with no
retry, and every failure: the fused order stands with ``rerank-skipped``, a billed incomplete response is metered as
settled, a timeout after sending as ``orphaned`` at its estimate, and a fault that was never billed writes nothing.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from es.config.search import RerankSettings
from es.ingest.texts import DocumentText
from es.ingest.tokenizer import voyage_tokenizer
from es.search.budget import BUDGETS, BudgetConfig, BudgetRow, Stage, VoyageBudget
from es.search.query_embedding import Caller, Preparation
from es.search.rerank import NOT_RUN, Reranker, RerankOutcome, RerankSkipped
from es.vendors.voyage import (
    RERANK_MODEL,
    RerankResult,
    VoyageMalformedAnswerError,
    VoyageOptOutUnsetError,
    VoyageTimeoutError,
)
from tests.fakes.voyage import FakeVoyage

T0 = datetime(2026, 6, 1, 12, tzinfo=UTC)  # synthetic
CONFIG = BudgetConfig.from_quotas()
LONG = " ".join(f"harbor{i} ferry" for i in range(400))  # far beyond 256 tokens
DOCS = [
    (UUID(int=1), DocumentText("Harbor ferry strike", "Crews walk out", LONG, False)),
    (UUID(int=2), DocumentText("Harbor ferry fares", "Teaser text only", None, True)),
    (UUID(int=3), DocumentText("Bridge closure", None, "Short body about a bridge.", False)),
]


def prep(room: int = 5_000_000, opt_out: datetime | None = T0) -> Preparation:
    rows = {b: BudgetRow(b, date(2026, 6, 1), room, 0, 0) for b in BUDGETS}
    return Preparation(1, opt_out, VoyageBudget(rows, CONFIG))


def reranker(client: object, **kwargs: object) -> Reranker:
    return Reranker(lambda: client, settings=RerankSettings(), **kwargs)  # type: ignore[arg-type,return-value]


def rerank(r: Reranker, docs: Sequence[tuple[UUID, DocumentText]] = DOCS) -> RerankOutcome:
    return asyncio.run(r.rerank("harbor ferry", docs, Caller(account_id=UUID(int=9))))


def estimate(texts: Sequence[str]) -> int:
    counts = voyage_tokenizer().counts(["harbor ferry", *texts])
    return counts[0] * len(texts) + sum(counts[1:])


# ---- the order of checks ------------------------------------------------------------------------------------


def test_rerank_enabled_off_is_a_product_setting_with_no_notice_even_before_the_other_checks() -> None:
    off = Reranker(FakeVoyage, settings=RerankSettings(rerank_enabled=False))
    assert off.check("hybrid", 50, prep(room=0, opt_out=None)) is NOT_RUN


def test_only_hybrid_and_semantic_rerank_and_an_empty_window_makes_no_call() -> None:
    r = reranker(FakeVoyage())
    assert r.check("lexical", 50, prep()) is NOT_RUN
    assert r.check("hybrid", 0, prep()) is NOT_RUN
    assert r.check("semantic", 50, prep()) is None and r.check("hybrid", 50, prep()) is None


def test_the_opt_out_is_checked_before_the_budget_and_feeds_the_gate() -> None:
    r = reranker(FakeVoyage())
    unset = r.check("hybrid", 50, prep(room=0, opt_out=None))
    assert unset == RerankOutcome(skipped=RerankSkipped("unavailable")) and r.gate.recorded_at is None
    r.check("hybrid", 50, prep())
    assert r.gate.recorded_at == T0


def test_rerank_stops_first_while_room_is_below_the_embedding_reserve_req_d2_03() -> None:
    """REQ-D2-03 (and REQ-C2-16's rerank stage): rerank yields at the reserve, where the query embedding still runs."""
    r = reranker(FakeVoyage())
    below = prep(room=CONFIG.embedding_reserve - 1)
    assert r.check("hybrid", 50, below) == RerankOutcome(skipped=RerankSkipped("budget"))
    assert below.budget.allows(Stage.QUERY_EMBEDDING)
    assert r.check("hybrid", 50, prep(room=CONFIG.embedding_reserve)) is None
    assert RerankSkipped("budget").details == {"reason": "budget"} and RerankSkipped("budget").code == "rerank-skipped"


# ---- the call -----------------------------------------------------------------------------------------------


def test_the_fake_sees_at_most_256_tokens_a_document_and_teaser_only_text_is_headline_and_teaser() -> None:
    fake = FakeVoyage()
    out = rerank(reranker(fake))
    [call] = fake.calls_to("rerank")
    sent = call.inputs["documents"]
    assert len(sent) == 3 and max(voyage_tokenizer().counts(sent)) <= 256
    assert voyage_tokenizer().count(sent[0]) == 256  # the long body is cut, not dropped
    assert sent[1] == "Harbor ferry fares\nTeaser text only" and sent[2] == "Bridge closure\nShort body about a bridge."
    assert call.inputs["query"] == "harbor ferry" and call.inputs["model"] == RERANK_MODEL
    assert call.inputs["timeout"] == 1.0
    assert out.reranked and out.skipped is None and out.sent == (UUID(int=1), UUID(int=2), UUID(int=3))
    [metered] = out.calls
    assert (metered.feature, metered.model, metered.orphaned) == (Stage.RERANK, RERANK_MODEL, False)
    assert metered.tokens == estimate(sent) and metered.document_ids == out.sent
    assert metered.account_id == UUID(int=9)


class Scripted:
    """A client answering a fixed result, or raising, after an optional delay."""

    def __init__(self, scores: Sequence[float] = (), tokens: int = 77, raises: Exception | None = None) -> None:
        self.scores, self.tokens, self.raises, self.delay, self.calls = tuple(scores), tokens, raises, 0.0, 0

    def rerank(self, query: str, documents: Sequence[str], *, model: str, timeout: float | None = None) -> RerankResult:
        self.calls += 1
        time.sleep(self.delay)
        if self.raises is not None:
            raise self.raises
        return RerankResult(self.scores, self.tokens)


def test_relevance_is_clamped_to_0_1() -> None:
    out = rerank(reranker(Scripted([1.3, -0.2, 0.4])))
    assert out.relevance == {UUID(int=1): 1.0, UUID(int=2): 0.0, UUID(int=3): 0.4}


@pytest.mark.parametrize("scores", [[0.5, 0.5], [0.5, float("nan"), 0.1]])
def test_an_incomplete_response_keeps_the_fused_order_and_is_settled(scores: list[float]) -> None:
    client = Scripted(scores, tokens=321)
    out = rerank(reranker(client))
    assert out.relevance is None and out.skipped == RerankSkipped("unavailable")
    [metered] = out.calls
    assert (metered.tokens, metered.orphaned) == (321, False) and client.calls == 1


def test_a_timeout_after_sending_is_orphaned_at_its_estimate_and_not_retried() -> None:
    fake = FakeVoyage()
    fake.fail_next("timeout")
    out = rerank(reranker(fake))
    assert out.skipped == RerankSkipped("unavailable") and out.relevance is None
    [metered] = out.calls
    assert metered.orphaned and metered.tokens == estimate(fake.calls_to("rerank")[0].inputs["documents"])
    assert len(fake.calls_to("rerank")) == 1


def test_the_deadline_is_one_second_from_the_start_of_the_call() -> None:
    slow = Scripted([0.1, 0.2, 0.3])
    slow.delay = 0.3
    out = rerank(reranker(slow, deadline_s=0.05))
    assert out.skipped == RerankSkipped("unavailable") and out.calls[0].orphaned and slow.calls == 1


def test_a_timeout_before_sending_writes_nothing() -> None:
    out = rerank(reranker(Scripted(raises=VoyageTimeoutError(sent=False))))
    assert out == RerankOutcome(skipped=RerankSkipped("unavailable"), sent=out.sent) and out.calls == ()


@pytest.mark.parametrize("fault", ["5xx", "429"])
def test_an_error_keeps_the_fused_order_writes_nothing_and_is_not_retried(fault: str) -> None:
    fake = FakeVoyage()
    fake.fail_next(fault)
    out = rerank(reranker(fake))
    assert out.skipped == RerankSkipped("unavailable") and out.calls == () and len(fake.calls_to("rerank")) == 1


def test_a_malformed_answer_was_billed_and_is_settled_at_its_usage_or_else_its_estimate() -> None:
    """§5.6.3: a 2xx was billed, so it is settled (and keeps its ``rerank_daily`` unit at M3), never ``orphaned``."""
    fake = FakeVoyage()
    fake.fail_next("malformed")
    unread = rerank(reranker(fake))
    [metered] = unread.calls
    assert unread.skipped == RerankSkipped("unavailable") and not metered.orphaned
    assert metered.tokens == estimate(fake.calls_to("rerank")[0].inputs["documents"])
    read = rerank(reranker(Scripted(raises=VoyageMalformedAnswerError(123))))
    assert (read.calls[0].tokens, read.calls[0].orphaned) == (123, False)


def test_a_client_that_cannot_be_built_skips_the_stage_and_writes_nothing() -> None:
    def broken() -> Scripted:
        raise RuntimeError("no client")

    out = asyncio.run(Reranker(broken, settings=RerankSettings()).rerank("harbor ferry", DOCS))  # type: ignore[arg-type]
    assert out.skipped == RerankSkipped("unavailable") and out.calls == () and out.relevance is None


class CountsFail:
    """A tokenizer that cuts but cannot count: the orphaned estimate falls back to character counts (errs high)."""

    def cut(self, text: str, limit: int) -> object:
        return voyage_tokenizer().cut(text, limit)

    def counts(self, texts: list[str]) -> list[int]:
        raise RuntimeError("tokenizer gone")


def test_an_orphaned_estimate_without_a_tokenizer_counts_characters() -> None:
    fake = FakeVoyage()
    fake.fail_next("timeout")
    out = rerank(reranker(fake, tokenizer=CountsFail))
    sent = fake.calls_to("rerank")[0].inputs["documents"]
    [metered] = out.calls
    assert metered.orphaned and metered.tokens == len("harbor ferry") * len(sent) + sum(len(t) for t in sent)


def test_a_closed_gate_in_the_client_sends_nothing() -> None:
    out = rerank(reranker(Scripted(raises=VoyageOptOutUnsetError())))
    assert out.skipped == RerankSkipped("unavailable") and out.calls == ()


def test_no_documents_no_call() -> None:
    fake = FakeVoyage()
    assert rerank(reranker(fake), []) is NOT_RUN and fake.calls == []
