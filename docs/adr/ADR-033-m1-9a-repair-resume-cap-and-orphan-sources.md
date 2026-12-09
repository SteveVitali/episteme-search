# ADR-033: M1.9a: a resumed repair keeps one cap and one record, and a lifted suppression can make an orphan

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9a
- **Requirement ids:** REQ-C1-09, REQ-C3-15, REQ-D3-01
- **Spec:** Part 03 §3.5 (the 6-hour sweep), §3.6.3 (the lift); Part 04 §4.12; Part 10 §10.14

## Context
M1.9a's Phase-4 review (a fresh-context reviewer given the contract and the diff, 2026-12-09T08:20:37Z) found three statements of
ADR-031 that the code did not bear out. ADR-031 had already been committed on the branch, so it takes only a
superseded line. This record carries the corrections.
1. **Decision 7, the resume.** Each run of a halted repair built a new capped client with nothing spent, and counted
   spend and documents from its own start. A halt followed by a resume could therefore approach $1.00, and the
   resumed run's record would leave out the documents its earlier runs had embedded. The live run on S1 finished in
   one pass, so its figures were not affected.
2. **Decision 6, "only the defect makes an orphan".** A lifted suppression (`es/db/suppressions.py`, the restore)
   puts a removed, never-published document back to `pending` without an `embed` job. Once its old job has been
   purged, that document is an orphan.
3. **Decision 5, "reads `jobs` once per run".** `enqueue_orphans` runs the orphan query once per batch of 128; S1's
   repair ran it 57 times.

## Decision
1. **One cap and one record per repair.**
   - A repair's first run writes `repair-progress.json` to the work directory, holding its start and the documents
     it set out to embed.
   - A rerun reads that file. Its capped client starts at the embed spend since that start (`spend_calls`), and its
     record counts every document in the file.
   - The file is removed once the repair record is written.
2. **The cap's estimate** is §4.12's character estimate times 1.25. On S1 the estimate ran about 9% under the
   tokenizer.
3. **`s1 repair` refuses a projection over its cap** before any call. A stage that stops names the command to rerun.
4. **Orphans have two sources:** the pre-ADR-031 defect and a lift after the purge. The sweep clause handles both the
   same way, giving each an ordinary `embed` job. ADR-031's revisit trigger "the sweep ever counts an orphan in
   production (a second defect)" now reads: the sweep counts orphans in production that no lift explains.
5. **The orphan query** runs once per batch of 128. This is harmless at today's sizes, and ADR-031's revisit trigger
   on the size of `jobs` stands.

## Consequences
- `tests/pipeline/test_eval_s1.py` exercises the full path: it halts a repair after real requests (one document a
  request), resumes it under the same cap (no further request is sent, and the spend since the first start stays
  within the cap), completes it, and checks that the record counts every orphan.
- **Supersedes in part ADR-031:** decision 5's "once per run", decision 6's "only the defect" sentence and its
  revisit trigger, and decision 7's cap and record on a resume.

## Alternatives considered
- **Rewriting ADR-031:** refused by the append-only rule. ADR-031 is committed, and the S1 repair record names a
  commit that contains it.
- **Leaving the resume as it was:** the contract's stop ("halt if the actual total reaches $0.50") would not hold
  across a halt.

## Revisit trigger
A repair that is resumed in production use, or a second constructed source of `pending` documents with no job.
