"""Webhook deliveries (spec Part 07 §7.5, §7.4's failure rows, §7.6 "At send", §7.8; Part 01 §1.12.5; Part 03 §3.8,
§3.8.1 ``deliveries``; REQ-C5-09, REQ-C5-10, REQ-C5-11, REQ-C5-12, REQ-B1-32, REQ-A3-19; I-1, I-2, I-8, I-9, I-12,
I-16; ADR-064).

**Outbox** (``outbox``): M4a.2's after-sweep call point. One fenced transaction turns each ``active`` webhook
monitor's matches past ``outbox_through`` into ``webhook_deliveries`` rows of at most 25 consecutive matches, and moves
``outbox_through`` (§7.5's statement; the monitors are locked in ``monitor_id`` order).

**Slots** (``DeliveryRunner``): a resident loop of the worker, not a job (§3.8), with four places. Each place claims
the oldest open row of a monitor with §7.5's statement (lease 60 s) and makes one attempt:

1. the payload, built now in one read-only snapshot from ``monitor_matches`` joined to ``listable_documents`` in
   ``match_seq`` order through the one projection (``load_cards``, §2.1): a removed document drops out, and an empty
   payload cancels the row and sends nothing. ``resume_after`` is EP-13's cursor at ``last_match_seq``; the notices
   are the cap notice and ``retrieval-degraded``; nothing in the body can hold ``q`` or ``name``;
2. the ``Episteme-Signature`` over the raw body, ``t`` the send time (``es.clock``), one ``v1`` per signing secret,
   the current one first;
3. one send through §7.6's guarded client, which runs the static rules and the one resolution again (a refusal is
   ``ssrf_refused``: nothing was sent) and returns §7.5's code;
4. the outcome, in one transaction guarded by ``state = 'delivering'`` and the claimed ``attempts``, so a late
   outcome after a reap or a cancel is discarded: the monitor row locked first (the order EP-11 takes), the delivery
   ``succeeded``, ``pending`` with the ladder's delay, or ``dropped`` after attempt 6; the monitor's failure state; on
   the threshold (72 h with ≥ 6 failures) or a 410, M4a.1's ``suspend_for_failure``.

**The reaper** returns expired leases to ``pending``, due now (``dropped`` when attempt 6's lease lapsed); a reaped
attempt counts in ``attempts`` and never in the monitor's failure state. The cadences are O1: the slots look for work
every 2 s when idle and at once when a place frees; the reaper runs every 15 s, the job reaper's cadence (ADR-064).

**Retries** (``decide``, ``retry_delay``): the ladder 0, 1 min, 10 min, 1 h, 4 h, 16 h before attempts 1 to 6, each
delay ±20%; on a 429 or 503 the delay is max(ladder, ``Retry-After``) as seconds or an HTTP date, at most 24 h, and an
unreadable value is ignored. Database predicates use the transaction clock (§11.3); the ladder's arithmetic and ``t``
use ``es.clock``.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

import psycopg

from es.api.envelope import Notices
from es.api.projection import load_cards, read_display_policy
from es.api.summaries import cached_summaries
from es.clock import SYSTEM_CLOCK, Clock
from es.ids import IdPrefix, format_id
from es.llm.summary_cache import InForce
from es.monitors import caps, lifecycle, metrics, rules
from es.monitors.cursor import MatchCursor
from es.monitors.guarded import GuardedClient, SendResult
from es.monitors.secrets import signing_secrets
from es.monitors.webhook import (
    MATCHES,
    MAX_MATCHES,
    MatchesBody,
    MonitorMatch,
    encode,
    request_headers,
    signature_header,
    unix_seconds,
)
from es.search.pipeline import snapshot
from es.worker.queue import error_code

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = [
    "ATTEMPTS",
    "LADDER",
    "LEASE",
    "SLOTS",
    "Claim",
    "Decision",
    "DeliveryRunner",
    "decide",
    "outbox",
    "parse_retry_after",
    "retry_delay",
]

log = logging.getLogger("es.monitors.deliveries")

type AsyncConn = psycopg.AsyncConnection[Any]
type ConnectionSource = Callable[[], AbstractAsyncContextManager[AsyncConn]]

ATTEMPTS: Final = 6
# §7.5 "Retries": the delay before attempts 1 to 6.
LADDER: Final = (timedelta(0), timedelta(minutes=1), timedelta(minutes=10), timedelta(hours=1), timedelta(hours=4),
                 timedelta(hours=16))  # fmt: skip
JITTER: Final = 0.2
RETRY_AFTER_CAP: Final = timedelta(hours=24)
RETRY_AFTER_STATUSES: Final = frozenset({429, 503})
GONE: Final = 410  # suspension at once (§7.5)
LEASE: Final = timedelta(seconds=60)
SLOTS: Final = 4  # §3.8.1: deliveries (4)
POLL: Final = timedelta(seconds=2)  # O1 (ADR-064): an idle place looks for work this often
REAP_EVERY: Final = timedelta(seconds=15)  # O1 (ADR-064): §3.8's job reaper cadence
_SECONDS = re.compile(r"[0-9]+")

# ---- the outbox (after each sweep) -----------------------------------------------------------------------------

# §7.5's statement. ORDER BY in ``ready`` takes the row locks in ``monitor_id`` order, the order the master-leak
# procedure takes too (``es.ops.admin``), so those two cannot deadlock. A transition that locks several monitors in
# plan order (an account suspension, M4b.4) can still meet this one; PostgreSQL then aborts one side, and an aborted
# outbox step fails its job, whose retry (or the next minute's sweep) catches up.
_OUTBOX = f"""
WITH ready AS (
  SELECT m.monitor_id, m.outbox_through FROM monitors m
  WHERE m.status = 'active' AND m.channel = 'webhook'
    AND EXISTS (SELECT FROM monitor_matches x WHERE x.monitor_id = m.monitor_id AND x.match_seq > m.outbox_through)
  ORDER BY m.monitor_id
  FOR UPDATE
), fresh AS (
  SELECT r.monitor_id, x.match_seq,
         (row_number() OVER (PARTITION BY r.monitor_id ORDER BY x.match_seq) - 1) / {MAX_MATCHES} AS part
  FROM ready r JOIN monitor_matches x ON x.monitor_id = r.monitor_id AND x.match_seq > r.outbox_through
), added AS (
  INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq, next_attempt_at)
  SELECT uuidv7(), monitor_id, min(match_seq), max(match_seq), now() FROM fresh GROUP BY monitor_id, part
  RETURNING monitor_id, last_match_seq
), moved AS (
  UPDATE monitors m SET outbox_through = a.through
  FROM (SELECT monitor_id, max(last_match_seq) AS through FROM added GROUP BY monitor_id) a
  WHERE m.monitor_id = a.monitor_id
  RETURNING m.monitor_id
)
SELECT (SELECT count(*) FROM added), (SELECT count(*) FROM moved)
"""  # noqa: S608 -- constants only


async def outbox(job: JobContext) -> None:
    """M4a.2's after-sweep step: new matches become delivery rows, in their own fenced transaction."""
    async with job.step() as step:
        row = await (await step.conn.execute(_OUTBOX)).fetchone()
    added, monitors = row if row is not None else (0, 0)
    if added:
        log.info("outbox: %d deliveries for %d monitors", added, monitors)


