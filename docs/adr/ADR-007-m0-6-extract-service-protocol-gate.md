# ADR-007: M0.6: the extract service and its socket protocol, the S4 envelope, and the extraction gate's layout

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.6
- **Requirement ids:** REQ-A1-03, REQ-A3-25, REQ-A3-28, REQ-C3-07, REQ-C3-08, REQ-C3-09, REQ-C3-10
- **Spec:** Part 04 §4.6, §4.7, §4.10; Part 03 §3.1, §3.2.1, §3.12; Part 11 §11.6

## Context
M0.6 lands S4. The spec sets the extraction call (trafilatura 2.0.0, `default-v1`, `with_metadata=False`), the guard,
the metadata ladder and its clocks, the sandbox (an empty environment, an audit hook, 1 GiB, 10 CPU-seconds a record,
recycling every 5,000 records, a crash or hang skipping the record with its offset), and the gate (the 181-page
benchmark, mean F1 ≥ 0.928, at most 2% of pages under 0.5, a committed result for each vid). It leaves several things
open, and the contract assigns them to this ticket. These are the protocol between the worker and `extract`, where
the gate and its results live, how `extraction_vid` travels beside an `Observation` that §3.12 and ADR-005 fix, and how
the `naive` flag reaches `rights_signals`.

## Decision
1. **The socket protocol** (`es/extract/protocol.py`). Frames are a 4-byte big-endian length and a body. A request is
   one JSON frame `{v, records: [header…]}` followed by one payload frame per record. Bounds: 256 records, 16 MiB a
   payload, 64 MiB a batch, 128 MiB a JSON frame. The response is one JSON frame `{v, extraction_vid, results}`, one
   result per record, in order. The service serves one connection at a time and one child at a time. The client
   (`ExtractClient`) decodes every result against its types and bounds before building an `Observation`. A result
   outside them becomes that record's `extract_error`. The checks are title ≤ 300 and non-blank, ≤ 10 authors each
   ≤ 100, a section slug, language `und` or 2–3 letters, a known basis and access, a snippet 0..32767 and not a
   boolean, and an origin, URL, crawl time and vid equal to the record's. Beyond types and bounds, it checks what a page
   can say:
   - every signal is of a kind and channel a page can carry (never the registry's or an adapter's), observed at the
     crawl time;
   - `host` is the URL's host;
   - `published_at` is at most 24 h after `crawled_at`, and equals it on the `crawl` basis;
   - the wire markers are the wire signals' values.

   An unreachable socket or a response outside the protocol raises `ExtractUnavailable`: the batch fails
   and the queue retries it. The client waits 60 s plus 100 s a record (`PER_RECORD_SECONDS`: two children each
   ended by the wall-clock bound, plus their starts), so a batch of hangs completes rather than timing out and being
   retried for ever. The counters `parse_fail`, `extract_error`, `guard_fail`, `cpu_extract_ms` and
   `cpu_guard_ms` are computed on the client side from the decoded results.
2. **The children** (`es/extract/service.py`, `child.py`, `sandbox.py`). Each child is
   `python -I -c <boot> <app root> <target> <config>`, run with `env={}` and `cwd=/`. It imports trafilatura and
   lxml, then installs the hook. The hook refuses:
   - socket.connect;
   - process creation at every entry: subprocess.Popen, `_posixsubprocess.fork_exec`, os.system, os.exec*,
     os.posix_spawn, os.spawn*, os.fork and os.forkpty;
   - ctypes past loading: dlopen, dlsym, call_function and raw memory access (`cdata`, `string_at`, `PyObj_FromPtr`).
     A library loaded before the hook (`ctypes.pythonapi`) otherwise still reaches `system`.

   The child then sets RLIMIT_AS, and before
   each record raises the soft RLIMIT_CPU to the CPU already used plus 10 s. The child moves stdout aside, so a stray
   print cannot corrupt a frame. A wall-clock bound of 3 × CPU + 10 s backs the CPU limit. On a death or timeout the
   record is retried once in a fresh child; a second death returns `extract_error` with the offset. A dead child is
   only stopped, and the next record starts a fresh one, so a child that cannot start costs records, never the batch or
   the service. A request or connection outside the protocol (a malformed or over-deep frame) drops that connection,
   and the service serves on. The child encodes each result inside the record's error handler, so a value no encoder
   accepts is that record's `extract_error` and the child lives. The child reports
   its vid and whether the memory limit took in its ready frame. macOS refuses RLIMIT_AS, so the child records that
   and carries on there; the container and CI are Linux, where the limit holds, and a Linux-only test asserts it.
   Production's command line can name only `es.extract.child:main`. The tests' fault and probe children run through
   the in-process API.
