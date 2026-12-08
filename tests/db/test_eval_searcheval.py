"""M1.9's steps on S1 (``es_eval.searcheval``; spec Part 10 §10.6, §10.7; REQ-D3-01, REQ-D3-03; ADR-028).

Anchors are LLM-eligible documents of a local, state or national outlet published inside S1's days, read at the
watermark; their topic comes from the URL's section. Drafts are written as a golden file at stage ``draft`` that the
validator accepts and that pass 2 reads back into the same drafts. The determinism check runs a query through the
product's pipeline twice. Synthetic text (I-6); fakes only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from es_eval import golden, searcheval
from es_eval.drafting import Anchor, Draft, draft_id

from tests.db import rows as db_rows
from tests.db.search_rows import Doc, outlet, store
from tests.support.search import as_api, search_services

type Conn = psycopg.Connection[Any]

FILLER = "The council met on Tuesday and spoke with residents for about an hour about the bridge and the river."


@pytest.mark.parametrize(
    ("url_key", "topic"),
    [
        ("river.example/sports/2026/11/12/a-match", "topic:sports"),
        ("river.example/2026/11/12/news/local/a-story", "topic:news"),
        ("river.example/a-story", "topic:none"),
        ("river.example/12/a-story", "topic:none"),
        ("river.example/x/a-story", "topic:none"),  # a one-letter section is no topic
        ("river.example/Local-News/a-story", "topic:local-news"),
        ("river.example/news_/a-story", "topic:none"),
    ],
)
def test_a_topic_is_the_first_worded_section_of_the_url(url_key: str, topic: str) -> None:
    assert searcheval.topic_of(url_key) == topic
    assert golden._TAG.fullmatch(topic)  # a valid tag


def test_s1_days_run_one_to_twenty_one() -> None:
    first = date(2026, 11, 10)
    at = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)
    assert searcheval.s1_day(at, first) == 1
    assert searcheval.s1_day(at + timedelta(days=20, hours=23), first) == 21
    assert searcheval.s1_day(at - timedelta(seconds=1), first) is None
    assert searcheval.s1_day(at + timedelta(days=21), first) is None


def test_anchors_are_eligible_documents_of_s1_days_at_the_watermark(conn: Conn) -> None:
    first = (datetime.now(UTC) - timedelta(days=5)).date()
    inside = datetime.combine(first, datetime.min.time(), UTC) + timedelta(days=2, hours=3)
    local = outlet(conn, "river.example")
    state = db_rows.outlet(conn, "capitol.example", "state")
    wire = db_rows.outlet(conn, "wire.example", "wire")
    before = inside - timedelta(days=4)  # published before S1's first day
    store(conn, local, [Doc("Bridge repairs", inside, FILLER, url_key="river.example/news/bridge"),
                        Doc("Bridge closure", inside, None, url_key="river.example/news/teaser"),
                        Doc("Bridge budget", inside, FILLER, ai_input="deny", url_key="river.example/news/deny"),
                        Doc("Old bridge", before, FILLER, url_key="river.example/old/x")])  # fmt: skip
    store(conn, state, [Doc("Capitol vote", inside, FILLER, url_key="capitol.example/politics/vote")])
    store(conn, wire, [Doc("Wire copy", inside, FILLER, url_key="wire.example/news/wire")])
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    watermark = int(row[0])
    store(conn, local, [Doc("Later story", inside, FILLER, url_key="river.example/news/later")])  # past the watermark

    anchors, ids = searcheval.anchor_candidates(conn, first, watermark)
    assert sorted(anchors, key=str) == sorted([
        Anchor("capitol.example/politics/vote", "capitol.example", "state", 3, "topic:politics"),
        Anchor("river.example/news/bridge", "river.example", "national", 3, "topic:news"),
    ], key=str)  # fmt: skip
    assert set(ids) == {a.url_key for a in anchors}


def _drafts() -> list[Draft]:
    drafts = []
    for n, (split, day, outlet_name, scope) in enumerate([("dev", 2, "river.example", "local"),
                                                           ("test", 16, "capitol.example", "state"),
                                                           ("reserve", 20, "hill.example", "national")]):  # fmt: skip
        anchor = Anchor(f"{outlet_name}/news/{n}", outlet_name, scope, day, f"topic:t{n}")
        output = {"query": f"bridge repairs {n}", "narrative": "Relevant: the repairs.", "as_of": "not a date",
                  "style": "keyword", "tags": ["local", "time-sensitive"]}  # fmt: skip
        drafts.append(Draft(draft_id("GS-T", anchor), "GS-T", anchor, split, output, "judge:gpt-6-luna@draft-gs-t-1"))
    return drafts


def test_drafts_are_a_valid_draft_golden_file_and_read_back(tmp_path: Path) -> None:
    first = date(2026, 11, 10)
    drafts = _drafts()
    items = searcheval.draft_items(drafts, first, "2026-12-08T12:00:00Z")
    assert [item["item_id"] for item in items] == sorted(d.draft_id for d in drafts)
    items_by_id = {item["item_id"]: item for item in items}
    assert (
        items_by_id[drafts[0].draft_id]["as_of"] == (first + timedelta(days=drafts[0].anchor.day - 1)).isoformat()
    )  # not a date: anchor's
    assert items_by_id[drafts[0].draft_id]["tags"] == ["local", "style:keyword", "time-sensitive", "topic:t0"]
    header = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=True)
    path = tmp_path / "gs-t.jsonl"
    searcheval.write_golden(path, header, items)
    assert golden.validate_file(path) == []
    back = searcheval.drafts_from_items(golden.read_golden_file(path).items, first)
    assert sorted((d.draft_id, d.anchor, d.split, d.output["query"], d.output["style"], d.labeler) for d in back) == (
        sorted((d.draft_id, d.anchor, d.split, d.output["query"], d.output["style"], d.labeler) for d in drafts)
    )
    unlabelled = searcheval.golden_header("GS-T", "draft", "0" * 64, first, labelled=False)
    searcheval.write_golden(path, unlabelled, items)
    assert any(p.rule == "banner" for p in golden.validate_file(path))  # model labels carry the banner


def test_two_runs_of_a_query_give_identical_ranked_ids(db: Any, conn: Conn) -> None:
    when = conn.execute("SELECT now() - interval '2 days'").fetchone()
    assert when is not None
    source = outlet(conn, "river.example")
    store(conn, source, [Doc(f"Bridge repairs {n}", when[0], f"bridge {FILLER} {n}") for n in range(5)])
    services = search_services(db.dsn)

    def factory(_connections: Any, _settings: Any) -> Any:
        return services.pipeline

    result = searcheval.determinism(as_api(db.dsn), ["bridge repairs"], factory, mode="lexical", rerank=False)
    assert result.holds and result.queries == 1 and result.served == {"lexical": 2}
