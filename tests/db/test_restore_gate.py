"""The restore gate's drills on the Postgres layer (Part 03 §3.11.2; REQ-C1-18, REQ-A3-27, REQ-B2-32; M4c.5b,
ADR-079). A drill restores as RB-4 does: a copy of the data directory (the snapshot), the user-state copy
(``es-userstate-dump``), changes by the real writers (their safety records in the test's bucket), then ``es-restore``
and ``migrate`` on the copy of the data directory.

- **The drill of REQ-C1-18**: a suppression, a revocation, an account deletion, a ban, an outlet tightening, a purge,
  a lower cap and new ingest after the user-state copy; one object of each of the seven ``op`` values, all written by
  the writers (D-M4c.5a-2); the gate's own applications add no ``ops_journal`` row. Removed is 404, revoked is 401,
  the account is gone with its ``quota_counters``, the outlet's documents are denied with no summary, the watermark
  does not fall, today's counters equal the ledger's, and the retention cut ran (REQ-B2-32, REQ-A3-27).
- **Each change with the copy taken before and after it**, a ``rights_class`` tightening, a lower cap and a purge
  after the snapshot among them.
- **Further cases**, each its own test: a blurb switch-off over a copy holding it on (Q-90); a cap record of 100 over
  a stored 50; two objects with one ``seq``; a lift older than the copy; a start without ``es-restore``; a session
  ended after the copy; a record naming a column the schema lacks; a record uploaded without a commit. The copy's timer
  firing before ``es-restore`` is ``tests/db/test_userstate.py``'s refusal case.
- **The gate's own refusals**: an unreadable bucket writes nothing; a name that is no record's, or does not match its
  content, and a broken foreign key keep the gate closed; an object past ``READ_DAYS`` is passed over.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from es_host import userstate

from es.config.policy import Ruling
from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.ops import accounts
from es.ops.content import ai_output_purge
from es.ops.policy import set_policy
from es.ops.restore_gate import GateError, StoreUnreadable
from es.registry import loader
from es.shell.deletion import delete_account
from es.shell.metering import rebuild
from es.shell.safety import DirectoryStore
from es.shell.sessions import end_session, validate_session
from tests.db.rights_rows import store_document
from tests.db.test_es_admin_commands import as_api, doc_ref, es_admin, legal_row, new_account, stored_documents
from tests.db.test_registry_load import variant
from tests.support.console import new_session
from tests.support.database import Database
from tests.support.registry import fixture_registry
from tests.support.restore import Copies, bucket, copies, gate, gate_state, postgres, served
from tests.support.safety import uploaded
from tests.support.search import scalar
from tests.support.shell import bearer, http_client

__all__ = ["copies"]  # the fixture

R = "drill"
IDENTITY_KEY = b"\x01" * 32
RULINGS = {r.ruling_id: r for r in (Ruling("test-on", "display_publisher_description", (True,), "t"),
                                    Ruling("Q-22", "display_publisher_description", (False,), "t"))}  # fmt: skip
OPS = {"suppress", "purge_output", "revoke_key", "delete_account", "ban", "restrict_outlet", "restrict_policy"}


@dataclass
class W:
    db: Database
    mp: pytest.MonkeyPatch
    store: DirectoryStore  # the bucket: safety/ and userstate/
    docs: dict[str, UUID]
    keep: UUID  # two keys; the first is revoked
    keys: list[Any]
    gone: UUID  # deleted
    banned: UUID  # terminated: deleted and banned

    def admin(self, *argv: str) -> None:
        assert es_admin(self.db, self.mp, *argv) == 0, argv

    def copy(self) -> None:
        assert userstate.dump(postgres(self.db), bucket(self.store)) is not None

    def restart(self, target: Database) -> dict[str, str]:
        """``es-restore``, then ``migrate`` (RB-4)."""
        userstate.restore(postgres(target), bucket(self.store))
        return gate(target, self.store)

    def policy(self, key: str, value: Any, ruling: str | None = None) -> None:
        as_api(self.db, lambda c: set_policy(c, key, value, actor="es-admin", reason=R, ruling=ruling, rulings=RULINGS))


def _usage(db: Database, account: UUID, n: int) -> None:
    with db.connect() as c:
        c.execute("INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, api_version, "
                  "endpoint_class, endpoint_id, status, surface, quota) SELECT now(), uuidv7(), %s, uuidv7(), 1, 5, "
                  "'2026-11-20', 'live_read', 1, 200, 'rest', 'search_daily' FROM generate_series(1, %s)",
                  [account, n])  # fmt: skip
        c.execute("INSERT INTO quota_counters (account_id, quota, window_start, used) "
                  "VALUES (%s, 'search_daily', date_trunc('day', now(), 'UTC'), %s)", [account, n])  # fmt: skip


@pytest.fixture
def w(db: Database, conn: Any, monkeypatch: pytest.MonkeyPatch, safety_store: DirectoryStore) -> W:
    """The test registry and its three documents with summaries; three accounts, each with today's usage."""
    docs = stored_documents(db, conn)
    keep, keys = new_account(db, 7501, keys=2)
    gone, _ = new_account(db, 7502, keys=1)
    banned, _ = new_account(db, 7503)
    for account, n in ((keep, 3), (gone, 2), (banned, 1)):
        _usage(db, account, n)
    return W(db, monkeypatch, safety_store, docs, keep, keys, gone, banned)


