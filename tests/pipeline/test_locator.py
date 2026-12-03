"""The locator tool and the 97-day per-copy cache (spec §11.4.4 "Locator"; REQ-E1-05; Q-57; M0.5 AC 8), against the
fixture server and on the test clock."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from es.clock import FakeClock
from es.ops.copy_cache import MAX_AGE, CacheInsideRepositoryError, CopyCache, CopyExpiredError, repository_root
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.locator import LocatorEntry, LocatorMismatchError, load_locators, main, materialize, read
from tests.support.fixture_server import FixtureServer
from tests.support.warcgen import FILES, FIXTURES, MANIFEST


def _entries() -> list[LocatorEntry]:
    records = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/mixed.warc.gz"]["records"]
    path = FILES["mixed.warc.gz"]
    return [
        LocatorEntry(path, r["offset"], r["length"], r["payload_sha256"]) for r in records if r["type"] == "response"
    ][:3]


def test_a_locator_is_materialized_by_a_single_record_read_and_refused_at_97_days(
    archive: FixtureServer, client: CcNewsClient, test_clock: FakeClock, tmp_path: Path
) -> None:
    cache = CopyCache(tmp_path / "locators", test_clock)
    entries = _entries()
    assert materialize(client, cache, entries) == [e.key for e in entries]
    gets = archive.requests(FILES["mixed.warc.gz"], "GET")
    assert [g.headers["Range"] for g in gets] == [f"bytes={e.offset}-{e.offset + e.length - 1}" for e in entries]
    assert materialize(client, cache, entries) == []  # cached and fresh: no second read
    for entry in entries:
        assert hashlib.sha256(read(cache, entry).payload).hexdigest() == entry.payload_sha256

    test_clock.advance(MAX_AGE - timedelta(seconds=1))
    assert read(cache, entries[0]).offset == entries[0].offset  # one second short of the bound: readable
    test_clock.advance(timedelta(seconds=1))
    with pytest.raises(CopyExpiredError):
        read(cache, entries[0])
    assert sorted(cache.purge()) == sorted(e.key for e in entries)
    assert cache.keys() == [] and [p.name for p in (tmp_path / "locators").iterdir()] == ["CACHEDIR.TAG"]
    tag = (tmp_path / "locators" / "CACHEDIR.TAG").read_text()
    assert tag.startswith("Signature: 8a477f597d28d172789f06886806bc55")  # the cache directory convention
    with pytest.raises(KeyError):
        read(cache, entries[0])


def test_each_copy_counts_from_its_own_fetch(client: CcNewsClient, test_clock: FakeClock, tmp_path: Path) -> None:
    cache = CopyCache(tmp_path / "c", test_clock)
    first, second = _entries()[:2]
    materialize(client, cache, [first])
    test_clock.advance(timedelta(days=50))
    materialize(client, cache, [second])
    test_clock.advance(timedelta(days=50))  # first at 100 days, second at 50
    assert cache.purge() == [first.key]
    assert read(cache, second).payload
    assert materialize(client, cache, [first]) == [first.key]  # re-fetched: a new copy with its own time


def test_a_record_that_does_not_match_its_locator_is_not_cached(client: CcNewsClient, tmp_path: Path) -> None:
    cache = CopyCache(
        tmp_path / "c", FakeClock(__import__("datetime").datetime(2026, 2, 1, tzinfo=__import__("datetime").UTC))
    )
    entry = _entries()[0]
    wrong = LocatorEntry(entry.path, entry.offset, entry.length, "0" * 64)
    with pytest.raises(LocatorMismatchError):
        materialize(client, cache, [wrong])
    assert cache.keys() == []


def test_the_cache_lives_outside_the_repository(test_clock: FakeClock) -> None:
    for inside in (repository_root() / ".cache", repository_root() / "tests" / "fixtures" / "locators"):
        with pytest.raises(CacheInsideRepositoryError):
            CopyCache(inside, test_clock)


def test_a_locator_names_a_record_and_nothing_else(tmp_path: Path) -> None:
    entry = _entries()[0]
    good = {"path": entry.path, "offset": entry.offset, "length": entry.length, "payload_sha256": entry.payload_sha256}
    (tmp_path / "l.json").write_text(json.dumps([good]))
    assert load_locators(tmp_path / "l.json") == [entry]
    for bad in ({**good, "text": "a headline"}, {**good, "path": "elsewhere/x.warc.gz"}, {**good, "length": 0},
                {**good, "payload_sha256": "ABC"}):  # fmt: skip
        with pytest.raises(ValueError, match=r"locator|payload_sha256"):
            LocatorEntry.from_json(bad)


def test_the_purge_command_deletes_expired_copies(
    client: CcNewsClient, test_clock: FakeClock, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache = CopyCache(tmp_path / "c", test_clock)
    materialize(client, cache, _entries()[:1])
    later = FakeClock(test_clock.now() + MAX_AGE)
    assert main(["purge", "--cache", str(tmp_path / "c")], clock=later) == 0
    assert "purged 1 expired copy" in capsys.readouterr().out and cache.keys() == []


def test_a_copy_without_its_record_or_with_a_changed_body_is_not_served(test_clock: FakeClock, tmp_path: Path) -> None:
    cache = CopyCache(tmp_path / "c", test_clock)
    cache.put("abc", b"data")
    (tmp_path / "c" / "abc.bin").write_bytes(b"other")
    with pytest.raises(KeyError, match="SHA-256"):
        cache.get("abc")
    (tmp_path / "c" / "orphan.bin").write_bytes(b"x")  # its age is unknown
    (tmp_path / "c" / "abc.json").unlink()
    assert sorted(cache.purge()) == ["abc", "orphan"]
    with pytest.raises(ValueError, match="cache key"):
        cache.put("../escape", b"x")
