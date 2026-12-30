"""The payload audit (spec Part 10 §10.8 "Judge view", §10.15 "Inputs"; Part 02 §2.10 "Input rule"; REQ-D3-09,
REQ-F3-16; I-4; M1.8a).

Judges, labelers and drafters receive only:

- **authored items**: golden-set queries and questions, and the prompts (:class:`AuthoredItem`, :class:`Prompt`);
- **Claude outputs**: answers and summaries the product produced (:class:`ClaudeOutput`);
- **documents**, read only by :func:`read_documents`: full text from ``llm_eligible_documents`` at the evaluation
  watermark, and, for relevance only, the headline and teaser (the declared description) of teaser-only documents with
  ``ai_input = allow``.

Never text of a denied document, query logs, account data, keys or any user data (Q-34, Q-64). A document view can be
made only by the reader, which seals it with the digest of its fields; :func:`audit` refuses a part whose kind the
purpose does not admit (teaser text goes to relevance only, so faithfulness and Answer-label payloads carry none), a
document view the reader did not make or whose text changed since, and any string a caller names as forbidden (the
canary scan; every builder takes it). Clients accept only the :class:`AuditedPayload` that :func:`audit` returns, so
nothing unaudited is sent, and a session pinned to the run's watermark refuses a payload read at another.

A :class:`PacketPassage` is a cited passage as a disagreement packet holds it (``es_eval.labels.write_packets`` wrote
it from views the reader made, and the operator's screen shows it). It is admitted for Answer labels only: the model
settlement's blind reads (Q-113; :func:`settlement_payload`) see the sentence and its passages, and nothing else.

Authored items and Claude outputs are typed, not read here: their callers (M1.8b's golden-set loader, M3.8's run of
the product) build them from golden files and from the product's outputs. The seal guards against mistakes, not
against code that imports its private token on purpose.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

import psycopg

from es_eval.fingerprint import Prompt

__all__ = [
    "RELEVANCE_SENDABLE_SQL",
    "AuditedPayload",
    "AuthoredItem",
    "ClaudeOutput",
    "DocumentView",
    "PacketPassage",
    "Payload",
    "PayloadRefusedError",
    "Purpose",
    "answer_label_payload",
    "audit",
    "drafting_payload",
    "faithfulness_payload",
    "read_documents",
    "relevance_payload",
    "settlement_payload",
]

JUDGE_WORDS = 600  # §10.8 "Judge view": the first 600 words (the body up to 2,000 for deep-detail queries)
DEEP_DETAIL_WORDS = 2_000


class Purpose(StrEnum):
    RELEVANCE = "relevance"  # Luna's judgments, Opus packets
    DRAFTING = "drafting"  # Luna's drafts
    FAITHFULNESS = "faithfulness"  # Terra
    ANSWER_LABEL = "answer_label"  # Sol and Astra; Astra's GA and GA-N draft review too


class PayloadRefusedError(RuntimeError):
    """A payload holding something no evaluation vendor may receive."""


@dataclass(frozen=True)
class AuthoredItem:
    """An authored golden-set item (a query or a question), by its id."""

    item_id: str
    text: str


@dataclass(frozen=True)
class ClaudeOutput:
    """A Claude output of the product (an answer or a summary), by its id."""

    output_id: str
    text: str


@dataclass(frozen=True)
class PacketPassage:
    """A cited passage of a disagreement packet, by its number in the sentence's citations (from 1)."""

    number: int
    text: str


_SEAL = object()  # only read_documents holds it


@dataclass(frozen=True)
class DocumentView:
    """A document as the reader read it at the watermark. ``body`` is None for a teaser-only document."""

    document_id: UUID
    teaser_only: bool
    outlet: str
    published_at: datetime
    headline: str
    description: str | None
    body: str | None
    watermark: int
    digest: str = field(repr=False)
    _seal: object = field(default=None, repr=False, compare=False)


def _digest(*fields: object) -> str:
    return hashlib.sha256(repr(fields).encode("utf-8")).hexdigest()


def _view_digest(view: DocumentView) -> str:
    return _digest(view.document_id, view.teaser_only, view.outlet, view.published_at, view.headline,
                   view.description, view.body, view.watermark)  # fmt: skip


