"""The restore gate: steps 2 to 5 of Part 03 §3.11.2, and step 7's open (REQ-C1-18, REQ-A3-27, REQ-B2-32; M4c.5b,
ADR-079). ``es.ops.migrate_and_gate`` runs it on every start, after the migrations and before the seed.

- **Step 2.** List ``safety/`` and ``userstate/manifests/`` through the store port (``es.shell.safety``); a store that
  cannot be listed raises ``StoreUnreadable`` before anything is written (a running api keeps serving). An object
  that cannot be read in step 4 raises it too, after the ``seq``s before it (each commits on its own; the next start
  goes on from there), and a restored database's gate stays closed. The database is
  *restored* when ``instance_state.restored`` is set; when it is not and the newest manifest's number is above
  ``userstate_copy`` (absent: 0), the data is older than its newest copy with no restore recorded: the gate closes
  and names RB-4. **Guard:** no ``policy_config`` row with a manifest present is the cold path not followed.
- **Step 3** (restored): the gate closes and every ``console_sessions`` row goes.
- **Step 4** (every start): in ``seq`` order, each ``seq`` that ``ops_journal`` lacks gets a row from its first object
  by name (``OVERRIDING SYSTEM VALUE``, ``ON CONFLICT DO NOTHING``, no image, ``mirrored_at`` set) and, when that
  insert took, every object of that ``seq`` is applied, all in one transaction; then the identity is raised to the
  largest ``seq``, never lowered. An object whose ``at`` is older than ``READ_DAYS`` is passed over (``retention``
  deletes a row 13 days after its upload). A record that is not what a writer saves (its name's hash, its ``op`` and
  table, a lift, a loosening value, a column the schema lacks or refuses) fails the gate, which stays closed.
- **Step 5** (restored): the clock raised to ``greatest(database, manifest) + CLOCK_MARGIN``; the rows whose parent is
  gone deleted (and a monitor's query vector cleared when its space is gone); every foreign key checked; every active
  suppression applied again, every outlet's documents re-resolved from its stored row (which deletes their
  summaries, so a purge between the snapshot and a newer copy stays done), what they remove purged; the retention cut
  of §3.6; today's ``quota_counters`` rebuilt (§3.9.1); ``restored`` cleared.

**The applications write no safety record** (``NO_RECORD``) and no ``ops_journal`` row beyond step 4's. The images
are ADR-078 decision 2's. The gate uses the writers' own steps: ``apply_effect`` and ``scope_documents`` (§3.6.3 steps
2 to 4), ``reresolve_outlet`` (§3.5.2), ``set_policy(restore=True)`` (§2.3's write function, no ruling check),
``delete_account_rows`` (§8.11 steps 1 to 3), ``end_account_sessions`` and ``account_suspended`` (a suspension),
``purge_removed_batch``, ``purge_expired`` and ``rebuild_today``; a revocation is §3.11.1's own update (the key revoked
if it exists and is live) and a ban §8.1's upsert with the recorded row.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es.db.rights_lock import take_rights_lock
from es.db.suppressions import ACTIVE, NO_POINTER_BASES, apply_effect, erase_pointers, scope_documents
from es.db.versions import ensure_version
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ids import IdPrefix, parse_id
from es.ingest.rights import RIGHTS_COMPONENT, RIGHTS_VERSION
from es.monitors.lifecycle import account_suspended
from es.ops.policy import restricts, set_policy
from es.registry.loader import outlet_rights_from_row, reresolve_outlet
from es.shell.deletion import delete_account_rows
from es.shell.metering import rebuild_today
from es.shell.revoke import REVOKED_REASONS
from es.shell.safety import PREFIX, SafetyStore, Upload
from es.shell.sessions import end_account_sessions
from es.worker.removal import purge_removed_batch
from es.worker.retention import BATCH, purge_expired

__all__ = [
    "CLOCK_MARGIN", "MANIFESTS", "NO_RECORD", "READ_DAYS", "GateError", "StoreUnreadable", "manifest_number",
    "open_gate", "run_gate",
]  # fmt: skip

log = logging.getLogger("es.ops.gate")

type AsyncConn = psycopg.AsyncConnection[Any]

MANIFESTS: Final = "userstate/manifests/"
READ_DAYS: Final = 12  # §3.11.1 "Kept": the gate reads no object older than 12 days
CLOCK_MARGIN: Final = 1_000_000  # §3.11.2 step 5 (margin assumed; Appendix G)
ACTOR: Final = "system:restore"
_MANIFEST = re.compile(r"userstate/manifests/(\d{12})\.json")
_OBJECT = re.compile(r"safety/(\d{12})-([0-9a-f]{8})\.json")
_TABLES: Final = {"suppress": ("suppressions",), "purge_output": ("summaries",), "revoke_key": ("api_keys",),
                  "delete_account": ("accounts",), "ban": ("banned_identities", "accounts"),
                  "restrict_outlet": ("outlets",), "restrict_policy": ("policy_config",)}  # fmt: skip
# restrict_outlet's columns and the one value each may take (es.registry.loader._tightened_columns).
_TIGHTENED: Final = {"crawl_blocked": True, "blurb_off": True, "summary_disabled": True,
                     "rights_class": "metadata_only", "in_scope": False}  # fmt: skip


class GateError(RuntimeError):
    """The gate failed; ``serving_gate`` is left closed and ``migrate`` exits non-zero."""


class StoreUnreadable(RuntimeError):
    """The bucket cannot be read: without it a restored database cannot be told from a current one (§3.11.2)."""


class _NoRecord:
    """The gate's recorder: its applications save no safety record (§3.11.1)."""

    async def save(
        self, conn: AsyncConn, *, op: str, table_name: str, pk: str, image: Mapping[str, Any],
        upload: Upload = Upload.NOW,
    ) -> bool:  # fmt: skip
        return False


