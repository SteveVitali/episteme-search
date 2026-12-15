"""The resuming body of a ranged read (M3.4b; ADR-049; spec Part 04 §4.3 "Rate" and "Backoff", §4.4; REQ-C3-02,
REQ-C3-03), over a scripted transport on the test clock: what a read asks for after its body breaks, the one count of
tries it has, and the answers it refuses."""

from __future__ import annotations

import itertools
import logging
import random
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from es.clock import FakeClock
from es.sources.ccnews.client import BackoffPolicy, CcNewsClient, TokenBucket, UpstreamUnavailableError
from es.sources.ccnews.reader import ObjectChangedError, ReadInterruptedError, UnexpectedResponseError, read_record
from es.worker.queue import PermanentJobError

T0 = datetime(2026, 2, 1, tzinfo=UTC)  # synthetic
PATH = "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131221012-00101.warc.gz"
DATA = random.Random(3).randbytes(2000)  # noqa: S311 -- the object's bytes, the same every run
ETAG = '"the-object"'
OFFSET, LENGTH = 100, 500
LAST = OFFSET + LENGTH - 1
RECORD = DATA[OFFSET : LAST + 1]


@dataclass(frozen=True)
class Answer:
    """One scripted answer. A 206 serves the range asked for and breaks with ``error`` after ``cut`` body bytes (None:
    whole). ``headers`` replaces a header, or leaves it out (None). ``refused`` fails before any header."""

    status: int = 206
    cut: int | None = None
    error: type[httpx.TransportError] = httpx.RemoteProtocolError
    headers: dict[str, str | None] = field(default_factory=dict)
    refused: bool = False


class Body(httpx.SyncByteStream):
    def __init__(self, data: bytes, answer: Answer) -> None:
        self.data, self.answer = data, answer
        self.read = self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        self.read = True
        sent = self.data if self.answer.cut is None else self.data[: self.answer.cut]
        for i in range(0, len(sent), 64):
            yield sent[i : i + 64]
        if self.answer.cut is not None:
            raise self.answer.error("the peer closed the connection")

    def close(self) -> None:
        self.closed = True


class Wire:
    """The scripted archive with its client: every wait advances one clock, and no request starts while an earlier
    response is open."""

    def __init__(self, *script: Answer) -> None:
        self.script = list(script)
        self.clock = FakeClock(T0)
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []
        self.bodies: list[Body] = []
        self.backoffs: list[float] = []
        self.tokens = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert all(body.closed for body in self.bodies), "an earlier response is still open"
        self.requests.append(request)
        self.times.append((self.clock.now() - T0).total_seconds())
        answer = self.script.pop(0) if self.script else Answer()
        if answer.refused:
            raise httpx.ConnectError("refused")
        first, last = (int(x) for x in request.headers["Range"].removeprefix("bytes=").split("-"))
        last = min(last, len(DATA) - 1)
        headers: dict[str, str | None] = {"ETag": ETAG, "Content-Range": f"bytes {first}-{last}/{len(DATA)}"}
        headers |= answer.headers
        body = Body(DATA[first : last + 1], answer)
        self.bodies.append(body)
        return httpx.Response(answer.status, headers={k: v for k, v in headers.items() if v is not None}, stream=body)

    def wait(self, seconds: float) -> None:
        self.clock.advance(timedelta(seconds=seconds))

    def client(self) -> CcNewsClient:
        wire = self

        class Bucket(TokenBucket):
            def acquire(self) -> None:
                super().acquire()
                wire.tokens += 1

        def back_off(seconds: float) -> None:
            assert all(body.closed for body in wire.bodies), "a broken response is open during the wait"
            wire.backoffs.append(seconds)
            wire.wait(seconds)

        http = httpx.Client(transport=httpx.MockTransport(self.handle), base_url="https://data.commoncrawl.org")
        rng = random.Random(7)  # noqa: S311 -- seeded jitter
        return CcNewsClient(http, bucket=Bucket(clock=self.clock, sleep=self.wait), sleep=back_off, rng=rng)

    def read(self, etag: str | None = None, length: int = LENGTH) -> bytes:
        return read_record(self.client(), PATH, OFFSET, length, etag)

    @property
    def ranges(self) -> list[str]:
        return [r.headers["Range"] for r in self.requests]


def _seeded_waits(n: int) -> list[float]:
    rng, policy = random.Random(7), BackoffPolicy()  # noqa: S311 -- the client's seeded jitter, replayed
    return [rng.uniform(0.0, policy.ceiling(i)) for i in range(1, n + 1)]


