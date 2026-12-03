"""The worker side of the ``extract`` socket (spec Part 04 §4.6 "Sandbox"; REQ-C3-09; ADR-007).

``ExtractClient.extract`` sends one batch of response records and returns one result per record, in order: an
``Extracted`` (the observation and its ``extraction_vid``) or a ``Skipped`` (``parse_fail``, or ``extract_error`` with
the record's offset). It trusts nothing in a result beyond its types and bounds (``protocol.decode_result``): a
result outside them counts as that record's ``extract_error``. An unreachable socket, or a service that answers
outside the protocol, raises ``ExtractUnavailable``: the batch fails and the queue retries it (§4.6).

The batch's counters are §4.13's names: ``parse_fail``, ``extract_error``, ``guard_fail``, ``cpu_extract_ms`` and
``cpu_guard_ms``; M0.8's batch adds them to ``ingest_files.counters``. ``register_extraction_vid`` gives the batch's
vid its ``pipeline_versions`` id (component ``extraction``), the value P5 writes to ``documents.extraction_vid``.
Nothing here imports ``lxml`` or ``trafilatura``, and no body text is logged.
"""

from __future__ import annotations

import logging
import socket
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from es.db.versions import ensure_version
from es.extract import protocol
from es.extract.sandbox import CPU_SECONDS_PER_RECORD
from es.extract.service import DEFAULT_SOCKET
from es.sources.ccnews.records import Extracted, RecordInput, Skipped

__all__ = [
    "COUNTERS",
    "EXTRACTION_COMPONENT",
    "PER_RECORD_SECONDS",
    "ExtractBatch",
    "ExtractClient",
    "ExtractUnavailable",
    "register_extraction_vid",
]

COUNTERS = ("parse_fail", "extract_error", "guard_fail", "cpu_extract_ms", "cpu_guard_ms")
EXTRACTION_COMPONENT = "extraction"  # pipeline_versions.component behind documents.extraction_vid
log = logging.getLogger("es.extract.client")


async def register_extraction_vid(conn: psycopg.AsyncConnection[Any], extraction_vid: str) -> int:
    """The ``pipeline_versions`` id of ``extraction_vid`` (§3.2.1 "Versions"; M0.4's helper): inserted on first use,
    never edited. The vid is the one the service's child reported, so a new trafilatura version or parameter set
    registers a new row rather than relabelling the old one."""
    return await ensure_version(conn, EXTRACTION_COMPONENT, extraction_vid)


class ExtractUnavailable(Exception):
    """The service could not be reached or did not answer within the protocol: the batch fails and is retried."""


@dataclass
class ExtractBatch:
    """One batch's results, in record order, the vid they were extracted with, and the batch's counters."""

    extraction_vid: str
    results: list[Extracted | Skipped]
    counters: Counter[str] = field(default_factory=Counter)


# The worst a record can take in the service: two children (the retry) each started and ended by the wall-clock bound
# (3 x 10 CPU-seconds + 10 s), with a margin for the starts. A batch's wait scales with it, so a batch of hangs still
# completes rather than timing out and being retried for ever (ADR-007).
PER_RECORD_SECONDS = 2 * (3 * CPU_SECONDS_PER_RECORD + 10) + 20


class ExtractClient:
    def __init__(
        self,
        socket_path: Path = DEFAULT_SOCKET,
        *,
        timeout_seconds: float = 60.0,
        per_record_seconds: float = PER_RECORD_SECONDS,
    ) -> None:
        self.socket_path = socket_path
        self.timeout_seconds = timeout_seconds
        self.per_record_seconds = per_record_seconds

    def batch_timeout(self, records: int) -> float:
        """How long a batch of ``records`` may take before the service counts as unavailable."""
        return self.timeout_seconds + self.per_record_seconds * records

    def extract(self, records: Sequence[RecordInput]) -> ExtractBatch:
        if not records:
            raise ValueError("an empty batch")
        if len(records) > protocol.MAX_BATCH_RECORDS:
            raise ValueError(f"more than {protocol.MAX_BATCH_RECORDS} records in one batch")
        if sum(len(r.payload) for r in records) > protocol.MAX_BATCH_PAYLOAD_BYTES:
            raise ValueError("a batch over its payload bound")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(self.batch_timeout(len(records)))
                conn.connect(str(self.socket_path))
                with conn.makefile("wb") as wfile, conn.makefile("rb") as rfile:
                    request = {"v": protocol.PROTOCOL_VERSION, "records": [protocol.record_header(r) for r in records]}
                    protocol.write_json(wfile, request)
                    for record in records:
                        protocol.write_frame(wfile, record.payload)
                    wfile.flush()
                    response = protocol.read_json(rfile)
        except (OSError, EOFError, protocol.ProtocolError) as e:
            raise ExtractUnavailable(f"extract at {self.socket_path}: {type(e).__name__}: {e}") from e
        return self._decode(response, records)

    def _decode(self, response: dict[str, object], records: Sequence[RecordInput]) -> ExtractBatch:
        vid, results = response.get("extraction_vid"), response.get("results")
        if "error" in response or not isinstance(vid, str) or not vid or not isinstance(results, list):
            raise ExtractUnavailable(f"extract refused the batch: {str(response.get('error'))[:200]}")
        if len(results) != len(records):
            raise ExtractUnavailable("extract answered for another number of records")
        batch = ExtractBatch(vid, [], Counter(dict.fromkeys(COUNTERS, 0)))
        for value, record in zip(results, records, strict=True):
            try:
                result = protocol.decode_result(value, record, vid)
            except protocol.ProtocolError as e:
                log.warning("extract_error at %s offset %d: %s", record.path, record.offset, e)
                result = Skipped("extract_error", record.offset)
            batch.results.append(result)
            if isinstance(result, Skipped):
                batch.counters[result.reason] += 1
            else:
                batch.counters["guard_fail"] += int(result.guard_failed)
                batch.counters["cpu_extract_ms"] += result.cpu_extract_ms
                batch.counters["cpu_guard_ms"] += result.cpu_guard_ms
        return batch
