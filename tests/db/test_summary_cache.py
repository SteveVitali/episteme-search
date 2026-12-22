"""What ends a cached summary, and what does not (M3.7 AC4, AC5; spec Part 06 §6.8 "Invalidation", Part 02 §2.3, §2.5,
§2.8, Part 04 §4.9; REQ-C4-15, REQ-B2-13, REQ-B2-05, REQ-C1-24). The suppression and registry transactions have their
own files (``test_suppressions.py``, ``test_registry_load.py``, ``test_outlet_flag.py``); here a served summary
disappears from the next read, the nightly sweep deletes without a call, and the four policy keys are versioned and
audited. Synthetic text only (I-6)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.types.json import Jsonb

from es.config.policy import Ruling
from es.db.guard_k import guard_k
from es.domain.rights import Channel, RightsSignal
from es.guard import GUARD_COMPONENT, guard_version_string
from es.ingest.signals import Kind
from es.llm.summary_cache import InForce, summary_sweep
from es.ops.policy import PolicyError, set_policy, set_window
from es.registry.flags import set_outlet_flag
from es.worker.kinds import REGISTRY as KINDS
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.voyage import FakeVoyage
from tests.lint.policy import check_policy_writer
from tests.support.ask import BODIES, AskWorld, ask_world
from tests.support.database import Database
from tests.support.documents import plant_summary
from tests.support.pins import REPO_ROOT
from tests.support.pipeline import as_worker, job, load_fixture_registry, run
from tests.support.pipeline_docs import feed
from tests.support.shell import db_now, owner
from tests.support.summary import GOOD, rows, versions_in_force
from tests.support.warcgen import page

type Change = Callable[[psycopg.AsyncConnection[Any]], Awaitable[Any]]

RULINGS = {
    "T-1": Ruling("T-1", "display_publisher_description", (True,), "fixture: the switch on"),
    "T-2": Ruling("T-2", "verbatim_guard_k", (12,), "fixture: k = 12"),
}


def as_operator(db: Database, change: Change) -> Any:
    """``change`` on a connection of ``es_api``, the role ``es-admin`` has."""

    async def body() -> Any:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await change(conn)

    return run(body())


def shown(world: AskWorld, name: str = "d1") -> tuple[str | None, str]:
    card = world.get(f"/v1/documents/{world.wire(name)}").json()["data"]
    return (card["summary"] and card["summary"]["text"], card["summary_status"])


@pytest.fixture
def served(db: Database) -> AskWorld:
    """A world whose ``d1`` has a summary that every read shows."""
    world = ask_world(db)
    world.claude.replies = [GOOD]
    assert world.summarize().status_code == 200 and shown(world)[1] == "available"
    return world


# ---- AC4: the triggers -----------------------------------------------------------------------------------------------


def test_after_the_operators_crawl_block_the_next_read_shows_no_summary(served: AskWorld) -> None:
    """REQ-B2-13's clause: deleted with the flag, and still gone once the flag is cleared. Nothing generates anew."""

    async def flag(conn: Any, on: bool) -> Any:  # fmt: skip
        return await set_outlet_flag(conn, "alpha.example", "crawl_blocked", on, actor="t", reason="fixture")

    asked = len(served.claude.calls)
    assert as_operator(served.db, lambda conn: flag(conn, True)).summaries_deleted == 1
    assert shown(served) == (None, "ai_input_denied") and rows(served.db) == {}
    as_operator(served.db, lambda conn: flag(conn, False))
    assert shown(served) == (None, "not_generated") and len(served.claude.calls) == asked


ALLOWS = RightsSignal(Kind.TDM_RESERVATION, "0", Channel.META, CRAWLED_AT)  # a signal that restricts nothing
NOAI = RightsSignal(Kind.ROBOTS, "noai", Channel.META, CRAWLED_AT)


