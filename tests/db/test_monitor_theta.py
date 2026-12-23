"""θ's database half (spec Part 07 §7.1's θ table; REQ-C5-06; M4a.2, ADR-062): the semantic-only candidates of one
day, and θ written for the active space with its audit row. Fake vectors (``tests.support.sweep.unit``) and a fake
labeler; no vendor call. Synthetic text only (I-6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from es_eval.theta import LABEL, procedure, read_candidates, report_json, write_theta

from es.ingest.embed import seed_space_sync
from tests.support.database import Database
from tests.support.search import scalar
from tests.support.sweep import Doc, publish_now, source, unit

BODY = "Residents spoke with officials about the schedule for an hour on Monday."


@pytest.fixture
def conn(db: Database) -> Any:
    with psycopg.connect(db.dsn, autocommit=True) as c:
        seed_space_sync(c)
        yield c


def test_candidates_are_the_days_semantic_only_documents_nearest_first(conn: Any) -> None:
    now = db_now_of(conn)
    today, earlier = now - timedelta(hours=1), now - timedelta(days=2)
    o = source(conn)
    docs = [Doc("Quay lantern notes", today, BODY), Doc("Harbor quay report", today, BODY),  # head match: lexical
            Doc("Quay crane notes", today, BODY, ai_input="deny"), Doc("Quay bell notes", earlier, BODY)]  # fmt: skip
    ids = publish_now(conn, o, docs, [unit(0.9), unit(0.95), unit(0.8), unit(0.99)])
    found = read_candidates(conn, {"q1": ("harbor", unit(1.0))}, today.date())
    keys = dict(conn.execute("SELECT document_id, url_key FROM documents WHERE document_id = ANY (%s)", [ids]))
    assert [c.url_key for c in found] == [keys[ids[0]], keys[ids[2]]]  # not the head match, not another day
    assert [round(c.cosine, 2) for c in found] == [0.9, 0.8] and [c.denied for c in found] == [False, True]
    query = {"q1": ("harbor", unit(1.0))}
    assert [c.url_key for c in read_candidates(conn, query, today.date(), limit=1)] == [keys[ids[0]]]
    assert [c.url_key for c in read_candidates(conn, query, today.date(), floor=0.85)] == [keys[ids[0]]]
    conn.execute("SET TimeZone = 'Pacific/Kiritimati'")  # UTC+14: the day is still the UTC day (I-12)
    assert read_candidates(conn, query, today.date()) == found


def test_the_procedure_on_fake_vectors_writes_theta_with_its_audit_row(db: Database, conn: Any) -> None:
    published = db_now_of(conn) - timedelta(hours=1)  # its day, not now's: in 00:00-01:00 UTC they differ
    o = source(conn)
    cosines = [round(0.9 - 0.01 * i, 2) for i in range(12)]
    publish_now(conn, o, [Doc(f"Quay notes {i}", published, BODY) for i in range(12)],
                [unit(c) for c in cosines])  # fmt: skip
    candidates = read_candidates(conn, {"q1": ("lantern", unit(1.0)), "q2": ("bell", unit(1.0))}, published.date())

    def grade(todo: Mapping[str, Sequence[str]]) -> Mapping[str, Mapping[str, int]]:
        return {q: dict.fromkeys(keys, 2) for q, keys in todo.items()}

    report = procedure(candidates, grade, seed=3, day=published.date(), space_id=1)
    assert report.theta == pytest.approx(0.86, abs=0.001) and report.label == LABEL
    assert report.theta is not None
    space = write_theta(conn, report.theta, "a" * 64, "operator")
    stored = scalar(conn, "SELECT monitor_theta FROM embedding_spaces WHERE space_id = %s", [space])
    assert stored == pytest.approx(0.86, abs=0.001)
    audit = conn.execute("SELECT actor, action, object_kind, object_id, old_value, new_value FROM audit_log "
                         "WHERE action = 'monitor_theta.set'").fetchall()  # fmt: skip
    assert len(audit) == 1
    actor, _, kind, object_id, old, new = audit[0]
    assert (actor, kind, object_id, old) == ("operator", "embedding_space", str(space), {"monitor_theta": None})
    assert new["calibration_report_sha256"] == "a" * 64 and "lantern" not in report_json(report)


def test_no_active_space_writes_nothing(db: Database) -> None:
    with psycopg.connect(db.dsn, autocommit=True) as c:
        c.execute("UPDATE embedding_spaces SET status = 'building' WHERE status = 'active'")
        with pytest.raises(LookupError):
            write_theta(c, 0.8, "a" * 64, "operator")
    with psycopg.connect(db.dsn, autocommit=True) as c:
        assert scalar(c, "SELECT count(*) FROM audit_log WHERE action = 'monitor_theta.set'") == 0


def db_now_of(conn: Any) -> Any:
    return conn.execute("SELECT now()").fetchone()[0]
