"""Ask's context pack (spec Part 06 §6.2, §6.3; REQ-C4-03, REQ-C4-05; I-1, I-2).

Pure functions over documents the prompt builder has read (``es.llm.builder.read_documents``), in rank order:

- ``build_pack`` fills the pack: at most 6,000 estimated tokens, at most 1,200 a document, where the headline, the
  declared description and the lead of the body share a document's part. A document with less than 150 tokens of room,
  or with no room for any of its body, ends the fill. The body is cut at the last paragraph end inside the share, else
  at the last sentence end, else at the last whole word.
- ``shortened`` cuts the pack's one document once more, by size: §6.2's estimate counts words, and a body of very long
  "words" passes it and not the input cap. A headline and description over ``HEAD_BYTES`` end the fill for the same
  reason, so a single document always fits (§6.2 "Input cap").
- ``abstains`` and ``trim_tail`` are §6.3's evidence floor and the trim after it.

A ``PackMember`` holds both the document as sent, which the request is built from, and as stored, which the output gate
tests every unit against (§6.5). The ids ``D1`` to ``Dn`` are positions in the pack. Only the server maps them back to
``doc_`` ids; Claude sees neither those nor a URL.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from es.config.llm import AskFloors
from es.llm.builder import DocumentBlock, escaped_size

__all__ = [
    "DOCUMENT_TOKENS",
    "HEAD_BYTES",
    "MIN_ROOM_TOKENS",
    "PACK_TOKENS",
    "Pack",
    "PackMember",
    "abstains",
    "build_pack",
    "cut_body",
    "cut_to_size",
    "estimate",
    "shortened",
    "trim_tail",
]

PACK_TOKENS = 6_000
DOCUMENT_TOKENS = 1_200
MIN_ROOM_TOKENS = 150
HEAD_BYTES = 4_000  # a headline and description as sent; the longest question, the prompt and these leave a body room
_WORD = re.compile(r"\S+")
_PARAGRAPH_END = re.compile(r"\n")
_SENTENCE_END = re.compile(r"[.!?…][\"'\u201d\u2019)\]]*(?=\s)")


def _tokens(words: int) -> int:
    return -(-words * 11 // 5)  # 2.2 tokens a word, rounded up


def estimate(text: str) -> int:
    """§6.2's estimate: whitespace-separated words times 2.2, rounded up."""
    return _tokens(len(text.split()))


@dataclass(frozen=True, slots=True)
class PackMember:
    """One document of the pack. ``relevance`` is its rerank score, None when it was not reranked."""

    sent: DocumentBlock
    stored: DocumentBlock
    relevance: float | None

    @property
    def document_id(self) -> UUID:
        return self.stored.document_id


@dataclass(frozen=True, slots=True)
class Pack:
    """The documents of one request in rank order: the member at position n is ``Dn``, from 1."""

    members: tuple[PackMember, ...] = ()

    @property
    def ids(self) -> tuple[UUID, ...]:
        return tuple(m.document_id for m in self.members)

    @property
    def sent(self) -> list[DocumentBlock]:
        return [m.sent for m in self.members]

    def get(self, number: str) -> PackMember | None:
        """The member a marker ``[D<number>]`` names, or None: only the ids as they were issued resolve."""
        return next((m for n, m in enumerate(self.members, start=1) if str(n) == number), None)

    def head(self, count: int) -> Pack:
        """The first ``count`` members: what the input cap left (§6.2 "Input cap" drops from the tail)."""
        return Pack(self.members[:count])


def cut_body(body: str, words: int) -> str:
    """The lead of ``body`` in at most ``words`` words, ending at the last paragraph end inside them, failing that at
    the last sentence end, failing both at the last whole word."""
    ends = [m.end() for m in _WORD.finditer(body)]
    if len(ends) <= words:
        return body
    return _cut_at(body, ends[words - 1]) if words > 0 else ""


def _cut_at(body: str, end: int) -> str:
    """``cut_body``'s cut for a share that runs out at ``end``, which may fall inside a word."""
    # One whitespace run past the cut is looked at, so a paragraph or a sentence that ends exactly there counts.
    beyond = _WORD.search(body, end)
    window = body[: beyond.start() if beyond else len(body)]
    for pattern in (_PARAGRAPH_END, _SENTENCE_END):
        found = [m for m in pattern.finditer(window) if window[: m.start()].strip()]
        if found:
            return window[: found[-1].end()].rstrip()
    whole = [m.end() for m in _WORD.finditer(body[: end + 1]) if m.end() <= end]
    return body[: whole[-1] if whole else end]  # a word longer than the share is cut where the share ends


def cut_to_size(body: str, size: int) -> str:
    """The lead of ``body`` in at most ``size`` bytes as sent, cut where ``cut_body`` would cut it."""
    left = size
    for end, ch in enumerate(body):
        left -= escaped_size(ch)
        if left < 0:
            return _cut_at(body, end)
    return body


def shortened(pack: Pack, size: int) -> Pack:
    """``pack``, of one document, with the body cut to ``size`` bytes as sent."""
    [member] = pack.members
    return Pack((replace(member, sent=replace(member.sent, body=cut_to_size(member.sent.body, size))),))


def build_pack(documents: Sequence[DocumentBlock], relevance: Mapping[UUID, float | None]) -> Pack:
    """The pack filled from ``documents``, whole and in rank order."""
    members: list[PackMember] = []
    left = PACK_TOKENS
    for stored in documents:
        room = min(DOCUMENT_TOKENS, left)
        if room < MIN_ROOM_TOKENS:
            break
        head = len(stored.headline.split()) + len((stored.description or "").split())
        body = cut_body(stored.body, room * 5 // 11 - head)
        if not body.strip() or escaped_size(stored.headline + (stored.description or "")) > HEAD_BYTES:
            break
        members.append(PackMember(replace(stored, body=body), stored, relevance.get(stored.document_id)))
        left -= _tokens(head + len(body.split()))
    return Pack(tuple(members))


def abstains(pack: Pack, floors: AskFloors, *, reranked: bool, lexical_matches: int, top_cosine: float | None) -> bool:
    """§6.3's two tests: no context at all, or evidence under the floor. A floor of 0 is disabled."""
    if not pack.members:
        return True
    if reranked:
        scores = [m.relevance for m in pack.members if m.relevance is not None]
        return bool(scores) and max(scores) < floors.min_rerank_score
    if floors.min_dense_cosine <= 0 or lexical_matches:
        return False
    return top_cosine is None or top_cosine < floors.min_dense_cosine


def trim_tail(pack: Pack, floors: AskFloors) -> Pack:
    """From the tail, members scored below ``min_pack_score`` leave, up to the first that reaches it. ``D1`` and
    members without a score always stay."""
    members = list(pack.members)
    for position in range(len(members) - 1, 0, -1):
        score = members[position].relevance
        if score is None:
            continue
        if score >= floors.min_pack_score:
            break
        del members[position]
    return Pack(tuple(members))
