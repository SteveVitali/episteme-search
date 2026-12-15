"""EP-06 as a stream (M3.6 AC1 to AC3, AC5 to AC9; REQ-B1-27, REQ-C4-09, REQ-C4-11, REQ-C4-12, REQ-C4-28, REQ-D1-13,
REQ-B1-36, REQ-A3-16; spec Part 01 §1.8, §1.11.3; Part 06 §6.5 to §6.7; Part 08 §8.6; Part 09 §9.5).

``AskWorld.stream`` reads the application as its server does, chunk by chunk with times, and checks every event it got
against the OpenAPI document. Claude is FakeClaude, sending at the pace a test sets; time limits are scaled down with
``AskWorld.limit`` (the shipped ones are pinned in ``tests/unit/test_limits.py``)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from itertools import pairwise
from typing import Any

import httpx2
import psycopg
import pytest
import uvicorn

from es.llm import ask as ask_module
from es.llm.ask import FIRST_SENTENCE_MS, FIRST_SENTENCE_TURNS, TEXT_TO_SENTENCE_MS
from es.llm.client import Claude
from es.llm.leases import Leases
from es.obs.metrics import METRICS
from es.search.ask import retrieve_for_ask
from es.search.query_embedding import RetrievalUnavailableError
from es.shell.idempotency import Claim
from es.shell.metering import QuotaMeter
from tests.db.search_rows import remove
from tests.db.test_ask_turn import voyage_calls
from tests.db.test_metering import age_counter, counters, events
from tests.db.test_usage_quota_headers import quota
from tests.fakes.claude import Reply, broken, failure, in_pieces, message, paced, recorded
from tests.support.api import assert_problem
from tests.support.ask import BODIES, QUESTION, AskWorld, ask_world, lines, reply
from tests.support.canary import set_blurb_switch
from tests.support.database import Database
from tests.support.pipeline import run, until
from tests.support.shell import owner
from tests.support.sse import KEEP_ALIVE, Streamed, parsed

FIRST, SECOND = "The board approved 14 extra trips.", "A second operator joins on weekends."
GOOD = lines(f"{FIRST} [D1]", f"{SECOND} [D2]")
WHOLE = ["turn", "documents", "sentence", "sentence", "done"]
NEVER = 60.0  # seconds: longer than any test waits
KEY = {"Idempotency-Key": "stream-1"}


def says(text: str) -> dict[str, Any]:
    return {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text}}


def pacing(*parts: str | float | asyncio.Event, **end: Any) -> Reply:
    """A complete reply whose text arrives as ``parts``, with waits between them."""
    whole = message("", **end)
    return paced(*whole[:5], *(says(p) if isinstance(p, str) else p for p in parts), *whole[6:])


@pytest.fixture
def world(db: Database) -> AskWorld:
    return ask_world(db)


def daily(world: AskWorld) -> dict[str, int]:
    return {q: n for (_, q), n in counters(world.db).items() if q != "rerank_daily"}


def ledger(world: AskWorld) -> list[tuple[Any, ...]]:
    return [(e["status"], e["quota"], e["endpoint_class"]) for e in events(world.db)]


def leases(world: AskWorld) -> list[str]:
    return [r[0] for r in owner(world.db, "SELECT kind FROM inflight_leases ORDER BY kind")]


def records(world: AskWorld) -> list[int | None]:
    return [r[0] for r in owner(world.db, "SELECT status_code FROM idempotency_records")]


def calls(world: AskWorld) -> list[tuple[str, str | None]]:
    return [(r["state"], r["error"]) for r in world.claude_rows()]


type Settled = tuple[dict[str, int], list[tuple[Any, ...]], list[str]]


def settled_as(world: AskWorld) -> Settled:
    """The account's counters, its usage events, and the leases still held."""
    return daily(world), ledger(world), leases(world)


CALLED: Settled = ({"search_daily": 1, "ask_daily": 1}, [(200, "ask_daily", "synthesis")], [])
NO_CALL: Settled = ({"search_daily": 1}, [(200, "search_daily", "synthesis")], [])
REFUNDED: Settled = ({}, [], [])


def sentences(seen: Streamed) -> list[str]:
    return [s["text"] for s in seen.all("sentence")]


# ---- AC1, AC2, AC8: the events --------------------------------------------------------------------------------------


