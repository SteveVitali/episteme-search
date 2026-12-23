"""The safety records of every restricting writer (spec Part 03 §3.11.1; Part 02 §2.3, §2.8, §2.9; Part 08 §8.3, §8.4,
§8.11, §8.12; REQ-C1-17; M4c.5a, ADR-078).

- **Store failing** (one case per writer of REQ-C1-17's acceptance): the command fails and nothing changes, read as a
  snapshot of every table a writer touches, ``ops_journal`` included.
- **``--mirror-later``** and a **suspension**: they commit with the store failing, the record waits with its image, the
  ops check alerts (a suspension's ``ban`` only after 5 minutes), and the worker's pass uploads it and clears the image.
- **Loosening** writes no record, with the store failing, so any record would fail the command.
- **Uploaded**: each ``op``'s object under §3.11.1's name, holding ``op``, ``table_name``, ``pk``, the image and the
  time; its row holds no image.

The revocations of the console, the report form and GitHub's secret scanning call the same function at the same call
point; their failing-save cases are ``tests/db/test_console_account.py``, ``test_report_leak.py`` and
``test_secret_scanning.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest

from es.config.policy import Ruling
from es.db.suppressions import Scope, Suppression, apply_suppression
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ops import accounts
from es.ops.ops_check import OpsCheck
from es.ops.policy import set_policy
from es.registry import loader
from es.shell.deletion import delete_account
from es.shell.safety import DirectoryStore, SafetyRecordError, SafetyStoreError, install_store, mirror_pending
from tests.db.test_es_admin_commands import GAZETTE, Conn, as_api, es_admin, new_account, stored_documents
from tests.db.test_ops_check import checker
from tests.db.test_registry_load import variant
from tests.support.database import Database
from tests.support.safety import FlakyStore, journal, uploaded
from tests.support.search import scalar
from tests.support.shell import DOC_URL, bearer, http_client, pg_app

R = "test reason"
IDENTITY_KEY = b"\x01" * 32
RULINGS = {"on": Ruling("test-on", "display_publisher_description", (True,), "t"),
           "Q-22": Ruling("Q-22", "display_publisher_description", (False,), "t"),
           "k": Ruling("test-k", "verbatim_guard_k", (8, 12), "t")}  # fmt: skip
# Every table a writer of §3.11.1 changes.
TABLES = ("suppressions", "documents", "summaries", "outlets", "outlet_registry_versions", "policy_config",
          "api_keys", "accounts", "banned_identities", "console_sessions", "audit_log", "ops_journal")  # fmt: skip


def _snapshot(conn: Conn) -> dict[str, list[str]]:
    return {t: sorted(r[0] for r in conn.execute(f"SELECT t::text FROM {t} t")) for t in TABLES}  # noqa: S608


@pytest.fixture
def store(tmp_path: Path) -> FlakyStore:
    """The bucket, unreachable until a test sets ``failing = False``."""
    flaky = FlakyStore(tmp_path / "bucket")
    install_store(flaky)
    return flaky


@pytest.fixture
def world(db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, store: FlakyStore) -> dict[str, Any]:
    """The test registry, three live documents with summaries, and an account with two keys (made while the store is
    working; it is failing again when the test starts)."""
    store.failing = False
    docs = stored_documents(db, conn)
    account, keys = new_account(db, 7301, keys=2)
    store.failing = True
    return {"docs": docs, "account": account, "keys": keys, "mp": monkeypatch, "store": store}


def _policy(db: Database, key: str, value: Any, *, ruling: str | None = None, **kwargs: Any) -> Any:
    rulings = {r.ruling_id: r for r in RULINGS.values()}
    return as_api(db, lambda c: set_policy(c, key, value, actor="es-admin", reason=R, ruling=ruling, rulings=rulings,
                                           **kwargs))  # fmt: skip


def _raises(step: Callable[[], Any]) -> int:
    with pytest.raises(SafetyRecordError):
        step()
    return 1


def _leak(db: Database, w: dict[str, Any], scheme: str) -> int:
    """§8.4's URL and plain-HTTP paths: the request is refused (400, 403) either way, and claims no revocation."""
    raw = w["keys"][1].key
    with http_client(pg_app(db), scheme=scheme) as client:
        sent = client.get(f"{DOC_URL}?key={raw}" if scheme == "https" else DOC_URL, headers=bearer(raw))
    assert sent.status_code == (400 if scheme == "https" else 403) and "has been revoked" not in sent.text
    return 1


