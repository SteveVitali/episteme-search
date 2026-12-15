# ADR-053: M3.7: summaries, their cache and the versions in force: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.7
- **Requirement ids:** REQ-B1-25, REQ-B2-05, REQ-B2-35, REQ-C1-24, REQ-C4-14, REQ-C4-15
- **Spec:** Part 01 §1.11.1; Part 02 §2.2, §2.3, §2.5; Part 03 §3.8.1, §3.9.3; Part 06 §6.5, §6.7, §6.8, §6.12; Part 08
  §8.6

## Context

EP-05 gives one document's summary. It is generated at most once for each document and validity key, and never by a read.
The spec fixes the cache key, the claim statement, the order of the steps, the numbers and who pays. The points below were
left open. M3.5's gate and labels, M3.6's leases and deadlines, and M2.1's validity read are used as they are.

## Decision

**Modules.** `es/db/guard_k.py` is the one read of the k in force, for Ask, the summaries and the start of the `api`.
`es/llm/summarize.py` is the flow and `es/api/routes/summary.py` the route. `es/db/summaries.py` holds every
statement over the cache. `es/llm/summary_cache.py` says which versions are in force and holds the sweep; it never imports
the Claude SDK, because the worker and every read import it.

### The versions in force

1. **They are read at each request, in the request's own connection.** A process that read them once at its start would go
   on showing summaries made at the old k until a restart. The cost is two small reads a request.
2. **A read never writes.** Before the `guard` row of the k in force exists, no summary is valid. Only a generation and the
   sweep write a missing row.
3. **The model that answered is what a `ready` row stores and shows** (§6.12). If it is not the configured model, the row is
   not valid, so the summary is shown to the request that paid for it and then never again; each such answer logs
   `ALERT summary-model`. A negative row keeps the configured model, so that it stands.

### One generation

4. **A request that finds another one generating waits before it takes anything**: no lease, no unit. §6.8 names the lease
   first, and for the request that generates it is first. Otherwise ten callers would each take a unit and give it back,
   and the caller's own second request would be a 429 for a document that is about to be ready.
5. **An account's second request for the same document waits too.** The lease does not say which document it is
   for, and its holder still has to take its unit and claim the row. So a request that is refused the lease looks for the
   row for up to a second, and only then is a 429 `summary_concurrent`.
6. **A waiting request looks every 0.5 s for at most 40 s.** It takes over a row whose lease lapsed. If the row is gone,
   the generation failed, and the request answers 503 and does not start another: §6.8 gives a failure to everybody who
   waited for it.
7. **The slot covers the counting and both generations**, so a regeneration never waits for a slot that it had.
8. **A call ends 2 s before the row's lease (40 s) and the account's (70 s).** The row's lease is taken anew before the
   second generation; if the row was lost, no second call is made. No call is made either when the body is already another
   one than the row was claimed for.
9. **Whatever ends the holder without an outcome deletes its row** (a provider failure, a budget refusal, a cut request, a
   text that may not be stored), so the next request can start at once. This runs to its end although the request was
   cancelled.

### The input and the reply

10. **The input is cut twice.** First the body's lead is cut so that headline, description and body are 3,000 tokens by
    M3.5's words estimate. If the provider's count is still over the cap, the body is cut in proportion, at most twice,
    and then to what the byte bound allows. The guard always tests a reply against the whole stored text.
11. **A reply cut off at `max_tokens` fails**, whatever its whole lines say (§6.8). It is generated once more, and the
    second one fails the same way.

### Outcomes

12. **A 409 is paid when one of the request's own calls cost something**, read from `spend_calls`. A call whose settlement
    is still open counts as paid. If no call cost anything, the unit is given back.
13. **An outcome that cannot be stored is thrown away.** `complete` stores only for the holder, and only while the document
    is eligible with the body that was claimed. The request then answers what the document is now (404 or 409), else 503,
    and its unit is given back although its call was paid: the caller got nothing.
14. **A negative answer from the cache takes no `read_daily` unit**, and is given also when that quota is used up.

### What ends a summary

15. **A tightening seen on an unchanged or cosmetic re-capture now deletes the summary** (§2.5). The writer of M0.8 deleted
    it only with a new text. The validity read already hid the summary of a document that had turned to `deny`; the case
    that stayed visible was a narrower snippet directive.
16. **`summary_sweep` runs at 04:30 UTC.** §3.8.1 says nightly and no hour; this one is clear of the other nightly jobs. It
    deletes by the validity read's own condition, and a `generating` row only when its lease lapsed.

## Consequences

- A change of k shows no old summary from the moment it commits, with no restart and no job.
- If Claude answers under another model id than the configured one, every request generates anew and pays. The alert is the
  signal, and the cure is the configured id. M3.9's recorded run is the first that can show it.
- A generation lasts at most about 110 s with a regeneration. It ends inside the proxy's 130 s and the idempotency claim's
  2 minutes.
- A generation killed with its process blocks its document for at most 40 s and its account for at most 70 s.
- An account that asks for a second document while one is being generated gets its 429 after a second.
- A request can wait 40 s for a generation that another account started, and then get a 503.

## Alternatives considered

- **The versions cached for some seconds.** It saves two reads by primary key and lets a summary outlive a lower k for that
  time, which REQ-B2-05 does not allow.
- **A notification that wakes the waiting requests.** It needs a listening connection in each process; half a second of
  delay on an answer that takes several does not repay it.
- **A waiting request that generates when the holder failed.** With a provider that is down, each waiting request would in
  turn make a call that fails.
- **Storing the configured model on a `ready` row.** The cache would always hit, and the label would name a model that did
  not write the text.

## Revisit trigger

- `ALERT summary-model` appears: decision 3 and the configured id.
- M3.9 measures another share of cut inputs than the estimate expects: decision 10.
- `summary_concurrent` above 1 for a plan: decision 5 and ADR-052 decision 3.
- Summaries are ever generated ahead of a request: decisions 4 to 6.