def _broken(*cuts: int) -> list[Answer]:
    return [Answer(cut=cut) for cut in cuts]


# ---- AC-1: dropped once --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("etag", [None, ETAG])
@pytest.mark.parametrize("error", [httpx.RemoteProtocolError, httpx.ReadTimeout])
@pytest.mark.parametrize("cut", [0, 1, 207, LENGTH - 1])
def test_a_body_broken_once_goes_on_from_the_bytes_it_holds(
    cut: int, error: type[httpx.TransportError], etag: str | None
) -> None:
    wire = Wire(Answer(cut=cut, error=error))
    assert wire.read(etag) == RECORD
    assert wire.ranges == [f"bytes={OFFSET}-{LAST}", f"bytes={OFFSET + cut}-{LAST}"]
    assert [r.headers.get("If-Range") for r in wire.requests] == [etag, ETAG]
    assert wire.backoffs == _seeded_waits(1) and all(body.closed for body in wire.bodies)


def test_a_body_broken_after_its_last_byte_needs_no_request(caplog: pytest.LogCaptureFixture) -> None:
    wire = Wire(Answer(cut=LENGTH))
    assert wire.read() == RECORD
    assert len(wire.requests) == 1 and wire.backoffs == [] and caplog.records == []


# ---- AC-2: dropped repeatedly --------------------------------------------------------------------------------------


def test_a_read_broken_seven_times_asks_each_time_only_for_what_is_missing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    cuts = [3, 0, 120, 64, 0, 200, 1]
    wire = Wire(*_broken(*cuts))
    assert wire.read() == RECORD
    held = list(itertools.accumulate(cuts))
    assert wire.ranges == [f"bytes={OFFSET + n}-{LAST}" for n in [0, *held]]
    assert wire.backoffs == _seeded_waits(7)
    assert wire.tokens == len(wire.requests) == 8
    assert all(b - a >= 1 / 3 for a, b in itertools.pairwise(wire.times))
    # One warning a resume: the path, the bytes held, the bytes missing and the tries used.
    assert [r.args for r in caplog.records] == [(PATH, n, LENGTH - n, i) for i, n in enumerate(held, start=1)]
    assert {(r.name, r.levelname) for r in caplog.records} == {("es.sources.ccnews.reader", "WARNING")}


def test_a_read_broken_at_every_try_is_interrupted_after_eight_requests() -> None:
    wire = Wire(*_broken(*[10] * 9))
    with pytest.raises(ReadInterruptedError, match="8 tries") as raised:
        wire.read()
    assert isinstance(raised.value.__cause__, httpx.RemoteProtocolError)
    assert wire.tokens == len(wire.requests) == 8 and all(body.closed for body in wire.bodies)
    assert len(wire.backoffs) == 7  # none after the last try
    assert all(w <= min(300.0, 2.0 * 2**i) for i, w in enumerate(wire.backoffs))
    assert all(b - a >= 1 / 3 for a, b in itertools.pairwise(wire.times))


# ---- AC-3: one count -----------------------------------------------------------------------------------------------

BUSY, BROKEN, REFUSED = Answer(503), Answer(cut=10), Answer(refused=True)


@pytest.mark.parametrize(
    ("script", "error"),
    [
        ([BUSY, BUSY, BROKEN, BUSY, REFUSED, BROKEN, BROKEN, BUSY], UpstreamUnavailableError),
        ([BUSY, BROKEN, BROKEN, BROKEN, BROKEN, BROKEN, BROKEN, REFUSED], UpstreamUnavailableError),
        ([BUSY, BUSY, BROKEN, BUSY, REFUSED, BUSY, BUSY, BROKEN], ReadInterruptedError),
    ],
)
def test_statuses_refusals_and_broken_bodies_share_eight_tries(
    script: Sequence[Answer], error: type[Exception]
) -> None:
    wire = Wire(*script)
    with pytest.raises(error, match="8 tries"):
        wire.read()
    assert len(wire.requests) == 8 and wire.backoffs == _seeded_waits(7)


def test_a_read_that_succeeds_at_its_eighth_try_is_whole_and_the_next_read_counts_from_zero() -> None:
    script = [BUSY, BROKEN, BUSY, BUSY, BROKEN, REFUSED, BROKEN]
    wire = Wire(*script, Answer(), *script)
    client = wire.client()
    assert [read_record(client, PATH, OFFSET, LENGTH) for _ in range(2)] == [RECORD, RECORD]
    assert len(wire.requests) == 16


