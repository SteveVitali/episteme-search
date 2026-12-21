"""FakeClaude (spec §11.4.5, Part 06 §6.13; REQ-E1-06): the Messages API behind the real SDK.

The fake is the transport under the pinned client, so a test runs the product's own request building, the SDK's parsing
and error classes, and the host pin; only the wire is replaced. It answers these paths:

- ``POST /v1/messages/count_tokens``: **exact**, by one fixed rule (``count``): the system prompt's measured ``S`` plus
  one token per word or punctuation mark of the user turn. The usage the default reply reports is the same count, so a
  request's count and its bill agree, as they do at the provider.
- ``POST /v1/messages``: the next queued ``Reply``, or a short complete stream. ``stream`` builds one from events,
  ``recorded`` replays a file of ``tests/fixtures/claude/``, ``failure`` answers an HTTP error as the API words it,
  ``broken`` ends a stream after some of its events, ``paced`` sends events with waits between them, and ``in_pieces``
  cuts a reply's bytes anywhere, as a network does. ``closed`` holds when each stream that did not end was closed.

- ``/v1/messages/batches`` (M3.8): ``POST`` takes a Batch, or answers the next of ``batch_replies``; ``GET`` says
  ``in_progress`` ``polls`` times and then ``ended``; its results hold ``batched(params)`` for each request, a message
  by default (``batch_message``) and None for a request the vendor says nothing about; ``DELETE`` forgets it.

Every request is recorded before it is answered (``tests/fakes/recording.py``): ``bodies(path)`` are the request
snapshots, and the canary scan reads all of it. ``before_call`` runs first on each request (``tests/support/xact.py``).
M3.5's protocol and gate cases are replies that ``tests/support/ask.py`` builds and ``respond`` makes from the request.
M3.6's stream and stop cases are the ``ask_*`` files; its error cases are ``failure``, ``hold`` and ``paced``.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from anthropic import AsyncAnthropic

from es.llm.client import CLAUDE, sdk_over
from es.llm.system_prompt import SystemPrompt, system_prompt
from es.vendors.pinned import pinned_async_client_v2
from tests.fakes.recording import Recording

__all__ = [
    "BATCHES",
    "COUNT",
    "FIXTURES",
    "MESSAGES",
    "FakeClaude",
    "Reply",
    "batch_message",
    "broken",
    "failure",
    "in_pieces",
    "message",
    "paced",
    "recorded",
    "stream",
]

MESSAGES = "/v1/messages"
COUNT = "/v1/messages/count_tokens"
BATCHES = "/v1/messages/batches"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude"
REQUEST_ID = "req_fake0000000000000001"
USAGE_LIMIT_MESSAGE = (
    "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01 at 00:00 UTC."
)
_TOKEN = re.compile(r"\w+|[^\w\s]")

type Event = Mapping[str, Any]
type Piece = bytes | float | asyncio.Event  # sent; waited, in seconds; waited for

_PROMPT_VERSIONS = (1, 2)  # the versions of ``es.llm.system_prompt``; a request may be built at either


@dataclass(frozen=True)
class Reply:
    """One answer. ``error`` is raised instead of an answer, or after ``body`` when there is one; ``hold`` is awaited
    before anything is sent, the status line included. ``pieces`` are sent instead of ``body``."""

    body: bytes = b""
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)
    error: Exception | None = None
    hold: asyncio.Event | None = None
    pieces: Sequence[Piece] = ()


def _frame(event: Event) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


def stream(events: Sequence[Event]) -> Reply:
    return Reply("".join(map(_frame, events)).encode(), headers={"content-type": "text/event-stream"})


def paced(*events: Event | float | asyncio.Event) -> Reply:
    """A stream sent event by event: a number waits that many seconds, an ``asyncio.Event`` until it is set."""
    pieces = [_frame(e).encode() if isinstance(e, Mapping) else e for e in events]
    return replace(stream([]), pieces=pieces)


def in_pieces(reply: Reply, size: int) -> Reply:
    """``reply`` with its body cut every ``size`` bytes, inside frames, words and characters."""
    return replace(reply, pieces=[reply.body[n : n + size] for n in range(0, len(reply.body), size)])


def recorded(name: str) -> Reply:
    """The stream of ``tests/fixtures/claude/<name>.sse``."""
    return Reply((FIXTURES / f"{name}.sse").read_bytes(), headers={"content-type": "text/event-stream"})


def message(
    text: str = "Synthetic line. [D1]",
    *,
    usage: Mapping[str, Any] | None = None,
    output_tokens: int = 10,
    thinking_tokens: int = 0,
    stop_reason: str = "end_turn",
    category: str | None = None,
) -> list[Event]:
    """A complete stream's events in the provider's order: a thinking block without text, then one text block."""
    start = {"input_tokens": 1, "output_tokens": 1, **(usage or {})}
    details = {"type": "refusal", "category": category, "explanation": None} if category else None
    final = {"output_tokens": output_tokens, "output_tokens_details": {"thinking_tokens": thinking_tokens}}
    return [
        {"type": "message_start", "message": {
            "id": "msg_fake01", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": start}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "",
                                                                      "signature": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "c3ludGhldGlj"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None, "stop_details": details},
         "usage": final},
        {"type": "message_stop"},
    ]  # fmt: skip


def broken(events: Sequence[Event], error: Exception | None = None) -> Reply:
    """``events``, then the connection fails (``error``) or just ends."""
    return replace(stream(events), error=error)


def failure(
    status: int, kind: str, text: str = "synthetic", *, code: str | None = None, headers: Mapping[str, str] = {}
) -> Reply:  # fmt: skip
    """An HTTP error in the API's error envelope; ``code`` is ``error.details.error_code``."""
    error: dict[str, Any] = {"type": kind, "message": text}
    if code is not None:
        error["details"] = {"error_code": code}
    body = json.dumps({"type": "error", "error": error, "request_id": REQUEST_ID})
    return Reply(body.encode(), status, {"content-type": "application/json", **headers})


