# ADR-024: M1.8b: the S1 evaluation database, the golden-set composition, pools, calibration, reference labeling and metrics

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.8b
- **Requirement ids:** REQ-A3-26, REQ-D3-03, REQ-D3-06 (stamped); serves REQ-D3-01, -10, -14, -15, REQ-F3-09, -10,
  -11, -19, REQ-C2-09 (stamped by M1.9)
- **Spec:** Part 10 §10.6, §10.7, §10.8, §10.9, §10.15; Part 05 §5.3; Part 11 §11.1, §11.4.6

## Context
M1.9 runs the first search evaluation: it builds snapshot S1 (21 days of CC-NEWS through the product's own ingest and
embed stage), draws and reviews the golden sets, pools and judges, calibrates the judge, has Opus label the reference
slice, and computes the gate metrics. This ticket ships those tools offline, proven on fixtures. The spec fixes what
they compute; it leaves open how the evaluation database is created and rerun, where the window comes from, how a
manifest proves re-materialization without storing text, how the operator's Claude Code sessions are kept off an API
key while nothing under `eval/` reads the environment, and what the BM25 baseline tokenizes. The ticket owns the
evaluation-database create step and its rerun rule, the tool set M1.9 runs, and the metrics module M1.10, M2.1 and M3.8
reuse.

## Decision
1. **`es-eval s1 create` makes the database and stops.** It creates the named database through the `postgres`
   maintenance database if it is absent, runs the product's `prepare` (migrate, seed: `seed_policy` never
   overwrites a key), installs the evaluation window, reports whether `voyage_training_opt_out_at` is recorded, and
   stops. The database is marked when it is created (`COMMENT ON DATABASE`), so a create interrupted between the
   migration and the window is finished by a rerun. A rerun changes nothing: no migration, no key reset, the window untouched. It refuses a database that is
   migrated without its mark (a product database) and a database marked for another range. The operator records the
   opt-out with M1.3's audited `es-admin policy set` (HUMAN-H3) between `create` and `build`.
2. **The window is the product's function plus `now() - W`.** `search_window()` is rebuilt from
   `pg_get_function_sqlbody` of the migrated function (so no evaluation code names the window's days, the
   `window-reader` lint), adding `+ (now() - W)` where W is 00:00Z after S1's last day. Its comment carries
   `es-eval S1 window W=<instant>`, which is how a rerun recognises its own database. Every product view and query
   then reads S1 as of W, unchanged.
3. **`es-eval s1 build` is the product's stage, guarded.** It checks the commit (a clean tree at the pinned commit),
   the evaluation mark, the opt-out (before reading the archive and again before the first embed), the active
   embedding space and registry version; then enqueues `ingest_file` per WARC (skipping `done` files, so a rerun
   resumes), drains the queue with the product's ingest handler, then drains `embed` with the product's embed stage.
   A job's error is handled as the product worker handles it: a `PermanentJobError` fails the job, any other error
   queues it again with the worker's backoff (`dead` at its attempt limit); either stops the build, and a rerun
   releases the backoff of S1's own queued jobs and resumes. It ends by proving S1 whole: one `extraction_vid`
   throughout, no unsucceeded ingest or embed job.
4. **Payload digests are recorded at build time, beside the database.** The extractor is wrapped
   (`DigestRecorder`): it refuses a batch under another `extraction_vid` and appends `[path, offset, length,
   sha256(payload)]` per record to a sidecar in the user cache. The manifest needs each record's payload digest to
   verify a ranged re-read, and the product stores none; re-reading every record to hash it would cost the whole
   archive again at the fetch rate.
