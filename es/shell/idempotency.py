"""Idempotency: admission step 10 and the store of Part 03 §3.9.5 (spec Part 01 §1.8, §1.4.1, §1.4.2; Part 08 §8.6;
Part 02 §2.8, §2.12; REQ-A3-16, REQ-B1-36, REQ-F2-09; I-8, I-9; ADR-045).

**Scope and fingerprint.** ``scope_hash`` is SHA-256 of the canonical JSON ``[endpoint_id, path parameters in template
order, key]`` (the account is its own column); ``fingerprint`` is SHA-256 of the canonical JSON ``[body, Accept,
Episteme-Api-Version]``, an empty body being ``{}`` and an absent header ``null``. Canonical JSON: sorted members, no
insignificant whitespace, UTF-8.

**Step 10** (``IdempotencyStore.step``) runs for an entry whose ``idempotent_post`` flag is set (EP-05, EP-06, EP-08,
EP-14) and a request that sends ``Idempotency-Key`` (1 to 255 visible ASCII characters). It runs §3.9.5's claim in
autocommit; when the claim returns no row it reads the record and decides by §1.8's table: another fingerprint is 422
``idempotency-key-reuse``; a claim under 2 minutes is 409 ``idempotency-in-flight`` with ``Retry-After: 1``; a
completed record is replayed, after its document ids are re-checked: one no longer listable deletes the record and the
request runs as a first use (§2.8). A replay raises ``Replayed``: the route answers the stored status, Content-Type,
Location and body (or SSE events) with ``Idempotent-Replayed: true``, runs nothing and charges no daily quota.

**Completion** (``Claim``) has the two styles §3.9.5 names behind one object: ``finish`` (the route calls it once the
response is known: a stored outcome, 2xx, 400, 404 or 422, completes in its own transaction, after a vendor call; any
other status releases the claim); ``complete_in(conn, …)``, the last statement of a creating or rotating
transaction, which raises ``ClaimLost`` (409) when it changes no row, so the caller's transaction rolls back; and
``stream()``, the recorder a streamed Ask feeds its SSE frames to, stored in order on ``done`` and released on an
``error`` event or a close before ``done``. Completion and release only touch the row that still carries the claim's
own ``created_at``. A stored body never holds a webhook secret: every non-null ``webhook_secret`` member is nulled
before it is stored, the claim's ``secret_version`` is kept, and a replay re-derives it through the store's
``rederive`` hook (M4a supplies it; without one such a replay fails closed).

``expire`` is ``expire_short``'s step (§3.6.1): records past ``expires_at`` are deleted.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

from es.api.problems import ProblemError, invalid_request
from es.shell.admission import AdmissionContext
from es.shell.auth import outcome as auth_outcome

__all__ = [
    "CLAIM_SQL",
    "COMPLETE_SQL",
    "IDEMPOTENCY",
    "KEY_HEADER",
    "REPLAYED_HEADER",
    "SECRET_MEMBER",
    "Claim",
    "ClaimLost",
    "IdempotencyStore",
    "Replayed",
    "SecretRederiver",
    "StoredResponse",
    "StreamRecord",
    "canonical_json",
    "expire",
    "fingerprint",
    "scope_hash",
    "stored_outcome",
]

log = logging.getLogger("es.api")

IDEMPOTENCY = "idempotency"  # the ctx.extras key of the request's Claim
KEY_HEADER = "idempotency-key"
REPLAYED_HEADER = "Idempotent-Replayed"
SECRET_MEMBER = "webhook_secret"  # noqa: S105 -- a member name, not a secret
_KEY = re.compile(r"[\x21-\x7e]{1,255}")  # §1.4.1: 1 to 255 visible ASCII characters
_PARAM = re.compile(r"\{(\w+)\}")
_DOCUMENT_ID = re.compile(r"\bdoc_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b")
_ATTEMPTS = 3  # a record purged or deleted between the claim and its read is claimed again, a bounded number of times

type AsyncConn = psycopg.AsyncConnection[Any]
type Connect = Callable[[], AbstractAsyncContextManager[AsyncConn]]
type SecretRederiver = Callable[[dict[str, Any], int], Awaitable[str]]  # (stored body, version) -> the secret

# §3.9.5's two statements, verbatim but for the placeholders' spelling.
CLAIM_SQL = """INSERT INTO idempotency_records AS r (account_id, scope_hash, fingerprint, created_at, expires_at)
VALUES (%(account)s, %(scope)s, %(fingerprint)s, now(), now() + interval '2 minutes')
ON CONFLICT (account_id, scope_hash) DO UPDATE SET fingerprint = excluded.fingerprint,
  created_at = excluded.created_at, expires_at = excluded.expires_at, status_code = NULL, response = NULL
