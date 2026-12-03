"""The Episteme adapter (``adapter_id = 2``): the contract only, over a feed protocol (spec Part 03 §3.12, Part 04
§4.2; REQ-C1-21, REQ-B2-41; ADR-009).

Episteme's change feed and its version read (E-2) do not exist yet, and E-5's recorded fixture is absent, so this module
maps §3.12's table over an ``EpistemeFeed`` protocol that a fake implements (``tests/fakes/episteme_feed.py``), and the
worker refuses ``sources.episteme.enabled`` at start-up (``es.config.sources``). The field names are §3.12's; their
wire shape is a stand-in until E-5's fixture fixes it.

- **discover** reads one page per unit from ``read_scope(scope, since, limit)``; a unit's key is
  ``episteme:<scope>:<since>:<last>`` and its cursor ``{change_seq: last}``.
- **read** reads the unit's page again, keeps document entries, and fetches each version through ``read_version``.
  ``source_seq`` is the entry's ``change_seq``; the page ends with one ``Checkpoint`` whose token is
  ``{next_seq: last + 1}``. A feed may deliver an entry twice or out of order (at least once, any order): the pipeline
  drops an applied sequence, and an ``origin_version`` not newer than the stored one is a no-op.
- **mapping**: ``headline``, ``dek``, ``bylines[].rawText`` → ``title``, ``description``, ``authors``; ``fetchTime`` →
  ``crawled_at``; no ``bodyRef``, or an ``access`` other than ``free`` → no body and a teaser-only rights block
  (reason ``adapter``); ``rights.aiInput`` → ``supplied_rights``; ``tombstone`` → a ``Tombstone``. Episteme's id is
  kept (``supplied_document_id``) and the supplied fingerprints are recorded, not trusted (P4 recomputes them).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from es.domain.observation import Fingerprints, Observation, Origin, Tombstone
from es.domain.rights import AiInput, RightsBlock
from es.sources.port import Checkpoint, Discovered, Item, WorkUnit, next_seq

__all__ = ["EPISTEME_ADAPTER_ID", "ChangeEntry", "EpistemeFeed", "EpistemeSource", "observation_of"]

EPISTEME_ADAPTER_ID = 2


@dataclass(frozen=True)
class ChangeEntry:
    change_seq: int
    entry_kind: str  # "document" is kept; any other kind is skipped
    document_id: UUID
    version: int


class EpistemeFeed(Protocol):
    def read_scope(self, scope: str, since: int, limit: int) -> Sequence[ChangeEntry]: ...  # change_seq > since

    def read_version(self, document_id: UUID, version: int) -> Mapping[str, Any]: ...  # E-2's fields


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def observation_of(entry: ChangeEntry, fields: Mapping[str, Any]) -> Observation | Tombstone:
    """§3.12's table: one version's fields as an observation, or its tombstone."""
    origin = Origin(EPISTEME_ADAPTER_ID, (str(entry.document_id), entry.version), entry.change_seq)
    if fields.get("tombstone"):
        return Tombstone(origin, entry.document_id, fields.get("urlKey"), str(fields["tombstone"]))
    crawled_at = datetime.fromisoformat(fields["fetchTime"])
    teaser = not fields.get("bodyRef") or fields.get("access", "free") != "free"
    rights = fields.get("rights") or {}
    block = RightsBlock(AiInput(rights.get("aiInput", "allow")), teaser, crawled_at)
    supplied = fields.get("fingerprints")
    url = str(fields["url"])
    return Observation(
        origin=origin,
        fetched_url=url,
        canonical_url=fields.get("canonicalUrl"),
        host=(urlsplit(url).hostname or "").rstrip("."),
        title=str(fields["headline"]),
        authors=tuple(str(b["rawText"]) for b in fields.get("bylines", ())),
        section=fields.get("section"),
        language=str(fields.get("language", "en")),
        published_at=_time(fields.get("publishedAt")),
        published_at_basis="metadata" if fields.get("publishedAt") else "crawl",
        published_at_evidence="episteme:publishedAt" if fields.get("publishedAt") else "",
        modified_at=_time(fields.get("modifiedAt")),
        crawled_at=crawled_at,
        description=fields.get("dek"),
        snippet_directive=None,
        body_text=None if teaser else fields.get("body"),
        access=str(fields.get("access", "free")),
        wire_markers=(),
        page_signals=(),
        supplied_rights=block,
        supplied_document_id=entry.document_id,
        supplied_fingerprints=(
            Fingerprints(bytes.fromhex(supplied["bodySha256"]), int(supplied["simhash64"])) if supplied else None
        ),
    )


def _range(unit_key: str) -> tuple[int, int]:
    _prefix, _scope, since, last = unit_key.rsplit(":", 3)
    return int(since), int(last)


class EpistemeSource:
    adapter_id = EPISTEME_ADAPTER_ID

    def __init__(self, feed: EpistemeFeed, scopes: Sequence[str] = ("corpus",), page: int = 100) -> None:
        self.feed = feed
        self._scopes = list(scopes)
        self.page = page

    def scopes(self) -> list[str]:
        return list(self._scopes)

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered:
        since = int((cursor or {}).get("change_seq", 0))
        units: list[WorkUnit] = []
        while len(units) < limit:
            entries = self.feed.read_scope(scope, since, self.page)
            if not entries:
                break
            last = max(e.change_seq for e in entries)
            units.append(
                WorkUnit(self.adapter_id, scope, f"episteme:{scope}:{since}:{last}", {"change_seq": last}, None)
            )
            since = last
        more = bool(units) and len(units) == limit and bool(self.feed.read_scope(scope, since, 1))
        return Discovered(units, {"change_seq": since}, truncated=more)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        since, last = _range(unit.unit_key)
        start = max(next_seq(unit.resume_token), since + 1)
        entries = [e for e in self.feed.read_scope(unit.scope, since, self.page) if e.change_seq <= last]
        seen = 0
        for entry in entries:  # in the feed's order, which may repeat or reorder entries
            if entry.entry_kind != "document" or entry.change_seq < start:
                continue
            seen += 1
            yield observation_of(entry, self.feed.read_version(entry.document_id, entry.version))
        yield Checkpoint(resume_token={"next_seq": last + 1}, counters={"captures": seen} if seen else {}, done=True)