# ---- AC-4: the object did not change -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        Answer(200),
        Answer(headers={"ETag": '"another-object"'}),
        Answer(headers={"Content-Range": f"bytes {OFFSET + 10}-{LAST}/{len(DATA) + 1}"}),
    ],
    ids=["200", "another ETag", "another length"],
)
@pytest.mark.parametrize("etag", [None, ETAG])
def test_a_continuation_from_a_changed_object_is_refused(answer: Answer, etag: str | None) -> None:
    wire = Wire(Answer(cut=10), answer)
    with pytest.raises(ObjectChangedError) as raised:
        wire.read(etag)
    assert isinstance(raised.value, PermanentJobError) and raised.value.code == "object_changed"
    assert len(wire.requests) == 2 and not wire.bodies[1].read and wire.bodies[1].closed


@pytest.mark.parametrize(
    "answer",
    [
        Answer(headers={"Content-Range": f"bytes {OFFSET}-{LAST}/{len(DATA)}"}),
        Answer(headers={"Content-Range": None}),
        Answer(headers={"Content-Range": f"bytes {OFFSET + 10}-{LAST}/*"}),
        Answer(headers={"Content-Range": f"bytes {OFFSET + 10}-{OFFSET}/{len(DATA)}"}),
        Answer(headers={"ETag": None}),
        Answer(headers={"ETag": f"W/{ETAG}"}),
        Answer(404),
        Answer(416),
    ],
    ids=["another start", "no range", "no total", "invalid range", "no ETag", "weak ETag", "404", "416"],
)
def test_a_continuation_that_does_not_show_it_is_the_rest_is_refused(answer: Answer) -> None:
    wire = Wire(Answer(cut=10), answer)
    with pytest.raises(UnexpectedResponseError):
        wire.read()
    assert len(wire.requests) == 2 and not wire.bodies[1].read and wire.bodies[1].closed


@pytest.mark.parametrize(
    ("headers", "etag"),
    [
        ({"ETag": None}, None),
        ({"ETag": f"W/{ETAG}"}, None),
        ({}, f"W/{ETAG}"),  # a caller's weak validator pins nothing either
        ({"ETag": '"another-object"'}, ETAG),  # the bytes held are not the caller's object
        ({"Content-Range": None}, ETAG),
        ({"Content-Range": f"bytes {OFFSET}-{LAST}/*"}, ETAG),
        ({"Content-Range": f"bytes {OFFSET + 1}-{LAST}/{len(DATA)}"}, ETAG),
    ],
    ids=["no ETag", "weak ETag", "weak caller's", "not the caller's", "no range", "no total", "another start"],
)
def test_a_read_whose_first_answer_pins_nothing_is_not_resumed(
    headers: dict[str, str | None], etag: str | None
) -> None:
    wire = Wire(Answer(cut=10, headers=headers))
    with pytest.raises(ReadInterruptedError):
        wire.read(etag)
    assert len(wire.requests) == 1 and wire.backoffs == [] and wire.bodies[0].closed


def test_the_callers_etag_pins_a_read_whose_first_answer_has_none() -> None:
    wire = Wire(Answer(cut=10, headers={"ETag": None}))
    assert wire.read(ETAG) == RECORD and wire.requests[1].headers["If-Range"] == ETAG


def test_a_clamped_range_broken_after_its_last_byte_is_short_with_no_further_request() -> None:
    wire = Wire(Answer(cut=len(DATA) - OFFSET))
    with pytest.raises(ReadInterruptedError, match="short range"):
        wire.read(length=len(DATA))
    assert len(wire.requests) == 1


def test_a_clamped_range_is_resumed_to_the_byte_the_server_announced() -> None:
    wire = Wire(Answer(cut=10))
    with pytest.raises(ReadInterruptedError, match="short range"):
        wire.read(length=len(DATA))
    assert wire.ranges[1] == f"bytes={OFFSET + 10}-{len(DATA) - 1}"


def test_a_body_that_ends_cleanly_but_short_is_not_resumed() -> None:
    class Short(Wire):
        def handle(self, request: httpx.Request) -> httpx.Response:
            response = super().handle(request)
            self.bodies[-1].data = self.bodies[-1].data[:-1]
            return response

    wire = Short()
    with pytest.raises(ReadInterruptedError, match="short range"):
        wire.read()
    assert len(wire.requests) == 1 and wire.backoffs == []