3. **The extract socket's directory.** The `extract-socket` volume is M0.1's tmpfs with mode 1777, mounted at
   `/run/extract` in `extract` and `worker` only. `extract` (uid 10002) binds the socket there, sets it to 0666,
   and the worker (uid 10001) connects to it. The egress test admits `socket.socket` in `es/extract/client.py` and
   `es/extract/service.py` only as `AF_UNIX` and checks that statically. This is local IPC, not egress.
4. **The envelope.** `Observation` keeps exactly §3.12's fields (ADR-005). S4 returns
   `Extracted(observation, extraction_vid, guard_failed, cpu_extract_ms, cpu_guard_ms)` or `Skipped(reason, offset)`.
   `register_extraction_vid` gives the vid its `pipeline_versions` id, component `extraction`, through M0.4's helper.
   M0.8's P5 writes that id to `documents.extraction_vid` (D-M0.6-1).
5. **The guard failure and the naive flag ride as signals.**
   - A guard failure is `RightsSignal(extraction_guard, "failed", dom, crawled_at)` (ADR-005, decision 2). M0.4's
     resolver turns it into `teaser_only` / `extraction`.
   - A zone-less date-time is read as UTC and flagged `RightsSignal(published_precision, "naive", <channel of the
     date's source>, crawled_at)`. This adds a `Kind` member, so it lands in `rights_signals` with the other raw
     signals.
   - A date-only value is midnight UTC and is not flagged.
