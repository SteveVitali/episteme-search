"""Ask's pack, abstain test and tail trim (M3.5 AC4, AC5; REQ-C4-03, REQ-C4-05; spec Part 06 §6.2, §6.3)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest

from es.config.llm import AskFloors, load_llm
from es.llm.builder import ASK_INPUT_CAP, build, byte_bound, bytes_left
from es.llm.pack import (
    DOCUMENT_TOKENS,
    HEAD_BYTES,
    PACK_TOKENS,
    Pack,
    abstains,
    build_pack,
    cut_body,
    estimate,
    shortened,
    trim_tail,
)
from tests.support.claude import block

OFF = AskFloors(0.0, 0.0, 0.0)


def words(n: int, word: str = "w") -> str:
    return " ".join(f"{word}{i}" for i in range(n))


def pack_of(*scores: float | None) -> Pack:
    documents = [block(n) for n in range(1, len(scores) + 1)]
    return build_pack(documents, {d.document_id: s for d, s in zip(documents, scores, strict=True)})


def test_the_estimate_is_2_2_tokens_a_word_rounded_up() -> None:
    assert [estimate(words(n)) for n in (0, 1, 5, 10, 545)] == [0, 3, 11, 22, 1199]


def test_a_body_is_cut_at_a_paragraph_end_then_a_sentence_end_then_a_word() -> None:
    paragraphs = f"{words(4, 'a')}.\n{words(4, 'b')}. {words(4, 'c')}.\n{words(4, 'd')}."
    assert cut_body(paragraphs, 16) == paragraphs  # it fits whole
    assert cut_body(paragraphs, 15) == paragraphs.rsplit("\n", 1)[0]
    assert cut_body(paragraphs, 12) == paragraphs.rsplit("\n", 1)[0]  # a paragraph ending exactly at the share
    assert cut_body(paragraphs, 11) == f"{words(4, 'a')}."
    sentences = f"{words(4, 'a')}. {words(4, 'b')}.” {words(9, 'c')}"
    assert cut_body(sentences, 10) == f"{words(4, 'a')}. {words(4, 'b')}.”"
    assert cut_body(words(20), 7) == words(7)
    assert cut_body(words(20), 0) == ""


def test_the_pack_is_filled_in_rank_order_within_both_budgets() -> None:
    """Every document is cut to its share; the sixth would leave less than 150 tokens, so five fill the pack. Claude's
    ``Dn`` map back only here, and only as issued."""
    documents = [block(n, f"{words(400, 'a')}.\n{words(400, 'b')}.", description=words(20)) for n in range(1, 9)]
    pack = build_pack(documents, {})
    assert pack.ids == tuple(d.document_id for d in documents[: len(pack.members)])
    sizes = [estimate(f"{m.sent.headline} {m.sent.description} {m.sent.body}") for m in pack.members]
    assert all(size <= DOCUMENT_TOKENS for size in sizes) and sum(sizes) <= PACK_TOKENS
    assert PACK_TOKENS - sum(sizes) < 1200
    assert pack.members[0].sent.body == f"{words(400, 'a')}." and pack.members[0].stored is documents[0]
    first, second = pack.get("1"), pack.get("2")
    assert first is pack.members[0] and second is pack.members[1]
    assert [pack.get(n) for n in ("0", "01", "9", "99")] == [None] * 4
    assert pack.head(2).ids == pack.ids[:2]


def test_a_document_without_room_for_its_body_ends_the_fill() -> None:
    crowded = replace(block(2), headline=words(600))
    assert build_pack([block(1), crowded, block(3)], {}).ids == (UUID(int=1),)
    assert build_pack([crowded], {}).members == ()


@pytest.mark.parametrize(
    "body",
    ["\U0001f6a2" * 9_000, "&" * 90_000, "A boat sails.\n" + '{"a":1},' * 4_000, f"{words(40)}. " + "x" * 90_000],
)
def test_a_single_document_always_fits(body: str) -> None:
    """§6.2: the widest question and head the turn takes, and a body whose "words" the estimate cannot see."""
    document = block(1, body, headline="&" * (HEAD_BYTES // 5 - 10), description="\U0001f6a2" * 10)
    pack, question = build_pack([document], {}), "&" * 1_000

    def request(pack: Pack) -> Any:
        return build("ask", load_llm(), pack.sent, question=question)

    bare = request(Pack((replace(pack.members[0], sent=replace(document, body="")),)))
    cut = shortened(pack, bytes_left(bare))
    sent = cut.members[0].sent.body
    assert byte_bound(request(cut)) <= ASK_INPUT_CAP and sent and document.body.startswith(sent)
    assert cut.members[0].stored is document  # the gate still reads the document as stored
    assert shortened(cut, bytes_left(bare)) == cut


def test_a_body_cut_by_size_ends_where_a_body_cut_by_words_does() -> None:
    text = "One boat. Two boats run late & slow"
    pack = build_pack([block(1, text)], {})
    cut = {size: shortened(pack, size).members[0].sent.body for size in (3, 5, 12, 30, 38, 39)}
    assert cut == {3: "One", 5: "One", 12: "One boat.", 30: "One boat.", 38: "One boat.", 39: text}  # & is 5 bytes
    assert shortened(build_pack([block(1, "ab cd ef")], {}), 7).members[0].sent.body == "ab cd"
    assert shortened(build_pack([block(1, "abcdef")], {}), 4).members[0].sent.body == "abcd"


def test_a_head_too_large_to_leave_a_body_room_ends_the_fill() -> None:
    assert build_pack([block(1), replace(block(2), headline="x" * (HEAD_BYTES + 1)), block(3)], {}).ids == (
        UUID(int=1),
    )


@pytest.mark.parametrize(
    ("scores", "floors", "evidence", "abstained"),
    [
        ((), OFF, {}, True),  # (a) no context
        ((0.0,), OFF, {}, False),  # a disabled floor never abstains
        ((0.2, 0.5), AskFloors(0.5, 0.0, 0.0), {}, False),
        ((0.2, 0.49), AskFloors(0.5, 0.0, 0.0), {}, True),
        ((None, 0.49), AskFloors(0.5, 0.0, 0.0), {}, True),  # an unscored candidate is ignored
        ((None, None), AskFloors(0.5, 0.0, 0.0), {}, False),
        ((None,), AskFloors(0.0, 0.4, 0.0), {"reranked": False, "top_cosine": 0.3}, True),
        ((None,), AskFloors(0.0, 0.4, 0.0), {"reranked": False, "top_cosine": 0.4}, False),
        ((None,), AskFloors(0.0, 0.4, 0.0), {"reranked": False, "top_cosine": 0.3, "lexical_matches": 1}, False),
        ((None,), AskFloors(0.0, 0.4, 0.0), {"reranked": False}, True),  # neither leg found anything
        ((0.1,), AskFloors(0.0, 0.4, 0.0), {"top_cosine": 0.3}, False),  # rerank ran: the cosine is not read
    ],
)
def test_the_evidence_floor(scores: Any, floors: AskFloors, evidence: dict[str, Any], abstained: bool) -> None:
    given = {"reranked": True, "lexical_matches": 0, "top_cosine": None, **evidence}
    assert abstains(pack_of(*scores), floors, **given) is abstained


def test_the_tail_under_the_pack_floor_is_trimmed_and_d1_never() -> None:
    floors = AskFloors(0.0, 0.0, 0.5)
    assert len(trim_tail(pack_of(0.1, 0.6, 0.4, 0.2), floors).members) == 2
    assert len(trim_tail(pack_of(0.1, 0.2, 0.3), floors).members) == 1
    assert trim_tail(pack_of(0.9, None, 0.1), floors).ids == (UUID(int=1), UUID(int=2))  # unscored: never trimmed
    assert len(trim_tail(pack_of(0.1, 0.0), OFF).members) == 2