def _q(db: Database, statement: str, *params: Any) -> Any:
    with db.connect() as c:
        return scalar(c, statement, list(params))


def _status(db: Database, key: str, document: UUID) -> int:
    with http_client(served(db)) as client:
        return int(client.get(f"/v1/documents/{doc_ref(document)}", headers=bearer(key)).status_code)


def _terminate(w: W) -> None:
    as_api(w.db, lambda c: accounts.account_terminate(c, f"acc_{w.banned}", reason=R, identity_key=IDENTITY_KEY))


# Each change by its writer, and what holds once it is in force.
type Change = tuple[Callable[[W], object], Callable[[Database, W], bool]]
CHANGES: dict[str, Change] = {
    "suppression": (
        lambda w: w.admin("suppression", "apply", "--document", doc_ref(w.docs["b"]), "--effect", "remove",
                          "--basis", "policy", "--reason", R),
        lambda db, w: _status(db, w.keys[1].key, w.docs["b"]) == 404),
    "revocation": (
        lambda w: w.admin("key", "revoke", w.keys[0].display_prefix),
        lambda db, w: _status(db, w.keys[0].key, w.docs["a"]) == 401),
    "account deletion": (
        lambda w: as_api(w.db, lambda c: delete_account(c, w.gone, identity_key=IDENTITY_KEY)),
        lambda db, w: _q(db, "SELECT count(*) FROM accounts WHERE account_id = %s", w.gone) == 0
        and _q(db, "SELECT count(*) FROM quota_counters WHERE account_id = %s", w.gone) == 0),
    "ban": (
        _terminate,
        lambda db, w: _q(db, "SELECT count(*) FROM banned_identities WHERE reason = 'abuse'") == 1
        and _q(db, "SELECT count(*) FROM accounts WHERE account_id = %s", w.banned) == 0),
    "outlet tightening": (
        lambda w: w.admin("outlet", "flag", "tribune.test", "summary_disabled", "on", "--reason", R),
        lambda db, w: _q(db, "SELECT ai_input FROM documents WHERE document_id = %s", w.docs["t"]) == "deny"
        and _q(db, "SELECT count(*) FROM summaries WHERE document_id = %s", w.docs["t"]) == 0),
    "rights_class tightening": (
        lambda w: as_api(w.db, lambda c: loader.load_registry(
            c, variant(2, gazette_example={"rights_class": "metadata_only"}), actor="test")),
        lambda db, w: _q(db, "SELECT count(*) FROM documents WHERE ai_input = 'deny' AND document_id = ANY (%s)",
                         [w.docs["a"], w.docs["b"]]) == 2),
    "output purge": (
        lambda w: w.admin("ai-output", "purge", doc_ref(w.docs["a"]), "--reason", R),
        lambda db, w: _q(db, "SELECT count(*) FROM summaries WHERE document_id = %s", w.docs["a"]) == 0),
    "lower cap": (
        lambda w: w.admin("policy", "set", "blurb_cap_chars", "100", "--reason", R),
        lambda db, w: _q(db, "SELECT value FROM policy_config WHERE key = 'blurb_cap_chars'") == 100),
    "suspension": (  # a ban record on accounts (Q-93)
        lambda w: as_api(w.db, lambda c: accounts.account_suspend(c, f"acc_{w.gone}", reason=R)),
        lambda db, w: _q(db, "SELECT status FROM accounts WHERE account_id = %s", w.gone) == "suspended"),
}  # fmt: skip


