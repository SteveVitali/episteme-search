# ADR-052: M3.6: the Ask stream, its deadlines and its leases: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.6
- **Requirement ids:** REQ-B1-27, REQ-C4-09, REQ-C4-12, REQ-C4-13, REQ-C4-28, REQ-D1-13, REQ-F1-13
- **Spec:** Part 01 §1.8, §1.11.3, §1.13.3; Part 03 §3.6.1; Part 06 §6.5 to §6.7, §6.9, §6.13; Part 08 §8.6; Part 09
  §9.5

## Context

M3.5 built the Ask turn in JSON. This ticket lets it speak as it goes, and bounds it: a deadline for the turn, one for
each Claude call, one turn an account, and a fixed number of Claude streams a VM. The spec fixes the events, the numbers
and the lease statement. The points below were left open. M3.7 uses the `summary` lease, the slot and the call policy;
M4a.6 uses the turn and its deadline; M4c.4a reads `proxy_write_s`.

## Decision

**Modules.** `es/api/sse.py` is the writer and knows nothing of Ask. `es/llm/limits.py` holds every number of §6.7,
`es/llm/leases.py` the leases, `es/llm/calls.py` one Claude call with its deadlines and its retry. `es/shell/closing.py`
runs work that must finish although its request was cancelled.

### The settings

1. **`config/edge.toml` gains `[deadlines]` with both `proxy_write_s = 130` and `ask_deadline_s = 90`.** The loader
   itself refuses the pair unless `ask_deadline_s <= proxy_write_s - 40`, so every process that reads the file refuses
   it, and `python -m es.api` ends with status 2 before it serves.
2. **`claude_slots = 6` is in `config/llm.toml`**, from 1 to 6. A slot is one of six fixed lease subjects, so the count
   can go down without a migration.
3. **A plan whose `ask_concurrent` or `summary_concurrent` is not 1 is refused at start.** One lease row is one holder;
   any other number would be a promise that the table cannot keep. `python -m es.api` checks it before it forks.

### The turn and its calls

4. **The turn ends 2 s before its deadline, and its Claude call 2 s before the turn.** A reply that is slow then becomes a
   partial answer (§6.6) and not an error, and what follows the call still has time to run. Nothing in those last seconds
   waits for a database that does not answer: the turn's unwinding gets 1 s, the release of the lease and the storing of
   the answer 0.5 s each. The work itself goes on and ends when it can. For this the turn is a task of its own. It
   shares the request's context variables, because the check on the response reads there which display policy the turn
   read.
5. **The retry** follows a 429, another 5xx and a failure without a status (no connection, a broken one, no
   `message_start` in 10 s). It never follows another 4xx. The 10 s run from sending, not from the reservation. With less
   than 10 s left no call is made at all, so nothing is reserved for a reply that could not begin.
6. **A retry that cannot reserve is no retry**: the first failure stands. A vendor refusal for spend that only the retry
   meets is answered as one, with `llm-budget-exhausted`.
7. **The slot is freed when the Claude stream closes**, earlier than §6.5's step 10, because nothing after it uses Claude.
   **The `ask` lease is freed before `done` is sent**, so a client that asks again at once is not refused by its own
   finished turn.
8. **A retrieval runs to its own end although its turn was cut.** Voyage bills a call whether or not anybody waits for it,
   and a call that is not recorded is missing from the budget. Its own limits are short.
9. **A declined reply's last line is not judged.** The line that the decline cut can cite a document and so pass the gate
   as a sentence; the stop reason is read first (§6.6).

### The stream

10. **Three tasks.** The turn writes events to a queue and never waits for the client; a writer sends; a listener waits
    for the client to leave. A slow client therefore cannot hold a Claude slot longer than the turn does.
11. **The answer is stored before `done` is sent**, so a client that loses `done` can ask for it again. The one exception
    is decision 4's slow database, where the answer matters more than its replay.
12. **How a stream settles** (§8.6): `done` counts; `error` refunds, with the problem's status. A client that left counts,
    as a call when the turn holds its `ask_daily` unit and as a search otherwise; so does one that stopped reading until
    the deadline. A stream that the server cut with no outcome is refunded, and so is a JSON Ask.
13. **The cards are read twice**, for `documents` before the call and for `done` at the end. A sentence that cites a
    document which the first reading did not show is dropped. `done` is the last word: it may hold fewer sentences than
    were sent, when a document left in between, and none after `model_declined`.
14. **Negotiation.** The higher quality wins, then the type the header names more exactly, then JSON. So
    `application/json, text/event-stream` gives JSON and `text/event-stream, */*` gives a stream.
15. **The keep-alive goes out after 10 s of silence.** §9.5 allows 15; the rest is room for a late wake-up.
16. **The content type has no `charset`**, live and replayed alike, as §9.5 writes it. U+0085, U+2028 and U+2029 are
    escaped inside `data`, because some clients split lines at them.

### The contract

17. **An endpoint's events are part of its registry entry.** The OpenAPI document describes `text/event-stream` as a list of
    events, each one schema that names the event and its `data`. OpenAPI 3.1 has no form of its own for a stream; 3.2 reads
    a sequential media type as such a list. The shape check compares events by name, so a member lost from one event is a
    break although another event has a member of that name.
18. **The time from the first text to the first sentence** (REQ-C4-09) is one log line a turn and three counters (turns,
    the milliseconds to the first sentence, and those from the first text), because the metrics registry has no histograms.
    A JSON turn records it too.

### The process

19. **uvicorn runs with the 10 s of grace and the 75 s keep-alive that §9.5 names, and `api` has 12 s to stop.** No ticket
    named them. Without them a stopped container is killed with its streams open, and their turns would neither settle nor
    free their leases until these expire. The application's close waits for the requests that the server has cut.

## Consequences

- A turn that was killed with its process blocks its account for at most 100 s, the life of the `ask` lease.
- A client that asks for a stream and reads nothing is charged: it took the turn.
- A client that leaves during the retrieval frees its lease while that retrieval ends. For those seconds the account can
  have two retrievals running; `rate_minute` and `search_daily` bound them.
- With the database down at the deadline, a stream still ends in time. In JSON the problem also waits for the refund and the
  claim, as every endpoint's does, so it can leave after 90 s.
- The text of `done` can differ from the sentences before it. The API's documentation has to say that `done` replaces
  them.
- `es.llm.calls.open_call` is the only way to call Claude for text with §6.7's policy. M3.7 passes it `SUMMARY_CALL`.

## Alternatives considered

- **Writing to the client from the turn itself.** Simpler, but a client that does not read would hold the Claude stream,
  its slot and its reservation.
- **Holding a lease by a session advisory lock.** It would free itself with the connection, but a turn would then hold a
  database connection for 90 s.
- **A charge only for a stream that was read to its end.** §8.6 and §1.8 say otherwise, and a client could then leave just
  before `done` and pay nothing.
- **Leaving out the schema of the events until OpenAPI 3.2.** The stream would then be the one answer no check covers.

## Revisit trigger

- M4c.7's measurement on the VM: more or fewer than six streams fit, or a first sentence takes longer than the keep-alive.
- OpenAPI 3.2 is adopted: decision 17 takes its form.
- `ask_concurrent` above 1 for a plan: decision 3 and the lease's key.
- The SDK's own timeouts or retries change (ADR-046): decision 5.
