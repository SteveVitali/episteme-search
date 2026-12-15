# ADR-054: M3.8: answer evaluation and its entry to Claude: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.8
- **Requirement ids:** REQ-D3-18, REQ-D3-19, REQ-D3-23, REQ-D3-30, REQ-F3-13, REQ-F3-14, REQ-F3-15, REQ-F3-18
- **Spec:** Part 06 §6.1, §6.5, §6.9, §6.13; Part 10 §10.10, §10.12, §10.14, §10.15; Part 11 §11.3

## Context

M3.9 runs the product's Ask and summaries over S1, labels the answers with two models, calibrates the judge and reads the
GATE-G2 gates. Evaluation may reach Claude only through `es/llm`, with its own key and with a reservation for every call
(I-3). Part of the runs go by Batch. The product has no Batch path, and the spec does not say how evaluation gets one.

## Decision

### The entry to Claude

1. **`es.llm.evaluation.EvaluationClaude` is a subclass of the product's client.** The product's Ask and summary code runs
   on it in process, unchanged. Rights, route, size, reservation and settlement are the product's own code. Two small
   steps of `es/llm/client.py` became methods for it (`_worst_case`, `_stream`); what they do did not change.
2. **A Batch turn runs twice.** The first time, its request is held and the turn ends with `held_for_batch`. `submit`
   reserves and sends what is held, `collect` settles it and keeps the replies, and the turn run again finds its reply.
   A summary that fails the gate asks for a second reply, so summaries may need two Batches. A turn that asks for more
   than the run allows fails alone; the others stand.
3. **A known reply is never paid for twice.** Replies are kept by the hash of the whole request. A streamed reply is
   recorded the same way, which is how M3.9 gets its recordings. `write_replies` keeps them between two sittings.
4. **Batch prices are half, for the reservation too.** A Batch that the vendor may have taken without saying so is
   settled at its full reservation. `Submitted` is handed to the caller before the wait, so another process can collect it.
5. **The evaluation database's month budget is the stop figure**, with no daily share: the stop rule has already admitted
   the run. A client also spends no more than the estimate of the calls of its kind, streamed or by Batch, that the stop
   rule admitted; past that it raises `AllowanceError` and the operator is asked. The stop rule itself, the evaluation mark of the database and the key are checked in
   `es_eval.answerrun.connect`.
6. **No product module may import the entry**: the lint row `evaluation-entry`.
7. **A ledger row holds what the call was settled at.** Tokens at list price would be wrong for cached input.

### Checks and replay

8. **The second implementations are independent of the product's gate**, not of its data: they read the same pack and the
   same cue list. Check 6 asserts that the refusal follows from the reply as §6.6 maps it, and that an item which names
   its expected outcome gets it (GA-N, GA-X). For GA-U, §10.10's table asks for an exact outcome per item and its gate for
   80%. Both cannot be asserted, so how often the model abstains is the gate's question.
9. **The verdict file holds the rules as well as the verdicts**: k, the gate rules version and the cue list's hash. A
   change of k fails although no recorded verdict moves, until the file is rewritten with a reason.
10. **A reply is recorded only when no run of k words of a pack document, and no headline, stands anywhere in it.** The
    gate's verdicts are not enough: it drops an uncited line before the guard reads it, and the guard does not cover
    headlines. Recordings are in git (I-6).

### Labels, judge and flags

11. **`names_person` is the labelers' answer, and one of the two is enough.** It decides which sentences the operator
    reads, so a doubtful one is read.
12. **A failed or passed competence check is a calibration record** under the labeler's fingerprint. `open_session`
    already refuses a role without a passing one.
13. **A settlement belongs to a sentence, by its hash.** Item ids come back in each run with other sentences.
14. **The smaller perturbation check (§10.14's third cut) is half**: 20 perturbations, 18 to be caught.
15. **The held reserve is never released by the code alone.** `admit` applies the fourth cut only when its caller says that
    the operator allowed it.
16. **An abstention gate needs both its sets** (GA with GS-T, GA-U with GS-U). A missing set is an error, not a pass.
17. **The report's schema is closed.** It has no member for a shared-vendor figure (Q-104), and a figure that was not
    measured is null and named with a reason.

## Consequences

- M3.9 writes no code that calls Claude. A run stopped halfway goes on from its stored replies.
- A Batch turn retrieves twice. If the second retrieval gives another pack, the request is another one: the first reply was
  paid for and is not used, and the turn needs one more round.
- A change of the product client's `_open`, `_reserve`, `_settle` or `_stream` can break evaluation. The tests of
  `tests/db/test_evaluation_claude.py` run the product's Ask and summary on both paths and show it.
- The text scan takes six words in a row as article text. A report that has to quote a long official name can be refused.
- Until M3.9 there is no recording, and tier 2 compares the rules only.

## Alternatives considered

- **A second client for evaluation.** It would repeat the checks, the reservation and the settlement, and the two would
  drift apart. Evaluation would then measure another client than the one that ships.
- **A Batch mode in the product's client.** The product has no use for it, and I-3 would then depend on a flag.
- **Evaluation through the deployed API.** M3.9 runs on S1 on the build machine, with another key; the API has no Batch.
- **A verdict file without the rules.** A raised k would pass whenever no recorded reply is near the limit.

## Revisit trigger

- The provider changes Batch prices, or a Batch result's form: decisions 2 and 4.
- The product's client gains another way to send a request: decision 1.
- A labeler fails the smaller check by one sentence: decision 14.
