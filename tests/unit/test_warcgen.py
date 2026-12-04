"""The synthetic WARC generator (spec §11.4.4; REQ-E1-05; M0.5 AC 6) and the canary helper (§11.5.2's word rule,
which the shared normalizer keeps whole)."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from collections import Counter

import pytest
from warcio.archiveiterator import ArchiveIterator

from es.guard.verbatim import words as words_of
from es.registry.hosts import prefilter_outcome
from tests.support.registry import RESERVED_SUFFIXES, fixture_matcher
from tests.support.warcgen import (
    CANARY_CLASSES,
    CANARY_FILES,
    CANARY_WORD,
    DEDUP_FILES,
    FILES,
    FIXTURES,
    LISTINGS,
    MANIFEST,
    PIPELINE_FILES,
    S4_FILES,
    build,
    canary,
    main,
    plant,
)


def _manifest() -> dict[str, dict[str, object]]:
    files: dict[str, dict[str, object]] = json.loads((FIXTURES / MANIFEST).read_text())["files"]
    return files


def test_the_committed_outputs_are_the_generators_byte_for_byte() -> None:
    first, second = build(), build()
    assert first == second  # deterministic within a run
    for rel, data in first.items():
        assert (FIXTURES / rel).read_bytes() == data, f"{rel} is stale: run make fixtures"
    assert main(["--check"]) == 0


def test_the_check_fails_on_a_stale_output(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    from tests.support import warcgen

    monkeypatch.setattr(warcgen, "FIXTURES", tmp_path)
    assert main(["--check"]) == 1


def test_every_host_is_a_reserved_name_mapped_through_the_test_registry() -> None:
    matcher = fixture_matcher()
    hosts = Counter[str]()
    for entry in _manifest().values():
        for record in entry.get("records", ()):  # type: ignore[attr-defined]
            if record["type"] != "response":
                continue
            host = record["host"]
            assert host.rsplit(".", 1)[-1] in RESERVED_SUFFIXES, host
            assert record["prefilter"] == prefilter_outcome(matcher.match(host)).value
            assert record["target_uri"].startswith(f"https://{host}/")
            hosts[record["prefilter"]] += 1
    assert set(hosts) == {"allowlisted", "denylisted", "crawl_blocked", "unlisted"}


def test_the_manifest_lists_every_payload_and_every_record_of_every_file() -> None:
    manifest = _manifest()
    assert {rel for rel in manifest if rel.startswith("warc/")} == {
        f"warc/{name}" for name in {**FILES, **S4_FILES, **DEDUP_FILES, **PIPELINE_FILES, **CANARY_FILES}
    }
    for name in {**FILES, **S4_FILES, **DEDUP_FILES, **PIPELINE_FILES, **CANARY_FILES}:
        rel = f"warc/{name}"
        data = (FIXTURES / rel).read_bytes()
        entry = manifest[rel]
        assert entry["sha256"] == hashlib.sha256(data).hexdigest() and entry["size"] == len(data)
        records = entry["records"]
        assert isinstance(records, list)
        assert records[0]["offset"] == 0 and sum(r["length"] for r in records) == len(data)
        responses = [r for r in records if r["type"] == "response"]
        decoded = []
        for record in records:
            if record["type"] == "corrupt":
                continue
            member = data[record["offset"] : record["offset"] + record["length"]]
            for warc in ArchiveIterator(io.BytesIO(member)):
                if warc.rec_type == "response":
                    decoded.append(hashlib.sha256(warc.content_stream().read()).hexdigest())
        assert decoded == [r["payload_sha256"] for r in responses]


def test_the_listings_span_a_month_boundary_with_a_bad_line_each() -> None:
    assert list(LISTINGS) == ["2026/01", "2026/02"]
    for month, lines in LISTINGS.items():
        data = (FIXTURES / "listings" / month / "warc.paths.gz").read_bytes()
        assert gzip.decompress(data).decode().splitlines() == lines
        assert data[4:8] == b"\x00\x00\x00\x00"  # gzip MTIME zero: rebuilt byte for byte
        own = re.compile(rf"^crawl-data/CC-NEWS/{month}/CC-NEWS-\d{{14}}-\d{{5}}\.warc\.gz$")
        assert sum(1 for line in lines if not own.fullmatch(line)) == 1


def test_no_page_imitates_a_real_outlet_or_carries_third_party_text() -> None:
    for rel, data in build().items():
        if rel.startswith("warc/") and rel.endswith(".gz"):
            text = b"".join(
                w.content_stream().read() for w in ArchiveIterator(io.BytesIO(data)) if w.rec_type == "response"
            ) if "corrupt" not in rel else b""  # fmt: skip
            assert b"http://" not in text and not re.search(rb"https://(?![a-z0-9.-]+\.(example|test)/)", text)


# ---- canaries -------------------------------------------------------------------------------------------------------


def test_canary_words_follow_the_word_rule_and_are_unique_per_class_and_document() -> None:
    words = {(cls, doc): canary(cls, doc) for cls in CANARY_CLASSES for doc in ("a", "b", "gazette-council")}
    assert len(set(words.values())) == len(words)
    for word in words.values():
        assert CANARY_WORD.fullmatch(word) and word == word.lower() and word.isalnum()
        assert any(c.isdigit() for c in word) and any(c.isalpha() for c in word)
        assert words_of(f"See {word}, today.") == ["see", word, "today"]  # the shared normalizer keeps it whole
    assert canary("BODY", "a") == canary("BODY", "a")
    with pytest.raises(ValueError, match="unknown canary class"):
        canary("HEADLINE", "a")


def test_plant_refuses_a_word_a_normalizer_could_split() -> None:
    assert plant("Text.", "zqbody1234567890") == "Text. The filing reference is zqbody1234567890."
    for bad in ("Zqbody1", "zq-body1", "zq body1", "zqbody", "1zqbody"):
        with pytest.raises(ValueError, match="canary word rule"):
            plant("Text.", bad)


def test_planted_canaries_are_in_the_payloads_and_the_manifest() -> None:
    manifest = _manifest()
    seen: set[str] = set()
    for name in FILES:
        rel = f"warc/{name}"
        data = (FIXTURES / rel).read_bytes()
        for record in manifest[rel]["records"]:  # type: ignore[attr-defined]
            if record["type"] != "response":
                continue
            member = data[record["offset"] : record["offset"] + record["length"]]
            payload = next(w for w in ArchiveIterator(io.BytesIO(member))).content_stream().read()
            for cls, word in record["canaries"].items():
                assert word == canary(cls, record["page"]) and word.encode() in payload
                seen.add(cls)
            assert ("BODY" in record["canaries"]) is (record["words"] >= 100 and record["lang"] == "en")
    assert seen == {"BODY", "DESC"}
