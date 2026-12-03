"""The Voyage embedding client seam (spec Part 04 §4.12, Part 05 §5.3; REQ-C2-07; I-4).

``VoyageClient`` is what the embedding stage calls: one batch of document inputs in, one vector per input and the
batch's reported token usage out. Tests pass FakeVoyage (``tests/fakes/voyage.py``). The real client, with the opt-out
gate of Part 02 §2.10, its pacing, retries, 400 bisection, spend rows and budgets, is M1.5's (REQ-C3-15); until then
``voyage_client`` applies the real-client rule (``es.vendors.factory``) and refuses, so no real Voyage call can happen
in this build (I-4). The errors are the faults a client reports; the queue retries the retryable ones.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Protocol

from es.config.settings import Settings
from es.vendors.factory import RealClientRefusedError, require_real_client
from es.worker.queue import PermanentJobError, RetryableJobError

__all__ = [
    "DIMENSION",
    "INPUT_TYPE_DOCUMENT",
    "MODEL",
    "OUTPUT_DTYPE",
    "EmbedResult",
    "VoyageBadRequestError",
    "VoyageClient",
    "VoyageRateLimitedError",
    "VoyageServerError",
    "VoyageTimeoutError",
    "voyage_client",
]

MODEL = "voyage-4-lite"
DIMENSION = 1024
OUTPUT_DTYPE = "float"
INPUT_TYPE_DOCUMENT = "document"


@dataclass(frozen=True, slots=True)
class EmbedResult:
    """One vector per input, in input order, and the batch's reported usage (``total_tokens``)."""

    vectors: tuple[tuple[float, ...], ...]
    total_tokens: int


class VoyageClient(Protocol):
    def embed(
        self, texts: Sequence[str], *, model: str, input_type: str, output_dimension: int, output_dtype: str
    ) -> EmbedResult: ...


class VoyageTimeoutError(RetryableJobError):
    code: ClassVar[str | None] = "voyage_timeout"


class VoyageRateLimitedError(RetryableJobError):
    code: ClassVar[str | None] = "voyage_429"


class VoyageServerError(RetryableJobError):
    code: ClassVar[str | None] = "voyage_5xx"


class VoyageBadRequestError(PermanentJobError):
    """A batch answered 400. M1.5 bisects it (§4.12); until then the job fails and its documents wait."""

    code: ClassVar[str | None] = "voyage_400"


def voyage_client(settings: Settings) -> VoyageClient:
    """The production client. The real-client rule applies first; past it, the client itself is M1.5's, which also
    passes the ``es-voyage`` secret file (M1.2a's path convention) to the rule."""
    require_real_client(settings, service="voyage", secret_file=None)
    raise RealClientRefusedError("voyage: the real client and its opt-out gate are built at M1.5 (REQ-C3-15)")
