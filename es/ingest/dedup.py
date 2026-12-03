"""P4's pure half: fingerprints, rung 3's exact decision and rung 0's recapture classifier (spec Part 04 §4.9;
REQ-A1-06, REQ-A3-02, REQ-A3-08, REQ-C3-12; ADR-008).

The ladder is ``dedup@1``: the rules of the port's ``DedupStage`` and ``NearDupDecision`` with the seeds of its
``ExtractionConfig``, held as versioned configuration (``es.config.dedup``). The database half (candidates through the
block indexes, sketches, review pairs, stars and the election) is ``es.db.dedup``.

Every fingerprint is a pure function of the normalized text (NFC, whitespace collapsed, lower case):

- ``body_sha256``: SHA-256 of the normalized text;
- shingles: its 5-word shingles, each a 64-bit hash with a fixed key (a text under 5 words: its words);
- prose: the shingles minus those of its double-quoted spans of 1 to 600 characters (straight or curly quotes);
- ``simhash64``: the 64-bit Charikar Simhash over the prose shingle hashes, as a signed ``bigint``; a text with fewer
  than 20 prose shingles stores the first 8 bytes of ``body_sha256`` instead, so rung 1 still finds it and rung 2
  cannot link it;
- ``minhash_bands`` (rung 3 only, full-text only): 64 MinHash values of the shingles from a fixed-seed
  multiply-shift family, in 16 bands of 4, one signed 32-bit integer a band.

Hash choice: the port hashed with a library this project does not carry; the spec fixes the construction and a fixed
seed, not the hash, so BLAKE2b (standard library) with fixed personalization strings stands in (ADR-008). No text is
logged or kept here: callers get hashes and measures (I-1).
"""

from __future__ import annotations

import enum
import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import cache

from es.config.dedup import DedupConfig

__all__ = [
    "Decision",
    "DecisionKind",
    "Fingerprints",
    "Measures",
    "Recapture",
    "RecaptureAction",
    "RecaptureClass",
    "classify_recapture",
    "decide",
    "fingerprints",
    "hamming",
    "measures",
    "minhash_bands",
    "normalize",
    "quote_spans",
    "shingles",
    "simhash",
    "sketch_text",
    "to_signed64",
]

_MASK64 = (1 << 64) - 1
_SHINGLE_KEY = b"es.dedup.shingle"  # the fixed seed of the shingle hash (16 bytes, BLAKE2b's personalization)
_BAND_KEY = b"es.dedup.band"
_MINHASH_SEED = "es.dedup.minhash"


def normalize(text: str) -> str:
    """NFC, whitespace collapsed to single spaces (and trimmed), lower case: the text every fingerprint reads."""
    return " ".join(unicodedata.normalize("NFC", text).split()).lower()


def _hash64(value: str) -> int:
    return int.from_bytes(hashlib.blake2b(value.encode("utf-8"), digest_size=8, person=_SHINGLE_KEY).digest(), "big")


def shingles(normalized: str, width: int) -> frozenset[int]:
    """The ``width``-word shingles of a normalized text, hashed; a text shorter than one shingle gives its words'
    hashes, so a short body still compares (the port's rule)."""
    tokens = normalized.split()
    if not tokens:
        return frozenset()
    if len(tokens) < width:
        return frozenset(_hash64(t) for t in tokens)
    return frozenset(_hash64(" ".join(tokens[i : i + width])) for i in range(len(tokens) - width + 1))


@cache
def _quote_patterns(max_chars: int) -> tuple[re.Pattern[str], re.Pattern[str]]:
    return (
        re.compile(f'"([^"\\n]{{1,{max_chars}}}?)"'),
        re.compile(f"“([^”\\n]{{1,{max_chars}}}?)”"),
    )


def quote_spans(text: str, max_chars: int) -> list[str]:
    """The inner texts of the double-quoted spans of 1 to ``max_chars`` characters, straight then curly, in order of
    their start (the port's ``QuoteExtractor``)."""
    found: list[tuple[int, str]] = []
    for pattern in _quote_patterns(max_chars):
        found.extend((m.start(), m.group(1).strip()) for m in pattern.finditer(text))
    return [inner for _, inner in sorted(found, key=lambda item: item[0])]


