"""The dry run's plan on the 12,000-document CI fixture (M4a.1 AC2; REQ-C5-05; spec Part 07 §7.3).

The corpus is the committed seeded generator (``es_eval.synthetic``), loaded at test time (I-6). The dry run of a
hybrid monitor (both legs: a mid-frequency pseudo-word and a stored vector as the query vector) runs as ``es_api``
under ``ops/postgresql.conf``'s planner costs; its plan's node types must equal the committed baseline and its shared
buffers (hit + read) stay within 25% of the baseline's. The time is M4c.7's benchmark, not asserted here.
The load's anchor is set ``LEAD`` ahead of now, so the youngest day of the corpus falls in
the last 24 hours (with the anchor at now, the generator's youngest document is older than a day and the dry run
reads nothing). ``ES_WRITE_PLAN_BASELINE=1`` rewrites the baseline (a reviewed change).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from es_eval.synthetic import Corpus, load

from es.monitors.rules import DRY_RUN_SQL, QuerySpec, dry_run_params
from tests.db.test_lexical_plan import as_api, nodes
from tests.support.database import Database
from tests.support.pins import REPO_ROOT

CORPUS = Corpus(documents=12_000, seed=3)
BASELINE = REPO_ROOT / "tests" / "db" / "baselines" / "monitor_dry_run_plan.json"
TOLERANCE = 0.25
# The generator's youngest document is about 2 days 6.7 hours before its anchor: an anchor this far ahead of now puts
# its youngest day in the dry run's 24 hours, with no document dated in the future.
LEAD = timedelta(days=2, hours=6)


@pytest.fixture
def loaded(db: Database) -> Any:
    return load(db.dsn, CORPUS, datetime.now(UTC) + LEAD, log=lambda _: None)


def test_the_dry_run_plan_matches_its_baseline(db: Database, loaded: Any) -> None:
    word = str(CORPUS.words[20])
    with as_api(db) as conn:
        vector = conn.execute("SELECT emb::text FROM doc_embeddings ORDER BY document_id LIMIT 1").fetchone()[0]  # type: ignore[index]
        params = dry_run_params(QuerySpec(word, "hybrid", (), (), True), vector, 0.5)
        conn.execute(DRY_RUN_SQL, params)  # warm: the measured run reads what a repeated dry run reads
        plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + DRY_RUN_SQL, params).fetchone()[0][0]["Plan"]  # type: ignore[index]
    found = {
        "corpus": {"documents": CORPUS.documents, "seed": CORPUS.seed, "word_rank": 20},
        "node_types": [n["Node Type"] for n in nodes(plan)],
        "shared_buffers": plan["Shared Hit Blocks"] + plan["Shared Read Blocks"],
    }
    if os.environ.get("ES_WRITE_PLAN_BASELINE") == "1":
        BASELINE.parent.mkdir(exist_ok=True)
        BASELINE.write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert found["corpus"] == baseline["corpus"]
    assert found["node_types"] == baseline["node_types"]
    assert abs(found["shared_buffers"] - baseline["shared_buffers"]) <= TOLERANCE * baseline["shared_buffers"], found