@pytest.mark.parametrize("size", [1, 7, 64, 10_000])
def test_a_stream_is_whole_sentences_and_ends_in_the_json_answer(world: AskWorld, size: int) -> None:
    """REQ-B1-27, REQ-C4-09: deltas end inside words and inside a marker, and the network cuts anywhere; each sentence
    arrives whole, once, in order. ``done`` is what JSON answers."""
    world.claude.replies = [in_pieces(recorded("ask_split_words"), size), recorded("ask_split_words")]
    seen = run(world.stream())
    assert (seen.status, seen.complete, seen.names) == (200, True, WHOLE)
    assert seen.headers["content-type"] == "text/event-stream" and seen.headers["x-accel-buffering"] == "no"
    assert seen.headers["cache-control"] == "no-store, no-transform" and seen.headers["episteme-request-id"]
    assert sentences(seen) == [FIRST, SECOND] and [s["index"] for s in seen.all("sentence")] == [0, 1]
    done, json_ = seen.one("done"), world.ask().json()
    assert seen.one("turn") == {"turn_id": done["data"]["turn_id"], "question": QUESTION}
    given = [{k: v for k, v in s.items() if k != "index"} for s in seen.all("sentence")]
    assert given == done["data"]["answer"]["sentences"]
    cards = [{k: v for k, v in d.items() if k != "cited"} for d in done["data"]["documents"]]
    assert seen.one("documents") == {"documents": cards} and len(cards) == 3
    for body in (done, json_):  # what is of the turn and not of the answer
        for name in ("turn_id", "generated_at"):
            del body["data"][name]
        del body["data"]["provenance"]["retrieved_at"], body["freshness"]
    assert done == json_


def test_a_turn_shows_descriptions_while_the_switch_is_on(db: Database) -> None:
    """§2.3: the check on the response knows the policy that the turn read, in both forms."""
    run(set_blurb_switch(db.dsn, True))
    blurb = "What the board decided."
    world = ask_world(db, {"d1": {"body": BODIES[0], "description": blurb}})
    world.claude.replies = [reply(f"{FIRST} [D1]"), reply(f"{FIRST} [D1]")]
    seen, json_ = run(world.stream()), world.ask()
    assert seen.names == ["turn", "documents", "sentence", "done"] and json_.status_code == 200, json_.text
    for given in (seen.one("documents"), seen.one("done")["data"], json_.json()["data"]):
        assert [d["publisher_blurb"] for d in given["documents"]] == [blurb]


CASES: list[tuple[str, list[str], str | None, int]] = [
    ("ask_split_words", WHOLE, None, 2),
    ("ask_cut", ["turn", "documents", "sentence", "refusal", "done"], "low_confidence_partial", 1),
    ("ask_cut_early", ["turn", "documents", "error"], None, 0),
    ("ask_declined", ["turn", "documents", "refusal", "done"], "model_declined", 0),
    ("ask_declined_midway", ["turn", "documents", "sentence", "refusal", "done"], "model_declined", 0),
    ("ask_max_tokens", ["turn", "documents", "sentence", "refusal", "done"], "low_confidence_partial", 1),
    ("ask_no_answer", ["turn", "documents", "refusal", "done"], "ungrounded_no_context", 0),
    ("ask_normative", ["turn", "documents", "refusal", "done"], "out_of_scope_normative_arbitration", 0),
]


@pytest.mark.parametrize(("name", "names", "reason", "served"), CASES, ids=[c[0] for c in CASES])
def test_the_recorded_streams_end_as_the_spec_says(
    world: AskWorld, name: str, names: list[str], reason: str | None, served: int
) -> None:
    """§6.13's Stream and Stops groups as events and as JSON: one outcome. A decline after a sentence takes it back
    (REQ-C4-11): the sentence was sent, and ``done`` holds no answer."""
    world.claude.replies = [recorded(name)] * 2
    seen, json_ = run(world.stream()), world.ask()
    assert seen.names == names
    if names[-1] == "error":
        error, problem = seen.one("error"), assert_problem(json_, "service-unavailable")
        assert error["request_id"] == seen.headers["episteme-request-id"] and error["type"] == problem["type"]
        assert (error["status"], error["retry_after"], error["instance"]) == (503, 5, "/v1/ask")
        assert settled_as(world) == REFUNDED
        return
    data = seen.one("done")["data"]
    assert (data["refusal"] or {}).get("reason") == reason == (json_.json()["data"]["refusal"] or {}).get("reason")
    if reason is not None:
        assert seen.one("refusal") == data["refusal"]
    assert len((data["answer"] or {"sentences": []})["sentences"]) == served
    assert (data["answer"] is None) is (served == 0) is (json_.json()["data"]["answer"] is None)


def test_the_line_a_decline_cut_is_no_sentence(world: AskWorld) -> None:
    """§6.6: the stop reason is read before the content. The cut line cites a document, as a whole one would."""
    cut = "A second operator joins [D2] but only"
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", cut, stop_reason="refusal", category="synthetic"))
    seen = run(world.stream())
    assert seen.names == ["turn", "documents", "sentence", "refusal", "done"] and sentences(seen) == [FIRST]
    assert seen.one("refusal")["reason"] == "model_declined" and seen.one("done")["data"]["answer"] is None
    assert settled_as(world) == CALLED


def test_each_sentence_leaves_as_it_completes(world: AskWorld) -> None:
    """The reply goes on only after its first sentence was sent, and the turn and the documents before the call."""
    went = asyncio.Event()

    def sending(seen: Streamed) -> bool:
        if "sentence" in seen.names:
            went.set()
        return False

    world.claude.replies.append(pacing(f"{FIRST} [D1]\nA sec", went, f"{SECOND[5:]} [D2]"))
    at_call: list[float] = []
    world.claude.before_call = lambda: at_call.append(time.monotonic())

    async def body() -> Streamed:
        async with asyncio.timeout(20):
            return await world.stream(leave_when=sending)

    seen = run(body())
    assert seen.names == WHOLE and sentences(seen) == [FIRST, SECOND]
    assert seen.at("turn") < 1 and seen.at("documents") < at_call[-1] - seen.started


