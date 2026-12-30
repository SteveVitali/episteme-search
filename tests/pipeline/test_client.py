"""The CC-NEWS client's rate and backoff (spec Part 04 §4.3; REQ-C3-02; M0.5 AC 2), on the test clock."""

from __future__ import annotations

import ast
import gc
import itertools
import json
import random
import socket
import warnings
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from es.clock import FakeClock
from es.ops.copy_cache import CopyCache
from es.sources.ccnews.client import (
    CCNEWS_HOST,
    BackoffPolicy,
    CcNewsClient,
    TokenBucket,
    UpstreamUnavailableError,
    host_bucket,
)
from es.sources.ccnews.locator import LocatorEntry, LocatorMismatchError, materialize
from es.sources.ccnews.poller import fetch_listings, listing_months
from es.sources.ccnews.reader import ReaderLimits, SegmentReader, read_range
from es.worker.queue import RetryableJobError
from tests.pipeline.conftest import POLL_AT, Sleeps, listing_path, make_client
from tests.support import known_item
from tests.support.fixture_server import Fault, FixtureServer
from tests.support.pins import REPO_ROOT
from tests.support.warcgen import FILES, FIXTURES, MANIFEST

SEGMENTS = FILES["segments.warc.gz"]


def _max_in_any_second(times: list[float]) -> int:
    return max(sum(1 for u in times if t <= u < t + 1.0) for t in times)


def test_poller_and_reader_share_one_bucket_and_stay_within_three_requests_a_second(
    archive: FixtureServer, client: CcNewsClient, test_clock: FakeClock
) -> None:
    fetch_listings(client, listing_months(test_clock.now()), {})
    reader = SegmentReader(client, SEGMENTS, client.head(SEGMENTS), limits=ReaderLimits(segment_docs=1))
    while (segment := reader.next_segment()) is not None:
        for _ in segment:
            segment.admitted()
    fetch_listings(client, listing_months(test_clock.now()), {})
    log = archive.requests()
    assert len(log) >= 16  # 2 listings, a HEAD, 12 one-document segments, 2 listings again
    assert {r.path for r in log} >= {SEGMENTS, listing_path("2026/01"), listing_path("2026/02")}
    times = [(r.at - POLL_AT).total_seconds() for r in log if r.at is not None]
    assert len(times) == len(log)
    assert _max_in_any_second(times) == 3  # the bound, reached: one bucket paced both stages
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert min(gaps) >= 1 / 3


def test_the_bucket_waits_on_the_injected_clock_only() -> None:
    clock = FakeClock(POLL_AT)
    waits = Sleeps(clock)
    bucket = TokenBucket(3.0, clock=clock, sleep=waits)
    for _ in range(7):
        bucket.acquire()
    assert waits.waits == [0.333334] * 6  # whole microseconds, rounded up
    assert clock.now() - POLL_AT == timedelta(seconds=6 * 0.333334)
    clock.advance(timedelta(seconds=10))  # an idle bucket holds one token, not thirty
    bucket.acquire()
    bucket.acquire()
    assert len(waits.waits) == 7


def test_a_clock_stepped_back_refills_nothing() -> None:
    clock = FakeClock(POLL_AT)
    waits = Sleeps(clock)
    bucket = TokenBucket(3.0, clock=clock, sleep=waits)
    bucket.acquire()
    clock.travel_to(POLL_AT - timedelta(hours=1))
    bucket.acquire()
    assert waits.waits == [0.333334]


def test_backoff_is_full_jitter_from_two_seconds_and_the_request_succeeds(
    archive: FixtureServer, client: CcNewsClient, sleeps: Sleeps
) -> None:
    path = listing_path("2026/02")
    archive.inject(path, Fault(status=503), Fault(status=429), Fault(status=502), Fault.none())
    with client.open("GET", path) as response:
        assert response.status_code == 200
    statuses = [r.status for r in archive.requests(path)]
    assert statuses == [503, 429, 502, 200]
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    expected = [rng.uniform(0.0, ceiling) for ceiling in (2.0, 4.0, 8.0)]
    backoffs = [w for w in sleeps.waits if w not in (0.333334,)]
    assert backoffs == pytest.approx(expected)
    assert all(0 <= w <= c for w, c in zip(backoffs, (2.0, 4.0, 8.0), strict=True))


