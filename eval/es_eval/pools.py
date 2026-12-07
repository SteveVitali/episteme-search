"""Relevance pools (spec Part 10 §10.8 "Pools and grades"; REQ-D3-06; M1.8b).

A query's pool is the union of the top 20, after collapse, of the five runs (:data:`RUNS`), plus the top 10 of the run
with ``collapse_syndicated=false`` (:data:`UNCOLLAPSED`). Documents are named by ``url_key`` (golden files never hold a
``doc_`` id, §10.6).

- **Copies.** Members of a syndication group linked on dedup rungs 1 and 2 inherit the grade of the group's judged
  member: one member a group is sent to the judge (the first in pool order), the others take its grade. While rung 3
  is off (``dedup@1``, Q-81) every link is on rung 1 or 2; a member linked otherwise is judged on its own.
- **Denied documents** (``ai_input = deny``, Part 02 §2.10) are never sent to any LLM: they stay unjudged and the
  condensed lists remove them (``es_eval.metrics.condense``).
- A judge call takes 10 documents in a seeded random order (:func:`judge_calls`), never in run or rank order, and
  carries no run, rank or score (the payload builders take documents only).
- ``judged@10`` decides whether a run counts: its mean over the run's queries is at least 0.95 (:func:`counts`); a new
  run tops the pool up with its own unjudged documents (:func:`top_up`).
- A GS-U item stands only if Luna and Opus both find nothing of grade 2 or more (:func:`gs_u_stands`).
"""

from __future__ import annotations

import random
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import psycopg

from es_eval.metrics import RELEVANT_GRADE, judged_at_10

__all__ = [
    "CALL_SIZE",
    "JUDGED_AT_10_MIN",
    "POOL_DEPTH",
    "RUNS",
    "UNCOLLAPSED",
    "UNCOLLAPSED_DEPTH",
    "Member",
    "Pool",
    "build_pool",
    "counts",
    "grades_with_copies",
    "gs_u_stands",
    "judge_calls",
    "read_members",
    "run_judged_at_10",
    "top_up",
]

# §10.8: lexical; dense with exact float; hybrid fused; hybrid plus rerank; the production configuration with recency.
RUNS = ("lexical", "dense_exact", "hybrid", "hybrid_rerank", "production")
UNCOLLAPSED = "uncollapsed"  # the top 10 with collapse_syndicated=false
POOL_DEPTH = 20
UNCOLLAPSED_DEPTH = 10
CALL_SIZE = 10
JUDGED_AT_10_MIN = 0.95


@dataclass(frozen=True)
class Member:
    """What the pool needs of a document: its group key (the canonical member's ``url_key``), whether its group link
    is a copy link (rung 1 or 2), and whether it denies AI input."""

    url_key: str
    group: str | None = None
    copy_link: bool = True
    denied: bool = False


@dataclass
class Pool:
    query_id: str
    judge: list[str] = field(default_factory=list)  # sent to the judge, in pool order (never a denied document)
    copies: dict[str, str] = field(default_factory=dict)  # a copy → the judged member whose grade it inherits
    denied: set[str] = field(default_factory=set)  # pooled, never sent, unjudged
    _rep: dict[str, str] = field(default_factory=dict, repr=False)  # group → its judged member

    def add(self, key: str, member: Member) -> bool:
        """Pool ``key``; True when it is to be judged."""
        if key in self.judge or key in self.copies or key in self.denied:
            return False
        if member.denied:
            self.denied.add(key)
            return False
        if member.group is not None and member.copy_link:
            rep = self._rep.get(member.group)
            if rep is not None:
                self.copies[key] = rep
                return False
            self._rep[member.group] = key
        self.judge.append(key)
        return True


# A pooled document's group (the canonical member's url_key) and its AI-input flag, from the listable read model.
_MEMBERS = """
SELECT d.url_key, g.url_key, d.ai_input = 'deny'
  FROM listable_documents d
  LEFT JOIN syndication_groups s ON s.group_id = d.syndication_group_id
  LEFT JOIN listable_documents g ON g.document_id = s.canonical_document_id
 WHERE d.url_key = ANY (%s)
"""


