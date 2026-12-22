"""``call_claude`` end to end on Postgres (M3.3 AC1, AC2, AC3, AC8, AC9, AC10; REQ-C4-01, REQ-A3-10, REQ-A2-04,
REQ-B2-10, REQ-B2-27, REQ-B2-38, REQ-C4-17, REQ-D1-04, REQ-D1-09; spec Part 06 §6.1, §6.9, §6.10; Part 09 §9.2, §9.7).

The client is the product's own on FakeClaude (no network, I-5), its ledger written as ``es_api``. Each test reads what
the call left: the fake's recorded requests, the ``spend_calls`` row and the three budget rows."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx2
import pytest

from es.api.problems import ProblemError
from es.config.prices import load_prices
from es.llm import spend
from es.llm.builder import CountRequest, FittedRequest, build, byte_bound, input_cap, read_documents
from es.llm.client import Claude, ClaudeCallError
from es.llm.rights import DocumentRight
from es.llm.system_prompt import system_prompt
from es.vendors.pinned import HostNotPinnedError
from tests.canary.test_canaries import _tables_holding
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, remove
from tests.db.test_search_pipeline import put
from tests.fakes.claude import (
    COUNT,
    MESSAGES,
    REQUEST_ID,
    USAGE_LIMIT_MESSAGE,
    FakeClaude,
    Reply,
    broken,
    failure,
    message,
    recorded,
)
from tests.support.claude import (
    SETTINGS,
    ask,
    block,
    budget_rows,
    context,
    fitted,
    open_claude,
    seed_budgets,
    send,
    spend_rows,
    summary_request,
)
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import owner
from tests.support.warcgen import canary
from tests.support.xact import NoOpenTransaction

WORST = 47_045  # `fitted()`'s reservation: the standard summary, N = 4,029 (§6.9)
PRICE = load_prices().claude(SETTINGS.model)
USAGE = {"input_tokens": 3_000, "cache_read_input_tokens": system_prompt().tokens}


# ---- rights: before any reservation and any request (AC1, AC2, AC3) ---------------------------------------------


@pytest.mark.parametrize(
    ("rights", "documents"),
    [
        ([], 1),
        (None, 1),
        ([("deny", 1)], 1),
        ([("", 1)], 1),
        ([("allow", 1), ("deny", 2)], 2),
        ([("allow", 9)], 1),  # rights of another document
        ([("allow", 1)], 2),  # one document of two
        ([("allow", 1), ("allow", 2)], 1),  # a document the request does not hold
    ],
)
@pytest.mark.parametrize("counting", [True, False])
def test_a_call_without_full_rights_is_refused_before_anything_happens(
    db: Database, rights: Any, documents: int, counting: bool
) -> None:
    """No SDK client is built, nothing is sent, nothing is reserved."""
    fake, built = FakeClaude(), []
    request = build("ask", SETTINGS, [block(n + 1) for n in range(documents)], question="When?")
    given = rights and [DocumentRight(UUID(int=n), value) for value, n in rights]

    def sdk() -> Any:
        built.append(1)
        return fake.sdk()

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, fake)
        claude._build_sdk = sdk
        sent: Any = CountRequest(request) if counting else FittedRequest(request, 5_000)
        with pytest.raises(ProblemError) as refused:
            await claude.call_claude(route="ask", prompt_rights=given, request=sent, budget_ctx=context())
        assert (refused.value.spec.slug, refused.value.status) == ("contract-violation", 500)
        assert await spend_rows(db.dsn) == []
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (0, 0))

    run(body())
    assert (fake.calls, built) == ([], [])


def test_rights_are_a_keyword_without_a_default(db: Database) -> None:
    async def body() -> None:
        with pytest.raises(TypeError, match="prompt_rights"):
            await open_claude(db.dsn, FakeClaude()).call_claude(  # type: ignore[call-overload]
                route="summary", request=fitted(), budget_ctx=context()
            )

    run(body())


def test_a_request_is_sent_only_on_its_own_route(db: Database) -> None:
    async def body() -> None:
        request = fitted()
        with pytest.raises(ProblemError) as refused:
            await open_claude(db.dsn, FakeClaude()).call_claude(
                route="ask", prompt_rights=request.prompt_rights, request=request, budget_ctx=context()
            )
        assert refused.value.spec.slug == "contract-violation"

    run(body())
    assert run(spend_rows(db.dsn)) == []


def test_only_eligible_documents_are_read_and_sent(db: Database) -> None:
    """Candidates that deny AI input, hold a teaser, were removed, were never published, do not exist, or belong to an
    outlet that is ``metadata_only``, ``crawl_blocked`` or ``summary_disabled`` (their own ``ai_input`` still ``allow``)
    are not returned by the reader, so their text never reaches the fake."""
    day = datetime.now(UTC) - timedelta(days=2)
    outlets = {
        "metadata": "rights_class = 'metadata_only'",
        "blocked": "crawl_blocked = true",
        "disabled": "summary_disabled = true",
    }
    words = {n: canary("BODY", n) for n in ("allowed", "denied", "removed", "pending", *outlets)}
    teaser = canary("DESC", "teaser")

    def doc(name: str, ai_input: str = "allow") -> Doc:
        return Doc(f"Headline {name}", day, f"{words[name]} ferry.", ai_input=ai_input)

    with db.connect() as conn:
        site = outlet(conn, "gazette.example")
        listed = [doc("allowed"), doc("denied", "deny"), doc("removed"), Doc("Teaser", day, None, teaser)]
        ids = put(conn, site, listed, vectors=False)
        ids += put(conn, site, [doc("pending")], vectors=False, live=False)
        remove(conn, [ids[2]])
        for name, change in outlets.items():
            closed = outlet(conn, f"{name}.example")
            ids += put(conn, closed, [doc(name)], vectors=False)
            conn.execute(f"UPDATE outlets SET {change} WHERE outlet_id = %s", [closed])  # noqa: S608 -- constants
    fake = FakeClaude()

    async def body() -> None:
        await seed_budgets(db.dsn)
        async with await connect(as_api(db.dsn)) as conn:
            found = await read_documents(conn, [*reversed(ids), UUID(int=5), ids[0]])
        assert [(d.document_id, d.ai_input, d.published) for d in found] == [(ids[0], "allow", day.date())]
        await ask(open_claude(db.dsn, fake), found, "Does the ferry run?")

    run(body())
    assert [w for w in (*words.values(), teaser) if fake.saw(w)] == [words["allowed"]]
    [row] = run(spend_rows(db.dsn))
    assert (row["document_ids"], row["document_ai_input"]) == ([ids[0]], "{allow}")


@pytest.mark.parametrize("size", [0, system_prompt(1).tokens - 1, 4_030])  # `fitted()` is at prompt version 1
def test_a_size_that_is_not_the_requests_is_refused(db: Database, size: int) -> None:
    """A request is never sent under-reserved (below the system prompt alone) or over its cap (S + 3,100)."""
    fake = FakeClaude()

    async def body() -> None:
        await seed_budgets(db.dsn)
        with pytest.raises(ProblemError, match="contract-violation"):
            await send(open_claude(db.dsn, fake), fitted(input_tokens=size))

    run(body())
    assert fake.calls == [] and run(spend_rows(db.dsn)) == []


# ---- settled from recorded usage (AC8) ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "tokens", "output", "amount"),
    [
        ("call_17_ask", 10_352, 982, 61_234),
        ("call_33_ask", 6_413, 879, 43_418),
        ("call_26_no_answer", 12_088, 10, 48_738),
        ("call_29_summary", 888, 185, 7_438),
    ],
)
def test_the_recorded_streams_settle_at_the_specs_amounts(
    db: Database, name: str, tokens: int, output: int, amount: int
) -> None:
    """§6.9's four check values from the wire to the ledger, and every column of §6.9's list."""
    route: Any = "summary" if name.endswith("summary") else "ask"
    question = None if route == "summary" else "When?"
    documents = [block(1)] if route == "summary" else [block(1), block(2)]
    built = build(route, SETTINGS, documents, question=question, prompt_version=1)  # recorded at version 1
    request = FittedRequest(built, min(tokens + 929, input_cap(built)))  # two of the four were measured before the cap
    fake = FakeClaude(replies=[recorded(name)])

    async def body() -> None:
        await seed_budgets(db.dsn)
        events = await send(open_claude(db.dsn, fake), request)
        assert events[-1].type == "message_stop"

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"]) == ("settled", amount)
    assert run(budget_rows(db.dsn)) == dict.fromkeys(spend.BUDGETS, (0, amount))
    held = {k: row[k] for k in (
        "provider", "feature", "model", "effort", "prompt_version", "input_tokens", "output_tokens",
        "cache_read_tokens", "cache_write_tokens", "stop_reason", "refusal_category", "provider_request_id", "error",
        "request_id", "turn_id", "account_id", "key_id", "budgets", "document_ids",
    )}  # fmt: skip
    ctx = context()
    assert held == {
        "provider": "anthropic", "feature": route, "model": "claude-opus-5-5", "effort": "low", "prompt_version": 1,
        "input_tokens": tokens, "output_tokens": output, "cache_read_tokens": 929, "cache_write_tokens": 0,
        "stop_reason": "end_turn", "refusal_category": None, "provider_request_id": REQUEST_ID, "error": None,
        "request_id": ctx.request_id, "turn_id": ctx.turn_id, "account_id": ctx.account_id, "key_id": ctx.key_id,
        "budgets": list(spend.BUDGETS), "document_ids": [d.document_id for d in request.request.documents],
    }  # fmt: skip
    assert 0 <= row["thinking_tokens"] <= output and row["reserved_micro_usd"] >= amount
    assert row["settled_at"] >= row["created_at"]


def test_cache_writes_are_priced_by_their_lifetime(db: Database) -> None:
    split = {"input_tokens": 100, "cache_creation_input_tokens": 929,
             "cache_creation": {"ephemeral_5m_input_tokens": 900, "ephemeral_1h_input_tokens": 29}}  # fmt: skip

    async def body() -> None:
        await seed_budgets(db.dsn)
        await send(open_claude(db.dsn, FakeClaude(replies=[broken(message(usage=split, output_tokens=10))])))

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert row["settled_micro_usd"] == 100 * 4 + 900 * 5 + 29 * 8 + 10 * 20
    assert (row["cache_write_tokens"], row["cache_read_tokens"]) == (929, 0)


# ---- §6.9's outcome table -----------------------------------------------------------------------------------------

FULL_OUTPUT = spend.settle_amount(
    PRICE, spend.Usage(USAGE["input_tokens"], cache_read=USAGE["cache_read_input_tokens"]), output_tokens=1_500
)
EVENTS = message(usage=USAGE, output_tokens=40)
MID = EVENTS[:6]  # through the first text
RESET = httpx2.ReadError("synthetic reset")
PING = {"type": "ping"}
API_ERROR = {"type": "error", "error": {"type": "overloaded_error", "message": "synthetic"}}


@pytest.mark.parametrize(
    ("reply", "state", "amount", "code", "started"),
    [
        (failure(529, "overloaded_error"), "released", 0, "http_529", False),
        (failure(429, "rate_limit_error", headers={"retry-after": "7"}), "released", 0, "http_429", False),
        (failure(400, "invalid_request_error"), "released", 0, "http_400", False),
        (failure(500, "api_error"), "released", 0, "http_500", False),
        (Reply(b"{", 529, error=httpx2.ReadError("synthetic")), "released", 0, "http_error", False),
        (Reply(error=httpx2.ConnectError("synthetic")), "released", 0, "not_sent", False),
        (Reply(error=httpx2.ReadTimeout("synthetic")), "orphaned", WORST, "transport", False),
        (broken([PING], RESET), "orphaned", WORST, "stream_broken", False),
        (broken([]), "orphaned", WORST, "stream_broken", False),
        (broken([API_ERROR]), "orphaned", WORST, "stream_error", False),
        (broken(MID, RESET), "settled", FULL_OUTPUT, "stream_broken", True),
        (broken(MID), "settled", FULL_OUTPUT, "stream_broken", True),
        (broken([*MID, API_ERROR]), "settled", FULL_OUTPUT, "stream_error", True),
        (broken(EVENTS[:-1]), "settled", FULL_OUTPUT, "stream_broken", True),  # all but message_stop
    ],
)
def test_a_failed_call_settles_by_the_outcome_table(  # noqa: PLR0917 -- one table row
    db: Database, reply: Reply, state: str, amount: int, code: str, started: bool
) -> None:
    """One request, one error of this service's own code, one settlement; no text of the provider's anywhere."""
    fake = FakeClaude(replies=[reply])

    async def body() -> None:
        await seed_budgets(db.dsn)
        with pytest.raises(ClaudeCallError) as failed:
            await send(open_claude(db.dsn, fake))
        error = failed.value
        assert (error.code, error.started, str(error)) == (code, started, code)
        assert error.status == (reply.status if code.startswith("http_") and code != "http_error" else None)
        assert error.retry_after == ("7" if code == "http_429" else None)

    run(body())
    assert len(fake.calls) == 1
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"], row["error"]) == (state, amount, code)
    assert run(budget_rows(db.dsn)) == dict.fromkeys(spend.BUDGETS, (0, amount))
    assert run(_tables_holding(db.dsn, "synthetic")) == set()


def test_a_connection_that_fails_after_the_message_ended_costs_nothing_more(db: Database) -> None:
    """The answer is whole, so the caller gets it and the call settles as reported."""

    async def body() -> None:
        await seed_budgets(db.dsn)
        events = await send(open_claude(db.dsn, FakeClaude(replies=[broken(EVENTS, RESET)])))
        assert events[-1].type == "message_stop"

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["output_tokens"], row["error"]) == ("settled", 40, None)


def test_a_stream_that_never_reports_its_output_settles_at_full_output(db: Database) -> None:
    """``message_start``'s output count is a placeholder: a stream whose ``message_delta`` has no usage errs high."""
    events = [{**e, "usage": None} if e["type"] == "message_delta" else e for e in EVENTS]

    async def body() -> None:
        await seed_budgets(db.dsn)
        await send(open_claude(db.dsn, FakeClaude(replies=[broken(events)])))

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"], row["output_tokens"]) == ("settled", FULL_OUTPUT, None)