def _automatic(db: Database, w: dict[str, Any]) -> int:
    scope = Scope.host(GAZETTE)
    request = Suppression(scope, SuppressionEffect.REMOVE, SuppressionBasis.SIGNAL_OPTOUT, "system:ingest", R)
    return _raises(lambda: as_api(db, lambda c: apply_suppression(c, request)))


type Writer = Callable[[Database, Any, pytest.MonkeyPatch, dict[str, Any]], int]
WRITERS: dict[str, Writer] = {
    "registry load (tightened)": lambda db, conn, mp, w: _raises(lambda: as_api(db, lambda c: loader.load_registry(
        c, variant(2, gazette_example={"rights_class": "metadata_only"}), actor="test"))),
    "outlet flag": lambda db, conn, mp, w: es_admin(
        db, mp, "outlet", "flag", GAZETTE, "blurb_off", "on", "--reason", R),
    "policy set: the blurb switch-off": lambda db, conn, mp, w: _raises(  # switched on before the snapshot
        lambda: _policy(db, "display_publisher_description", False, ruling="Q-22")),
    "policy set: a lower cap": lambda db, conn, mp, w: es_admin(
        db, mp, "policy", "set", "blurb_cap_chars", "120", "--reason", R),
    "policy set: a lower verbatim_guard_k": lambda db, conn, mp, w: _raises(
        lambda: _policy(db, "verbatim_guard_k", 8, ruling="test-k")),
    "ai-output purge": lambda db, conn, mp, w: es_admin(
        db, mp, "ai-output", "purge", f"doc_{w['docs']['a']}", "--reason", R),
    "suppression apply": lambda db, conn, mp, w: es_admin(
        db, mp, "suppression", "apply", "--host", GAZETTE, "--effect", "remove", "--basis", "policy", "--reason", R),
    "an automatic suppression": lambda db, conn, mp, w: _automatic(db, w),
    "key revoke": lambda db, conn, mp, w: es_admin(db, mp, "key", "revoke", w["keys"][0].display_prefix),
    "a key in the URL (§8.4)": lambda db, conn, mp, w: _leak(db, w, "https"),
    "a key over plain HTTP (§8.4)": lambda db, conn, mp, w: _leak(db, w, "http"),
    "self-deletion": lambda db, conn, mp, w: _raises(lambda: as_api(
        db, lambda c: delete_account(c, w["account"], identity_key=IDENTITY_KEY))),
    "account terminate": lambda db, conn, mp, w: _raises(lambda: as_api(db, lambda c: accounts.account_terminate(
        c, f"acc_{w['account']}", reason=R, identity_key=IDENTITY_KEY))),
}  # fmt: skip


@pytest.mark.parametrize("writer", WRITERS)
def test_with_the_store_failing_the_change_fails_and_nothing_changes(
    db: Database, conn: Conn, world: dict[str, Any], writer: str
) -> None:
    monkeypatch, store = world["mp"], world["store"]
    if writer == "policy set: the blurb switch-off":  # switching it on writes no record
        _policy(db, "display_publisher_description", True, ruling="test-on")
    before = _snapshot(conn)
    assert WRITERS[writer](db, conn, monkeypatch, world) == 1  # failed: exit 1, a refusal, or SafetyRecordError
    assert _snapshot(conn) == before
    assert scalar(conn, "SELECT count(*) FROM ops_journal") == 0
    assert scalar(conn, "SELECT count(*) FROM api_keys WHERE status = 'revoked'") == 0
    assert uploaded(store) == []


# ---- --mirror-later and the suspension ------------------------------------------------------------------------------

MIRROR_LATER: dict[str, tuple[tuple[str, ...], str]] = {
    "key revoke": (("key", "revoke", "{prefix}", "--mirror-later"), "revoke_key"),
    "suppression apply": (("suppression", "apply", "--document", "{doc}", "--effect", "ai_off", "--basis", "policy",
                           "--reason", R, "--mirror-later"), "suppress"),
    "ai-output purge": (("ai-output", "purge", "{doc}", "--reason", R, "--mirror-later"), "purge_output"),
    "outlet flag": (("outlet", "flag", GAZETTE, "summary_disabled", "on", "--reason", R, "--mirror-later"),
                    "restrict_outlet"),
    "policy set": (("policy", "set", "blurb_cap_chars", "120", "--reason", R, "--mirror-later"), "restrict_policy"),
}  # fmt: skip


def _alerts(db: Database, tmp_path: Path) -> set[str]:
    check: OpsCheck = checker(db, tmp_path)

    async def body() -> set[str]:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as c:
            return {b.check for b in await check.safety_records(c)}

    return asyncio.run(body())