5. **The manifest is text-free and read from the read model.** One header (first and last day, W, the read-model
   watermark, the four pins, the document count) and one line per listable document: `url_key`, WARC path, offset,
   length, payload digest, outlet, `published_at`, group key (the canonical member's `url_key`), content class,
   `ai_input` and `body_sha256`. It reads `listable_documents`, never `documents` (the `read-relations` lint); a
   document without a WARC record of origin, or a record without a recorded digest, refuses the manifest. `s1 rematerialize` re-reads each record by one ranged read
   into the 97-day copy cache (verified against the digest), extracts and keys it as ingest does, and compares the
   `url_key` set and each `body_sha256`.
6. **The golden-set composition binds a frozen set.** The validator (rule `composition`) checks a frozen file against
   §10.7: the planned size (GS-T may grow, never shrink), the 60/20/20 shares of GS-T, GA and GSum, exactly one tag of
   a family an item with its counts (GS-T's query styles, GA-U's and GA-X's kinds), local anchors at least 30% of a
   stratified set, and no `topic:` tag on more than 25%. A draft is not held to it. `es-eval plan` prints each item's
   split fields, its S1 day and the held-out outlets.
7. **Drafting draws anchors by rule.** Outlets are held out per scope class (about 40%, at least one where a class
   has two or more); dev anchors come from days 1 to 14 and non-held outlets, test and reserve from days 15 to 21 and
   held-out outlets; scope quotas follow A2's sample with local at least 30%; a day-round-robin pick keeps the topic cap.
   Each GS-T anchor gets a planned query style, per split in the 35:35:30:20 proportions; one drafting session per
   style asks for it and drops an off-plan draft. Luna drafts through the audit; GS-T drafts go to Opus in 10 review
   packets (§10.8) that `es-eval label` runs and `es-eval import --reviews` reads; GA and GA-N drafts go to Carbon as
   audited answer-label payloads. Only accepted and edited drafts become provisional items (with their anchor's
   `topic:` tag), and `select_items` picks the frozen set to the size, shares and style counts, or names what is short.
   A draft's id is a digest of its anchor, so batches never collide.
8. **Pools by `url_key`, members from the read model.** The five runs' top 20 and the uncollapsed top 10; one
   member of a syndication group is judged and the others inherit (every link is rung 1 or 2 while rung 3 is off,
   `dedup@1`); a denied document is pooled, never sent, never graded, and condensed away by the metrics. `judged@10`
   is a run's figure: the mean over its queries of each top 10's judged share, at least 0.95 for the run to count. A
   GS-U item stands only if Luna and Opus both grade nothing 2 or more.
9. **Calibration writes M1.8a's record.** The statistics are computed on the reference slice (binary κ with a
   query-cluster bootstrap lower bound, QWK, bias, Opus retest κ, Luna's repeat agreement, the per-tag gap, the
   design effect at ICC 0.10); `record` appends pass or fail with the figures to the `CalibrationBook` that
   `require_calibrated` reads. A failed calibration plans Opus labels for the gate unions (144 packets at 96 gate
   queries, 180 at 120); an unstable Opus voids the gate. The reference slice's 40 queries are a seeded sample of
   GS-T's non-reserve items stratified by style; the retest is a seeded 80 of its pairs, exported under its own
   packet prefix and refused unless it ran at least a day after the first labels.
10. **Reference sessions run in a built environment.** `es-eval label` checks the HUMAN-H5 marker (setting `off`,
    `Team` or `Enterprise`, dated no later than today), then builds the sessions' environment from scratch (`HOME`,
    `USER`, `LANG`, and a `PATH` to `claude` and `node`) instead of inheriting the operator's shell, and refuses any
    environment holding an Anthropic key by name or `sk-ant-` value, and Claude Code user settings under that home
    that set such a key or an `apiKeyHelper`. Nothing under `eval/` reads `os.environ`, and no key in the shell can
    reach a session. Each packet runs as one fresh `claude -p --model claude-opus-5-5 --effort
    xhigh --output-format json --json-schema … --tools "" --no-session-persistence`; a rerun skips finished packets;
    a `STOP` file or `--limit` stops at a packet boundary; a result is written whole, and a session that errs or
    answers outside the schema is kept aside (`.err`) and runs again on the next pass. A packet holds 10
    query-document pairs (720 pairs: 72 packets), may span queries, and never holds a document twice; it carries the
    queries, their narratives and the documents only (no run, rank, score or judge data) and is refused inside a git
    tree.