@pytest.mark.parametrize(
    ("changes", "kept"),
    [
        ({}, True),
        ({"body_text": " Updated."}, True),
        ({"page_signals": (ALLOWS,)}, True),
        ({"page_signals": (NOAI,)}, False),
        ({"page_signals": (NOAI,), "body_text": " Updated."}, False),
        ({"snippet_directive": 20}, False),
        ({"page_signals": (NOAI,), "crawled_at": CRAWLED_AT - timedelta(days=2)}, False),
    ],
    ids=["identical", "cosmetic", "permission", "noai", "cosmetic-noai", "snippet", "older-noai"],
)
def test_a_recapture_ends_the_summary_only_when_the_text_or_the_rights_change(
    db: Database, changes: dict[str, Any], kept: bool
) -> None:
    """§4.9 and §2.5: a cosmetic capture keeps it, and a tightening deletes it whatever the capture's class or age. A
    material capture's delete is ``test_merge_and_embed.py``'s."""
    story = page("summary-story", "https://gazette.example/news/summary-story")
    given = {"crawled_at": CRAWLED_AT + timedelta(hours=6)} | changes
    if "body_text" in given:
        given["body_text"] = story.body_text + given["body_text"]
    body, signals = given.pop("body_text", story.body_text), given.pop("page_signals", ())

    async def body_of() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await feed(db.dsn, [observation(story, offset=1)], FakeVoyage())
        with db.connect() as conn:
            [(document,)] = conn.execute("SELECT document_id FROM documents").fetchall()
            assert isinstance(document, UUID)
            plant_summary(conn, document)
        again = replace(observation(story, offset=2, body_text=body, page_signals=signals), **given)
        await feed(db.dsn, [again], FakeVoyage())

    run(body_of())
    assert len(owner(db, "SELECT 1 FROM documents")) == 1
    assert (len(rows(db)) == 1) is kept


# ---- AC4: the nightly sweep ------------------------------------------------------------------------------------------


def sweep(db: Database, run_: str) -> None:
    async def body() -> None:
        async with job(as_worker(db.dsn), "summary_sweep", f"summary_sweep:{run_}") as ctx:
            await summary_sweep(ctx)

    run(body())


def test_the_sweep_deletes_what_is_not_valid_and_generates_nothing(db: Database) -> None:
    """The worker's job over one row of every kind. It has no client to call Claude with: its process never imports
    the SDK (``tests/unit/test_client_inventory.py``)."""
    now = db_now(db)
    good = versions_in_force(db)
    with db.connect() as conn:
        source = outlet(conn, "sweep.example")
        plans: dict[str, dict[str, Any]] = {
            "ready": {},
            "negative": {"state": "unsummarizable"},
            "failed": {"state": "failed"},
            "model": {"versions": replace(good, model="older")},
            "prompt": {"versions": replace(good, prompt_version=9)},
            "guard": {"versions": replace(good, guard_version=99)},
            "body": {"source_sha256": b"\1" * 32},
            "old-failed": {"state": "failed", "generated_ago": timedelta(days=7)},
            "denied": {},
            "held": {"state": "generating"},
            "dead": {"state": "generating"},
        }
        ids = put(conn, source, [Doc(f"Story {n}", now - timedelta(hours=1), BODIES[0]) for n in plans])
        docs = dict(zip(plans, ids, strict=True))
        for name, plan in plans.items():
            plant_summary(conn, docs[name], **({"versions": good} | plan))
        with conn.transaction():
            conn.execute("UPDATE documents SET ai_input = 'deny' WHERE document_id = %s", [docs["denied"]])
            conn.execute("SELECT sync_search_rows(%s::uuid[])", [[docs["denied"]]])
        for name, left in (("held", 30), ("dead", 0)):
            conn.execute("UPDATE summaries SET lease_expires_at = now() + %s WHERE document_id = %s",
                         [timedelta(seconds=left), docs[name]])  # fmt: skip
    sweep(db, "first")
    assert {n for n, i in docs.items() if i in rows(db)} == {"ready", "negative", "failed", "held"}
    sweep(db, "second")
    assert len(rows(db)) == 4
    [kind] = [k for k in KINDS if k.name == "summary_sweep"]
    assert kind.slot == "maintenance" and kind.schedule is not None and kind.schedule.every == timedelta(days=1)


def test_no_read_path_generates(db: Database) -> None:
    """Every read of documents that could have a summary, with none stored."""
    world = ask_world(db)
    ids = ",".join(world.wire(n) for n in world.docs)
    reads = [
        world.get(f"/v1/documents/{world.wire('d1')}"), world.get("/v1/documents", ids=ids),
        world.get(f"/v1/documents/{world.wire('d1')}/similar"), world.get("/v1/search", q="harbor ferry"),
    ]  # fmt: skip
    assert [r.status_code for r in reads] == [200] * 4
    assert world.claude.calls == [] and rows(db) == {}


# ---- AC5 (REQ-B2-05): the four keys ----------------------------------------------------------------------------------