WHERE r.expires_at <= now()
RETURNING created_at"""
COMPLETE_SQL = """UPDATE idempotency_records SET status_code = %(status)s, response = %(response)s,
  expires_at = created_at + interval '24 hours'
WHERE account_id = %(account)s AND scope_hash = %(scope)s AND created_at = %(claimed)s AND status_code IS NULL"""
_READ_SQL = """SELECT fingerprint, created_at, status_code, response FROM idempotency_records
WHERE account_id = %(account)s AND scope_hash = %(scope)s"""
_RELEASE_SQL = """DELETE FROM idempotency_records
WHERE account_id = %(account)s AND scope_hash = %(scope)s AND created_at = %(claimed)s AND status_code IS NULL"""
_DROP_SQL = """DELETE FROM idempotency_records
WHERE account_id = %(account)s AND scope_hash = %(scope)s AND created_at = %(claimed)s"""
_LISTABLE_SQL = "SELECT count(*) FROM listable_documents WHERE document_id = ANY(%(ids)s)"
_EXPIRE_SQL = "DELETE FROM idempotency_records WHERE expires_at <= %s"


def canonical_json(value: Any) -> bytes:
    """§1.8's canonical JSON: sorted members, no insignificant whitespace, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def scope_hash(endpoint_id: int, path_template: str, path_params: dict[str, str], key: str) -> bytes:
    params = [path_params[name] for name in _PARAM.findall(path_template)]
    return hashlib.sha256(canonical_json([endpoint_id, params, key])).digest()


def fingerprint(body: bytes, accept: str | None, api_version: str | None) -> bytes:
    """The request's fingerprint; ``body`` has passed step 8, so it is empty or JSON."""
    parsed = json.loads(body) if body.strip() else {}
    return hashlib.sha256(canonical_json([parsed, accept, api_version])).digest()


def stored_outcome(status: int) -> bool:
    """§1.8: 2xx, 400, 404 and 422 are stored; every other status releases the claim."""
    return 200 <= status < 300 or status in (400, 404, 422)


def _strip_secrets(node: Any) -> tuple[Any, bool]:
    """``node`` with every non-null ``webhook_secret`` member nulled, and whether one was."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        found = False
        for name, value in node.items():
            if name == SECRET_MEMBER and value is not None:
                out[name], found = None, True
                continue
            out[name], inner = _strip_secrets(value)
            found = found or inner
        return out, found
    if isinstance(node, list):
        pairs = [_strip_secrets(v) for v in node]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    return node, False


def _fill_secrets(node: Any, secret: str) -> Any:
    if isinstance(node, dict):
        return {k: secret if k == SECRET_MEMBER and v is None else _fill_secrets(v, secret) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill_secrets(v, secret) for v in node]
    return node


@dataclass(frozen=True)
class StoredResponse:
    """§1.8's stored response: status, Content-Type, Location, and the body or the SSE events in order; plus the
    document ids it cites (re-checked before a replay) and, for a response that carried a webhook secret, the
    secret's version (the secret itself is never stored)."""

    status: int
    content_type: str | None
    location: str | None = None
    body: bytes | None = None
    events: tuple[str, ...] | None = None
    secret_version: int | None = None
    had_secret: bool = False
    document_ids: tuple[UUID, ...] = ()

    @classmethod
    def build(
        cls, status: int, content_type: str | None, body: bytes | None = None, *, location: str | None = None,
        events: Iterable[str] | None = None, secret_version: int | None = None,
    ) -> StoredResponse:  # fmt: skip
        """A response as it may be stored: the secret nulled and the cited document ids collected."""
        had_secret = False
        if body and content_type and "json" in content_type:
            stripped, had_secret = _strip_secrets(json.loads(body))
            if had_secret:
                body = json.dumps(stripped, ensure_ascii=False, separators=(",", ":")).encode()
        frames = tuple(events) if events is not None else None
        text = (body or b"").decode() + "".join(frames or ())
        cited = _DOCUMENT_ID.findall(text) if 200 <= status < 300 else ()  # a problem serves no document
        ids = tuple(dict.fromkeys(UUID(m) for m in cited))
        if had_secret and secret_version is None:  # a replay could never re-derive it: refuse before storing
            raise ValueError("a response carrying a webhook secret is stored only with the secret's version")
        return cls(status, content_type, location, body, frames, secret_version, had_secret, ids)

    def encode(self) -> bytes:
        return canonical_json({
            "status": self.status, "content_type": self.content_type, "location": self.location,
            "body": None if self.body is None else self.body.decode(),
            "events": None if self.events is None else list(self.events),
            "secret_version": self.secret_version, "had_secret": self.had_secret,
            "document_ids": [str(i) for i in self.document_ids],
        })  # fmt: skip

    @classmethod
    def decode(cls, raw: bytes) -> StoredResponse:
        d = json.loads(raw)
        return cls(
            int(d["status"]), d["content_type"], d["location"],
            None if d["body"] is None else d["body"].encode(),
            None if d["events"] is None else tuple(d["events"]),
            d["secret_version"], bool(d["had_secret"]), tuple(UUID(i) for i in d["document_ids"]),
        )  # fmt: skip


