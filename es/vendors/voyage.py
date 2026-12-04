"""The Voyage client (spec Part 02 §2.10, Part 04 §4.12, Part 05 §5.3, §5.11, Part 09 §9.7; REQ-B2-26, REQ-C2-07; I-4,
I-16).

``VoyageClient`` is the seam every Voyage stage calls: document and query embeddings (``embed``) and rerank
(``rerank``, used from M1.6a). Tests pass FakeVoyage (``tests/fakes/voyage.py``); production builds
``HttpVoyageClient`` through ``voyage_client``, on the vendor-client pattern (``es.vendors.client``): the real-client
rule, the ``es-voyage`` secret file, and a client pinned to ``api.voyageai.com``.

**The opt-out gate (§2.10, Q-41).** ``policy_config.voyage_training_opt_out_at`` is unset until the operator records
it (H3). Each stage reads the key in its own short read before a call (§5.1.3 step 2; the embed job's read) and hands
the reading to the process's ``OptOutGate``; the real client checks the gate before **every** request and refuses
(``VoyageOptOutUnsetError``) while it holds no date, so a client built before the operator acts, or fed a reading
that lost the key, never sends. A gate starts closed. The fake has no gate (§4.12): the stages check the reading
themselves as well, so a fake-backed test sees the same refusals.

**Errors.** A timeout, a 429 and a 5xx are retryable (the worker's §4.12 retries, then the queue's); a 400 is the
embed stage's bisection signal; any other answer is permanent. None carries vendor or request text (I-1).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Protocol

import httpx

from es.config.settings import Settings
from es.vendors.client import VendorErrors, VendorSpec, VendorTimeoutError, build_vendor_http, send
from es.vendors.pinned import HostPin
from es.worker.queue import PermanentJobError, RetryableJobError

__all__ = [
    "DIMENSION",
    "HOST",
    "INPUT_TYPE_DOCUMENT",
    "INPUT_TYPE_QUERY",
    "MODEL",
    "OUTPUT_DTYPE",
    "RERANK_MODEL",
    "VOYAGE",
    "EmbedResult",
    "HttpVoyageClient",
    "OptOutGate",
    "RerankResult",
    "VoyageBadRequestError",
    "VoyageClient",
    "VoyageError",
    "VoyageMalformedAnswerError",
    "VoyageOptOutUnsetError",
    "VoyageRateLimitedError",
    "VoyageServerError",
    "VoyageTimeoutError",
    "voyage_client",
]

MODEL = "voyage-4-lite"
RERANK_MODEL = "rerank-3-lite"
DIMENSION = 1024
OUTPUT_DTYPE = "float"
INPUT_TYPE_DOCUMENT = "document"
INPUT_TYPE_QUERY = "query"
HOST = "api.voyageai.com"
VOYAGE = VendorSpec("voyage", HostPin.https("voyage", [HOST]), "es-voyage")
_BASE_URL = f"https://{HOST}/v1/"
_DEFAULT_TIMEOUT = 30.0  # §4.12: "30 s timeouts"; the query path passes its 0.8 s deadline per call


@dataclass(frozen=True, slots=True)
class EmbedResult:
    """One vector per input, in input order, and the batch's reported usage (``total_tokens``)."""

    vectors: tuple[tuple[float, ...], ...]
    total_tokens: int


@dataclass(frozen=True, slots=True)
class RerankResult:
    """One relevance score per document, in document order, and the call's reported usage."""

    scores: tuple[float, ...]
    total_tokens: int


class VoyageClient(Protocol):
    def embed(
        self,
        texts: Sequence[str],
        *,
        model: str,
        input_type: str,
        output_dimension: int,
        output_dtype: str,
        timeout: float | None = None,
    ) -> EmbedResult: ...

    def rerank(
        self, query: str, documents: Sequence[str], *, model: str, timeout: float | None = None
    ) -> RerankResult: ...


class VoyageTimeoutError(VendorTimeoutError, RetryableJobError):
    code: ClassVar[str | None] = "voyage_timeout"


class VoyageRateLimitedError(RetryableJobError):
    code: ClassVar[str | None] = "voyage_429"


class VoyageServerError(RetryableJobError):
    code: ClassVar[str | None] = "voyage_5xx"


class VoyageMalformedAnswerError(VoyageServerError):
    """A 2xx whose body does not cover every input (count, index, dimension or usage). Voyage did the work, so the
    call is metered (§3.9.2 "Every Voyage call writes its row"): ``tokens`` is the reported usage when it was readable,
    else None and the caller records the call ``orphaned`` at its estimate (§5.11.2, the ledger errs high)."""

    code: ClassVar[str | None] = "voyage_malformed"

    def __init__(self, tokens: int | None = None) -> None:
        super().__init__()
        self.tokens = tokens


class VoyageBadRequestError(PermanentJobError):
    """A batch answered 400: the embed stage bisects it (§4.12)."""

    code: ClassVar[str | None] = "voyage_400"


