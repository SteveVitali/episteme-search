"""``ask_news`` over MCP (Part 07 §7.12; REQ-C5-28, and the MCP legs of REQ-C4-32 and REQ-D1-13; M4a.6).

FakeClaude streams at the pace a test sets; time limits are scaled down with ``AskWorld.limit`` (the shipped ones are
pinned in ``tests/unit/test_limits.py``), and so is the façade's ``generating`` repeat. A client with a
``progressToken`` sees the turn's three stages, ``generating`` again while Claude writes; a client without one sees
the SDK's keep-alive; a closed response stream cancels the Claude stream and settles it as Part 06 §6.9 says; the
turn's deadline gives a tool error in time.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import anyio
import pytest
from mcp.server import _streamable_http_modern as modern

from es.mcp import facade as facade_module
from tests.db.test_ask_stream import FIRST, NEVER, ROOM, SECOND, SHORT, calls, leases, pacing
from tests.support.ask import QUESTION, AskWorld, ask_world, reply
from tests.support.database import Database
from tests.support.mcp import envelope, mcp_session, mcp_stream, sse_messages
from tests.support.pipeline import run, until

STAGES = {"retrieving", "generating", "checking citations"}


@pytest.fixture
def world(db: Database) -> AskWorld:
    return ask_world(db)


def _ask(arguments: dict[str, Any] | None = None, *, progress_token: str | None = "t-1") -> dict[str, Any]:  # noqa: S107 -- a progress token
    body = envelope("tools/call", {"name": "ask_news", "arguments": {"question": QUESTION, **(arguments or {})}})
    if progress_token is not None:
        body["params"]["_meta"]["progressToken"] = progress_token
    return body


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_progress_reports_each_stage_and_repeats_generating(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """REQ-C5-28: with a token, ``retrieving``, ``generating`` (again every 10 s, scaled to 0.3) and ``checking
    citations``, in that order, with a rising count; fixed strings, never content. In both eras."""
    monkeypatch.setattr(facade_module, "GENERATING_EVERY_S", 0.3)
    world.claude.replies.append(pacing(1.0, f"{FIRST} [D1]\n", f"{SECOND} [D2]"))
    seen: list[tuple[float, str | None]] = []

    async def progress(progress: float, total: float | None, message: str | None) -> None:
        seen.append((progress, message))

    async def body() -> Any:
        async with mcp_session(world.app, world.key, mode=mode) as client:
            return await client.call_tool("ask_news", {"question": QUESTION}, progress_callback=progress)

    result = anyio.run(body)
    assert not result.is_error, result.content
    messages = [m for _, m in seen]
    assert messages[0] == "retrieving" and messages[-1] == "checking citations", messages
    assert messages[1:-1] == ["generating"] * len(messages[1:-1]) and len(messages[1:-1]) >= 3, messages
    assert [v for v, _ in seen] == [float(n) for n in range(1, len(seen) + 1)]
    assert set(messages) <= STAGES
    assert "AI-generated answer (" in result.content[0].text


def test_an_abstained_turn_reports_retrieving_only(world: AskWorld) -> None:
    async def body() -> Any:
        found: list[str | None] = []

        async def progress(progress: float, total: float | None, message: str | None) -> None:
            found.append(message)

        async with mcp_session(world.app, world.key) as client:
            result = await client.call_tool("ask_news", {"question": "zebra quantum lighthouse sonnet"},
                                            progress_callback=progress)  # fmt: skip
        return result, found

    result, found = anyio.run(body)
    assert result.is_error and found == ["retrieving"]
    assert world.claude.bodies() == []


def test_without_a_token_no_progress_is_sent_and_the_keep_alive_holds_the_stream(
    world: AskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§7.12 "Keep-alive": the SDK's SSE ping (every 15 s, scaled to 0.2) while Claude is silent; no progress."""
    monkeypatch.setattr(modern, "_SSE_PING_INTERVAL", 0.2)
    world.claude.replies.append(pacing(1.5, f"{FIRST} [D1]\n", f"{SECOND} [D2]"))
    seen = run(mcp_stream(world.app, world.key, _ask(progress_token=None)))
    messages, pings = sse_messages(seen.text)
    assert seen.status == 200 and seen.headers["content-type"] == "text/event-stream"
    assert pings >= 4, seen.text[:400]
    assert [m.get("method") for m in messages] == [None] and "result" in messages[-1]  # the result alone
    assert messages[-1]["result"]["isError"] is False


def test_the_sdk_keeps_alive_every_15_s_in_both_eras() -> None:
    """The shipped interval of both transports (§7.12: within the proxy's write-idle limit, Part 09 §9.5)."""
    from sse_starlette import EventSourceResponse

    assert modern._SSE_PING_INTERVAL == 15.0
    assert EventSourceResponse.DEFAULT_PING_INTERVAL == 15


