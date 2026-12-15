# ADR-047: M3.4: one pacing routine, the shut-off and the feature state: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.4
- **Requirement ids:** REQ-B1-28, REQ-C4-19, REQ-C4-20, REQ-C4-21, REQ-D2-02, REQ-F3-01, REQ-F3-05
- **Spec:** Part 06 §6.8 "EP-05 in order", §6.9, §6.10; Part 10 §10.4, §10.5; Part 05 §5.11.1; Part 03 §3.8.1, §3.9.2;
  Part 01 §1.7, §1.11, §1.13.2; Part 08 §8.6, §8.7

## Context

M1.5 paced the Voyage rows and M3.3 reserved on the Claude rows, with a seam for their caps (ADR-046 §6). This ticket
gives both one formula, shuts generation off when a budget is spent, and shows each feature's state before a
reservation fails. M3.5 (Ask), M3.6 (leases), M3.7 (summaries), M4a (MCP) and M4b.2 (console) call what it builds. The
spec fixes the formula, the reset table, the test of the state and the quota order. The points below were left open.

## Decision

1. **One pacing routine over a `Line`.** A vendor's `Line` (`VOYAGE`, `LLM` in `es/search/budget.py`) is its day row and
   its month row; `variable_month` belongs to both. `pace(conn, config, at, line)` creates missing rows and applies a
   changed month cap. §10.4 writes Voyage's formula without `reserved` and §6.10 writes Claude's with it; the code
   subtracts `reserved` in both, because Voyage never reserves and its column is always 0. The reservation calls
   `pace` when it meets a missing row or a changed cap, so `period_cap`, the seam of ADR-046 §6, is gone.
2. **Configuration is the truth for the month caps.** The 00:00Z job, a reservation, a Voyage reader and the feature
   state each compare the stored cap with `[budgets]`, and the first to see a difference applies it. This is what
   M1.5 did for `voyage_month` (ADR-017). A cap edited by hand in the table is therefore put back by the next reader:
   an operator changes `config/quotas.toml`. `variable_month` stays the exception of §10.5: a lower stored value, the
   capper's cut, is never raised.
3. **A reservation paces at most twice.** The second time covers a period that turns between the pacing and its
   reservation. While a deploy runs processes on two configurations, each puts its own cap back, so a third attempt
   may still meet a cap that is not its own. It then reserves under the lower of the two caps, so the contest never
   looks like a spent budget, whose reset could be weeks away. If a row is still missing, nothing is reserved and the
   answer is 503 `service-unavailable` with a short retry and an alert.
4. **When the vendor block is in force.** A block holds from the time stored in `instance_state.llm_vendor_block` to the
   first of the next UTC month. The comparison is made wherever the block is read, so a late job does not prolong a
   block. The `budget_pacing` job deletes a block of an earlier month; §3.8.1 names no other job for it. The delete
   compares the value it read, so a block set again meanwhile stays. A stored value that is not a time holds until
   the operator clears it: it cannot be shown to be past.
5. **The reservation checks the block itself**, inside its transaction. The feature state alone would leave a gap
   between the check and the call.
6. **The feature state.** `BudgetSuspension` compares the three rows and the block with the route's standard worst case,
   which it derives from `config/llm.toml`, `config/prices.toml`, the input cap and the system prompt. One rule,
   `resets_at`, gives `resumes_at` and the refusal's `quota_reset`: the next 00:00Z when `llm_day` alone is short, else
   the first of the next month. Reading the state creates a period's missing rows, as a Voyage read does, so it
   resumes at the turn of the period with no job. The object belongs to the process's `Claude` (`Claude.suspension`),
   and EP-15 reads that one, so the state and the reservations follow the same configuration. If EP-15 cannot read it,
   the answer is 503 `service-unavailable`, as for its counters.
7. **`count_tokens` is refused while the feature is suspended.** Counting costs nothing and reserves nothing, so it
   would still reach the vendor at a budget of 0 or under the block. AC4 asks for no provider call. The state compares
   with the standard worst case, so a short article is refused in the last cents of a budget that its own smaller
   reservation would have fitted. That agrees with the `suspended` that EP-15 shows.
8. **The Ask sequence is one function.** `es.shell.generation.admit_ask` charges `search_daily`, prechecks `ask_daily` and
   asks the feature state, in that order, and returns the `ask_daily` unit not yet taken. `call_claude` takes it just
   before the reservation and gives it back when that fails (ADR-046 §10). M3.6 puts the lease before it. The precheck
   takes nothing, so two turns can pass it on the last unit; the take decides, and the later one is a 429. The precheck
   marks the quota as touched, so `Episteme-Quota` names `ask_daily` on an Ask that abstains. A summary needs no
   sequence: §6.8 takes `summary_daily` before it claims the cache row, with `generation_unit`. A unit that is held is
   not taken again, so that route may still pass it to `call_claude`.

## Consequences

- A Claude budget is changed in one file. A process reads it when it starts, so it takes effect at the first
  reservation, reading of the state or 00:00Z job of a restarted process. `variable_month` is never raised within a
  month (§10.5), so a raised `llm_month` can still meet that row until the month turns.
- M3.5 and M3.7 call `admit_ask`, `generation_unit` and `refuse_if_suspended`; they need no budget logic of their own.
- A count reads three budget rows and the block more than before; EP-15 reads them once for each of its two features.
- **What sustained excess does to the last days of a month.** The fixture of AC6 spends a month at twice the
  design's rerank traffic. Rerank yields first every day and no Claude cap moves. But `voyage_month` is nearly spent
  by the end, because pacing at 1.5 lets early days use more than an even share. On the last day there is then too
  little left even for the documents: in a page-by-page model the queue pauses for the last 15% of that day's
  documents, which stay lexically searchable until the month turns. The embedding reserve of §10.4 protects one day,
  not the days after it. This is the order the spec sets, so nothing was changed here; the ledger records it as a
  finding.

## Alternatives considered

- **A second module for the Claude rows.** The formula, the add-back and the creation of rows would exist twice, and
  `variable_month` would have two owners.
- **Applying a changed cap only in the 00:00Z job.** A lowered cap would then bind a day late.
- **A feature state held in memory.** Each API process would have its own, and a state read from the rows needs no
  invalidation.
- **A separate job that clears the block.** A new job kind for one delete a month, in the same minute as
  `budget_pacing`.

## Revisit trigger

- EP-15 or the console reads the state often enough for its queries to show in the database's statement statistics.
- A Voyage month ends with the document queue paused: raise the reserve or the cap (§10.4's operator ruling).
- A third LLM feature, or a second paid LLM vendor, appears.