class Replayed(Exception):
    """Step 10 found a completed record for the request: the route replays ``stored`` and runs nothing else."""

    def __init__(self, stored: StoredResponse) -> None:
        super().__init__("idempotent replay")
        self.stored = stored


class ClaimLost(ProblemError):
    """A completion inside a creating transaction changed no row: the claim was taken over after its 2 minutes. The
    caller's transaction rolls back (§3.9.5), and the request is answered 409 ``idempotency-in-flight``."""

    def __init__(self) -> None:
        super().__init__("idempotency-in-flight", "Another request with this key is in progress.", retry_after=1)


@dataclass
class Claim:
    """The request's claim on its record: complete it once (one of the styles), or release it."""

    store: IdempotencyStore
    account_id: UUID
    scope: bytes
    created_at: datetime
    secret_version: int | None = None  # set by a route that returns a webhook secret (M4a)
    done: bool = False
    render: Callable[[Any], tuple[int, bytes]] | None = None  # the route's own checks and serialisation (es.api.app)
    rendered: bytes | None = None  # the bytes a creating route stored, which the response then sends

    def _params(self, **more: Any) -> dict[str, Any]:
        return {"account": self.account_id, "scope": self.scope, "claimed": self.created_at, **more}

    def _stored(self, status: int, content_type: str | None, body: bytes | None, location: str | None,
                events: Iterable[str] | None = None) -> StoredResponse:  # fmt: skip
        return StoredResponse.build(status, content_type, body, location=location, events=events,
                                    secret_version=self.secret_version)  # fmt: skip

    async def complete(self, stored: StoredResponse) -> bool:
        """The vendor-call style: complete in its own transaction. False when the claim was taken over (discarded)."""
        self.done = True
        async with self.store.connect() as conn:
            cur = await conn.execute(COMPLETE_SQL, self._params(status=stored.status, response=stored.encode()))
        if cur.rowcount == 0:
            log.info("idempotency: a completion discarded (the claim was taken over)")
        return cur.rowcount == 1

    async def complete_in(self, conn: AsyncConn, payload: Any, *, location: str | None = None) -> None:
        """The creating style (EP-08, EP-14): the last statement of the caller's transaction on ``conn``. ``payload``
        is the handler's response model, rendered here through the route's own checks, so a ``contract-violation``
        (or a webhook secret without its version) raises inside the transaction and the resource rolls back; the
        response then sends exactly the bytes stored. Raises ``ClaimLost`` when the completion changes no row (the
        claim was taken over), with the same effect."""
        if self.render is None:
            raise RuntimeError("complete_in runs inside a route (es.api.app installs the renderer)")
        status, body = self.render(payload)
        stored = self._stored(status, "application/json", body, location)
        cur = await conn.execute(COMPLETE_SQL, self._params(status=stored.status, response=stored.encode()))
        if cur.rowcount != 1:
            raise ClaimLost
        self.done, self.rendered = True, body

    async def release(self) -> None:
        """Delete the claim (a released outcome): a retry runs anew."""
        self.done = True
        async with self.store.connect() as conn:
            await conn.execute(_RELEASE_SQL, self._params())

    async def finish(self, status: int, content_type: str | None, body: bytes | None, location: str | None) -> None:
        """The route's close of a JSON response: store a stored outcome, release any other. Never fails the response
        (an unwritten completion leaves the claim, which lapses after its 2 minutes)."""
        if self.done:
            return
        if stored_outcome(status):
            try:
                stored = self._stored(status, content_type, body, location)
            except ValueError:  # an unversioned webhook secret: never stored, so a retry runs anew
                log.error("ALERT idempotency-secret-unversioned")
                await _never_failing(self.release())
                return
            await _never_failing(self.complete(stored))
        else:
            await _never_failing(self.release())

    def stream(self) -> StreamRecord:
        """The recorder of a streamed Ask (M3.6): frames in order, stored on ``done``."""
        return StreamRecord(self)


