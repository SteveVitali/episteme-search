"""Syndication collapse (spec Part 05 §5.5; REQ-A3-03, REQ-C2-12).

A syndication group is a star cluster of near-duplicate links (Part 04 §4.9). Only those groups collapse: never a
``common_source_overlap`` pair (it is counted, not linked, so its documents carry no group) and never re-captures of
one URL (one document).

- **Key** (``key_of``): the ``syndication_group_id``, or the ``document_id`` when the document has no group; with
  collapse off, always the ``document_id``.
- **Each leg's list** (``collapse``), after the leg's filters and before fusion, keeps the first row of each key and
  drops the rest; ranks are then 1, 2, 3 …
- **Representative** (``representative``): the group's canonical document if it passes the request's filters (one
  indexed query in the snapshot, ``canonicals``); else the kept member with the larger RRF contribution (§5.6.1);
  ties go to the earliest ``published_at``, then ``document_id``. The representative is what is reranked, frozen and
  shown. The stored ``is_group_canonical`` is the canonical; no margin is applied at query time.
- **``copy_count``** (``copy_counts``): the group's listable members inside the window, whatever the request's filters
  (§3.10's shape, run in the request's snapshot, where ``now()`` is the snapshot's and so equals the window start read
  in step 4). Copies are never dropped from the index.

The statements run on the caller's connection, inside its snapshot (§5.1.3 step 6).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg

from es.search.dense import search_docs_predicates
from es.search.lexical import LexicalFilters

__all__ = [
    "COPY_COUNT_SQL",
    "Candidate",
    "Kept",
    "Key",
    "canonicals",
    "canonicals_sql",
    "collapse",
    "copy_counts",
    "key_of",
    "representative",
]

type AsyncConn = psycopg.AsyncConnection[Any]


class _Row(Protocol):
    """A leg's row as collapse reads it (``LexicalHit`` and ``DenseHit`` both are)."""

    @property
    def document_id(self) -> UUID: ...
    @property
    def syndication_group_id(self) -> UUID | None: ...
    @property
    def is_group_canonical(self) -> bool: ...
    @property
    def published_at(self) -> datetime: ...


@dataclass(frozen=True, slots=True)
class Key:
    """A collapse key: a group (``grouped``) or a single document. Tagged, so a group id never meets a document id."""

    grouped: bool
    id: UUID


@dataclass(frozen=True, slots=True)
class Candidate:
    """A document that may represent its key: what the later stages read of it."""

    document_id: UUID
    syndication_group_id: UUID | None
    published_at: datetime

    @classmethod
    def of(cls, row: _Row) -> Candidate:
        return cls(row.document_id, row.syndication_group_id, row.published_at)


@dataclass(frozen=True, slots=True)
class Kept:
    """A key's first row in one leg's collapsed list, at its rank there (1, 2, 3 …)."""

    key: Key
    rank: int
    member: Candidate


def key_of(row: _Row, *, collapse: bool) -> Key:
    if collapse and row.syndication_group_id is not None:
        return Key(True, row.syndication_group_id)
    return Key(False, row.document_id)


def collapse(rows: Iterable[_Row], *, collapse: bool) -> tuple[Kept, ...]:
    """One leg's list, in its order, keeping the first row of each key; ranks renumbered from 1."""
    kept: dict[Key, Kept] = {}
    for row in rows:
        key = key_of(row, collapse=collapse)
        if key not in kept:
            kept[key] = Kept(key, len(kept) + 1, Candidate.of(row))
    return tuple(kept.values())


def representative(kept: Sequence[tuple[int, Candidate]], canonical: Candidate | None) -> Candidate:
    """§5.5: the canonical when it passed the filters; else, of the members each leg kept (with that leg's RRF
    contribution), the larger contribution, then the earliest ``published_at``, then ``document_id``."""
    if canonical is not None:
        return canonical
    if not kept:
        raise ValueError("a key with no kept member has no representative")
    return min(kept, key=lambda c: (-c[0], c[1].published_at, c[1].document_id))[1]


# §5.5's query: the canonicals of the fused candidates' groups that pass §5.4's predicates, without the space
# predicate. The bound and listable are here; the other predicates are appended only when in use (§5.2.3's rule).
_CANONICALS = """
SELECT syndication_group_id, document_id, published_at FROM search_docs
WHERE syndication_group_id = ANY (%(groups)s::uuid[]) AND is_group_canonical AND listable
  AND published_at >= %(lo)s{predicates}
ORDER BY syndication_group_id, document_id
"""

# Part 03 §3.10's copy_count shape, run in the request's snapshot.
COPY_COUNT_SQL = """
SELECT syndication_group_id, count(*) FROM search_docs
WHERE listable AND published_at > now() - (SELECT search_window()) AND syndication_group_id = ANY (%(groups)s::uuid[])
GROUP BY 1
"""


def canonicals_sql(filters: LexicalFilters) -> str:
    return _CANONICALS.format(predicates=search_docs_predicates(filters))


async def canonicals(conn: AsyncConn, groups: Iterable[UUID], filters: LexicalFilters) -> dict[UUID, Candidate]:
    """The canonical of each group that passes the request's filters (a group whose canonical does not is absent)."""
    wanted = sorted(set(groups))
    if not wanted or filters.matches_nothing:
        return {}
    params = {
        "groups": wanted,
        "lo": filters.lo,
        "hi": filters.published_before,
        "src": list(filters.sources or ()),
        "ex": list(filters.exclude_sources),
    }
    rows = await (await conn.execute(canonicals_sql(filters), params)).fetchall()
    found: dict[UUID, Candidate] = {}
    for group, document_id, published_at in rows:
        found.setdefault(group, Candidate(document_id, group, published_at))
    return found


async def copy_counts(conn: AsyncConn, groups: Iterable[UUID]) -> dict[UUID, int]:
    """``copy_count`` of each group: its listable members inside the window (a group with none is absent)."""
    wanted = sorted(set(groups))
    if not wanted:
        return {}
    rows = await (await conn.execute(COPY_COUNT_SQL, {"groups": wanted})).fetchall()
    return {group: int(n) for group, n in rows}
