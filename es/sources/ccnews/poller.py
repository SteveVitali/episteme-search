"""S1, the poller (spec Part 04 §4.3; REQ-A1-01, REQ-C3-02): the ``ccnews_list`` job, hourly at :20 UTC.

It fetches the ``warc.paths.gz`` listings of the current and the previous UTC month as conditional GETs and keeps
each accepted line: ``^crawl-data/CC-NEWS/\\d{4}/\\d{2}/CC-NEWS-\\d{14}-\\d{5}\\.warc\\.gz$``, in the listing's own
month. Any other line is counted and ignored. A listing over 5 MB is refused. Each new path is inserted with
``ON CONFLICT (path) DO NOTHING RETURNING file_id``, and each returned row enqueues one ``ingest_file`` job (natural key
the WARC path, priority 10) in the same transaction. Sequence numbers are never used to detect a gap.

The conditional GETs' validators (``ETag``, ``Last-Modified``) are kept per month in ``instance_state`` (volatile
state, Part 03 §3.2), written in the transaction that records that listing's paths, so a 304 never hides a path that
was not recorded. Losing them costs one full GET.

Listings are the only discovery (I-14): no file name is guessed and no cloud-vendor API is used.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import logging
import re
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

import psycopg
from psycopg.types.json import Jsonb

from es.clock import SYSTEM_CLOCK, Clock
from es.config.settings import Settings
from es.ingest import freshness
from es.sources.ccnews.client import CcNewsClient, client_from_settings
from es.worker.queue import LockStage, PermanentJobError, RetryableJobError, enqueue

if TYPE_CHECKING:
    from es.worker.kinds import Handler
    from es.worker.worker import JobContext

__all__ = [
    "INGEST_FILE",
    "LISTING_MAX_BYTES",
    "WARC_PATH",
    "Listing",
    "ListingTooLargeError",
    "Month",
    "PollResult",
    "accepted",
    "fetch_listings",
    "listing_months",
    "make_handler",
    "parse_listing",
    "production_client",
    "record_listings",
]

log = logging.getLogger("es.sources.ccnews")

ADAPTER_ID = 1
INGEST_FILE = "ingest_file"
LIVE_PRIORITY = 10
LISTING_MAX_BYTES = 5_000_000
WARC_PATH = re.compile(r"crawl-data/CC-NEWS/([0-9]{4})/([0-9]{2})/CC-NEWS-[0-9]{14}-[0-9]{5}\.warc\.gz")

type AsyncConn = psycopg.AsyncConnection[Any]


class ListingTooLargeError(PermanentJobError):
    """A listing over 5 MB (compressed or as text) is refused; nothing of it is recorded."""

    code: ClassVar[str | None] = "listing_too_large"


class ListingUnavailableError(RetryableJobError):
    """A listing answered a status other than 200, 304 or 404."""

    code: ClassVar[str | None] = "listing_unavailable"


@dataclass(frozen=True, order=True)
class Month:
    year: int
    month: int

    @property
    def listing_path(self) -> str:
        return f"crawl-data/CC-NEWS/{self.year:04d}/{self.month:02d}/warc.paths.gz"

    @property
    def state_key(self) -> str:
        return f"ccnews_listing:{self.year:04d}/{self.month:02d}"

    def previous(self) -> Month:
        return Month(self.year - 1, 12) if self.month == 1 else Month(self.year, self.month - 1)


def listing_months(now: datetime) -> tuple[Month, Month]:
    """The previous and the current UTC month, in that order."""
    if now.utcoffset() is None:
        raise ValueError("listing_months needs a timezone-aware instant")
    utc = now.astimezone(UTC)
    current = Month(utc.year, utc.month)
    return current.previous(), current


def accepted(line: str, month: Month) -> bool:
    """§4.3's accepted-line rule, in the listing's own month."""
    match = WARC_PATH.fullmatch(line)
    return match is not None and (int(match[1]), int(match[2])) == (month.year, month.month)


@dataclass
class Listing:
    """One month's listing as fetched: its accepted paths and its bad-line count; ``None`` paths for a 304."""

    month: Month
    status: int
    paths: list[str] = field(default_factory=list)
    bad_lines: int = 0
    etag: str | None = None
    last_modified: str | None = None

    @property
    def changed(self) -> bool:
        return self.status == 200


def _gunzip_bounded(data: bytes, limit: int) -> bytes:
    out = io.BytesIO()
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            while chunk := stream.read(65536):
                out.write(chunk)
                if out.tell() > limit:
                    raise ListingTooLargeError(f"over {limit} bytes as text")
    except (OSError, EOFError, zlib.error) as exc:
        raise ListingUnavailableError("listing does not decompress") from exc
    return out.getvalue()


def parse_listing(month: Month, data: bytes, limit: int = LISTING_MAX_BYTES) -> tuple[list[str], int]:
    """The accepted paths in listing order, and the count of other non-empty lines. A line is matched as it stands
    (only its line ending is removed): a padded or otherwise altered line is a bad line, never repaired."""
    text = _gunzip_bounded(data, limit).decode("utf-8", errors="replace")
    paths: list[str] = []
    bad = 0
    for line in text.splitlines():
        if not line:
            continue
        if accepted(line, month):
            paths.append(line)
        else:
            bad += 1
    return paths, bad