def test_an_abstained_turn_shows_no_documents(db: Database) -> None:
    """§1.11.3: a refusal before any Claude call is ``turn``, ``refusal``, ``done``; it costs a search."""
    world = ask_world(db, {})
    seen = run(world.stream())
    assert seen.names == ["turn", "refusal", "done"]
    assert seen.one("refusal") == {"reason": "ungrounded_no_context", "branch": "epistemic", "redirect": None}
    assert seen.one("done")["data"]["documents"] == [] and world.claude.calls == []
    assert settled_as(world) == NO_CALL


def test_a_failure_before_the_stream_is_an_ordinary_problem(world: AskWorld) -> None:
    """§1.11.3: the quota, the suspended budget and a bad body answer with their own status and no event."""
    stream_ = {"Accept": "text/event-stream"}
    assert_problem(world.ask(headers=stream_, max_documents=9), "invalid-request")
    age_counter(world.db, world.account, "ask_daily", 3)
    refused = world.ask(headers=stream_)
    assert assert_problem(refused, "quota-exceeded")["quota"] == "ask_daily"
    assert leases(world) == [] and world.claude.calls == []


def test_data_holds_no_line_end_a_client_may_split_at(world: AskWorld) -> None:
    """A reader that splits on every Unicode line end (as some HTTP clients do) still finds one ``data`` line."""
    text = "The board\N{LINE SEPARATOR}approved 14\x85extra\N{PARAGRAPH SEPARATOR}trips."
    world.claude.replies.append(reply(f"{text} [D1]"))
    seen = run(world.stream())
    assert sentences(seen) == [text] and "\N{LINE SEPARATOR}" not in seen.text
    assert seen.one("done")["data"]["answer"]["text"] == text


def test_an_event_that_fails_its_checks_is_withheld_and_ends_the_stream(world: AskWorld) -> None:
    """§1.7: each event passes the checks a JSON body does, before it is sent."""
    state = world.app.state.es
    state.response_checks.append(lambda _entry, body: ["synthetic"] if "index" in body else [])
    world.claude.replies.append(reply(GOOD))
    seen = run(world.stream())
    assert seen.names == ["turn", "documents", "error"] and seen.one("error")["status"] == 500
    assert seen.one("error")["type"].endswith("/contract-violation") and FIRST not in seen.text
    assert settled_as(world) == REFUNDED


@pytest.mark.parametrize(
    ("fault", "slug", "status"),
    [(psycopg.OperationalError("synthetic"), "service-unavailable", 503), (KeyError("synthetic"), "internal", 500)],
)
def test_an_unexpected_failure_in_a_turn_is_its_last_event(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch, fault: Exception, slug: str, status: int
) -> None:
    async def fails(*_: Any) -> Any:
        raise fault

    monkeypatch.setattr(ask_module, "_retrieve", fails)
    seen = run(world.stream())
    assert seen.names == ["turn", "error"] and "synthetic" not in seen.text
    assert (seen.one("error")["status"], seen.one("error")["type"].rsplit("/", 1)[-1]) == (status, slug)
    assert settled_as(world) == REFUNDED


# ---- documents that leave during the turn --------------------------------------------------------------------------


def _leaves_before(world: AskWorld, monkeypatch: pytest.MonkeyPatch, name: str, read: int) -> None:
    """``name`` is removed just before the turn's ``read``-th read of its cards."""
    cards, reads = ask_module._cards, [0]

    async def reading(*args: Any) -> Any:
        reads[0] += 1
        if reads[0] == read:
            with world.db.connect() as conn:
                remove(conn, [world.docs[name]])
        return await cards(*args)

    monkeypatch.setattr(ask_module, "_cards", reading)


