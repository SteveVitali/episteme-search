"""WH-1's wire and the retry ladder, pure (M4a.4; REQ-C5-10, REQ-C5-11, REQ-B1-32; spec Part 07 §7.5, Part 01
§1.12.5; I-12): §7.5's test vector through the header byte for byte, the overlap's two entries, the header set, and
the ladder on a fake clock with its jitter bounds, both ``Retry-After`` forms and the 24 h cap."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from uuid import UUID

import pytest

from es.clock import FakeClock
from es.config.brand import BRAND
from es.monitors import WEBHOOK_EVENTS
from es.monitors.deliveries import ATTEMPTS, LADDER, Decision, decide, parse_retry_after, retry_delay
from es.monitors.guarded import DELIVERY_HEADERS, SendResult
from es.monitors.secrets import secret_for, signing_secrets
from es.monitors.webhook import MATCHES, PING, MatchesBody, PingBody, encode, request_headers, signature_header
from tests.fakes.receiver import verify

# §7.5 "Test vector".
MASTER = bytes(32)
MONITOR = UUID("01a23267-e780-7a59-a3ff-0238e38acf3f")
SECRET_1 = "whs_qev50AUqFPvb9yZPZn90wvwS-NCIk2ye6_EKsp06J14"  # noqa: S105 -- §7.5's published test vector
SECRET_2 = "whs_yj88R5IGh5CeF44OmZxujStM3Tum2LOl6rP1wZ8Rkdo"  # noqa: S105 -- §7.5's published test vector
T = 1796142120  # 2026-12-01T16:22:00Z
BODY = (
    b'{"type":"monitor.ping","delivery_id":"dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87",'
    b'"monitor_id":"mon_01a23267-e780-7a59-a3ff-0238e38acf3f","created_at":"2026-12-01T16:22:00Z","resume_after":null}'
)
V1_1 = "4f19ad0a5b136ae170491274db6e9dba1f919a2449d1bb521e311fdd12f516b3"
V1_2 = "91064a00bf18668eeee8ec1e19524c0d631134244519dde8f423ddabcaf25fa8"
SENT = datetime(2026, 12, 1, 16, 22, tzinfo=UTC)


def test_the_test_vector_holds_byte_for_byte_through_the_body_and_the_header() -> None:
    body = encode(PingBody(delivery_id="dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87",
                           monitor_id="mon_01a23267-e780-7a59-a3ff-0238e38acf3f",
                           created_at=SENT, resume_after=None))  # fmt: skip
    assert len(BODY) == 192 and body == BODY
    assert (secret_for(MASTER, MONITOR, 1), secret_for(MASTER, MONITOR, 2)) == (SECRET_1, SECRET_2)
    assert signature_header([SECRET_1], T, BODY) == f"t={T},v1={V1_1}"
    assert signature_header([SECRET_2], T, BODY) == f"t={T},v1={V1_2}"


def test_inside_the_overlap_the_header_carries_both_entries_the_new_one_first() -> None:
    until = SENT + timedelta(hours=24)
    signing = signing_secrets(MASTER, MONITOR, 2, until, SENT)
    header = signature_header(signing, T, BODY)
    assert header == f"t={T},v1={V1_2},v1={V1_1}"
    assert verify(header, BODY, [SECRET_1], now=T) and verify(header, BODY, [SECRET_2], now=T)  # either side checks
    assert signature_header(signing_secrets(MASTER, MONITOR, 2, until, until), T, BODY) == f"t={T},v1={V1_2}"


def test_a_second_rotation_inside_the_overlap_signs_with_the_last_two_secrets_only() -> None:
    signing = signing_secrets(MASTER, MONITOR, 3, SENT + timedelta(hours=24), SENT)
    header = signature_header(signing, T, BODY)
    assert signing == [secret_for(MASTER, MONITOR, 3), SECRET_2] and header.count("v1=") == 2
    assert not verify(header, BODY, [SECRET_1], now=T)  # version 1 stopped at once (O1)
    with pytest.raises(ValueError, match="at least one secret"):
        signature_header([], T, BODY)


def test_a_receiver_rejects_a_stale_t_or_a_changed_body() -> None:
    header = signature_header([SECRET_1], T, BODY)
    assert verify(header, BODY, [SECRET_1], now=T + 300) and not verify(header, BODY, [SECRET_1], now=T + 301)
    assert not verify(header, BODY + b" ", [SECRET_1], now=T)


def test_the_header_set_is_exactly_section_1_12_5s() -> None:
    headers = request_headers(MATCHES, "dlv_x", "t=1,v1=00")
    assert {name.lower() for name in headers} == DELIVERY_HEADERS
    assert headers["User-Agent"] == f"episteme-search-webhooks/1 (+{BRAND.public_base_url}/docs/webhooks)"
    assert headers["Content-Type"] == "application/json" and headers["Episteme-Event"] == MATCHES
    assert WEBHOOK_EVENTS == (MATCHES, PING)


def test_no_body_has_a_member_for_q_or_name() -> None:
    for model in (MatchesBody, PingBody):
        assert not {"q", "name", "query"} & set(model.model_fields), model.__name__
    assert set(MatchesBody.model_fields) == {"type", "delivery_id", "monitor_id", "created_at", "matches",
                                             "resume_after", "notices"}  # fmt: skip
    assert set(PingBody.model_fields) == {"type", "delivery_id", "monitor_id", "created_at", "resume_after"}


# ---- the ladder ------------------------------------------------------------------------------------------------


class Edge(random.Random):
    """A generator that always draws one end of the jitter interval."""

    def __init__(self, end: str) -> None:
        super().__init__(0)
        self.end = end

    def uniform(self, a: float, b: float) -> float:
        return a if self.end == "low" else b


FAIL = SendResult("http_500", 500)
CLOCK = FakeClock(SENT)


def test_the_ladder_runs_on_a_fake_clock_within_its_jitter_bounds() -> None:
    """Attempts 1 to 6 at 0, 1 min, 10 min, 1 h, 4 h, 16 h, each ±20%; then dropped. About 21 h end to end."""
    rng = random.Random(7)  # noqa: S311 -- seeded jitter, replayed
    start, at = CLOCK.now(), CLOCK.now()
    schedule = [at]
    for attempt in range(1, ATTEMPTS):
        delay = retry_delay(attempt, FAIL, now=CLOCK.now(), rng=rng)
        assert LADDER[attempt] * 0.8 <= delay <= LADDER[attempt] * 1.2, attempt
        at = CLOCK.advance(delay)
        schedule.append(at)
    assert len(schedule) == ATTEMPTS
    assert timedelta(hours=16.9) <= schedule[-1] - start <= timedelta(hours=25.4)
    assert decide(ATTEMPTS, FAIL, now=CLOCK.now(), rng=rng) == Decision("dropped")
    assert [retry_delay(a, FAIL, now=SENT, rng=Edge("low")) for a in range(1, 6)] == [d * 0.8 for d in LADDER[1:]]
    assert [retry_delay(a, FAIL, now=SENT, rng=Edge("high")) for a in range(1, 6)] == [d * 1.2 for d in LADDER[1:]]
    draws = [retry_delay(1, FAIL, now=SENT, rng=rng) for _ in range(400)]
    assert min(draws) < timedelta(seconds=52) and max(draws) > timedelta(seconds=68)  # the whole interval is used


def test_decide_success_pending_and_dropped() -> None:
    rng = random.Random(1)  # noqa: S311 -- seeded jitter, replayed
    assert decide(1, SendResult(None, 204), now=SENT, rng=rng) == Decision("succeeded")
    assert decide(3, SendResult("redirect", 302), now=SENT, rng=rng).state == "pending"
    assert decide(ATTEMPTS, SendResult("timeout"), now=SENT, rng=rng) == Decision("dropped")
    with pytest.raises(ValueError, match="no next attempt"):
        retry_delay(ATTEMPTS, FAIL, now=SENT, rng=rng)


@pytest.mark.parametrize("status", [429, 503])
def test_retry_after_in_seconds_and_as_an_http_date_raises_the_delay(status: int) -> None:
    low = Edge("low")
    seconds = SendResult(f"http_{status}", status, "600")
    assert retry_delay(1, seconds, now=SENT, rng=low) == timedelta(minutes=10)  # max(48 s, 600 s)
    assert retry_delay(3, seconds, now=SENT, rng=low) == timedelta(hours=1) * 0.8  # the ladder is longer
    date = SendResult(f"http_{status}", status, format_datetime(SENT + timedelta(hours=2), usegmt=True))
    assert retry_delay(1, date, now=CLOCK.travel_to(SENT), rng=low) == timedelta(hours=2)
    assert retry_delay(1, date, now=SENT + timedelta(hours=3), rng=low) == timedelta(minutes=1) * 0.8  # in the past


def test_retry_after_is_capped_at_24_hours_and_an_unreadable_one_is_ignored() -> None:
    low = Edge("low")
    for far in ("999999999999999999999", "200000", format_datetime(SENT + timedelta(days=9), usegmt=True)):
        assert retry_delay(1, SendResult("http_429", 429, far), now=SENT, rng=low) == timedelta(hours=24), far
    for bad in ("soon", "-5", "1.5", "", "Mon, 99 Foo 2026 25:61:00 GMT", "٣٠"):
        assert parse_retry_after(bad, SENT) is None, bad
        assert retry_delay(1, SendResult("http_503", 503, bad), now=SENT, rng=low) == timedelta(minutes=1) * 0.8
    assert parse_retry_after(None, SENT) is None


def test_retry_after_counts_only_on_429_and_503() -> None:
    for status in (500, 410, 302):
        result = SendResult(f"http_{status}", status, "3600")
        assert retry_delay(1, result, now=SENT, rng=Edge("low")) == timedelta(minutes=1) * 0.8, status
