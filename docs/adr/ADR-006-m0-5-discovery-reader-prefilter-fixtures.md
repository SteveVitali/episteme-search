# ADR-006: M0.5: the pinned client, the CC-NEWS poller and ranged reader, the pre-filter and admission, and the offline fixtures

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.5
- **Requirement ids:** REQ-A1-01, REQ-A1-02, REQ-C3-02, REQ-C3-03, REQ-C3-04, REQ-C3-05, REQ-E1-05; REQ-C3-13
  (egress clause)
- **Spec:** Part 04 §4.3, §4.4, §4.5; Part 09 §9.7; Part 11 §11.4.4, §11.5.2

## Context
M0.5 lands S1 discovery, S2 the ranged reader, S3 the pre-filter and P2 admission, the host-pinned client primitive
and the offline fixtures every later pipeline ticket reads. The spec fixes the rules (§4.3's schedule, listings,
bound, rate and backoff; §4.4's segment bounds, change detection, size skip and corrupt handling; §4.5's four
pre-filter outcomes and seven admission counters in order; §9.7's one-host clients; §11.4.4's fixture classes and the
97-day per-copy rule; §11.5.2's canary word rule). It leaves open where the listing validators live, how a scheduled
kind gets its row, how the rate is paced on a test clock, the shapes the next tickets consume (segments, the extractor
hook, the admission candidate), the fixture formats, and how the per-copy rule is enforced in code.

## Decision
1. **One host-binding primitive** (`es/vendors/pinned.py`). `HostPin` holds the allowed (scheme, host, port) origins;
   `HostPin.https(name, hosts)` for production and `HostPin.loopback(name, base_url)` for tests, which refuses any
   non-loopback host. `pinned_client` / `pinned_async_client` wrap the inner transport so every request, redirects
   included, is checked before it is sent (`HostNotPinnedError`); they refuse a caller's `transport`, `mounts`,
   `proxy`, `verify`, `cert` and `trust_env`, and force `trust_env=False` so no environment proxy is read. A unit test
   walks the source tree: only this module constructs an HTTP client, no other HTTP stack is imported, the pin sites
   are a fixed set, and the CC-NEWS production pin is `data.commoncrawl.org:443` alone. This is how REQ-C3-13's egress
   clause is discharged for S1/S2; later outbound clients (M1.5's first, then M3.3 and M4b.1) add their pin site to the
   test's set, and M4a.3's SSRF-guarded webhook client stays separate (I-16).
2. **The CC-NEWS client** (`es/sources/ccnews/client.py`) is one sync httpx client per job, `follow_redirects=False`,
   with a fixed User-Agent `episteme-search-ccnews/1 (+<contact URL>)`. Every production client takes the process's
   one `TokenBucket` for the archive host (`host_bucket`), so the poller's, the reader's and a backfill's clients,
   built separately in any worker thread, share it (§4.3). The bucket is 3 req/s with a burst of one, driven by an
   `es.clock` clock and an injected sleep (I-12): waits are rounded up to whole microseconds, so a test clock can never
   fit a fourth request into a second, and a clock stepped back refills nothing. `BackoffPolicy` is full jitter,
   `uniform(0, min(300, 2·2^(n−1)))`, 8 tries on 429, 5xx, timeouts and other transport failures before a response (a
   refused or dropped connection), then `UpstreamUnavailableError` (retryable) hands the job back to the queue's own
   retry. `HEAD` refuses a missing or weak ETag (`missing_etag`): `If-Range` needs a strong validator.
3. **The real client is refused outside production.** `Settings` gains `mode` (`ES_MODE`: production, test or drill;
   default production) and `ccnews_contact_url` (`ES_CCNEWS_CONTACT_URL`, https, no credentials or query, no
   characters that would break the UA comment). `client_from_settings` raises `ClientDisabledError` (permanent) in
   test or drill mode or without a contact URL, so a local stack never reaches the archive.
4. **Listing validators live in `instance_state`** (`ccnews_listing:YYYY/MM` → ETag and Last-Modified), upserted in the
   transaction that inserts the new `ingest_files` rows and enqueues their `ingest_file` jobs (priority 10, natural key
   = path). `source_cursors` was rejected: it must agree with the restored corpus, while validators are a fetch
   optimisation that a restore may lose (the next poll is then a full read, and the unique insert keeps it
   idempotent).
5. **Scheduled kinds get their row from the worker.** `JobKind` gains `schedule: Schedule(every, offset)`; on its first
   scheduling pass the worker inserts any missing `schedules` row named after the kind with
   `next_run_at = date_bin(every, now(), epoch + offset) + every` (`ccnews_list`: hourly at :20) and `ON CONFLICT DO
   NOTHING`. A seed in the migrate-and-gate path was rejected: template database clones would carry a due row and
   break M0.3's scheduler tests. Consequences: M1.2a's worker role needs INSERT on `schedules`; an existing row never
   follows a later change of the kind's `Schedule` (change the row); a deleted row is recreated at the next worker
   start, so an operator disables a schedule with `enabled = false`, never by deleting it.
6. **The reader API.** `SegmentReader(client, path, head, resume_offset, limits)` yields `Segment`s; a segment is one
   `Range` + `If-Range` GET read through warcio, ending at the first record boundary after 64 MiB or after 200
   documents the caller marks with `segment.admitted()`, and leaves `resume_offset` at that boundary (M0.8 persists it).
   A 200 where a 206 was asked is `ObjectChangedError` (permanent, `object_changed`); a payload over 16 MiB is skipped
   unread and counted `payload_too_large`; a member that fails to decode is rescanned for the next gzip member that
   opens a `WARC/` record within 1 MiB, else the file ends `corrupt_tail`; a dropped connection is
   `ReadInterruptedError` (retryable, resumes at the last boundary). Nothing touches disk. `read_record` is the
   single-record read the locator and later replays use.
7. **The pre-filter and the extractor hook.** `Prefilter.classify` returns the §4.5 outcome and the registry row;
   `captures(records, prefilter, extract)` calls the extractor only for allowlisted captures, with
   `Extractor = Callable[[CaptureRecord, row], Observation | None]`. M0.6 owns the real extractor and may adapt the
   signature through an ADR of its own.
8. **Admission** (`es/ingest/admission.py`) is pure over a `Candidate(observation, outlet, published_at,
   suppressions)` and `WindowBounds(now, window)` read by `window_bounds(conn)` (`SELECT now(), search_window()`) in
   the committing transaction. The checks run in §4.5's order and a rejection counts under the first failure. The
   suppressions are an input (already matched by M1.7's predicate; M0.8 re-checks under the rights lock). The index
   axis reuses the resolver's rule through a new public `rights.index_optout(outlet, signals)` so the two can never
   disagree.
9. **Fixtures.** `tests/support/warcgen.py` authors every page (reserved `.example`/`.test` hosts mapped through M0.4's
   test registry, no third-party text), writes five WARC files (mixed outcomes, segment bounds, a corrupt member, a
   corrupt tail, an oversized payload), two monthly listings across a month boundary with one bad line each, and
   `MANIFEST.json` (per file: SHA-256, size, and per record offset, length, outcome, payload SHA-256 and canaries). The
   output is byte-identical on rebuild (`make fixtures`; `--check` fails on drift). `canary(class, doc)` makes
   `zq<class><hex><digit>` words that satisfy §11.5.2's rule, and `plant` refuses any word a normaliser could split.
   The repository's `*.warc.gz` ignore rule keeps its place; one negation admits `tests/fixtures/warc/*.warc.gz`,
   the generator's outputs, and the scan (Decision 12) polices what that directory may hold.
10. **The fixture server** (`tests/support/fixture_server.py`) is a loopback HTTP/1.1 server with HEAD, Range,
    If-Range, conditional GET, 416, injected faults (status, delay, kill after N bytes) and a request log timed on the
    test clock.
11. **The per-copy rule in code.** `es/ops/copy_cache.py` `CopyCache` stores each copy with its own fetch time and
    SHA-256, refuses a read at 97 days or later, purges such entries and orphans, and refuses any directory inside a
    git working tree. The locator tool (`es/sources/ccnews/locator.py`) materialises `{path, offset, length,
    payload_sha256}` entries by single-record reads into it and offers `purge`. The directory carries a `CACHEDIR.TAG`
    so backup tools that honour the convention skip it (macOS Time Machine does not: an operator excludes the
    directory there). M0.9's evaluation stores reuse the primitive.
12. **The repository scan** (`tests/support/warcscan.py`) runs as a pytest test: every file under `tests/` and `eval/`
    that is a WARC (plain or gzip members, whatever its name) has every record payload but `warcinfo`'s hashed (a page
    can sit in a `resource` or `conversion` record as well as a `response`), and a non-empty payload the manifest does
    not list is a finding.
13. **Typing.** warcio and py3langid ship no types: a mypy override ignores their (and lxml's) missing stubs.

## Consequences
- M0.6 plugs its extractor into `captures` and supplies `published_at`; M0.8 drives `SegmentReader`, persists
  `resume_offset` and calls admission inside its batch transaction; M0.9 reuses `CopyCache`.
- Every request either stage makes is paced by one bucket, so the 3 req/s bound holds across stages by construction,
  and the tests show it on the test clock without sleeping.
- A local stack cannot reach the archive (no contact URL, or a non-production mode), which the live drive confirmed:
  the scheduled job failed `ccnews_client_disabled` with no network attempt. The kind stays registered in every mode,
  so a test or drill worker records one such failed job an hour; that is the visible proof the client is off.
- The worker registry imports the CC-NEWS adapter (`es/worker/kinds.py`), as the production registry already names
  its handlers; a composition root can move the import if a second source makes the coupling costly.
- The ticket overran its 1,500-line budget (about 1,660 product lines and 2,670 test and tooling lines, fixtures excluded). It is
  recorded here rather than split, as M0.1 to M0.4 did: the parts share the client, the fixtures and the server, and a
  split would have landed fixtures without their consumers.

## Alternatives considered
- Pinning by a custom resolver or an allowlist on `httpx.Client` subclasses: a transport wrapper sees every request,
  redirects included, and the AST test can find every construction site. Chosen.
- Keeping validators in `source_cursors`: rejected (Decision 4).
- Async reading: the reader is CPU-light, warcio is sync, and one client per job keeps the bucket simple; the handler
  runs the fetch in a thread.
- Committing locator payloads: forbidden by §11.4.4; the cache lives outside the repository.

## Revisit trigger
A second source shares the archive host (the bucket must then be process-wide); M0.6 needs a different extractor
signature; M1.2a's grants omit INSERT on `schedules`; the archive starts redirecting (`follow_redirects=False` would
then fail the poll); a measured segment shows warcio's decode is the bottleneck; a real file ends in bytes that are not
a record (now counted as a corrupt member and ended `corrupt_tail`) or in a member cut short at the end of the object
(warcio does not check the record's `Content-Length`, so the cut record is yielded); or CI's Python links a zlib whose
deflate output differs from the generator's (the byte-for-byte rebuild test then fails, and the comparison moves to
decompressed members plus the manifest).

Superseded by ADR-049 (2026-12-15) in part, M3.4b: decision 6, "a dropped connection is `ReadInterruptedError` (retryable, resumes at the last boundary)". A body that breaks is now resumed inside the read; `ReadInterruptedError` is raised when the read has spent its 8 tries or cannot be resumed.
