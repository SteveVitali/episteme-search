"""The CC-NEWS client (spec Part 04 §4.3, §4.4; Part 09 §9.7's "CC-NEWS reader" row): the only outbound client of
the CC-NEWS adapter, built on the host-pinned primitive (``es.vendors.pinned``; I-16).

- **Hosts.** In production it reaches ``https://data.commoncrawl.org`` and nothing else; in test mode it reaches one
  loopback origin, the fixture server, and nothing else. It carries nothing (§9.7): every request is a ``GET`` or
  ``HEAD`` of a public archive path.
- **Rate.** One token bucket for the host, shared by the poller and the reader: at most 3 requests a second (§4.3).
  The bucket reads time from an ``es.clock`` clock and waits through an injected sleeper, so tests run it on the test
  clock (I-12).
- **Backoff.** 503, 429, other 5xx and timeouts: full jitter, base 2 s, cap 5 min, 8 tries; then the queue retries
  the job (``UpstreamUnavailableError`` is a ``RetryableJobError``). The 8 tries are one read's, not one request's: a
  read that breaks inside its body goes on with a further request on the same count (``Tries``; ADR-049). Deciding
  that, and checking that the object is still the same, is the reader's (``es.sources.ccnews.reader``).
- **User agent.** One fixed product string with a contact URL; the URL is configuration
  (``ES_CCNEWS_CONTACT_URL``), never in the repository.

Listings are the only discovery: this client never lists a bucket, guesses a file name or calls a cloud-vendor API
(§4.3; I-14). Every request is made under a path the caller got from a listing or from a stored row.
"""

from __future__ import annotations

import math
import random
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar

import httpx

from es.clock import SYSTEM_CLOCK, Clock
from es.config.settings import Settings
from es.vendors.factory import RealClientRefusedError, require_real_client
from es.vendors.pinned import HostPin, pinned_client
from es.worker.queue import PermanentJobError, RetryableJobError

__all__ = [
    "CCNEWS_HOST",
    "PRODUCT",
    "BackoffPolicy",
    "CcNewsClient",
    "ClientDisabledError",
    "FileHead",
    "MissingEtagError",
    "TokenBucket",
    "Tries",
    "UpstreamUnavailableError",
    "client_from_settings",
    "host_bucket",
    "user_agent",
]

CCNEWS_HOST = "data.commoncrawl.org"
PRODUCTION_BASE_URL = f"https://{CCNEWS_HOST}"
PRODUCT = "episteme-search-ccnews/1"

type Sleeper = Callable[[float], None]


class UpstreamUnavailableError(RetryableJobError):
    """8 tries answered 503, 429, another 5xx or timed out; the queue retries the job with its own backoff."""

    code: ClassVar[str | None] = "ccnews_unavailable"


class MissingEtagError(PermanentJobError):
    """A ``HEAD`` without a strong ``ETag``: ranged reads cannot be pinned to one object with ``If-Range``."""

    code: ClassVar[str | None] = "missing_etag"


class ClientDisabledError(RealClientRefusedError):
    """No real CC-NEWS client in this configuration: ``ES_MODE`` is ``test`` or ``drill`` (the real-client rule,
    ``es.vendors.factory``), or the contact URL of the user agent is not configured."""

    code: ClassVar[str | None] = "ccnews_client_disabled"


def user_agent(contact_url: str) -> str:
    """The fixed product string with the configured contact URL."""
    return f"{PRODUCT} (+{contact_url})"


class TokenBucket:
    """One bucket per host (§4.3: "at most 3 requests a second"). Its burst is one token, so consecutive requests are
    at least 1/rate apart and no window of one second holds more than ``rate`` of them. Thread-safe: the poller and
    the reader thread share it."""

    def __init__(self, rate: float = 3.0, *, clock: Clock = SYSTEM_CLOCK, sleep: Sleeper = time.sleep) -> None:
        if rate <= 0:
            raise ValueError("a bucket needs a positive rate")
        self.rate = rate
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._tokens = 1.0
        self._last: datetime = clock.now()

    def acquire(self) -> None:
        """Take one token, waiting until one is there."""
        with self._lock:
            while True:
                now = self._clock.now()
                elapsed = max((now - self._last).total_seconds(), 0.0)  # a clock stepped back refills nothing
                self._tokens = min(1.0, self._tokens + elapsed * self.rate)
                self._last = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                # Whole microseconds, rounded up: the clocks count in microseconds, and a wait rounded down would let
                # rate + 1 requests into one second.
                self._sleep(math.ceil((1.0 - self._tokens) / self.rate * 1_000_000) / 1_000_000)


_HOST_BUCKETS: dict[str, TokenBucket] = {}
_HOST_BUCKETS_LOCK = threading.Lock()


def host_bucket(host: str) -> TokenBucket:
    """The process's one bucket for ``host`` (§4.3: one bucket, shared by the poller and the reader). Every production
    client of a host takes this bucket, so separately built clients (one per job, in any worker thread) share it."""
    with _HOST_BUCKETS_LOCK:
        bucket = _HOST_BUCKETS.get(host)
        if bucket is None:
            bucket = _HOST_BUCKETS[host] = TokenBucket()
        return bucket