def batch_message(text: str = "Synthetic line. [D1]", **changes: Any) -> dict[str, Any]:
    """A succeeded Batch result whose message is ``message(text, **changes)``'s, whole."""
    events = message(text, **changes)
    start, last = events[0]["message"], events[-2]
    content = [{"type": "thinking", "thinking": "", "signature": "c3ludGhldGlj"}, {"type": "text", "text": text}]
    return {"type": "succeeded", "message": {**start, **last["delta"], "content": content,
                                             "usage": {**start["usage"], **last["usage"]}}}  # fmt: skip


class _Body(httpx2.AsyncByteStream):
    def __init__(self, reply: Reply, closed: list[float]) -> None:
        self._reply = reply
        self._closed = closed
        self._ended = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for piece in self._reply.pieces or (self._reply.body,):
            if isinstance(piece, asyncio.Event):
                await piece.wait()
            elif isinstance(piece, bytes):
                yield piece
                await asyncio.sleep(0)
            else:
                await asyncio.sleep(piece)
        self._ended = True
        if self._reply.error is not None:
            raise self._reply.error

    async def aclose(self) -> None:
        if not self._ended:
            self._ended = True
            self._closed.append(time.monotonic())


@dataclass
class FakeClaude(Recording):
    replies: list[Reply] = field(default_factory=list)  # for /v1/messages, in order
    count_replies: list[Reply] = field(default_factory=list)  # for count_tokens, before the exact rule answers
    before_call: Callable[[], None] | None = None
    respond: Callable[[Mapping[str, Any]], Reply] | None = None  # a reply made from the request, when none is queued
    batched: Callable[[Mapping[str, Any]], Mapping[str, Any] | None] | None = None
    batch_replies: list[Reply] = field(default_factory=list)  # for the POST of a Batch, in order
    polls: int = 0
    batches: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # those not deleted, by id
    closed: list[float] = field(default_factory=list)  # ``time.monotonic`` at each close of a stream not at its end

    def sdk(self) -> AsyncAnthropic:
        """The product's SDK client (``sdk_over``) on this fake, behind the product's pin."""
        return sdk_over(pinned_async_client_v2(CLAUDE.pin, inner=httpx2.MockTransport(self._answer)), "synthetic-key")

    def bodies(self, path: str = MESSAGES) -> list[dict[str, Any]]:
        return [dict(c.inputs["body"]) for c in self.calls_to(path)]

    @staticmethod
    def prompt_of(body: Mapping[str, Any]) -> SystemPrompt:
        """The system prompt version the request carries, which must be one of ``es.llm.system_prompt``'s."""
        [text] = [b["text"] for b in body["system"]]
        [found] = [p for p in map(system_prompt, _PROMPT_VERSIONS) if p.text == text]
        return found

    @staticmethod
    def count(body: Mapping[str, Any]) -> int:
        """The exact rule: ``S`` for the system prompt, one token per word or mark of the user turn."""
        return FakeClaude.prompt_of(body).tokens + len(_TOKEN.findall(body["messages"][0]["content"]))

    async def _answer(self, request: httpx2.Request) -> httpx2.Response:
        if self.before_call is not None:
            self.before_call()
        path, body = request.url.path, json.loads(request.content or b"null")
        self.record(path, host=request.url.host, body=body, beta=request.headers.get("anthropic-beta"))
        if path == COUNT:
            counted = Reply(json.dumps({"input_tokens": self.count(body)}).encode())
            reply = self.count_replies.pop(0) if self.count_replies else counted
        elif path == MESSAGES:
            cached = self.prompt_of(body).tokens
            usage = {"input_tokens": self.count(body) - cached, "cache_read_input_tokens": cached}
            said = "Synthetic line." if "Task: SUMMARY" in body["messages"][0]["content"] else "Synthetic line. [D1]"
            made = self.respond(body) if self.respond is not None else stream(message(said, usage=usage))
            reply = self.replies.pop(0) if self.replies else made
        elif path.startswith(BATCHES):
            reply = self._batch(request.method, path.removeprefix(BATCHES).strip("/"), body)
        else:
            raise AssertionError(f"FakeClaude has no {path}")
        if reply.hold is not None:
            await reply.hold.wait()
        if reply.error is not None and not reply.body and not reply.pieces:
            raise reply.error
        headers = {"content-type": "application/json", "request-id": REQUEST_ID, **reply.headers}
        return httpx2.Response(reply.status, headers=headers, stream=_Body(reply, self.closed))

    def _batch(self, method: str, rest: str, body: Any) -> Reply:
        if method == "POST":
            if self.batch_replies:
                return self.batch_replies.pop(0)
            rest = f"msgbatch_fake{len(self.batches) + 1:02d}"
            self.batches[rest] = body["requests"]
        batch_id, _, part = rest.partition("/")
        requests = self.batches[batch_id]
        if method == "DELETE":
            del self.batches[batch_id]
            return Reply(json.dumps({"id": batch_id, "type": "message_batch_deleted"}).encode())
        if part == "results":
            results = [(r["custom_id"], self._result(r["params"])) for r in requests]
            lines = [json.dumps({"custom_id": i, "result": made}) for i, made in results if made is not None]
            return Reply("\n".join(lines).encode(), headers={"content-type": "application/x-jsonl"})
        waiting = method == "POST" or self.polls > 0
        self.polls -= method == "GET" and self.polls > 0
        counts = dict.fromkeys(("canceled", "errored", "expired", "processing", "succeeded"), 0)
        state = {
            "id": batch_id, "type": "message_batch", "processing_status": "in_progress" if waiting else "ended",
            "request_counts": counts, "created_at": "2026-12-15T00:00:00Z", "expires_at": "2026-12-16T00:00:00Z",
            "ended_at": None, "archived_at": None, "cancel_initiated_at": None,
            "results_url": None if waiting else f"https://api.anthropic.com{BATCHES}/{batch_id}/results",
        }  # fmt: skip
        return Reply(json.dumps(state).encode())

    def _result(self, params: Mapping[str, Any]) -> Mapping[str, Any] | None:
        if self.batched is not None:
            return self.batched(params)
        cached = self.prompt_of(params).tokens
        said = "Synthetic line." if "Task: SUMMARY" in params["messages"][0]["content"] else "Synthetic line. [D1]"
        usage = {"input_tokens": self.count(params) - cached, "cache_read_input_tokens": cached}
        return batch_message(said, usage=usage)