# ---- the retry ladder (pure) -----------------------------------------------------------------------------------


def parse_retry_after(value: str | None, now: datetime) -> timedelta | None:
    """``Retry-After`` as delay-seconds or an HTTP date (RFC 9110 §10.2.3), from ``now``; None when absent or
    unreadable. A date in the past is no wait."""
    if value is None:
        return None
    text = value.strip()
    if _SECONDS.fullmatch(text):
        return timedelta(seconds=min(int(text), int(RETRY_AFTER_CAP.total_seconds())))
    try:
        when = parsedate_to_datetime(text)
    except TypeError, ValueError, IndexError, OverflowError:
        return None
    if when.tzinfo is None:  # an HTTP date is GMT; parsedate_to_datetime leaves "-0000" naive
        when = when.replace(tzinfo=UTC)
    return max(when - now, timedelta(0))


def retry_delay(attempt: int, result: SendResult, *, now: datetime, rng: random.Random) -> timedelta:
    """The delay before attempt ``attempt + 1`` after failed attempt ``attempt`` (1 to 5): the ladder ±20%, raised to
    a readable ``Retry-After`` on a 429 or 503, at most 24 h."""
    if not 1 <= attempt < ATTEMPTS:
        raise ValueError(f"attempt {attempt} has no next attempt")
    delay = LADDER[attempt] * rng.uniform(1 - JITTER, 1 + JITTER)
    if result.status in RETRY_AFTER_STATUSES:
        asked = parse_retry_after(result.retry_after, now)
        if asked is not None:
            delay = max(delay, asked)
    return min(delay, RETRY_AFTER_CAP)


@dataclass(frozen=True, slots=True)
class Decision:
    """What an attempt's result does to its row: ``succeeded``, ``pending`` after ``delay``, or ``dropped``."""

    state: str
    delay: timedelta | None = None


