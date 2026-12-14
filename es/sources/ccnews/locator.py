"""The locator tool (spec §11.4.4 "Locator"; REQ-E1-05; Q-57).

A locator fixture names one real CC-NEWS record by WARC path, offset, length and payload SHA-256, and holds no text,
so a locator file may be committed. ``materialize`` reads the record with a single ranged read (Part 04 §4.4 "Single
record") into a ``CopyCache`` outside the repository, after checking that its payload hashes to the locator's
SHA-256; ``read`` returns the cached record, refused at 97 days from its fetch; ``purge`` deletes expired copies.

Real reads need the network, so they run only in the jobs §11.4.3 allows (``nightly``, ``eval-replay``,
``extraction-gate``), each with its own cache; in tests the client is the loopback fixture server's.

``python -m es.sources.ccnews.locator purge [--cache DIR]`` purges a cache.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from es.clock import SYSTEM_CLOCK, Clock
from es.ops.copy_cache import CopyCache, default_cache_dir
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.poller import WARC_PATH
from es.sources.ccnews.reader import CaptureRecord, parse_member, read_record

__all__ = ["LocatorEntry", "LocatorMismatchError", "load_locators", "materialize", "read", "verify_member"]

_SHA256 = re.compile(r"[0-9a-f]{64}")
_FIELDS = frozenset({"path", "offset", "length", "payload_sha256"})


class LocatorMismatchError(ValueError):
    """The record read at a locator is not the one it names (its payload hashes differently, or it is no capture)."""


@dataclass(frozen=True, slots=True)
class LocatorEntry:
    """One real record: where it is and what its payload hashes to. No text."""

    path: str
    offset: int
    length: int
    payload_sha256: str

    def __post_init__(self) -> None:
        if not WARC_PATH.fullmatch(self.path):
            raise ValueError(f"locator path {self.path!r} is not a CC-NEWS WARC path")
        if self.offset < 0 or self.length <= 0:
            raise ValueError("a locator has a non-negative offset and a positive length")
        if not _SHA256.fullmatch(self.payload_sha256):
            raise ValueError("payload_sha256 is 64 lower-case hex digits")

    @property
    def key(self) -> str:
        """The cache key: a hash of the location (the path itself is not a valid file name)."""
        return hashlib.sha256(f"{self.path}@{self.offset}+{self.length}".encode()).hexdigest()[:32]

    @classmethod
    def from_json(cls, item: dict[str, object]) -> LocatorEntry:
        if set(item) != _FIELDS:  # anything more could carry text
            raise ValueError(f"a locator has exactly the fields {sorted(_FIELDS)}")
        return cls(str(item["path"]), int(str(item["offset"])), int(str(item["length"])), str(item["payload_sha256"]))


def load_locators(path: Path) -> list[LocatorEntry]:
    """A locator file: a JSON list of entries."""
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise ValueError(f"{path}: a locator file is a JSON list")
    return [LocatorEntry.from_json(item) for item in items]


def _verified(entry: LocatorEntry, member: bytes) -> CaptureRecord:
    capture = parse_member(entry.path, entry.offset, member)
    if capture is None:
        raise LocatorMismatchError(f"{entry.key}: not a response record")
    if hashlib.sha256(capture.payload).hexdigest() != entry.payload_sha256:
        raise LocatorMismatchError(f"{entry.key}: the payload does not match the locator")
    return capture


def verify_member(entry: LocatorEntry, member: bytes) -> CaptureRecord:
    """The capture in ``member`` when it is the record ``entry`` names; ``LocatorMismatchError`` otherwise."""
    return _verified(entry, member)


def materialize(client: CcNewsClient, cache: CopyCache, entries: Iterable[LocatorEntry]) -> list[str]:
    """Fetch each entry not already cached (or expired) by a single-record read, verify it and cache it. Returns the
    keys fetched."""
    fetched: list[str] = []
    for entry in entries:
        existing = cache.entry(entry.key)
        if existing is not None and not cache.expired(existing):
            continue
        member = read_record(client, entry.path, entry.offset, entry.length)
        _verified(entry, member)
        cache.put(entry.key, member)
        fetched.append(entry.key)
    return fetched


def read(cache: CopyCache, entry: LocatorEntry) -> CaptureRecord:
    """The cached capture; ``CopyExpiredError`` at 97 days from its fetch, ``KeyError`` when not materialized."""
    return _verified(entry, cache.get(entry.key))


def main(argv: Sequence[str] | None = None, clock: Clock = SYSTEM_CLOCK) -> int:
    parser = argparse.ArgumentParser(prog="python -m es.sources.ccnews.locator", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    purge = sub.add_parser("purge", help="delete every copy at or past 97 days from its fetch")
    purge.add_argument("--cache", type=Path, default=default_cache_dir("locators"))
    args = parser.parse_args(argv)
    removed = CopyCache(args.cache, clock).purge()
    print(f"locator cache: purged {len(removed)} expired cop{'y' if len(removed) == 1 else 'ies'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
