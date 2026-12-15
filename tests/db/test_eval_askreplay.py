"""Tier 2's Ask replay on Postgres (M3.8 AC3; REQ-D3-23; spec Part 10 §10.12): the database's k and documents."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import psycopg
from es_eval import askreplay
from es_eval.askreplay import Recording, Replayed, compare, record, rules, tier2
from es_eval.replay import api_dsn

from es.guard import K
from es.llm.builder import build, read_documents
from es.llm.evaluation import Reply
from es.llm.pack import Pack, PackMember
from es.llm.spend import Usage
from tests.db.search_rows import Doc, outlet, remove, store
from tests.support.claude import SETTINGS
from tests.support.database import Database
from tests.support.pipeline import run

NOW = datetime.now(UTC)
BODY = "The harbor council voted to add 14 early crossings on weekdays after a long and crowded meeting."
KEY = "a.example/1"
QUESTION = "When does the ferry resume?"


def stored(db: Database, body: str = BODY) -> UUID:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        (document_id,) = store(conn, outlet(conn, "a.example"), [Doc("Ferry", NOW, body, url_key=KEY)])
    return document_id


async def recording(db: Database, document_id: UUID) -> Recording:
    async with await psycopg.AsyncConnection.connect(api_dsn(db.dsn), autocommit=True) as conn:
        (block,) = await read_documents(conn, [document_id])
    said = Reply(
        UUID(int=7), SETTINGS.model, (" ".join(BODY.split()[:9]) + ". [D1]",), "end_turn", None, Usage(3_000, 40)
    )
    pack = Pack((PackMember(block, block, None),))
    request = build("ask", SETTINGS, [block], question=QUESTION)
    return record("ga-001", QUESTION, request, said, pack=pack, url_keys=[KEY], k=K, origin="synthetic")


def replayed(db: Database, made: Recording) -> Replayed:
    done: Replayed = run(tier2(api_dsn(db.dsn), [made]))
    return done


def test_the_policys_k_decides_and_a_change_of_it_fails(db: Database) -> None:
    made = run(recording(db, stored(db)))
    first = replayed(db, made)
    committed = {"rules": rules(K), "verdicts": first.verdicts}
    assert first.k == K and first.failures == [] and len(first.verdicts) == 1 and compare(first, committed) == []
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        conn.execute("UPDATE policy_config SET value = '9' WHERE key = 'verbatim_guard_k'")
    assert compare(replayed(db, made), committed) == [
        f"ask verdicts: k is 9, the verdict file was written at {K}",
        "ask verdicts: ga-001 differs from the verdict file",
    ]


def test_a_document_the_slice_lost_or_changed_fails_the_replay(db: Database) -> None:
    document_id = stored(db)
    made = run(recording(db, document_id))
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        conn.execute("UPDATE document_texts SET body = body || ' It rained.' WHERE document_id = %s", [document_id])
    assert replayed(db, made).failures == ["ga-001: 1 pack document(s) missing or changed: re-record"]
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        remove(conn, [document_id])
    assert replayed(db, made).failures == ["ga-001: 1 pack document(s) missing or changed: re-record"]


def test_without_recordings_the_rules_alone_are_replayed(db: Database) -> None:
    done = run(tier2(api_dsn(db.dsn), []))
    assert (done.k, done.verdicts, done.failures) == (K, {}, [])
    assert askreplay.compare(done, {"rules": rules(K), "verdicts": {}}) == []
