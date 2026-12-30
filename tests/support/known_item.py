"""The known-item locator fixture of REQ-C2-04 (spec Part 05 §5.13; Part 11 §11.4.4 "Locator"; M1.4 AC 3).

``tests/fixtures/locators/known_item_headlines.json`` names real CC-NEWS records by path, offset, length and payload
SHA-256 only: no text is committed (I-6). They are drawn from 01_A1's sample, the first 120 MB of
``CC-NEWS-20261130063645-00126.warc.gz`` (the 2026-11-30 06:36 UTC file, "US night"), in file order: every
``response`` record that S4 (``es.sources.ccnews.observe``, in process) turns into an English article (P2's rule) of at
least 100 words with a headline of at least four words, guard passed, headline not already taken.

- ``python -m tests.support.known_item select [--megabytes N] [--limit N]`` reads the file's first N MB in one
  ranged read and writes the fixture. It needs the network and ``ES_CCNEWS_CONTACT_URL`` (configuration, never in the
  repository, Part 04 §4.3); it is how the committed file was made, and re-running it reproduces it.
- ``articles`` materializes the records into the 97-day copy cache (outside the repository) and extracts them;
  ``tests/network/nightly/test_known_item.py`` indexes them and queries each headline. It reads them through
  ``materialized_articles``, which closes the client it builds.

A ``CcNewsClient`` holds a pooled TLS connection to the archive until it is closed. Every caller of
``client_from_env`` closes the client it builds (``with``, or ``materialized_articles``): one left to the garbage
collector raised ``ResourceWarning: unclosed <ssl.SSLSocket>`` at ``test_known_item.py:38``, which the suite's
``filterwarnings = ["error"]`` fails (nightly 50728372916 and 52224716014; M4c.10c, ADR-089).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
import os
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from warcio.archiveiterator import ArchiveIterator

from es.ingest.admission import is_english, language_text
from es.ops.copy_cache import CopyCache, default_cache_dir
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.locator import LocatorEntry, load_locators, materialize, read
from es.sources.ccnews.observe import observe
from es.sources.ccnews.reader import CaptureRecord, parse_member, read_range
from es.sources.ccnews.records import Extracted, from_capture

__all__ = ["FIXTURE", "SAMPLE_PATH", "Article", "articles", "client_from_env", "materialized_articles", "select"]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "locators" / "known_item_headlines.json"
SAMPLE_PATH = "crawl-data/CC-NEWS/2026/11/CC-NEWS-20261130063645-00126.warc.gz"
SAMPLE_MAX_BYTES = 120 * 1024 * 1024  # 01_A1 read the first 120 MB of this file
MIN_BODY_WORDS = 100
MIN_TITLE_WORDS = 4


@dataclass(frozen=True)
class Article:
    """One extracted record, held in memory only."""

    entry: LocatorEntry
    title: str
    description: str | None
    body: str


def client_from_env(**options: Any) -> CcNewsClient:
    """The production client with the contact URL from ``ES_CCNEWS_CONTACT_URL``; ``options`` are the client's (the
    eval-replay materialize step passes its deadline-bound bucket and sleeper, ADR-040)."""
    contact = os.environ.get("ES_CCNEWS_CONTACT_URL", "").strip()
    if not contact:
        raise RuntimeError("ES_CCNEWS_CONTACT_URL is not set: the archive's user agent carries a contact URL (§4.3)")
    return CcNewsClient.production(contact, **options)


def _article(capture: CaptureRecord, entry: LocatorEntry) -> Article | None:
    result = observe(from_capture(capture, 0))
    if not isinstance(result, Extracted) or result.guard_failed:
        return None
    obs = result.observation
    body = obs.body_text or ""
    if len(body.split()) < MIN_BODY_WORDS or len(obs.title.split()) < MIN_TITLE_WORDS:
        return None
    if not is_english(language_text(obs.title, obs.description, body)):
        return None
    return Article(entry, obs.title, obs.description, body)


def _members(prefix: bytes) -> Iterator[tuple[int, int]]:
    """``(offset, length)`` of every complete gzip member (one WARC record each) in ``prefix``."""
    offsets: list[int] = []
    archive = ArchiveIterator(io.BytesIO(prefix), check_digests=False)
    try:
        for _record in archive:
            offsets.append(archive.get_record_offset())
    except Exception:  # noqa: S110 -- the prefix ends inside a member: the records before it stand
        pass
    for this, following in itertools.pairwise(offsets):
        yield this, following - this


def select(client: CcNewsClient, *, megabytes: int, limit: int) -> list[Article]:
    """The first ``limit`` qualifying records in the first ``megabytes`` MB of the sample file, in file order."""
    size = min(megabytes * 1024 * 1024, SAMPLE_MAX_BYTES)
    prefix = read_range(client, SAMPLE_PATH, 0, size - 1)
    chosen: list[Article] = []
    titles: set[str] = set()
    for offset, length in _members(prefix):
        member = prefix[offset : offset + length]
        capture = parse_member(SAMPLE_PATH, offset, member)
        if capture is None or capture.http_status != 200:
            continue
        entry = LocatorEntry(SAMPLE_PATH, offset, length, hashlib.sha256(capture.payload).hexdigest())
        article = _article(capture, entry)
        if article is None or article.title.casefold() in titles:
            continue
        titles.add(article.title.casefold())
        chosen.append(article)
        if len(chosen) == limit:
            break
    return chosen


def articles(client: CcNewsClient, entries: Iterable[LocatorEntry], cache: CopyCache) -> list[Article]:
    """Materialize each entry (one ranged read, verified by its SHA-256, cached outside the repository) and extract
    it; an entry that no longer qualifies (an S4 change) is left out, which the caller counts."""
    entries = list(entries)
    materialize(client, cache, entries)
    found = [_article(read(cache, e), e) for e in entries]
    return [a for a in found if a is not None]


def materialized_articles(entries: Iterable[LocatorEntry], cache: CopyCache, **options: Any) -> list[Article]:
    """``articles`` on a client from ``client_from_env`` (``options`` are its), closed on return or on any error, so its
    pooled connection is closed here and never left to the garbage collector."""
    with client_from_env(**options) as client:
        return articles(client, entries, cache)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.support.known_item", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pick = sub.add_parser("select", help="write the locator fixture from the sample file's first megabytes")
    pick.add_argument("--megabytes", type=int, default=90)  # the committed file: 293 records in the first 90 MB
    pick.add_argument("--limit", type=int, default=300)
    pick.add_argument("--out", type=Path, default=FIXTURE)
    args = parser.parse_args(argv)
    with client_from_env() as client:
        chosen = select(client, megabytes=args.megabytes, limit=args.limit)
    items = [
        {
            "path": a.entry.path,
            "offset": a.entry.offset,
            "length": a.entry.length,
            "payload_sha256": a.entry.payload_sha256,
        }
        for a in chosen
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(items, indent=1) + "\n", encoding="utf-8")
    assert load_locators(args.out)  # the file the tool reads back
    print(f"known-item fixture: {len(items)} locators from {SAMPLE_PATH} (first {args.megabytes} MB) -> {args.out}")
    return 0


def default_cache() -> CopyCache:
    return CopyCache(default_cache_dir("locators"))


if __name__ == "__main__":
    sys.exit(main())