def test_done_is_the_last_word_on_a_document_removed_after_its_sentence(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _leaves_before(world, monkeypatch, "d1", 2)
    world.claude.replies.append(reply(GOOD))
    seen = run(world.stream())
    assert sentences(seen) == [FIRST, SECOND]
    data = seen.one("done")["data"]
    assert [s["text"] for s in data["answer"]["sentences"]] == [SECOND]
    assert data["refusal"]["reason"] == seen.one("refusal")["reason"] == "low_confidence_partial"
    assert world.wire("d1") not in str(data)


def test_a_sentence_cites_only_documents_the_stream_showed(world: AskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """``d1`` is denied between the pack and its cards. It is still listable, so only the cards tell."""
    cards = ask_module._cards

    async def without_d1(*args: Any) -> Any:
        return tuple(c for c in await cards(*args) if c.document_id != world.wire("d1"))

    monkeypatch.setattr(ask_module, "_cards", without_d1)
    world.claude.replies.append(reply(GOOD))
    seen = run(world.stream())
    assert world.wire("d1") not in seen.text and sentences(seen) == [SECOND]
    assert seen.all("sentence")[0]["index"] == 0


# ---- AC5: silence and the deadline ---------------------------------------------------------------------------------


def test_a_silent_turn_is_kept_alive(world: AskWorld) -> None:
    """REQ-D1-13, silence scaled by 10: the first event within 1 s, no gap over 15 / 10 s, no comment as an event."""
    world.limit(keep_alive_s=1.0)
    world.claude.replies.append(pacing(3.6, f"{FIRST} [D1]\n", 1.4, f"{SECOND} [D2]"))
    seen = run(world.stream(headers=KEY))
    assert seen.names == WHOLE and seen.at("turn") < 1
    assert parsed(seen.text)[1] == seen.text.count(KEEP_ALIVE) >= 4
    times = [t for t, _ in seen.sent]
    assert max(b - a for a, b in pairwise(times)) < 1.5
    assert ": keep-alive" not in run(world.stream(headers=KEY)).text  # a replay is not slow


SHORT = {"start_s": 1.0, "least_left_s": 0.1}
ROOM = 7.0  # seconds: a scaled deadline inside which a busy machine, too, gets through the retrieval to the call


def test_a_slow_reply_is_cut_in_time_to_answer_with_what_it_served(world: AskWorld) -> None:
    """The call ends before the turn, so a reply still running at the turn's end is a partial answer and no error."""
    world.limit(ask_deadline_s=ROOM, margin_s=0.3, ask=SHORT)
    world.claude.replies = [pacing(f"{FIRST} [D1]\n", NEVER, SECOND), pacing(f"{FIRST} [D1]\n", NEVER, SECOND)]
    seen = run(world.stream())
    assert seen.names == ["turn", "documents", "sentence", "refusal", "done"] and seen.at("done") < ROOM
    assert seen.one("refusal")["reason"] == "low_confidence_partial" and settled_as(world) == CALLED
    assert len(world.claude.closed) == 1 and calls(world) == [("settled", "deadline")]
    begun = time.monotonic()
    data = world.ask().json()["data"]
    assert [s["text"] for s in data["answer"]["sentences"]] == [FIRST] and time.monotonic() - begun < ROOM + 0.5


def test_the_call_has_its_own_end_inside_the_turns(world: AskWorld) -> None:
    """§6.7: the whole call is bounded, however much of the turn is left."""
    world.limit(ask={**SHORT, "whole_s": 1.5})
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))
    seen = run(world.stream())
    assert sentences(seen) == [FIRST] and seen.one("refusal")["reason"] == "low_confidence_partial"
    assert seen.returned_at < 10 and calls(world) == [("settled", "deadline")]


@pytest.mark.parametrize("silent", [pacing(NEVER, SECOND), Reply(hold=asyncio.Event())], ids=["mid-stream", "at once"])
def test_a_turn_without_an_outcome_ends_in_an_error(world: AskWorld, silent: Reply) -> None:
    """A timeout mid-stream with nothing served, and one before output after its retry: 503, and nothing is charged."""
    world.limit(ask_deadline_s=ROOM, margin_s=0.3, ask=SHORT)
    world.claude.replies = [silent] * 4
    seen = run(world.stream())
    assert seen.names == ["turn", "documents", "error"] and seen.one("error")["status"] == 503
    assert_problem(world.ask(), "service-unavailable")
    assert settled_as(world) == REFUNDED and seen.at("error") < ROOM