6. **Metadata choices the spec leaves to the port, and S4's own bounds.**
   - Dates are read in the port's ISO forms: a calendar date (`YYYY-MM-DD`, `YYYYMMDD`) or a date and time with an
     optional offset, with or without its colon. Week and ordinal dates are not page dates. A value that overflows
     once converted to UTC is skipped like any unparseable rung.
   - A lone surrogate in page text (JSON's `\ud800`) becomes U+FFFD.
   - The section slug is cut to 300 characters. A `max-snippet` above 32767 (`documents.blurb_max_chars` is a
     smallint) is recorded as 32767, which allows every blurb, as the larger value would.
   - A page whose signals exceed the worker's bounds (over 512 signals, or a value over 4,096 characters) is that
     record's `extract_error`: it fails closed, and nothing of it is stored.
   - A description with no character 4-gram (shorter than four characters) fails the lede check, as the ported guard
     does (its containment of an empty set is 0.0). §4.6's "without input" is read as "no description", the port's
     own reading.
   - `blurb_max_chars` reads only the unprefixed `nosnippet` / `max-snippet` directives of meta robots and
     `X-Robots-Tag`; a named bot's directive is recorded only. `max-snippet:-1` sets no limit.
   - An author name over 100 characters is dropped, not cut.
   - Language is the primary subtag of `<html lang>`, else JSON-LD `inLanguage`, else `und`.
   - The fixture pages carry JSON-LD without `@context`, so they hold no URL outside `.example` / `.test` (M0.5's
     rule); the readers key on `@type`.
7. **The gate's layout.**
   - Location: `ops/ci/extraction_gate/` holds the ported `benchmark_gate.py`, `gate.json` and `fetch_benchmark.sh`,
     byte for byte. Their SHA-256s are pinned in a test, and ruff excludes `benchmark_gate.py`.
   - The shim: `ops/ci/extraction_gate/app/extractor.py` exposes the product's own `extract_body` to the script as
     its `extract`.
   - Committed results: `eval/results/extraction-gate/trafilatura-<version>/<config_id>.json`.
   - The job: `.github/workflows/extraction-gate.yml` fetches the benchmark by commit and SHA-256 at setup, its one
     network step. It then runs `tests/network/extraction_gate` with the socket guard back on, calling the ported
     script in process with `--committed`. The job fails on a floor or on a committed result that records a
     different measurement.
   - Triggers: pull requests touching `es/extract/**`, the extraction module, its configs or page parser,
     `uv.lock`, the gate files or the committed results; a weekly run on Mondays at 05:41 UTC; manual dispatch.
   - Reproducibility: macOS and Linux (the app image) give the same F1, 0.9575025204943414.
8. **Where the Compose test runs.** `tests/images/test_extract_container.py` runs the `extract` service as
   `compose.yaml` defines it, in its own Compose project, with the hook not installed. It checks that the secret
   paths are unreadable, that connections out and DNS fail, that there is no route and the root is read-only, and
   that the environment holds no secret. It also runs a worker-to-extract round trip over the shared volume. The
   `images` job runs it with the other image tests; its path filter gains `es/extract/**`, `es/sources/ccnews/**`
   and the test itself. It also runs locally (`ES_APP_IMAGE=es-app:local pytest -m image`).
9. **The fixtures.** S4's 46 pages are authored in `tests/support/s4pages.py` and generated into
   `tests/fixtures/warc/extract.warc.gz` by M0.5's generator under a separate `S4_FILES` table. M0.5's poller and
   reader fixtures and their counts are unchanged. `make up` starts `extract` with `db` and `worker`.

## Consequences
- M0.8 consumes `ExtractClient`, `Extracted`, `register_extraction_vid` and the counters. It writes no body for a
  guard failure, takes `first_seen_at` from the earliest capture, and carries the naive signal into `rights_signals`
  (D-M0.6-1).
- Every trafilatura or parameter change needs a new config id, a new vid and a committed PASS. The SHA-256 pins,
  `check_installed` and the committed-result comparison each fail a test otherwise.
- A child that breaks its hook or limits loses one record, not the batch. A service that is down fails the batch,
  which the queue retries.
- On a developer Mac the memory limit is not enforced; the log line says so ("memory limit refused by the
  platform").
- The ticket overran its 1,300-line budget: about 1,900 product lines in `es/` (docstrings included) and about 1,570
  test and tooling lines. Fixtures, the authored S4 pages and the ported gate files are excluded. It is recorded here
  rather than split, as M0.1 to M0.5 did. The service, the parser and the fixtures share one protocol, and a split
  would land a service without the observations it serves.

## Alternatives considered
- **An `extraction_vid` field on `Observation`.** Rejected, because §3.12 and ADR-005 fix its fields. The envelope
  carries it beside the observation instead.
- **gRPC or HTTP over the socket.** These would add a dependency and a parser on both sides. Length-prefixed JSON with
  a strict client-side check is smaller, and the bounds are checked before decoding.
- **A pool of children.** §4.6 sizes one child per service. A pool would complicate attributing a death to a record
  and is not needed at M0's volume.
- **A network-mode sandbox inside the child (seccomp).** The container already has no network, and the hook stops
  the child at the Python level. seccomp would add a native dependency for little gain.
- **Running the Compose test in `nightly`.** `nightly` builds no image. `images` builds and tests the image on every
  change to the files that can break the sandbox.

## Revisit trigger
- trafilatura 2.0.0 or lxml changes behaviour under a new wheel, so Linux and macOS F1 differ; the committed result
  then comes from CI alone.
- M0.8 needs batches over 256 records or 64 MiB.
- A second extraction child type is needed.
- The `extract` service needs to serve two workers at once.
- Python adds an audit event that bypasses the hook's list.
- The benchmark's commit or SHA-256 moves.
- RLIMIT_AS proves too tight for a real page (`extract_error` counts rise in M0.9's replay).
