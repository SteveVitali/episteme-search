"""The CC-NEWS adapter (``adapter_id = 1``): S1 to S4 behind the document-source port (spec Part 03 §3.12, Part 04
§4.2 to §4.7; REQ-C3-01, REQ-A3-29; ADR-009).

- **discover** is S1's pure half: it fetches the current and previous months' listings and returns one unit per file
  after the cursor ``{month, last_path}``, oldest first. Recording the files (``ingest_files`` and their jobs) stays
  the poller's (``es.sources.ccnews.poller``) and ``es-admin backfill seed``'s.
- **read** runs S2 → S3 → S4 over one file: each segment's captures go through the pre-filter, the allowlisted ones to
  the extractor in chunks, and the segment ends with a ``Checkpoint`` whose token resumes at the segment's
  ``resume_offset`` (``next_seq``; an observation's ``source_seq`` is its record offset). A token's ``etag`` that the
  object no longer carries is ``object_changed`` (§4.4).

The extractor is the ``extract`` service's client in production (``ExtractClient.extract``), or S4 in process in
tests; both return an ``ExtractBatch``. Nothing here writes a row.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.config.dedup import load_dedup_config
from es.domain.observation import Observation
from es.extract.client import ExtractBatch, ExtractClient
from es.ingest.canon import default_canonicalizer
from es.ingest.rights import OutletRights
from es.ingest.run import RecordReader, make_ingest_handler, make_reingest_handler
from es.ingest.write import Pipeline, read_outlets
from es.registry.hosts import HostMatcher, PrefilterOutcome, RegistryRowLike
from es.registry.loader import registry_loaded
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.poller import fetch_listings, listing_months, production_client
from es.sources.ccnews.prefilter import Prefilter
from es.sources.ccnews.reader import ObjectChangedError, ReaderLimits, SegmentReader, parse_member, read_record
from es.sources.ccnews.records import CCNEWS_ADAPTER_ID, Extracted, RecordInput, from_capture
from es.sources.port import Checkpoint, Discovered, Item, RecordPointer, WorkUnit, next_seq
from es.worker.queue import PermanentJobError, RetryableJobError

if TYPE_CHECKING:
    from es.worker.kinds import Handler

__all__ = [
    "CHUNK_RECORDS",
    "CcNewsSource",
    "Extractor",
    "RegistryMissingError",
    "ingest_file_handler",
    "month_of",
    "production_pipeline",
    "production_source",
    "reingest_record_handler",
    "single_record_reader",
    "unit_of",
]

type Extractor = Callable[[Sequence[RecordInput]], ExtractBatch]

CHUNK_RECORDS = 16  # captures a request to the extract service carries
DEFAULT_LIMITS = ReaderLimits()


def month_of(path: str) -> str:
    """``YYYY/MM`` of a CC-NEWS path (``crawl-data/CC-NEWS/YYYY/MM/…``)."""
    parts = path.split("/")
    return f"{parts[2]}/{parts[3]}"


def _ms(started: float) -> int:
    return round((time.process_time() - started) * 1000)


class CcNewsSource[R: RegistryRowLike]:
    adapter_id = CCNEWS_ADAPTER_ID

    def __init__(
        self,
        client: CcNewsClient,
        matcher: HostMatcher[R],
        extract: Extractor,
        *,
        clock: Clock = SYSTEM_CLOCK,
        limits: ReaderLimits = DEFAULT_LIMITS,
        chunk: int = CHUNK_RECORDS,
    ) -> None:
        self.client = client
        self.matcher = matcher
        self.extract = extract
        self.clock = clock
        self.limits = limits
        self.chunk = chunk

    def scopes(self) -> list[str]:
        return [""]

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered:
        listings = fetch_listings(self.client, listing_months(self.clock.now()), {})
        after = (cursor or {}).get("last_path", "")
        paths = sorted({p for listing in listings for p in listing.paths if p > after})
        units = [WorkUnit(self.adapter_id, scope, p, {"month": month_of(p), "last_path": p}, None) for p in paths]
        kept = units[:limit]
        next_cursor = kept[-1].cursor_after if kept else dict(cursor or {})
        return Discovered(kept, next_cursor, truncated=len(units) > limit)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        token = unit.resume_token or {}
        head = self.client.head(unit.unit_key)
        if token.get("etag") not in (None, head.etag):
            raise ObjectChangedError(unit.unit_key)
        reader = SegmentReader(self.client, unit.unit_key, head, resume_offset=next_seq(token), limits=self.limits,
                               cut_at=int(token.get("cut_at", 0)))  # fmt: skip
        while (segment := reader.next_segment()) is not None:
            prefilter = Prefilter(self.matcher)
            counts: Counter[str] = Counter()
            before = (reader.counters.responses, reader.counters.payload_too_large)
            pending: list[RecordInput] = []
            pointers: dict[int, RecordPointer] = {}
            vids: set[str] = set()
            started = time.process_time()
            for capture in segment:
                filter_started = time.process_time()
                outcome, row = prefilter.classify(capture)
                counts["cpu_filter_ms"] += _ms(filter_started)
                if outcome is PrefilterOutcome.ALLOWLISTED and row is not None:
                    pending.append(from_capture(capture, capture.offset))
                    pointers[capture.offset] = RecordPointer(capture.length, capture.record_id)
                if len(pending) >= self.chunk:
                    yield from self._extract(pending, counts, vids)
                    segment.admitted(len(pending))
                    pending = []
            if pending:
                yield from self._extract(pending, counts, vids)
            if len(vids) > 1:  # a rolling restart of the extract service mid-segment: read the segment again
                raise RetryableJobError(f"{unit.unit_key}: extraction_vid changed inside a segment")
            counts["cpu_stream_ms"] += max(0, _ms(started) - counts["cpu_filter_ms"])
            counts["captures"] += reader.counters.responses - before[0] + reader.counters.payload_too_large - before[1]
            counts["payload_too_large"] += reader.counters.payload_too_large - before[1]
            counts.update(prefilter.counters())
            yield Checkpoint(
                resume_token={"next_seq": segment.resume_offset, "etag": head.etag, "size": head.size_bytes},
                counters=_nonzero(counts),
                done=segment.eof,
                state_reason=segment.state_reason,
                extraction_vid=next(iter(vids), None),
                records=pointers,
            )

    def _extract(self, records: Sequence[RecordInput], counts: Counter[str], vids: set[str]) -> Iterator[Item]:
        batch = self.extract(records)
        vids.add(batch.extraction_vid)
        counts.update(batch.counters)
        for result in batch.results:
            if isinstance(result, Extracted):
                yield result.observation


def _nonzero(counts: Mapping[str, int]) -> dict[str, int]:
    return {k: int(v) for k, v in sorted(counts.items()) if v}


def unit_of(path: str) -> WorkUnit:
    """The unit of one listed file (its ``ingest_file`` job's payload path)."""
    return WorkUnit(CCNEWS_ADAPTER_ID, "", path, {"month": month_of(path), "last_path": path}, None)


class RegistryMissingError(PermanentJobError):
    """No registry version is stored (Part 02 §2.4 "The operator's load"; Q-110; ADR-088). The host match would find
    no outlet and every capture would be unlisted, so no file is read. Permanent, not retryable: a retry would only
    spend the job's attempts while the registry stays empty. The file's row is left as it was, for ``es-admin backfill
    reset`` to queue again once a version is loaded. Not a client refusal, so not in ``es.vendors.factory``'s sets:
    ``jobs-failed`` counts it."""

    code: ClassVar[str | None] = "registry_missing"


async def production_source(conn: psycopg.AsyncConnection[Any]) -> CcNewsSource[OutletRights]:
    """The production adapter: the real client (refused in test and drill modes), the stored outlets' host match and
    the sandboxed ``extract`` service (§4.6). With no registry version stored it raises ``RegistryMissingError``
    before it builds anything, so the job fails before ``run_unit`` reads the file's row."""
    if not await registry_loaded(conn):
        raise RegistryMissingError("no outlet registry version is stored")
    outlets = await read_outlets(conn)
    matcher = HostMatcher({domain: o.rights for domain, o in outlets.items()})
    return CcNewsSource(production_client(), matcher, ExtractClient().extract)


def production_pipeline() -> Pipeline:
    return Pipeline(default_canonicalizer(), load_dedup_config())


def ingest_file_handler() -> Handler:
    """The production ``ingest_file`` handler (§4.2: natural key the path; priority 10 live, 100 backfill)."""
    return make_ingest_handler(production_source, production_pipeline, unit_of)


def single_record_reader(client: CcNewsClient, extract: Extractor) -> RecordReader:
    """§4.11's single-record read for put-back: one gzip member by ``Range`` (S2), parsed, extracted (S4); the
    checkpoint carries the record's pointer and extraction version for P5."""

    def read(path: str, offset: int, length: int) -> tuple[Observation, Checkpoint] | None:
        capture = parse_member(path, offset, read_record(client, path, offset, length))
        if capture is None:
            return None
        batch = extract([from_capture(capture, capture.offset)])
        observed = [r.observation for r in batch.results if isinstance(r, Extracted)]
        if not observed:
            return None
        pointer = RecordPointer(capture.length, capture.record_id)
        return observed[0], Checkpoint({}, extraction_vid=batch.extraction_vid, records={capture.offset: pointer})

    return read


async def _production_reader(_conn: psycopg.AsyncConnection[Any]) -> RecordReader:
    return single_record_reader(production_client(), ExtractClient().extract)


def reingest_record_handler() -> Handler:
    """The production ``reingest_record`` handler (put-back; §3.8.1, §4.11)."""
    return make_reingest_handler(_production_reader, production_pipeline)
