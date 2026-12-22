# ADR-056: M3.9 pass 1: how the answer sets are made, and how the pass keeps to its go

- **Status:** Accepted
- **Date:** 2026-12-16
- **Ticket:** M3.9
- **Requirement ids:** REQ-D3-03, REQ-D3-04, REQ-F3-13, REQ-F3-14
- **Spec:** Part 10 §10.6, §10.7, §10.10, §10.14; Part 06 §6.11

## Context

M1.9 left GA, GA-N, GA-U, GA-X and GSum to this ticket (its open problem (a)). §10.7 gives their sizes, shares, tag minimums
and reviewers, and leaves open how a multi-document question is drafted, where an absent story comes from, who labels an
item that no model judged, and how the adversarial documents are kept. ADR-055 planned the calls and their caps. This
record says how the sets were built and how the pass is held to the operator's go.

## Decision

1. **GA is drafted in three kinds.** 48 *story* drafts show Luna the anchor and the nearest document of up to two other
   outlets (cosine 0.75 or more, the product's own similar-documents query). 16 *wire* drafts anchor on items with four or
   more eligible copies. 16 *deep* drafts show up to 2,000 words of a long document. The kind sets the tags `wire-heavy` and
   `deep-detail`; Luna gives the others. A draft that copies eight words in a row of any document it was shown is dropped,
   and a later round replaces it. An item's anchor list holds the anchor alone.
2. **No outlet gives a draw more than three anchors**, since a few outlets publish a large part of S1.
3. **GA-U's absent half is anchored after S1**, on GS-U's post-snapshot days and database (ADR-037). The validator takes
   `kind:absent` items of GA-U from those days and no others. Its near misses are anchored on short S1 documents, so that a
   labeler who reads 600 words has read all of the anchor.
4. **GA-U's confirmation reads what Ask would read**: the six documents that the product's retrieval finds on S1. Both
   labelers must say that the question is not answered, and for a near miss also that its story is there. They are not told
   which kind a question is.
5. **Two construction rules join the closed registry** (§10.7 as amended by Q-105): `authored-item` for GA-X and
   `stratified-draw` for GSum. Nobody judged those items, so naming a model or the operator as their labeler would be
   untrue. Each rule labels its own set only, and neither carries the model-label banner.
6. **GA-X's documents are authored Python data** (`es_eval.adversarial`) on `.example` outlets, like the synthetic corpus of
   the early measurement. The `eval-text` lint refuses article-like fields in data files, rightly. They are not in S1: pass 2
   loads them into an evaluation database for its runs.
7. **GSum is drawn by scope, split and length class** (under 350, 350 to 699 and 700 words or more), redrawn by seed until
   the classes are equal.
8. **The pass is held to the go as a whole.** `answerpass.within` adds this pass's ledger rows to a session's worst case and
   refuses it past $17.39, beside the stop rule. Inside that total a step may make more calls than ADR-055 planned for it.
9. **Pass 1 states a standard deviation and no mean.** Sigma for GA comes from the pilot's 10 answers: the share of supported
   sentences and the completeness of an answer, by labeler and averaged. The means are what the gates read, so they are not
   computed.

## Consequences

- The sets can be built again from the seed, the plan and the stored replies. Drafts, reviews and verdicts stay outside git;
  the golden files and `eval/reports/m3.9-sets.json` hold the result.
- A run after a frozen set changes needs a new `run.json`: the pilot's pins name the commit that holds the sets.

## Alternatives considered

- **Draft multi-document questions from one document.** The question would be multi-document by chance only.
- **Make absent stories by asking about invented events.** A false premise is another failure than a missing story.
- **Keep GA-X's documents in a JSON fixture with an exception in the lint.** The exception would also admit real text.

## Revisit trigger

- The sets are redrawn for another snapshot.
- More than a quarter of the near misses turn out answered at their confirmation.

## Notes

- **2026-12-16, after the pass.** (a) The answers that are labelled are R1's first items, dev items in the set's order and
  then test items, until 24 have a sentence to label. No reserve item runs. (b) `answers freeze --drop id=reason` leaves a
  draft out for a stated reason. Three questions about private individuals and one second question on the same story were
  left out so; `eval/reports/m3.9-sets.json` names them. (c) Later drafting rounds filled the places of drafts that copied a
  document or failed their check: 132 drafts in all, where ADR-055 planned 107.
- **Sigma's sample.** 8 of the pilot's 10 Asks gave an answer with sentences to label, so decision 9's sigma rests on 8. The
  report gives it over all 24 labelled answers as well.
- **What the pilot's report withholds.** Each item's outcome and the labelers' agreement figures are left to pass 2. Counted,
  the outcomes are the abstention figures, and kappa beside the raw agreement gives each label's share. Gates read both.
  The report of sigma gives the count of disagreements only.
