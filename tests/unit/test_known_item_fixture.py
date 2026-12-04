"""The known-item locator fixture's shape (M1.4 AC 3; REQ-C2-04; I-6), checked in ``test`` without the network: the
nightly test (``tests/network/nightly/test_known_item.py``) reads the records it names."""

from __future__ import annotations

import json

from es.sources.ccnews.locator import load_locators
from tests.support.known_item import FIXTURE, SAMPLE_MAX_BYTES, SAMPLE_PATH


def test_the_fixture_holds_locators_only() -> None:
    """Four fields an entry, nothing that could carry text (I-6); every entry in 01_A1's sample file, inside the
    120 MB it read."""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert all(set(item) == {"path", "offset", "length", "payload_sha256"} for item in raw)
    entries = load_locators(FIXTURE)
    assert len({(e.offset, e.length) for e in entries}) == len(entries) == 293
    assert {e.path for e in entries} == {SAMPLE_PATH}
    assert all(e.offset + e.length <= SAMPLE_MAX_BYTES for e in entries)