def test_a_socket_closed_at_1_s_cancels_the_claude_stream_and_settles_it(world: AskWorld) -> None:
    """REQ-C5-28 (10_C5 F6's method): the client leaves 1 s into Claude's reply; the fake stream is closed within 2 s,
    its call settles as §6.9 says for a disconnect after ``message_start``, and the turn's leases are free."""
    world.claude.replies.append(pacing(f"{FIRST} [D1]\n", NEVER, SECOND))
    left: list[float] = []

    async def body() -> Any:
        leave = asyncio.Event()
        asked = asyncio.create_task(mcp_stream(world.app, world.key, _ask(), leave=leave))
        await until(lambda: bool(world.claude.bodies()))
        await asyncio.sleep(1.0)
        left.append(time.monotonic())
        leave.set()
        seen = await asyncio.wait_for(asked, 5)
        await until(lambda: not leases(world), within=2)  # the turn unwinds after the response: its slot, its lease
        return seen

    seen = run(body())
    assert not any("result" in m for m in sse_messages(seen.text)[0])  # nothing answered the client that left
    assert len(world.claude.closed) == 1 and world.claude.closed[0] - left[0] < 2
    assert calls(world) == [("settled", "closed")] and leases(world) == []


def test_the_deadline_fires_and_a_slow_model_ends_within_it(world: AskWorld) -> None:
    """REQ-C5-28's deadline and REQ-D1-13's MCP leg, scaled: a model that never finishes gives a tool error 503
    before ``ask_deadline_s``; one that writes slowly gives the partial answer it served, also in time. (The startup
    check that rejects 91: ``tests/unit/test_limits.py::test_the_ask_deadline_fits_under_the_proxys_write_timeout``.)"""
    world.limit(ask_deadline_s=ROOM, margin_s=0.3, ask=SHORT)
    world.claude.replies = [pacing(NEVER, SECOND)] * 2

    async def call(arguments: dict[str, Any]) -> tuple[Any, float]:
        begun = time.monotonic()
        async with mcp_session(world.app, world.key) as client:
            result = await client.call_tool("ask_news", arguments)
        return result, time.monotonic() - begun

    result, took = anyio.run(call, {"question": QUESTION})
    assert result.is_error and result.structured_content["status"] == 503, result.content
    assert result.content[0].text.startswith("Error 503 service-unavailable: ") and took < ROOM + 0.5
    world.claude.replies = [pacing(f"{FIRST} [D1]\n", NEVER, SECOND)] * 2
    result, took = anyio.run(call, {"question": QUESTION})
    assert not result.is_error and took < ROOM + 0.5, result.content
    data = result.structured_content["data"]
    assert data["refusal"]["reason"] == "low_confidence_partial" and data["answer"]["sentences"][0]["text"] == FIRST
    assert "Partial answer (low_confidence_partial)" in result.content[0].text


def test_the_ai_label_and_model_are_in_content_and_structured_content(world: AskWorld) -> None:
    """REQ-C4-32's MCP leg: a turn that called Claude names its model in both; a turn without a call says so in
    ``content`` and carries ``ai_generated: false`` and ``model: null``."""
    world.claude.replies.append(reply(f"{FIRST} [D1]"))

    async def body(question: str) -> Any:
        async with mcp_session(world.app, world.key) as client:
            return await client.call_tool("ask_news", {"question": question})

    called = anyio.run(body, QUESTION)
    data = called.structured_content["data"]
    assert data["ai_generated"] is True and data["model"]
    assert called.content[0].text.split("\n")[-1 - len(called.structured_content["notices"])] == (
        f"AI-generated answer ({data['model']})."
    )
    none = anyio.run(body, "zebra quantum lighthouse sonnet")
    data = none.structured_content["data"]
    assert data["ai_generated"] is False and data["model"] is None
    assert "No AI model was called; nothing here is AI-generated." in none.content[0].text.split("\n")


def test_ask_concurrent_spans_rest_and_mcp(world: AskWorld) -> None:
    """§7.12 quotas (REQ-C5-28): one open Ask per account across both surfaces. While a REST stream holds the turn,
    ``ask_news`` is a 429 tool error naming ``ask_concurrent``; while ``ask_news`` holds it, REST is refused the same.
    The held turns go on and finish."""
    go, again = asyncio.Event(), asyncio.Event()
    world.claude.replies = [pacing(f"{FIRST} [D1]\n", go, f"{SECOND} [D2]"), pacing(f"{FIRST} [D1]\n", again, SECOND)]

    async def body() -> tuple[Any, Any, Any, Any]:
        held = asyncio.create_task(world.stream())
        await until(lambda: leases(world) == ["ask", "claude_slot"])
        async with mcp_session(world.app, world.key) as client:
            refused = await client.call_tool("ask_news", {"question": QUESTION})
        go.set()
        streamed = await held
        await until(lambda: not leases(world))

        async def over_mcp() -> Any:
            async with mcp_session(world.app, world.key) as client:
                return await client.call_tool("ask_news", {"question": QUESTION})

        held = asyncio.create_task(over_mcp())
        await until(lambda: leases(world) == ["ask", "claude_slot"])
        rest = await asyncio.to_thread(world.ask)
        again.set()
        return refused, streamed, rest, await held

    refused, streamed, rest, answered = run(body())
    assert refused.is_error and refused.structured_content["status"] == 429, refused.content
    assert refused.structured_content["quota"] == "ask_concurrent"
    assert streamed.names[-1] == "done"
    assert rest.status_code == 429 and rest.json()["quota"] == "ask_concurrent"
    assert not answered.is_error, answered.content
