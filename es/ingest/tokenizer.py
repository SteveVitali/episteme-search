"""The model tokenizer that cuts the embedding input and the rerank text (spec Part 05 §5.3.2, §5.6.3; REQ-C2-07).

The file is ``data/tokenizers/voyage-4-lite/tokenizer.json.gz``: ``voyage-4-lite``'s own tokenizer, an image artifact
pinned by hash and loaded from disk (open item 4, answered at M0.8: it ships offline; ADR-009). Both SHA-256s are
checked before it is parsed, so a changed file refuses to load rather than silently changing every cut. ``tokenizers``
is ``voyageai``'s own dependency in ``uv.lock``; nothing here reaches the network (``Tokenizer.from_str``).

``cut`` ends a text at the end of its ``n``-th token, so the provider sees at most ``n`` tokens and the cost is set on
this side (§5.3.2 step 3). Counts are of the text's own tokens: the tokenizer adds no special tokens to a document.
"""

from __future__ import annotations

import gzip
import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from tokenizers import Tokenizer

__all__ = [
    "TOKENIZER_FILE",
    "TOKENIZER_GZ_SHA256",
    "TOKENIZER_JSON_SHA256",
    "Cut",
    "TokenizerHashError",
    "VoyageTokenizer",
    "voyage_tokenizer",
]

TOKENIZER_FILE = Path(__file__).resolve().parents[2] / "data" / "tokenizers" / "voyage-4-lite" / "tokenizer.json.gz"
TOKENIZER_GZ_SHA256 = "89ecb65287a14b57d7550a86939a4996abbfb2be6298dc1b9e92b77b62a2a588"
TOKENIZER_JSON_SHA256 = "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539"


class TokenizerHashError(RuntimeError):
    """The tokenizer file is not the pinned one."""


@dataclass(frozen=True, slots=True)
class Cut:
    """A text cut at a token bound: the kept text and its token count (at most the bound)."""

    text: str
    tokens: int


class VoyageTokenizer:
    def __init__(self, tokenizer: Tokenizer) -> None:
        tokenizer.no_truncation()
        tokenizer.no_padding()
        self._tokenizer = tokenizer

    @classmethod
    def from_file(cls, path: Path = TOKENIZER_FILE) -> VoyageTokenizer:
        packed = path.read_bytes()
        if hashlib.sha256(packed).hexdigest() != TOKENIZER_GZ_SHA256:
            raise TokenizerHashError(f"{path.name}: SHA-256 differs from the pinned file")
        raw = gzip.decompress(packed)
        if hashlib.sha256(raw).hexdigest() != TOKENIZER_JSON_SHA256:
            raise TokenizerHashError(f"{path.name}: the decompressed tokenizer differs from the pinned file")
        return cls(Tokenizer.from_str(raw.decode("utf-8")))

    def count(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def counts(self, texts: list[str]) -> list[int]:
        return [len(e.ids) for e in self._tokenizer.encode_batch(texts, add_special_tokens=False)]

    def cut(self, text: str, limit: int) -> Cut:
        """``text`` up to the end of its ``limit``-th token (all of it when it has no more). The kept prefix is
        re-counted, so the result never exceeds ``limit`` even where a byte-level merge spans the cut."""
        if limit <= 0:
            raise ValueError("a cut keeps at least one token")
        encoding = self._tokenizer.encode(text, add_special_tokens=False)
        if len(encoding.ids) <= limit:
            return Cut(text, len(encoding.ids))
        end = encoding.offsets[limit - 1][1]
        while True:
            kept = text[:end]
            n = self.count(kept)
            if n <= limit:
                return Cut(kept, n)
            end -= 1  # pragma: no cover - a merge across the cut that re-encodes longer; trims one character


@cache
def voyage_tokenizer() -> VoyageTokenizer:
    """The process's tokenizer, loaded once from the shipped file."""
    return VoyageTokenizer.from_file()