def decide(attempt: int, result: SendResult, *, now: datetime, rng: random.Random) -> Decision:
    if result.ok:
        return Decision("succeeded")
    if attempt >= ATTEMPTS:
        return Decision("dropped")
    return Decision("pending", retry_delay(attempt, result, now=now, rng=rng))


# ---- the slots -------------------------------------------------------------------------------------------------

# §7.5's claim, verbatim but for the lease, which is the constant above.
_CLAIM = """
UPDATE webhook_deliveries SET state = 'delivering', attempts = attempts + 1, last_attempt_at = now(),
       next_attempt_at = now() + %(lease)s
WHERE delivery_id = (
  SELECT d.delivery_id FROM webhook_deliveries d JOIN monitors m USING (monitor_id)
  WHERE d.state = 'pending' AND d.next_attempt_at <= now() AND m.status = 'active'
    AND NOT EXISTS (SELECT FROM webhook_deliveries e WHERE e.monitor_id = d.monitor_id
                    AND e.state IN ('pending', 'delivering') AND e.first_match_seq < d.first_match_seq)
  ORDER BY d.next_attempt_at FOR UPDATE OF d SKIP LOCKED LIMIT 1)
RETURNING delivery_id, monitor_id, first_match_seq, last_match_seq, attempts
"""
# In the payload's snapshot: the claim still current, the monitor's URL, secret, counters and leg, the row's
# created_at, and the transaction clock in Unix seconds (the cursor's issued_at).
_READ = """
SELECT m.webhook_url, m.secret_version, m.prev_secret_valid_until, m.retrieval::text, m.query_embedding IS NOT NULL,
       (SELECT monitor_theta FROM embedding_spaces WHERE status = 'active'), m.day_match_date, m.day_match_count,
       m.day_matches_dropped, d.created_at, extract(epoch FROM now())::bigint
FROM webhook_deliveries d JOIN monitors m USING (monitor_id)
WHERE d.delivery_id = %s AND d.state = 'delivering' AND d.attempts = %s AND m.channel = 'webhook'
"""
# The payload's matches (§7.5 "Payload"): listable now, in match_seq order (I-2: the join filters, at most 25 rows).
_PAGE = """
SELECT x.match_seq, x.match_id, x.matched_at, x.score, x.match_basis::text, x.document_id
FROM monitor_matches x JOIN listable_documents d USING (document_id)
WHERE x.monitor_id = %s AND x.match_seq BETWEEN %s AND %s
ORDER BY x.match_seq
"""
_EMPTY = """UPDATE webhook_deliveries SET state = 'cancelled', next_attempt_at = NULL
WHERE delivery_id = %s AND state = 'delivering' AND attempts = %s"""
_LOCK_MONITOR = "SELECT webhook_url FROM monitors WHERE monitor_id = %s FOR NO KEY UPDATE"
_OUTCOME = """
UPDATE webhook_deliveries SET state = %(state)s::delivery_state,
       next_attempt_at = CASE WHEN %(state)s = 'pending' THEN now() + %(delay)s::interval END,
       last_status = %(status)s, last_error = %(code)s
WHERE delivery_id = %(id)s AND state = 'delivering' AND attempts = %(attempts)s
RETURNING monitor_id
"""
_SUCCEEDED = """UPDATE monitors SET last_success_at = now(), failing_since = NULL, consecutive_failures = 0,
  last_failure_reason = NULL WHERE monitor_id = %s"""
# §7.5: failing_since at the first failure after a success, consecutive_failures with it; the threshold read back.
_FAILED = f"""UPDATE monitors SET failing_since = coalesce(failing_since, now()),
  consecutive_failures = consecutive_failures + 1, last_failure_reason = %s
WHERE monitor_id = %s
RETURNING now() - failing_since >= interval '72 hours' AND consecutive_failures >= {ATTEMPTS}"""  # noqa: S608
_REAP = f"""
UPDATE webhook_deliveries
SET state = (CASE WHEN attempts >= {ATTEMPTS} THEN 'dropped' ELSE 'pending' END)::delivery_state,
    next_attempt_at = CASE WHEN attempts >= {ATTEMPTS} THEN NULL ELSE now() END
WHERE state = 'delivering' AND next_attempt_at < now()
RETURNING state::text
"""  # noqa: S608 -- constants only


@dataclass(frozen=True, slots=True)
class Claim:
    delivery_id: UUID
    monitor_id: UUID
    first_match_seq: int
    last_match_seq: int
    attempts: int

    @property
    def wire_id(self) -> str:
        return format_id(IdPrefix.DELIVERY, self.delivery_id)


