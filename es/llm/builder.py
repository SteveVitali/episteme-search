"""The prompt builder: the one module that reads article text for Claude and puts it in a request (spec Part 02 §2.5;
Part 06 §6.1, §6.2, §6.15; REQ-B2-10, REQ-A2-04, REQ-C4-02, REQ-C4-04, REQ-C4-06).

- **Reading.** ``read_documents`` reads only ``llm_eligible_documents``, ``ai_input`` in the same statement as the
  text, so a denied, teaser-only, removed or out-of-window document is simply not returned. ``build`` refuses a
  document whose ``ai_input`` is not ``allow`` all the same. The lint row ``prompt-builder`` keeps article SQL and the
  construction of a request out of every other module, and this one never imports the SDK.
- **Building.** ``build`` renders the user turn of §6.15 and fixes every setting of §6.1's table. Which documents enter,
  and how their bodies are cut, is the caller's (``es.llm.pack``, ``es.llm.summarize``): a caller passes ranked
  ``DocumentBlock``s, with ``body`` already cut.
- **The input cap.** ``fit`` is §6.2's loop over those ranked blocks. Only a ``FittedRequest`` can be sent, and
  ``call_claude`` refuses one whose size is below the system prompt's or over its route's cap.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from typing import Any, Protocol
from uuid import UUID

import psycopg

from es.config.llm import LlmSettings, Route
from es.llm.rights import DocumentRight, PromptRights, attributed
from es.llm.system_prompt import PROMPT_VERSION, TASK_LINES, SystemPrompt, system_prompt

__all__ = [
    "ASK_INPUT_CAP",
    "MAX_RECOUNTS",
    "SUMMARY_INPUT_ROOM",
    "ClaudeRequest",
    "CountRequest",
    "DocumentBlock",
    "FittedRequest",
    "InputOverCapError",
    "TokenCounter",
    "build",
    "byte_bound",
    "bytes_left",
    "escaped_size",
    "fit",
    "input_cap",
    "key_check_request",
    "read_documents",
    "route_input_cap",
]

ASK_INPUT_CAP = 9_000  # §6.2
SUMMARY_INPUT_ROOM = 3_100  # §6.8: the summary cap is S + 3,100
MAX_RECOUNTS = 2  # §6.2 step 2

_READ = """
SELECT e.document_id, e.ai_input::text, o.name, e.published_at, e.title, e.publisher_description, e.body
  FROM llm_eligible_documents e JOIN outlets o USING (outlet_id)
 WHERE e.document_id = ANY (%s)
"""
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # every control character but newline and tab (§6.2)


@dataclass(frozen=True, slots=True)
class DocumentBlock:
    """One document of a request, in rank order; ``body`` is what the request will hold of it."""

    document_id: UUID
    ai_input: str
    outlet: str
    published: date  # UTC
    headline: str
    description: str | None
    body: str


async def read_documents(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> list[DocumentBlock]:
    """The eligible documents among ``ids``, in that order, with their whole body."""
    rows = await (await conn.execute(_READ, [list(ids)])).fetchall()
    found = {r[0]: DocumentBlock(r[0], r[1], r[2], r[3].astimezone(UTC).date(), r[4], r[5], r[6]) for r in rows}
    return [found[i] for i in dict.fromkeys(ids) if i in found]


@dataclass(frozen=True, slots=True)
class ClaudeRequest:
    """A Messages request before its size is settled; built only by ``build``."""

    route: Route
    model: str
    effort: str
    max_tokens: int
    prompt: SystemPrompt
    user_text: str
    documents: tuple[DocumentRight, ...]

    def count_params(self) -> dict[str, Any]:
        """The body ``count_tokens`` takes: everything that is an input token."""
        return {
            "model": self.model,
            "thinking": {"type": "adaptive"},  # no `display`: the default `omitted` applies (§6.1)
            "output_config": {"effort": self.effort},
            "system": [{"type": "text", "text": self.prompt.text, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": self.user_text}],
        }

    def message_params(self) -> dict[str, Any]:
        return {**self.count_params(), "max_tokens": self.max_tokens}


@dataclass(frozen=True, slots=True)
class CountRequest:
    """What ``call_claude`` takes to count ``request``'s tokens instead of sending it."""

    request: ClaudeRequest


@dataclass(frozen=True, slots=True)
class FittedRequest:
    """``fit``'s result, the only request ``call_claude`` sends. ``input_tokens`` is §6.9's N: the count, or the byte
    bound where no count stands for the final request."""

    request: ClaudeRequest
    input_tokens: int

    @property
    def prompt_rights(self) -> PromptRights:
        return self.request.documents


class InputOverCapError(Exception):
    """One document alone is over the cap; ``input_tokens`` is its size, for a caller that cuts the body again
    (§6.8)."""

    def __init__(self, input_tokens: int) -> None:
        super().__init__(f"one document is over the input cap at {input_tokens} tokens")
        self.input_tokens = input_tokens


