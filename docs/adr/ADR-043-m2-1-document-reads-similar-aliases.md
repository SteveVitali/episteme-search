# ADR-043: M2.1: the document reads, similar documents and aliases: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-14
- **Ticket:** M2.1
- **Requirement ids:** REQ-A3-30, REQ-B1-19 (its M2 clause), REQ-B1-23, REQ-B1-24, REQ-C2-18; REQ-D3-15 (found
  later, reported here)
- **Spec:** Part 01 §1.5.1, §1.6.3, §1.6.4, §1.9.1, §1.9.2, §1.10.2 to §1.10.4; Part 03 §3.3 (aliases), §3.5.4, §3.10;
  Part 05 §5.7, §5.8; Part 06 §6.8 "Validity"; Part 10 §10.7 "GS-M similar", §10.9

## Context

M2.1 registers EP-02, EP-03 and EP-04, builds the one alias function and the one validity read of the summary cache,
and writes the GS-M report. The spec fixes the shapes and rules. It leaves seven points to the implementer. Each
point below is decided once, so that M3.3, M3.5, M3.9 and M4a reuse the code and do not redecide.

## Decision

1. **The alias function reads §3.10's shape.** `es.db.aliases.survivors_of` joins `document_aliases` to
   `listable_documents` on the survivor. A merged id whose survivor is not listable (removed, expired, pending) is not
   followed. It is then the id as given, which matches nothing, so it answers 404 like an id never stored, and no
   `document-merged` notice names it. After the survivor's deletion, the foreign key's `ON DELETE CASCADE` removes the
   alias row. M3.5 (Ask's citations) reuses this function; it is the only reader of `document_aliases` on the request
   side. §3.10's "Lookup by URL" statement (`BY_URL_SQL`, EP-03's `url` form) sits beside it in `es/db/aliases.py`,
   and the query-shape tests (REQ-F2-13) run both shipped statements. EP-04 resolves its anchor inside
   `es.search.similar` and adds its notice through the same builder as EP-02 and EP-03 (`es.api.merged`).
2. **The current summary versions come from the services, and none means fail closed.** The validity read
   (`es.db.summaries.valid_summaries`, one statement, `VALID_SQL`) binds the current model, `prompt_version` and
   `guard_version`. Their sources do not exist yet: the prompt version and the generator's model arrive with M3.3,
   and the guard's `pipeline_versions` id with the generation path that M3.3 to M3.5 build. M3.7 completes REQ-C4-15
   on top of this read and adds no second one (deliverable 5). Until a source exists, `ApiServices.summary_versions`
   is `None` and the read returns no row. Every card shows
   `summary: null` with `summary_status` from §1.9.2. Tests plant rows under fixture versions (`FIXTURE_VERSIONS`).
   A failed row stands for 7 days (`FAILED_STANDS`, §6.8). A `generating` lease is never valid. The document side is
   `llm_eligible_documents` (§3.5.4 "summary validity"). The lint row `summary-validity` refuses any other read of
   `summaries` in product code. A `DELETE FROM summaries` is a write and passes.
3. **A generated summary's `provenance.source_id` is null.** §1.9.1 gives `Summary.provenance` the provenance shape.
   Generated text has no outlet, so `source_id` and `source_version` are null, as an Ask turn's are. The other members
   are `derivation: generated`, `method_kind: llm`, `derived_from: [the document's logical id]` and `retrieved_at` =
   the row's `generated_at`.
4. **EP-03's cursors are inert, and it returns one node per document.** §1.10.3 makes EP-03 a connection with no next
   page. Each edge carries a keyset cursor of its position (endpoint 3, the request's parameter hash), so the
   connection shape holds. No request accepts it, because `first` and `after` are unknown parameters. Requested ids
   that resolve to the same document (a merged id and its survivor) give one node, in the order of first appearance.
   `ids-not-found` lists the ids as requested that matched nothing. The `url` form never adds that notice: 0 nodes is
   its answer.
5. **EP-04's later page compares the anchor as resolved now, and its hash includes the requested id.** The cursor's
   parameter hash covers the path id as requested plus the query. The later page resolves the path id through
   `survivors_of` again and requires the set's `kind` to be `similar` and its `anchor_id` to be that survivor. If the
   alias's survivor changes, or the cursor came from the survivor's own path, the answer is the one 400
   `invalid-cursor`. EP-04 reuses EP-01's lifetime (30 minutes), metering variants and frozen-set paging (`frozen_page`,
   `hydrate`). A later page re-applies removals through `listable_documents` and makes no scan. `hydrate` reads the
   summary cache through the same validity read for EP-01's and EP-04's cards, so a document shows the same summary on
   every surface.
