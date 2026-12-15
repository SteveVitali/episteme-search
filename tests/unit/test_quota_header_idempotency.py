"""Pure parts of M3.2 (REQ-B1-35, REQ-C6-23, REQ-B1-36, REQ-F2-09, REQ-F3-02's example; spec Part 01 §1.8,
§1.13.2, §1.13.3, Part 08 §8.7): the ``Episteme-Quota`` builder read by an independent RFC 9651 parser, §8.7's
``rate_minute`` arithmetic, §1.8's canonical JSON, scope hash and fingerprint, the stored response (webhook secret
nulled, cited documents collected) and EP-15's OpenAPI example."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from es.api.app import create_app
from es.config.quotas import load_quotas
from es.shell.admission import AdmissionContext
from es.shell.idempotency import StoredResponse, canonical_json, fingerprint, scope_hash, stored_outcome
from es.shell.limits import RATE_READING, RateReading, api_rate_limit
from es.shell.metering import METER, Charge, MeterState
from es.shell.quota_header import episteme_quota, snapshot_at_stream_open
from tests.support.structured_fields import parse_list

NOW = datetime(2026, 12, 15, 23, 59, 30, tzinfo=UTC)
FREE = load_quotas().plan("free")
DOC = UUID("01900000-0000-7000-8000-00000000d001")


def _ctx() -> AdmissionContext:
    return AdmissionContext("0" * 32, "GET", "/v1/sources", b"", {})


def _reading(ahead: timedelta) -> RateReading:
    return RateReading(NOW + ahead, NOW, 60, api_rate_limit(FREE))


@pytest.mark.parametrize(
    ("ahead_s", "remaining", "reset"),
    [(1, 9, 1), (5.5, 4, 6), (10, 0, 10), (0.2, 9, 1), (12, 0, 12)],  # free: T = 1 s, burst 10 (tau 9 s)
)
def test_rate_minute_follows_section_8_7(ahead_s: float, remaining: int, reset: int) -> None:
    """``remaining = max(0, floor((tau - (tat - now)) / T) + 1)``, ``reset = ceil(max(0, tat - now))``; at most 9 on
    free after a call; 0 when the bucket is past tau (a refusal)."""
    reading = _reading(timedelta(seconds=ahead_s))
    assert (reading.remaining(), reading.reset()) == (remaining, reset)


def test_the_header_is_an_rfc_9651_list_naming_rate_minute_then_the_touched_quotas() -> None:
    ctx = _ctx()
    assert episteme_quota(ctx) is None  # step 9 never ran: nothing metered the request
    ctx.extras[RATE_READING] = _reading(timedelta(seconds=1))
    state = MeterState(UUID(int=1), UUID(int=2), FREE, called_at=NOW, window_start=NOW.replace(hour=0, minute=0,
                                                                                                 second=0))  # fmt: skip
    state.used.update(search_daily=12, ask_daily=3)
    state.charges.append(Charge("search_daily", state.window_start))  # type: ignore[arg-type]
    state.rerank_bit = True
    ctx.extras[METER] = state
    header = episteme_quota(ctx)
    assert header is not None
    parsed = {item.value[1]: item.params for item in parse_list(header)}
    assert list(parsed) == ["rate_minute", "search_daily", "ask_daily", "rerank_daily"]
    assert parsed["rate_minute"] == {"limit": 60, "remaining": 9, "reset": 1}
    assert parsed["search_daily"] == {"limit": 500, "remaining": 488, "reset": 30}  # 30 s to 00:00Z
    assert parsed["ask_daily"] == {"limit": 3, "remaining": 0, "reset": 30}
    assert parsed["rerank_daily"] == {"limit": 250, "remaining": 0, "reset": 30}


def test_a_stream_keeps_the_header_of_its_open() -> None:
    """§1.13.3: an SSE response reflects the state when the stream opened, whatever is charged later in the turn."""
    ctx = _ctx()
    ctx.extras[RATE_READING] = _reading(timedelta(seconds=1))
    opened = snapshot_at_stream_open(ctx)
    ctx.extras[RATE_READING] = _reading(timedelta(seconds=9))
    assert episteme_quota(ctx) == opened and opened is not None and "remaining=9" in opened


@pytest.mark.parametrize("bad", ["a, ", "a;b=1,,c", "a;B=1", '"x', "a;b=1.12345", "é"])
def test_the_parser_refuses_malformed_lists(bad: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        parse_list(bad)


def test_canonical_json_scope_and_fingerprint_follow_section_1_8() -> None:
    """Sorted members, no insignificant whitespace, UTF-8; the scope is [endpoint, path parameters in template order,
    key]; the fingerprint is [body, Accept, Episteme-Api-Version], an empty body being {} and an absent header null."""
    assert canonical_json({"b": 1, "a": ["é", None]}) == '{"a":["é",null],"b":1}'.encode()
    template = "/v1/monitors/{monitor_id}/secret/{other}"
    expected = hashlib.sha256(b'[14,["mon_x","y"],"k"]').digest()
    assert scope_hash(14, template, {"other": "y", "monitor_id": "mon_x"}, "k") == expected
    assert scope_hash(14, template, {"other": "y", "monitor_id": "mon_x"}, "k2") != expected
    assert fingerprint(b"", None, None) == hashlib.sha256(b"[{},null,null]").digest()
    assert fingerprint(b'{"b": 1, "a": 2}', "application/json", None) == fingerprint(
        b'{"a":2,"b":1}', "application/json", None)  # fmt: skip
    assert fingerprint(b"{}", "text/event-stream", None) != fingerprint(b"{}", None, None)
    assert fingerprint(b"{}", None, "2026-12-03") != fingerprint(b"{}", None, None)


def test_stored_outcomes_are_2xx_400_404_and_422() -> None:
    assert [s for s in (200, 201, 204, 400, 401, 403, 404, 409, 422, 429, 500, 503) if stored_outcome(s)] == [
        200, 201, 204, 400, 404, 422]  # fmt: skip


def test_a_stored_response_never_holds_a_webhook_secret_and_lists_the_documents_it_cites() -> None:
    body = (b'{"data":{"monitor_id":"mon_1","webhook_secret":"whsec_canary","nested":[{"webhook_secret":"s2"}],'
            b'"cites":"doc_' + str(DOC).encode() + b'"}}')  # fmt: skip
    stored = StoredResponse.build(201, "application/json", body, location="/v1/monitors/mon_1", secret_version=4)
    assert stored.body is not None and b"whsec_canary" not in stored.body and b"s2" not in stored.body
    assert stored.had_secret and stored.secret_version == 4 and stored.document_ids == (DOC,)
    assert StoredResponse.decode(stored.encode()) == stored
    events = StoredResponse.build(200, "text/event-stream", None, events=["event: a\ndata: {}\n\n", "event: done\n"])
    assert StoredResponse.decode(events.encode()).events == ("event: a\ndata: {}\n\n", "event: done\n")


def test_ep15s_openapi_example_shows_ask_3_and_summaries_10() -> None:
    """REQ-F3-02's example clause (owner M3.1, discharged here; AC10): the API example shows Ask 3 and summaries 10."""
    doc = create_app().openapi()
    ref = doc["paths"]["/v1/usage"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    [example] = doc["components"]["schemas"][ref.rsplit("/", 1)[-1]]["examples"]
    limits = {q["quota"]: q["limit"] for q in example["data"]["quotas"]}
    assert limits["ask_daily"] == 3 and limits["summary_daily"] == 10
    assert limits == {q: FREE.integer(q) for q in limits}  # the example agrees with config/quotas.toml
