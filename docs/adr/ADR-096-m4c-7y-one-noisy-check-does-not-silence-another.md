# ADR-096: M4c.7y: one noisy check does not silence another (the log match split in five, the worker's throttle in a file, the doubling repeat)

- **Status:** Accepted
- **Date:** 2027-01-01
- **Ticket:** M4c.7y
- **Requirement ids:** none owned; cited: REQ-D1-27 (amended by Q-117), REQ-C6-32, REQ-C1-29
- **Spec:** Part 09 §9.11 "The ops check" and its policy table, §9.15 REQ-D1-27; Appendix B Q-115 to Q-117

## Context

Every `ops.alert`, `deploy.failed` and `capper.stopped` line reached the operator through one log-match policy, A2
(ADR-075). Cloud Monitoring allows a log-based policy "A maximum of 20 alerts per day", and "All notifications that
Monitoring generates count towards the alerting policy's limit of 20 notifications per day"
(`docs.cloud.google.com/logging/docs/alerting/monitoring-logs`, as the contract quotes it, read 2026-12-31). A2 reached
that limit on 7 of the 8 days from 2026-12-24. On 2026-12-31 `jobs-failed` spent it by 08:42:24Z, so `ccnews_stalled`
(first line 09:20:28Z) opened no alert (OPEN FINDINGS 2026-12-31T23:46:20Z). The operator confirmed that the
`jobs-failed` emails did arrive (GATE DECISIONS 2027-01-01T03:52:59Z), so the daily cap alone silenced the feed's alert.

There were two causes. First, one check could spend every check's allowance. Second, `AlertBridge`'s once-an-hour
throttle was held in memory, so a crash-looping worker wrote its lines again at every start: 913 `jobs-failed` lines in
18 h.

## Decision

1. **The split (Q-117, approved (a)).** `ops/infra/es_infra/alerts.py` declares five log-match policies with disjoint
   filters, rendered from one constant, `ROUTES`:
   - A2 keeps every `ops.alert` check not named in `ROUTES`. It is the same resource, `es-alert-a2`, with the same
     display name, updated in place, so its channels and history stay. A check id added later falls to A2, so none
     goes unmatched.
   - A7 takes `deploy.failed` and `capper.stopped`.
   - A8 takes `ccnews_stalled`.
   - A9 takes `data-disk`, `boot-disk`, `hot-set`, `hot-set-ticket`, `snapshot-age`, `snapshot-old`,
     `disk-detached`, `userstate-age`, `safety-record-unsaved` and the host's `disks-unreadable`,
     `snapshots-unreadable` and `userstate-unreadable`.
   - A10 takes `cert-days-left`, `cert-unreadable`, `domain-registration` and `dmca-designation`.

   Each of the five keeps A2's label extractors, its 300 s notification rate limit and every channel. `A2_FILTER` gives
   way to `LOG_FILTERS`. A test reads each rendered filter with a matcher of its own and checks that every check id
   the code can write is matched by exactly one policy.
2. **The worker's throttle in a file, not a database row.** The worker's bridge loads its `Throttle` from
   `/tmp/es-ops-alert/worker.json`, in the container's writable layer, and saves it after the line, if any, is
   written: whenever a line was due, or whenever a check's `seen` moved by a minute or more since its last save. The
   save writes `worker.json.partial` and then `os.replace`s it. A file that cannot be read loads empty, and a failed
   save is ignored, because the line is already out. Only the worker passes a path. The api (two processes) and
   `es-admin` keep their in-memory throttle.
   - What keeps the file: a restart in place (`restart: unless-stopped`) and `es-stack`'s `compose stop` then
     `compose up`.
   - What starts it empty: a recreated container (a deploy, RB-10, an edit of the host environment file). Then each
     breached check writes one line again, one per deploy.
