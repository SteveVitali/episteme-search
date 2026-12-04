"""The real Voyage client on the vendor-client pattern (M1.5 AC-1, AC-11; REQ-B2-26; spec Part 02 §2.10, Part 09 §9.7;
I-4, I-16).

The client is built under a test-only builder (``_client``): the real ``HttpVoyageClient`` over M0.5's pinned client
whose inner transport is an ``httpx.MockTransport``, so no socket is ever opened (I-5). The factory itself is refused
in test mode (``tests/unit/test_fakes_and_guard.py``).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import pytest

from es.config.prices import PricesError, load_prices, parse_prices
from es.vendors.client import build_vendor_http
from es.vendors.pinned import HostNotPinnedError, pinned_client
from es.vendors.voyage import (
    DIMENSION,
    HOST,
    INPUT_TYPE_QUERY,
    MODEL,
    RERANK_MODEL,
    VOYAGE,
    HttpVoyageClient,
    OptOutGate,
    VoyageBadRequestError,
    VoyageError,
    VoyageMalformedAnswerError,
    VoyageOptOutUnsetError,
    VoyageRateLimitedError,
    VoyageServerError,
    VoyageTimeoutError,
)
from es.worker.queue import PermanentJobError, RetryableJobError

ARGS: dict[str, Any] = {
    "model": MODEL,
    "input_type": "document",
    "output_dimension": DIMENSION,
    "output_dtype": "float",
}
RECORDED = datetime(2026, 1, 1, tzinfo=UTC)  # synthetic


def _vector(seed: int) -> list[float]:
    return [float((seed + i) % 7) / 7 for i in range(DIMENSION)]


class Vendor:
    """A mock Voyage: records each request that reached the transport and answers ``reply``."""

    def __init__(self, reply: Any = None) -> None:
        self.requests: list[httpx.Request] = []
        self.reply = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if callable(self.reply):
            result: httpx.Response = self.reply(request)
            return result
        if self.reply is not None:
            fixed: httpx.Response = self.reply
            return fixed
        body = json.loads(request.content)
        if request.url.path == "/v1/embeddings":
            data = [{"index": i, "embedding": _vector(i)} for i in reversed(range(len(body["input"])))]
            return httpx.Response(200, json={"data": data, "usage": {"total_tokens": 7 * len(body["input"])}})
        data = [{"index": i, "relevance_score": 1.0 / (i + 1)} for i in range(len(body["documents"]))]
        return httpx.Response(200, json={"data": data, "usage": {"total_tokens": 11}})


def _client(vendor: Vendor, gate: OptOutGate) -> HttpVoyageClient:
    """The test-only builder: the real client on the real pin, its inner transport a mock (no socket)."""
    return HttpVoyageClient(pinned_client(VOYAGE.pin, inner=httpx.MockTransport(vendor)), b"synthetic-key", gate)


def _open_gate() -> OptOutGate:
    gate = OptOutGate()
    gate.observe(RECORDED)
    return gate


def test_the_client_refuses_to_send_while_the_opt_out_is_unset() -> None:
    """AC-1: a closed gate refuses before any request reaches the transport, for embed and rerank alike."""
    vendor, gate = Vendor(), OptOutGate()
    client = _client(vendor, gate)
    with pytest.raises(VoyageOptOutUnsetError):
        client.embed(["text"], **ARGS)
    with pytest.raises(VoyageOptOutUnsetError):
        client.rerank("q", ["d"], model=RERANK_MODEL)
    assert vendor.requests == []
    assert isinstance(VoyageOptOutUnsetError(), RetryableJobError)


def test_the_gate_is_checked_before_every_request_not_cached() -> None:
    vendor, gate = Vendor(), _open_gate()
    client = _client(vendor, gate)
    client.embed(["one"], **ARGS)
    gate.observe(None)  # a reading that lost the key closes the gate again
    with pytest.raises(VoyageOptOutUnsetError):
        client.embed(["two"], **ARGS)
    assert len(vendor.requests) == 1


def test_embed_sends_the_documented_request_and_orders_vectors_by_index() -> None:
    vendor = Vendor()
    result = _client(vendor, _open_gate()).embed(["alpha", "beta"], **ARGS)
    (request,) = vendor.requests
    assert request.url == httpx.URL(f"https://{HOST}/v1/embeddings") and request.method == "POST"
    assert request.headers["authorization"] == "Bearer synthetic-key"
    assert json.loads(request.content) == {
        "input": ["alpha", "beta"], "model": MODEL, "input_type": "document", "output_dimension": DIMENSION,
        "output_dtype": "float", "truncation": True,
    }  # fmt: skip
    assert result.vectors == (tuple(_vector(0)), tuple(_vector(1))) and result.total_tokens == 14


def test_rerank_returns_scores_in_document_order_and_its_usage() -> None:
    vendor = Vendor()
    result = _client(vendor, _open_gate()).rerank("q", ["a", "b", "c"], model=RERANK_MODEL, timeout=1.0)
    assert result.scores == (1.0, 0.5, 1 / 3) and result.total_tokens == 11
    assert vendor.requests[0].url.path == "/v1/rerank"
    assert json.loads(vendor.requests[0].content)["model"] == RERANK_MODEL


@pytest.mark.parametrize(
    ("status", "error", "retryable"),
    [
        (429, VoyageRateLimitedError, True),
        (500, VoyageServerError, True),
        (503, VoyageServerError, True),
        (400, VoyageBadRequestError, False),
        (401, VoyageError, False),
        (403, VoyageError, False),
    ],
)
def test_statuses_map_to_the_error_classes(status: int, error: type[Exception], retryable: bool) -> None:
    client = _client(Vendor(httpx.Response(status, json={"detail": "vendor words never kept"})), _open_gate())
    with pytest.raises(error) as raised:
        client.embed(["text"], **ARGS)
    assert isinstance(raised.value, RetryableJobError if retryable else PermanentJobError)
    assert "vendor words" not in str(raised.value)  # no vendor or request text in an error (I-1)


@pytest.mark.parametrize(
    ("exc", "sent"),
    [(httpx.ReadTimeout("t"), True), (httpx.WriteTimeout("t"), True), (httpx.ConnectTimeout("t"), False)],
)
def test_a_timeout_records_whether_the_request_may_have_been_billed(exc: Exception, sent: bool) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        raise exc

    with pytest.raises(VoyageTimeoutError) as raised:
        _client(Vendor(reply), _open_gate()).embed(["text"], **ARGS, timeout=0.8)
    assert raised.value.sent is sent


@pytest.mark.parametrize(
    "body",
    [
        {"data": [], "usage": {"total_tokens": 1}},  # too few vectors
        {"data": [{"index": 0, "embedding": [0.0] * 3}], "usage": {"total_tokens": 1}},  # wrong dimension
        {"data": [{"index": 1, "embedding": _vector(0)}], "usage": {"total_tokens": 1}},  # index out of range
        {"data": [{"index": 0, "embedding": _vector(0)}]},  # no usage
        {"data": [{"index": 0, "embedding": _vector(0)}], "usage": {"total_tokens": -1}},
    ],
)
def test_a_malformed_answer_is_a_vendor_fault(body: dict[str, Any]) -> None:
    """A 2xx that does not cover the inputs is retried like a 5xx and carries its readable usage for metering."""
    with pytest.raises(VoyageMalformedAnswerError) as raised:
        _client(Vendor(httpx.Response(200, json=body)), _open_gate()).embed(["text"], **ARGS)
    assert isinstance(raised.value, VoyageServerError)
    usage = body.get("usage", {}).get("total_tokens")
    assert raised.value.tokens == (usage if isinstance(usage, int) and usage >= 0 else None)


def test_the_pin_refuses_any_other_host_and_a_redirect_is_not_followed() -> None:
    """I-16: the client is bound to api.voyageai.com; a redirect elsewhere is answered, never followed."""
    vendor = Vendor(httpx.Response(307, headers={"location": "https://elsewhere.example/v1/embeddings"}))
    client = _client(vendor, _open_gate())
    with pytest.raises(VoyageError):
        client.embed(["text"], **ARGS)
    assert len(vendor.requests) == 1
    http = pinned_client(VOYAGE.pin, inner=httpx.MockTransport(Vendor()))
    for url in ("https://elsewhere.example/v1/embeddings", f"http://{HOST}/v1/embeddings", f"https://{HOST}:8443/"):
        with pytest.raises(HostNotPinnedError):
            http.post(url, json={})


def test_the_pattern_refuses_before_reading_the_secret_in_test_mode(tmp_path: Path) -> None:
    """AC-11: the real-client rule runs first; the key is read only through the secret-file reader."""
    from es.config.settings import Settings
    from es.vendors.factory import RealClientRefusedError

    with pytest.raises(RealClientRefusedError):
        build_vendor_http(VOYAGE, Settings("postgresql://x@127.0.0.1/es", mode="production"), timeout=1.0)
    assert VOYAGE.secret == "es-voyage"  # noqa: S105 - a file name, not a secret
    assert VOYAGE.pin.describe() == f"https://{HOST}:443"


def test_the_query_input_type_constant() -> None:
    assert INPUT_TYPE_QUERY == "query"


# ---- config/prices.toml -----------------------------------------------------------------------------------------


def test_the_price_table_holds_the_voyage_rows_and_rounds_up() -> None:
    prices = load_prices()
    for model in (MODEL, RERANK_MODEL):
        row = prices.model(model)
        assert (row.provider, row.input) == ("voyage", Fraction(1, 50))  # $0.02 a million tokens, exactly
    row = prices.model(MODEL)
    assert [row.input_cost(n) for n in (0, 1, 50, 51, 100_000, 1_000_000)] == [0, 1, 1, 2, 2_000, 20_000]
    with pytest.raises(PricesError):
        prices.model("unknown-model")


@pytest.mark.parametrize(
    "data",
    [
        {"model": {}},  # no version
        {"version": 0, "model": {}},
        {"version": 1, "model": {"m": {"provider": "other", "input": 1}}},
        {"version": 1, "model": {"m": {"provider": "voyage", "input": -1}}},
        {"version": 1, "model": {"m": {"provider": "voyage", "input": "1"}}},
        {"version": 1, "model": {"m": {"provider": "voyage", "input": 1, "output": 2}}},
        {"version": 1, "model": {}, "extra": 1},
    ],
)
def test_a_malformed_price_table_is_refused(data: dict[str, Any]) -> None:
    with pytest.raises(PricesError):
        parse_prices(data)
