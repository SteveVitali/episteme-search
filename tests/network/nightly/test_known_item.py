"""Known-item MRR@10 for headlines on the committed locator fixture (REQ-C2-04; spec Part 05 §5.13; M1.4 AC 3).

Selected by the ``nightly`` job (and locally with ``pytest -m network tests/network/nightly``). The records are read
from Common Crawl (one ranged read each, verified by its SHA-256, cached 97 days outside the repository) and extracted
by S4 in process; their text never reaches the repository (I-6). Each article is stored with the publishing code's
own vector builders, then each headline is the query of one lexical search (``SqlLexicalRetriever``, the request's
window, no filter). MRR@10 is the mean of 1/rank of the article in its own top 10 (0 outside it), against REQ-C2-04's
0.80. The result is printed (and written to ``build/known_item/report.json``) whether it passes or not.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from es.search.lexical import LexicalFilters, SqlLexicalRetriever
from es.sources.ccnews.locator import load_locators
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, store
from tests.support.database import Database
from tests.support.known_item import FIXTURE, default_cache, materialized_articles
from tests.support.pins import REPO_ROOT
from tests.support.pipeline import run

pytestmark = pytest.mark.network

THRESHOLD = 0.80  # REQ-C2-04: known-item MRR@10 >= 0.80 for headlines
MIN_ARTICLES = 250  # of the 293 locators: S4 may come to refuse a few; a large loss is a failure, not a smaller test
REPORT = REPO_ROOT / "build" / "known_item" / "report.json"


def test_headline_known_item_mrr_at_10_meets_the_threshold(
    conn: psycopg.Connection[Any], db: Database, capsys: pytest.CaptureFixture[str]
) -> None:
    entries = load_locators(FIXTURE)
    found = materialized_articles(entries, default_cache())  # its client closed on return (ADR-089)
    assert len(found) >= MIN_ARTICLES, f"{len(found)} of {len(entries)} locators still extract as articles"
    now = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    # The documents sit inside the window, an hour apart in file order (the dates break rank ties only).
    docs = [Doc(a.title, now - timedelta(hours=1 + i), a.body, a.description) for i, a in enumerate(found)]
    ids = store(conn, outlet(conn, "known-item.example"), docs)

    async def ranks() -> list[int | None]:
        retriever = SqlLexicalRetriever()
        out: list[int | None] = []
        async with await connect(db.dsn) as aconn:
            for doc, document_id in zip(docs, ids, strict=True):
                row = await (await aconn.execute("SELECT now() - (SELECT search_window())")).fetchone()
                assert row is not None
                result = await retriever.retrieve(aconn, doc.title, LexicalFilters(window_start=row[0]))
                top = [h.document_id for h in result.hits[:10]]
                out.append(top.index(document_id) + 1 if document_id in top else None)
        return out

    found_ranks = run(ranks())
    mrr = sum(1 / r for r in found_ranks if r is not None) / len(found_ranks)
    report = {
        "requirement": "REQ-C2-04",
        "fixture": FIXTURE.relative_to(REPO_ROOT).as_posix(),
        "locators": len(entries),
        "articles": len(found),
        "mrr_at_10": round(mrr, 4),
        "threshold": THRESHOLD,
        "at_rank_1": sum(1 for r in found_ranks if r == 1),
        "outside_top_10": sum(1 for r in found_ranks if r is None),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    with capsys.disabled():  # a passing run's log shows the score too (D-M1.4-1 reads it there)
        print(f"\nknown-item MRR@10 (headlines): {mrr:.4f} over {len(found)} articles; REQ-C2-04 threshold {THRESHOLD}")
    assert mrr >= THRESHOLD, report