NO_RECORD: Final = _NoRecord()


def manifest_number(name: str) -> int | None:
    found = _MANIFEST.fullmatch(name)
    return int(found.group(1)) if found else None


async def _listed(store: SafetyStore, prefix: str) -> list[str]:
    try:
        return await store.list(prefix)
    except Exception as exc:
        raise StoreUnreadable(f"list {prefix}: {type(exc).__name__}") from None


async def _read(store: SafetyStore, name: str) -> bytes:
    try:
        return await store.get(name)
    except Exception as exc:
        raise StoreUnreadable(f"get {name}: {type(exc).__name__}") from None


async def _value(conn: AsyncConn, key: str) -> Any:
    row = await (await conn.execute("SELECT value FROM instance_state WHERE key = %s", [key])).fetchone()
    return None if row is None else row[0]


_GATE = """INSERT INTO instance_state (key, value, updated_at)
VALUES ('serving_gate', jsonb_build_object('state', %s::text, 'reason', %s::text, 'at', now()), now())
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at"""


async def _close(conn: AsyncConn, reason: str) -> None:
    await conn.execute(_GATE, ["closed", reason])


async def open_gate(conn: AsyncConn) -> None:
    """Step 7: ``serving_gate`` open."""
    await conn.execute(_GATE, ["open", "migrate"])


async def run_gate(conn: AsyncConn, store: SafetyStore) -> str:
    """Steps 2 to 5 on ``conn`` (autocommit, the superuser owner); returns a summary. ``GateError``: the gate is closed
    and stays so; ``StoreUnreadable``: nothing was written."""
    objects = await _listed(store, PREFIX)
    newest = max((n for n in map(manifest_number, await _listed(store, MANIFESTS)) if n is not None), default=0)
    restored, copy = await _value(conn, "restored"), int(await _value(conn, "userstate_copy") or 0)
    try:
        if newest and not await _scalar(conn, "SELECT EXISTS (SELECT 1 FROM policy_config)"):
            raise GateError("an empty database with a user-state copy: follow the cold path (migrate --migrate-only, "
                            "es-restore, migrate; Part 03 §3.11.3)")  # fmt: skip
        if restored is None and newest > copy:  # step 2
            raise GateError(f"the data is older than user-state copy {newest} (this database's is {copy}) and no "
                            "restore was recorded: RB-4")  # fmt: skip
        if restored is not None:  # step 3
            await _close(conn, "restore")
            await conn.execute("DELETE FROM console_sessions")
        applied = await _apply_records(conn, store, objects)  # step 4
        summary = f"{applied} safety record(s) applied"
        if restored is not None:  # step 5
            summary += "; " + await _after_restore(conn, store, restored, newest)
    except GateError as exc:
        await _close(conn, str(exc)[:200])
        raise
    return summary