def _fetch(client: CcNewsClient, month: Month, validators: dict[str, str], limit: int) -> Listing:
    headers: dict[str, str] = {}
    if etag := validators.get("etag"):
        headers["If-None-Match"] = etag
    if last_modified := validators.get("last_modified"):
        headers["If-Modified-Since"] = last_modified
    with client.open("GET", month.listing_path, headers) as response:
        if response.status_code in (304, 404):  # unchanged; or no listing yet for a new month
            return Listing(month, response.status_code)
        if response.status_code != 200:
            raise ListingUnavailableError(f"{month.listing_path}: {response.status_code}")
        declared = response.headers.get("Content-Length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            raise ListingTooLargeError(f"{month.listing_path}: {declared} bytes")
        body = bytearray()
        for chunk in response.iter_raw():
            body += chunk
            if len(body) > limit:
                raise ListingTooLargeError(f"{month.listing_path}: over {limit} bytes")
        paths, bad = parse_listing(month, bytes(body), limit)
        return Listing(
            month,
            200,
            paths,
            bad,
            etag=response.headers.get("ETag"),
            last_modified=response.headers.get("Last-Modified"),
        )


def fetch_listings(
    client: CcNewsClient,
    months: Sequence[Month],
    validators: dict[Month, dict[str, str]],
    limit: int = LISTING_MAX_BYTES,
) -> list[Listing]:
    """Fetch each month's listing (blocking; the job runs it in a thread). Previous month first."""
    return [_fetch(client, month, validators.get(month, {}), limit) for month in months]


async def read_validators(conn: AsyncConn, months: Sequence[Month]) -> dict[Month, dict[str, str]]:
    keys = {month.state_key: month for month in months}
    rows = await (
        await conn.execute("SELECT key, value FROM instance_state WHERE key = ANY(%s)", (list(keys),))
    ).fetchall()
    return {keys[key]: value for key, value in rows if isinstance(value, dict)}


@dataclass
class PollResult:
    new_files: list[int] = field(default_factory=list)
    listed: int = 0
    bad_lines: int = 0
    unchanged: int = 0


_INSERT = """
INSERT INTO ingest_files (adapter_id, path) VALUES (%s, %s)
ON CONFLICT (path) DO NOTHING RETURNING file_id
"""
_SAVE_VALIDATORS = """
INSERT INTO instance_state (key, value) VALUES (%s, %s)
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now()
"""


async def record_listings(conn: AsyncConn, listings: Sequence[Listing]) -> PollResult:
    """Record new paths and enqueue their ``ingest_file`` jobs, in the caller's transaction."""
    result = PollResult()
    for listing in listings:
        if not listing.changed:
            result.unchanged += 1
            continue
        result.listed += len(listing.paths)
        result.bad_lines += listing.bad_lines
        for path in listing.paths:
            row = await (await conn.execute(_INSERT, (ADAPTER_ID, path))).fetchone()
            if row is None:
                continue
            file_id = int(row[0])
            await enqueue(conn, INGEST_FILE, path, priority=LIVE_PRIORITY, payload={"file_id": file_id, "path": path})
            result.new_files.append(file_id)
            await freshness.note_new_path(conn)  # the stall's clock (§4.3)
        validators = {k: v for k, v in (("etag", listing.etag), ("last_modified", listing.last_modified)) if v}
        await conn.execute(_SAVE_VALIDATORS, (listing.month.state_key, Jsonb(validators)))
    return result


def make_handler(
    client_factory: Callable[[], CcNewsClient], clock: Clock = SYSTEM_CLOCK, limit: int = LISTING_MAX_BYTES
) -> Handler:
    """The ``ccnews_list`` handler over a client factory (production: ``production_client``). The fetch runs in a
    thread between steps, never inside a transaction; the one fenced step records every new path."""

    async def handle(ctx: JobContext) -> None:
        try:
            await _poll(ctx)
        finally:  # §4.3: freshness and the stall, after a failed poll too (REQ-C3-20)
            await freshness.after_progress(ctx.pool, clock, stall=True)

    async def _poll(ctx: JobContext) -> None:
        months = listing_months(clock.now())
        async with ctx.pool.connection() as conn:
            validators = await read_validators(conn, months)
        client = client_factory()
        try:
            listings = await asyncio.to_thread(fetch_listings, client, months, validators, limit)
        finally:
            client.close()
        async with ctx.step() as step:
            step.take(LockStage.ROWS)
            result = await record_listings(step.conn, listings)
            await step.finish()
        log.info(
            "ccnews_list: %d listed, %d new, %d bad lines, %d unchanged",
            result.listed,
            len(result.new_files),
            result.bad_lines,
            result.unchanged,
        )

    return handle


def production_client() -> CcNewsClient:
    """The real client from the environment's settings (``ClientDisabledError`` in test or drill mode, or without a
    contact URL)."""
    return client_from_settings(Settings.from_env())