def test_a_retrieval_past_the_deadline_is_a_503_in_both_forms(world: AskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """``ask_deadline_s`` is the whole turn's, whatever is slow, from receipt."""
    world.limit(ask_deadline_s=1.5, margin_s=0.5)

    async def stalls(*_: Any) -> Any:
        await asyncio.sleep(NEVER)

    monkeypatch.setattr(ask_module, "_retrieve", stalls)
    seen = run(world.stream())
    assert seen.names == ["turn", "error"] and seen.one("error")["retry_after"] == 5
    assert 0.9 < seen.at("error") < 1.5
    begun = time.monotonic()
    assert_problem(world.ask(), "service-unavailable")
    assert time.monotonic() - begun < 2.5 and settled_as(world) == REFUNDED and world.claude.calls == []


def test_the_deadline_runs_from_receipt(world: AskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """§9.5: what the request waited before its turn began is part of the 90 s, for the turn and for its stream."""
    take = Leases.of_account

    async def slow(*args: Any) -> Any:
        await asyncio.sleep(1.2)
        return await take(*args)

    async def stalls(*_: Any) -> Any:
        await asyncio.sleep(NEVER)

    monkeypatch.setattr(Leases, "of_account", slow)
    monkeypatch.setattr(ask_module, "_retrieve", stalls)
    world.limit(ask_deadline_s=2.4, margin_s=0.6)
    seen = run(world.stream())
    assert seen.names == ["turn", "error"] and 1.7 < seen.at("error") < 2.4
    assert 2.3 < run(world.stream(stop_reading_at=0)).returned_at < 3.3


# ---- a database that stops answering ---------------------------------------------------------------------------------


@pytest.mark.parametrize("accept", ["text/event-stream", "application/json"])
def test_the_deadline_does_not_wait_for_a_stuck_database(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch, accept: str
) -> None:
    """It answers neither the check of a sentence nor the settlement. The problem goes out in time, and what the turn
    holds is freed once the database answers."""
    settle, back = Claude._settle, asyncio.Event()

    async def unanswered(*_: Any) -> bool:
        await back.wait()
        return True

    async def stuck(*args: Any) -> None:
        await back.wait()
        await settle(*args)

    monkeypatch.setattr(ask_module, "all_listable", unanswered)
    monkeypatch.setattr(Claude, "_settle", stuck)
    world.limit(ask_deadline_s=ROOM, margin_s=0.8, ask=SHORT)
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    async def body() -> Streamed:
        seen = await world.stream(headers={"Accept": accept})
        assert leases(world) == ["claude_slot"]
        back.set()
        await world.app.state.es.services.aclose()
        return seen

    seen = run(body())
    streams = accept == "text/event-stream"
    problem = seen.one("error") if streams else json.loads(seen.text)
    assert problem["status"] == 503 and seen.complete and ROOM - 0.9 < seen.sent[-1][0] < ROOM
    assert seen.names == ["turn", "documents", "error"] if streams else seen.status == 503
    assert settled_as(world) == REFUNDED and calls(world) == [("settled", "closed")]


@pytest.mark.parametrize(("down", "kept"), [(False, 200), (True, None)], ids=["slow", "down"])
def test_done_does_not_wait_for_a_store_that_does_not_answer(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch, down: bool, kept: int | None
) -> None:
    """A slow store ends by itself; with one that fails the claim lapses, and the answer is out either way."""
    complete, back = Claim.complete, asyncio.Event()

    async def storing(claim: Claim, stored: Any) -> bool:
        connect = claim.store.connect

        @asynccontextmanager
        async def unwell() -> AsyncIterator[Any]:
            if down:
                raise psycopg.OperationalError("synthetic")
            await back.wait()
            async with connect() as conn:
                yield conn

        monkeypatch.setattr(claim.store, "connect", unwell)
        return await complete(claim, stored)

    monkeypatch.setattr(Claim, "complete", storing)
    world.claude.replies.append(reply(GOOD))

    async def body() -> Streamed:
        seen = await world.stream(headers=KEY)
        assert records(world) == [None]
        back.set()
        await world.app.state.es.services.aclose()
        return seen

    seen = run(body())
    assert seen.names == WHOLE and seen.complete and seen.returned_at < 10
    assert settled_as(world) == CALLED and records(world) == [kept]


def test_done_does_not_wait_for_a_lease_that_is_not_released(world: AskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    async def stuck(*_: Any) -> None:
        await asyncio.sleep(NEVER)

    monkeypatch.setattr(Leases, "delete", stuck)
    world.claude.replies.append(reply(GOOD))
    seen = run(world.stream())
    assert seen.names == WHOLE and seen.complete and seen.returned_at < 10


# ---- AC1, AC7: clients that leave, or never read --------------------------------------------------------------------


def test_a_client_that_leaves_stops_claude_and_is_charged(world: AskWorld) -> None:
    """REQ-B1-27: within 2 s of the disconnect the stream to Claude is closed, its call is settled, the leases are
    free, and the turn counts. Its claim is free too: a retry runs anew."""
    world.claude.replies = [pacing(f"{FIRST} [D1]\n", NEVER, SECOND), reply(GOOD)]
    left: list[float] = []

    def leaves(seen: Streamed) -> bool:
        if "sentence" in seen.names:
            left.append(time.monotonic())
        return bool(left)

    seen = run(world.stream(headers=KEY, leave_when=leaves))
    assert seen.names == ["turn", "documents", "sentence"] and not seen.complete
    assert len(world.claude.closed) == 1 and world.claude.closed[0] - left[0] < 2
    assert seen.started + seen.returned_at - left[0] < 2
    assert settled_as(world) == CALLED and calls(world) == [("settled", "closed")] and records(world) == []
    again = run(world.stream(headers=KEY))
    assert again.names == WHOLE and daily(world) == {"search_daily": 2, "ask_daily": 2}


def test_a_client_that_leaves_while_claude_is_silent_is_charged(world: AskWorld) -> None:
    """Claude was called and has not answered: its call settles in full, and the turn counts."""
    world.claude.replies.append(Reply(hold=asyncio.Event()))

    async def body() -> None:
        leave = asyncio.Event()
        asked = asyncio.create_task(world.stream(leave=leave))
        await until(lambda: bool(world.claude.bodies()))
        leave.set()
        assert (await asyncio.wait_for(asked, 2)).names == ["turn", "documents"]

    run(body())
    assert settled_as(world) == CALLED and calls(world) == [("orphaned", "interrupted")]


def test_a_client_that_leaves_before_the_call_is_charged_a_search(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stalls(*_: Any) -> Any:
        await asyncio.sleep(NEVER)

    monkeypatch.setattr(ask_module, "_retrieve", stalls)
    seen = run(world.stream(leave_when=lambda seen: "turn" in seen.names))
    assert seen.names == ["turn"] and seen.returned_at < 2
    assert settled_as(world) == NO_CALL and world.claude.calls == []


@pytest.mark.parametrize("fails", [False, True])
def test_a_retrieval_cut_by_its_client_still_meters_what_it_called(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, fails: bool
) -> None:
    """Voyage bills a call whether or not anybody waits for it (Part 05 §5.1.3 step 11), so the retrieval goes on to
    its end; an error it then ends with is logged by its class alone."""
    gone = asyncio.Event()

    async def slow(*args: Any) -> Any:
        found = await retrieve_for_ask(*args)
        await gone.wait()
        if fails:
            raise RetrievalUnavailableError("synthetic", calls=found.calls)
        return found

    monkeypatch.setattr(ask_module, "retrieve_for_ask", slow)

    async def body() -> None:
        seen = await world.stream(leave_when=lambda seen: "turn" in seen.names)
        assert seen.names == ["turn"] and voyage_calls(world.db) == []
        gone.set()
        await world.app.state.es.services.aclose()

    run(body())
    assert voyage_calls(world.db) == ["embed_query", "rerank", "rerank"]  # a short walk searches twice
    assert world.claude.calls == [] and settled_as(world) == NO_CALL
    assert ("work that a request left behind failed: ProblemError" in caplog.text) is fails
    assert "synthetic" not in caplog.text


def test_a_client_that_leaves_as_its_unit_is_taken_is_charged_a_search(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``ask_daily`` row is written and the turn does not know it yet: the unit goes back, as no call is made."""
    upsert, taken = QuotaMeter._upsert, asyncio.Event()

    async def slow_to_return(meter: QuotaMeter, state: Any, quota: str, limit: int) -> int | None:
        used = await upsert(meter, state, quota, limit)
        if quota == "ask_daily":
            assert daily(world) == {"search_daily": 1, "ask_daily": 1}
            taken.set()
            await asyncio.sleep(0.3)
        return used

    monkeypatch.setattr(QuotaMeter, "_upsert", slow_to_return)
    seen = run(world.stream(leave=taken))
    assert seen.names == ["turn", "documents"] and world.claude.bodies() == [] and calls(world) == []
    assert settled_as(world) == NO_CALL


def test_a_connection_that_fails_in_a_send_is_a_client_that_left(world: AskWorld) -> None:
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    def fails(seen: Streamed) -> None:
        if len(seen.sent) == 2:
            raise OSError("synthetic")

    seen = run(world.stream(headers=KEY, before_send=fails))
    assert not seen.complete and settled_as(world) == CALLED and records(world) == []


def test_a_connection_that_fails_before_the_turn_begins_leaves_nothing_held(world: AskWorld) -> None:
    """The stream is closed although nothing of it ran: its lease and claim are free, and nothing was asked."""

    def fails(_: Streamed) -> None:
        raise OSError("synthetic")

    seen = run(world.stream(headers=KEY, before_send=fails))
    assert seen.sent == [] and settled_as(world) == REFUNDED and records(world) == [] and world.embed.calls == []


def test_a_close_goes_on_although_its_request_is_cancelled(world: AskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """The client left, and the server stops while the stream is closing: it still settles, as the client's doing."""
    release, closing = Claim.release, asyncio.Event()

    async def slow(claim: Claim) -> None:
        closing.set()
        await asyncio.sleep(0.2)
        await release(claim)

    monkeypatch.setattr(Claim, "release", slow)
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    async def body() -> None:
        task = asyncio.create_task(world.stream(headers=KEY, leave_when=lambda seen: "sentence" in seen.names))
        await asyncio.wait_for(closing.wait(), 20)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await world.app.state.es.services.aclose()

    run(body())
    assert settled_as(world) == CALLED and records(world) == []


def test_a_client_gone_before_the_first_event_leaves_nothing_behind(world: AskWorld) -> None:
    gone = asyncio.Event()
    gone.set()
    seen = run(world.stream(headers=KEY, leave=gone))
    assert seen.sent == [] and leases(world) == [] and records(world) == []
    assert len(ledger(world)) == 1


@pytest.mark.parametrize("read", [0, 2])
def test_a_client_that_never_reads_is_let_go_at_the_deadline(world: AskWorld, read: int) -> None:
    """The turn does not wait for it: the answer is ready and the leases free long before. The stream ends with the
    deadline; what could not be sent is not stored, and the turn counts."""
    world.limit(ask_deadline_s=ROOM, margin_s=0.3, ask=SHORT)
    world.claude.replies.append(reply(GOOD))
    free: list[float] = []

    async def body() -> Streamed:
        async def watch() -> None:
            await until(lambda: bool(world.claude.bodies()) and not leases(world))
            free.append(time.monotonic())

        watching = asyncio.create_task(watch())
        seen = await world.stream(headers=KEY, stop_reading_at=read)
        await watching
        return seen

    seen = run(body())
    assert len(seen.sent) == read and not seen.complete and ROOM - 0.1 < seen.returned_at < ROOM + 2
    assert free[0] - seen.started < ROOM - 0.3
    assert settled_as(world) == CALLED and calls(world) == [("settled", None)] and records(world) == []


def test_a_server_that_stops_frees_and_settles_what_it_cut(world: AskWorld) -> None:
    """A deploy cancels the request (§9.5): not the client's doing, so nothing is charged; Claude's call is settled
    and the services' close waits for all of it."""
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    async def body() -> None:
        served = asyncio.Event()
        task = asyncio.create_task(
            world.stream(headers=KEY, leave_when=lambda seen: served.set() if "sentence" in seen.names else False)
        )
        await asyncio.wait_for(served.wait(), 10)
        task.cancel()
        await asyncio.sleep(0)
        await world.app.state.es.services.aclose()
        assert leases(world) == [] and records(world) == []  # at the close, and not some time after it
        with pytest.raises(asyncio.CancelledError):
            await task

    run(body())
    assert settled_as(world) == REFUNDED and calls(world) == [("settled", "closed")]


def test_a_server_that_stops_frees_and_refunds_a_json_ask(world: AskWorld) -> None:
    """Its turn is cut as a stream's is, and the services' close waits until it has unwound."""
    world.claude.replies.append(Reply(hold=asyncio.Event()))

    async def body() -> None:
        task = asyncio.create_task(world.stream(headers={**KEY, "Accept": "application/json"}))
        await until(lambda: bool(world.claude.bodies()))
        task.cancel()
        await asyncio.sleep(0)
        await world.app.state.es.services.aclose()
        assert leases(world) == [] and records(world) == [] and settled_as(world) == REFUNDED
        with pytest.raises(asyncio.CancelledError):
            await task

    run(body())
    assert calls(world) == [("orphaned", "interrupted")]


def test_a_json_ask_runs_to_its_end_without_its_client(world: AskWorld) -> None:
    """REQ-B1-27: nobody waits for it, and its key still finds the answer."""
    world.claude.replies.append(pacing(0.2, GOOD))
    gone = asyncio.Event()
    gone.set()
    seen = run(world.stream(headers={**KEY, "Accept": "application/json"}, leave=gone))
    assert seen.sent == [] and world.claude.closed == [] and calls(world) == [("settled", None)]
    assert settled_as(world) == CALLED and records(world) == [200]
    replay = world.ask(headers={**KEY, "Accept": "application/json"})
    assert replay.headers["idempotent-replayed"] == "true"
    assert [s["text"] for s in replay.json()["data"]["answer"]["sentences"]] == [FIRST, SECOND]


# ---- AC7, AC9: replay, concurrency, quotas --------------------------------------------------------------------------


def test_a_lost_answer_is_replayed_event_by_event(world: AskWorld) -> None:
    """REQ-B1-36, REQ-A3-16: ``done`` is sent once the events are stored and the account's lease is free, so whoever
    loses it can ask again at once: the same events, one call, one charge. JSON under the same key is another
    request."""
    at_done: list[tuple[list[int | None], list[str]]] = []

    def sending(seen: Streamed) -> None:
        if seen.names[-1:] == ["sentence"] and len(seen.all("sentence")) == 2:
            at_done.append((records(world), leases(world)))

    world.claude.replies = [reply(GOOD)]
    first = run(world.stream(headers=KEY, before_send=sending))
    assert at_done == [([200], [])]
    again = run(world.stream(headers=KEY))
    assert again.text == first.text and again.headers["idempotent-replayed"] == "true"
    for name in ("content-type", "cache-control", "x-accel-buffering"):
        assert again.headers[name] == first.headers[name]
    assert again.headers["episteme-request-id"] != first.headers["episteme-request-id"]
    assert len(world.claude.bodies()) == 1 and daily(world) == {"search_daily": 1, "ask_daily": 1}
    assert ledger(world) == [(200, "ask_daily", "synthesis"), (200, None, "unmetered")]
    assert_problem(world.ask(headers=KEY), "idempotency-key-reuse")


def test_a_stream_that_ended_in_an_error_is_asked_again(world: AskWorld) -> None:
    """§1.8, §8.6: refunded, not in the ledger, and its claim released."""
    world.claude.replies = [broken(message(GOOD)[:1]), reply(GOOD)]
    assert run(world.stream(headers=KEY)).names == ["turn", "documents", "error"]
    assert settled_as(world) == REFUNDED and records(world) == []
    assert run(world.stream(headers=KEY)).names == WHOLE and settled_as(world) == CALLED


def test_a_second_ask_is_refused_while_a_stream_is_open(world: AskWorld) -> None:
    """REQ-C4-13, REQ-C4-19: in either form, with nothing charged; the open stream goes on."""
    go = asyncio.Event()
    world.claude.replies = [pacing(f"{FIRST} [D1]\n", go, f"{SECOND} [D2]")]
    refused: list[Any] = []

    async def body() -> Streamed:
        opened = asyncio.create_task(world.stream())
        await until(lambda: leases(world) == ["ask", "claude_slot"])
        refused.append(await asyncio.to_thread(world.ask))
        refused.append(await asyncio.to_thread(world.ask, headers={"Accept": "text/event-stream"}))
        go.set()
        return await opened

    seen = run(body())
    for response in refused:
        assert assert_problem(response, "rate-limited")["quota"] == "ask_concurrent"
    assert seen.names == WHOLE and settled_as(world) == CALLED and len(world.claude.bodies()) == 1


def test_the_quota_header_is_the_one_at_the_open(world: AskWorld) -> None:
    """§1.13.3: the unit taken later in the turn does not show."""
    world.claude.replies.append(reply(GOOD))
    seen = run(world.stream())
    shown = quota(httpx2.Response(200, headers=seen.headers))
    assert shown["ask_daily"]["remaining"] == 3 and shown["search_daily"]["remaining"] == 499
    assert daily(world)["ask_daily"] == 1


def test_a_failure_before_output_is_retried_inside_the_stream(world: AskWorld) -> None:
    """REQ-C4-12: the client sees one answer, or after the retry one error with the provider's ``retry-after``."""
    overloaded = failure(529, "overloaded_error", headers={"retry-after": "21"})
    world.claude.replies = [overloaded, reply(GOOD), overloaded, overloaded]
    assert run(world.stream()).names == WHOLE
    assert calls(world) == [("released", "http_529"), ("settled", None)] and settled_as(world) == CALLED
    failed_ = run(world.stream())
    assert failed_.names == ["turn", "documents", "error"] and failed_.one("error")["retry_after"] == 21
    assert len(calls(world)) == 4 and daily(world) == CALLED[0]


# ---- AC2: the metric ------------------------------------------------------------------------------------------------


def test_the_time_from_first_text_to_first_sentence_is_recorded_per_turn(
    world: AskWorld, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-C4-09, §6.13: once a turn that served a sentence, in JSON too; a dropped unit is no sentence."""
    caplog.set_level(logging.INFO, "es.llm.ask")
    names = (FIRST_SENTENCE_TURNS, TEXT_TO_SENTENCE_MS, FIRST_SENTENCE_MS)
    world.claude.replies = [
        pacing(0.3, "No marker.\nThe bo", 0.4, f"{FIRST[6:]} [D1]\n", 0.5, f"{SECOND} [D2]"), reply("NO_ANSWER"),
    ]  # fmt: skip
    before = METRICS.snapshot()
    run(world.stream())
    world.ask()
    turns, since_text, since_receipt = (METRICS.snapshot()[n] - before[n] for n in names)
    assert turns == 1 and 400 <= since_text < 800 and since_text + 300 <= since_receipt
    found = [r.getMessage() for r in caplog.records if "first sentence" in r.getMessage()]
    assert len(found) == 1 and f"{since_text} ms after the first text" in found[0]
    assert all(n in METRICS.render() for n in names)


# ---- over a real connection ------------------------------------------------------------------------------------------


@asynccontextmanager
async def served(world: AskWorld, **options: Any) -> AsyncIterator[tuple[httpx2.AsyncClient, uvicorn.Server]]:
    """The application behind uvicorn on the loopback, as ``python -m es.api`` runs it, and a client of it."""
    config = uvicorn.Config(world.app, host="127.0.0.1", port=0, lifespan="off", log_config=None, **options)
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    await until(lambda: server.started)
    port = server.servers[0].sockets[0].getsockname()[1]
    headers = {"Authorization": f"Bearer {world.key}", "Accept": "text/event-stream"}
    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers=headers) as http:
        yield http, server
    server.should_exit = True
    await asyncio.wait_for(serving, 10)


async def until_sentence(chunks: AsyncIterator[str]) -> str:
    """What a client has read when the first sentence is there."""
    text = ""
    async for chunk in chunks:
        text += chunk
        if "event: sentence" in text and text.endswith("\n\n"):
            return text
    raise AssertionError(text)


def test_a_connection_that_closes_is_a_client_that_left(world: AskWorld) -> None:
    """REQ-B1-27 as the server reports it: the sentence had arrived while Claude was still writing."""
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    async def body() -> None:
        async with served(world) as (http, _):
            async with http.stream("POST", "/v1/ask", json={"question": QUESTION}) as response:
                assert response.status_code == 200 and response.headers["content-type"] == "text/event-stream"
                events, _ = parsed(await until_sentence(response.aiter_text()))
            left = time.monotonic()
            assert [e["event"] for e in events] == ["turn", "documents", "sentence"]
            await until(lambda: not leases(world) and bool(ledger(world)))
            assert world.claude.closed[0] - left < 2

    run(body())
    assert settled_as(world) == CALLED and calls(world) == [("settled", "closed")]


def test_a_stopping_server_cuts_a_stream_after_its_grace_and_refunds_it(world: AskWorld) -> None:
    """§9.5: the server gives a stream ``--timeout-graceful-shutdown`` to finish, then cuts it; the turn settles."""
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))

    async def body() -> None:
        async with served(world, timeout_graceful_shutdown=1) as (http, server):
            async with http.stream("POST", "/v1/ask", json={"question": QUESTION}) as response:
                chunks = response.aiter_text()
                await until_sentence(chunks)
                server.should_exit = True
                with pytest.raises(httpx2.RemoteProtocolError):  # cut: the response has no end
                    [_ async for _ in chunks]
            await world.app.state.es.services.aclose()

    run(body())
    assert settled_as(world) == REFUNDED and calls(world) == [("settled", "closed")]
