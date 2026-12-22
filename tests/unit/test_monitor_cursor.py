"""EP-13's signed cursor and the monitor metrics' fixed names (M4a.2 AC5, AC7; REQ-C5-15, REQ-C5-17; spec Part 07
§7.7, §7.8; ADR-062)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.api.cursors import InvalidCursorError, KeysetCursor
from es.monitors import metrics
from es.monitors.cursor import LIFETIME_S, MatchCursor
from es.obs.metrics import MetricsRegistry

KEY = b"k" * 32
MONITOR = UUID("01a23267-e780-7a59-a3ff-0238e38acf3f")
NOW = 1_800_000_000


def raw(cursor: str) -> bytes:
    return base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))


def test_the_layout_is_sections_7_7s_table() -> None:
    cursor = MatchCursor(MONITOR, 4242, NOW).encode(KEY)
    data = raw(cursor)
    assert len(data) == 52 and len(cursor) == 70 and "=" not in cursor
    assert data[:4] == b"v1k:" and data[4:20] == MONITOR.bytes
    assert struct.unpack(">QQ", data[20:36]) == (4242, NOW)
    assert data[36:] == hmac.new(KEY, data[:36], hashlib.sha256).digest()[:16]
    assert MatchCursor.decode(KEY, cursor, monitor_id=MONITOR, now=NOW) == MatchCursor(MONITOR, 4242, NOW)


@given(seq=st.integers(0, 2**63 - 1), issued=st.integers(NOW - LIFETIME_S, NOW + 60))
def test_round_trip(seq: int, issued: int) -> None:
    cursor = MatchCursor(MONITOR, seq, issued).encode(KEY)
    assert MatchCursor.decode(KEY, cursor, monitor_id=MONITOR, now=NOW).match_seq == seq


@given(index=st.integers(0, 51), bit=st.integers(0, 7))
def test_any_flipped_bit_is_refused(index: int, bit: int) -> None:
    data = bytearray(raw(MatchCursor(MONITOR, 7, NOW).encode(KEY)))
    data[index] ^= 1 << bit
    forged = base64.urlsafe_b64encode(bytes(data)).decode().rstrip("=")
    with pytest.raises(InvalidCursorError):
        MatchCursor.decode(KEY, forged, monitor_id=MONITOR, now=NOW)


def test_age_monitor_key_length_and_kind() -> None:
    good = MatchCursor(MONITOR, 1, NOW - LIFETIME_S).encode(KEY)
    assert MatchCursor.decode(KEY, good, monitor_id=MONITOR, now=NOW).issued_at == NOW - LIFETIME_S
    refused = [
        MatchCursor(MONITOR, 1, NOW - LIFETIME_S - 1).encode(KEY),  # 30 days and a second
        MatchCursor(UUID(int=1), 1, NOW).encode(KEY),  # another monitor
        MatchCursor(MONITOR, 1, NOW).encode(b"rotated" * 5),  # cursor_key rotated
        good[:-1],
        good + "A",
        good.replace(good[10], "=" if good[10] != "=" else "A"),
        base64.urlsafe_b64encode(b"v1s:" + raw(good)[4:]).decode().rstrip("="),  # another prefix
        KeysetCursor(13, (1,), bytes(32)).encode(),  # an unsigned keyset cursor
        "",
    ]
    for cursor in refused:
        with pytest.raises(InvalidCursorError):
            MatchCursor.decode(KEY, cursor, monitor_id=MONITOR, now=NOW)


def test_delivery_outcomes_map_to_fixed_series() -> None:
    registry = MetricsRegistry()
    for outcome in metrics.DELIVERY_OUTCOMES:
        registry.declare(f"monitor_deliveries_{outcome}_total", "x")
    for outcome in ("succeeded", "timeout", "http_410", "http_404", "http_503", "http_302", "http_9x9", "cancelled"):
        metrics.delivery_outcome(outcome, registry)
    counted = {k.removeprefix("monitor_deliveries_").removesuffix("_total"): v
               for k, v in registry.snapshot().items() if v}  # fmt: skip
    assert counted == {"succeeded": 1, "failed_timeout": 1, "failed_http_410": 1, "failed_http_4xx": 1,
                       "failed_http_5xx": 1, "failed_http_other": 2, "cancelled": 1}  # fmt: skip