def test_eight_failed_tries_hand_the_job_back_to_the_queue(
    archive: FixtureServer, client: CcNewsClient, sleeps: Sleeps
) -> None:
    path = listing_path("2026/01")
    archive.inject(path, *[Fault(status=503)] * 9)
    with pytest.raises(UpstreamUnavailableError) as raised, client.open("GET", path):
        pass
    assert isinstance(raised.value, RetryableJobError)
    assert len(archive.requests(path)) == 8
    policy = BackoffPolicy()
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx(
        [rng.uniform(0.0, policy.ceiling(n)) for n in range(1, 8)]
    )


def test_the_backoff_ceiling_doubles_from_two_seconds_to_the_five_minute_cap() -> None:
    policy = BackoffPolicy()
    assert [policy.ceiling(n) for n in range(1, 11)] == [2, 4, 8, 16, 32, 64, 128, 256, 300, 300]
    assert policy.tries == 8


def test_a_timeout_is_retried_with_backoff(archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps) -> None:
    path = listing_path("2026/02")
    archive.inject(path, Fault(delay_s=1.0))
    with make_client(archive, test_clock, sleeps, timeout=httpx.Timeout(0.2)) as client, client.open("GET", path) as r:
        assert r.status_code == 200
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx([rng.uniform(0.0, 2.0)])


@pytest.mark.parametrize("status", [400, 403, 404])
def test_a_client_error_is_not_retried(archive: FixtureServer, client: CcNewsClient, status: int) -> None:
    path = listing_path("2026/01")
    archive.inject(path, Fault(status=status))
    with client.open("GET", path) as response:
        assert response.status_code == status
    assert len(archive.requests(path)) == 1


def test_every_production_client_shares_the_process_bucket_for_the_archive_host() -> None:
    # One client per job (the poller's, M0.8's reader's, a backfill's): §4.3's one bucket holds across all of them.
    contact = "https://contact.example/"
    with CcNewsClient.production(contact) as poll, CcNewsClient.production(contact) as read:
        assert poll.bucket is read.bucket is host_bucket(CCNEWS_HOST)
    assert host_bucket("other.example") is not host_bucket(CCNEWS_HOST)


def test_a_refused_connection_is_retried_with_backoff_then_handed_back(test_clock: FakeClock, sleeps: Sleeps) -> None:
    with socket.socket() as probe:  # a loopback port with nothing listening on it
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = CcNewsClient.fixture(
        f"http://127.0.0.1:{port}",
        bucket=TokenBucket(clock=test_clock, sleep=sleeps),
        sleep=sleeps,
        rng=random.Random(7),  # noqa: S311 -- the client's seeded jitter, replayed
    )
    with client, pytest.raises(UpstreamUnavailableError, match="8 tries"), client.open("GET", "x"):
        pass
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    policy = BackoffPolicy()
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx(
        [rng.uniform(0.0, policy.ceiling(n)) for n in range(1, 8)]
    )


# ---- no socket left behind (M4c.10c deliverable 3; ADR-089) -------------------------------------------------------
# Nightly 50728372916 and 52224716014 failed on `ResourceWarning: unclosed <ssl.SSLSocket …>` at
# tests/network/nightly/test_known_item.py:38. These read each product path on the loopback archive under the socket
# guard (I-5): every response a read opens, retried or abandoned, is closed by the read, and a closed client leaves no
# socket for the collector. The leak was the callers' client, never closed (the last two tests).

READ_BODY = SEGMENTS  # a fixture WARC file of the archive fixture