def simhash(hashes: Iterable[int]) -> int:
    """Charikar's Simhash: bit ``i`` is set when more of the hashes set it than clear it (unsigned)."""
    values = list(hashes)
    out = 0
    for bit in range(64):
        weight = sum(1 if (h >> bit) & 1 else -1 for h in values)
        if weight > 0:
            out |= 1 << bit
    return out


def to_signed64(value: int) -> int:
    """An unsigned 64-bit value as Postgres's signed ``bigint``."""
    value &= _MASK64
    return value - (1 << 64) if value >= 1 << 63 else value


def hamming(a: int, b: int) -> int:
    return ((a ^ b) & _MASK64).bit_count()


@cache
def _multiply_shift(count: int) -> tuple[tuple[int, int], ...]:
    """The fixed-seed multiply-shift family: ``count`` pairs (odd multiplier, addend) of 64 bits each."""
    family = []
    for i in range(count):
        digest = hashlib.sha256(f"{_MINHASH_SEED}/{i}".encode()).digest()
        family.append((int.from_bytes(digest[:8], "big") | 1, int.from_bytes(digest[8:16], "big")))
    return tuple(family)


def minhash_bands(shingle_hashes: frozenset[int], config: DedupConfig) -> tuple[int, ...]:
    """The MinHash values of a non-empty shingle set (``h(x) = (a·x + b mod 2⁶⁴) >> 32``), hashed per band of
    ``rows_per_band`` with the band's position into signed 32-bit integers (``dedup_sketches.minhash_bands``)."""
    if not shingle_hashes:
        raise ValueError("a MinHash needs at least one shingle")
    values = [
        min(((a * x + b) & _MASK64) >> 32 for x in shingle_hashes) for a, b in _multiply_shift(config.minhash_values)
    ]
    rows = config.rows_per_band
    bands = []
    for band, start in enumerate(range(0, len(values), rows)):
        # The band's position is hashed in, so equal values in different bands never collide in the GIN lookup.
        packed = band.to_bytes(2, "big") + b"".join(v.to_bytes(4, "big") for v in values[start : start + rows])
        bands.append(
            int.from_bytes(hashlib.blake2b(packed, digest_size=4, person=_BAND_KEY).digest(), "big", signed=True)
        )
    return tuple(bands)


@dataclass(frozen=True, slots=True)
class Fingerprints:
    """A text's fingerprints. ``full`` and ``prose`` are the shingle sets rung 3 compares (kept in memory only);
    ``bands`` is None unless MinHash was asked for."""

    body_sha256: bytes
    simhash64: int
    full: frozenset[int]
    prose: frozenset[int]
    bands: tuple[int, ...] | None

    @property
    def prose_count(self) -> int:
        return len(self.prose)

    def long_enough(self, config: DedupConfig) -> bool:
        """At least ``min_prose_shingles`` prose shingles: rung 2 and containment may use it."""
        return self.prose_count >= config.min_prose_shingles


def fingerprints(text: str, config: DedupConfig, *, minhash: bool = False) -> Fingerprints:
    """The fingerprints of ``text`` (normalized here). ``minhash``: also the bands, which only a full-text document
    gets and only while rung 3 is on (the caller decides; ``es.db.dedup`` asks for them only then)."""
    norm = normalize(text)
    body_sha256 = hashlib.sha256(norm.encode("utf-8")).digest()
    full = shingles(norm, config.shingle_words)
    quoted = shingles(" ".join(quote_spans(norm, config.quote_max_chars)), config.shingle_words)
    prose = full - quoted
    if len(prose) >= config.min_prose_shingles:
        sim = to_signed64(simhash(prose))
    else:
        sim = int.from_bytes(body_sha256[:8], "big", signed=True)
    bands = minhash_bands(full, config) if minhash and full else None
    return Fingerprints(body_sha256, sim, full, prose, bands)


def sketch_text(body: str | None, title: str, description: str | None, *, guard_failed: bool) -> str:
    """The text a document is sketched and hashed on: its body (a wire or paywalled document's transient body too,
    which is then discarded), or title plus description for a guard-failed capture (so it matches only an identical
    teaser) and for a capture that supplied no body."""
    if guard_failed or body is None:
        return f"{title}\n{description or ''}"
    return body


# ----------------------------------------------------------------------------------------------- rung 3's decision


@dataclass(frozen=True, slots=True)
class Measures:
    """Resemblance (Jaccard) and containment (the share of the smaller set in the other)."""

    resemblance: float
    containment: float

    @property
    def larger(self) -> float:
        return max(self.resemblance, self.containment)


