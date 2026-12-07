"""The 200-query replay (spec Part 05 §5.7, Part 01 §1.10; REQ-C2-20, REQ-B1-21; M1 exit criterion 3; M1.6b AC-6).

A fixed index of synthetic news (seeded, so the same every run), embedded with FakeVoyage's projection; 200 seeded
queries through EP-01, twice: the second pass in another interpreter with another hash seed, on a fresh application
with fresh deterministic fakes (so neither the query embedding cache nor any process state carries between them). At
the same ``read_model_watermark`` every query returns the same top-10 ids in the same order, and within each frozen set
``score`` never rises with rank.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta
from typing import Any

from es.api.app import create_app
from es.clock import FakeClock
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, client, fixture_keys
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run
from tests.support.search import rows_of, scalar, search_services

WORDS = [
    "harbor",
    "ferry",
    "council",
    "budget",
    "school",
    "river",
    "bridge",
    "storm",
    "election",
    "library",
    "transit",
    "housing",
    "police",
    "festival",
    "drought",
    "wildfire",
    "museum",
    "stadium",
    "hospital",
    "airport",
]
BODY = "Officials met on Monday and spoke with residents for about an hour about the plan."
QUERIES = 200


def _index(db: Database, rng: random.Random) -> None:
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        outlets = [outlet(conn, f"replay{i}.example") for i in range(5)]
        for i in range(120):
            title = " ".join(rng.sample(WORDS, rng.randint(2, 4))).capitalize() + f" update {i}"
            published = now - timedelta(hours=rng.randint(1, 24 * 40))
            put(conn, outlets[i % len(outlets)], [Doc(title, published, BODY)])


def _queries(rng: random.Random) -> list[dict[str, Any]]:
    out = []
    for _ in range(QUERIES):
        params: dict[str, Any] = {"q": " ".join(rng.sample(WORDS, rng.randint(1, 3)))}
        if rng.random() < 0.2:
            params["retrieval"] = rng.choice(["lexical", "semantic"])
        if rng.random() < 0.15:
            params["collapse_syndicated"] = "false"
        out.append(params)
    return out


def _pass(dsn: str, queries: list[dict[str, Any]]) -> list[tuple[int, list[str], list[float]]]:
    app = create_app(clock=FakeClock(NOW), keys=fixture_keys(),
                     services=search_services(dsn, embed=FakeVoyage(), rerank=FakeVoyage()))  # fmt: skip
    c = client(app)
    results = []
    for params in queries:
        body = c.get("/v1/search", params=params).json()
        results.append((
            body["read_model_watermark"],
            [e["node"]["document_id"] for e in body["edges"]],
            [e["node"]["score"] for e in body["edges"]],
        ))  # fmt: skip
    return results


def _in_another_process(dsn: str, queries: list[dict[str, Any]]) -> list[tuple[int, list[str], list[float]]]:
    """The second pass in a fresh interpreter with another hash seed, so no process state (string hashing, set
    order, a cache) is shared with the first."""
    done = subprocess.run(
        [sys.executable, "-m", "tests.db.test_search_replay"], input=json.dumps({"dsn": dsn, "queries": queries}),
        capture_output=True, text=True, check=True, timeout=600, env={**os.environ, "PYTHONHASHSEED": "4242"},
    )  # fmt: skip
    return [(w, ids, scores) for w, ids, scores in json.loads(done.stdout.splitlines()[-1])]


def test_200_queries_replay_to_identical_top_10_ids_with_scores_monotone_in_rank(db: Database) -> None:
    run(record_opt_out(db.dsn))
    rng = random.Random(20261203)  # noqa: S311 -- a fixed seed for a fixed index and query list, not a secret
    _index(db, rng)
    queries = _queries(rng)
    first, second = _pass(db.dsn, queries), _in_another_process(db.dsn, queries)
    assert len(first) == len(second) == QUERIES
    assert {w for w, _, _ in first} == {w for w, _, _ in second} and len({w for w, _, _ in first}) == 1
    for params, (_, ids_a, scores_a), (_, ids_b, scores_b) in zip(queries, first, second, strict=True):
        assert ids_a == ids_b, params
        assert scores_a == scores_b, params
        assert scores_a == sorted(scores_a, reverse=True), params
    assert sum(1 for _, ids, _ in first if len(ids) == 10) > QUERIES // 2  # the replay is not vacuous

    with db.connect() as conn:  # every frozen set of both passes: score never rises with rank
        sets = rows_of(conn, "SELECT scores FROM search_sets")
    assert len(sets) == 2 * QUERIES
    assert all(list(s) == sorted(s, reverse=True) for (s,) in sets)


if __name__ == "__main__":  # the second pass (``_in_another_process``): JSON in on stdin, JSON out on stdout
    given = json.load(sys.stdin)
    print(json.dumps(_pass(given["dsn"], given["queries"])))
