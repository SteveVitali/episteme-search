"""The ladder's pure half (spec Part 04 §4.9; REQ-A1-06, REQ-A3-02, REQ-A3-08, REQ-C3-12; M0.7 AC 3, 6, 8).

Fingerprints are pure and reproducible (AC 3: pinned ``dedup@1`` vectors, and the same values from fresh interpreters
with different hash seeds); rung 3's exact decision on the fixture pairs (AC 6's decisions; the database half is
``tests/db/test_dedup_ladder.py``); rung 0's classes on one fixture per class (AC 8); and the versioned configuration.
The fixture pages are ``dedup.warc.gz``, read and observed by M0.5's reader and M0.6's S4.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from es.config import dedup as dedup_config
from es.config.dedup import DEDUP_1, DedupConfig, DedupConfigError, load_dedup_config
from es.ingest.dedup import (
    DecisionKind,
    Fingerprints,
    RecaptureAction,
    RecaptureClass,
    classify_recapture,
    decide,
    fingerprints,
    hamming,
    measures,
    minhash_bands,
    normalize,
    quote_spans,
    shingles,
    simhash,
    sketch_text,
    to_signed64,
)
from tests.support.dedup_records import dedup_observed

ROOT = Path(__file__).resolve().parents[2]
RUNG3 = dataclasses.replace(DEDUP_1, version="dedup@1+test-rung3", rung3_enabled=True)
VECTOR_TEXT = (
    "The  Harbor\u00a0Authority approved a plan to repair the old footbridge after a long public hearing on Tuesday "
    'evening, and "the work will begin in the spring" said a spokesperson for the office. '
) * 3


def fp(key: str, config: DedupConfig = DEDUP_1, *, minhash: bool = False) -> Fingerprints:
    observed = dedup_observed()[key]
    o = observed.observation
    return fingerprints(
        sketch_text(o.body_text, o.title, o.description, guard_failed=observed.guard_failed), config, minhash=minhash
    )


# ------------------------------------------------------------------------------------------------ fingerprints


def test_the_normalized_text_is_nfc_with_collapsed_whitespace_in_lower_case() -> None:
    assert normalize("  Cafe\u0301  Bar\n\tBAZ ") == "caf\u00e9 bar baz"  # NFC composes e + U+0301


def test_dedup_1_fingerprints_are_pinned() -> None:
    """A change of any construction (normalization, the shingle hash, the quote rule, Simhash, MinHash) changes these
    and needs a new ``dedup`` version: stored fingerprints are compared across time."""
    f = fingerprints(VECTOR_TEXT, DEDUP_1, minhash=True)
    assert f.body_sha256.hex() == "bfb25dfa1b28ef936f4a47da25a50a0c06a129188a7a0f367a6e7abfbbdcb895"
    assert f.simhash64 == 8113125694671985038
    assert (f.prose_count, len(f.full)) == (32, 33)
    assert f.bands == (
        1437894127, -822492582, 237251475, 1015707786, -1515593499, 1512571387, 109302304, -777837815,
        1754929720, 1355451111, 1308421430, -1080780776, 8778047, 1577792229, 1877405002, -184607243,
    )  # fmt: skip


_CHILD = """
import json, sys
from es.config.dedup import DEDUP_1
from es.ingest.dedup import fingerprints
f = fingerprints(sys.argv[1], DEDUP_1, minhash=True)
print(json.dumps([f.body_sha256.hex(), f.simhash64, sorted(f.full), sorted(f.prose), list(f.bands)]))
"""


def test_the_same_inputs_give_the_same_fingerprints_across_runs() -> None:
    """AC 3: two fresh interpreters with different hash seeds (``str`` hashing differs between them) agree with this
    process."""
    here = fingerprints(VECTOR_TEXT, DEDUP_1, minhash=True)
    expected = [here.body_sha256.hex(), here.simhash64, sorted(here.full), sorted(here.prose), list(here.bands or ())]
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run(
            [sys.executable, "-c", _CHILD, VECTOR_TEXT], cwd=ROOT, env=env, capture_output=True, text=True, check=True
        )
        assert json.loads(out.stdout) == expected


def test_shingles_are_5_word_windows_and_a_short_text_gives_its_words() -> None:
    five = shingles("a b c d e f", 5)
    assert len(five) == 2
    assert shingles("a b c", 5) == shingles("a b c c", 5) and len(shingles("a b c", 5)) == 3
    assert shingles("", 5) == frozenset()


def test_quoted_spans_of_1_to_600_characters_straight_or_curly_are_found_in_order() -> None:
    text = 'He said "one two" and “three four” then "' + "x" * 601 + '"'
    assert quote_spans(text, 600) == ["one two", "three four"]  # a span over 600 characters is not a quote
    assert quote_spans('an empty "" pair', 600) == []
    assert quote_spans('"' + "y" * 600 + '"', 600) == ["y" * 600]


def test_prose_leaves_out_the_quotes_shingles() -> None:
    prose_words = " ".join(f"w{i}" for i in range(30))
    quoted = " ".join(f"q{i}" for i in range(12))
    f = fingerprints(f'{prose_words} "{quoted}"', DEDUP_1)
    assert f.prose == f.full - shingles(normalize(quoted), 5)
    assert f.prose < f.full


def test_simhash_is_charikars_over_the_hashes() -> None:
    assert simhash([0b101, 0b100, 0b001]) == 0b101
    assert simhash([]) == 0
    assert to_signed64((1 << 64) - 1) == -1 and to_signed64(5) == 5
    assert hamming(-1, 0) == 64 and hamming(0b1011, 0b0001) == 2


def test_a_short_text_stores_the_first_8_bytes_of_its_body_hash_as_its_simhash() -> None:
    short = fingerprints("Short text, five words.", DEDUP_1)
    assert short.prose_count < DEDUP_1.min_prose_shingles and not short.long_enough(DEDUP_1)
    assert short.simhash64 == int.from_bytes(short.body_sha256[:8], "big", signed=True) == 2941139492744154480
    long = fingerprints(VECTOR_TEXT * 2, DEDUP_1)
    assert long.long_enough(DEDUP_1)
    assert long.simhash64 == to_signed64(simhash(long.prose))


def test_minhash_is_computed_only_when_asked_and_has_16_signed_32_bit_bands() -> None:
    assert fingerprints(VECTOR_TEXT, DEDUP_1).bands is None
    bands = fingerprints(VECTOR_TEXT, DEDUP_1, minhash=True).bands
    assert bands is not None and len(bands) == 16
    assert all(-(2**31) <= b < 2**31 for b in bands)
    with pytest.raises(ValueError, match="at least one shingle"):
        minhash_bands(frozenset(), DEDUP_1)
    assert fingerprints("", DEDUP_1, minhash=True).bands is None


def test_a_guard_failed_or_bodyless_capture_is_sketched_on_title_plus_description() -> None:
    assert sketch_text("body", "Title", "Desc", guard_failed=True) == "Title\nDesc"
    assert sketch_text(None, "Title", None, guard_failed=False) == "Title\n"
    assert sketch_text("body", "Title", "Desc", guard_failed=False) == "body"
    # so two guard-failed captures match only when their teasers are identical
    assert fingerprints(sketch_text("menu a", "T", "D", guard_failed=True), DEDUP_1).body_sha256 == (
        fingerprints(sketch_text("menu b", "T", "D", guard_failed=True), DEDUP_1).body_sha256
    )


# --------------------------------------------------------------------------------------- the fixture pages' pairs


def test_the_fixture_pages_observe_as_designed() -> None:
    observed = dedup_observed()
    assert {k for k, e in observed.items() if e.guard_failed} == {"menu-sections", "menu-topics"}
    assert all(e.observation.body_text for e in observed.values())


def test_copies_are_exact_or_within_simhash_distance_3() -> None:
    assert fp("wire-1").body_sha256 == fp("wire-2").body_sha256  # rung 1
    assert fp("mirror-original").body_sha256 == fp("mirror-copy").body_sha256
    for a, b in (("wire-1", "wire-3"), ("ap-1", "ap-2"), ("ap-1", "ap-3"), ("ap-2", "ap-3")):
        assert fp(a).body_sha256 != fp(b).body_sha256
        assert hamming(fp(a).simhash64, fp(b).simhash64) <= DEDUP_1.simhash_distance  # rung 2
        assert fp(a).long_enough(DEDUP_1) and fp(b).long_enough(DEDUP_1)


def test_distinct_pages_are_neither_exact_nor_near() -> None:
    pairs = (
        ("menu-sections", "menu-topics"), ("template-1", "template-2"), ("template-2", "template-3"),
        ("template-1", "template-3"), ("wire-1", "ap-1"), ("reprint-original", "reprint-comments"),
        ("trim-original", "trim-copy"), ("quote-a", "quote-b"), ("review-original", "review-rewrite"),
    )  # fmt: skip
    for a, b in pairs:
        assert fp(a).body_sha256 != fp(b).body_sha256
        assert hamming(fp(a).simhash64, fp(b).simhash64) > DEDUP_1.simhash_distance, (a, b)


def test_rung_3s_decision_on_the_fixture_pairs() -> None:
    reprint = decide(fp("reprint-comments"), fp("reprint-original"), RUNG3, hinted=False)
    assert reprint.kind is DecisionKind.LINK
    assert reprint.prose.containment >= RUNG3.containment > reprint.prose.resemblance  # linked by containment
    assert decide(fp("trim-copy"), fp("trim-original"), RUNG3, hinted=False).kind is DecisionKind.LINK
    quote = decide(fp("quote-b"), fp("quote-a"), RUNG3, hinted=False)
    assert quote.kind is DecisionKind.COMMON_SOURCE_OVERLAP
    assert quote.prose.larger < RUNG3.review_floor
    assert measures(fp("quote-a").full, fp("quote-b").full).containment >= RUNG3.containment
    review = decide(fp("review-rewrite"), fp("review-original"), RUNG3, hinted=False)
    assert review.kind is DecisionKind.REVIEW
    assert RUNG3.review_floor <= review.prose.larger < RUNG3.containment
    assert decide(fp("template-1"), fp("template-2"), RUNG3, hinted=False).kind is DecisionKind.NONE


def test_the_rung_3_pairs_share_a_minhash_band_and_unrelated_pages_do_not() -> None:
    def bands(key: str) -> set[int]:
        b = fp(key, RUNG3, minhash=True).bands
        assert b is not None
        return set(b)

    for a, b in (("reprint-original", "reprint-comments"), ("trim-original", "trim-copy"), ("quote-a", "quote-b"),
                 ("review-original", "review-rewrite")):  # fmt: skip
        assert bands(a) & bands(b), (a, b)
    assert not bands("wire-1") & bands("ap-1")


# --------------------------------------------------------------------------------------------- the exact decision


def _side(prose: range, quoted: range = range(0)) -> Fingerprints:
    p = frozenset(prose)
    return Fingerprints(b"", 0, p | frozenset(quoted), p, None)


def test_containment_needs_enough_prose_on_both_sides() -> None:
    small, large = _side(range(10)), _side(range(100))
    assert measures(small.prose, large.prose).containment == 1.0
    assert decide(small, large, RUNG3, hinted=False).kind is DecisionKind.NONE  # 0.1 resemblance, no containment
    big, bigger = _side(range(20)), _side(range(100))
    assert decide(big, bigger, RUNG3, hinted=False).kind is DecisionKind.LINK  # containment 1.0 with 20 each


def test_below_20_prose_shingles_resemblance_alone_decides_and_the_hint_still_relaxes_it() -> None:
    """19 shingles a side: containment is not used (it would be 0.84 and 0.79), so resemblance decides."""
    a = _side(range(19))
    linked = decide(a, _side(range(3, 22)), RUNG3, hinted=False)  # resemblance 16/22 ≈ 0.727
    assert linked.kind is DecisionKind.LINK and linked.prose.containment == 0.0
    near = _side(range(4, 23))  # resemblance 15/23 ≈ 0.652
    assert decide(a, near, RUNG3, hinted=False).kind is DecisionKind.REVIEW
    assert decide(a, near, RUNG3, hinted=True).kind is DecisionKind.LINK  # 0.652 >= 0.70 times 0.85 = 0.595


def test_a_hint_multiplies_both_thresholds_by_0_85() -> None:
    a, b = _side(range(100)), _side(range(36, 136))  # resemblance 64/136 ≈ 0.47, containment 0.64
    assert decide(a, b, RUNG3, hinted=False).kind is DecisionKind.REVIEW
    c, d = _side(range(100)), _side(range(30, 100))  # resemblance 0.70 → links unhinted
    assert decide(c, d, RUNG3, hinted=False).kind is DecisionKind.LINK
    e, f = _side(range(100)), _side(range(26, 126))  # resemblance 74/126 ≈ 0.587, containment 0.74
    assert decide(e, f, RUNG3, hinted=False).kind is DecisionKind.REVIEW
    assert decide(e, f, RUNG3, hinted=True).kind is DecisionKind.LINK  # 0.74 >= 0.80 times 0.85 = 0.68


def test_the_review_floor_and_the_quote_overlap() -> None:
    assert decide(_side(range(100)), _side(range(60, 160)), RUNG3, hinted=False).kind is DecisionKind.NONE
    shared_quote = range(1000, 1400)
    a = _side(range(40), shared_quote)
    b = _side(range(500, 540), shared_quote)
    assert decide(a, b, RUNG3, hinted=False).kind is DecisionKind.COMMON_SOURCE_OVERLAP


# ----------------------------------------------------------------------------------------- rung 0, recaptures

BASE_AT = datetime(2026, 1, 31, 23, 50, tzinfo=UTC)  # the base fixture capture's WARC-Date (synthetic)


def _recapture(key: str) -> tuple[RecaptureClass, RecaptureAction, datetime]:
    base = fp("recapture-base")
    capture = dedup_observed()[key].observation
    r = classify_recapture(
        fp(key),
        capture.crawled_at,
        reference_sha256=base.body_sha256,
        reference_simhash64=base.simhash64,
        stored_crawled_at=BASE_AT,
        stored_first_seen_at=BASE_AT,
        config=DEDUP_1,
    )
    return r.cls, r.action, r.first_seen_at


def test_one_fixture_per_recapture_class() -> None:
    """AC 8: identical, cosmetic and material against the stored body (no vector yet)."""
    assert dedup_observed()["recapture-base"].observation.crawled_at == BASE_AT
    later = dedup_observed()["recapture-identical"].observation.crawled_at
    assert later > BASE_AT
    assert _recapture("recapture-identical") == (RecaptureClass.IDENTICAL, RecaptureAction.NONE, BASE_AT)
    assert _recapture("recapture-cosmetic") == (RecaptureClass.COSMETIC, RecaptureAction.NONE, BASE_AT)
    assert _recapture("recapture-material") == (RecaptureClass.MATERIAL, RecaptureAction.REPLACE, BASE_AT)


def test_an_older_capture_changes_only_first_seen_at() -> None:
    older_at = dedup_observed()["recapture-older"].observation.crawled_at
    assert older_at < BASE_AT
    cls, action, first_seen = _recapture("recapture-older")
    assert (cls, action, first_seen) == (RecaptureClass.MATERIAL, RecaptureAction.FIRST_SEEN_ONLY, older_at)


def test_the_reference_is_whatever_the_caller_passes_the_capture_last_embedded() -> None:
    """Against an embedded reference equal to the material capture, the same capture is identical."""
    material = fp("recapture-material")
    r = classify_recapture(
        material,
        BASE_AT + timedelta(days=2),
        reference_sha256=material.body_sha256,
        reference_simhash64=material.simhash64,
        stored_crawled_at=BASE_AT,
        stored_first_seen_at=BASE_AT,
        config=DEDUP_1,
    )
    assert (r.cls, r.action) == (RecaptureClass.IDENTICAL, RecaptureAction.NONE)


# --------------------------------------------------------------------------------------------- the configuration


def test_the_shipped_configuration_is_dedup_1_with_rung_3_off() -> None:
    config = load_dedup_config()
    assert config == DEDUP_1
    assert config.version == "dedup@1" and config.rung3_enabled is False
    assert (config.resemblance, config.containment, config.review_floor, config.prior_relaxation) == (
        0.70, 0.80, 0.50, 0.85,
    )  # fmt: skip
    assert (config.simhash_distance, config.min_prose_shingles, config.rung3_crawl_window_days) == (3, 20, 7)
    assert (config.rung3_candidate_cap, config.minhash_values, config.minhash_bands, config.rows_per_band) == (
        500, 64, 16, 4,
    )  # fmt: skip


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "dedup.toml"
    path.write_text(text)
    return path


SHIPPED = (ROOT / "config" / "dedup.toml").read_text()


def test_switching_rung_3_on_needs_a_new_pinned_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    on = SHIPPED.replace("rung3_enabled = false", "rung3_enabled = true")
    with pytest.raises(DedupConfigError, match="new version"):
        load_dedup_config(_write(tmp_path, on))
    renamed = on.replace('version = "dedup@1"', 'version = "dedup@2"')
    with pytest.raises(DedupConfigError, match="not a registered version"):
        load_dedup_config(_write(tmp_path, renamed))
    dedup_2 = dataclasses.replace(DEDUP_1, version="dedup@2", rung3_enabled=True)
    monkeypatch.setitem(dedup_config.VERSIONS, "dedup@2", dedup_2)
    assert load_dedup_config(_write(tmp_path, renamed)) == dedup_2
    retuned = renamed.replace("resemblance = 0.70", "resemblance = 0.75")
    with pytest.raises(DedupConfigError, match="new version"):
        load_dedup_config(_write(tmp_path, retuned))  # a pinned version's values are its own


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("resemblance = 0.70", "resemblance = 0.40"),  # the floor would not lie below it
        ("simhash_distance = 3", "simhash_distance = 4"),  # the four block indexes find at most 3
        ("prior_relaxation = 0.85", "prior_relaxation = 1.5"),
        ("minhash_bands = 16", "minhash_bands = 7"),
        ("rung3_candidate_cap = 500", "rung3_candidate_cap = 0"),
        ("rung3_enabled = false", 'rung3_enabled = "no"'),
        ("shingle_words = 5", "shingle_words = 5.5"),
        ('version = "dedup@9"', 'version = "dedup one"'),
        ("[decision]", "[decision]\nextra = 1"),
        ("review_floor = 0.50", ""),
    ],
)
def test_an_invalid_configuration_is_refused(tmp_path: Path, old: str, new: str) -> None:
    text = SHIPPED.replace('version = "dedup@1"', 'version = "dedup@9"').replace(old, new)
    with pytest.raises(DedupConfigError) as refused:
        load_dedup_config(_write(tmp_path, text))
    assert "registered" not in str(refused.value)  # refused for the value itself, before the version lookup
