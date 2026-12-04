"""Fusion, the rerank window and the set's members (spec Part 05 §5.6.1, §5.6.2; REQ-A3-05, REQ-C2-13).

- **Fusion.** L is the collapsed lexical list and V the collapsed dense list (``es.search.collapse``). For a key g,
  ``f(g) = Σ over the lists that hold g of w · ⌊10⁹ / (60 + rank)⌋``, in integers, with w from
  ``search.fusion.rrf_weights`` (1 : 1). Fused order is f descending, then the representative's ``document_id``
  ascending. ``lexical`` and ``semantic`` use one list; a ``hybrid`` request whose dense leg failed uses L alone.
- **The window** (W, ``search.rerank.rerank_window``, 50): the first 10 keys of L, then those of the first 10 of V not
  already in (07_C2 D7: "the top 10 of L and the top 10 of V (deduplicated)"), then fused order until W. The reserved
  slots keep a rare identifier that only one leg finds. The window's keys keep fused order (the order rerank receives).
- **The set's members:** the window, then fused order until 100.

Pure functions over the collapsed lists; the snapshot work (the canonicals) is the caller's (§5.1.3 step 6).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from es.search.collapse import Candidate, Kept, Key, representative

__all__ = ["MAX_MEMBERS", "RESERVED", "RRF_K", "RRF_SCALE", "Fused", "Selection", "contribution", "fuse", "select"]

RRF_K = 60  # §5.1.4: a code constant
RRF_SCALE = 1_000_000_000  # §5.6.1: ⌊10⁹ / (60 + rank)⌋
RESERVED = 10  # §5.1.4: reserved per list
MAX_MEMBERS = 100  # §5.1.4: the frozen set holds at most 100 items


@dataclass(frozen=True, slots=True)
class Fused:
    """One key after fusion: its integer f, its representative, and its rank in each list that holds it."""

    key: Key
    f: int
    representative: Candidate
    lexical_rank: int | None = None
    dense_rank: int | None = None


@dataclass(frozen=True, slots=True)
class Selection:
    """The rerank window and the set's members, each in fused order (members: the window first)."""

    window: tuple[Fused, ...]
    members: tuple[Fused, ...]


def contribution(rank: int, weight: int) -> int:
    """One list's term of f: ``w · ⌊10⁹ / (60 + rank)⌋``."""
    if rank < 1:
        raise ValueError("ranks start at 1")
    return weight * (RRF_SCALE // (RRF_K + rank))


def fuse(
    lexical: Sequence[Kept],
    dense: Sequence[Kept],
    canonicals: Mapping[UUID, Candidate],
    weights: tuple[int, int] = (1, 1),
) -> list[Fused]:
    """Every key of L and V with its f and representative (§5.5: the canonical that passed the filters, else the kept
    member with the larger contribution), in fused order."""
    held: dict[Key, list[tuple[str, Kept, int]]] = {}
    for name, kept_list, weight in (("lexical", lexical, weights[0]), ("dense", dense, weights[1])):
        for kept in kept_list:
            held.setdefault(kept.key, []).append((name, kept, contribution(kept.rank, weight)))
    fused: list[Fused] = []
    for key, entries in held.items():
        canonical = canonicals.get(key.id) if key.grouped else None
        chosen = representative([(c, kept.member) for _, kept, c in entries], canonical)
        ranks = {name: kept.rank for name, kept, _ in entries}
        fused.append(Fused(key, sum(c for _, _, c in entries), chosen, ranks.get("lexical"), ranks.get("dense")))
    fused.sort(key=lambda x: (-x.f, x.representative.document_id))
    return fused


def select(fused: Sequence[Fused], lexical: Sequence[Kept], dense: Sequence[Kept], window: int) -> Selection:
    """§5.6.2: the window (the reserved slots of each list, then fused order until ``window``) and the members (the
    window, then fused order until 100). ``fused`` is ``fuse``'s output over the same lists."""
    chosen = {kept.key for kept in lexical[:RESERVED]} | {kept.key for kept in dense[:RESERVED]}
    for item in fused:
        if len(chosen) >= window:
            break
        chosen.add(item.key)
    in_window = tuple(item for item in fused if item.key in chosen)
    rest = tuple(item for item in fused if item.key not in chosen)
    return Selection(in_window, in_window + rest[: max(0, MAX_MEMBERS - len(in_window))])