def _recorded(client: CcNewsClient) -> list[httpx.Response]:
    """Every response the client's ``send`` returned, in order (an attribute on this one client only)."""
    opened: list[httpx.Response] = []
    send = client.http.send

    def recording(request: httpx.Request, **options: Any) -> httpx.Response:
        response = send(request, **options)
        opened.append(response)
        return response

    client.http.send = recording  # type: ignore[method-assign]
    return opened


def _unclosed_sockets(drop: Callable[[], None] = lambda: None) -> list[str]:
    """``drop`` the last references, collect, and return the ``ResourceWarning`` messages the collector raised."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        drop()
        gc.collect()
    return [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)]


def _entries() -> list[LocatorEntry]:
    records = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/mixed.warc.gz"]["records"]
    path = FILES["mixed.warc.gz"]
    return [LocatorEntry(path, r["offset"], r["length"], r["payload_sha256"]) for r in records
            if r["type"] == "response"][:3]  # fmt: skip


FAULTS = {  # the faults, the responses the read opens (a timed-out request returns none), and the backoffs
    "plain": ((), 1, 0),
    "a 503 then the 206": ((Fault(status=503),), 2, 1),
    "a body cut in the middle, then resumed": ((Fault(kill_after=3_000),), 2, 1),
    "a timeout, then the 206": ((Fault(delay_s=1.0),), 1, 1),
}


@pytest.mark.parametrize("case", FAULTS.values(), ids=FAULTS.keys())
def test_a_ranged_read_closes_every_response_it_opens_and_a_closed_client_leaves_no_socket(
    archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps, case: tuple[tuple[Fault, ...], int, int]
) -> None:
    """``CcNewsClient.open`` and ``_send`` (a retried status, a timeout), ``reader.read_range`` and ``_ranged_body``
    (a body that breaks and is resumed, ADR-049)."""
    faults, responses, backoffs = case
    _unclosed_sockets()  # an earlier test's garbage is not this one's
    archive.inject(READ_BODY, *faults)
    with make_client(archive, test_clock, sleeps, timeout=httpx.Timeout(0.3)) as client:
        opened = _recorded(client)
        assert len(read_range(client, READ_BODY, 100, 8_099)) == 8_000
        assert len(opened) == responses and all(r.is_closed for r in opened), [
            (r.status_code, r.is_closed) for r in opened
        ]
        assert len([w for w in sleeps.waits if w != 0.333334]) == backoffs  # the bucket's waits aside
    assert _unclosed_sockets() == []


def test_materialize_closes_every_response_and_a_closed_client_leaves_no_socket(
    archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps, tmp_path: Path
) -> None:
    """``locator.materialize``: one record read per entry, here with a 503 and a cut body on the way."""
    _unclosed_sockets()
    entries = _entries()
    archive.inject(entries[0].path, Fault(status=503), Fault.none(), Fault(kill_after=200))
    with make_client(archive, test_clock, sleeps) as client:
        opened = _recorded(client)
        assert materialize(client, CopyCache(tmp_path), entries) == [e.key for e in entries]
        assert len(opened) == len(entries) + 2 and all(r.is_closed for r in opened)
    assert _unclosed_sockets() == []


@pytest.mark.parametrize("faults", [f for f, _, _ in FAULTS.values()], ids=FAULTS.keys())
def test_a_client_left_open_after_a_read_leaves_its_pooled_socket_to_the_collector(
    archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps, faults: tuple[Fault, ...]
) -> None:
    """The nightly's warning, on loopback, on every path: every response is closed, but the client's pool keeps the
    connection, and a client that is never closed hands its socket to the collector (``test_known_item.py:38``)."""
    _unclosed_sockets()
    archive.inject(READ_BODY, *faults)
    holder = {"client": make_client(archive, test_clock, sleeps, timeout=httpx.Timeout(0.3))}
    read_range(holder["client"], READ_BODY, 100, 8_099)
    leaked = _unclosed_sockets(holder.clear)
    assert len(leaked) == 1 and leaked[0].startswith("unclosed <socket.socket"), leaked


def test_the_known_item_helper_closes_the_client_it_builds_and_leaves_no_socket(
    archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``materialized_articles`` owns its client's lifetime: closed on return and on an error."""
    _unclosed_sockets()
    built: list[CcNewsClient] = []

    def loopback(**options: Any) -> CcNewsClient:
        built.append(make_client(archive, test_clock, sleeps))
        return built[-1]

    monkeypatch.setattr(known_item, "client_from_env", loopback)
    found = known_item.materialized_articles(_entries(), CopyCache(tmp_path / "ok"))
    assert isinstance(found, list) and len(archive.requests()) == 3
    bad = [LocatorEntry(e.path, e.offset, e.length, "0" * 64) for e in _entries()[:1]]  # its digest fails
    with pytest.raises(LocatorMismatchError):
        known_item.materialized_articles(bad, CopyCache(tmp_path / "bad"))
    assert len(built) == 2 and all(c.http.is_closed for c in built)
    assert _unclosed_sockets(built.clear) == []