def test_a_delta_that_repeats_the_cache_split_is_read(db: Database) -> None:
    """The SDK keeps a field it does not declare as a plain dict; the split is ``message_start``'s."""
    split = {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0}
    events = [
        {**e, "usage": {**e["usage"], "cache_creation": split}} if e["type"] == "message_delta" else e for e in EVENTS
    ]

    async def body() -> None:
        await seed_budgets(db.dsn)
        await send(open_claude(db.dsn, FakeClaude(replies=[broken(events)])))

    run(body())
    assert [(r["state"], r["output_tokens"]) for r in run(spend_rows(db.dsn))] == [("settled", 40)]


@pytest.mark.parametrize(
    "answer",
    [Reply(b"not json"), Reply(b"{}"), Reply(b'{"input_tokens": null}'), Reply(b'{"input_tokens": 3}'),
     Reply(b"{", 500, error=httpx2.ReadError("synthetic"))],
)  # fmt: skip
def test_a_count_that_is_not_a_count_uses_the_byte_bound(db: Database, answer: Reply) -> None:
    """§6.2 step 4; a count below the system prompt's own would under-reserve."""
    fake = FakeClaude(count_replies=[answer])

    async def body() -> FittedRequest:
        await seed_budgets(db.dsn)
        return (await ask(open_claude(db.dsn, fake), [block(1)], "When?"))[0]

    request = run(body())
    assert request.input_tokens == byte_bound(request.request)
    assert [r["state"] for r in run(spend_rows(db.dsn))] == ["settled"]