@dataclass(frozen=True)
class BackoffPolicy:
    """§4.3's backoff: full jitter over ``min(cap, base · 2^(n-1))`` before try n + 1, at most ``tries`` tries."""

    base_s: float = 2.0
    cap_s: float = 300.0
    tries: int = 8

    def ceiling(self, failures: int) -> float:
        return min(self.cap_s, self.base_s * 2.0 ** (failures - 1))

    def delay(self, failures: int, rng: random.Random) -> float:
        return rng.uniform(0.0, self.ceiling(failures))


@dataclass
class Tries:
    """The failed tries of one read (§4.3: 8). A read of several requests passes one object to each ``open``, so its
    503s, its failures before the headers and its broken bodies add up; received bytes do not reset it."""

    failed: int = 0


def _retryable(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


@dataclass(frozen=True)
class FileHead:
    size_bytes: int
    etag: str


class CcNewsClient:
    """Requests to the archive, each through the shared bucket and the backoff. Responses are opened streaming
    (``with client.open(...) as response``)."""

    def __init__(
        self,
        http: httpx.Client,
        *,
        bucket: TokenBucket,
        backoff: BackoffPolicy = BackoffPolicy(),
        sleep: Sleeper = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.http = http
        self.bucket = bucket
        self.backoff = backoff
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311 -- backoff jitter, not a secret

    @classmethod
    def build(
        cls,
        base_url: str,
        pin: HostPin,
        *,
        contact_url: str,
        bucket: TokenBucket | None = None,
        timeout: httpx.Timeout | None = None,
        inner: httpx.BaseTransport | None = None,
        **options: Any,
    ) -> CcNewsClient:
        """A client on ``pin`` at ``base_url``; ``options`` are the constructor's (backoff, sleep, rng)."""
        http = pinned_client(
            pin,
            inner=inner,
            base_url=base_url,
            headers={"User-Agent": user_agent(contact_url)},
            timeout=timeout or httpx.Timeout(30.0, read=60.0),
            follow_redirects=False,  # the archive does not redirect; a redirect is an answer, never followed
        )
        return cls(http, bucket=bucket or TokenBucket(), **options)

    @classmethod
    def production(cls, contact_url: str, **options: Any) -> CcNewsClient:
        """The real client: ``https://data.commoncrawl.org`` only, paced by the process's bucket for that host."""
        pin = HostPin.https("ccnews", [CCNEWS_HOST])
        options.setdefault("bucket", host_bucket(CCNEWS_HOST))
        return cls.build(PRODUCTION_BASE_URL, pin, contact_url=contact_url, **options)

    @classmethod
    def fixture(cls, base_url: str, **options: Any) -> CcNewsClient:
        """The test-mode client: one loopback fixture server only."""
        pin = HostPin.loopback("ccnews", base_url)
        return cls.build(base_url, pin, contact_url="https://contact.invalid/", **options)

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> CcNewsClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def open(
        self, method: str, path: str, headers: dict[str, str] | None = None, *, tries: Tries | None = None
    ) -> Iterator[httpx.Response]:
        """Send one request and yield the open, streaming response (closed on exit). 503, 429, other 5xx, timeouts
        and other transport failures before the response (a refused or dropped connection) are retried with §4.3's
        backoff; after the last try ``UpstreamUnavailableError``. Any other status is the caller's. ``tries`` goes on
        with the count of a read that has already failed; without it the count starts at zero."""
        response = self._send(method, path, headers, Tries() if tries is None else tries)
        try:
            yield response
        finally:
            response.close()

    def back_off(self, tries: Tries) -> bool:
        """Count one failed try, then wait its jittered backoff (§4.3) and return True; False, with no wait, when it
        was the last."""
        tries.failed += 1
        if tries.failed >= self.backoff.tries:
            return False
        self._sleep(self.backoff.delay(tries.failed, self._rng))
        return True

    def _send(self, method: str, path: str, headers: dict[str, str] | None, tries: Tries) -> httpx.Response:
        while True:
            self.bucket.acquire()
            try:
                response = self.http.send(self.http.build_request(method, path, headers=headers), stream=True)
            except httpx.TransportError:  # timeouts included; a failure after the headers is the reader's
                response = None
            if response is not None and not _retryable(response.status_code):
                return response
            if response is not None:
                response.close()
            if not self.back_off(tries):
                raise UpstreamUnavailableError(f"{method} {path}: {tries.failed} tries")

    def head(self, path: str) -> FileHead:
        """§4.4 "HEAD": the object's size and its strong ETag (``If-Range`` compares strong validators only, so a weak
        one would turn every segment into a 200 and fail the file as ``object_changed``)."""
        with self.open("HEAD", path) as response:
            response.raise_for_status()
            etag = response.headers.get("ETag")
            if not etag or etag.startswith("W/"):
                raise MissingEtagError(f"{path}: {'weak' if etag else 'no'} ETag")
            return FileHead(int(response.headers["Content-Length"]), etag)


def client_from_settings(settings: Settings, **options: Any) -> CcNewsClient:
    """The real client, or ``ClientDisabledError`` in ``test`` or ``drill`` mode (the real-client rule of §11.4.5,
    through ``es.vendors.factory.require_real_client``; the reader has no secret file) or without a contact URL."""
    try:
        require_real_client(settings, service="ccnews", secret_file=None)
    except RealClientRefusedError as refused:
        raise ClientDisabledError(str(refused)) from None
    if not settings.ccnews_contact_url:
        raise ClientDisabledError("ES_CCNEWS_CONTACT_URL is not set")
    return CcNewsClient.production(settings.ccnews_contact_url, **options)