def read_members(conn: psycopg.Connection[Any], url_keys: Sequence[str]) -> dict[str, Member]:
    """The pool's view of ``url_keys``. While rung 3 is off (``dedup@1``, Q-81) every group link is a copy link."""
    rows = conn.execute(_MEMBERS, [list(url_keys)]).fetchall()
    return {str(key): Member(str(key), None if group is None else str(group), denied=bool(deny))
            for key, group, deny in rows}  # fmt: skip


def _candidates(runs: Mapping[str, Sequence[str]]) -> list[str]:
    missing = [name for name in (*RUNS, UNCOLLAPSED) if name not in runs]
    if missing:
        raise ValueError(f"a pool needs the five runs and the uncollapsed top 10; missing {missing}")
    lists = [runs[name][:POOL_DEPTH] for name in RUNS] + [runs[UNCOLLAPSED][:UNCOLLAPSED_DEPTH]]
    return list(dict.fromkeys(key for ranked in lists for key in ranked))


def build_pool(query_id: str, runs: Mapping[str, Sequence[str]], members: Mapping[str, Member]) -> Pool:
    """The pool of one query from its runs' ranked ``url_key`` lists."""
    pool = Pool(query_id)
    for key in _candidates(runs):
        pool.add(key, members.get(key, Member(key)))
    return pool


def top_up(pool: Pool, ranked: Sequence[str], members: Mapping[str, Member]) -> list[str]:
    """Add a new run's top 20 to ``pool``; returns the documents it adds to be judged."""
    return [key for key in ranked[:POOL_DEPTH] if pool.add(key, members.get(key, Member(key)))]


def grades_with_copies(pool: Pool, judged: Mapping[str, int]) -> dict[str, int]:
    """The query's grades: the judged documents' and, for each copy, its judged member's. Denied documents get none."""
    grades = {key: grade for key, grade in judged.items() if key not in pool.denied}
    grades.update({copy: grades[rep] for copy, rep in pool.copies.items() if rep in grades})
    return grades


def judge_calls(keys: Sequence[str], seed: int, size: int = CALL_SIZE) -> list[list[str]]:
    """``keys`` in a seeded random order, cut into calls of ``size`` documents (§10.8 "Calls")."""
    shuffled = list(keys)
    random.Random(seed).shuffle(shuffled)  # noqa: S311 -- an order for the judge, not a secret
    return [shuffled[i : i + size] for i in range(0, len(shuffled), size)]


def run_judged_at_10(lists: Iterable[tuple[Sequence[str], Mapping[str, int], Collection[str]]]) -> float:
    """A run's ``judged@10``: the mean over its queries of each list's judged share of the top 10, the denied documents
    removed first. ``lists`` holds one ``(ranked, grades, denied)`` a query."""
    shares = [judged_at_10(ranked, grades, denied) for ranked, grades, denied in lists]
    if not shares:
        raise ValueError("a run has at least one query")
    return sum(shares) / len(shares)


def counts(lists: Iterable[tuple[Sequence[str], Mapping[str, int], Collection[str]]]) -> bool:
    """Whether a run counts: its ``judged@10`` over its queries is at least 0.95 (§10.8 "Unjudged"); below it, the
    run's unjudged documents top the pool up (:func:`top_up`) and the run is scored again."""
    return run_judged_at_10(lists) >= JUDGED_AT_10_MIN


def gs_u_stands(luna: Mapping[str, int], opus: Mapping[str, int]) -> bool:
    """A GS-U item stands only if Luna and Opus both find no document of grade 2 or more (§10.8 "GS-U
    confirmation"); otherwise it is replaced."""
    return all(grade < RELEVANT_GRADE for grade in (*luna.values(), *opus.values()))