def test_a_refusal_is_a_complete_call_billed_as_reported(db: Database) -> None:
    events = message(usage=USAGE, output_tokens=3, stop_reason="refusal", category="general_harms")

    async def body() -> None:
        await seed_budgets(db.dsn)
        await send(open_claude(db.dsn, FakeClaude(replies=[broken(events)])))

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["stop_reason"], row["refusal_category"], row["output_tokens"]) == (
        "settled", "refusal", "general_harms", 3,
    )  # fmt: skip


@pytest.mark.parametrize("seen", [0, 1, 6])
def test_leaving_the_stream_early_settles_once(db: Database, seen: int) -> None:
    """The caller's deadline or disconnect (M3.6): nothing read yet is ``orphaned``, after ``message_start`` it is the
    reported input and full output."""
    fake = FakeClaude(replies=[broken(EVENTS)])

    async def body() -> None:
        await seed_budgets(db.dsn)
        request = fitted()
        stream = await open_claude(db.dsn, fake).call_claude(
            route="summary", prompt_rights=request.prompt_rights, request=request, budget_ctx=context()
        )
        async with stream:
            for _ in range(seen):
                await anext(stream)
        await stream.aclose("again")
        assert [e async for e in stream] == []

    run(body())
    [row] = run(spend_rows(db.dsn))
    expected = ("settled", FULL_OUTPUT) if seen else ("orphaned", WORST)
    assert (row["state"], row["settled_micro_usd"], row["error"]) == (*expected, "closed")


