"""FakeVoyage (spec §11.4.5; REQ-E1-06): the Voyage client every test uses, in two modes, with the faults of §11.4.5.

- **projection** (the default): a 1,024-dimension vector from a seeded random projection of hashed token counts, so
  texts that share words have a higher cosine; rerank scores by lexical overlap. Deterministic: the same text gives
  the same vector in any process (the per-token directions are seeded by BLAKE2b of the token).
- **replay**: strict. A call's key is ``sha256(model, dims, input_type, text)``; a text with no recorded vector fails
  ``unrecorded-call``.
- **faults**: ``timeout``, ``429``, ``5xx`` and a batch answered ``400``, queued with ``fail_next`` and raised by the
  next calls in order.

Usage is the batch's token count by the model tokenizer (``es.ingest.tokenizer``), which is what the provider reports
for a cut input. Every call is recorded before it answers or fails (``tests/fakes/recording.py``), with each text's
token count, so a test reads both what reached the fake and how long it was.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import ClassVar

import numpy as np

from es.ingest.tokenizer import VoyageTokenizer, voyage_tokenizer
from es.vendors.voyage import (
    DIMENSION,
    EmbedResult,
    VoyageBadRequestError,
    VoyageRateLimitedError,
    VoyageServerError,
    VoyageTimeoutError,
)
from es.worker.queue import PermanentJobError
from tests.fakes.recording import Recording

__all__ = ["FAULTS", "FakeVoyage", "UnrecordedCallError", "replay_key"]

FAULTS = {
    "timeout": VoyageTimeoutError,
    "429": VoyageRateLimitedError,
    "5xx": VoyageServerError,
    "400": VoyageBadRequestError,
}
_WORD = re.compile(r"\w+")


class UnrecordedCallError(PermanentJobError):
    """Replay mode met a text it has no recording for."""

    code: ClassVar[str | None] = "unrecorded-call"


def replay_key(model: str, dims: int, input_type: str, text: str) -> str:
    return hashlib.sha256("\x00".join((model, str(dims), input_type, text)).encode()).hexdigest()


@cache
def _direction(token: str) -> np.ndarray:
    seed = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8, person=b"fakevoyage").digest(), "big")
    direction: np.ndarray = np.random.default_rng(seed).standard_normal(DIMENSION)
    return direction


def project(text: str) -> tuple[float, ...]:
    """The projection-mode vector of ``text``: unit length; the zero text gets a fixed unit vector."""
    counts = Counter(w.lower() for w in _WORD.findall(text))
    vector = np.zeros(DIMENSION)
    for token, n in sorted(counts.items()):
        vector += n * _direction(token)
    norm = float(np.linalg.norm(vector))
    if norm == 0.0:
        vector = _direction("")
        norm = float(np.linalg.norm(vector))
    return tuple(float(x) for x in vector / norm)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


@dataclass
class FakeVoyage(Recording):
    mode: str = "projection"
    recordings: Mapping[str, tuple[float, ...]] = field(default_factory=dict)
    tokenizer: VoyageTokenizer = field(default_factory=voyage_tokenizer)
    faults: list[str] = field(default_factory=list)
    token_counts: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.mode not in ("projection", "replay"):
            raise ValueError(f"FakeVoyage mode {self.mode!r}")

    def fail_next(self, *faults: str) -> None:
        unknown = set(faults) - set(FAULTS)
        if unknown:
            raise ValueError(f"unknown faults {sorted(unknown)}")
        self.faults.extend(faults)

    def embed(
        self, texts: Sequence[str], *, model: str, input_type: str, output_dimension: int, output_dtype: str
    ) -> EmbedResult:
        counts = self.tokenizer.counts(list(texts))
        self.record(
            "embed",
            texts=list(texts),
            model=model,
            input_type=input_type,
            output_dimension=output_dimension,
            output_dtype=output_dtype,
            token_counts=counts,
        )
        self.token_counts.extend(counts)
        if self.faults:
            raise FAULTS[self.faults.pop(0)]()
        if output_dimension != DIMENSION:
            raise VoyageBadRequestError()
        vectors = [self._vector(t, model, output_dimension, input_type) for t in texts]
        return EmbedResult(tuple(vectors), sum(counts))

    def rerank(self, query: str, documents: Sequence[str], *, model: str) -> list[float]:
        """Lexical overlap: the share of the query's words a document holds."""
        self.record("rerank", query=query, documents=list(documents), model=model)
        if self.faults:
            raise FAULTS[self.faults.pop(0)]()
        words = {w.lower() for w in _WORD.findall(query)}
        return [len(words & {w.lower() for w in _WORD.findall(d)}) / (len(words) or 1) for d in documents]

    def _vector(self, text: str, model: str, dims: int, input_type: str) -> tuple[float, ...]:
        if self.mode == "projection":
            return project(text)
        key = replay_key(model, dims, input_type, text)
        if key not in self.recordings:
            raise UnrecordedCallError(key)
        return self.recordings[key]

    @property
    def embedded_texts(self) -> list[str]:
        return [t for c in self.calls_to("embed") for t in c.inputs["texts"]]