# Full text: llm_eligible_documents (live, in the window, full text, ai_input = allow, an outlet whose rights class
# allows LLM input and that is neither summary-disabled nor crawl-blocked), at the watermark.
_ELIGIBLE_SQL = """
SELECT d.document_id, false, o.name, d.published_at, d.title, d.publisher_description, d.body
  FROM llm_eligible_documents d JOIN outlets o USING (outlet_id)
 WHERE d.document_id = ANY (%(ids)s::uuid[]) AND d.ingest_seq <= %(watermark)s
"""
# Whether ``read_documents`` would send a ``listable_documents`` row ``d`` for relevance (§10.15), as an SQL
# condition: membership only, no text (the θ check of ``es_eval.theta`` draws only such documents).
RELEVANCE_SENDABLE_SQL = (
    "(EXISTS (SELECT FROM llm_eligible_documents x WHERE x.document_id = d.document_id)"
    " OR (d.content_class = 'teaser_only' AND d.ai_input = 'allow'))"
)
# Relevance only: the headline and teaser of a listable teaser-only document with ai_input = allow, at the watermark.
_TEASER_SQL = """
SELECT d.document_id, true, o.name, d.published_at, d.title, d.publisher_description, NULL::text
  FROM listable_documents d JOIN outlets o USING (outlet_id)
 WHERE d.document_id = ANY (%(ids)s::uuid[]) AND d.ingest_seq <= %(watermark)s
   AND d.content_class = 'teaser_only' AND d.ai_input = 'allow'
"""


def read_documents(
    conn: psycopg.Connection[Any], ids: Sequence[UUID], watermark: int, purpose: Purpose
) -> dict[UUID, DocumentView]:
    """The views of those ``ids`` an evaluation vendor may see for ``purpose``; any other id is absent (a denied,
    removed, out-of-window or later document is never read)."""
    params = {"ids": list(ids), "watermark": watermark}
    queries = [_ELIGIBLE_SQL, _TEASER_SQL] if purpose is Purpose.RELEVANCE else [_ELIGIBLE_SQL]
    views: dict[UUID, DocumentView] = {}
    for sql in queries:
        for row in conn.execute(sql, params).fetchall():
            document_id, teaser, outlet, published, headline, description, body = row
            view = DocumentView(document_id, teaser, outlet, published, headline, description, body, watermark, "")
            views[document_id] = replace(view, digest=_view_digest(view), _seal=_SEAL)
    return views


# Which parts each purpose admits (§10.15 "Inputs"): teaser text for relevance only.
_ADMITS: dict[Purpose, frozenset[str]] = {
    Purpose.RELEVANCE: frozenset({"authored", "document", "teaser"}),
    Purpose.DRAFTING: frozenset({"authored", "document"}),
    Purpose.FAITHFULNESS: frozenset({"authored", "claude", "document"}),
    Purpose.ANSWER_LABEL: frozenset({"authored", "claude", "document", "passage"}),
}

type Part = AuthoredItem | ClaudeOutput | DocumentView | PacketPassage


@dataclass(frozen=True)
class Payload:
    purpose: Purpose
    prompt: Prompt
    parts: tuple[Part, ...]
    words: int = JUDGE_WORDS  # the body words a document part shows


@dataclass(frozen=True)
class AuditedPayload:
    """What a client may send: the prompt's text, the rendered input and the document ids it shows."""

    purpose: Purpose
    prompt: Prompt
    text: str
    document_ids: tuple[UUID, ...]
    watermark: int | None = None  # the watermark its documents were read at; None when it shows none
    _seal: object = field(default=None, repr=False, compare=False)

    @property
    def sealed(self) -> bool:
        return self._seal is _SEAL


def _kind(part: Part) -> str:
    if isinstance(part, AuthoredItem):
        return "authored"
    if isinstance(part, ClaudeOutput):
        return "claude"
    if isinstance(part, DocumentView):
        return "teaser" if part.teaser_only else "document"
    if isinstance(part, PacketPassage):
        return "passage"
    raise PayloadRefusedError(f"a {type(part).__name__} is not an evaluation input (§10.15)")


def _render(part: Part, words: int) -> str:
    if isinstance(part, AuthoredItem):
        return f"[item {part.item_id}]\n{part.text}"
    if isinstance(part, ClaudeOutput):
        return f"[output {part.output_id}]\n{part.text}"
    if isinstance(part, PacketPassage):
        return f"[passage {part.number}]\n{part.text}"
    head = f"[document {part.document_id}]\nOutlet: {part.outlet}\nDate: {part.published_at.date().isoformat()}\n"
    head += f"Headline: {part.headline}\n"
    if part.teaser_only:
        return head + f"Teaser: {part.description or ''}"
    body = " ".join((part.body or "").split()[:words])
    return head + f"Description: {part.description or ''}\nText: {body}"