def test_a_cancelled_caller_still_settles(db: Database) -> None:
    """Cancelled while the vendor has not answered (a disconnect, a deadline): the reservation settles in full."""

    async def body() -> None:
        await seed_budgets(db.dsn)
        fake = FakeClaude(replies=[Reply(hold=asyncio.Event())])
        claude = open_claude(db.dsn, fake)
        task = asyncio.create_task(send(claude))
        while not fake.calls:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await claude.aclose()

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"], row["error"]) == ("orphaned", WORST, "interrupted")


def test_a_caller_cancelled_between_events_settles_at_full_output(db: Database) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        request = fitted()
        claude = open_claude(db.dsn, FakeClaude(replies=[broken(EVENTS)]))

        async def consume() -> None:
            async with await claude.call_claude(
                route="summary", prompt_rights=request.prompt_rights, request=request, budget_ctx=context()
            ) as stream:
                await anext(stream)
                task.cancel()
                await asyncio.sleep(1)

        task = asyncio.create_task(consume())
        with pytest.raises(asyncio.CancelledError):
            await task
        await claude.aclose()

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"], row["error"]) == ("settled", FULL_OUTPUT, "closed")


def test_a_caller_cancelled_as_its_reservation_commits_is_charged_nothing(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row is committed and nothing was sent: it is released at 0, and the account's unit is given back once."""
    shipped = spend.reserve
    units: list[str] = []
    caller: list[asyncio.Task[Any]] = []

    class Unit:
        async def take(self) -> None:
            units.append("take")

        async def refund(self) -> None:
            caller[0].cancel()  # a cancel scope cancels again at each wait: the clean-up runs to its end all the same
            await asyncio.sleep(0.02)
            units.append("refund")

    async def committed_then_held(*args: Any) -> None:
        await shipped(*args)
        caller[0].cancel()
        await asyncio.sleep(1)

    monkeypatch.setattr(spend, "reserve", committed_then_held)
    fake = FakeClaude()

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, fake)
        caller.append(asyncio.create_task(send(claude, unit=Unit())))
        with pytest.raises(asyncio.CancelledError):
            await caller[0]
        await claude.aclose()

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"], row["error"]) == ("released", 0, "not_sent")
    assert (units, fake.calls) == (["take", "refund"], [])
    assert run(budget_rows(db.dsn)) == dict.fromkeys(spend.BUDGETS, (0, 0))