def measures(a: frozenset[int], b: frozenset[int], *, with_containment: bool = True) -> Measures:
    shared = len(a & b)
    union = len(a) + len(b) - shared
    resemblance = shared / union if union else 0.0
    containment = shared / min(len(a), len(b)) if with_containment and a and b else 0.0
    return Measures(resemblance, containment)


class DecisionKind(enum.StrEnum):
    LINK = "link"
    REVIEW = "review"  # written to dedup_review_pairs, never linked
    COMMON_SOURCE_OVERLAP = "common_source_overlap"  # a shared quote: counted, not linked
    NONE = "none"


@dataclass(frozen=True, slots=True)
class Decision:
    kind: DecisionKind
    prose: Measures


def decide(a: Fingerprints, b: Fingerprints, config: DedupConfig, *, hinted: bool) -> Decision:
    """Rung 3's exact decision on two stored bodies' prose sets: link at resemblance ≥ 0.70 or containment ≥ 0.80
    (containment only when each side has ``min_prose_shingles``), both thresholds times 0.85 when ``hinted`` (one side's
    ``rel=canonical`` names the other's ``url_key``); else a review pair when the larger measure is at least 0.50;
    else ``common_source_overlap`` when the raw shingle sets meet the thresholds the prose sets missed."""
    factor = config.prior_relaxation if hinted else 1.0
    resemblance_at, containment_at = config.resemblance * factor, config.containment * factor

    def meets(m: Measures) -> bool:
        return m.resemblance >= resemblance_at or m.containment >= containment_at

    both_long = a.long_enough(config) and b.long_enough(config)
    prose = measures(a.prose, b.prose, with_containment=both_long)
    if meets(prose):
        return Decision(DecisionKind.LINK, prose)
    if prose.larger >= config.review_floor:
        return Decision(DecisionKind.REVIEW, prose)
    full_long = min(len(a.full), len(b.full)) >= config.min_prose_shingles
    if meets(measures(a.full, b.full, with_containment=full_long)):
        return Decision(DecisionKind.COMMON_SOURCE_OVERLAP, prose)
    return Decision(DecisionKind.NONE, prose)


# ------------------------------------------------------------------------------------------------ rung 0, recaptures


class RecaptureClass(enum.StrEnum):
    IDENTICAL = "identical"  # same body_sha256
    COSMETIC = "cosmetic"  # Simhash distance <= simhash_distance
    MATERIAL = "material"  # anything else


class RecaptureAction(enum.StrEnum):
    NONE = "none"  # no text change (identical or cosmetic, or a material capture that is not later)
    REPLACE = "replace"  # a later material capture: M0.8's batch transaction applies §4.9's effects
    FIRST_SEEN_ONLY = "first_seen_only"  # a capture not later than the stored one: only first_seen_at may move


@dataclass(frozen=True, slots=True)
class Recapture:
    """A recapture's class against the reference, what follows from it, and the ``first_seen_at`` the document keeps
    (the earlier of the stored value and the capture's). P3 runs on every capture regardless (§4.9; M0.8)."""

    cls: RecaptureClass
    action: RecaptureAction
    first_seen_at: datetime


def classify_recapture(
    capture: Fingerprints,
    capture_crawled_at: datetime,
    *,
    reference_sha256: bytes,
    reference_simhash64: int,
    stored_crawled_at: datetime,
    stored_first_seen_at: datetime,
    config: DedupConfig,
) -> Recapture:
    """Rung 0: a new capture of a stored ``url_key``. The reference is the capture last embedded
    (``doc_embeddings.source_sha256`` and ``source_simhash64``), or the stored body for a document without a vector
    (``es.db.dedup.recapture_reference`` reads it)."""
    if capture.body_sha256 == reference_sha256:
        cls = RecaptureClass.IDENTICAL
    elif hamming(capture.simhash64, reference_simhash64) <= config.simhash_distance:
        cls = RecaptureClass.COSMETIC
    else:
        cls = RecaptureClass.MATERIAL
    first_seen_at = min(stored_first_seen_at, capture_crawled_at)
    if capture_crawled_at <= stored_crawled_at:
        return Recapture(cls, RecaptureAction.FIRST_SEEN_ONLY, first_seen_at)
    action = RecaptureAction.REPLACE if cls is RecaptureClass.MATERIAL else RecaptureAction.NONE
    return Recapture(cls, action, first_seen_at)