6. **The GS-M report runs unlabelled at M2.1.** GS-M's labels are the judged top 10 of EP-04 for each seed. That needs
   a paid labelling run, and M2.1 is offline ("Money"; I-5). The ticket's Notes say what happens without labels. The
   report runs the product's §5.8 code on S1 for the 30 seeds at a pinned commit. It records each top 10 as `url_key`
   and score, and prints the gap: P@5 and nDCG@10 null, `judged@10` 0, labelers "none", verdict
   `undecided: unlabelled`, with the banner. S1's `spend_calls` and `eval/ledger.jsonl` must gain no row. One kind-V
   row, D-M2.1-1, carries the labels and the re-scored report to M3.9, before GATE-G2. `es-eval gsm --labels` computes
   the figures once the labels exist. The headline-lexical variant of §10.9's row is compared at that point too, since
   without labels there is nothing to compare it on.
7. **Small additive refactors of M1.5's and M1.6b's code; the `scan_sql` change is a deviation.** The contract puts
   "any change to … the dense scan (M1.5)" out of scope. §5.8 step 2, however, needs `document_id <> $self`, and for a
   grouped anchor the group predicate, inside the scan's inner query and before its `LIMIT` (I-2: filters before
   any `LIMIT`). `es.search.dense.scan_sql` therefore takes an optional `extra` string of predicates and appends it
   to the inner query's `WHERE`. With no `extra`, the statement EP-01 runs is byte for byte the same. The
   alternative, a copy of the scan statement in `es/search/similar.py`, would be a second dense scan. `es.api.routes.search` makes `parameter_notices` and
   `account_of` public and factors `frozen_page` out of its page builder, which EP-04 shares. EP-01's statements and
   responses are unchanged: its contract tests and the wire-shape history check pass.
8. **Size: over the budget, and not cut (a deviation).** The contract's budget is ≤ 1,300 changed lines, excluding
   OpenAPI snapshots, fixtures and the report. Product and evaluation code is 1,121 changed lines (`es/` 827,
   `eval/` 294), inside it. With the tests the change is 2,336 lines (tests 1,215, of which 182 are the shared test
   corpus and fixture-document helpers). Three things push the tests up: AC2 to AC8 ask for one test per clause on
   each of three endpoints; the M1.3 tests have to move off the fixture document entries once the real endpoints are
   registered; and REQ-B2-19's property test spans the document and similar paths. The contract's Notes name a
   run-time cut (EP-02, EP-03, aliases, provenance and the validity read first; EP-04, GS-M and the exit report
   second), through `decompose-spec mode=extend`. It was not taken: the work fit the working set, the product code is
   inside the budget, and the overrun is tests. As at M1.8c and M1.10, the overrun is recorded rather than cut.

## Consequences

- M3.3 and M3.5 set `summary_versions`. When they do, summaries appear on EP-02, EP-03 and EP-04 with no change here.
  M3.3's lease writer joins `SUMMARY_READERS` in `tests/lint/reads.py`, with its reason.
- A merged id with a non-listable survivor gets no `document-merged` notice. Telling a client that the id was merged
  into a removed document would reveal the removal, which REQ-B2-19's "nothing tells them apart" forbids.
- §10.9's similar-documents revisit verdict stays open until M3.9. GATE-G2 reads it from the re-scored report.
- The tests that M1.3 wrote against fixture EP-02 and EP-03 entries now call the registered endpoints. The fixture
  entries are gone from `tests/support/canary.py`.

## Alternatives considered

- **Follow an alias to a non-listable survivor and answer 404 with `document-merged`.** Rejected: the notice would
  tell a suppressed document apart from an unknown id (REQ-B2-19, REQ-B2-07).
- **Hard-code the summary versions now.** Rejected: the values belong to M3.3 and M3.5. A guessed value would render
  rows that the real versions later invalidate, or would hide valid ones.
- **EP-03 without cursors.** Rejected: `Connection` requires a cursor on each edge, and the wire shape is the
  registry's.
- **A paid GS-M labelling run inside M2.1.** Rejected: the ticket is offline, and the labelling run is M3.9's.

## Revisit trigger

M3.3 or M3.5 supplying the current summary versions (§2); M3.9's labelled GS-M report reading P@5 below 0.6, or a
headline-lexical variant winning by 0.05 nDCG@10 or more (§6; §10.9 reopens §5.8); any change to §3.3's alias rule or
§1.10.3's cursor rule.