@dataclass(frozen=True, slots=True)
class _Built:
    """An attempt's request: the URL, the raw body and what signs it."""

    url: str
    body: bytes
    version: int
    prev_valid_until: datetime | None


@dataclass
class DeliveryRunner:
    """The ``deliveries`` slots and their reaper over ``connections`` (autocommit connections as ``es_worker``)."""

    connections: ConnectionSource
    master: bytes = field(repr=False)
    cursor_key: bytes = field(repr=False)
    client: GuardedClient
    clock: Clock = SYSTEM_CLOCK
    rng: random.Random = field(default_factory=random.Random)  # jitter, not a secret
    slots: int = SLOTS
    poll: timedelta = POLL
    reap_every: timedelta = REAP_EVERY
    in_force: InForce = field(default_factory=InForce)

    # -- one attempt -------------------------------------------------------------------------------------------

    async def claim(self) -> Claim | None:
        async with self.connections() as conn:
            row = await (await conn.execute(_CLAIM, {"lease": LEASE})).fetchone()
        return None if row is None else Claim(row[0], row[1], int(row[2]), int(row[3]), int(row[4]))

    async def deliver_one(self) -> str | None:
        """Claim one due row and attempt it; its outcome, or None when nothing was due (tests drive the slots so)."""
        claim = await self.claim()
        return None if claim is None else await self.attempt(claim)

    async def attempt(self, claim: Claim) -> str:
        """One attempt of a claimed row; the outcome as logged (``succeeded``, ``failed <code>``, ``dropped``,
        ``cancelled``, ``discarded``)."""
        async with self.connections() as conn:
            built = await self._build(conn, claim)
            if built is None:
                return self._log(claim, "discarded")
            if isinstance(built, str):  # no listable match left: the row is cancelled and nothing is sent
                cancelled = (await conn.execute(_EMPTY, [claim.delivery_id, claim.attempts])).rowcount
                if cancelled:
                    metrics.delivery_outcome("cancelled")
                return self._log(claim, "cancelled" if cancelled else "discarded")
        sent_at = self.clock.now()
        secrets = signing_secrets(self.master, claim.monitor_id, built.version, built.prev_valid_until, sent_at)
        signature = signature_header(secrets, unix_seconds(sent_at), built.body)
        result = await self.client.send(built.url, built.body, request_headers(MATCHES, claim.wire_id, signature))
        decision = decide(claim.attempts, result, now=self.clock.now(), rng=self.rng)
        counted: list[str] = []
        async with self.connections() as conn, conn.transaction():
            outcome = await self._record(conn, claim, built.url, result, decision, counted=counted)
        for name in counted:  # once the outcome is committed
            metrics.delivery_outcome(name)
        return self._log(claim, outcome)

    async def _build(self, conn: AsyncConn, claim: Claim) -> _Built | str | None:
        """The payload in one snapshot; None when the claim is no longer current, ``"cancelled"`` when no listable
        match is left."""
        async with snapshot(conn):
            found = await (await conn.execute(_READ, [claim.delivery_id, claim.attempts])).fetchone()
            if found is None:
                return None
            url, version, prev_valid_until, retrieval, embedded, theta, day, count, dropped, created, now = found
            rows = await (await conn.execute(
                _PAGE, [claim.monitor_id, claim.first_match_seq, claim.last_match_seq])).fetchall()  # fmt: skip
            ids = [r[5] for r in rows]
            if not ids:
                return "cancelled"
            summaries = await cached_summaries(conn, ids, await self.in_force.read(conn))
            cards = await load_cards(conn, ids, await read_display_policy(conn), summaries)
        by_id = {card.document_id: card for card in cards}
        monitor = format_id(IdPrefix.MONITOR, claim.monitor_id)
        matches = [
            MonitorMatch(
                match_id=format_id(IdPrefix.MATCH, r[1]), monitor_id=monitor, matched_at=r[2],
                score=None if r[3] is None else round(float(r[3]), 4), match_basis=r[4],
                document=by_id[format_id(IdPrefix.DOCUMENT, r[5])],
            )
            for r in rows
            if format_id(IdPrefix.DOCUMENT, r[5]) in by_id  # one snapshot read both: never absent
        ]  # fmt: skip
        if not matches:
            return "cancelled"
        notices = Notices()
        caps.cap_notice(caps.DayCounters(day, int(count), int(dropped)), notices)
        if retrieval != "lexical" and rules.leg_state(theta, embedded) is not rules.Leg.ON:
            notices.add(rules.DEGRADED[0], rules.DEGRADED[1], details={"served": "lexical"})
        body = MatchesBody(
            delivery_id=claim.wire_id, monitor_id=monitor, created_at=created, matches=matches,
            resume_after=MatchCursor(claim.monitor_id, claim.last_match_seq, int(now)).encode(self.cursor_key),
            notices=notices.as_list(),
        )  # fmt: skip
        return _Built(url, encode(body), int(version), prev_valid_until)

    async def _record(self, conn: AsyncConn, claim: Claim, url: str, result: SendResult, decision: Decision, *,
                      counted: list[str]) -> str:  # fmt: skip
        """The outcome transaction; ``discarded`` when the row moved on (reaped, cancelled or deleted). The monitor's
        failure state, and a suspension, follow only an attempt to the URL the monitor still has: §7.4 clears the
        failure state when the URL changes, so a late answer from the old receiver is not the new one's (ADR-064)."""
        locked = await (await conn.execute(_LOCK_MONITOR, [claim.monitor_id])).fetchone()
        params = {"state": decision.state, "delay": decision.delay, "status": result.status, "code": result.code,
                  "id": claim.delivery_id, "attempts": claim.attempts}  # fmt: skip
        if locked is None or await (await conn.execute(_OUTCOME, params)).fetchone() is None:
            return "discarded"
        same_receiver = locked[0] == url
        if result.ok:
            if same_receiver:
                await conn.execute(_SUCCEEDED, [claim.monitor_id])
            counted.append("succeeded")
            return "succeeded"
        code = result.code or "connect"  # a failed send always has its code; the fallback only satisfies the type
        counted.append(code)
        outcome = f"failed {code}"
        if decision.state == "dropped":
            counted.append("dropped")
            outcome += ", dropped"
        if not same_receiver:
            return outcome + ", the URL changed"
        threshold = await (await conn.execute(_FAILED, [code, claim.monitor_id])).fetchone()
        if (result.status == GONE or (threshold is not None and threshold[0])) and await lifecycle.suspend_for_failure(
            conn, claim.monitor_id
        ):
            outcome += ", monitor suspended"
        return outcome

    def _log(self, claim: Claim, outcome: str) -> str:
        # §7.8, §9.11: counts and codes only; never a URL, an address, a body or an account id.
        log.info("delivery %s attempt %d: %s", claim.wire_id, claim.attempts, outcome)
        return outcome

    # -- the reaper and the loop -------------------------------------------------------------------------------

    async def reap(self) -> int:
        """Expired leases back to ``pending``, due now; ``dropped`` after attempt 6. The number moved."""
        async with self.connections() as conn:
            states = [r[0] for r in await (await conn.execute(_REAP)).fetchall()]
        for state in states:
            if state == "dropped":
                metrics.delivery_outcome("dropped")
        if states:
            log.info("deliveries reaper: %d lapsed leases returned", len(states))
        return len(states)

    async def run(self) -> None:
        """The slots and the reaper until cancelled. An attempt that fails unexpectedly is logged and its lease lapses
        to the reaper; a cancelled run cancels its attempts, whose leases lapse the same way."""
        reaper = asyncio.create_task(self._reap_loop(), name="deliveries-reaper")
        running: set[asyncio.Task[None]] = set()
        wake = asyncio.Event()

        def done(task: asyncio.Task[None]) -> None:
            running.discard(task)
            wake.set()

        try:
            while True:
                wake.clear()
                while len(running) < self.slots:
                    try:
                        claim = await self.claim()
                    except psycopg.Error as exc:
                        log.warning("deliveries claim: %s", error_code(exc))
                        break
                    if claim is None:
                        break
                    task = asyncio.create_task(self._attempt_safely(claim), name=f"delivery-{claim.wire_id}")
                    running.add(task)
                    task.add_done_callback(done)
                with suppress(TimeoutError):
                    await asyncio.wait_for(wake.wait(), self.poll.total_seconds())
        finally:
            for task in [reaper, *running]:
                task.cancel()
            await asyncio.gather(reaper, *running, return_exceptions=True)

    async def _attempt_safely(self, claim: Claim) -> None:
        try:
            await self.attempt(claim)
        except Exception as exc:  # one attempt's failure never stops the slots
            log.warning("delivery %s attempt %d: %s; the lease lapses to the reaper", claim.wire_id, claim.attempts,
                        error_code(exc))  # fmt: skip

    async def _reap_loop(self) -> None:
        while True:
            try:
                await self.reap()
            except Exception as exc:  # the reaper outlives any one failure: stuck leases would block their monitors
                log.warning("deliveries reaper: %s", error_code(exc))
            await asyncio.sleep(self.reap_every.total_seconds())