def _calls_of(tree: ast.AST, name: str) -> list[ast.Call]:
    """Calls of ``name`` itself or of an attribute so named (``known_item.client_from_env()``)."""
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and (getattr(n.func, "id", None) == name or getattr(n.func, "attr", None) == name)]  # fmt: skip


def _scopes(tree: ast.AST) -> list[ast.AST]:
    return [tree, *(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef))]


def _closes(tree: ast.AST, call: ast.Call) -> bool:
    """``call`` is a ``with`` item, or its value is bound to a name that a later ``with`` of the same function holds."""
    for node in ast.walk(tree):
        if isinstance(node, ast.With | ast.AsyncWith) and any(item.context_expr is call for item in node.items):
            return True
    scope = min((s for s in _scopes(tree) if any(n is call for n in ast.walk(s))),
                key=lambda s: len(list(ast.walk(s))))  # the innermost function holding the call  # fmt: skip
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and node.value is call and len(node.targets) == 1:
            target = node.targets[0]
            return isinstance(target, ast.Name) and any(
                isinstance(w, ast.With | ast.AsyncWith) and w.lineno > node.lineno
                and any(isinstance(i.context_expr, ast.Name) and i.context_expr.id == target.id for i in w.items)
                for w in ast.walk(scope)
            )  # fmt: skip
    return False


def test_the_caller_check_refuses_a_call_it_does_not_see_closed() -> None:
    """The check's own cases: an inline call, an attribute call, and a ``with`` of the name in another function."""
    leaks = {
        "inline": "def f():\n    g(client_from_env())\n",
        "attribute": "def f():\n    g(known_item.client_from_env())\n",
        "elsewhere": (
            "def f():\n    client = client_from_env()\n    g(client)\ndef h(client):\n    with client:\n        pass\n"
        ),
        "before": "def f(client):\n    with client:\n        pass\n    client = client_from_env()\n",
    }
    closes = {
        "with": "def f():\n    with client_from_env() as c:\n        g(c)\n",
        "bound": "def f():\n    client = client_from_env()\n    with client:\n        g(client)\n",
    }
    for name, source in {**leaks, **closes}.items():
        tree = ast.parse(source)
        (call,) = _calls_of(tree, "client_from_env")
        assert _closes(tree, call) is (name in closes), name


def test_every_caller_of_client_from_env_closes_the_client_it_builds() -> None:
    """The three callers of 2026-12-28 (the known-item test, the eval-replay materialize test, the fixture's
    ``select``) and every later one, read with ``ast``; ``eval/es_eval/replay.py``'s closes it with ``with client``."""
    files = sorted({*REPO_ROOT.glob("tests/**/*.py"), *REPO_ROOT.glob("eval/**/*.py")})
    found: dict[str, list[bool]] = {}
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls_of(tree, "client_from_env"):
            found.setdefault(path.relative_to(REPO_ROOT).as_posix(), []).append(_closes(tree, call))
    assert {"tests/support/known_item.py", "tests/network/eval_replay/test_materialize.py",
            "eval/es_eval/replay.py"} <= set(found), found  # fmt: skip
    assert all(all(v) for v in found.values()), found
