"""FakeClaude (spec §11.4.5, Part 06 §6.13; REQ-E1-06): the Messages API behind the real SDK.

The fake is the transport under the pinned client, so a test runs the product's own request building, the SDK's parsing
and error classes, and the host pin; only the wire is replaced. It answers two paths:

- ``POST /v1/messages/count_tokens``: **exact**, by one fixed rule (``count``): the system prompt's measured ``S`` plus
  one token per word or punctuation mark of the user turn. The usage the default reply reports is the same count, so a
  request's count and its bill agree, as they do at the provider.
- ``POST /v1/messages``: the next queued ``Reply``, or a short complete stream. ``stream`` builds one from events,
  ``recorded`` replays a file of ``tests/fixtures/claude/``, ``failure`` answers an HTTP error as the API words it, and
  ``broken`` ends a stream after some of its events.

Every request is recorded before it is answered (``tests/fakes/recording.py``): ``bodies(path)`` are the request
snapshots, and the canary scan reads all of it. ``before_call`` runs first on each request (``tests/support/xact.py``).
M3.5's protocol and gate cases are replies that ``tests/support/ask.py`` builds and ``respond`` makes from the request;
M3.6 adds the stream, stop and error cases.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from anthropic import AsyncAnthropic

from es.llm.client import CLAUDE, sdk_over
from es.llm.system_prompt import system_prompt
from es.vendors.pinned import pinned_async_client_v2
from tests.fakes.recording import Recording

__all__ = ["COUNT", "FIXTURES", "MESSAGES", "FakeClaude", "Reply", "broken", "failure", "message", "recorded", "stream"]

MESSAGES = "/v1/messages"
COUNT = "/v1/messages/count_tokens"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude"
REQUEST_ID = "req_fake0000000000000001"
USAGE_LIMIT_MESSAGE = (
    "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01 at 00:00 UTC."
)
_TOKEN = re.compile(r"\w+|[^\w\s]")

type Event = Mapping[str, Any]


@dataclass(frozen=True)
class Reply:
    """One answer. ``error`` is raised instead of an answer, or after ``body`` when there is one; ``hold`` is awaited
    before anything is sent."""

    body: bytes = b""
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)
    error: Exception | None = None
    hold: asyncio.Event | None = None


def stream(events: Sequence[Event]) -> Reply:
    frames = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return Reply(frames.encode(), headers={"content-type": "text/event-stream"})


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


class _Body(httpx2.AsyncByteStream):
    def __init__(self, reply: Reply) -> None:
        self._reply = reply

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._reply.body
        if self._reply.error is not None:
            raise self._reply.error


@dataclass
class FakeClaude(Recording):
    replies: list[Reply] = field(default_factory=list)  # for /v1/messages, in order
    count_replies: list[Reply] = field(default_factory=list)  # for count_tokens, before the exact rule answers
    before_call: Callable[[], None] | None = None
    respond: Callable[[Mapping[str, Any]], Reply] | None = None  # a reply made from the request, when none is queued

    def sdk(self) -> AsyncAnthropic:
        """The product's SDK client (``sdk_over``) on this fake, behind the product's pin."""
        return sdk_over(pinned_async_client_v2(CLAUDE.pin, inner=httpx2.MockTransport(self._answer)), "synthetic-key")

    def bodies(self, path: str = MESSAGES) -> list[dict[str, Any]]:
        return [dict(c.inputs["body"]) for c in self.calls_to(path)]

    @staticmethod
    def count(body: Mapping[str, Any]) -> int:
        """The exact rule: ``S`` for the system prompt, one token per word or mark of the user turn."""
        assert [b["text"] for b in body["system"]] == [system_prompt().text]
        return system_prompt().tokens + len(_TOKEN.findall(body["messages"][0]["content"]))

    async def _answer(self, request: httpx2.Request) -> httpx2.Response:
        if self.before_call is not None:
            self.before_call()
        path, body = request.url.path, json.loads(request.content)
        self.record(path, host=request.url.host, body=body, beta=request.headers.get("anthropic-beta"))
        if path == COUNT:
            counted = Reply(json.dumps({"input_tokens": self.count(body)}).encode())
            reply = self.count_replies.pop(0) if self.count_replies else counted
        elif path == MESSAGES:
            usage = {"input_tokens": self.count(body) - system_prompt().tokens,
                     "cache_read_input_tokens": system_prompt().tokens}  # fmt: skip
            made = self.respond(body) if self.respond is not None else stream(message(usage=usage))
            reply = self.replies.pop(0) if self.replies else made
        else:
            raise AssertionError(f"FakeClaude has no {path}")
        if reply.hold is not None:
            await reply.hold.wait()
        if reply.error is not None and not reply.body:
            raise reply.error
        headers = {"content-type": "application/json", "request-id": REQUEST_ID, **reply.headers}
        return httpx2.Response(reply.status, headers=headers, stream=_Body(reply))
