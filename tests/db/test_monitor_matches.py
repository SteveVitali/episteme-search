"""EP-13 ``GET /v1/monitors/{monitor_id}/matches`` over a test database (M4a.2 AC5, AC6, the cap row of M4a.1;
REQ-B1-31, REQ-C5-15, REQ-C5-04, REQ-C5-06, REQ-B1-19, REQ-F3-03; spec Part 07 §7.7, Part 01 §1.12.4).

The production registry as ``production_app`` wires it (``tests.support.monitors.monitor_world``), with matches made
by the real sweep (``tests.support.sweep``). Synthetic text only (I-6).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ids import IdPrefix, format_id, match_id
from es.ingest.embed import seed_space_sync
from es.monitors.cursor import MatchCursor
from tests.db.search_rows import remove
from tests.support.database import Database
from tests.support.monitors import TEST_CURSOR_KEY, MonitorWorld, monitor_world
from tests.support.shell import db_now, make_keys
from tests.support.sweep import Doc, plant_monitor, publish_now, set_theta, source, sweep, unit

BODY = "Residents spoke with officials about the schedule for an hour on Monday."


@pytest.fixture
def w(db: Database) -> MonitorWorld:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
    return monitor_world(db)


@pytest.fixture
def conn(w: MonitorWorld) -> Any:
    with psycopg.connect(w.db.dsn, autocommit=True) as c:
        yield c


def poll(w: MonitorWorld, monitor: UUID, after: str | None = None, first: int | None = None) -> dict[str, Any]:
    params = {k: v for k, v in (("after", after), ("first", first)) if v is not None}
    response = w.call("GET", f"/v1/monitors/{format_id(IdPrefix.MONITOR, monitor)}/matches", params=params)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def documents(page: dict[str, Any]) -> list[UUID]:
    return [UUID(e["node"]["document"]["document_id"].removeprefix("doc_")) for e in page["edges"]]


def codes(page: dict[str, Any]) -> dict[str, Any]:
    return {n["code"]: n.get("details") for n in page["notices"]}


def publish(conn: Any, n: int, now: datetime, title: str = "Harbor") -> list[UUID]:
    return publish_now(conn, source(conn), [Doc(f"{title} {i}", now - timedelta(hours=1), BODY) for i in range(n)])


def test_an_ingest_and_poll_fixture_across_three_sweeps(w: MonitorWorld, conn: Any) -> None:
    now = db_now(w.db)
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    sweep(w.db)
    empty = poll(w, monitor)
    assert empty["edges"] == [] and empty["page_info"]["end_cursor"] is None
    assert empty["freshness"] and empty["read_model_watermark"] >= 0
    first = publish(conn, 3, now)
    publish(conn, 2, now, "Unrelated")  # matches nothing
    assert poll(w, monitor, empty["resume_after"])["edges"] == []  # ingested, not yet swept
    sweep(w.db)
    page = poll(w, monitor, empty["resume_after"])
    assert documents(page) == first
    assert page["resume_after"] == page["page_info"]["end_cursor"]
    second = publish(conn, 4, now)
    sweep(w.db)
    two = poll(w, monitor, page["resume_after"], first=2)  # a page shorter than the new matches
    assert documents(two) == second[:2] and two["page_info"]["has_next_page"] is True
    rest = poll(w, monitor, two["resume_after"])
    assert documents(rest) == second[2:] and rest["page_info"]["has_next_page"] is False
    tail = poll(w, monitor, rest["resume_after"])  # nothing since: an empty page, the cursor at the sweep's cursor
    assert tail["edges"] == [] and tail["page_info"]["has_previous_page"] is True
    third = publish(conn, 1, now)
    sweep(w.db)
    assert documents(poll(w, monitor, tail["resume_after"])) == third  # no repeat, no gap
    whole = poll(w, monitor)  # without after: from the oldest retained match
    assert documents(whole) == first + second + third
    seqs = [MatchCursor.decode(TEST_CURSOR_KEY, e["cursor"], monitor_id=monitor, now=_epoch(now)).match_seq
            for e in whole["edges"]]  # fmt: skip
    assert seqs == sorted(seqs)
    node = whole["edges"][0]["node"]
    assert node["match_id"] == format_id(IdPrefix.MATCH, match_id(monitor, first[0]))
    assert node["monitor_id"] == format_id(IdPrefix.MONITOR, monitor)
    assert node["score"] is None and node["match_basis"] == "lexical"  # no vector took part


def _epoch(instant: datetime) -> int:
    return int(instant.timestamp())


def test_resume_after_an_empty_page_is_the_later_of_the_cursor_and_the_sweep(w: MonitorWorld, conn: Any) -> None:
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    publish(conn, 2, db_now(w.db), "Unrelated")
    sweep(w.db)
    through = conn.execute("SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through'")
    expected = through.fetchone()[0]
    page = poll(w, monitor)
    decoded = MatchCursor.decode(TEST_CURSOR_KEY, page["resume_after"], monitor_id=monitor, now=_epoch(db_now(w.db)))
    assert decoded.match_seq == expected
    ahead = MatchCursor(monitor, expected + 50, _epoch(db_now(w.db))).encode(TEST_CURSOR_KEY)  # past the sweep
    later = poll(w, monitor, ahead)
    assert later["edges"] == []
    echoed = MatchCursor.decode(TEST_CURSOR_KEY, later["resume_after"], monitor_id=monitor, now=_epoch(db_now(w.db)))
    assert echoed.match_seq == expected + 50  # the given cursor, not the sweep's: the later of the two


def test_score_and_match_basis_on_the_wire(w: MonitorWorld, conn: Any) -> None:
    now = db_now(w.db)
    set_theta(conn, 0.5)
    monitor = plant_monitor(conn, w.account, "harbor", query_embedding=unit(1.0))
    head, near = publish_now(conn, source(conn), [Doc("Harbor gates", now - timedelta(hours=1), BODY),
                                                  Doc("Ocean liner", now - timedelta(hours=1), BODY)],
                             [unit(0.8), unit(0.7)])  # fmt: skip
    sweep(w.db)
    nodes = {UUID(e["node"]["document"]["document_id"][4:]): e["node"] for e in poll(w, monitor)["edges"]}
    assert (nodes[head]["match_basis"], nodes[near]["match_basis"]) == ("both", "semantic")
    assert nodes[head]["score"] == pytest.approx(0.8, abs=0.002)
    assert nodes[near]["score"] == pytest.approx(0.7, abs=0.002)
    assert "retrieval-degraded" not in codes(poll(w, monitor))  # the leg is on


def test_hybrid_with_theta_unset_is_served_lexically_with_the_notice(w: MonitorWorld, conn: Any) -> None:
    """REQ-C5-06's configuration test, on EP-13: the sweep is head-only and the poll says so; a lexical monitor does
    not. (``semantic`` is refused at EP-08 and EP-11 by M4a.1's path, ``test_monitors_api``.)"""
    set_theta(conn, None)
    hybrid = plant_monitor(conn, w.account, "harbor", query_embedding=unit(1.0))
    lexical = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    publish(conn, 1, db_now(w.db))
    sweep(w.db)
    assert codes(poll(w, hybrid))["retrieval-degraded"] == {"served": "lexical"}
    assert "retrieval-degraded" not in codes(poll(w, lexical))
    set_theta(conn, 0.5)
    pending = plant_monitor(conn, w.account, "harbor")  # θ set, no vector: the leg is pending
    assert "retrieval-degraded" in codes(poll(w, pending))


def test_a_cursor_older_than_30_days_or_not_ours_is_invalid(w: MonitorWorld, conn: Any) -> None:
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    other = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    publish(conn, 1, db_now(w.db))
    sweep(w.db)
    now = _epoch(db_now(w.db))
    path = f"/v1/monitors/{format_id(IdPrefix.MONITOR, monitor)}/matches"
    young = MatchCursor(monitor, 0, now - 29 * 86_400).encode(TEST_CURSOR_KEY)
    assert w.call("GET", path, params={"after": young}).status_code == 200
    old = MatchCursor(monitor, 0, now - 31 * 86_400).encode(TEST_CURSOR_KEY)
    valid = poll(w, monitor)["resume_after"]
    tampered = valid[:-2] + ("AA" if valid[-2:] != "AA" else "BA")
    for bad in (old, MatchCursor(other, 0, now).encode(TEST_CURSOR_KEY), MatchCursor(monitor, 0, now).encode(b"k" * 32),
                tampered, valid + "A", "djFrOlsxMyxbMV0sIjAwIl0"):  # fmt: skip
        response = w.call("GET", path, params={"after": bad})
        assert response.status_code == 400 and response.json()["type"].endswith("/invalid-cursor"), bad


def test_another_accounts_monitor_is_not_found(w: MonitorWorld, conn: Any) -> None:
    stranger = make_keys(w.db, 7301)[0]
    theirs = plant_monitor(conn, stranger, "harbor", retrieval="lexical")
    response = w.call("GET", f"/v1/monitors/{format_id(IdPrefix.MONITOR, theirs)}/matches")
    assert response.status_code == 404


def test_a_removed_or_out_of_window_document_is_hidden(w: MonitorWorld, conn: Any) -> None:
    """REQ-B1-19 and REQ-F3-03 on EP-13: hidden at read time through ``listable_documents``, which reads the one window
    function; the page fills from later matches (filtered before the limit)."""
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    now = db_now(w.db)
    ids = publish_now(
        conn,
        source(conn),
        [
            Doc("Harbor old", now - timedelta(hours=40), BODY),
            *[Doc(f"Harbor {i}", now - timedelta(hours=1), BODY) for i in range(3)],
        ],
    )
    sweep(w.db)
    remove(conn, [ids[1]])
    page = poll(w, monitor, first=2)
    assert documents(page) == [ids[0], ids[2]]
    # The window shortened below the document's age, by replacing the one window function as an evaluation database
    # may (§3.5.3): every view that reads it sees the change.
    conn.execute("CREATE OR REPLACE FUNCTION search_window() RETURNS interval LANGUAGE sql STABLE "
                 "AS $$ SELECT interval '1 day' $$")  # fmt: skip
    assert documents(poll(w, monitor)) == [ids[2], ids[3]]
    assert conn.execute("SELECT count(*) FROM monitor_matches").fetchone()[0] == 4  # hidden, not deleted


def test_the_cap_notice_carries_the_dropped_count(w: MonitorWorld, conn: Any) -> None:
    """D-M4a.1-1 (REQ-C5-04) on EP-13: ``monitor-match-cap-reached`` with ``{day, dropped}`` from the counters."""
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    publish(conn, 203, db_now(w.db))
    sweep(w.db)
    page = poll(w, monitor, first=100)
    day = conn.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0]
    assert codes(page)["monitor-match-cap-reached"] == {"day": day.isoformat(), "dropped": 3}
    quiet = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    assert "monitor-match-cap-reached" not in codes(poll(w, quiet))


def test_polling_works_in_every_state(w: MonitorWorld, conn: Any) -> None:
    monitor = plant_monitor(conn, w.account, "harbor", retrieval="lexical")
    [doc] = publish(conn, 1, db_now(w.db))
    sweep(w.db)
    for status, reason in (("paused", None), ("suspended", "secret_reset_required"), ("active", None)):
        conn.execute("UPDATE monitors SET status = %s, status_reason = %s WHERE monitor_id = %s",
                     [status, reason, monitor])  # fmt: skip
        assert documents(poll(w, monitor)) == [doc]