def _mirror(db: Database) -> int:
    async def body() -> int:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as c:
            return await mirror_pending(c)

    return asyncio.run(body())


@pytest.mark.parametrize("command", MIRROR_LATER)
def test_mirror_later_commits_alerts_and_the_worker_uploads_it_later(
    db: Database, world: dict[str, Any], command: str, tmp_path: Path
) -> None:
    monkeypatch, store = world["mp"], world["store"]
    argv, op = MIRROR_LATER[command]
    subs = {"prefix": world["keys"][0].display_prefix, "doc": f"doc_{world['docs']['a']}"}
    assert es_admin(db, monkeypatch, *(a.format(**subs) for a in argv)) == 0  # committed with the bucket unreachable
    rows = journal(db)
    assert {(r[0], r[3], r[4]) for r in rows} == {(op, False, True)}  # waiting, with its image
    assert _alerts(db, tmp_path) == {"safety-record-unsaved"}
    assert _mirror(db) == 0 and _alerts(db, tmp_path) == {"safety-record-unsaved"}  # still unreachable: it stays
    store.failing = False
    assert _mirror(db) == len(rows)
    assert {(r[0], r[3], r[4]) for r in journal(db)} == {(op, True, False)}  # uploaded, image cleared
    assert {u["op"] for u in uploaded(store)} == {op}
    assert _alerts(db, tmp_path) == set()


def test_a_suspension_commits_without_its_record_and_alerts_only_after_5_minutes(
    db: Database, conn: Conn, world: dict[str, Any], tmp_path: Path
) -> None:
    """Q-93: the way to stop an account's keys while the bucket is unreachable (§8.12). D-M4c.3b-4: a ``ban`` row
    waiting under 5 minutes raises no ops-check alert."""
    monkeypatch, store = world["mp"], world["store"]
    assert es_admin(db, monkeypatch, "account", "suspend", f"acc_{world['account']}", "--reason", R) == 0
    assert scalar(conn, "SELECT status::text FROM accounts WHERE account_id = %s", [world["account"]]) == "suspended"
    assert [(r[0], r[3], r[4]) for r in journal(db)] == [("ban", False, True)]
    audit = scalar(conn, "SELECT new_value FROM audit_log WHERE action = 'account.suspend'")
    assert audit["safety_record"] is False
    assert _alerts(db, tmp_path) == set()  # inside the 5 minutes the worker has
    conn.execute("UPDATE ops_journal SET at = now() - interval '5 minutes 1 second'")
    assert _alerts(db, tmp_path) == {"safety-record-unsaved"}
    store.failing = False
    assert _mirror(db) == 1 and _alerts(db, tmp_path) == set()
    [record] = uploaded(store)
    assert (record["op"], record["table_name"], record["image"]["reason"]) == ("ban", "accounts", R)


def _alert_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("ALERT safety-record-unsaved")]


