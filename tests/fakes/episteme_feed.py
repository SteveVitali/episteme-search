"""A fake Episteme change feed (spec Part 03 §3.12; REQ-C1-20, REQ-C1-21): ``read_scope`` and ``read_version``
over versions the test authors, delivering **at least once and in any order**: ``redeliver`` repeats every other entry
of a page and ``shuffle`` reorders it (seeded), so the adapter contract suite runs against the worst a feed may
do. Every call is recorded (``tests/fakes/recording.py``). The field names are §3.12's stand-in for E-2's contract;
the URLs are the test registry's reserved hosts (I-6).
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from es.sources.episteme.adapter import ChangeEntry
from tests.fakes.recording import Recording

__all__ = ["FakeEpistemeFeed", "version_fields"]


def version_fields(
    url: str,
    headline: str,
    body: str | None,
    *,
    fetch_time: str,
    dek: str | None = None,
    access: str = "free",
    ai_input: str = "allow",
    bylines: Sequence[str] = (),
    published_at: str | None = None,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "url": url,
        "canonicalUrl": url,
        "urlCanonVersion": "url_canon/1",
        "headline": headline,
        "dek": dek,
        "bylines": [{"rawText": b} for b in bylines],
        "fetchTime": fetch_time,
        "publishedAt": published_at,
        "access": access,
        "rights": {"aiInput": ai_input},
    }
    if body is not None:
        fields |= {"bodyRef": "body:1", "body": body}
    return fields


@dataclass
class FakeEpistemeFeed(Recording):
    entries: dict[str, list[ChangeEntry]] = field(default_factory=dict)  # by scope
    versions: dict[tuple[UUID, int], Mapping[str, Any]] = field(default_factory=dict)
    redeliver: bool = False
    shuffle: bool = False
    seed: int = 7

    def publish(self, scope: str, document_id: UUID, version: int, fields: Mapping[str, Any]) -> ChangeEntry:
        entries = self.entries.setdefault(scope, [])
        entry = ChangeEntry(len(entries) + 1, "document", document_id, version)
        entries.append(entry)
        self.versions[(document_id, version)] = dict(fields)
        return entry

    def read_scope(self, scope: str, since: int, limit: int) -> Sequence[ChangeEntry]:
        self.record("read_scope", scope=scope, since=since, limit=limit)
        page = [e for e in self.entries.get(scope, []) if e.change_seq > since][:limit]
        rng = random.Random(f"{self.seed}:{scope}:{since}")  # noqa: S311 -- a seeded test order
        if self.redeliver:  # every other entry again
            page = page + page[::2]
        if self.shuffle:
            rng.shuffle(page)
        return page

    def read_version(self, document_id: UUID, version: int) -> Mapping[str, Any]:
        self.record("read_version", document_id=str(document_id), version=version)
        return self.versions[(document_id, version)]