def audit(payload: Payload, *, forbidden: Iterable[str] = ()) -> AuditedPayload:
    """The audited payload, or ``PayloadRefusedError`` naming the first part no vendor may receive."""
    admits = _ADMITS[payload.purpose]
    if not isinstance(payload.prompt, Prompt):
        raise PayloadRefusedError("the prompt is an authored Prompt")
    if payload.words not in (JUDGE_WORDS, DEEP_DETAIL_WORDS):
        raise PayloadRefusedError(f"a judge view shows {JUDGE_WORDS} or {DEEP_DETAIL_WORDS} words (§10.8)")
    for part in payload.parts:
        kind = _kind(part)
        if kind not in admits:
            raise PayloadRefusedError(f"a {kind} part is not an input of {payload.purpose} (§10.15)")
        if isinstance(part, DocumentView) and (part._seal is not _SEAL or part.digest != _view_digest(part)):
            raise PayloadRefusedError(f"document {part.document_id} was not read by read_documents as it stands")
    text = "\n\n".join(_render(part, payload.words) for part in payload.parts)
    for word in forbidden:
        if word and (word in text or word in payload.prompt.text):
            raise PayloadRefusedError("a forbidden string is in the payload (a canary reached it)")
    views = [part for part in payload.parts if isinstance(part, DocumentView)]
    watermarks = {view.watermark for view in views}
    if len(watermarks) > 1:
        raise PayloadRefusedError(
            f"documents read at several watermarks ({sorted(watermarks)}): one run, one watermark"
        )
    ids = tuple(view.document_id for view in views)
    return AuditedPayload(payload.purpose, payload.prompt, text, ids, watermarks.pop() if watermarks else None, _SEAL)


def relevance_payload(
    prompt: Prompt,
    query: AuthoredItem,
    documents: Sequence[DocumentView],
    *,
    words: int = JUDGE_WORDS,
    forbidden: Iterable[str] = (),
) -> AuditedPayload:
    """One relevance call: the query and its documents (§10.8: 10 a call, in the random order the caller drew)."""
    return audit(Payload(Purpose.RELEVANCE, prompt, (query, *documents), words), forbidden=forbidden)


def drafting_payload(
    prompt: Prompt, documents: Sequence[DocumentView], *, forbidden: Iterable[str] = (), words: int = JUDGE_WORDS
) -> AuditedPayload:
    """A drafter's payload; ``words`` is the judge view's length (§10.8), 2,000 when the drafter must see past the
    first 400 words to tag a deep-detail query (M1.9, ADR-028)."""
    return audit(Payload(Purpose.DRAFTING, prompt, tuple(documents), words), forbidden=forbidden)


def faithfulness_payload(
    prompt: Prompt,
    question: AuthoredItem,
    answer: ClaudeOutput,
    cited: Sequence[DocumentView],
    *,
    words: int = JUDGE_WORDS,
    forbidden: Iterable[str] = (),
) -> AuditedPayload:
    """Terra's input: the question, the answer and its cited documents; teaser text is refused. ``words`` is 2,000 for a
    summary, whose document Claude read past the first 600 words (Part 06 §6.8)."""
    return audit(Payload(Purpose.FAITHFULNESS, prompt, (question, answer, *cited), words), forbidden=forbidden)


def answer_label_payload(
    prompt: Prompt,
    question: AuthoredItem,
    answer: ClaudeOutput,
    cited: Sequence[DocumentView],
    *,
    words: int = JUDGE_WORDS,
    forbidden: Iterable[str] = (),
) -> AuditedPayload:
    """A labeler's input (Sol, Astra): as the judge's, from its own prompt; teaser text is refused."""
    return audit(Payload(Purpose.ANSWER_LABEL, prompt, (question, answer, *cited), words), forbidden=forbidden)


def settlement_payload(
    prompt: Prompt, sentence: ClaudeOutput, passages: Sequence[PacketPassage], *, forbidden: Iterable[str] = ()
) -> AuditedPayload:
    """One blind read of a disagreement (Q-113): the sentence and its cited passages, nothing else."""
    return audit(Payload(Purpose.ANSWER_LABEL, prompt, (sentence, *passages)), forbidden=forbidden)