11. **The import vouches for each result.** It refuses a result whose packet changed since its session (SHA-256), that
    is not valid under the packet's schema, that grades a document twice or not at all, that ended in an error,
    names other than one model, or answered as anything but Opus 5.5 (dated variants included); it records model, effort, packet hash and time per packet and labels with
    `reference:claude-opus-5.5-xhigh@<prompt>`.
12. **The BM25 baseline tokenizes as the product does.** It indexes each listable document's `search_text.tsv` lexemes
    at the watermark (a lexeme repeated by its positions) and a query's `to_tsvector('english', q)` lexemes, and ranks
    with `bm25s` (Lucene BM25, k1 1.5, b 0.75), imported when it runs. The gap then measures the ranking function, not
    the tokenizer.
13. **Metrics are pure functions in `es_eval.metrics`**: nDCG@10 (gain 2^g - 1, the ideal over every judged document),
    recall@100 at grade 2 or more (undefined, and left out of the mean, when nothing is relevant), MRR@10, the
    duplicate-slot rate, judged@10, the paired seeded bootstrap of 10,000, tag slices with the worst-slice rule, ρ and
    its ladder, the corrected rerank estimator and its variance, the reference slice's growth and §10.7's power.
    GS-K's recall@100 reads the list as served (a known-item set judges nothing else). A copy counts in nDCG's ideal
    list with the grade it inherits: §10.8 gives copies their judged member's grade, and §10.9's ideal is "over all
    judged documents"; a collapsed run then cannot reach 1 on a query whose relevant story has copies, which affects
    every compared collapsed run alike and leaves the paired deltas unbiased.

## Consequences
- H3 has one place to record the opt-out, and M1.9's first pass can be rerun without losing it.
- The sidecar of payload digests is the one piece of S1 outside the database and the git tree. It is numbers only;
  losing it means re-reading the archive to rebuild the manifest.
- The real legs (the evaluation Voyage client, the real archive and extract service for `s1 build` and
  `rematerialize`, the `claude` sessions) run first at M1.9: `D-M1.8b-1`.
- `bm25s` is in the `eval` extra, which CI does not install; the engine-injected test runs in CI and the `bm25s` test
  where the extra is installed.
- The composition rule makes M0.9's frozen fixtures carry query styles; an older frozen GS-T file without them now
  fails validation, which is the point.

## Alternatives considered
- **A separate evaluation window table or a `window_days` override.** Rejected: it would name the window's days in
  evaluation code and fork the product's window reader; the rebuilt function keeps one reader.
- **Re-read every record to compute payload digests for the manifest.** Rejected: it doubles the archive reads.
- **Inherit the shell's environment and scrub known key names.** Rejected: a key under an unexpected name or a
  credential helper would reach the session; building the environment leaves nothing to scrub.
- **Ideal lists of judged representatives only.** Not taken: an uncollapsed run listing several graded copies could
  then score above 1, and the spec names the judged documents, which copies are by inheritance.
- **One packet per query** (80 packets for the slice). Rejected: §10.8 sizes the slice at 72 packets and the gate
  unions at 144 and 180, which assume 10 pairs a packet.
- **BM25 over raw text with bm25s's own tokenizer.** Rejected: evaluation code may not read text fields outside the
  read model's audited views, and a different tokenizer would measure the tokenizer, not the ranking.

## Revisit trigger
§10.6 changes S1's length or the window rule; the product stores payload digests; §10.7 changes a size, share or
family; Claude Code changes its print-mode flags or output shape (`structured_output`, `modelUsage`); dedup rung 3
turns on (copy links need the rung); or `bm25s` changes its scoring defaults.

Superseded in part by ADR-027 (2026-12-08)