def test_the_drill_serves_none_of_what_was_restricted_after_the_user_state_copy(w: W, copies: Copies) -> None:
    with w.db.connect() as c:
        old = _ingest(c, "tribune.test", "old")  # past the window in the snapshot (below)
    snapshot = copies.data(w.db)
    w.copy()
    for change in ("suppression", "revocation", "account deletion", "ban", "outlet tightening", "output purge",
                   "lower cap"):  # fmt: skip
        CHANGES[change][0](w)
    with w.db.connect() as c:
        _ingest(c, "gazette.example", "new")  # new ingest
        watermark = scalar(c, "SELECT seq FROM ingest_clock")
    objects = uploaded(w.store)
    assert {o["op"] for o in objects} == OPS  # every op, every object a writer's
    with snapshot.connect() as c, c.transaction():
        c.execute("UPDATE quota_counters SET used = used + 40")  # drift the ledger does not have
        for table in ("documents", "search_docs", "search_text"):
            c.execute(f"UPDATE {table} SET published_at = now() - interval '100 days' WHERE document_id = %s", [old])  # noqa: S608
    out = w.restart(snapshot)
    assert out["gate"].startswith(f"{len(objects)} safety record(s) applied") and out["open"] == "serving_gate open"
    for change in ("suppression", "revocation", "account deletion", "ban", "outlet tightening", "output purge"):
        assert CHANGES[change][1](snapshot, w), change
    assert _q(snapshot, "SELECT value FROM policy_config WHERE key = 'blurb_cap_chars'") == 100
    assert _q(snapshot, "SELECT seq FROM ingest_clock") >= watermark  # the watermark does not fall
    assert _q(snapshot, "SELECT count(*) FROM documents WHERE document_id = %s", old) == 0  # the retention cut ran
    with psycopg.connect(snapshot.dsn, autocommit=True) as c:
        counters = {(r[0], r[1]): r[2] for r in c.execute("SELECT account_id, quota::text, used FROM quota_counters")}
    ledger = as_api(snapshot, lambda c: rebuild(c, datetime.now(UTC).replace(hour=0, minute=0, second=0,
                                                                              microsecond=0)))  # fmt: skip
    assert counters == ledger == {(w.keep, "search_daily"): 3}  # today's counters are the ledger's
    seqs = {int(p.name[:12]) for p in (w.store.root / "safety").iterdir()}
    assert _q(snapshot, "SELECT array_agg(seq ORDER BY seq) FROM ops_journal") == sorted(seqs)  # no row of its own