async def _scalar(conn: AsyncConn, statement: str, params: Sequence[Any] = ()) -> Any:
    row = await (await conn.execute(statement, params)).fetchone()
    return None if row is None else row[0]


# ---- step 4 -----------------------------------------------------------------------------------------------------

_INSERT_SEQ = """INSERT INTO ops_journal (at, mirrored_at, seq, op, table_name, pk, row_image)
OVERRIDING SYSTEM VALUE VALUES (%(at)s, now(), %(seq)s, %(op)s, %(table_name)s, %(pk)s, NULL)
ON CONFLICT (seq) DO NOTHING"""
_RAISE_IDENTITY = """SELECT setval(pg_get_serial_sequence('ops_journal', 'seq'), %(seq)s)
WHERE %(seq)s > (SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM ops_journal_seq_seq)"""


def _record(name: str, body: bytes) -> dict[str, Any]:
    """An object's record, refused unless it is what ``record_body`` writes under this name."""
    found = _OBJECT.fullmatch(name)
    if found is None or hashlib.sha256(body).hexdigest()[:8] != found.group(2):
        raise GateError(f"{name}: the name does not match its content")
    try:
        record = json.loads(body)
        ok = {"op", "table_name", "pk", "image", "at"} <= record.keys() and isinstance(record["image"], dict)
        ok = ok and datetime.fromisoformat(record["at"]).tzinfo is not None  # every writer's time has its zone
    except ValueError, AttributeError, TypeError:
        ok = False
    if not ok or record["table_name"] not in _TABLES.get(record["op"], ()):
        raise GateError(f"{name}: not a safety record")
    return dict(record)


async def _apply_records(conn: AsyncConn, store: SafetyStore, names: Sequence[str]) -> int:
    by_seq: dict[int, list[str]] = {}
    for name in sorted(names):
        found = _OBJECT.fullmatch(name)
        if found is None:
            raise GateError(f"{name}: not a safety record's name")
        by_seq.setdefault(int(found.group(1)), []).append(name)
    if not by_seq:
        return 0
    present = await (await conn.execute("SELECT seq FROM ops_journal WHERE seq = ANY (%s)", [list(by_seq)])).fetchall()
    known = {int(r[0]) for r in present}
    oldest = await _scalar(conn, "SELECT now() - make_interval(days => %s)", [READ_DAYS])
    applied = 0
    for seq in sorted(set(by_seq) - known):
        records = [(n, _record(n, await _read(store, n))) for n in by_seq[seq]]
        first = records[0][1]
        if datetime.fromisoformat(first["at"]) < oldest:
            continue
        async with conn.transaction():
            row = {"at": first["at"], "seq": seq, "op": first["op"], "table_name": first["table_name"],
                   "pk": Jsonb(first["pk"])}  # fmt: skip
            took = await conn.execute(_INSERT_SEQ, row)
            if took.rowcount == 1:
                for name, record in records:
                    await _apply(conn, name, record)
                applied += len(records)
    await conn.execute(_RAISE_IDENTITY, {"seq": max(by_seq)})
    return applied


async def _apply(conn: AsyncConn, name: str, record: Mapping[str, Any]) -> None:
    """One record, as §3.11.1's table says; a schema refusal fails the gate."""
    try:
        async with conn.transaction():  # a savepoint, so the failure is reported with its object
            await _APPLY[record["op"]](conn, record)
    except GateError as exc:
        raise GateError(f"{name}: {exc}") from None
    except (psycopg.Error, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise GateError(f"{name}: the schema refuses it ({type(exc).__name__})") from None


async def _require_columns(conn: AsyncConn, table: str, image: Mapping[str, Any]) -> None:
    rows = await (
        await conn.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped",
            [table],
        )
    ).fetchall()
    missing = set(image) - {r[0] for r in rows}
    if missing:
        raise GateError(f"names a column {table} lacks ({', '.join(sorted(missing))})")


