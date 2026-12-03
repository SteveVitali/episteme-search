"""The shared text builders of one document (spec Part 05 §5.2.1, §5.3.2, §5.6.3; REQ-C2-07, REQ-C2-27; ADR-009).

Four inputs are built from a document's stored fields, here and nowhere else (M1.4's lexical rows and M1.6a's rerank
input call these):

| Input | Content |
|---|---|
| ``tsv`` | headline (weight A), publisher description (B), body (D) |
| ``tsv_head`` | headline (A), publisher description (B), the first 120 whitespace-delimited body words (D) |
| embedding input | headline, description, body, empties dropped, joined by a blank line, cut after the 512th token |
| rerank text | headline, description, body lead, joined by line feeds, cut at 256 tokens |

**Teaser-only** (Q-33): a teaser-only document has no body, so all four hold headline and teaser
(``publisher_description``) only. ``DocumentText`` refuses a body on a teaser-only document, so the transient body of a
wire or paywalled page cannot reach any of the four by mistake (I-4; REQ-C3-14).

The lexical vectors are built in SQL by ``to_tsvector('english', …)`` from the parts ``lexical_parts`` returns, in the
statement that writes them (``TSVECTOR_SQL``), so the publishing code and this module agree on the content.
"""

from __future__ import annotations

from dataclasses import dataclass

from es.ingest.tokenizer import Cut, VoyageTokenizer

__all__ = [
    "EMBEDDING_CAP",
    "HEAD_WORDS",
    "RERANK_CAP",
    "TSVECTOR_SQL",
    "DocumentText",
    "LexicalParts",
    "embedding_input",
    "embedding_text",
    "lexical_parts",
    "rerank_text",
]

EMBEDDING_CAP = 512  # §5.3.1's template: title\n\ndescription\n\nbody|cap=512|v1
RERANK_CAP = 256  # §5.6.3
HEAD_WORDS = 120  # §5.2.1

# One weighted vector from three parts (A, B, D), each a bind parameter.
TSVECTOR_SQL = (
    "setweight(to_tsvector('english', %s), 'A') || setweight(to_tsvector('english', %s), 'B') || "
    "setweight(to_tsvector('english', %s), 'D')"
)


@dataclass(frozen=True, slots=True)
class DocumentText:
    """A document's text as stored: its headline, its declared publisher description and, for a full-text document,
    its body. A teaser-only document has no body (no ``document_texts`` row)."""

    title: str
    description: str | None
    body: str | None
    teaser_only: bool

    def __post_init__(self) -> None:
        if self.teaser_only and self.body is not None:
            raise ValueError("a teaser-only document has no body: its transient body never reaches an input")


@dataclass(frozen=True, slots=True)
class LexicalParts:
    """The three weighted parts of one lexical vector."""

    a: str
    b: str
    d: str

    def params(self) -> tuple[str, str, str]:
        return (self.a, self.b, self.d)


def _head_words(body: str) -> str:
    return " ".join(body.split()[:HEAD_WORDS])


def lexical_parts(doc: DocumentText, *, head: bool) -> LexicalParts:
    """``tsv`` (``head`` False) or ``tsv_head`` (``head`` True)."""
    body = doc.body or ""
    return LexicalParts(doc.title, doc.description or "", _head_words(body) if head else body)


def _fields(doc: DocumentText) -> list[str]:
    """Headline, description, body in order, empty fields dropped (teaser-only: no body)."""
    return [f for f in (doc.title, doc.description, doc.body) if f and f.strip()]


def embedding_text(doc: DocumentText) -> str:
    """§5.3.2 steps 1 and 2: the fields joined with a blank line, before the cut."""
    return "\n\n".join(_fields(doc))


def embedding_input(doc: DocumentText, tokenizer: VoyageTokenizer) -> Cut:
    """§5.3.2 step 3: the input cut at the end of the 512th token of the model's tokenizer."""
    return tokenizer.cut(embedding_text(doc), EMBEDDING_CAP)


def rerank_text(doc: DocumentText, tokenizer: VoyageTokenizer) -> str:
    """§5.6.3: headline, description and body lead joined by line feeds, cut at 256 tokens by §5.3.2's tokenizer."""
    return tokenizer.cut("\n".join(_fields(doc)), RERANK_CAP).text