class VoyageError(PermanentJobError):
    """Any other non-2xx answer (an unaccepted key, a refused account): no retry fixes it."""

    code: ClassVar[str | None] = "voyage_error"


class VoyageOptOutUnsetError(RetryableJobError):
    """``voyage_training_opt_out_at`` is unset: no Voyage request may be sent (§2.10)."""

    code: ClassVar[str | None] = "voyage_opt_out_unset"


_ERRORS = VendorErrors(
    timeout=VoyageTimeoutError,
    rate_limited=VoyageRateLimitedError,
    server=VoyageServerError,
    bad_request=VoyageBadRequestError,
    other=VoyageError,
)


class OptOutGate:
    """The process's last reading of ``voyage_training_opt_out_at``; closed until a reading holds a date."""

    def __init__(self) -> None:
        self._recorded_at: datetime | None = None

    def observe(self, recorded_at: datetime | None) -> None:
        """Take a fresh reading from the database (None: the key is unset, and the gate closes)."""
        self._recorded_at = recorded_at

    @property
    def recorded_at(self) -> datetime | None:
        return self._recorded_at

    def check(self) -> None:
        if self._recorded_at is None:
            raise VoyageOptOutUnsetError()


class HttpVoyageClient:
    """The real client: one HTTPS request per call to the pinned host, after the opt-out gate. No retries of its own
    (the embed stage retries; the request path never does, §5.11.3)."""

    def __init__(self, http: httpx.Client, api_key: bytes, gate: OptOutGate) -> None:
        self._http = http
        self._auth = {"Authorization": "Bearer " + api_key.decode("ascii")}
        self._gate = gate

    def _post(self, path: str, body: dict[str, Any], timeout: float | None) -> dict[str, Any]:
        self._gate.check()  # before every request (§2.10): never a cached verdict
        return send(self._http, _ERRORS, _BASE_URL + path, json=body, headers=self._auth, timeout=timeout)

    def embed(
        self,
        texts: Sequence[str],
        *,
        model: str,
        input_type: str,
        output_dimension: int,
        output_dtype: str,
        timeout: float | None = None,
    ) -> EmbedResult:
        body = {
            "input": list(texts),
            "model": model,
            "input_type": input_type,
            "output_dimension": output_dimension,
            "output_dtype": output_dtype,
            "truncation": True,  # §5.3.2 step 4: a backstop; the input is cut at 512 tokens before the call
        }
        answer = self._post("embeddings", body, timeout)
        tokens = _tokens(answer)
        rows = _indexed(answer, len(texts), tokens)
        try:
            vectors = tuple(tuple(float(x) for x in row["embedding"]) for row in rows)
        except KeyError, TypeError, ValueError:
            raise VoyageMalformedAnswerError(tokens) from None
        if any(len(v) != output_dimension for v in vectors):
            raise VoyageMalformedAnswerError(tokens)
        return EmbedResult(vectors, _checked(tokens))

    def rerank(self, query: str, documents: Sequence[str], *, model: str, timeout: float | None = None) -> RerankResult:
        body = {"query": query, "documents": list(documents), "model": model, "truncation": True}
        answer = self._post("rerank", body, timeout)
        tokens = _tokens(answer)
        rows = _indexed(answer, len(documents), tokens)
        try:
            scores = tuple(float(row["relevance_score"]) for row in rows)
        except KeyError, TypeError, ValueError:
            raise VoyageMalformedAnswerError(tokens) from None
        return RerankResult(scores, _checked(tokens))

    def close(self) -> None:
        self._http.close()


def _indexed(answer: dict[str, Any], expected: int, tokens: int | None) -> list[dict[str, Any]]:
    """``answer["data"]`` in input order; an answer that does not cover every input once is a vendor fault, metered."""
    data = answer.get("data")
    if not isinstance(data, list) or len(data) != expected:
        raise VoyageMalformedAnswerError(tokens)
    try:
        rows = sorted(data, key=lambda row: int(row["index"]))
    except KeyError, TypeError, ValueError, AttributeError:
        raise VoyageMalformedAnswerError(tokens) from None
    if [int(row["index"]) for row in rows] != list(range(expected)):
        raise VoyageMalformedAnswerError(tokens)
    return rows


def _tokens(answer: dict[str, Any]) -> int | None:
    """The reported ``usage.total_tokens``, or None when it is not a whole number."""
    usage = answer.get("usage")
    tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
        return None
    return tokens


def _checked(tokens: int | None) -> int:
    if tokens is None:
        raise VoyageMalformedAnswerError(None)
    return tokens


def voyage_client(settings: Settings, gate: OptOutGate) -> HttpVoyageClient:
    """The production client, or a refusal: the real-client rule (no real client in ``test`` or ``drill``, nor
    without the ``es-voyage`` file), then the key, then the pinned client."""
    http, key = build_vendor_http(VOYAGE, settings, timeout=_DEFAULT_TIMEOUT)
    return HttpVoyageClient(http, key, gate)