def _ingest(c: Any, domain: str, key: str) -> UUID:
    """One more live document of ``domain``, as ``stored_documents`` stores them (the clock bumped)."""
    loaded_at = scalar(c, "SELECT max(loaded_at) FROM outlet_registry_versions")
    vid = scalar(c, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    record = rights.resolve(fixture_registry().by_domain()[domain].outlet_rights(1, loaded_at), [], rights_vid=vid)
    return store_document(c, domain, record, key)


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("change", sorted(CHANGES))
def test_a_change_holds_after_the_restore_with_the_copy_taken_before_or_after_it(
    w: W, copies: Copies, change: str, when: str
) -> None:
    make, holds = CHANGES[change]
    snapshot = copies.data(w.db)
    if when == "after":
        make(w)
    w.copy()
    if when == "before":
        make(w)
    assert not holds(snapshot, w)  # the snapshot predates it
    w.restart(snapshot)
    assert holds(snapshot, w)


def test_a_blurb_switch_off_after_a_copy_holding_it_on_is_off_after_the_restore(w: W, copies: Copies) -> None:
    w.policy("display_publisher_description", True, "test-on")
    snapshot = copies.data(w.db)
    w.copy()
    w.policy("display_publisher_description", False, "Q-22")
    w.restart(snapshot)
    assert _q(snapshot, "SELECT value FROM policy_config WHERE key = 'display_publisher_description'") is False


def test_a_cap_record_of_100_over_a_stored_50_leaves_50(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    w.admin("policy", "set", "blurb_cap_chars", "50", "--reason", R)
    w.copy()  # holds 50
    w.policy("blurb_cap_chars", 300)  # a loosening: no record
    w.admin("policy", "set", "blurb_cap_chars", "100", "--reason", R)  # its seq is not in the copy
    w.restart(snapshot)
    assert _q(snapshot, "SELECT value FROM policy_config WHERE key = 'blurb_cap_chars'") == 50


def _put(w: W, seq: int, record: dict[str, Any]) -> str:
    body = json.dumps(record, sort_keys=True).encode()
    name = f"safety/{seq:012d}-{hashlib.sha256(body).hexdigest()[:8]}.json"
    (w.store.root / name).write_bytes(body)
    return name


def _only(w: W) -> tuple[str, dict[str, Any]]:
    (name,) = [n.relative_to(w.store.root).as_posix() for n in (w.store.root / "safety").iterdir()]
    return name, json.loads((w.store.root / name).read_bytes())


def test_two_objects_with_one_seq_are_both_applied(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    w.copy()
    w.admin("key", "revoke", w.keys[0].display_prefix)
    name, record = _only(w)
    record["image"]["key_id"] = f"key_{w.keys[1].key_id}"
    _put(w, int(name[7:19]), record)
    w.restart(snapshot)
    assert _status(snapshot, w.keys[0].key, w.docs["a"]) == _status(snapshot, w.keys[1].key, w.docs["a"]) == 401


def test_a_lift_older_than_the_copy_is_not_undone_by_the_suppression_it_lifts(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    CHANGES["suppression"][0](w)
    lifted = _q(w.db, "SELECT suppression_id FROM suppressions")
    w.admin("suppression", "lift", str(lifted), "--reason", R)
    w.copy()
    w.restart(snapshot)
    assert _q(snapshot, "SELECT status FROM documents WHERE document_id = %s", w.docs["b"]) == "live"


@pytest.mark.parametrize("change", ["outlet tightening", "rights_class tightening", "output purge", "suspension"])
def test_an_ordinary_start_applies_a_record_its_database_lacks_by_step_4_alone(
    w: W, copies: Copies, change: str
) -> None:
    """No restore, so step 5 does not run: what holds after the start is the record's own application (a re-resolution
    of the outlet's documents, a summary purged, an account suspended)."""
    behind = copies.data(w.db)  # a database the change's commit never reached
    CHANGES[change][0](w)
    assert not CHANGES[change][1](behind, w)
    assert gate(behind, w.store)["gate"].endswith("safety record(s) applied")
    assert _q(behind, "SELECT count(*) FROM instance_state WHERE key = 'restored'") == 0
    assert CHANGES[change][1](behind, w), change


def test_a_privacy_request_after_the_copy_erases_the_restored_rows_pointers(w: W, copies: Copies) -> None:
    """Q-73 in step 4: the request's row, applied again, erases the pointer of the earlier row of its hash that the copy
    restored (step 5 re-applies effects only, so this is the record's application)."""
    w.admin("suppression", "apply", "--document", doc_ref(w.docs["b"]), "--effect", "ai_off", "--basis", "policy",
            "--reason", R)  # fmt: skip
    with w.db.connect() as c, c.transaction():  # a pointer into an ingest file (these documents were stored without)
        c.execute("SET LOCAL session_replication_role = replica")  # past the append-only trigger
        c.execute("UPDATE suppressions SET origin_path = 'ccnews/a.warc.gz', origin_offset = 0, origin_length = 10")
    snapshot = copies.data(w.db)
    w.copy()
    with w.db.connect() as c:
        ref = legal_row(c, "privacy_request")
    w.admin("suppression", "apply", "--document", doc_ref(w.docs["b"]), "--effect", "remove", "--basis",
            "privacy_request", "--reason", R, "--request", ref)  # fmt: skip
    assert _q(snapshot, "SELECT count(*) FROM suppressions WHERE origin_path IS NOT NULL") == 1
    w.restart(snapshot)
    assert _q(snapshot, "SELECT count(*) FROM suppressions") == 2
    assert _q(snapshot, "SELECT count(*) FROM suppressions WHERE origin_path IS NOT NULL") == 0


def test_a_ban_record_over_an_expired_stored_ban_replaces_it_whole(w: W, copies: Copies) -> None:
    """§8.1's upsert in step 4: an expired abuse row met by a self-deletion's cooldown record becomes that cooldown
    (a live one would stay abuse)."""
    snapshot = copies.data(w.db)
    w.copy()
    CHANGES["account deletion"][0](w)
    cooldown = _q(w.db, "SELECT to_jsonb(b) FROM banned_identities b")
    assert cooldown["reason"] == "deletion_cooldown"
    userstate.restore(postgres(snapshot), bucket(w.store))
    with snapshot.connect() as c:
        c.execute("INSERT INTO banned_identities (github_id_hash, reason, banned_at, expires_at) VALUES "
                  "(decode(%s, 'hex'), 'abuse', now() - interval '13 months', now() - interval '1 month')",
                  [cooldown["github_id_hash"].removeprefix("\\x")])  # fmt: skip
    gate(snapshot, w.store)
    assert _q(snapshot, "SELECT to_jsonb(b) FROM banned_identities b") == cooldown


def test_a_start_without_es_restore_stays_closed(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    w.copy()
    with pytest.raises(GateError, match="RB-4"):
        gate(snapshot, w.store)
    assert gate_state(snapshot)["state"] == "closed"
    with http_client(served(snapshot)) as client:
        health, read = client.get("/healthz"), client.get(f"/v1/documents/{doc_ref(w.docs['a'])}",
                                                           headers=bearer(w.keys[1].key))  # fmt: skip
        page = client.get("/")
    assert [health.status_code, read.status_code, page.status_code] == [503, 503, 503]
    assert "gate closed" in health.text and "gate closed" in read.text


def test_a_session_ended_after_the_copy_stays_ended(w: W, copies: Copies) -> None:
    token = new_session(w.db, w.keep)
    snapshot = copies.data(w.db)
    w.copy()
    as_api(w.db, lambda c: end_session(c, token))
    assert as_api(snapshot, lambda c: validate_session(c, token)) is not None  # live in the snapshot
    w.restart(snapshot)
    assert as_api(snapshot, lambda c: validate_session(c, token)) is None


def test_a_record_naming_a_column_the_schema_lacks_keeps_the_gate_closed(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    w.copy()
    CHANGES["suppression"][0](w)
    name, record = _only(w)
    (w.store.root / name).unlink()  # a later schema's writer made it
    _put(w, int(name[7:19]), {**record, "image": {**record["image"], "added_later": 1}})
    userstate.restore(postgres(snapshot), bucket(w.store))
    with pytest.raises(GateError, match=r"lacks \(added_later\)"):
        gate(snapshot, w.store)
    assert gate_state(snapshot)["state"] == "closed"
    assert _q(snapshot, "SELECT count(*) FROM suppressions") == 0  # the object's transaction rolled back


def test_a_record_uploaded_without_a_commit_is_applied(w: W) -> None:
    async def rolled_back(c: Any) -> None:
        async with c.transaction(force_rollback=True):
            await ai_output_purge(c, doc_ref(w.docs["a"]), reason=R)

    as_api(w.db, rolled_back)
    assert _q(w.db, "SELECT count(*) FROM summaries WHERE document_id = %s", w.docs["a"]) == 1
    assert [o["op"] for o in uploaded(w.store)] == ["purge_output"]
    assert gate(w.db, w.store)["gate"] == "1 safety record(s) applied"  # an ordinary start: step 4 alone
    assert _q(w.db, "SELECT count(*) FROM summaries WHERE document_id = %s", w.docs["a"]) == 0


def test_an_unreadable_bucket_fails_migrate_and_writes_nothing(w: W, tmp_path: Any) -> None:
    class Unreadable(DirectoryStore):
        async def list(self, prefix: str) -> list[str]:
            raise OSError("no route")

    before = _q(w.db, "SELECT jsonb_object_agg(key, value) FROM instance_state")
    with pytest.raises(StoreUnreadable):
        gate(w.db, Unreadable(tmp_path))
    assert _q(w.db, "SELECT jsonb_object_agg(key, value) FROM instance_state") == before  # the gate stays open


_MALFORMED: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "image not an object": lambda r: {**r, "image": [r["image"]]},
    "time not a time": lambda r: {**r, "at": "yesterday"},
    "time without its zone": lambda r: {**r, "at": r["at"][:19]},
}


@pytest.mark.parametrize("damage", ["not a record's name", "content changed", *_MALFORMED])
def test_an_object_that_is_not_a_writer_s_keeps_the_gate_closed(w: W, damage: str) -> None:
    CHANGES["revocation"][0](w)
    name, record = _only(w)
    path = w.store.root / name
    if damage == "content changed":
        path.write_bytes(path.read_bytes().replace(b'"operator"', b'"leaked"'))
    elif damage in _MALFORMED:  # named by its own hash, as a writer would: only its shape is wrong
        path.unlink()
        _put(w, int(name[7:19]), _MALFORMED[damage](record))
    else:
        path.rename(w.store.root / "safety" / "note.json")
    with w.db.connect() as c:
        c.execute("DELETE FROM ops_journal")
    with pytest.raises(GateError):
        gate(w.db, w.store)
    assert gate_state(w.db)["state"] == "closed"


def test_an_object_older_than_the_read_window_is_passed_over(w: W) -> None:
    CHANGES["output purge"][0](w)
    name, record = _only(w)
    (w.store.root / name).unlink()
    _put(w, int(name[7:19]), {**record, "at": (datetime.now(UTC) - timedelta(days=13)).isoformat()})
    with w.db.connect() as c:
        c.execute("DELETE FROM ops_journal")
    assert gate(w.db, w.store)["gate"] == "0 safety record(s) applied"
    assert _q(w.db, "SELECT count(*) FROM ops_journal") == 0


def test_a_foreign_key_the_load_broke_keeps_the_gate_closed(w: W, copies: Copies) -> None:
    snapshot = copies.data(w.db)
    w.copy()
    userstate.restore(postgres(snapshot), bucket(w.store))
    with snapshot.connect() as c, c.transaction():
        c.execute("SET LOCAL session_replication_role = replica")
        c.execute("UPDATE api_keys SET replaced_by = uuidv7() WHERE key_id = %s", [w.keys[1].key_id])
    with pytest.raises(GateError, match="api_keys_replaced_by_fkey"):
        gate(snapshot, w.store)
    assert gate_state(snapshot)["state"] == "closed"
