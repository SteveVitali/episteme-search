"""FakeVoyage (spec §11.4.5; REQ-E1-06): the Voyage client every test uses, in two modes, with the faults of §11.4.5.

- **projection** (the default): a 1,024-dimension vector from a seeded random projection of hashed token counts, so
  texts that share words have a higher cosine; rerank scores by lexical overlap. Deterministic: the same text gives
  the same vector in any process (the per-token directions are seeded by BLAKE2b of the token).
- **replay**: strict. A call's key is ``sha256(model, dims, input_type, text)``; a text with no recorded vector fails
  ``unrecorded-call``. A rerank score is keyed ``sha256(model, query, document)`` in ``scores`` (``eval-replay``'s
  recordings, Part 10 §10.12); a pair with no recorded score fails ``unrecorded-call`` too. Every miss is also noted
  in ``misses``, because the search pipeline degrades on a vendor error instead of raising (§5.6.3).
- **faults**: ``timeout``, ``429``, ``5xx``, ``refused`` (the key or account refused, which is permanent) and a batch
  answered ``400``, queued with ``fail_next`` and raised by the next calls in order; ``fail_texts`` answers ``400`` to
  any batch holding one of its texts (the embed stage's bisection finds the one document that fails alone).
- **before_call**: a hook run at the start of every call, before it answers; ``tests/support/xact.py`` uses it to fail
  a test when a database transaction is open around a Voyage call (§5.1.3; M1.6a reuses it).

Usage is the batch's token count by the model tokenizer (``es.ingest.tokenizer``), which is what the provider reports
for a cut input. Every call is recorded before it answers or fails (``tests/fakes/recording.py``), with each text's
token count, so a test reads both what reached the fake and how long it was.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import ClassVar

import numpy as np

from es.ingest.tokenizer import VoyageTokenizer, voyage_tokenizer
from es.vendors.voyage import (
    DIMENSION,
    EmbedResult,
    RerankResult,
    VoyageBadRequestError,
    VoyageError,
    VoyageMalformedAnswerError,
    VoyageRateLimitedError,
    VoyageServerError,
    VoyageTimeoutError,
)
from es.worker.queue import PermanentJobError
from tests.fakes.recording import Recording

__all__ = ["FAULTS", "FakeVoyage", "UnrecordedCallError", "replay_key", "rerank_replay_key"]

FAULTS = {
    "timeout": VoyageTimeoutError,
    "429": VoyageRateLimitedError,
    "5xx": VoyageServerError,
    "400": VoyageBadRequestError,
    "refused": VoyageError,  # any other non-2xx answer (a refused key or account): permanent, the job is ``failed``
    "malformed": VoyageMalformedAnswerError,  # a 2xx that does not cover the inputs, usage unreadable
}
_WORD = re.compile(r"\w+")


class UnrecordedCallError(PermanentJobError):
    """Replay mode met a text it has no recording for."""

    code: ClassVar[str | None] = "unrecorded-call"


def replay_key(model: str, dims: int, input_type: str, text: str) -> str:
    return hashlib.sha256("\x00".join((model, str(dims), input_type, text)).encode()).hexdigest()


def rerank_replay_key(model: str, query: str, document: str) -> str:
    """One rerank score's key, as ``es_eval.variants.rerank_key`` records it."""
    return hashlib.sha256("\x00".join((model, query, document)).encode()).hexdigest()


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
    fail_texts: set[str] = field(default_factory=set)
    before_call: Callable[[], None] | None = None
    scores: Mapping[str, float] = field(default_factory=dict)  # replay mode's rerank recordings
    misses: list[str] = field(default_factory=list)  # replay mode: every key it had no recording for

    def __post_init__(self) -> None:
        if self.mode not in ("projection", "replay"):
            raise ValueError(f"FakeVoyage mode {self.mode!r}")

    def fail_next(self, *faults: str) -> None:
        unknown = set(faults) - set(FAULTS)
        if unknown:
            raise ValueError(f"unknown faults {sorted(unknown)}")
        self.faults.extend(faults)

    def embed(
        self,
        texts: Sequence[str],
        *,
        model: str,
        input_type: str,
        output_dimension: int,
        output_dtype: str,
        timeout: float | None = None,
    ) -> EmbedResult:
        if self.before_call is not None:
            self.before_call()
        counts = self.tokenizer.counts(list(texts))
        self.record(
            "embed",
            texts=list(texts),
            model=model,
            input_type=input_type,
            output_dimension=output_dimension,
            output_dtype=output_dtype,
            token_counts=counts,
            timeout=timeout,
        )
        self.token_counts.extend(counts)
        if self.faults:
            raise FAULTS[self.faults.pop(0)]()
        if output_dimension != DIMENSION or self.fail_texts.intersection(texts):
            raise VoyageBadRequestError()
        vectors = [self._vector(t, model, output_dimension, input_type) for t in texts]
        return EmbedResult(tuple(vectors), sum(counts))

    def rerank(self, query: str, documents: Sequence[str], *, model: str, timeout: float | None = None) -> RerankResult:
        """Lexical overlap: the share of the query's words a document holds; usage is the query's tokens counted once
        per document plus the documents' own."""
        if self.before_call is not None:
            self.before_call()
        self.record("rerank", query=query, documents=list(documents), model=model, timeout=timeout)
        if self.faults:
            raise FAULTS[self.faults.pop(0)]()
        if self.mode == "replay":
            scores = [self._score(model, query, d) for d in documents]
        else:
            words = {w.lower() for w in _WORD.findall(query)}
            scores = [len(words & {w.lower() for w in _WORD.findall(d)}) / (len(words) or 1) for d in documents]
        query_tokens = self.tokenizer.counts([query])[0]
        tokens = sum(self.tokenizer.counts(list(documents))) + query_tokens * len(documents)
        return RerankResult(tuple(scores), tokens)

    def _vector(self, text: str, model: str, dims: int, input_type: str) -> tuple[float, ...]:
        if self.mode == "projection":
            return project(text)
        key = replay_key(model, dims, input_type, text)
        if key not in self.recordings:
            self.misses.append(key)
            raise UnrecordedCallError(key)
        return self.recordings[key]

    def _score(self, model: str, query: str, document: str) -> float:
        key = rerank_replay_key(model, query, document)
        if key not in self.scores:
            self.misses.append(key)
            raise UnrecordedCallError(key)
        return self.scores[key]

    @property
    def embedded_texts(self) -> list[str]:
        return [t for c in self.calls_to("embed") for t in c.inputs["texts"]]