def test_a_failed_upload_alerts_at_once_except_a_suspension_s(
    db: Database, world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """Part 08 §8.4: a change whose record cannot be uploaded "rolls back and alerts"; ``--mirror-later`` alerts too.
    A suspension writes no ``ALERT`` line: the ops check alerts after its 5 minutes (ADR-075 decision 9)."""
    monkeypatch = world["mp"]
    with caplog.at_level(logging.WARNING):
        assert es_admin(db, monkeypatch, "key", "revoke", world["keys"][0].display_prefix) == 1
        [rolled_back] = _alert_lines(caplog)
        assert "revoke_key upload failed" in rolled_back and "rolls back" in rolled_back
        caplog.clear()
        assert es_admin(db, monkeypatch, "account", "suspend", f"acc_{world['account']}", "--reason", R) == 0
        assert _alert_lines(caplog) == []
        assert es_admin(db, monkeypatch, "key", "revoke", world["keys"][1].display_prefix, "--mirror-later") == 0
        [later] = _alert_lines(caplog)
        assert "--mirror-later" in later
    assert all(world["keys"][0].key not in r.getMessage() for r in caplog.records)


def test_a_suspension_with_the_store_working_uploads_at_once(db: Database, conn: Conn, world: dict[str, Any]) -> None:
    monkeypatch, store = world["mp"], world["store"]
    store.failing = False
    assert es_admin(db, monkeypatch, "account", "suspend", f"acc_{world['account']}", "--reason", R) == 0
    assert [(r[0], r[3], r[4]) for r in journal(db)] == [("ban", True, False)]
    assert scalar(conn, "SELECT new_value->'safety_record' FROM audit_log WHERE action = 'account.suspend'") is True


# ---- loosening writes none ------------------------------------------------------------------------------------------


def test_loosening_writes_no_record(db: Database, world: dict[str, Any]) -> None:
    """A lift, a cleared flag, the blurb switched on, a higher cap or ``verbatim_guard_k`` and a lower ``window_days``
    (a capacity change), and an unsuspension, all succeed with the store failing and write nothing to it."""
    monkeypatch, store = world["mp"], world["store"]
    store.failing = False  # the restrictions that set the stage are recorded
    lifted = Suppression(Scope.host(GAZETTE), SuppressionEffect.AI_OFF, SuppressionBasis.POLICY, "es-admin", R)
    sid = as_api(db, lambda c: apply_suppression(c, lifted)).suppression_id
    assert es_admin(db, monkeypatch, "outlet", "flag", GAZETTE, "blurb_off", "on", "--reason", R) == 0
    assert es_admin(db, monkeypatch, "policy", "set", "blurb_cap_chars", "100", "--reason", R) == 0
    assert es_admin(db, monkeypatch, "account", "suspend", f"acc_{world['account']}", "--reason", R) == 0
    recorded = journal(db)
    assert [r[0] for r in recorded] == ["suppress", "restrict_outlet", "restrict_policy", "ban"]
    store.failing = True
    assert es_admin(db, monkeypatch, "suppression", "lift", str(sid), "--reason", R) == 0
    assert es_admin(db, monkeypatch, "outlet", "flag", GAZETTE, "blurb_off", "off", "--reason", R) == 0
    _policy(db, "display_publisher_description", True, ruling="test-on")
    assert es_admin(db, monkeypatch, "policy", "set", "blurb_cap_chars", "300", "--reason", R) == 0
    _policy(db, "verbatim_guard_k", 12, ruling="test-k")
    assert es_admin(db, monkeypatch, "window", "set", "60", "--reason", R) == 0
    assert es_admin(db, monkeypatch, "account", "unsuspend", f"acc_{world['account']}", "--reason", R) == 0
    assert journal(db) == recorded


# ---- what an uploaded record holds ----------------------------------------------------------------------------------


def test_each_op_uploads_its_object_and_its_row_keeps_no_image(db: Database, conn: Conn, world: dict[str, Any]) -> None:
    monkeypatch, store = world["mp"], world["store"]
    store.failing = False
    docs, prefix = world["docs"], world["keys"][1].display_prefix
    as_api(db, lambda c: loader.load_registry(c, variant(2, tribune_test={"rights_class": "metadata_only"}),
                                              actor="test"))  # fmt: skip
    for argv in (("ai-output", "purge", f"doc_{docs['a']}", "--reason", R),
                 ("suppression", "apply", "--document", f"doc_{docs['b']}", "--effect", "remove", "--basis", "policy",
                  "--reason", R),
                 ("outlet", "flag", GAZETTE, "crawl_blocked", "on", "--reason", R),
                 ("policy", "set", "blurb_cap_chars", "100", "--reason", R),
                 ("key", "revoke", prefix)):  # fmt: skip
        assert es_admin(db, monkeypatch, *argv) == 0, argv
    as_api(db, lambda c: accounts.account_terminate(c, f"acc_{world['account']}", reason=R, identity_key=IDENTITY_KEY))
    rows = journal(db)
    assert {r[0] for r in rows} == {"purge_output", "suppress", "restrict_outlet", "restrict_policy", "revoke_key",
                                    "delete_account", "ban"}  # fmt: skip
    assert all(r[3] and not r[4] for r in rows)  # every row uploaded, none holds its image
    assert scalar(conn, "SELECT count(*) FROM ops_journal WHERE row_image IS NOT NULL OR mirrored_at IS NULL") == 0
    names = asyncio.run(store.list("safety/"))
    assert len(names) == len(rows)
    for name, seq in zip(names, [r[0] for r in conn.execute("SELECT seq FROM ops_journal ORDER BY seq")], strict=True):
        body = asyncio.run(store.get(name))
        assert re.fullmatch(r"safety/\d{12}-[0-9a-f]{8}\.json", name)
        assert name == f"safety/{seq:012d}-{hashlib.sha256(body).hexdigest()[:8]}.json"
        assert set(json.loads(body)) == {"op", "table_name", "pk", "image", "at"}
    by_op = {u["op"]: u for u in reversed(uploaded(store))}  # each op's first record
    assert by_op["restrict_outlet"]["image"]["columns"] in ({"rights_class": "metadata_only"}, {"crawl_blocked": True})
    assert by_op["restrict_policy"]["image"] == {"key": "blurb_cap_chars", "old": 300, "new": 100}
    assert by_op["suppress"]["image"]["basis"] == "policy" and by_op["suppress"]["table_name"] == "suppressions"
    assert by_op["revoke_key"]["image"]["reason"] == "operator"
    assert by_op["delete_account"]["pk"] == f"acc_{world['account']}"
    with pytest.raises(Exception, match="other content"):  # no overwrite: a name is written once
        asyncio.run(store.put(names[0], b"{}"))


def test_the_worker_s_resident_loop_uploads_a_waiting_record(db: Database, world: dict[str, Any]) -> None:
    """``python -m es.worker`` passes ``mirror`` (Part 03 §3.11.1: "the worker retries the upload"): over the worker's
    own pool, beside the job loops, it uploads what a suspension left waiting once the bucket answers again."""
    from es.worker.__main__ import mirror
    from es.worker.worker import Worker
    from tests.fakes.queue_kinds import FAST, registry

    assert es_admin(db, world["mp"], "account", "suspend", f"acc_{world['account']}", "--reason", R) == 0
    world["store"].failing = False

    async def serve() -> None:
        worker = Worker(db.dsn_as("es_worker"), registry(), FAST, mirror=mirror)
        task = asyncio.create_task(worker.run())
        try:
            for _ in range(200):
                if journal(db)[0][3]:
                    break
                await asyncio.sleep(0.05)
        finally:
            worker.stop()
            await asyncio.wait_for(task, 10)

    asyncio.run(serve())
    assert [(r[0], r[3], r[4]) for r in journal(db)] == [("ban", True, False)]
    assert [u["op"] for u in uploaded(world["store"])] == ["ban"]


def test_the_restore_gate_s_policy_write_saves_no_record(db: Database, world: dict[str, Any]) -> None:
    """§3.11.1 "The gate's applications write no safety record", ``restrict_policy`` included: with the store failing,
    the gate's lower cap commits and writes nothing."""
    _policy(db, "blurb_cap_chars", 90, restore=True)
    assert journal(db) == [] and uploaded(world["store"]) == []


def test_a_refused_purge_with_ai_off_leaves_no_object(db: Database, world: dict[str, Any]) -> None:
    """The suppression's citation check runs before the purge's upload: a refused command uploads nothing, so no
    object outlives the rolled-back change for the next start to apply (§3.11.2 step 4)."""
    store = world["store"]
    store.failing = False
    refused = es_admin(db, world["mp"], "ai-output", "purge", f"doc_{world['docs']['a']}", "--ai-off",
                       "--request", str(uuid.uuid4()), "--reason", R)  # fmt: skip
    assert refused == 1
    assert journal(db) == [] and uploaded(store) == []


def test_a_ban_record_s_image_is_the_row(db: Database, conn: Conn, world: dict[str, Any]) -> None:
    """§3.11.1: a ``banned_identities`` record's image is the row, ``banned_at`` included."""
    store = world["store"]
    store.failing = False
    as_api(db, lambda c: accounts.account_terminate(c, f"acc_{world['account']}", reason=R, identity_key=IDENTITY_KEY))
    bans = [u for u in uploaded(store) if u["op"] == "ban"]
    assert [b["table_name"] for b in bans] == ["banned_identities", "banned_identities"]  # the cooldown, then abuse
    row = scalar(conn, "SELECT to_jsonb(b) FROM banned_identities b")
    assert bans[-1]["image"] == row and set(row) == {"banned_at", "expires_at", "github_id_hash", "reason"}


class _FailsOnce(DirectoryStore):
    """A bucket that times out on its first upload only."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.calls = 0

    async def put(self, name: str, body: bytes) -> None:
        self.calls += 1
        if self.calls == 1:
            raise SafetyStoreError("timeout")
        await super().put(name, body)


def test_a_failed_upload_ends_the_worker_s_pass(db: Database, world: dict[str, Any], tmp_path: Path) -> None:
    """With the bucket down, one pass waits on one upload, not on every waiting row, while it holds their locks."""
    monkeypatch = world["mp"]
    for key in world["keys"]:
        assert es_admin(db, monkeypatch, "key", "revoke", key.display_prefix, "--mirror-later") == 0
    once = _FailsOnce(tmp_path / "once")
    install_store(once)
    assert _mirror(db) == 0 and once.calls == 1
    assert _mirror(db) == 2
    assert [(r[0], r[3]) for r in journal(db)] == [("revoke_key", True), ("revoke_key", True)]