def test_a_caller_cancelled_at_a_vendor_refusal_still_sets_the_block(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    shipped = spend.settle
    caller: list[asyncio.Task[Any]] = []

    async def cancelled_meanwhile(*args: Any) -> bool:
        caller[0].cancel()
        await asyncio.sleep(0.02)
        return await shipped(*args)

    monkeypatch.setattr(spend, "settle", cancelled_meanwhile)

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, FakeClaude(replies=[REFUSALS[0][0]]))
        caller.append(asyncio.create_task(send(claude)))
        with pytest.raises(asyncio.CancelledError):
            await caller[0]
        await claude.aclose()

    run(body())
    assert [(r["state"], r["error"]) for r in run(spend_rows(db.dsn))] == [("released", "usage_limit_reached")]
    assert _block(db) is not None


def test_the_services_close_waits_for_claude(db: Database) -> None:
    """``ApiServices.aclose``, which the application's lifespan calls, closes the one client."""

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, FakeClaude())
        await send(claude)
        assert claude._sdk is not None and not claude._sdk.is_closed()
        await replace(search_services(db.dsn), claude=claude).aclose()
        assert claude._sdk.is_closed()

    run(body())


def test_a_caller_cancelled_while_its_settlement_is_written_still_settles(db: Database) -> None:
    """The disconnect arrives after the last event, while the settlement waits for a connection: it is still applied,
    and ``aclose`` (the process stopping) waits for it."""
    connections, opened, go_on = DsnConnections(as_api(db.dsn)), asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def slow_second() -> AsyncIterator[Any]:
        if connections.opened:  # the first connection is the reservation's
            opened.set()
            await go_on.wait()
        async with connections.connection() as conn:
            yield conn

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = Claude(slow_second, FakeClaude().sdk)
        task = asyncio.create_task(send(claude))
        await opened.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        asyncio.get_running_loop().call_later(0.05, go_on.set)
        await claude.aclose()
        assert [r["state"] for r in await spend_rows(db.dsn)] == ["settled"]

    run(body())


