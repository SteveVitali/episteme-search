# ADR-055: M3.9 pass 1: the plan behind its spend estimate

- **Status:** Accepted
- **Date:** 2026-12-16
- **Ticket:** M3.9
- **Requirement ids:** REQ-D3-11, REQ-D3-26
- **Spec:** Part 10 §10.7, §10.8, §10.10, §10.14; Part 11 §11.2

## Context

M3.9's first paid call waits for the operator's go on an estimate that the harness prints. The tooling of M3.8 has the
stop rule and the worst case of a call, but no plan to apply them to. The spec leaves four things open: where the labelled
answers that the pilot does not make come from, how the GA drafts are reviewed, how many GA-U drafts are needed, and the
token caps.

## Decision

1. **The plan is code** (`es_eval.answerpass.pass_one`): one step a session, with its model, calls, token caps and expected
   usage. `es-eval answers estimate` prints it. The sessions of pass 1 take their caps from it, so what was approved is
   what can be spent.
2. **The label set is completed from R1's dev items.** §10.10 wants 24 answers and 15 summaries; the pilot makes 10 of
   each. 14 Asks and 5 summaries of R1 run in pass 1, by Batch, on §10.14's line 7. They are R1's own requests with prompt
   version 1, and their replies are stored, so pass 2 does not pay for them again as long as retrieval gives the same pack.
   14_D3's calibration table says the same ("from the pilot and R1's dev items"). No Ask gate is read from them in pass 1.
3. **Astra reviews ten GA drafts in a request.** One request a draft would spend more on reasoning than on review. Ten is the
   size of §10.8's packets.
4. **GA-U has 20 drafts for 16 items**, because both labelers must agree on each.
5. **Output caps are at least twice the expected output.** The expected figures of lines 11, 12 and 15 are those behind
   §10.14's budget (18_F3 F5). At the caps the whole of pass 1 still fits the stop rule.
6. **The estimate also projects the whole budget**: the ledger, pass 1 as expected, the later lines at their budget, and the
   held reserve.

## Consequences

- Lines 14 and 15 are expected above their budget (1.13 against 0.70 and 1.25 against 1.00): drafts that fall are reviewed
  too. The projection then uses the whole stop figure. Anything above the expected usage will have to come out of a cut or
  the reserve, which is the operator's.
- A step that proves larger than its cap stops its session. Its cap is changed here, and the estimate is printed again.

## Alternatives considered

- **Label the pilot's 20 outputs only.** The judge's calibration would rest on about half of the sentences §10.10 plans.
- **Admit each session alone, with no plan for the pass.** The operator would approve a figure without its parts.
- **A wider cap for the labelers.** Pass 1 would not fit the stop rule at its worst.

## Revisit trigger

- The pilot's output tokens run 50% above the expected ones (§10.14 stops the plan for a new estimate).
- Astra refuses the effort `xhigh` at its first call.