@dataclass
class StreamRecord:
    claim: Claim
    frames: list[str] = field(default_factory=list)

    def add(self, frame: str) -> None:
        """One SSE frame as sent (``event: …\\ndata: …\\n\\n``)."""
        self.frames.append(frame)

    async def done(self, content_type: str = "text/event-stream") -> None:
        """The stream ended in ``done``: store the events (status 200) for a replay in order. Never fails the
        stream (as ``Claim.finish``)."""
        if not self.claim.done:
            await _never_failing(self.claim.complete(self.claim._stored(200, content_type, None, None, self.frames)))

    async def release(self) -> None:
        """The stream ended in ``error``, or the client closed it before ``done``: a retry runs anew (§1.8)."""
        if not self.claim.done:
            await _never_failing(self.claim.release())


async def _never_failing(write: Awaitable[Any]) -> None:
    """A record write after the response began: a failure is an alert; the claim lapses after its 2 minutes."""
    try:
        await write
    except Exception as exc:
        log.error("ALERT idempotency-write-failed", extra={"error_class": type(exc).__name__})


class IdempotencyStore:
    """Step 10 on ``connect`` (the API's pool: autocommit connections, as steps 9 and 11)."""

    def __init__(self, connect: Connect, rederive: SecretRederiver | None = None) -> None:
        self.connect = connect
        self.rederive = rederive

    async def step(self, ctx: AdmissionContext) -> None:
        entry = ctx.entry
        key = ctx.headers.get(KEY_HEADER)
        if entry is None or not entry.idempotent_post or key is None:
            return
        if _KEY.fullmatch(key) is None:
            raise invalid_request("Idempotency-Key must be 1 to 255 visible ASCII characters.")
        found = auth_outcome(ctx).key
        if found is None:
            raise RuntimeError("step 10 ran without an authenticated key")
        account = found.account_id
        scope = scope_hash(entry.endpoint_id, entry.path, ctx.path_params, key)
        mine = fingerprint(ctx.body, ctx.headers.get("accept"), ctx.headers.get("episteme-api-version"))
        params = {"account": account, "scope": scope, "fingerprint": mine}
        for _ in range(_ATTEMPTS):
            async with self.connect() as conn:
                if not conn.autocommit:  # §8.6: no transaction spans steps 9 to 11
                    raise RuntimeError("an idempotency claim needs an autocommit connection")
                row = await (await conn.execute(CLAIM_SQL, params)).fetchone()
                if row is not None:
                    ctx.extras[IDEMPOTENCY] = Claim(self, account, scope, row[0])
                    return
                record = await (await conn.execute(_READ_SQL, params)).fetchone()
                if record is None:  # purged since the claim looked: claim again
                    continue
                if bytes(record[0]) != mine:
                    raise ProblemError("idempotency-key-reuse", "This Idempotency-Key was used for another request.")
                if record[2] is None:
                    raise ProblemError(
                        "idempotency-in-flight", "Another request with this key is in progress.", retry_after=1
                    )
                stored = StoredResponse.decode(bytes(record[3]))
                if not await _all_listable(conn, stored.document_ids):  # §2.8: deleted; run as a first use
                    await conn.execute(_DROP_SQL, {**params, "claimed": record[1]})
                    continue
            raise Replayed(await self._rederived(stored))
        raise RuntimeError("an idempotency record changed under every attempt")

    async def _rederived(self, stored: StoredResponse) -> StoredResponse:
        if not stored.had_secret:
            return stored
        if self.rederive is None or stored.secret_version is None or stored.body is None:
            raise RuntimeError("a stored response that carried a webhook secret cannot be re-derived")
        body = json.loads(stored.body)
        secret = await self.rederive(body, stored.secret_version)
        filled = json.dumps(_fill_secrets(body, secret), ensure_ascii=False, separators=(",", ":")).encode()
        return replace(stored, body=filled)


async def _all_listable(conn: AsyncConn, ids: tuple[UUID, ...]) -> bool:
    if not ids:
        return True
    row = await (await conn.execute(_LISTABLE_SQL, {"ids": list(ids)})).fetchone()
    return row is not None and int(row[0]) == len(ids)


async def expire(conn: AsyncConn, now: datetime) -> int:
    """``expire_short``'s step: delete the records past ``expires_at`` at ``now``; returns how many."""
    cur = await conn.execute(_EXPIRE_SQL, [now])
    return cur.rowcount