def test_a_failed_settlement_is_left_for_the_sweep(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The answer is not lost with the write: the caller has its events, the row stays open, an alert is logged."""

    async def refused(*_: Any) -> bool:
        raise ConnectionError("synthetic")

    async def body() -> None:
        await seed_budgets(db.dsn)
        monkeypatch.setattr(spend, "settle", refused)
        assert (await send(open_claude(db.dsn, FakeClaude())))[-1].type == "message_stop"

    run(body())
    assert [r["state"] for r in run(spend_rows(db.dsn))] == ["reserved"]
    assert [r for r in caplog.records if "ALERT llm-settlement-failed" in r.getMessage()]


def test_a_refused_reservation_sends_nothing(db: Database) -> None:
    fake = FakeClaude()

    async def body() -> None:
        caps = {"llm_month": WORST - 1}
        await seed_budgets(db.dsn, caps)
        with pytest.raises(ProblemError) as refused:
            await send(open_claude(db.dsn, fake, caps))
        assert (refused.value.spec.slug, refused.value.status) == ("llm-budget-exhausted", 503)

    run(body())
    assert fake.calls == [] and run(spend_rows(db.dsn)) == []


def test_no_transaction_is_open_during_a_call(db: Database) -> None:
    hook = NoOpenTransaction(db.dsn)
    fake = FakeClaude(before_call=hook)

    async def body() -> None:
        await seed_budgets(db.dsn)
        await ask(open_claude(db.dsn, fake), [block(1), block(2)], "When?")

    run(body())
    assert (hook.calls, hook.violations) == (2, [])


def test_another_host_surfaces_as_the_pins_error(db: Database) -> None:
    """The SDK wraps what its transport raises; a refused host is a bug, so it is not turned into a vendor failure."""
    fake = FakeClaude(
        replies=[Reply(error=HostNotPinnedError("synthetic"))],
        count_replies=[Reply(error=HostNotPinnedError("synthetic"))],
    )

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, fake)
        with pytest.raises(HostNotPinnedError):
            await send(claude)
        with pytest.raises(HostNotPinnedError):
            await claude.counter(context())(summary_request())

    run(body())
    [row] = run(spend_rows(db.dsn))
    assert (row["state"], row["settled_micro_usd"]) == ("released", 0)


# ---- the vendor's spend refusals (AC9) ----------------------------------------------------------------------------

REFUSALS = [
    (failure(400, "invalid_request_error", USAGE_LIMIT_MESSAGE), "usage_limit_reached"),
    (failure(429, "rate_limit_error", code="enforced_spend_limit_reached"), "enforced_spend_limit_reached"),
]


def _block(db: Database) -> Any:
    [(value,)] = owner(db, "SELECT value FROM instance_state WHERE key = 'llm_vendor_block'") or [(None,)]
    return value


@pytest.mark.parametrize(("reply", "code"), REFUSALS)
@pytest.mark.parametrize("counting", [False, True])
def test_a_vendor_spend_refusal_ends_the_call_and_sets_the_block(
    db: Database, caplog: pytest.LogCaptureFixture, reply: Reply, code: str, counting: bool
) -> None:
    """Exactly one request, whichever path met the refusal: 503 ``llm-budget-exhausted`` with a reset, nothing billed,
    ``llm_vendor_block`` set to the database's time, and the alert event."""
    fake = FakeClaude(count_replies=[reply]) if counting else FakeClaude(replies=[reply])

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, fake)
        with pytest.raises(ProblemError) as refused:
            await (ask(claude, [block(1)], "When?") if counting else send(claude))
        problem = refused.value
        assert (problem.spec.slug, problem.status) == ("llm-budget-exhausted", 503)
        assert problem.extensions["quota_reset"] > datetime.now(UTC) and problem.extensions["retry_after"] > 0

    before = datetime.now(UTC) - timedelta(seconds=5)
    run(body())
    assert [c.operation for c in fake.calls] == [COUNT if counting else MESSAGES]
    assert before < datetime.fromisoformat(_block(db)) < datetime.now(UTC) + timedelta(seconds=5)
    rows = [(r["state"], r["settled_micro_usd"], r["error"]) for r in run(spend_rows(db.dsn))]
    assert rows == ([] if counting else [("released", 0, code)])
    assert [r for r in caplog.records if f"ALERT llm-vendor-block set: {code}" in r.getMessage()]