def _text(value: str) -> str:
    return html.escape(_CONTROL.sub("", value), quote=False)


def _attribute(value: str) -> str:
    return html.escape(_CONTROL.sub("", value), quote=True)


def _document(number: int, block: DocumentBlock) -> str:
    head = f'<document id="D{number}" outlet="{_attribute(block.outlet)}" published="{block.published.isoformat()}">'
    lines = [head, f"<headline>{_text(block.headline)}</headline>"]
    if block.description:
        lines.append(f"<description>{_text(block.description)}</description>")
    return "\n".join([*lines, f"<body>\n{_text(block.body)}\n</body>", "</document>"])


def build(
    route: Route,
    settings: LlmSettings,
    documents: Sequence[DocumentBlock],
    *,
    question: str | None = None,
    stricter: str | None = None,
    prompt_version: int = PROMPT_VERSION,
) -> ClaudeRequest:
    """The request for ``documents``: Ask's holds its ``question``, a summary's one document and, on a regeneration, the
    ``stricter`` line (§6.15)."""
    if (question is None) is (route == "ask") or (stricter is not None and route == "ask"):
        raise ValueError("an Ask request has a question; a summary has none and may have a stricter line")
    if route == "summary" and len(documents) != 1:
        raise ValueError("a summary request holds one document")
    rights = attributed(
        [DocumentRight(d.document_id, d.ai_input) for d in documents], [d.document_id for d in documents]
    )
    elements = [_document(n, block) for n, block in enumerate(documents, start=1)]
    if route == "ask":
        body = ["<documents>", *elements, "</documents>", f"<question>{_text(question or '')}</question>"]
    else:
        body = [*elements, *([stricter] if stricter else [])]
    chosen = settings.routes[route]
    return ClaudeRequest(
        route, settings.model, chosen.effort, chosen.max_tokens, system_prompt(prompt_version),
        "\n".join([TASK_LINES[route], *body]), rights,
    )  # fmt: skip


KEY_CHECK_WORD = "ping"  # the key check's one fixed user word: no document, no question (Q-120; ADR-098)


def key_check_request(settings: LlmSettings) -> CountRequest:
    """The smallest fixed ``count_tokens`` request of the key check (Part 09 §9.11 ``anthropic-key-refused``): the Ask
    route and model as configured, the system prompt, one user message of one fixed word, and no document."""
    chosen = settings.routes["ask"]
    request = ClaudeRequest(
        "ask", settings.model, chosen.effort, chosen.max_tokens, system_prompt(), KEY_CHECK_WORD, ()
    )
    return CountRequest(request)


def route_input_cap(route: Route, prompt: SystemPrompt) -> int:
    return ASK_INPUT_CAP if route == "ask" else prompt.tokens + SUMMARY_INPUT_ROOM


def input_cap(request: ClaudeRequest) -> int:
    return route_input_cap(request.route, request.prompt)


def byte_bound(request: ClaudeRequest) -> int:
    """§6.2: ``ceil(utf8_bytes / 1.6) + 50`` over the whole request, the system prompt included."""
    size = len(request.prompt.text.encode()) + len(request.user_text.encode())
    return -(-size * 5 // 8) + 50


def bytes_left(request: ClaudeRequest) -> int:
    """How many more bytes ``request`` can take and stay inside its input cap by the byte bound."""
    used = len(request.prompt.text.encode()) + len(request.user_text.encode())
    return (input_cap(request) - 50) * 8 // 5 - used


def escaped_size(text: str) -> int:
    """The UTF-8 bytes ``text`` takes as a text node of the prompt."""
    return len(_text(text).encode())


class TokenCounter(Protocol):
    """``call_claude`` bound to one call's context: the request's token count, or None where it failed or was slow."""

    async def __call__(self, request: ClaudeRequest) -> int | None: ...


async def uncounted(request: ClaudeRequest) -> int | None:
    """A count not asked for: ``fit`` then decides by the byte bound."""
    del request
    return None


async def fit(
    documents: Sequence[DocumentBlock],
    build_with: Callable[[Sequence[DocumentBlock]], ClaudeRequest],
    count: TokenCounter,
) -> tuple[FittedRequest, list[DocumentBlock]]:
    """§6.2 "Input cap": drop from the tail of the ranked ``documents`` until the request fits; returns the request and
    the documents it kept, which are what Claude receives. The first count and at most two recounts are exact; after
    them, or from the first count that fails, the byte bound decides and is the N the reservation uses."""
    kept = list(documents)
    request = build_with(kept)
    cap = input_cap(request)
    counts_left = 1 + MAX_RECOUNTS
    while True:
        tokens = await count(request) if counts_left else None
        counts_left = 0 if tokens is None else counts_left - 1
        size = byte_bound(request) if tokens is None else tokens
        if size <= cap:
            return FittedRequest(request, size), kept
        if len(kept) == 1:
            raise InputOverCapError(size)
        kept.pop()
        request = build_with(kept)
