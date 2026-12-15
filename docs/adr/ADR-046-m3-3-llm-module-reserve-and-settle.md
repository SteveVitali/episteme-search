# ADR-046: M3.3: the LLM module, its pinned client, and reserve and settle: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.3
- **Requirement ids:** REQ-A2-04, REQ-A3-10, REQ-A3-14, REQ-B2-10, REQ-B2-27, REQ-B2-38, REQ-C1-15, REQ-C4-01,
  REQ-C4-02, REQ-C4-04, REQ-C4-06, REQ-C4-16, REQ-C4-17, REQ-C4-18, REQ-C4-26, REQ-D1-04, REQ-D1-09
- **Spec:** Part 06 §6.1, §6.2 "Input cap", §6.6, §6.9, §6.10, §6.13, §6.15; Part 03 §3.8.1, §3.9.2; Part 02 §2.5,
  §2.10; Part 09 §9.2, §9.7; Part 11 §11.3

## Context

M3.3 builds the one door to Claude. M3.4 (budgets), M3.5 (Ask), M3.6 (streaming), M3.7 (summaries) and M3.9 (prompt
version 2) all call through it. The spec fixes the signature, the request settings, the amounts and the outcome table.
It leaves the points below to the implementer.

## Decision

1. **One entry point, two request types.** `es/llm` holds `client` (the only caller of the SDK), `builder` (the only
   reader of article text for Claude), `rights`, `spend`, `system_prompt` and `startup`. `call_claude` is a method of
   `Claude`, one object per process that owns the SDK client and the connection source; its four keyword arguments
   are §6.1's. `request` is a `CountRequest`, which returns a count, or a `FittedRequest`, which returns the open
   stream. `fit` (§6.2's cap loop) produces the `FittedRequest`. `call_claude` refuses one whose size is below the
   system prompt's own or over its route's cap, so a hand-made size cannot under-reserve.
   `prompt_rights` must name exactly the documents the request holds. Missing, extra or denying rights are a 500
   `contract-violation` before the SDK client is even built. `NO_DOCUMENT_CONTENT` is the explicit value for a
   prompt that holds no document.
2. **The pin is built for `httpx2` as well.** The locked Anthropic SDK (2.16.0) is built on `httpx2` and rejects an
   `httpx` client. `es.vendors.pinned` therefore offers `pinned_async_client_v2`: the same `HostPin`, the same
   refusals, on the other library. `httpx2` becomes a direct dependency at the version already locked, so no locked
   version moved. The SDK gets its base URL explicitly, because it would otherwise read one from the environment. Its
   retries and tracing are off, and its three loggers are held at WARNING, because at DEBUG they write request bodies.
   The `host-binding` lint covers `httpx2` and requires both `http_client` and `base_url` on an SDK client.
3. **Configuration.** `config/llm.toml` holds the model, the empty fallback list, and each route's effort and
   `max_tokens`. The `api` start command checks it against `config/prices.toml` and records a changed price table in
   `audit_log` (action `prices.change`) before uvicorn forks. A release so writes one row, not one per worker.
4. **How a call that never reached Anthropic settles.** §6.9's table has no row for a connection that was never
   opened. A failed connect, a connect timeout and a full pool are `released` at 0 with the code `not_sent`, because
   the state is known: nothing was sent. Every other transport failure before `message_start` is `orphaned` at the full
   reservation, as the table says. An `error` event before `message_start` is `orphaned` as well, which errs high.
   An HTTP error whose body breaks while the SDK reads it is still an HTTP error response: it is `released` at 0 with
   the code `http_error`. Its status is lost in the SDK, so the error carries none.
5. **Settlement belongs to the stream.** `ClaudeStream` settles its reservation once, however it ends: complete,
   broken, or left early by its caller. The write runs in its own task, so a cancelled request still settles. M3.6
   implements deadlines and disconnects by leaving the `async with` block, and needs no second settlement path. A
   failed write logs `ALERT llm-settlement-failed` and leaves the row to the sweep. The same holds for the clean-up of
   a caller cancelled while its reservation commits: the row is `released` at 0 and the unit is given back, because
   nothing was sent. A stream that ended with `message_stop` is complete even when its connection then fails. One that
   never reported its output settles at full output, because `message_start`'s output count is only a placeholder.
6. **Missing budget rows.** `period_cap(conn, budget, day)` is the function §6.9's step 1 calls for a missing row. It
   returns M1.5's configured cap for `variable_month` and nothing for `llm_day` and `llm_month`. Until M3.4
   supplies those values, a reservation that finds one missing is refused, so no Claude call can be made
   without a seeded budget.
7. **Usage above the reservation is recorded as billed.** Settled ≤ reserved holds whenever the input is at most the
   counted N and the output at most `max_tokens`; a property test shows it. If the provider ever reports more,
   `spend_calls` and the budgets keep the true cost and `ALERT llm-settled-above-reservation` is logged. Clamping
   the amount would hide real spend from the cap.
8. **`llm-budget-exhausted` carries §6.10's reset now.** The problem's schema requires `retry_after` and
   `quota_reset`, so this ticket computes them: the next 00:00Z when only `llm_day` refused, else the first of the
   next month. A vendor refusal uses the later of the two, because the vendor's own reset is not in a field that can be
   read. M3.4 builds the suspension state on the same function.
9. **How the vendor's refusals are recognised.** The 429 is matched on its `enforced_spend_limit_reached` code. The
   usage-limit 400 has no code (§9.2), so it is matched on the words "usage limit" in the error message. A message
   reworded by the vendor would be an ordinary `http_400`: nothing is billed, and the block is not set. A refusal
   met by `count_tokens` also ends the call, so the vendor is asked exactly once.
10. **The account's unit.** `es.shell.metering.AccountUnit` takes one unit of a daily quota and gives it back.
    `call_claude` takes it before the reservation and returns it when the reservation fails. The charge leaves the
    request before the refund is written, so step 13 does not refund it a second time. If both fail, the account has
    paid one unit too many, which is the direction `quota_check` tolerates.
11. **What a static check can show.** Three rows join the lint harness: `prompt-rights` (every `call_claude` names
    `prompt_rights`, and `es/llm/client.py` alone imports the SDK, inside `es/llm` too), `prompt-builder` (article
    text and request building stay in `es.llm.builder`) and
    `system-prompt` (no interpolation in the prompt, no second copy of it). They read names in the source. The checks
    at run time in decision 1 stand behind them.

## Consequences

- The worker's job registry does not load the SDK; a test holds that. `ApiServices` imports it when the `api` is wired.
- M3.4 fills `period_cap` and reads `llm_vendor_block`. M3.5 and M3.7 call `read_documents`, `build`, `fit` and
  `call_claude`. M3.6 wraps the stream with its deadline, retry and slot, and decides whether `http_error` is retried.
  M3.9 adds `system_v2.txt` with its hash.
- Two pinned HTTP libraries exist until the Voyage client moves to `httpx2` or the SDK moves back. The client
  inventory test lists both.
- No Anthropic call was made for this ticket. The four recorded streams carry the spec's measured token counts inside
  event shapes written by hand from the streaming format. M3.9's evaluation run makes the first live calls, and is the
  first check of those shapes, and of the usage-limit wording in decision 9, against the provider.

## Alternatives considered

- **Raw HTTP on the existing `httpx` pin.** It avoids a second library, but this service would then own the
  streaming parser and the error classes that the SDK maintains, and REQ-C4-01 names the SDK.
- **A settlement call in each caller.** M3.5, M3.6 and M3.7 would each have to reach it on every path, cancellation
  included. A stream that settles itself has one path.
- **Creating the missing `llm_*` rows with a placeholder cap.** Any number chosen here would be a budget value, which
  is M3.4's decision. A refusal cannot overspend.
- **Clamping a settlement at its reservation.** See decision 7.

## Revisit trigger

- The Anthropic SDK changes its HTTP library or its error classes (decisions 2 and 9).
- `ALERT llm-settled-above-reservation` fires once (decision 7): the count or the price row is then wrong.
- A live usage-limit refusal arrives as an ordinary `http_400` (decision 9).
