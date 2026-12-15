# ADR-049: M3.4b: a ranged read that breaks inside its body is resumed, within one count of 8 tries

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.4b
- **Requirement ids:** REQ-C3-02, REQ-C3-03 (indexed to M0.5; kept and completed); REQ-C2-04 cited (its measurement in CI
  is what D-M1.4-1 withholds)
- **Spec:** Part 04 §4.3 ("Rate", "Streams", "Backoff"), §4.4, §4.11 ("Single-record reads")

## Context

The archive sometimes closes a connection in the middle of a body. The reader then threw away the bytes it held and
raised `ReadInterruptedError`, which the queue retries for a job. The known-item test calls the reader with no queue,
so two `nightly` runs on `main` went red that way (49463961954 and 49488268838, `httpx.RemoteProtocolError`), and
REQ-C2-04 is still not measured in CI. The operator decided to insert a fix ("Insert a fix ticket next (Recommended)",
GATE DECISIONS 2026-12-15T07:42:24Z).

The spec does not say what happens when a body breaks, apart from the queue's retry. So this ADR records how §4.3 and
§4.4 are read. No spec row changes.

## Decision

1. **A resume is the same read, continued.** §4.4 rules out parallel ranges, and §4.3 allows one file stream in steady
   state. The broken response is closed before the rest is asked for, so one range is in flight at any time. §4.4's
   "Single record" and "Segment" rows give the range a read starts with. A continuation asks only for the missing tail
   of that range: `bytes=<first + received>-<last>`, or `bytes=<first + received>-` for a segment. `received` counts the
   bytes taken from the socket. `last` is the last byte the first answer announced, which a server may clamp. A body
   that breaks after that byte needs no request: a single record then goes to its length check. A segment whose clamped
   answer stops short of the object raises `ReadInterruptedError`, as before, because passing the break off as a clean
   end would cut a record and end the file.
2. **One function resumes.** `reader._ranged_body` gives the body of every ranged read (single records, segments and
   the corrupt-member scan) as one unbroken run of chunks. It owns the open response and is used under `closing`, so
   the response is closed on every exit and before the caller's next request. Garbage collection would be too late:
   warcio's iterator holds a reference cycle.
3. **A broken body is a failed try, and the 8 tries are one read's.** §4.3's "Backoff" row lists timeouts with 503 and
   429, and the client already treats a connection dropped before the headers the same way. So 503s, 429s, other 5xx,
   failures before the headers and broken bodies of one read add up in one count (`client.Tries`, passed to each
   `CcNewsClient.open`). Received bytes do not reset it. Each wait is §4.3's full jitter for that count, and each request
   takes a token from the host's bucket. When the count is spent, the last failure decides the error: a broken body is
   `ReadInterruptedError`, anything else `UpstreamUnavailableError`. The queue retries both. A caller that passes no
   count sees no change.
4. **The first answer pins the object.** The pin is its strong `ETag` (the caller's, where it gave one) and the total
   length in its `Content-Range`. A continuation sends `If-Range` with that `ETag`, and is checked before any of its body
   is read:

   | The continuation's answer | Result |
   |---|---|
   | 200, another strong `ETag`, or another total length | `ObjectChangedError` (permanent, `object_changed`) |
   | no strong `ETag`; no valid `Content-Range` with a numeric total; a range that starts elsewhere; any other status that is not retried | `UnexpectedResponseError` (retried by the queue) |

   An answer that shows both kinds of fault counts as a changed object.
5. **No pin, no resume.** The first break is `ReadInterruptedError`, as before, when the first answer gives:
   - no strong `ETag`, and the caller gave none;
   - a strong `ETag` other than the caller's, so that two versions of an object are never joined;
   - no valid `Content-Range` that starts where the read does and has a numeric total.

   `Last-Modified` is not used as a validator: the reader already pins a file by its strong `ETag` (§4.4
   "HEAD", "Segment").
6. **Unchanged.** A body that ends cleanly but short is not resumed: `read_range` raises `ReadInterruptedError("… short
   range")`, and a segment takes §4.4's "Corrupt member" path. The whole-record digest check still decides what the
   locator tool and the replay keep.
7. **Visible in the log only.** Each resume logs one warning: the archive path, the bytes held, the bytes missing and
   the tries used. There is no new metric and no new key in `ingest_files.counters`.

## Consequences

- One dropped connection costs one more request, for the missing bytes only.
- A segment with a resume yields the same captures, offsets, counters and `resume_offset` as an unbroken one. After a
  spent count or a changed object, `resume_offset` is the end of the last record the reader finished. warcio reads ahead
  in 16 KiB blocks, so that can be earlier than the last record received.
- **`eval-replay`.** `fetch_missing` now sees `ReadInterruptedError` from a broken body only when the read has spent its
  tries or could not be resumed. It still begins the record again after a base-step wait (up to 2 s), where
  `UpstreamUnavailableError` waits up to 256 s. That is left as it is: ADR-040 justified the short wait for one broken
  read, and a read that ends this way got an answer with headers on its last try, so the archive was not refusing it.
  The rate and the deadline still bind, because every resume goes through the client's bucket and sleeper.
- A read can still fail. One that spends its 8 tries (up to 254 s of waits) ends `nightly` red, as a run past the job's
  15 minutes does.

## Alternatives considered

- **8 tries for each continuation.** One read could then send 64 requests, which is not §4.3's bound.
- **Starting the count again when bytes arrive.** A peer that drops every connection after a few bytes would never end
  the read.
- **Retrying the whole range.** It asks the archive again for bytes already held, and a segment of 64 MiB would have to
  yield its records twice or hold them.
- **A retry in the known-item test or in `nightly.yml`.** It would hide the defect from the one caller that shows it,
  and leave a job to start again from its last committed offset.
- **`Last-Modified` as a second validator.** It has one-second resolution, and the reader needs a strong `ETag` anyway.

## Revisit trigger

The archive stops sending a strong `ETag` or `Content-Range` (reads are then no longer resumed); reads spend their 8
tries often enough to turn `nightly` red again; or a second archive host joins the client.