async def _suppress(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    image = record["image"]
    if image.get("is_lift"):
        raise GateError("a lift is never recorded")
    await _require_columns(conn, "suppressions", image)
    await take_rights_lock(conn, exclusive=True)
    inserted = await conn.execute(
        "INSERT INTO suppressions SELECT * FROM jsonb_populate_record(NULL::suppressions, %s) "
        "ON CONFLICT (suppression_id) DO NOTHING",
        [Jsonb(image)],
    )
    async with conn.cursor(row_factory=dict_row) as cur:
        row = await (await cur.execute("SELECT * FROM suppressions WHERE suppression_id = %s",
                                       [image["suppression_id"]])).fetchone()  # fmt: skip
    assert row is not None  # noqa: S101 -- inserted, or there already
    if inserted.rowcount == 1 and SuppressionBasis(row["basis"]) in NO_POINTER_BASES and row["scope_hash"]:
        await erase_pointers(conn, bytes(row["scope_hash"]), row["suppression_id"], actor=ACTOR)  # Q-73
    if await _scalar(conn, f"SELECT EXISTS (SELECT 1 FROM suppressions s WHERE s.suppression_id = %s AND {ACTIVE})",  # noqa: S608
                     [row["suppression_id"]]):  # fmt: skip
        await apply_effect(conn, SuppressionEffect(row["effect"]), await scope_documents(conn, row))


async def _purge_output(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    document = parse_id(record["image"]["document_id"], IdPrefix.DOCUMENT)
    await conn.execute(
        "DELETE FROM summaries WHERE document_id = %s AND (generated_at IS NULL OR generated_at <= %s::timestamptz)",
        [document, record["at"]],
    )


async def _revoke_key(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    image = record["image"]
    if image["reason"] not in REVOKED_REASONS:
        raise GateError(f"unknown revocation reason {image['reason']!r}")
    await conn.execute(
        "UPDATE api_keys SET status = 'revoked', revoked_at = %s, revoked_reason = %s "
        "WHERE key_id = %s AND status IN ('active', 'rotating')",
        [image["at"], image["reason"], parse_id(image["key_id"], IdPrefix.KEY)],
    )


async def _delete_account(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    account = parse_id(record["image"]["account_id"], IdPrefix.ACCOUNT)
    if await _scalar(conn, "SELECT EXISTS (SELECT 1 FROM accounts WHERE account_id = %s FOR UPDATE)", [account]):
        await delete_account_rows(conn, account, actor=ACTOR, safety=NO_RECORD)


# §8.1's upsert (es.shell.accounts) with the recorded row: a live row keeps the later expires_at and abuse wins; an
# expired row is replaced whole.
_BAN = """INSERT INTO banned_identities AS b SELECT * FROM jsonb_populate_record(NULL::banned_identities, %s)
ON CONFLICT (github_id_hash) DO UPDATE SET
  reason = CASE WHEN b.expires_at <= now() THEN excluded.reason
                WHEN 'abuse' IN (b.reason, excluded.reason) THEN 'abuse' ELSE b.reason END,
  banned_at = CASE WHEN b.expires_at <= now() OR (excluded.reason = 'abuse' AND b.reason <> 'abuse')
                   THEN excluded.banned_at ELSE b.banned_at END,
  expires_at = CASE WHEN b.expires_at <= now() THEN excluded.expires_at
                    ELSE greatest(b.expires_at, excluded.expires_at) END"""
_SUSPEND = """UPDATE accounts SET status = 'suspended', suspended_at = %s, suspended_reason = %s
WHERE account_id = %s AND status = 'active' RETURNING account_id"""


async def _ban(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    image = record["image"]
    if record["table_name"] == "banned_identities":
        await _require_columns(conn, "banned_identities", image)
        await conn.execute(_BAN, [Jsonb(image)])
        return
    account = parse_id(image["account_id"], IdPrefix.ACCOUNT)
    if await _scalar(conn, _SUSPEND, [record["at"], str(image["reason"]), account]) is not None:
        await end_account_sessions(conn, account)
        await account_suspended(conn, account)


_OUTLET = """SELECT o.*, v.loaded_at FROM outlets o JOIN outlet_registry_versions v USING (registry_version)
WHERE o.outlet_id = %s"""


async def _reresolve(conn: AsyncConn, outlet_id: UUID) -> None:
    async with conn.cursor(row_factory=dict_row) as cur:
        row = await (await cur.execute(_OUTLET, [outlet_id])).fetchone()
    if row is not None:
        rights_vid = await ensure_version(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)
        outlet = outlet_rights_from_row(row, row["registry_version"], row["loaded_at"])
        await reresolve_outlet(conn, outlet, outlet_id, rights_vid)


async def _restrict_outlet(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    columns = dict(record["image"]["columns"])
    if not columns or any(c not in _TIGHTENED or _TIGHTENED[c] != v for c, v in columns.items()):
        raise GateError(f"not a tightening of an outlet ({', '.join(sorted(columns))})")
    await _require_columns(conn, "outlets", columns)
    outlet_id = UUID(record["image"]["outlet_id"])
    await take_rights_lock(conn, exclusive=True)
    sets = sql.SQL(", ").join(
        sql.SQL("{} = {}").format(sql.Identifier(c), sql.Literal(v)) for c, v in sorted(columns.items())
    )
    await conn.execute(sql.SQL("UPDATE outlets SET {}, updated_at = now() WHERE outlet_id = %s").format(sets),
                       [outlet_id])  # fmt: skip
    await _reresolve(conn, outlet_id)


async def _restrict_policy(conn: AsyncConn, record: Mapping[str, Any]) -> None:
    key, value = record["image"]["key"], record["image"]["new"]
    row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s", [key])).fetchone()
    stored = None if row is None else row[0]
    if not restricts(key, None, value):
        raise GateError(f"{key} = {json.dumps(value)} restricts nothing")
    if row is not None and not restricts(key, stored, value):
        return  # the stored value already restricts as much
    await set_policy(conn, key, value, actor=ACTOR, reason=f"restore gate: {record['pk']}", restore=True)


_APPLY: Final = {"suppress": _suppress, "purge_output": _purge_output, "revoke_key": _revoke_key,
                 "delete_account": _delete_account, "ban": _ban, "restrict_outlet": _restrict_outlet,
                 "restrict_policy": _restrict_policy}  # fmt: skip


# ---- step 5 -----------------------------------------------------------------------------------------------------

_ORPHANS: Final = (
    "DELETE FROM console_sessions c WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = c.account_id)",
    "DELETE FROM idempotency_records i WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = i.account_id)",
    "DELETE FROM api_keys k WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = k.account_id)",
    "DELETE FROM monitors m WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = m.account_id)",
    "DELETE FROM monitor_matches x WHERE NOT EXISTS (SELECT 1 FROM monitors m WHERE m.monitor_id = x.monitor_id)",
    "DELETE FROM webhook_deliveries d WHERE NOT EXISTS (SELECT 1 FROM monitors m WHERE m.monitor_id = d.monitor_id)",
    "DELETE FROM quota_counters q WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = q.account_id)",
    "DELETE FROM search_sets s WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = s.account_id)",
    "DELETE FROM inflight_leases l WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.account_id = l.subject)",
    "UPDATE monitors m SET query_space_id = NULL, query_embedding = NULL WHERE query_space_id IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM embedding_spaces s WHERE s.space_id = m.query_space_id)",
)
_FOREIGN_KEYS = """
SELECT c.conname, c.conrelid::regclass::text, c.confrelid::regclass::text,
       array(SELECT attname FROM unnest(c.conkey) WITH ORDINALITY k(n, i)
             JOIN pg_attribute ON attrelid = c.conrelid AND attnum = k.n ORDER BY k.i),
       array(SELECT attname FROM unnest(c.confkey) WITH ORDINALITY k(n, i)
             JOIN pg_attribute ON attrelid = c.confrelid AND attnum = k.n ORDER BY k.i)
  FROM pg_constraint c WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace ORDER BY c.conname
"""


async def _check_foreign_keys(conn: AsyncConn) -> None:
    """Every foreign key holds (a load with triggers off checked none); a violation fails the gate."""
    for name, child, parent, columns, refs in await (await conn.execute(_FOREIGN_KEYS)).fetchall():
        query = sql.SQL(
            "SELECT EXISTS (SELECT 1 FROM {child} c WHERE {set} AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {on}))"
        ).format(
            child=sql.SQL(child), parent=sql.SQL(parent),
            set=sql.SQL(" AND ").join(sql.SQL("c.{} IS NOT NULL").format(sql.Identifier(c)) for c in columns),
            on=sql.SQL(" AND ").join(sql.SQL("p.{} = c.{}").format(sql.Identifier(r), sql.Identifier(c))
                                     for c, r in zip(columns, refs, strict=True)),
        )  # fmt: skip
        if await _scalar(conn, query.as_string(conn)):
            raise GateError(f"foreign key {name} ({child} → {parent}) does not hold after the load")


type _Batch = Callable[..., Awaitable[tuple[int, int]]]


async def _purge_all(conn: AsyncConn, batch_step: _Batch, *, rights: bool) -> int:
    """Batches of ``batch_step`` (a removal or retention batch), each its own transaction, until one comes up short."""
    deleted = 0
    while True:
        async with conn.transaction():
            if rights:
                await take_rights_lock(conn, exclusive=False)
            selected, n = await batch_step(conn, batch=BATCH)
        deleted += n
        if selected < BATCH:
            return deleted


_ACTIVE_ROWS = f"SELECT * FROM suppressions s WHERE {ACTIVE} ORDER BY s.effective_at, s.suppression_id"  # noqa: S608


async def _manifest_clock(store: SafetyStore, numbers: Sequence[int]) -> int:
    """The largest clock value among these manifests (step 2's newest, and the loaded copy's)."""
    clocks = []
    for number in sorted({n for n in numbers if n}):
        try:
            clocks.append(int(json.loads(await _read(store, f"{MANIFESTS}{number:012d}.json"))["clock"]))
        except ValueError, KeyError, TypeError:  # not a manifest (es-restore passed over it too)
            continue
    if not clocks:
        raise GateError(f"no readable manifest among {sorted(numbers)}: the clock cannot be raised")
    return max(clocks)


async def _after_restore(conn: AsyncConn, store: SafetyStore, restored: Mapping[str, Any], newest: int) -> str:
    copy = int(restored["copy"])
    clock = await _manifest_clock(store, [newest, copy])  # step 5: greatest(database, the newest manifest's)
    async with conn.transaction():
        await conn.execute("UPDATE ingest_clock SET seq = greatest(seq, %s) + %s", [clock, CLOCK_MARGIN])
        for statement in _ORPHANS:
            await conn.execute(statement)
        await _check_foreign_keys(conn)
    async with conn.transaction():
        await take_rights_lock(conn, exclusive=True)
        async with conn.cursor(row_factory=dict_row) as cur:
            active = await (await cur.execute(_ACTIVE_ROWS)).fetchall()
        for row in active:
            await apply_effect(conn, SuppressionEffect(row["effect"]), await scope_documents(conn, row))
    outlets = [r[0] for r in await (await conn.execute("SELECT outlet_id FROM outlets ORDER BY domain")).fetchall()]
    for outlet_id in outlets:
        async with conn.transaction():
            await take_rights_lock(conn, exclusive=True)
            await _reresolve(conn, outlet_id)
    purged = await _purge_all(conn, purge_removed_batch, rights=True)  # what the re-applications removed
    expired = await _purge_all(conn, purge_expired, rights=False)  # the retention cut of §3.6
    async with conn.transaction():
        counters = await rebuild_today(conn)
        await conn.execute("DELETE FROM instance_state WHERE key = 'restored'")
    return (f"restore of copy {copy}: {len(active)} suppression(s) and {len(outlets)} outlet(s) applied again, "
            f"{purged} removed and {expired} expired document(s) purged, {counters} counter(s) rebuilt")  # fmt: skip
