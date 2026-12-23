"""The per-IP layers and the GCRA (spec Part 08 §8.5, §8.6 steps 3 and 9; Part 09 §9.6; Part 03 §3.6.1, §3.8.1;
REQ-F1-09, REQ-F1-10, REQ-C6-17, REQ-C6-18).

**Per-IP (step 3), in process, before any SQL.** ``PerIpLayer`` keys every bucket on M1.2a's ``client_ip`` group (the
IPv4 address, or the IPv6 /64); a non-global caller (``client_ip`` is ``None``) skips every per-IP layer, and the
per-account limits still apply. Nothing here touches Postgres, so a refused request writes nothing.

- **L1b** (§9.6): ``ip_rate`` requests per window as a token bucket, and ``ip_inflight`` requests in flight. An address
  inside ``shared_egress_cidrs`` gets ``shared_egress_factor`` (4) times both.
- **L2** (§8.5): token buckets with capacity equal to the rate. Four count at arrival, by route class
  (``RouteClasses``): ``unauthenticated`` (a ``/v1`` request with no credential, EP-16 and EP-17 included),
  ``anonymous_pages`` (a GET or HEAD outside ``/v1`` and ``/auth`` without a session cookie), ``auth`` (every
  ``/auth/*`` request) and ``public_forms`` (a POST to a public form path). Two count after the response:
  ``failed_auth`` (every 401 with a credential; once spent, every request with a credential is refused for
  ``block_s``) and ``client_errors`` (every 4xx except a 429 made by L1b or L2, which would extend itself). Those two
  refuse at arrival while spent. A request with a credential not exempt reserves its ``failed_auth`` token at arrival
  and gets it back unless it ends 401, so concurrent bad keys cannot pass the limit while their lookups run.
- **The failed-auth exemption.** A bounded map from (address group, SHA-256 of the key) to the last request on which
  that key authenticated (step 5 accepted it). A key known from that address in the last ``exemption_s`` seconds skips
  the failed-auth throttle; step 5's lookup still runs, so a revocation holds from the next request.
- Every map holds at most ``max_entries`` addresses and drops the least recently seen (O1). Each API process (2
  workers) keeps its own, so L2 is exact to within a factor of 2.

A refusal is 429 ``rate-limited`` with ``Retry-After`` (no ``quota`` member) on ``/v1`` and a plain page elsewhere
(``es.api.app``). The middleware calls ``admit`` once per request and ``finish`` once its status is known.

**GCRA (``rate_limits``, UNLOGGED).** One row per ``(subject, limit_class)``; §8.5's upsert, which returns no row when
refused, then one extra ``SELECT`` for ``retry_after``. The class registry is ``LIMIT_CLASSES``: ``api_rate`` (1) and
``key_mint`` (2), and M4b.1's ``signup_ip`` (3) and ``signup_global`` (4), charged at sign-up's submit
(``es.shell.accounts``). Step 9 (``ApiRate``) runs the upsert on
an autocommit connection of the API's pool, so it commits on its own and no transaction spans it and steps 10 and 11;
its rate and burst come from ``config/quotas.toml`` through M0.2's loader (plan ``free`` until M3.1 adds plan
selection). All of an account's keys share its row. ``purge_limits`` (``es.shell.purge``, hourly) deletes rows idle
23 hours: a purged row equals a full bucket.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.api.problems import ProblemError
from es.clock import Clock
from es.config.edge import L1bSettings, L2Settings, ThrottleSettings
from es.config.quotas import DEFAULT_PLAN, Quotas, Values, load_quotas
from es.obs.ops_alert import WindowCount
from es.shell.admission import AdmissionContext
from es.shell.auth import AUTH, AuthOutcome, bearer_token, outcome
from es.shell.client_ip import SUBJECT_BYTES, ClientAddress
from es.shell.keys import secret_sha256, well_formed
from es.shell.sessions import SESSION_COOKIE  # Part 08 §8.2: a request carrying it is not anonymous

__all__ = [
    "API_RATE",
    "GLOBAL_SIGNUP_SUBJECT",
    "KEY_MINT",
    "LIMIT_CLASSES",
    "PER_IP",
    "RATE_READING",
    "SESSION_COOKIE",
    "SIGNUP_GLOBAL",
    "SIGNUP_IP",
    "ApiRate",
    "BoundedMap",
    "GcraClass",
    "GcraLimit",
    "GcraResult",
    "KeyMintRefused",
    "PerIpLayer",
    "PerIpRefusal",
    "RateReading",
    "RouteClasses",
    "TokenBucket",
    "account_subject",
    "api_rate_limit",
    "charge_key_mint",
    "gcra",
    "key_mint_limit",
    "signup_global_limit",
    "signup_ip_limit",
]

PER_IP = "per_ip"  # the ctx.extras key of the request's per-IP state
log = logging.getLogger("es.shell.limits")
FAILED_AUTH_ALERT = 1_000  # §8.12 (assumed): more than 1,000 L2 failed-auth refusals in an hour, counted per process
_FAILED_AUTH_HOUR = WindowCount(timedelta(hours=1))


# ---- token buckets and the bounded map --------------------------------------------------------------------------


@dataclass
class TokenBucket:
    """A token bucket: ``capacity`` tokens, refilled at ``rate`` tokens a second, starting full."""

    capacity: float
    rate: float
    tokens: float
    updated: float  # seconds since the epoch of the last refill

    @classmethod
    def full(cls, capacity: float, rate: float, now: float) -> TokenBucket:
        return cls(capacity, rate, capacity, now)

    def refill(self, now: float) -> None:
        if now > self.updated:
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = max(self.updated, now)

    def available(self, now: float) -> bool:
        self.refill(now)
        return self.tokens >= 1

    def take(self, now: float) -> bool:
        """Take one token if there is one."""
        if not self.available(now):
            return False
        self.tokens -= 1
        return True

    def give(self, now: float) -> None:
        """Return one token taken in advance (never above ``capacity``)."""
        self.refill(now)
        self.tokens = min(self.capacity, self.tokens + 1)

    def wait(self, now: float) -> int:
        """Whole seconds until one token is back (at least 1): the ``Retry-After`` of a refusal."""
        self.refill(now)
        return max(1, math.ceil((1 - self.tokens) / self.rate))


class BoundedMap[K, V]:
    """A map of at most ``max_entries`` entries that drops the least recently seen (§8.5, O1)."""

    def __init__(self, max_entries: int) -> None:
        if max_entries <= 0:
            raise ValueError("a bounded map holds at least one entry")
        self.max_entries = max_entries
        self._entries: OrderedDict[K, V] = OrderedDict()

    def get(self, key: K) -> V | None:
        value = self._entries.get(key)
        if value is not None:
            self._entries.move_to_end(key)
        return value

    def put(self, key: K, value: V) -> None:
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def setdefault(self, key: K, make: Callable[[], V]) -> V:
        value = self.get(key)
        if value is None:
            value = make()
            self.put(key, value)
        return value

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __iter__(self) -> Iterator[K]:
        return iter(self._entries)


# ---- route classes ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RouteClasses:
    """Which L2 class a request counts toward at arrival. The classes outside ``/v1`` exist before their routes: M4b's
    pages, ``/auth/*`` and the public forms attach by path (``public_forms``) and session cookie name."""

    auth_prefix: str = "/auth"
    public_forms: frozenset[str] = frozenset({"/keys/report-leak"})
    session_cookie: str = SESSION_COOKIE

    def classify(self, ctx: AdmissionContext, *, credential: bool) -> str | None:
        path = ctx.path
        if path == "/v1" or path.startswith("/v1/"):
            return None if credential else "unauthenticated"
        if path == self.auth_prefix or path.startswith(self.auth_prefix + "/"):
            return "auth"
        if ctx.method == "POST" and path in self.public_forms:
            return "public_forms"
        if ctx.method in ("GET", "HEAD") and not self._has_session(ctx.headers.get("cookie", "")):
            return "anonymous_pages"
        return None

    def _has_session(self, cookie_header: str) -> bool:
        return any(part.strip().split("=", 1)[0] == self.session_cookie for part in cookie_header.split(";"))


# ---- the per-IP layer -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PerIpRefusal:
    """A refusal by L1b or L2: which limit, and the ``Retry-After`` seconds."""

    limit: str  # ip_rate | ip_inflight | one of L2_THROTTLES
    retry_after: int


@dataclass
class _RequestState:
    group: str
    key_hash: bytes | None  # the SHA-256 of a well-formed Bearer key (the exemption map's key)
    inflight: bool = False  # this request holds an in-flight slot
    refused: bool = False  # L1b or L2 refused it: its 429 counts toward nothing
    reserved: bool = False  # a failed_auth token was taken at arrival (a credential not exempt); kept only on a 401


@dataclass
class _FailedAuth:
    bucket: TokenBucket
    blocked_until: float = 0.0
    pending: int = 0  # tokens reserved by requests still in flight


@dataclass
class PerIpLayer:
    """L1b and L2 for one API process (§8.5, §9.6)."""

    l1b: L1bSettings
    l2: L2Settings
    clock: Clock
    routes: RouteClasses = field(default_factory=RouteClasses)

    def __post_init__(self) -> None:
        size = self.l2.max_entries
        self._rate: BoundedMap[str, TokenBucket] = BoundedMap(size)
        self._inflight: dict[str, int] = {}
        self._buckets: dict[str, BoundedMap[str, TokenBucket]] = {name: BoundedMap(size) for name in self.l2.throttles}
        self._failed: BoundedMap[str, _FailedAuth] = BoundedMap(size)
        self._known: BoundedMap[tuple[str, bytes], float] = BoundedMap(size)

    # -- helpers --

    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _factor(self, address: ClientAddress) -> int:
        shared = any(address.address in network for network in self.l1b.shared_egress_cidrs)
        return self.l1b.shared_egress_factor if shared else 1

    def _bucket(self, name: str, group: str, now: float) -> TokenBucket:
        throttle: ThrottleSettings = self.l2.throttles[name]
        return self._buckets[name].setdefault(
            group, lambda: TokenBucket.full(throttle.limit, throttle.limit / throttle.window_s, now)
        )

    def _exempt(self, group: str, key_hash: bytes | None, now: float) -> bool:
        if key_hash is None:
            return False
        seen = self._known.get((group, key_hash))
        return seen is not None and now - seen <= self.l2.exemption_s

    def inflight(self, group: str) -> int:
        return self._inflight.get(group, 0)

    # -- step 3 --

    def admit(self, ctx: AdmissionContext) -> PerIpRefusal | None:
        """Step 3 for one request: ``None`` admits it (holding an in-flight slot until ``finish``)."""
        address = ctx.extras.get("client_ip")
        if not isinstance(address, ClientAddress):
            return None  # a non-global caller is not a client (§8.5): per-IP layers skip it
        if isinstance(ctx.extras.get(PER_IP), _RequestState):
            return None  # admitted once already (a hook installed twice): no second slot, no second charge
        now = self._now()
        group = address.group
        token = bearer_token(ctx.headers.get("authorization"))
        key_hash = secret_sha256(token) if token is not None and well_formed(token) else None
        state = ctx.extras[PER_IP] = _RequestState(group, key_hash)
        refusal = self._check(ctx, address, state, token is not None, now)
        if refusal is not None:
            state.refused = True
            if refusal.limit == "failed_auth" and (count := _FAILED_AUTH_HOUR.add()) > FAILED_AUTH_ALERT:
                log.error("ALERT failed-auth-refusals: %d in an hour", count, extra={"alert": {"count": count}})
            return refusal
        self._inflight[group] = self.inflight(group) + 1
        state.inflight = True
        return None

    def _check(
        self, ctx: AdmissionContext, address: ClientAddress, state: _RequestState, credential: bool, now: float
    ) -> PerIpRefusal | None:
        group, factor = state.group, self._factor(address)
        rate = self._rate.setdefault(
            group,
            lambda: TokenBucket.full(
                self.l1b.ip_rate * factor, self.l1b.ip_rate * factor / self.l1b.ip_rate_window_s, now
            ),
        )
        if not rate.take(now):
            return PerIpRefusal("ip_rate", rate.wait(now))
        if self.inflight(group) >= self.l1b.ip_inflight * factor:
            return PerIpRefusal("ip_inflight", 1)
        errors = self._bucket("client_errors", group, now)
        if not errors.available(now):
            return PerIpRefusal("client_errors", errors.wait(now))
        failed = self._failed_auth(group, now) if credential and not self._exempt(group, state.key_hash, now) else None
        if failed is not None and (refusal := self._failed_auth_refusal(failed, now)) is not None:
            return refusal
        name = self.routes.classify(ctx, credential=credential)
        if name is not None:
            bucket = self._bucket(name, group, now)
            if not bucket.take(now):
                return PerIpRefusal(name, bucket.wait(now))
        if failed is not None and failed.bucket.take(now):  # reserved now, so concurrent bad keys cannot overrun it
            state.reserved = True
            failed.pending += 1
        return None

    def _failed_auth_refusal(self, failed: _FailedAuth, now: float) -> PerIpRefusal | None:
        """The failed-auth throttle for a request with a credential not exempt: refused while blocked; a spent bucket
        starts the block, unless requests still in flight hold its tokens (their outcome is not known yet)."""
        if failed.blocked_until <= now and not failed.bucket.available(now):
            if failed.pending:
                return PerIpRefusal("failed_auth", 1)
            failed.blocked_until = now + self.l2.throttles["failed_auth"].block_s
        if failed.blocked_until > now:
            return PerIpRefusal("failed_auth", max(1, math.ceil(failed.blocked_until - now)))
        return None

    def _failed_auth(self, group: str, now: float) -> _FailedAuth:
        throttle = self.l2.throttles["failed_auth"]
        return self._failed.setdefault(
            group, lambda: _FailedAuth(TokenBucket.full(throttle.limit, throttle.limit / throttle.window_s, now))
        )

    # -- after the response --

    def finish(self, ctx: AdmissionContext, status: int | None) -> None:
        """Once per admitted or refused request, when its status is known (``None``: no response was sent). Releases
        the in-flight slot, returns a ``failed_auth`` reservation that did not end 401, records a successful
        authentication for the exemption map, and charges ``failed_auth``
        (a 401 with a credential) and ``client_errors`` (any 4xx but an L1b or L2 429)."""
        state = ctx.extras.get(PER_IP)
        if not isinstance(state, _RequestState):
            return
        if state.inflight:
            state.inflight = False
            remaining = self.inflight(state.group) - 1
            if remaining > 0:
                self._inflight[state.group] = remaining
            else:
                self._inflight.pop(state.group, None)
        now = self._now()
        charged = state.reserved and status == 401
        if state.reserved:
            state.reserved = False
            failed = self._failed_auth(state.group, now)
            failed.pending = max(0, failed.pending - 1)
            if not charged:  # the reservation was not a failed authentication: give it back
                failed.bucket.give(now)
        if state.refused or status is None:
            return
        auth = ctx.extras.get(AUTH)
        if isinstance(auth, AuthOutcome) and auth.key is not None and state.key_hash is not None:
            self._known.put((state.group, state.key_hash), now)
        if status == 401 and not charged and isinstance(auth, AuthOutcome) and auth.credential:
            failed = self._failed_auth(state.group, now)  # an exempt key that failed (since revoked) still counts
            if not failed.bucket.take(now):
                failed.blocked_until = max(failed.blocked_until, now + self.l2.throttles["failed_auth"].block_s)
        if 400 <= status < 500:
            self._bucket("client_errors", state.group, now).take(now)

    @staticmethod
    def refused(ctx: AdmissionContext) -> bool:
        """Whether L1b or L2 refused this request (nothing after step 3 ran, so settlement has nothing to settle)."""
        state = ctx.extras.get(PER_IP)
        return isinstance(state, _RequestState) and state.refused

    async def step(self, ctx: AdmissionContext) -> None:
        """Step 3 as an admission hook (``/v1``): a refusal is 429 ``rate-limited`` with ``Retry-After``."""
        refusal = self.admit(ctx)
        if refusal is not None:
            raise rate_limited(refusal)


def rate_limited(refusal: PerIpRefusal) -> ProblemError:
    """§1.7's ``rate-limited`` for a per-IP throttle: ``retry_after`` and no ``quota`` member."""
    return ProblemError(
        "rate-limited", "Too many requests from this address; retry later.", retry_after=refusal.retry_after
    )


# ---- GCRA -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GcraClass:
    number: int  # rate_limits.limit_class (O1)
    name: str


API_RATE = GcraClass(1, "api_rate")
KEY_MINT = GcraClass(2, "key_mint")
SIGNUP_IP = GcraClass(3, "signup_ip")  # §8.1 gate 6 (M4b.1; es.shell.accounts)
SIGNUP_GLOBAL = GcraClass(4, "signup_global")  # §8.1 gate 7
# The rate_limits class registry (§8.5's table); no number is reused.
LIMIT_CLASSES: dict[str, GcraClass] = {c.name: c for c in (API_RATE, KEY_MINT, SIGNUP_IP, SIGNUP_GLOBAL)}
# Class 4's one subject: the bytes of ``global-signup`` (§8.5's table).
GLOBAL_SIGNUP_SUBJECT = b"global-signup"


@dataclass(frozen=True)
class GcraLimit:
    """T (the emission interval) and the burst; tau = (burst - 1) * T."""

    period: timedelta
    burst: int

    def __post_init__(self) -> None:
        if self.period <= timedelta(0) or self.burst < 1:
            raise ValueError("a GCRA limit needs a positive period and a burst of at least 1")

    @property
    def tau(self) -> timedelta:
        return (self.burst - 1) * self.period


def api_rate_limit(plan: Values) -> GcraLimit:
    """Class 1: T = 60 s ÷ ``rate_minute``, burst ``rate_burst`` (Part 10 §10.5)."""
    return GcraLimit(timedelta(seconds=60) / plan.integer("rate_minute"), plan.integer("rate_burst"))


def key_mint_limit(plan: Values) -> GcraLimit:
    """Class 2: at most n = ``key_mint_daily`` creations or rotations in any 24 h: burst ⌊n ÷ 2⌋ and
    T = 86,400 s ÷ (n - burst) (§8.3, O1)."""
    n = plan.integer("key_mint_daily")
    burst = n // 2
    if burst < 1 or n - burst < 1:
        raise ValueError("key_mint_daily must be at least 2")
    return GcraLimit(timedelta(seconds=86_400) / (n - burst), burst)


def signup_ip_limit(service: Values) -> GcraLimit:
    """Class 3: T = ``signup_ip_interval_s`` (8 h), burst ``signup_ip_burst`` (3) (``config/quotas.toml`` [service])."""
    return GcraLimit(timedelta(seconds=service.integer("signup_ip_interval_s")), service.integer("signup_ip_burst"))


def signup_global_limit(service: Values) -> GcraLimit:
    """Class 4: T = ``signup_global_interval_s`` (60 s), burst ``signup_global_burst`` (60)."""
    return GcraLimit(
        timedelta(seconds=service.integer("signup_global_interval_s")), service.integer("signup_global_burst")
    )


def account_subject(ip_key: bytes, account_id: UUID) -> bytes:
    """Classes 1 and 2: ``HMAC-SHA-256(ip_key, "acct:" ‖ account_id)[:16]``, the id in its canonical text form."""
    if not ip_key:
        raise ValueError("ip_key is empty")
    return hmac.new(ip_key, b"acct:" + str(account_id).encode("ascii"), hashlib.sha256).digest()[:SUBJECT_BYTES]


# §8.5's statement, verbatim but for the placeholders' spelling and the statement's own ``now()`` returned beside
# ``tat``: §8.7's header reads ``tat - now()`` on the clock that chose ``tat`` (ADR-045 §1).
GCRA_SQL = """INSERT INTO rate_limits AS r (subject, limit_class, tat) VALUES (%(subject)s, %(class)s, now() + %(t)s)
ON CONFLICT (subject, limit_class) DO UPDATE SET tat = greatest(r.tat, now()) + %(t)s
  WHERE greatest(r.tat, now()) - now() <= %(tau)s
RETURNING tat, now()"""

# The one extra SELECT of a refusal: retry_after = ceil(tat - now() - tau) seconds, at least 1; and tat and now() for
# the refusal's header.
RETRY_SQL = """SELECT greatest(1, ceil(extract(epoch FROM tat - now() - %(tau)s)))::bigint, tat, now()
FROM rate_limits WHERE subject = %(subject)s AND limit_class = %(class)s"""


@dataclass(frozen=True)
class GcraResult:
    admitted: bool
    tat: datetime | None  # the new theoretical arrival time when admitted, the stored one when refused (§8.7)
    retry_after: int | None  # seconds, when refused
    now: datetime | None = None  # the statement's database clock, which chose tat


RATE_READING = "rate_reading"  # the ctx.extras key of step 9's RateReading (§8.7's header reads it)


@dataclass(frozen=True)
class RateReading:
    """What step 9 knew of the account's ``api_rate`` row, admitted or refused: ``tat`` and the database clock that
    chose it, the plan's sustained ``rate_minute`` and its GCRA limit. ``Episteme-Quota``'s ``rate_minute`` member is
    computed from it (§8.7)."""

    tat: datetime
    now: datetime
    rate_minute: int
    limit: GcraLimit

    def remaining(self) -> int:
        """§8.7: ``max(0, floor((tau - (tat - now)) / T) + 1)``; 0 on a refusal (tat - now beyond tau)."""
        ahead = self.tat - self.now
        if ahead > self.limit.tau:
            return 0
        return max(0, math.floor((self.limit.tau - ahead) / self.limit.period) + 1)

    def reset(self) -> int:
        """§8.7: ``ceil(max(0, tat - now))`` seconds."""
        return max(0, math.ceil((self.tat - self.now).total_seconds()))


async def gcra(
    conn: psycopg.AsyncConnection[Any], subject: bytes, limit_class: GcraClass, limit: GcraLimit
) -> GcraResult:
    """Charge one arrival: §8.5's upsert, then, when refused, the ``retry_after`` SELECT."""
    params = {"subject": subject, "class": limit_class.number, "t": limit.period, "tau": limit.tau}
    row = await (await conn.execute(GCRA_SQL, params)).fetchone()
    if row is not None:
        return GcraResult(True, row[0], None, row[1])
    found = await (await conn.execute(RETRY_SQL, params)).fetchone()
    if found is None:
        return GcraResult(False, None, 1)
    return GcraResult(False, found[1], int(found[0]), found[2])


class ApiRate:
    """Step 9, ``api_rate``: one autocommit upsert on the API's pool, keyed by the authenticated key's account."""

    def __init__(self, pool: AsyncConnectionPool[Any], ip_key: bytes, quotas: Quotas | None = None) -> None:
        if not ip_key:
            raise ValueError("ip_key is empty")
        self.pool = pool
        self.ip_key = ip_key
        self.quotas = quotas or load_quotas()
        self.limits = {name: api_rate_limit(values) for name, values in self.quotas.plans.items()}

    def limit_for(self, plan: str) -> GcraLimit:
        """The class-1 limit of ``accounts.plan`` (M3.1's plan selection); an unknown plan is refused."""
        if plan not in self.limits:
            self.quotas.plan(plan)  # raises QuotasError, naming the plans
        return self.limits[plan]

    async def __call__(self, ctx: AdmissionContext) -> None:
        key = outcome(ctx).key
        if key is None:  # steps 4 to 7 refuse before this; a hook order change must not admit a request
            raise RuntimeError("step 9 ran without an authenticated key")
        async with self.pool.connection() as conn:
            if not conn.autocommit:  # §8.5: the statement autocommits; no transaction spans it and steps 10, 11
                raise RuntimeError("api_rate needs an autocommit connection")
            limit = self.limit_for(key.plan)
            result = await gcra(conn, account_subject(self.ip_key, key.account_id), API_RATE, limit)
        if result.tat is not None and result.now is not None:
            rate = self.quotas.plan(key.plan).integer("rate_minute")
            ctx.extras[RATE_READING] = RateReading(result.tat, result.now, rate, limit)
        if not result.admitted:
            raise ProblemError(
                "rate-limited", "This account's request rate is exceeded; retry later.",
                retry_after=result.retry_after, extensions={"quota": "rate_minute"},
            )  # fmt: skip
        ctx.extras["api_rate_tat"] = result.tat


class KeyMintRefused(Exception):
    """``key_mint`` refused a creation or rotation; ``retry_after`` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"key_mint: too many key creations or rotations; retry in {retry_after} s")
        self.retry_after = retry_after


async def charge_key_mint(
    conn: psycopg.AsyncConnection[Any], ip_key: bytes, account_id: UUID, quotas: Quotas, plan: str = DEFAULT_PLAN
) -> None:
    """Charge class 2 for one creation or rotation (§8.3); raises ``KeyMintRefused``. It runs inside the creating
    transaction, so a creation that fails later gives its charge back."""
    result = await gcra(conn, account_subject(ip_key, account_id), KEY_MINT, key_mint_limit(quotas.plan(plan)))
    if not result.admitted:
        raise KeyMintRefused(result.retry_after or 1)