CHANGES: dict[str, tuple[Any, Any, Callable[[Any, Any], Awaitable[Any]]]] = {
    # key: (a value, one out of its range, the command's function)
    "verbatim_guard_k": (12, 51, lambda c, v: set_policy(c, "verbatim_guard_k", v, actor="op", reason="why",
                                                         ruling="T-2", rulings=RULINGS)),
    "display_publisher_description": (True, "yes", lambda c, v: set_policy(
        c, "display_publisher_description", v, actor="op", reason="why", ruling="T-1", rulings=RULINGS)),
    "blurb_cap_chars": (120, 301, lambda c, v: set_policy(c, "blurb_cap_chars", v, actor="op", reason="why")),
    "window_days": (60, 91, lambda c, v: set_window(c, v, actor="op", reason="why")),
}  # fmt: skip


@pytest.mark.parametrize("key", CHANGES)
def test_every_policy_key_is_versioned_audited_and_held_to_its_range(db: Database, key: str) -> None:
    """Who, when, the old and the new value and the reason; and no change without its audit row."""
    value, outside, command = CHANGES[key]
    stored = "SELECT value, version, changed_by, changed_at FROM policy_config WHERE key = %s"
    audit = "SELECT actor, old_value, new_value, at FROM audit_log WHERE action = 'policy.set' AND object_id = %s"
    [seed] = owner(db, stored, [key])
    with pytest.raises(PolicyError):
        as_operator(db, lambda conn: command(conn, outside))
    assert owner(db, stored, [key]) == [seed] and owner(db, audit, [key]) == []

    as_operator(db, lambda conn: command(conn, value))
    [(now, version, who, at)] = owner(db, stored, [key])
    assert (now, version, who) == (value, seed[1] + 1, "op") and at > seed[3]
    [(actor, old, new, when)] = owner(db, audit, [key])
    assert (actor, old) == ("op", {"value": seed[0], "version": seed[1]}) and when == at
    assert (new["value"], new["version"], new["reason"]) == (value, version, "why")

    owner(db, "CREATE FUNCTION refuse_audit() RETURNS trigger LANGUAGE plpgsql AS "
              "$$BEGIN RAISE EXCEPTION 'audit refused'; END$$")  # fmt: skip
    owner(db, "CREATE TRIGGER refuse_audit BEFORE INSERT ON audit_log FOR EACH ROW EXECUTE FUNCTION refuse_audit()")
    owner(db, "UPDATE policy_config SET value = %s WHERE key = %s", [Jsonb(seed[0]), key])
    with pytest.raises(psycopg.errors.RaiseException, match="audit refused"):
        as_operator(db, lambda conn: command(conn, value))
    assert owner(db, stored, [key])[0][:2] == (seed[0], version)


def test_m13s_writer_lint_finds_no_other_writer_of_the_policy() -> None:
    assert check_policy_writer(REPO_ROOT) == []


def test_a_change_of_k_is_a_new_guard_version_and_ends_every_summary(served: AskWorld) -> None:
    """REQ-B2-05: the row of the new k commits with the change; the old summary is never shown again, and the next
    one is stored under the new version."""
    db, before = served.db, rows(served.db)[served.docs["d1"]]["guard_version"]
    as_operator(db, lambda conn: CHANGES["verbatim_guard_k"][2](conn, 12))
    [(new,)] = owner(db, "SELECT version_id FROM pipeline_versions WHERE component = %s AND version = %s",
                     [GUARD_COMPONENT, guard_version_string(12)])  # fmt: skip
    assert new != before and shown(served) == (None, "not_generated")
    served.claude.replies = [GOOD]
    assert served.summarize().json()["data"]["cache"] == "generated"
    assert rows(db)[served.docs["d1"]]["guard_version"] == new and shown(served)[1] == "available"


def test_the_versions_in_force_fail_closed(db: Database) -> None:
    """Before the guard's row exists a reader finds none, and writes none; a broken k reads as the seed's."""

    async def body(conn: Any) -> tuple[Any, Any, int]:
        none = await InForce().read(conn)
        made = await InForce().register(conn, 10)
        return none, made, await guard_k(conn)

    owner(db, "DELETE FROM pipeline_versions WHERE component = 'guard'")
    none, made, k = as_operator(db, body)
    assert none is None and k == 10
    assert as_operator(db, InForce().read) == made
    assert (made.model, made.prompt_version) == ("claude-opus-5-5", 2)  # version 2 ships since M3.9 (ADR-059)
    owner(db, "UPDATE policy_config SET value = '\"ten\"' WHERE key = 'verbatim_guard_k'")
    assert as_operator(db, guard_k) == 10