def test_a_second_refusal_moves_the_block_forward(db: Database) -> None:
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('llm_vendor_block', '\"2026-01-01T00:00:00+00:00\"') "
              "ON CONFLICT (key) DO UPDATE SET value = excluded.value")  # fmt: skip

    async def body() -> None:
        await seed_budgets(db.dsn)
        with pytest.raises(ProblemError):
            await send(open_claude(db.dsn, FakeClaude(replies=[REFUSALS[0][0]])))

    run(body())
    assert datetime.fromisoformat(_block(db)) > datetime(2026, 1, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    "reply",
    [
        failure(429, "rate_limit_error", "Number of request tokens has exceeded your per-minute rate limit"),
        failure(400, "invalid_request_error", "max_tokens: must be at least 1"),
    ],
)
def test_other_refusals_do_not_set_the_block(db: Database, reply: Reply) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        with pytest.raises(ClaudeCallError):
            await send(open_claude(db.dsn, FakeClaude(replies=[reply])))

    run(body())
    assert _block(db) is None


def test_an_unwritable_block_does_not_change_the_answer(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def refused(*_: Any) -> datetime:
        raise ConnectionError("synthetic")

    monkeypatch.setattr(spend, "set_vendor_block", refused)

    async def body() -> None:
        await seed_budgets(db.dsn)
        with pytest.raises(ProblemError) as answered:
            await send(open_claude(db.dsn, FakeClaude(replies=[REFUSALS[1][0]])))
        assert answered.value.spec.slug == "llm-budget-exhausted"

    run(body())
    assert [r for r in caplog.records if "ALERT llm-vendor-block not written" in r.getMessage()]


# ---- canaries (AC8, AC10; I-1, I-9) -------------------------------------------------------------------------------


def test_body_and_query_canaries_reach_claude_and_nothing_else(
    db: Database, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A body, a question and an answer canary through a complete call, a broken one, an HTTP error that quotes the
    prompt and a count fault: FakeClaude holds the first two, and no table, log line or raised error holds any of the
    three. The SDK's loggers are asked for DEBUG, where it would write whole requests."""
    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    caplog.set_level(logging.DEBUG)
    body_word, query_word, answer_word = canary("BODY", "claude"), canary("QUERY", "claude"), canary("BODY", "answer")
    quoted = f"prompt was: {body_word} {query_word}"
    answer = message(f"{answer_word} [D1]")
    fake = FakeClaude(
        replies=[broken(answer), broken(answer[:6], httpx2.ReadError(answer_word)),
                 failure(400, "invalid_request_error", quoted)],
        count_replies=[failure(500, "api_error", quoted)],
    )  # fmt: skip
    raised: list[BaseException] = []

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude: Claude = open_claude(db.dsn, fake)
        documents = [block(1, f"The ferry {body_word} resumes.")]
        for _ in range(3):
            try:
                await ask(claude, documents, f"When does {query_word} resume?")
            except ClaudeCallError as exc:
                raised.append(exc)

    run(body())
    assert [r["state"] for r in run(spend_rows(db.dsn))] == ["settled", "settled", "released"]
    assert fake.saw(body_word) and fake.saw(query_word) and len(raised) == 2
    logged = " ".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)  # every logger, the SDK's too
    assert "count_tokens answered 500" in logged  # the sink is live
    errors = " ".join(f"{e!r} {e.__cause__!r}" for e in raised)
    for word in (body_word, query_word, answer_word):
        assert run(_tables_holding(db.dsn, word)) == set(), word
        assert word not in logged and word not in errors, word


def test_the_call_takes_what_fit_returns(db: Database) -> None:
    """The reservation is the worst case of the size ``fit`` settled, with the exact count in N."""
    fake = FakeClaude()

    async def body() -> FittedRequest:
        await seed_budgets(db.dsn)
        return (await ask(open_claude(db.dsn, fake), [block(1), block(2)], "When?"))[0]

    request = run(body())
    [row] = run(spend_rows(db.dsn))
    assert request.input_tokens == fake.count(fake.bodies()[0])
    assert row["reserved_micro_usd"] == spend.reserve_amount(
        PRICE, system_tokens=system_prompt().tokens, input_tokens=request.input_tokens, max_tokens=3_000
    )
    assert replace(request, input_tokens=0) != request
