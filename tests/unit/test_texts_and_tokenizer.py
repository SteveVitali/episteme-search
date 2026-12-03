"""The shared text builders and the offline tokenizer (spec Part 05 §5.2.1, §5.3.2, §5.6.3; Part 05 open item 4;
REQ-C2-07, REQ-C2-27; M0.8 AC 6, 7)."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from es.ingest.texts import (
    EMBEDDING_CAP,
    HEAD_WORDS,
    RERANK_CAP,
    DocumentText,
    embedding_input,
    embedding_text,
    lexical_parts,
    rerank_text,
)
from es.ingest.tokenizer import TOKENIZER_FILE, TokenizerHashError, VoyageTokenizer, voyage_tokenizer
from tests.support.warcgen import canary, english_paragraphs

BODY = "\n\n".join(english_paragraphs("texts-body", 900))


def test_the_four_inputs_of_a_full_text_document() -> None:
    doc = DocumentText("Council votes", "A short summary.", BODY, teaser_only=False)
    tok = voyage_tokenizer()
    assert lexical_parts(doc, head=False).params() == ("Council votes", "A short summary.", BODY)
    head = lexical_parts(doc, head=True).d
    assert head.split() == BODY.split()[:HEAD_WORDS]
    assert embedding_text(doc) == f"Council votes\n\nA short summary.\n\n{BODY}"
    cut = embedding_input(doc, tok)
    assert cut.tokens == EMBEDDING_CAP == tok.count(cut.text) and embedding_text(doc).startswith(cut.text)
    rerank = rerank_text(doc, tok)
    assert rerank.startswith("Council votes\nA short summary.\n") and tok.count(rerank) == RERANK_CAP


def test_a_teaser_only_document_has_headline_and_teaser_in_all_four_and_refuses_a_body() -> None:
    word = canary("TEASER_BODY", "texts-teaser")
    with pytest.raises(ValueError, match="teaser-only"):
        DocumentText("Wire story", "The teaser.", f"{BODY} {word}", teaser_only=True)
    doc = DocumentText("Wire story", "The teaser.", None, teaser_only=True)
    tok = voyage_tokenizer()
    inputs = [
        *lexical_parts(doc, head=False).params(),
        *lexical_parts(doc, head=True).params(),
        embedding_input(doc, tok).text,
        rerank_text(doc, tok),
    ]
    assert embedding_input(doc, tok).text == "Wire story\n\nThe teaser."
    assert all(word not in s for s in inputs) and lexical_parts(doc, head=False).d == ""


def test_empty_fields_are_dropped_from_the_embedding_input() -> None:
    assert embedding_text(DocumentText("Title only", None, "  ", teaser_only=False)) == "Title only"


def test_a_short_input_is_not_cut() -> None:
    cut = embedding_input(DocumentText("A title", "A dek.", "A body.", teaser_only=False), voyage_tokenizer())
    assert cut.text == "A title\n\nA dek.\n\nA body." and 0 < cut.tokens < EMBEDDING_CAP


def test_the_cut_never_exceeds_its_limit_across_byte_level_merges() -> None:
    tok = voyage_tokenizer()
    text = "Ünïcödé — résumé “quotes” 漢字かな交じり文 " * 200
    for limit in (1, 7, 64, 511, 512):
        cut = tok.cut(text, limit)
        assert tok.count(cut.text) == cut.tokens <= limit and text.startswith(cut.text)
    with pytest.raises(ValueError, match="at least one token"):
        tok.cut(text, 0)


def test_the_tokenizer_ships_offline_pinned_by_hash(tmp_path: Path) -> None:
    """Open item 4: the file is in the image (``data/``), loaded from disk, and refused when it differs."""
    assert TOKENIZER_FILE.is_file() and "data" in TOKENIZER_FILE.parts
    assert VoyageTokenizer.from_file().count("Hello world") == 2
    changed = tmp_path / "tokenizer.json.gz"
    changed.write_bytes(gzip.compress(gzip.decompress(TOKENIZER_FILE.read_bytes()) + b" "))
    with pytest.raises(TokenizerHashError):
        VoyageTokenizer.from_file(changed)