3. **The doubling.** `Throttle` keeps `last`, `since` and `seen` per check. A line is due when
   `now − last ≥ max(interval, min(24 h, (last − since) + 1 h))`, so a breach that lasts writes at 0, 1, 3, 7, 15, 31
   and 55 h, then daily. `edge-mode` stays daily.
   - A `due` call more than 2 h after the check's last one starts a new breach. Both halves call every 60 s, and an
     event-driven alert repeats irregularly, so a gap of 2 h or less keeps one breach.
   - A `last` or `since` later than now counts as due and starts a new breach.
   - The state form is `{check: {"last", "since", "seen"}}`. The old form `{check: iso}` loads with all three times
     equal. A release from before this ticket drops every entry of the new form (`fromisoformat` raises `ValueError`)
     and starts empty: after a rollback, extra lines, never lost ones.
   - The host gets the doubling through the module it carries (`es/obs/ops_alert.py`), with no change under
     `ops/vm/`.
4. **Reading of §9.11.** "At most once an hour per check (assumed)" is read as a ceiling. Every wait here is at least
   an hour, so no amendment is needed for the doubling. The operator may rule that §9.11 should say it in words
   (contract Notes).

## Consequences

- One check can no longer spend the feed's, the data checks' or the renewals' allowance. What stays capped: each
  policy still allows 20 alerts and 20 notifications a day and 2 new alerts a minute, and the reset comes at a random
  time. In a shared policy a noisy check can still spend its neighbours' allowance (A2 holds every other id, A9 twelve,
  A10 four). Under the doubling, a check's first day is about five lines, so A2 absorbs about four checks that start on
  the same day. `worker-heartbeat` and `jobs-failed` share A2.
- Cost: the charge starts "no sooner than September 1, 2027", at "$0.35 per month for each metric reference in an
  alerting policy", one per log-match policy (the contract's pricing read, 2026-12-31). §9.11's charged policies go
  from $1.40 to $2.80 a month, $1.40 more. Today it is $0.
- A crash loop writes at most one line per check an hour, and less often as the breach lasts. A long breach now
  repeats less often than the old hourly rate. This is the intended trade: the first line is never delayed.
- `tests/unit/test_host_ops_check.py`'s control-file test waited 61 min for a breach's third line. Under the doubling
  that line comes 136 min after the second, so the test's wait changed (a deviation from the contract's "the host's
  existing tests pass unchanged"; the test pinned the repeat rate this ticket replaces). The helper `a2_matches` and
  its three callers are unchanged in use.
- `ops/vm/lib/es_host/deploy.py`'s docstring still says policy A2 matches `deploy.failed`. It is host-carried and out
  of this ticket's scope (no file under `ops/vm/`), so it stays as written until a ticket that touches the host's files.
- Live parts: D-M4c.7y-1 (`pulumi preview` and `pulumi up`, five test lines, the operator's word) and D-M4c.7y-2 (the
  application half, read after D-M4c.7b-1's deploy, RB-10 step 2 included), both scoped to GATE-G3.

## Alternatives considered

- **A database row for the worker's throttle.** Refused. `AlertBridge.emit` is a synchronous logging handler inside
  the event loop, so a row would need its own connection or a deferred write. Crash loops that involve the database
  would lose persistence exactly when it matters. It also adds a database dependency to a module the host carries
  (ADR-071 decision 1). All a row would gain is one line per breached check per deploy. The host's state file
  (ADR-075) is the precedent for a file.
- **A slower fixed repeat after the first day (the brief's proposal).** Refused. One check at the hourly rate spends 24
  notifications on its first day, more than a policy's 20, and A10 has three checks that were breached on the same
  days.
- **A longer notification rate limit per policy.** Not relied on. The API reference gives `period` no maximum and
  does not say how it combines with label timelines.
- **A log-based metric and a threshold policy per check.** Refused, as in ADR-075: more policies and charges, and a
  second alert path.
- **Renumbering Q-117 to close the register's gap.** Refused. The operator's answer and every record name Q-117.
  Appendix B instead gains Q-115 (asked 2026-12-31, answered "Just document it", not applied) and Q-116 (reserved by
  M4c.7z, not asked), so `check_spec.py`'s contiguous register holds.

## Revisit trigger

- A policy reaches its 20 a day again (D-M4c.7y-1's reads, or a later incident): split that group further, or move
  `jobs-failed` or `worker-heartbeat` to a policy of its own.
- The operator rules on the doubling's reading of §9.11, or asks for `worker-heartbeat` in A9.
- A new check id that matters more than the rest lands in A2 by default.
- The worker's container gains `read_only` or a `tmpfs` at `/tmp`, which would change what keeps the state file.
