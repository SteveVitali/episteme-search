# episteme-search manifest — the ticket chain

> **Committed contract record.** These ticket docs are a derived build artifact; they *cite*
> the spec and its requirement ids, they do not copy the design. This chain table is
> authoritative if it and a filename ever disagree.
> **Cite, don't copy — the spec amendment protocol.** To change a requirement: amend the
> source spec; bump its version / delta; ids are append-only; add a `## Spec amendments
> applied` line with before/after (or a pointer) and the approver; write an ADR when a design
> decision changes; then update the affected tickets' Load/AC lines.
> **Deferrals companion.** Acceptance criteria/deliverables a ticket cannot finish at
> implementation time are tracked in `DEFERRALS.md` in this directory — read it first every run.

companions: DEFERRALS.md, _TEMPLATE.md
req_id_pattern: REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}
req_index_literal_from: 1

Spec: `docs/episteme-search-spec.md` (canonical, ratified; built from `docs/spec_src/`). Hand-off:
`docs/decomposition-prompt.md` (frozen). Ledger: `docs/build/LEDGER.md` (state only). The plan is
revisable at run time (see `## How to build` and `## Plan extensions`).

## How to build
Stacked-PR chain. Rules: (1) go in table order; (2) between tickets, stay on the previous
ticket's branch so PRs stack; (3) STOP at every GATE row until the operator reads it out —
never guessed past; (4) HUMAN rows are scheduled operator work (owner + date or trigger) —
start them when the table reaches them and never let a code ticket silently block on one. Run
line, per row: `implement-spec spec=docs/tickets/<file> <per-ticket flags>`. `orchestrate-build`
drives this from `docs/build/LEDGER.md`; a human can drive it by hand from this table alone.

Project specifics:

- **The exact run line** of each runnable row, flags included, is the `Run:` line in its contract
  header. Markers (HUMAN, GATE, GATE-ACCEPT) and the skeleton M4c.8 carry no run line. The first
  runnable row is `02_M0.1__toolchain-clock-socket-guard-ci.md`, after HUMAN-H2 is ticked.
- **Fresh session order:** `docs/build/LEDGER.md` (orient region), this manifest, `DEFERRALS.md`,
  then the one contract the ledger's `nextTicket` names. A contract cites this manifest's
  `## Cross-cutting invariants` and `## Operating rules`; read them, not the whole spec.
- **Landing (§11.1 "Landing on `main`"; Q-77).** The operator, or the operator's merge tool,
  lands chain pull requests on `main` oldest first, when green. No ticket merges and no ticket
  starts `deploy.yml`. Landing barriers: the chain is on `main` at every stage exit, before
  M1.10 and before M4c.4a (§11.1 says "before M4c.4"; M4c.4 is split, see Decomposition
  decisions). The stage-exit barrier is written as a `Gate status` item on each stage's entry
  row (M1.1a, M2.1, M3.1, M4a.1 and M4a.3, M4b.1, M4c.1), so a dispatcher pauses on it.
- **Gated rows.** Before dispatching a row whose `Gate status` block has unticked items,
  `orchestrate-build` pauses, presents the block and records each answer in the ledger's
  GATE DECISIONS (BM-GATE-01). A ticket that runs before its HUMAN row is ticked opens a
  kind-P `DEFERRALS.md` row, reports "gate pending" and withholds the claim (§11.8).
- **Two-pass rows (§11.2 "Two passes").** M1.9 and M3.9: pass 1 runs to the exported packets
  or the pilot, records the deferral, opens its pull request and is listed under RETURN PASS;
  after HUMAN-H5 (M1.9) or HUMAN-H7 (M3.9) the same run line is re-run, idempotently.
- **Revisable plan.** `orchestrate-build` may split an overflowing ticket or merge trivial ones
  at run time, only through a scoped `decompose-spec mode=extend` (contract + fresh-context
  review), recorded under `## Plan extensions` with suffix-letter files; the run-time cuts that
  remain are listed under Decomposition decisions (Ceiling and run-time cuts). History is never
  renamed.

## Human prerequisites
The 17 HUMAN rows of spec §11.8 (H21 added by Q-99), each a marker file placed in the chain just before the first
row it blocks. Owner: the operator; nothing is ticked or signed by an agent (§11.8). The spec
gives no calendar dates, so every row is scheduled by a trigger. Each marker holds the
checklist, the exit criterion, the claims withheld until it is done and the DEFERRALS rule for
tickets that run before it. A second deferral of the same obligation stops the chain for the
operator's words (DEFERRALS rule 5). Not scheduled: H1, H9, H10 and H16 (§11.8 "Not scheduled").

| row | action (§11.8; checklist in the marker) | owner | scheduled (trigger) | blocks |
|---|---|---|---|---|
| HUMAN-H2 | the repository under the operator's own account, branch protection requiring `test`, no Actions spending increase; in two steps (Q-98): the required `test` check is added after M0.1's first CI run | the operator | trigger: M0 entry, before M0.1 starts; the second step after M0.1's first CI run and before the first landing on `main` | M0.1 (M0 entry, spec §11.1); the first landing on `main` (second step) |
| HUMAN-H21 | the build agents' read access to Episteme-r2 confirmed, and the commit to port from named and pinned (§11.12 cites `7f69402d`; the research read `e1a536ed`) (Q-99) | the operator | trigger: before M0.4 starts (spec §11.1 M0 entry: "H21 before M0.4") | M0.4, M0.6, M0.7, M0.9; M3.5's cue-list port (Q-102) |
| HUMAN-H20 | the GCP project of H8 created early, with leave to create and same-day delete one e2-standard-2 VM under the operator's own login | the operator | trigger: before M1.11 (after M1.6b lands, §11.2 row order) | M1.11; GATE-G1 |
| HUMAN-H3 | Voyage payment method, training opt-out with its date in `voyage_training_opt_out_at` of the evaluation database, the one Voyage project for evaluation and production (Q-100) with Part 09 §9.2's limits, its evaluation key in the local environment file | the operator | trigger: after M1.3 lands (its audited `es-admin policy set` writes the date, §11.2 "Decisions that sit in an earlier seam") and M1.8b lands (its `es-eval s1 create` makes the evaluation database), and before M1.9's first Voyage call (§11.1 M1 entry) | M1.9 (the first real Voyage call); GATE-G1; GATE-G3 |
| HUMAN-H22 | run-time insert, not a §11.8 row (operator decisions 2026-12-07T17:59:51Z): repository made public with history as it is; secret scanning, push protection and Dependabot alerts enabled; optionally the noreply commit email and its push block | the operator | trigger: after OSS.1 is merged to `main` (row 26c, after M1.11a by the operator's order) | nothing (standing rule: the public-safety lint stays green) |
| HUMAN-H4 | OpenAI and Gemini evaluation keys in the local environment file only; vendor terms re-read and the pass recorded; `store: false` and batch deletion confirmed | the operator | trigger: before M1.9, after H3 (§11.1 M1 entry: "H3 before the first real Voyage call, then H4 and H5") | M1.9; GATE-G1 |
| HUMAN-H5 | Opus reference labeling sessions (model-improvement off, no Anthropic API key in the environment), started with one loop command; a retest sitting a day later; done during M1.9 | the operator | trigger: M1.9 pass 1 (packets exported; M1.9 listed under RETURN PASS, §11.2 "Two passes"); the retest sitting at least a day after the first | M1.9's second pass; GATE-G1 |
| HUMAN-H6 | an evaluation Anthropic key in a workspace separate from the product's, local environment file only | the operator | trigger: before M3.9 (§11.1 M3 entry) | M3.9; GATE-G2; M4c.7 (R6) |
| HUMAN-H7 | settle about 40 answer-label disagreements, done during M3.9; until the operator does, three blind Opus 5.5 reads settle them and the row stays open (Q-113, 2026-12-30) | the operator | trigger: M3.9 pass 1 (the pilot; M3.9 listed under RETURN PASS, §11.2 "Two passes") | M3.9's second pass; GATE-G2 |
| HUMAN-H13 | Episteme's entity and DMCA agent registered with alternate names, registration date in configuration, legal/privacy/abuse addresses and their mail provider, governing law; values outside the repository; started during M4b. Until the entity exists the entity, the agent, its date and governing law are waived by the operator; owed: the operator's own name, one address and its mail provider (Q-112, 2026-12-30) | the operator | trigger: M4b entry, before M4b.1 (§11.8: "during M4b"; registration takes lead time); done before GATE-G3 (§11.1 M4c entry) | GATE-G3 (REQ-C6-27, REQ-B2-23) |
| HUMAN-H14 | approve the rendered Terms, Acceptable Use and Privacy texts and set their effective dates, after M4b.4; and approve the texts M4c.10d changes, effective on the launch day (Q-112, 2026-12-30) | the operator | trigger: after M4b.4 lands (§11.8: "after M4b.4") | GATE-G3 |
| HUMAN-H8 | the GCP project on Episteme's billing account with budget rights | the operator | trigger: before M4c.1 (§11.1 M4c entry); creating the project early costs nothing (§11.8) | M4c.1 |
| HUMAN-H11 | secret versions (product Anthropic key with its $22 workspace limit, a second key of H3's Voyage project for production, apart from the evaluation key (Q-100, Q-102), GitHub OAuth apps, `es-app-keys`, `es-db`) | the operator | trigger: during M4c, after HUMAN-H8 and before HUMAN-H18 (§11.1 M4c entry: "H11, H12 and H15 before H18") | HUMAN-H18 |
| HUMAN-H12 | the alert role address and the Cloud Monitoring app | the operator | trigger: during M4c, after HUMAN-H8 and before HUMAN-H18 (§11.1 M4c entry) | HUMAN-H18 |
| HUMAN-H15 | find the zone's host, add Part 09 §9.3's three records, note them in Episteme's DNS plan, accept the CA subscriber agreement | the operator | trigger: before HUMAN-H18's first proxy start (§11.8: "before H18"; Part 09 §9.3: "before the first proxy start, because issuance needs them"); the A record may be added within H18, after `pulumi up` (Q-98) | HUMAN-H18's first proxy start; GATE-G3 |
| HUMAN-H18 | first deploy: `pulumi up` with M4c.1's program, host files installed (RB-10), the operator's first start of `deploy.yml`, the probe on the staging then the production certificate; after M4c.9 | the operator | trigger: after M4c.9, M4c.9a, M4c.9b, M4c.9c and M4c.9d land (M4c.9a and M4c.9b: run-time inserts, 2026-12-24; M4c.9c: 2026-12-25; M4c.9d: 2026-12-26, before item 4's next probe) and HUMAN-H11, H12 and H15 are ticked (§11.8: "after M4c.9"); the chain is on `main` first (§11.1 landing barriers) | M4c.10; GATE-G3 |
| HUMAN-H19 | production opt-out date written to `voyage_training_opt_out_at` of the production database, then `es-admin backfill seed`, about 20.5 h unattended; after M4c.10 | the operator | trigger: after M4c.10, M4c.10a and M4c.10b land (§11.8: "after M4c.10"; M4c.10a: run-time insert, 2026-12-28, the drill's registry login; M4c.10b: run-time insert, 2026-12-29, the production registry load, D-M4c.10b-1) | M4c.7; GATE-G3 |
| HUMAN-H17 | GitHub secret-scanning enrolment; the feature stays behind its flag until then; after launch, optional | the operator | trigger: after GATE-G3 and opening; optional | nothing (§11.8: "after launch, optional") |

## The chain

Columns: `#` is the global sequence (the filename prefix); `kind` ∈ ticket | human | gate |
skeleton | capstone | reconcile | docs. The gate cell (last cell) names the stop, the HUMAN rows a
ticket's `Gate status` waits on, a landing barrier or the stage exit report the row writes. A row
leaves the `nextTicket` order only by a gate-cell token (`superseded-by(<ids>)`,
`superseded-by-split`, `deferred(<D-id>)`, `unused`); none is set at seed.

### Round 1 — 2026-12-03 · seed: §11.2's seams cut at the ceiling (M1.1, M1.2, M1.6, M1.7, M1.8, M4c.3, M4c.4 and M4c.5 in two; M2.1 and M2.2 merged), §11.8's HUMAN rows, §11.9's gates, the skeleton M4c.8 and the full tail

| # | file | phase | kind | scope | gate |
|---|---|---|---|---|---|
| 1 | `01_HUMAN-H2__repository-and-branch-protection.md` | M0 | human | §11.8 H2: the repository under the operator's own account, branch protection requiring `test`, no Actions spending increase | operator act · blocks M0.1 |
| 2 | `02_M0.1__toolchain-clock-socket-guard-ci.md` | M0 | ticket | §11.2 M0.1: Toolchain, `es.clock`, socket guard, `test` job, `db` pin (d) | — |
| 3 | `03_M0.2__migration-0001-ids-schema-tests.md` | M0 | ticket | §11.2 M0.2: Migration 0001, ids, schema tests, clone harness, migration lint (d) | — |
| 4 | `04_M0.3__queue-and-worker.md` | M0 | ticket | §11.2 M0.3: Queue and worker (d ⊕ M0.2) | — |
| 4a | `04a_HUMAN-H21__episteme-r2-read-access-and-commit.md` | M0 | human | §11.8 H21 (Q-99; inserted, `## Plan extensions`): the build agents' read access to Episteme-r2 confirmed and the commit to port from pinned | operator act · blocks M0.4, M0.6, M0.7, M0.9, M3.5 (Q-102) |
| 5 | `05_M0.4__registry-and-rights-resolution.md` | M0 | ticket | §11.2 M0.4: Registry and rights resolution (d) | Gate status: HUMAN-H21 |
| 6 | `06_M0.5__discovery-reader-prefilter-fixtures.md` | M0 | ticket | §11.2 M0.5: Discovery, ranged reader, pre-filter, fixture generator, fixture server, locator tool (d) | — |
| 7 | `07_M0.6__extract-service-and-extraction-gate.md` | M0 | ticket | §11.2 M0.6: `extract` service, guard, metadata and clocks, `extraction-gate` (d) | Gate status: HUMAN-H21 |
| 8 | `08_M0.7__url-canon-and-dedup-ladder.md` | M0 | ticket | §11.2 M0.7: `url_canon/1` and the dedup ladder (rung 3 behind its setting, off) (d) | Gate status: HUMAN-H21 |
| 9 | `09_M0.8__pipeline-source-port-embedding-stage.md` | M0 | ticket | §11.2 M0.8: P1–P6, source port, embedding stage on FakeVoyage, counters, fakes (d) | conditional stop: Part 05 open item 4 (see contract) |
| 10 | `10_M0.9__evaluation-skeleton-guard-normalizer.md` | M0 | ticket | §11.2 M0.9: Evaluation skeleton, shared guard normalizer (d) | Gate status: HUMAN-H21 · M0 exit report |
| 11 | `11_M1.1a__api-framework-registry-problems-versions.md` | M1 | ticket | §11.2 M1.1, first half (split at the ceiling): API framework: endpoint registry, problems, request ids, versions, envelopes, strict input, EP-16 (d) | landing barrier: the M0 chain on `main` first (§11.1) |
| 12 | `12_M1.1b__openapi-snapshots-contract-suite.md` | M1 | ticket | §11.2 M1.1, second half (split at the ceiling): OpenAPI generation, EP-17, wire-shape snapshot, timestamps, name lint, contract suite (d) | — |
| 13 | `13_M1.2a__roles-keys-auth-scopes-client-ip.md` | M1 | ticket | §11.2 M1.2, first half (split at the ceiling): Roles (0002), keys, authentication, suspension, scopes, client IP, secret-file reader (d) | — |
| 14 | `14_M1.2b__throttles-gcra-leak-revocation-redaction.md` | M1 | ticket | §11.2 M1.2, second half (split at the ceiling): L1b, L2, `api_rate` GCRA, credential-in-URL and plain-HTTP revocation, log redaction (d) | — |
| 15 | `15_M1.3__projection-blurb-switch-canary.md` | M1 | ticket | §11.2 M1.3: Projection, blurb switch (off), audited `policy set`, canary harness (d) | — |
| 16 | `16_M1.4__retrieval-tables-listable-lexical-leg.md` | M1 | ticket | §11.2 M1.4: Retrieval tables, the `listable` writer, lexical leg (d) | — |
| 17 | `17_M1.5__voyage-client-dense-leg-budget.md` | M1 | ticket | §11.2 M1.5: Voyage client, embedding worker, dense leg, Voyage budget (d) | — |
| 18 | `18_M1.6a__search-pipeline-fusion-rerank.md` | M1 | ticket | §11.2 M1.6, first half (split at the ceiling): Search pipeline core: snapshot and watermark, collapse, fusion, rerank, recency, final order (d) | — |
| 19 | `19_M1.6b__frozen-sets-cursors-search-sources.md` | M1 | ticket | §11.2 M1.6, second half (split at the ceiling): Hard filters and hydration, frozen sets, cursors, EP-01, EP-07, replay, freshness (d) | — |
| 20 | `20_HUMAN-H20__early-gcp-project-and-throwaway-vm.md` | M1 | human | §11.8 H20: the GCP project of H8 created early, with leave to create and same-day delete one e2-standard-2 VM under the operator's own login | operator act · blocks M1.11; GATE-G1 |
| 21 | `21_M1.11__early-measurement-throwaway-vm.md` | M1 | ticket | §11.2 M1.11: Early measurement on a throwaway VM (Q-78) (ag (H20)) | Gate status: HUMAN-H20 · operator-gated |
| 22 | `22_M1.7a__read-predicates-window-retention.md` | M1 | ticket | §11.2 M1.7, first half (split at the ceiling): Read predicates and window, the purge call pattern, retention, query-text stores (d) | — |
| 23 | `23_M1.7b__suppressions-purge-put-back.md` | M1 | ticket | §11.2 M1.7, second half (split at the ceiling): Suppressions and their effects, the audited pointer erase, `purge_removed`, put-back reads (d) | — |
| 24 | `24_M1.8a__evaluation-vendor-layer-and-guards.md` | M1 | ticket | §11.2 M1.8, first half (split at the ceiling): Evaluation vendor layer and guards: judge clients, payload audit, vendor-pass gate, fingerprint refusal (d) | — |
| 25 | `25_M1.8b__evaluation-s1-golden-pool-metric-tools.md` | M1 | ticket | §11.2 M1.8, second half (split at the ceiling): Evaluation tools: evaluation database and S1, golden sets, pools, reference labeling, calibration, metrics (d) | — |
| 26 | `26_HUMAN-H3__voyage-account-and-training-opt-out.md` | M1 | human | §11.8 H3: Voyage payment method, training opt-out with its date in `voyage_training_opt_out_at` of the evaluation database, the one Voyage project for evaluation and production (Q-100) with Part 09 §9.2's limits, its evaluation key in the local environment file | operator act · blocks M1.9; GATE-G1; GATE-G3 |
| 26a | `26a_OSS.1__public-release-readiness.md` | M1 | ticket | run-time insert (operator decisions 2026-12-07T17:59:51Z, "OSS"): the current tree made fit to publish — counsel posture and the prior project's and prior input's mentions removed (a wording-only v1.2 amendment), brand and domain into `config/brand.toml`, ported-code provenance neutralised, LICENSE (Apache-2.0), NOTICE, SECURITY, CONTRIBUTING, `.gitleaks.toml`, the public-safety lint in `make lint` and CI (d) | Gate status: the three OSS decisions (copied) · offline · no history rewrite, no visibility change |
| 26b | `26b_M1.11a__benchmark-outcomes-lexical-tail-idle-snapshot-vm-rerun.md` | M1 | ticket | run-time insert (operator decision 2026-12-07T17:34:54Z): the benchmark records refused, timed-out and unavailable requests as outcomes; the one-keyword lexical tail and the idle second connection root-caused and fixed within the spec; M1.11's live VM measurement re-run (ag (H20), at most two VMs under the 2026-12-07T17:34:54Z pre-authorization); closes D-M1.11-1 | Gate status: the operator decision and the pre-authorization (copied) · operator-gated · stop and ask on a spec change |
| 26c | `26c_HUMAN-H22__make-repository-public.md` | M1 | human | run-time insert (operator decisions 2026-12-07T17:59:51Z, "OSS"): the operator makes SteveVitali/episteme-search public with its history as it is and enables secret scanning, push protection and Dependabot alerts; optional noreply commit email; the orchestrator then reads back visibility and the public-safety lint on a fresh clone | operator act · after OSS.1 is merged to `main` · blocks nothing |
| 27 | `27_HUMAN-H4__evaluation-vendor-keys.md` | M1 | human | §11.8 H4: OpenAI and Gemini evaluation keys in the local environment file only; vendor terms re-read and the pass recorded; `store: false` and batch deletion confirmed | operator act · blocks M1.9; GATE-G1 |
| 27a | `27a_M1.8c__drop-gemini-two-openai-labelers.md` | M1 | ticket | run-time insert (operator decision 2026-12-08T07:19:09Z): Google's Gemini API leaves evaluation; gpt-6.2-astra becomes the second answer labeler beside gpt-6.2-sol and the GA/GA-N draft reviewer; spec v1.3 (Q-104; requirements amended, not wording-only); roles, reviewers, spend lines 11–15 and the cap ($19.50 + Δ, Δ ≤ $3.50), vendor gate refusing Google, keys, `google-genai` out of the eval extra and `uv.lock`, lints and tests; `eval/vendor_passes.toml` records HUMAN-H4's OpenAI pass and Astra's price read (Astra `pending`) | Gate status: the operator decisions (copied) · after HUMAN-H4 is closed · stop and ask if Δ > $3.50 or the OpenAI read differs |
| 28 | `28_HUMAN-H5__opus-reference-labeling.md` | M1 | human | §11.8 H5: Opus reference labeling sessions (model-improvement off, no Anthropic API key in the environment), started with one loop command; a retest sitting a day later; done during M1.9 | operator act · blocks M1.9's second pass; GATE-G1 |
| 29 | `29_M1.9__search-evaluation-run.md` | M1 | ticket | §11.2 M1.9: Search evaluation run: S1, Opus reference sessions (H5), ρ, baseline, recordings (ag (H3–H5), two passes ⊕ M1.10) | Gate status: HUMAN-H3, H4, H5 · two passes (RETURN PASS between them) |
| 29a | `29a_M1.9a__enqueue-embed-fix-s1-repair-construction-labeler.md` | M1 | ticket | run-time insert (operator decisions 2026-12-09T06:10:18Z, D-M1.9-4 and D-M1.9-2): `enqueue_embed` never drops a batch whose key a live `embed` job holds, and the 6-hour sweep re-enqueues documents left in no job (product fix within §3.8.1's key rule; ADR-031); S1's 7,222 un-embedded documents embedded with the fixed code (`es-eval s1 repair`, Voyage ≈ $0.05), the manifest rewritten, the GS-T drafts re-pinned (never redrawn), REQ-D3-01's checks rerun; spec v1.4 (Q-105): the `construction:<rule>` labeler kind in §10.7 and REQ-D3-04 for GS-K, S1's size accepted as built (§10.6 unchanged); the label validator accepts the kind; closes D-M1.9-2 and D-M1.9-4 (d ⊕ ag) | Gate status: the three rulings (copied) · after M1.9 pass 1, before M1.9 pass 2 · stop and ask above $0.50 projected or on a key-rule change |
| 30 | `30_M1.10__eval-replay-ci-gate.md` | M1 | ticket | §11.2 M1.10: `eval-replay` CI gate (d) | landing barrier: chain on `main` first (§11.1) · M1 exit report |
| 30a | `30a_M1.10a__eval-replay-resumable-materialization.md` | M1 | ticket | run-time insert (operator decision 2026-12-14T17:13:04Z, GATE-G1 row 6): `eval-replay`'s materialization on `main` resumable across runs: each run on `main` saves what it verified under a run-unique partial key (also after a failed or timed-out fetch), the next restores the newest partial of the month key by prefix and continues; measured only on a complete, verified slice, else "materializing: k of 1,367"; §4.3's rate, single ranged reads and the `main`-only write kept; the minutes throttle counts a materializing run as not completed (d) | live read on `main` after landing: a DEFERRALS row closed by the GATE-G1 unit |
| 31 | `31_GATE-G1__search-quality-after-m1.md` | M1 | gate | §11.9 GATE-G1, after M1: rows 1 to 7 quoted verbatim (ρ, known-item MRR@10, Luna vs the Opus reference, Opus retest, two eval-replay passes, canary at M1 exit) | STOP: operator disposition · `readouts/GATE-G1.md` |
| 30b | `30b_M1.10b__eval-replay-month-seeding.md` | M1 | ticket | run-time insert (operator decision 2026-12-14T20:41:38Z, GATE-G1 "ADR-040 seeding": "Yes, seed from last month (Recommended)"): when the current UTC month has no entry, `main` restores the previous month's newest complete (else newest partial) copy as a seed, inside a 7-day window; every record is verified as a fresh fetch is, and pruned by an allowlist (not in the slice, unverified, expired, or with a 97-day bound before the month's horizon: the next month's start + 7-day window + 1-day deletion cadence + 2-day margin; amended 2026-12-14 on GATE DECISIONS 2026-12-14T21:56:59Z, replacing the 7-day eviction term); only the missing records are fetched; saves under the current month's keys only, from a computed save decision; on `main` a separate job, alone holding `actions: write` (job level, lint-pinned), deletes earlier months' `eval-replay` entries once the month's complete copy is saved or at the seed window's end, and the month's superseded partials, deciding only from `main`'s entries; §4.3's rate, single ranged reads, the `main`-only write, the 15-minute limit and measure-only-when-complete kept; ADR-042 supersedes ADR-039/040's "at most a month old" in part (d) | landing: before 2027-01-01T00:00Z (before the first January run on `main`) · live read: a DEFERRALS row closed by the first January run on `main` that seeds from December, with December's entries deleted |
| 32 | `32_M2.1__document-reads-similar-aliases-gs-m.md` | M2 | ticket | §11.2 M2.1 ⊕ M2.2 (merged; manifest Phase-4 adversarial review): EP-02, EP-03, EP-04: document reads, aliases, provenance, similar documents; GS-M; M2 exit (d) | landing barrier: the M1 chain on `main` first (§11.1) · M2 exit report |
| 33 | `33_M3.1__admission-quotas-metering.md` | M3 | ticket | §11.2 M3.1: Admission, quotas, metering, `rerank_daily` (d) | landing barrier: the M2 chain on `main` first (§11.1) |
| 34 | `34_M3.2__usage-endpoint-quota-headers-idempotency.md` | M3 | ticket | §11.2 M3.2: EP-15, quota headers, idempotency (d ⊕ M3.1) | — |
| 35 | `35_M3.3__llm-module-reserve-and-settle.md` | M3 | ticket | §11.2 M3.3: LLM module, prices, reserve and settle, pinned clients (d) | — |
| 36 | `36_M3.4__llm-budgets-pacing-shutoff.md` | M3 | ticket | §11.2 M3.4: LLM budgets, pacing, shut-off (d ⊕ M3.3) | — |
| 36a | `36a_M3.4a__re-enqueue-dead-embed-backlog.md` | M3 | ticket | run-time insert (operator decision 2026-12-14T16:53:10Z, Q3; D-M1.5-1): `embed_stall` gives a new `embed` job to a document that needs a vector whose newest `embed` job is `dead`, `succeeded`, `failed` for at least an hour, or purged, never `cancelled` (amended 2026-12-15T07:30:03Z), in §4.12's batches, only when the embed slot's own budget and opt-out check would admit; the late vector bumps `ingest_seq` (d) | closes D-M1.5-1 (its closing seam: GATE-G2) |
| 36b | `36b_M3.4b__resume-interrupted-archive-reads.md` | M3 | ticket | run-time insert (operator decision 2026-12-15T07:42:24Z, GATE-G1 / D-M1.4-1): the CC-NEWS reader resumes a ranged read that breaks inside the body: one sequential ranged GET for the missing bytes, pinned by `If-Range`, through the host's bucket, within one count of §4.3's 8 tries a read; a changed object is `object_changed`, spent tries are `ReadInterruptedError` as before (d) | live read on `main` after landing: the first green `nightly` closes D-M1.4-1 (GATE-G1) |
| 36c | `36c_M3.4c__test-job-within-budget.md` | M3 | ticket | run-time insert (operator decision 2026-12-15T12:09:24Z, M3.4b / REQ-E1-09): the `test` job back within §11.6's 8 minutes at the median with the same tests and outcomes: `pytest-xdist` in `make pytest` and `make contract` with one template per worker (§11.4.2), migrations one at a time on the shared server, a faster public-safety scan, a committed check of the selection; one job, its steps and `timeout-minutes: 15` unchanged (d) | live read after landing: the median of the first 10 `test` runs ≤ 8 min closes D-M3.4c-1 (opened by the run; GATE-G2) |
| 37 | `37_M3.5__ask-json.md` | M3 | ticket | §11.2 M3.5: Ask (JSON): pack, abstain, protocol, citations, gate, refusals, injection (d) | Gate status: HUMAN-H21 (cue-list port; Q-102) · forks from M3.4c's branch, `build/m3.4c-test-job-within-budget` |
| 38 | `38_M3.6__ask-streaming-deadlines.md` | M3 | ticket | §11.2 M3.6: Ask streaming, deadlines, leases, disconnect (d) | — |
| 39 | `39_M3.7__summaries-and-policy-configuration.md` | M3 | ticket | §11.2 M3.7: Summaries and the versioned policy configuration (d) | — |
| 40 | `40_M3.8__answer-evaluation-tooling.md` | M3 | ticket | §11.2 M3.8: Answer evaluation tooling (d) | — |
| 41 | `41_HUMAN-H6__evaluation-anthropic-key.md` | M3 | human | §11.8 H6: an evaluation Anthropic key in a workspace separate from the product's, local environment file only | operator act · blocks M3.9; GATE-G2; M4c.7 |
| 42 | `42_HUMAN-H7__answer-label-disagreements.md` | M3 | human | §11.8 H7: settle about 40 answer-label disagreements, done during M3.9 | operator act · blocks M3.9's second pass; GATE-G2 |
| 43 | `43_M3.9__answer-evaluation-run.md` | M3 | ticket | §11.2 M3.9: Answer evaluation run: pilot, answer labels (H7), R1–R3, prompt v2, recordings (ag (H6, H7), two passes ⊕ M3.8) | Gate status: HUMAN-H6, H7 · two passes (RETURN PASS between them) · M3 exit report |
| 44 | `44_GATE-G2__answer-quality-after-m3.md` | M3 | gate | §11.9 GATE-G2, after M3: rows 1 to 10 quoted verbatim (faithfulness, named persons, citation precision, summaries, abstention, deterministic counts, normative and adversarial, judge, rerank default, canary at M3 exit); Q-53's ruling only | STOP: operator disposition · `readouts/GATE-G2.md` |
| 44a | `44a_M3.4d__embed-age-from-first-job.md` | M3 | ticket | run-time insert (operator decision 2026-12-22T04:15:13Z, GATE-G2 / D-M3.4a-1): §3.5.1's 6-hour age (Q-107, spec v1.6) runs from the `created_at` of the first job of a `pending` document's run of `embed` jobs, read from stored jobs (the newest surviving `cancelled` job, else the oldest surviving one; a replacement or a recapture's job continues the run), not from the newest job (ADR-048 decision 9); every other rule of M3.4a, its precheck and `embed_backlog_enqueued` unchanged; no migration (d) | closes D-M3.4a-1 (DONE with its PR) |
| 45 | `45_M4a.1__monitors-api-lifecycle.md` | M4a | ticket | §11.2 M4a.1: Monitors API, lifecycle, dry run, limits (d) | landing barrier: the M3 chain on `main` first (§11.1) · forks from M3.4d's branch, `build/m3.4d-embed-age-from-first-job` |
| 46 | `46_M4a.2__sweep-match-rule-polling.md` | M4a | ticket | §11.2 M4a.2: Sweep, match rule, polling; the monitor query shapes (d) | — |
| 47 | `47_M4a.3__ssrf-guarded-client.md` | M4a | ticket | §11.2 M4a.3: SSRF-guarded client (d ⊕ M4a.4) | landing barrier: the M3 chain on `main` first (§11.1) |
| 48 | `48_M4a.4__outbox-signing-retries-suspension.md` | M4a | ticket | §11.2 M4a.4: Outbox, signing, retries, suspension (d) | — |
| 49 | `49_M4a.5__mcp-transport-auth-catalog.md` | M4a | ticket | §11.2 M4a.5: MCP transport, authentication, catalog, errors, limits (d ⊕ M4a.6) | — |
| 50 | `50_M4a.6__mcp-rendering-ask-news-resources.md` | M4a | ticket | §11.2 M4a.6: MCP rendering, `ask_news`, resources, footprint (d) | M4a exit report |
| 51 | `51_HUMAN-H13__legal-entity-dmca-agent-addresses.md` | M4b | human | §11.8 H13: Episteme's entity and DMCA agent registered with alternate names, registration date in configuration, legal/privacy/abuse addresses and their mail provider, governing law; values outside the repository; started during M4b | operator act · blocks GATE-G3 |
| 52 | `52_M4b.1__github-sign-in-sign-up-gates.md` | M4b | ticket | §11.2 M4b.1: GitHub sign-in, sign-up gates (d) | landing barrier: the M4a chain on `main` first (§11.1) |
| 53 | `53_M4b.2__sessions-console-deletion-export.md` | M4b | ticket | §11.2 M4b.2: Sessions, CSRF, key and account pages, deletion, export (d) | — |
| 54 | `54_M4b.3__docs-coverage-changelog-notices.md` | M4b | ticket | §11.2 M4b.3: Docs, coverage page, changelog, notices (d ⊕ M4b.4) | — |
| 55 | `55_M4b.4__legal-pages-notices-operator-commands.md` | M4b | ticket | §11.2 M4b.4: Legal pages, notice entry and checklist, leak report, operator commands (d) | M4b exit report |
| 56 | `56_HUMAN-H14__approve-legal-texts.md` | M4b | human | §11.8 H14: approve the rendered Terms, Acceptable Use and Privacy texts and set their effective dates, after M4b.4 | operator act · blocks GATE-G3 |
| 57 | `57_HUMAN-H8__gcp-project-and-budget-rights.md` | M4c | human | §11.8 H8: the GCP project on Episteme's billing account with budget rights | operator act · blocks M4c.1 |
| 58 | `58_M4c.1__infrastructure-as-code-eval-bucket.md` | M4c | ticket | §11.2 M4c.1: Infrastructure as code (mock tests); evaluation bucket (d) | Gate status: HUMAN-H8 · landing barrier: the M4b chain on `main` first (§11.1) |
| 59 | `59_M4c.2__budget-capper.md` | M4c | ticket | §11.2 M4c.2: Budget capper (d ⊕ M4c.1) | — |
| 59a | `59a_M4c.2a__test-and-images-jobs-within-budget.md` | M4c | ticket | run-time insert (operator decision 2026-12-23T01:28:07Z, M4c.2 / REQ-E1-09): both CI jobs back within budget with headroom, with the same tests and outcomes: `images`' `pytest tests/db` step on workers as `make pytest` runs it (§11.4.2, one template per worker), on the built db's own configuration; `test`'s median, over 8 min again, brought back under it by measured means of M3.4c's family; the selection check extended to `images`; `ci_median.py` reads either job; on both jobs `timeout-minutes: 15`, the check names, the docs-only skip and the public-safety lint's place unchanged (d) | live reads after landing: the median of the first 10 `test` runs ≤ 8 min (D-M4c.2a-1) and of the first 10 `images` runs ≤ 7.5 min (D-M4c.2a-2), opened by the run (GATE-G3); closes D-M3.4c-1 |
| 60 | `60_M4c.3a__vm-bootstrap-secrets-health-logs.md` | M4c | ticket | §11.2 M4c.3, first half (split at the ceiling): VM bootstrap, host secrets, `/healthz`, request logs, uptime check, upgrades (d) | forks from M4c.2a's branch, `build/m4c.2a-test-and-images-jobs-within-budget` |
| 61 | `61_M4c.3b__ops-check-alerts-graduation-metrics.md` | M4c | ticket | §11.2 M4c.3, second half (split at the ceiling): Ops check, alert channel and policies, hot-set metric, Ask and safety alerts, graduation metrics (d) | — |
| 62 | `62_M4c.4a__edge-proxy-certificates-host-firewall.md` | M4c | ticket | §11.2 M4c.4, edge half (split): proxy and certificates, GCP and host firewall, sysctls and boot order, shaper and ceiling, `es-edge`, edge alerts, Compose networks (d) | landing barrier: chain on `main` first (§11.1, before M4c.4) |
| 63 | `63_M4c.4b__release-path-deploy-and-probe.md` | M4c | ticket | §11.2 M4c.4, release-path half (split): `deploy.yml`, `es-deploy`, `images` push by digest on `main` with `release.json`, the probe script (d) | — |
| 64 | `64_M4c.5a__safety-records.md` | M4c | ticket | §11.2 M4c.5, first half (split at the ceiling): Safety records: the function, the store port, every restricting writer, `--mirror-later` (d) | — |
| 65 | `65_M4c.5b__restore-gate-user-state-drills.md` | M4c | ticket | §11.2 M4c.5, second half (split at the ceiling): Restore gate, user-state copies, `es-restore`, drill mode; local drills (d) | — |
| 66 | `66_M4c.6__runbooks-launch-checklist-reconciliations.md` | M4c | ticket | §11.2 M4c.6: Runbooks, launch checklist, reconciliations (d) | — |
| 67 | `67_M4c.9__launch-readiness-code-on-fixtures.md` | M4c | ticket | §11.2 M4c.9: Launch-readiness code on fixtures: the benchmark job and report (REQ-C2-23, D3-25), the fixture benchmark of REQ-C3-19, the recorded three-file backfill (d) | — |
| 67a | `67a_M4c.9a__first-pulumi-up-from-the-repository.md` | M4c | ticket | run-time insert (the orchestrator's findings at HUMAN-H18's first live `pulumi preview` and `up`, under GATE DECISIONS 2026-12-24T04:17:36Z): H18's first `pulumi up` works from the repository as committed: the accounts of `es-vm@` and `es-ci@` take the ids `es-vm-sa` and `es-ci-sa` (Q-108, spec v1.7) in `iam.py`, `images.yml`'s federated push, RB-5 and the tests, matching the live stack, and no other name changes; the Pulumi toolchain runs from the `make sync` venv; the first-run steps (cloudbilling, the import with `--provider`, the backend and the empty passphrase) in RB-1 step 1 and the H18 readout's addendum; a test of GCP's 6–30 character id rule (d) | live read: one read-only `pulumi preview --stack prod` plans no create, replace or delete of a service account · forks from M4c.9's branch, `build/m4c.9-launch-readiness-code-on-fixtures` |
| 67b | `67b_M4c.9b__release-push-finds-its-digest.md` | M4c | ticket | run-time insert (`images` run 51530027098 on `main` @ 5893fd5 failed in "Push by digest and write release.json (main only)", at HUMAN-H18, under GATE DECISIONS 2026-12-24T04:17:36Z): the release push finds its digest: `ops/ci/release.py` inspects the tag it pushed (`<registry>/<name>:main`, `RepoDigests` filtered to the pushed repository) and requires `docker push`'s own digest line to equal it, where it inspected the untagged name (Docker's `:latest`); the pinned argv test converted, the fake taught tag resolution, a mutation-checked test of the untagged inspect; an audit of every docker and registry reference on the release and deploy path; no change to what is pushed or where (d) | live read: the first `images` run on `main` after landing writes `release.json` with both digests (D-M4c.9b-1 if not observable at close) · forks from M4c.9a's branch, `build/m4c.9a-first-pulumi-up-from-the-repository` |
| 67c | `67c_M4c.9c__the-deployer-can-reach-the-vm.md` | M4c | ticket | run-time insert (`deploy.yml` run 51837972478 on `main` @ f6e165b failed at step 2, `gcloud compute ssh` as `es-deployer@`: "Required 'compute.projects.get' permission", at HUMAN-H18 item 3, under GATE DECISIONS 2026-12-24T04:17:36Z): the deployer can reach the VM: `ops/ci/deploy.py` imports a run-scoped OS Login key with a 150-minute TTL (`gcloud compute os-login ssh-keys add --account`), logs in with plain `ssh` through a `start-iap-tunnel` ProxyCommand and removes the key at the end, where it called `gcloud compute ssh` (which reads the project, then crashes on the federated credential's unset account); no IAM, spec or live change; an audit of every cloud call on the deploy and rollback paths against `es-deployer@`'s grants; a permission-model test over the program under mocks that fails on the old call (d) | live read: the first `deploy.yml` of action deploy on `main` after landing gets past step 2 (D-M4c.9c-1 if not observable at close) · forks from M4c.9b's branch, `build/m4c.9b-release-push-finds-its-digest` |
| 67d | `67d_M4c.9d__the-probe-reads-the-whole-issuer.md` | M4c | ticket | run-time insert (`sudo es-probe` on `es-vm` at HUMAN-H18 item 4, 2026-12-26T17:10Z, after `deploy.yml` run 51980005350 applied the first release: check 2 failed a correct staging certificate, `issuer "Let's Encrypt", not "(STAGING) Let's Encrypt"`, under GATE DECISIONS 2026-12-24T04:17:36Z): the probe tells staging from production by the certificate's whole issuer: `parse_x509` reads every issuer attribute; a `(STAGING)` marker in any attribute means staging, production needs organisation `Let's Encrypt` and no marker anywhere, its root proved by the verified handshake; the expectation stays driven by `ES_ACME_DIR`, read as Compose reads `/etc/es/host.env`; check 2's detail names the issuer's organisation and common name; the pinned tests converted, recorded `openssl` output for the current staging, an older staging and a production chain, a mutation check that fails if a staging certificate passes the production expectation; an audit of every place that tells staging from production; no spec erratum (Part 09 names no issuer string) (d) | live read: after landing, a `deploy.yml` deploy, RB-10 step 2 and `sudo es-probe` pass check 2 on the staging certificate (D-M4c.9d-1 if not observable at close) · forks from M4c.9c's branch, `build/m4c.9c-the-deployer-can-reach-the-vm` |
| 68 | `68_HUMAN-H11__secret-versions.md` | M4c | human | §11.8 H11: secret versions (product Anthropic key with its $22 workspace limit, a second key of H3's Voyage project for production, apart from the evaluation key (Q-100, Q-102), GitHub OAuth apps, `es-app-keys`, `es-db`) | operator act · blocks HUMAN-H18 |
| 69 | `69_HUMAN-H12__alert-address-and-monitoring-app.md` | M4c | human | §11.8 H12: the alert role address and the Cloud Monitoring app | operator act · blocks HUMAN-H18 |
| 70 | `70_HUMAN-H15__dns-records-and-ca-agreement.md` | M4c | human | §11.8 H15: find the zone's host, add Part 09 §9.3's three records, note them in Episteme's DNS plan, accept the CA subscriber agreement | operator act · blocks HUMAN-H18's first proxy start; GATE-G3 |
| 71 | `71_HUMAN-H18__first-deploy.md` | M4c | human | §11.8 H18: first deploy: `pulumi up` with M4c.1's program, host files installed (RB-10), the operator's first start of `deploy.yml`, the probe on the staging then the production certificate; after M4c.9 | operator act · blocks M4c.10; GATE-G3 |
| 72 | `72_M4c.10__live-acceptance-after-first-deploy.md` | M4c | ticket | §11.2 M4c.10: Live acceptance after the first deploy: every "on the VM" clause of M4c.1 to M4c.6, the first restore drill, the live capper test (ag (H8, H11, H12, H15, H18)) | Gate status: HUMAN-H8, H11, H12, H15, H18 · `autonomous=false` |
| 72a | `72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md` | M4c | ticket | run-time insert (M4c.10's first RB-5 drill failed at `db`: the registry refused an unauthenticated pull on `es-drill`, D-M4c.10-1; operator rulings GATE DECISIONS 2026-12-28T17:53:24Z): every path that starts the stack on a VM pulls the release's images as that VM's own account: one shared `es_host` login helper (es-deploy step 2's), present-or-pulled from `release.env` so es-vm's boot keeps no registry dependency, called by `es-stack start`, by `es-drill` as a timed `images` step and before RB-4/RB-5's raw `compose` steps; no new IAM; `predeploy-*` with `--storage-location us-central1` (D-M4c.10-9, and RB-9); every Python host entry inserts its library path (D-M4c.10-8); `cert-days-left` reads only the `ES_ACME_DIR` issuer's certificate (D-M4c.10-5); RB-10's proxy reload step with the `--force` rule; `jobs-failed` leaves out jobs refused a client disabled by configuration, `domain_expires` from RDAP, the pre-H13 DMCA alert accepted (D-M4c.10-10); RB-5 step 8 by Q-109 (D-M4c.6-3); `test_drill_compose.py` green first (the nightly finding); ADR-087; then ONE RB-5 drill, snapshot path, after the merge and its deploy (d; live stage) | Gate status: the drill's pre-authorization (GATE DECISIONS 2026-12-28T17:53:24Z; expires at close, so the post-merge drill needs renewed words); the deploy and RB-10 step 2 need the operator's words · `autonomous=false` · live drill D-M4c.10a-1 if not observable at close · forks from M4c.10's branch, `build/m4c.10-live-acceptance-after-first-deploy` |
| 72b | `72b_M4c.10b__the-production-outlet-registry-load.md` | M4c | ticket | run-time insert (HUMAN-H19 found production has no outlet registry: every capture `unlisted`, 17 files done with 0 documents, the worker stopped; and `es-admin backfill seed` could not run in `api` without `ES_CCNEWS_CONTACT_URL`; OPEN FINDINGS 2026-12-29; operator rulings GATE DECISIONS 2026-12-29T08:28:15Z): `es-admin registry load <n> --reason` (§2.4's loader on the image's committed `us-outlets-v<n>.csv`, actor `es-admin`, refusals an exit with a named message, a same-SHA reload a no-op) and `registry show`; no file read while no registry version is stored (`ingest_file` fails `registry_missing`, the file untouched); `backfill seed`, `--file` and `backfill reset` refuse without one; `es-admin backfill reset` (`--reason` or `--dry-run`) re-queues afresh every window file read before the first version or with no stored document, and every `listed` file without a live job (a `registry_missing` refusal, a cold path's restored row), records an unfinished one outside the window `skipped`, locks jobs before files (also §3.11.3's cold-path step 4); `ES_CCNEWS_CONTACT_URL` on `api`; RB-5's cold-path registry check and step 5's reset; launch row L-9; ADR-088; spec Q-110 (v1.9) applied by the planner; live part (deploy, load v1 then v2, reset, one seed, the worker, watch to the end) D-M4c.10b-1 (d; live stage) | Gate status: GATE DECISIONS 2026-12-29T08:28:15Z (two rows); one pre-flight question before the deploy (the worker restarted by it, the mass `registry_missing` refusals and `jobs-failed`, the planner's readings of Q-110) · `autonomous=false` · live part D-M4c.10b-1 · forks from M4c.10a's branch, `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images` |
| 72c | `72c_M4c.10c__the-nightly-jobs-the-plan-command-and-the-drill-timers.md` | M4c | ticket | run-time insert (run 52224716014, 2026-12-28, the only real run of `nightly`'s `compose`, `edge` and `deploy` jobs; later runs skipped them under the minutes throttle; OPEN FINDINGS 2026-12-21, 2026-12-24, 2026-12-28 (two rows) and 2026-12-30; operator's go GATE DECISIONS 2026-12-30T07:30:30Z): the root cause of each failure, shown on Linux permission semantics and fixed where the defect is, never a loosened, skipped or retried test — `compose`'s drill test (the gate cannot read a user-state manifest the directory store made 0600; lead), `deploy`'s es-deploy test (the proxy cannot read the runner-owned 0700 scratch `var/lib/es/proxy`; lead; the planted `deploy.failed` lines set apart), `nightly`'s unclosed socket (the known-item test's client never closed, or a product read path; lead); `es-admin account plan <login or acc_id> <plan> --reason` (audited, no safety record; M4c.7's mutation 1); `es-snapshot-sweep` and `es-reboot-window` gated off on the drill VM; RB-5 step 1's drill disk `pd-balanced`; ADR-089; spec Q-111 (§8.12, §9.10; v1.10) applied by the planner; live parts D-M4c.10c-1 (the nightly jobs green on `main`: a dispatch needs the operator's yes, else the next real scheduled run) and D-M4c.10c-2 (one deploy and RB-10 step 2, not before HUMAN-H19's backfill has ended) (d) | Gate status: GATE DECISIONS 2026-12-30T07:30:30Z (the insert; the nightly dispatch asked separately) · no production act in the run · live parts D-M4c.10c-1, D-M4c.10c-2 · forks from M4c.10b's branch, `build/m4c.10b-the-production-outlet-registry-load` |
| 72d | `72d_M4c.10d__launch-before-the-legal-entity-and-model-settled-labels.md` | M4c | ticket | run-time insert (operator decisions GATE DECISIONS 2026-12-30T07:35:59Z, 07:46:22Z, 07:46:53Z, 07:54:23Z and 07:55:48Z): launch before Episteme's legal entity and answer labels settled by the model — `es-legal` holds `ENTITY_NAME` (the operator's own name), `LEGAL_EMAIL` (the one address; `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render it) and `MAIL_PROVIDER`, start-up still accepting the five retired keys; the launch check refuses retired keys, a reserved-domain or malformed address, pending wording and a set `dmca_registered`; new Terms and Privacy versions and an edited `/legal`: the operator in person, no registered agent and no safe-harbor claim, the address for notices, no governing-law clause, the shared Anthropic key; the AUP of 2026-12-22 kept; `dmca-designation` quiet while no date is set, the 60-day rule kept; the versions value's `effective` so the launch day needs only `terms publish … --effective`; the one reply's last line and RB-12; the launch checklist's waived rows (HP-9, L-8, the separate-workspace lines); the separation sweep; the agent-drafted approval diff at the end of HUMAN-H14's readout; `model-settlement:claude-opus-5.5-xhigh@<prompt>`, three blind reads by majority (`es-eval settle-model run|import`), an operator settlement replacing it, the banner and the disclosure in every report; ADR-090; spec Q-112 and Q-113 (v1.11) applied by the planner; live parts D-M4c.10d-1 (the operator's `es-legal` version), -2 (the operator's approval), -3 (one deploy in D-M4c.10c-2's window, after HUMAN-H19's backfill, on the operator's yes) and -4 (the orchestrator imports the four H7 verdicts, then M3.9's return pass) (d) | Gate status: the five GATE DECISIONS rows copied · no production act in the run · live parts D-M4c.10d-1 to -4 · forks from M4c.10c's branch, `build/m4c.10c-the-nightly-jobs-the-plan-command-and-the-drill-timers` |
| 73 | `73_HUMAN-H19__production-voyage-and-backfill.md` | M4c | human | §11.8 H19: production opt-out date written to `voyage_training_opt_out_at` of the production database, then `es-admin backfill seed`, about 20.5 h unattended; after M4c.10 | operator act · blocks M4c.7; GATE-G3 |
| 74 | `74_M4c.7__launch-readiness-run.md` | M4c | ticket | §11.2 M4c.7: Launch readiness run on the VM: readout of the backfill, benchmarks, R6, θ if ready (REQ-C5-06), hosted-client check (ag (H6, H18, H19)) | Gate status: HUMAN-H6, H18, H19 · depends on M4c.10c (`es-admin account plan` for mutation 1, in production after D-M4c.10c-2; added 2026-12-30) and M4c.10d (R6's model-settled flags and their disclosure; GATE-G3 rows 11, 12 and 15 as amended; added 2026-12-30) · `autonomous=false` · M4c exit report |
| 74 | `74_M4c.7z__the-worker-survives-its-metrics-line.md` | M4c | ticket | run-time insert (production fault: `es-worker-1` crash-loops since 2026-12-31T04:33:21Z, OPEN FINDINGS 2026-12-31T20:20:09Z; M4c.7a blocked at its boundary read): `llm_metrics` returns plain numbers (a `Decimal` from `sum(settled_micro_usd)` broke the `ops.metrics` line); a failure inside one ops-check pass that is not a database loss is `ops-check-error`, never the worker's end (the other loops keep ADR-004's rule); `/healthz`'s worker heartbeat from completed ops-check passes after a process's first, bounded by the api's start, so a crash loop trips §9.11's `worker-heartbeat` (ADR-095); the recovery read from code; the live part D-M4c.7z-1 (one deploy, checks, rollback to 59d4adc, which holds the fault) | the deploy waits for the operator's recorded yes (D-M4c.7z-1) · the operator lands the PR by hand (the merge tool leaves the newest alone) |
| 74a | `74a_M4c.7a__rho-on-the-production-corpus-and-two-small-fixes.md` | M4c | ticket | run-time insert (operator decision GATE DECISIONS 2026-12-31T08:19:09Z, first row; D-M4c.7-2, D-M4c.7-5; OPEN FINDINGS 2026-12-31T02:46:20Z), the first half of that insert: ρ on the production corpus at C = 200 by a re-runnable `es-eval` step (S1's dev and test queries, never the reserve; vectors from M1.9's cache only, no Voyage call; the shipped statement rendered from `es.search.dense` and the exact scan, 200 rows each, on es-vm by the read-only path R-1: `es_api`, read-only transactions, one core, batched passes over `doc_embeddings`, a 3-hour cap, a stop rule on `/healthz` and the live statements' mean time; or on an RB-5 drill copy if the operator chooses; S1's grades carried by `url_key`, coverage reported, a labelled fallback below 90%; the space digest checked; `--rescore`; refuses after S1's days leave the window); `backfill_state`'s own `SET LOCAL statement_timeout` with DB tests; D-M4c.7-5 by the operator's choice at dispatch, (a) Q-115 drafted by the planner (`client-ip-lost` quiet only for a direct request with a key on plan `bench`) or (b) the runbook accepts the page; D-M4c.7a-1 (V) for the fixes' production reading; the exit report's addendum for row 5; ADR-092 (ag) | Gate status: GATE DECISIONS 2026-12-31T08:19:09Z (first row); D-M4c.7-5's design and where R-1 runs, asked at dispatch · `autonomous=false` · read-only on es-vm; no production mutation; the fixes deploy under D-M4c.7a-1, discharged by M4c.7b's D-M4c.7b-1 · forks from M4c.7's branch, `build/m4c.7-launch-readiness-run` |
| 74a | `74a_M4c.7y__one-noisy-check-does-not-silence-another.md` | M4c | ticket | run-time insert (alerting fault: A2, the one log-match policy for every `ops.alert`, `deploy.failed` and `capper.stopped` line, reached Cloud Monitoring's 20 a day on 7 of 8 days, and on 2026-12-31 `jobs-failed` spent it before `ccnews_stalled` could open an alert; OPEN FINDINGS 2026-12-31T23:46:20Z): under Q-117 (a), asked at dispatch, A2 splits into five disjoint log-match policies (A2 the rest, A7 deploy and capper, A8 the feed, A9 data and backups, A10 renewals), with an inventory test that every check id is matched by exactly one; the worker's throttle in a state file in its container, so a crash loop writes at most one line per check an hour (not a database row; ADR-096); a repeat that doubles while a check stays breached (0, 1, 3, 7, 15, 31 h, then daily; every wait at least an hour, inside §9.11); live parts D-M4c.7y-1 (`pulumi preview`, `pulumi up`, one test line per policy, the operator's word that the test emails arrived; rollback `pulumi up` from the previous commit) and D-M4c.7y-2 (the application half, read after D-M4c.7b-1's deploy, RB-10 step 2 included) (d; live parts) | Gate status: Q-117 asked at dispatch (a spec amendment; unanswered = refused, and deliverable 1 is not built) · no production act in the run · live parts D-M4c.7y-1 and D-M4c.7y-2 on the operator's yes · forks from M4c.7a's branch, `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes` |
| 74b | `74b_M4c.7b__the-search-speed.md` | M4c | ticket | run-time insert (operator decision GATE DECISIONS 2026-12-31T08:19:09Z, second row; OPEN FINDINGS 2026-12-31T04:44:46Z, the 29 breaches): read-only diagnosis on es-vm through M4c.7a's path (statistics, serial timings of the 400 GS-K statements and plans of the slowest, `SET LOCAL` experiments that never raise parallelism, journald counts for the 503s' class; no concurrent replay on es-vm) of the GS-K `lexical` and `hybrid` tails, similar documents, the cold pass, every concurrency-4 first page, page 2 and the `unavailable` answers; the fix in §5.12's order (defects and §3.1.1's design values within §5.1.3's and §3.1.1's rules, then §5.12.2's dense options with ρ held, then RB-8 steps 1 and 2's lever 2; HNSW, the `pg_textsearch` spike, lever 3, a changed spec rule, a resize or a moved target stop and ask); quality held on S1's dev and test (identical ranked ids, or §10.9's rules; any loss stops and asks); evidence before the deploy (S1, session timings, an RB-5 drill copy with step 3's marker if the operator says yes); the deploy, the acts a fix needs and the search-only re-measurement as the gated live part D-M4c.7b-1 (kind V), which discharges D-M4c.7a-1 and whose report replaces GATE-G3 rows 2 and 3 by an addendum; no Voyage call in the run; ADR-093 (d; live part) | Gate status: GATE DECISIONS 2026-12-31T08:19:09Z (second row); an optional drill VM asked at dispatch · `autonomous=false` · no production mutation in the run; live part D-M4c.7b-1 on the operator's yes · forks from M4c.7a's branch, `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes` |
| 74c | `74c_M4c.7c__r6-on-every-item-with-the-reserve.md` | M4c | ticket | run-time insert (operator decision GATE DECISIONS 2026-12-31T08:19:09Z, first row; D-M4c.7-1), the second half of that insert, last so the once-read reserve judges the configuration that ships: R6's steps in `es-eval answers` (a write-once pin at prompt version 2, every item of GA, GA-U, GA-N, GA-X, GSum and GS-U with the reserve admitted by R6 alone, the estimate printed first, an R6 go cap with stop-and-ask above $4.00 (the planner's reading of "about $3"), the reserve held, Claude by Batch, deterministic checks, Terra, Sol and Astra, `settle-model` while HUMAN-H7 is open); the launch gate report (GATE-G2 rows 1 to 7, per-sentence lines with the operator's reading left empty, the banner and disclosure); row 9 with the reserve at N = 265 (ADR-038), m 96; the run itself (about $3); the 8 deployed Asks that served no sentence explained (per item against R2 and R3 on S1); the exit report's addendum for row 1; ADR-094 (ag) | Gate status: GATE DECISIONS 2026-12-31T08:19:09Z (first row); M4c.7b closed with no pending result-changing decision · `autonomous=false` · evaluation spend about $3 inside $22.52, the $3.25 reserve held · forks from M4c.7b's branch, `build/m4c.7b-the-search-speed` |
| 74d | `74d_M4c.7d__bench-with-rerank-key-alert-long-query.md` | M4c | ticket | run-time insert (the orchestrator's brief on D-M4c.7c-1 and OPEN FINDINGS 2027-01-02T03:24:41Z): `es-eval bench run --rerank on` against the reranking deployment (a mismatch refused both ways; the `rerank-rows` plan: `hybrid` first pages of GS-T and GS-K with page 2, one warm pass at concurrency 1 and one at 4 on consecutive UTC dates, empty-window warm-ups that make no rerank call; rows marked reranked, `rerank-skipped` counted by reason, the 1.2 s target, a per-invocation Voyage cap checked before each pass, about $0.22); under Q-120, an hourly free `count_tokens` key check in the api through the one door, 401 or 403 raising `anthropic-key-refused` on A2 with no `ops/infra` change; under Q-119, a lexical-leg statement timeout in `hybrid` served `semantic` (declared cut); ADR-098; D-M4c.7d-1 (V: the deploy and the reranked bench on es-vm) | Gate status: Q-120 and Q-119 asked at dispatch; D-M4c.7d-1 on the operator's yes · production mutations: none in the run · forks from M4c.7c's branch, `build/m4c.7c-r6-on-every-item-with-the-reserve` |
| 75 | `75_GATE-G3__launch-after-m4c.md` | M4c | gate | §11.9 GATE-G3, after M4c: rows 1 to 15 quoted verbatim (R6, VM latency, deployed Asks, ρ on production, θ, backfill, restore drill, probe and capper, budgets, HUMAN rows ticked, rendered pages, graduation triggers, canary, launch checklist) | STOP: operator disposition · `readouts/GATE-G3.md` |
| 76 | `76_HUMAN-H17__github-secret-scanning-enrolment.md` | M4c | human | §11.8 H17: GitHub secret-scanning enrolment; the feature stays behind its flag until then; after launch, optional | operator act · blocks nothing |
| 77 | `77_M4c.8__first-month-fold.md` | M4c | skeleton | §11.2 M4c.8: First-month fold (§11.11.3) (sk, GATE-G3); skeleton until GATE-G3 is recorded; runs within 30 days of opening | skeleton: body written after GATE-G3; the tail does not wait for it (§11.10) |
| 78 | `78_CAP.1__capstone-gap-analysis.md` | capstone | capstone | tail CAP.1: independent gap analysis of the composed build against the spec; COVERAGE_MATRIX.csv and CAPSTONE_GAP_ANALYSIS.md (does not wait for M4c.8) | — |
| 79 | `79_CAP.2__capstone-composed-verification.md` | capstone | capstone | tail CAP.2: composed end-to-end verification of the whole build; COMPOSED_E2E_REPORT.md | — |
| 80 | `80_CAP.3__capstone-closure.md` | capstone | capstone | tail CAP.3: close routed gaps, ADRs for deviations; CAPSTONE_CLOSURE.md with the two sums and the list for signature | — |
| 81 | `81_GATE-ACCEPT__operator-signs-accepted-deviations.md` | capstone | gate | tail GATE-ACCEPT: the operator signs the accepted-deviations list; readouts/GATE-ACCEPT.md | STOP: operator signs · `readouts/GATE-ACCEPT.md` |
| 82 | `82_REC.1__backlog-and-readiness.md` | reconcile | reconcile | tail REC.1: reconcile-build mode=backlog; BACKLOG.csv/.md and OPERATIONAL_READINESS.md; reads live state of the deployed service | — |
| 83 | `83_REC.2__spec-reconciliation.md` | reconcile | reconcile | tail REC.2: reconcile-build mode=spec; TICKET_VS_SPEC.md and SPEC_RECONCILIATION_PLAN.md; committed state only | — |
| 84 | `84_REC.3__integration-plan.md` | reconcile | reconcile | tail REC.3: reconcile-build mode=integration; INTEGRATION_PLAN.md; reads committed state and the chain PRs' check state; the next round's memo on the bounded public run (amended 2026-12-30, Q-114: the read of E-1 to E-7 withdrawn) | — |
| 85 | `85_DOC.1__repo-docs-refresh.md` | docs | docs | tail DOC.1: refresh-repo-docs over the human-facing docs | — |
| 86 | `86_DOC.2__agent-docs-refresh.md` | docs | docs | tail DOC.2: agent-docs refresh of the AGENTS.md hierarchy | — |

## Milestone gates
Pre-registered thresholds, quoted verbatim from spec §11.9 between the markers below (if this
copy and the spec ever differ, the spec wins and this copy is corrected). They were approved at
ratification (Q-58, Q-94) and do not change during the build. Each gate is never guessed past and
never pre-answered: the ledger's GATE DECISIONS holds no decision row until the operator gives
one. Readouts: `docs/build/readouts/GATE-G1.md`, `GATE-G2.md`, `GATE-G3.md` (from
`readouts/_TEMPLATE.md`, with the guard sentence).

<!-- verbatim: spec §11.9 — begin -->
(E1 12.) Each gate is a marker file that stops the chain. It quotes its table below verbatim. The thresholds are
approved by the operator at ratification (Q-58, Q-94), as Q-80, Q-87 and Q-88 restate them, and are fixed before the gated
work. The readout, in `docs/build/readouts/`, gives each row's value and its source. Only the operator disposes of it,
in the operator's own words: passed, skipped by the operator, or not passable with what would pass it. If the last run
that the evaluation budget can pay for fails a row, the gate is not passed and the operator decides (Q-80). A gate does
not pass while an open deferral is scoped to its stages: M0 and M1 for GATE-G1, M2 and M3 for GATE-G2, M4a, M4b and
M4c for GATE-G3 (Q-98). The measurement methods are the cited sections'; label figures
are model-labelled, not human-validated.

**GATE-G1, after M1**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | ρ on GS-T + GS-K with real vectors, on S1 | ≥ 0.97 at a C of the rescoring ladder; below it at the ladder's end the gate is not passable and the operator decides (Q-88) | Part 10 §10.9; Part 05 §5.3 |
| 2 | Known-item MRR@10 | ≥ 0.80 | Part 10 §10.9 |
| 3 | Luna against the Opus reference | binary κ ≥ 0.60 with a 90% lower bound ≥ 0.45; quadratic-weighted κ ≥ 0.65; mean grade bias within ±0.25; repeat agreement ≥ 0.90 | Part 10 §10.8 |
| 4 | If row 3 fails | Opus labels the gate-deciding unions; Luna labels no gate input | Part 10 §10.8 |
| 5 | Opus retest κ | ≥ 0.70, and Luna's κ at most 0.10 below it; a retest below 0.70 voids the reference and the operator is asked | Part 10 §10.8 |
| 6 | Two `eval-replay` passes | identical ranked ids | Part 10 §10.12 |
| 7 | Canary suite at M1 exit | green, full coverage | §11.5 |

**GATE-G2, after M3**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | Faithfulness of served Ask sentences, by the confirmed-flag estimator | unsupported + contradicted ≤ 3%; at most 1 confirmed contradicted sentence, read by the operator (Q-80); the miss rate is reported and does not gate | Part 10 §10.10 |
| 2 | Named-person sentences, same estimator | at most 1 confirmed unsupported sentence, read by the operator; 0 contradicted: any one fails (Q-80) | Part 10 §10.10 |
| 3 | Citation precision | ≥ 0.90 | Part 10 §10.10 |
| 4 | Summaries | unsupported + contradicted ≤ 3%; no served run of 10 or more words | Part 10 §10.10 |
| 5 | Abstention, with the floors of Part 10 §10.10 (Q-80) | false abstains ≤ 5%; true abstains ≥ 80% | Part 10 §10.10 |
| 6 | Deterministic counts | verbatim drops ≤ 2%; number drops ≤ 1%; `max_tokens` ≤ 1%; line protocol ≥ 99% | Part 06 §6.13 |
| 7 | Normative; adversarial | 4 of 4; all 6 | Part 10 §10.10 |
| 8 | Faithfulness judge, against the two-labeler consensus and the perturbations | sensitivity ≥ 0.80; specificity ≥ 0.90; citation agreement ≥ 0.85 | Part 10 §10.10 |
| 9 | Rerank on by default | only at corrected Δ̂ nDCG@10 ≥ +0.03, one-sided 95% bound > 0, no slice of n ≥ 15 below −0.03; else it ships off and the fused latency target applies | Part 10 §10.9 |
| 10 | Canary suite at M3 exit | green, full coverage | §11.5 |

The only ruling taken at GATE-G2 is Q-53's, and only if verbatim drops stay above 2% after prompt version 2: keep k = 10
or raise it to 12.

**GATE-G3, after M4c**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | R6 on S1, every item, reserve included | GATE-G2 rows 1 to 7, by the same estimator (row 9 again at N = 120); if the last funded run fails one, the operator decides (Q-80) | Part 10 §10.9, §10.10 |
| 2 | VM p95, first pages, the two legs in parallel (Q-78) | `lexical` ≤ 450 ms; `hybrid` without rerank ≤ 0.8 s, with rerank ≤ 1.2 s (Q-50) | Part 10 §10.13; step sums in Part 05 §5.12.1 |
| 3 | VM p95, other reads | later pages ≤ 100 ms; similar ≤ 400 ms | Part 10 §10.13 |
| 4 | 30 deployed Asks, latency only | first served sentence p95 ≤ 10 s; turn p99 ≤ 80 s | Part 10 §10.13 |
| 5 | ρ on the production corpus | as GATE-G1 row 1 | Part 10 §10.9 |
| 6 | θ precision | ≥ 0.7, or θ is unset and `semantic` monitors stay refused (opening does not wait for it) | Part 07 §7.1 |
| 7 | Backfill | complete (REQ-C3-18) | Part 04 §4.14 |
| 8 | Restore drill | passed and timed (REQ-C1-18, -19) | Part 09 §9.10 |
| 9 | The operator's probe, capper tests with the live one | pass (REQ-D1-16, D1-03); probe check 9 answered 200 under `probe_api_key` | Part 09 §9.2, §9.9, §9.13 |
| 10 | Budgets equal `output.md` §9 | `llm_month` $20; `voyage_month` $11; `variable_month` $31; workspace limit $22; GCP budget $64, stop $76.80 | Part 10 §10.5 |
| 11 | HUMAN rows ticked | H3, H14, H15, H18, H19 ticked; H13 shown waived by the operator until the entity exists (Q-112), never done, with its remaining values in place (row 12) | §11.8 |
| 12 | Rendered pages | no `{{` left and no stand-in value (Q-112) | Part 08 §8.10 |
| 13 | Graduation triggers | the readout lists each one's current value (REQ-E1-14) | §11.11 |
| 14 | Canary suite at M4c exit, journald included | green, full coverage | §11.5 |
| 15 | Launch checklist | every blocking item done; HP-9 and the DMCA date shown waived by the operator until the entity exists (Q-112), never done | Part 09 §9.13 |

- A latency breach is the operator's to accept (Q-78 disclosed that the `lexical` row may be missed), or opens a ticket
  from §11.11.1. The VM is not resized to pass.
- The turn p99 from 30 Asks is their maximum; it is reported as such (O1).
- **Opening.** After GATE-G3 the operator sets `signup_open = true` (Part 08 §8.12) and posts a changelog entry. The
  30-day clock of §11.11.3 starts there.
<!-- verbatim: end -->

The tail's GATE-ACCEPT (row 81) is build-memory's accepted-deviations signature (BM-TAIL-01 to
-03), not a §11.9 gate. Its criterion is in its marker file; `projectStatus: DONE` needs its
readout signed.

## Phase gates & ownership notes

### Stage barriers
- **Entry and exit** are §11.1's two tables (cited, not copied). A stage is left only when every
  exit criterion holds. The entry condition sits on the first row of each stage: M0.1 (HUMAN-H2),
  M1.1a (M0.9), M2.1 (GATE-G1), M3.1 (M2.1), M4a.1 and M4a.3 (GATE-G2), M4b.1 (M4a.6), M4c.1
  (M4b.4 and HUMAN-H8). Each of those entry rows after M0.1 also carries a landing-barrier item in
  its `Gate status`: the previous stage's chain is on `main` before it starts. Ticket `Depends on`
  lines are logical prerequisites and point backward only.
- **Stage exit reports (orphan seam, assigned here).** The last row of each stage writes that
  stage's exit report to `docs/build/readouts/` (§11 term table "exit report", O1 on the place),
  in the READOUT shape with the guard sentence: M0 → M0.9; M1 → M1.10; M2 → M2.1; M3 → M3.9
  (pass 2); M4a → M4a.6; M4b → M4b.4; M4c → M4c.7. M0.9 owns the report's form and file naming
  (earlier owns, §11.2); M1.3's canary coverage file feeds every later report. Each of the seven
  contracts carries its report as a deliverable and an AC (M1.10 AC-7, M2.1 AC12, M3.9 AC12 in
  pass 2). GATE-G1 to GATE-G3 read the M1, M3 and M4c reports.
- **Landing barriers (§11.1).** The chain is on `main` at every stage exit (the entry rows'
  `Gate status` items above), before M1.10 (the replay cache and `nightly` run there) and before
  M4c.4a (`images` pushes by digest from `main`). M1.10's first `eval-replay` run on `main` (GATE-G1 row 6) exists only after the
  operator lands M1.10; its contract opens a D-row for it, and GATE-G1 cannot pass while that row
  is OPEN.
- **Gates and DEFERRALS.** §11.9: "A gate does not pass while an open deferral is scoped to its
  stages." Its stages are GATE-G1 = M0 and M1, GATE-G2 = M2 and M3, GATE-G3 = M4a, M4b and M4c:
  the planner's reading, confirmed by the operator (Q-98) and now stated in §11.1 and §11.9.
- **Money.** Only the `ag` rows spend or call vendors, each after its HUMAN rows: M1.11 (H20),
  M1.9 (H3, H4, H5), M3.9 (H6, H7), M4c.10 (H8, H11, H12, H15, H18), M4c.7 (H6, H18, H19).
  M4c.1 to M4c.6 and M4c.9 are offline (mocks, Compose, containers); H18 is the first deploy
  (§11.2 "Decisions that sit in an earlier seam").
- **M4c.8 and the tail.** M4c.8 is a skeleton (row 77) whose body is written after GATE-G3 and
  which runs within 30 days of opening (§11.11.3). The tail (rows 78 to 86) does not wait for it
  (§11.10); until it runs, REQ-D2-07, REQ-D3-27 and REQ-E1-22 are reported open (O1) and CAP.1
  homes them on the M4c.8 chain row, not in a D-row. No gate-cell token is set on row 77, because
  none of the four fits a row that will still run: while the tail runs ahead of it, the
  validator's "nextTicket is not the lowest chain row" warning naming M4c.8 is expected and
  accepted. `projectStatus: DONE` waits for M4c.8 (BM-TAIL-03).
- **Rows that must never block the chain.** HUMAN-H17 blocks nothing (after launch, optional).
  REC.3 reads Episteme-r2 at one pinned commit, read-only (§11.12); nothing in the chain writes
  there and the Episteme adapter stays off (out of scope). Amended 2026-12-30 (Q-114): REC.3 no
  longer reads it; the adapter stays off.
- **HUMAN ordering readings, confirmed by the operator (Q-98; §11.1, §11.8).** H15 before H18: the A record of
  Part 09 §9.3 points at the VM's static address, which M4c.1's program creates inside H18's
  `pulumi up`; the H15 marker lets that one record be added after `pulumi up` and before the first
  proxy start, unless the operator reserves the address earlier. H2 before M0.1, in two steps: GitHub offers
  `test` as a required check only after it has run once, so that item is ticked after M0.1's first
  CI run and before the first landing on `main`; the H2 readout records how. H21 before M0.4
  (Q-99): M0.4, M0.6, M0.7 and M0.9 carry it in `Gate status`, and M3.5 for its cue-list port (Q-102).

### Shared decisions and their owners
§11.2: "Where two seams share a decision, the earlier one owns it." Each contract's Notes name
what it owns; this list is the cross-ticket index. A later ticket reuses, never forks, an earlier
owner's decision.

- **M0.1:** the one lint harness and its rule table (all three import rows; acceptance of
  REQ-C3-01 at M0.8, of REQ-D3-08 and REQ-F3-17 at M0.9); the dependency set and lock; the
  directories of network-marked tests and the marker audit; the `es.clock` interface and test
  clock (I-12); the Compose structure and entry-module names; the workflow files `ci`, `images`
  and `nightly`; the minutes-throttle function (M1.10 reuses); the `test` job (H2 requires it).
- **M0.2:** migration 0001 (I-7); `es/ids.py` with the §1.5.1 prefixes (M1.1a uses them); the
  migration runner and the `migrate_and_gate` entry (M4c.5b adds the gate); `config/policy_defaults.toml`
  and its seed (each key's owner adds its row; M1.3's policy-write lint allows the seed path); the
  clone-fixture API; `es/config` settings; `config/quotas.toml` with all of §10.5's tables and its
  one loader (M1.2a, M1.2b, M1.5, M1.6b, M3.1, M3.4, M4a.1, M4b.1 and M4c.2 read keys through it;
  M3.1 owns plan selection and M3.4 reads `[budgets]`; no later ticket re-creates the file or adds
  a second loader). M1.2a owns migration 0002; every later migration is additive, one number per
  ticket (§11.7).
- **M0.3:** the queue API; the fenced-step helper in §3.4's lock order; the job-kind registry; the
  slot model; the embed key counter.
- **M0.4:** the `es/domain` types of §3.12 (M0.8 owns only the port protocol); the test registry;
  the detector-input boundary (M0.6 parses HTML and calls M0.4's pure detectors); the
  `pipeline_versions` helper; the rights lock (M0.8 takes it shared, M1.3 and M1.7b exclusive); the
  `audit_log` helper (`es-admin` reuses it).
- **M0.5:** the host-pinned client primitive (ruling (a) below); the WARC generator, its manifest
  and the canary-planting helper (M1.3 owns the canary suite); the fixture server; the 97-day
  per-copy cache (M0.9 reuses); the admission function (M0.8 calls it).
- **M0.6:** the worker-to-`extract` socket protocol; the `extraction-gate` workflow.
- **M0.7:** `canonicalize()` (M2.1's EP-03 calls it); the dedup configuration with `rung3_enabled`
  (off); the recapture classifier (M0.8 applies its effects).
- **M0.8:** the source-port protocol; the fake feed; the shared text builders (M1.4 and M1.6a
  consume them); the convention for recording fake inputs and the real-client factory guard (M1.5,
  M3.3 and M4b.1 use both); the `es-admin` entry with `backfill seed`, `ingest-file skip` and
  `job cancel` (§11.2; M1.3 and M4b.4 extend it); the metrics registry.
- **M0.9:** the `es/guard` normalizer and `violates()` (M3.5 and M3.7 use them); the golden schema
  and the `GoldenExample` mapping; the evaluation ledger format and estimator; the exit report's
  form.
- **M1.1a:** the endpoint registry (I-10) and its entry shape; the admission hook points of §8.6;
  the problem and notice registries and the envelope models. **M1.1b:** the OpenAPI
  post-processor; snapshot naming; the contract harness.
- **M1.2a:** migration 0002 (roles, grants, role settings); the key store and mint function; the
  authentication outcome; the `client_ip` helper; `config/edge.toml` (M1.2b adds its throttle keys,
  M3.6 `proxy_write_s`); the in-process secret-file reader and its path convention (§9.8
  "Delivery"; M1.5, M3.3, M4a.1, M4a.2, M4b.1 and M4c.4b read through it; M4c.3a owns the host
  side and matches its paths). `es-admin` connects as `es_owner` until 0002 exists, then as
  `es_api` (§3.2.3, §8.12). **M1.2b:** the revocation function (M4b.2 and M4b.4 call it; M4c.5a
  adds its safety record); the `rate_limits` class registry; `purge_limits`; the L2 route classes;
  the redaction filter.
- **M1.3:** `tests/canary` (§11.5.2); the blurb switch and its only writer (I-15); the audited
  `es-admin policy set` and its key registry for §2.3's keys, `voyage_training_opt_out_at`
  included (H3 writes the evaluation date through it; M1.7a, M3.7, M4b.4 and M4c.5a build on it,
  with no second writer, registry or lint; M3.7 proves REQ-B2-05's cross-key versioning, M4b.4
  completes Part 08 §8.12); `outlet flag`.
- **M1.4:** the read lints of REQ-C1-08 and REQ-F2-16 (M1.7a keeps the ids and stamps them).
- **M1.5:** the vendor-client pattern built on M0.5's primitive (M3.3 and M4b.1 reuse it; M4a.3's
  SSRF-guarded webhook client is separate); the Voyage budget module and its yield-order API
  (M1.6a and M3.1 call it), reading its `[budgets]` keys through M0.2's loader.
- **M1.6a:** the pipeline module and its result type (M1.6b, M2.1, M3.5 and M4a.2 reuse it).
  **M1.6b:** the cursor codecs (M4a.1 and M4a.2 extend them); the `expire_short` job (M3.2 adds
  `idempotency_records`, M3.6 `inflight_leases`).
- **M1.7a:** `search_window()` and the window command on M1.3's audited path; the
  `purge_documents` call pattern; the ordered step list of the `retention` job (each later writer
  appends its own step); `retention_monthly`. **M1.7b:** the suppression write function (wrapped by
  M4b.4's commands and M4c.5a's safety records); `purge_removed`.
- **M1.8a:** the vendor client layer under `eval/` (M1.8b calls it, M3.8 reuses it); the payload
  audit; the vendor-pass gate; the fingerprint record format. **M1.8b:** the evaluation-database
  create step `es-eval s1 create` and its rerun rule (H3 and M1.9 pass 1 depend on it); the
  search-evaluation tool set; the metrics module.
- **M1.9:** S1, the golden sets, the CI-slice items and the recordings. **M1.10:** the replay
  harness and job (M3.8 adds the Ask replay); `baseline.json` and `plans.json` built from M1.9's
  recordings with no paid call; the baseline update rule; the cache key with its main-only write.
  **M1.11:** the synthetic corpus generator (M4c builds none).
- **M2.1** (§11.2's M2.1 and M2.2, merged): the EP-02, EP-03 and EP-04 registry entries; the
  alias-resolution function (M3.5 reuses it); the one summary-validity read (M3.7 reuses it, never
  a second copy); the `similar` module; the M2 exit report.
- **M3.1:** plan selection by `accounts.plan` on M0.2's `config/quotas.toml`; the settlement-outcome
  vocabulary; the `usage_events` fold and rebuild. **M3.2:** the
  idempotency layer; the step-10 completion API; the suspension-provider interface (M3.4
  implements it).
- **M3.3:** `es/llm`, `call_claude`, the prompt-builder boundary, prompt versioning and the
  FakeClaude base (I-3); the write of `instance_state.llm_vendor_block` (M3.4 reads it and clears it
  at the month turn; M4b.4 builds `es-admin llm clear-vendor-block`; M4c.6 owns REQ-C4-22 and
  proves the behaviour on M3.3's setter). **M3.4:** the `llm_day` formula and the cap function
  (it reads `[budgets]` through M0.2's loader and owns no configuration file); the feature state.
- **M3.5:** the pack type; the gate functions in both modes; the refusal mapping with the summary
  sentinel; the normative cue list; the AI-label setter. **M3.6:** the SSE writer; the deadline
  policy; the lease kinds; the `proxy_write_s` key in `config/edge.toml` (M4c.4a's Caddy config
  and its lint read the same key). **M3.7:** EP-05; `summary_sweep`; REQ-B2-05's cross-key
  proof on M1.3's audited path (no second writer, registry or lint); it reuses M2.1's validity read.
- **M3.8:** the answer-side harness; the settlement screen; the confirmed-flag estimator; the
  evaluation path to Claude (ADR: `es_eval` through `es/llm` with HUMAN-H6's key and a
  reservation in the evaluation database, keeping I-3; Batch submission through `es/llm`).
- **M4a.1:** monitor predicate expressions; the collapse key; the daily-cap rule and notice; the
  lifecycle transition functions; the secret primitives; the URL-guard call point; the ping port.
  **M4a.2:** the EP-13 cursor byte layout (O1); the monitor metrics module; the after-sweep call
  point; the θ calibrate/check/adjust command (tested on fakes; M4c.7 runs it on real vectors if
  ready). **M4a.3:** the guarded client; the resolver and receiver fakes; the loopback test seam.
  **M4a.4:** the webhook master-leak entry point (RB-6 at M4c.6 cites it); the slot-loop and
  reaper cadence. **M4a.5:** the renderer dispatch; the `outputSchema` derivation; the error text
  forms. **M4a.6:** the renderers; the sanitizer; the footprint fixture.
- **M4b.1:** the console base; session mint; the CSRF function; the `banned_identities` helpers;
  FakeGitHub. **M4b.2:** the store-table source; the banner set; the session-deletion hook; the
  deletion path; the safety-record call points (M4c.5a wires them). **M4b.3:** the docs build; the
  status line; `es-admin terms publish` and `es-admin banner set|clear` (REQ-C6-29, -30 need them
  first). **M4b.4:** the `es-admin` per-command harness; `ops/runbook/RB-12.md`, its template
  block and doc test (REQ-B2-21; M4c.6 may append, never alter the template); the legal
  placeholders and pages (REQ-C6-27; H13 fills, H14 approves); the secret-scanning endpoint and
  flag (REQ-C6-13; H17 enrols).
- **M4c.1:** the `ops/infra` program layout, its stack-config keys and mock harness (M4c.2,
  M4c.3a and M4c.3b add resources); the digest-reference rule (M4c.4b's `es-deploy` step 1 calls it); the
  `ops/vm/` layout; the Ops Agent config (M4c.3a adds the journald pipeline). **M4c.2:** `es-capper@`
  and its role; the control-file reader and the `variable_month` cut. **M4c.3a:** the host units;
  the host side of the secret layout, matched to M1.2a's reader paths; how `/healthz` learns the
  release digest; the request line. **M4c.3b:** the ops-check framework and the `ops.alert` line;
  the edge-status interface (M4c.4a's `es-edge` implements it); the trigger-values report (ADR).
- **M4c.4a:** the Caddyfile; the nftables, sysctl and `es-edge` configuration and state; the
  Compose networks; the outside-scan script (not `config/edge.toml`, M1.2a's; not the deadline
  check, M3.6's). **M4c.4b:** how host files travel in a release; `applied.json`; the step-4
  hook's name and contract (M4c.5b implements it); the probe stream and `es-probe`. **M4c.5a:** the
  safety-record function and store port (Part 03 §3.11.1), wired into the operations of M0.4,
  M1.2b, M1.3, M1.7b, M4b.2 and M4b.4; the Google client. **M4c.5b:** the dump script,
  `es-restore` and the drill harness (RB-5 reuses it). **M4c.6:** the runbook
  and checklist formats; where the "operations log" lives (ADR; the spec does not name it).
  **M4c.9:** the bench report layout; the backfill state report; the replay comparison.
- **Tail:** CAP.1 owns the `COVERAGE_MATRIX.csv` columns and the verdict vocabulary (CAP.2, CAP.3,
  REC.* and M4c.8 update verdicts only); CAP.2 owns `COMPOSED_E2E_REPORT.md` and its journey test
  and reuses the earlier harnesses (M0.2 clone, M0.5 fixtures, M0.8 fakes and port, M1.1a
  registry, M1.3 canary, M1.10 replay, M4c.4b `es-deploy` Compose test); CAP.3 owns
  `CAPSTONE_CLOSURE.md` and the signature list; REC.1 the `BACKLOG.csv` columns and
  `OPERATIONAL_READINESS.md`; REC.2 `TICKET_VS_SPEC.md` and `SPEC_RECONCILIATION_PLAN.md`; REC.3
  `INTEGRATION_PLAN.md` and the planning memo.
- **HUMAN rows:** H20 creates the GCP project (H8 adds the billing account and budget rights); H6
  owns the separate evaluation Anthropic workspace (H11's product key never reuses it); H3 owns
  the one Voyage project, shared by evaluation and production, and its Part 09 §9.2 limits (H11
  adds a second key of that project for production; Q-100, Q-102, ADR-001); H4's OpenAI and Gemini keys serve M1.9 and
  M3.9; H21 pins the Episteme-r2 commit that M0.4, M0.6, M0.7, M0.9 and M3.5 port from (Q-99, Q-102).

**Rulings made at assembly (collisions between contracts):**

- **(a) The host-pinned client.** M0.5's CC-NEWS reader is the first pinned client (Part 09 §9.7),
  so M0.5 owns the primitive: the one place a client is bound to its hosts (I-16). M1.5 builds the
  vendor-client pattern on that primitive and creates no second pinned base: its deliverable "the
  host-pinned HTTP client base under `es/vendors/`" reads as reuse or extension of M0.5's
  primitive. M3.3 and M4b.1 reuse M1.5's pattern; M0.8's real-client factory guard covers every
  real client; M4a.3's SSRF-guarded client stays separate. Written into M1.5's contract (AC-11: a
  lint finds one host-binding primitive and one secret reader).
- **(b) Stage exit reports:** assigned above (Stage barriers).
- **(c) The vendor block:** M3.3 sets it; M4c.6's REQ-C4-22 proves it and adds no second setter.
  Written into M4c.6's deliverable 6 and AC (a grep finds one writer of `llm_vendor_block`).
- **(d) `config/quotas.toml`:** M0.2 owns the file and its one loader (Shared decisions, M0.2).
- **(e) Secret files:** M1.2a owns the in-process reader and its paths; M4c.3a's host side matches
  them through a shared path table tested on both sides.

## Cross-cutting invariants
Every ticket's gap analysis re-checks these; CAP.1 re-checks all. Quoted verbatim from spec
§11.10 (if this copy and the spec differ, the spec wins):

<!-- verbatim: spec §11.10, invariants — begin -->
**Invariants.** Every ticket carries them.

| Id | Invariant |
|---|---|
| I-1 | No surface or log carries body text; the canary stays green |
| I-2 | Retrieval uses `listable` with the window bound on `published_at`; reads by id and hydration re-check through the views (Part 03 §3.5). Filters apply before any `LIMIT` |
| I-3 | `es/llm` is the only Anthropic importer; `prompt_rights` is mandatory; no call goes out without a reservation |
| I-4 | No real Voyage client without `voyage_training_opt_out_at`. No teaser body reaches Voyage. Documents that deny AI input are embedded and reranked (Q-35, Q-63) |
| I-5 | No network in tests, except the marked steps of §11.6 |
| I-6 | No third-party text in git |
| I-7 | M0.2 owns migration 0001, which is `docs/design/schema/0001_init.sql`. Later migrations are additive and linted |
| I-8 | No secret in environment variables, images, the repository, CI or logs. The local environment file of H3, H4 and H6 belongs to the operator's evaluation runs, outside the repository |
| I-9 | Query text stays in its allowed stores (§11.5) |
| I-10 | One endpoint registry |
| I-11 | Strict input, problem documents, additive wire shapes |
| I-12 | `es.clock` only |
| I-13 | Claude reserves before calling; Voyage checks, then commits |
| I-14 | No feed polling, publisher fetching, robots reads or email |
| I-15 | Only the audited command writes the blurb switch |
| I-16 | Clients are pinned to their hosts; webhooks go only through the SSRF guard |
<!-- verbatim: end -->

Also binding on every ticket: the brief's constraints K1 to K13 as the decomposition prompt lists
them (Appendix B is the decision register), above all K10 (nothing the build writes names or
links a prior design this project drew on) and K13 (no personal data, local machine paths,
secrets or keys; dates UTC). Reserved strings are Appendix D.

## Operating rules (binding on every ticket)
<!-- Short forms; full text in build-memory layout.md. The project's own rules follow the template's. -->
- **Clock (BM-CLOCK-01).** Every date written is `date -u` at that moment (or the git/GitHub time of the event, source named); never later than the commit that records it.
- **CI (BM-CI-01).** PR checks are read at every ticket boundary and recorded; red, pending or unreadable → `blockedOn`; nothing stacks on red; a local-only result is "locally-green".
- **Status layers (BM-STATUS-01).** Every status names its layer (engineered · fixture-verified · staging-verified · live-executed · public · human-completed); MET only at the requirement's own layer.
- **Gate records (BM-GATE-05…09).** Operator words verbatim with `date -u` + channel; tentative words get a yes/no confirmation; no proxy signatures; agent-drafted text labelled and hash-confirmed; pre-authorizations list item ids, `expires:`, `voided-by:`.
- **Production (BM-PROD-01).** No production mutation outside a ticket whose `Production mutations:` header names it (scripted path, pre-state capture, rollback).
- **Tests (BM-TEST-01).** Tests assert invariants, never the current value of a living record; a failing pin is converted or deleted in its own commit, never relaxed.
- **Harness (BM-HARNESS-01).** Harness + model id in CURRENT STATE `harness:` and every run-ledger header; commits trailered; a switch only at a ticket boundary, on the operator's words, recorded.
- **Records (BM-HIST-01).** Protected records only gain lines, at their ends (`check-build-memory.sh --staged` before the closeout commit); corrections are new dated entries.
- **Reporting (BM-DIGEST-01).** Progress lines name the layer reached; an operator digest at every pause and at the project's cadence; stop and ask rather than proceed on red CI, a date not from the clock, tentative words or a harness change.
- **Landing and deploy (§11.1; Q-77).** No ticket merges to `main` or starts `deploy.yml`. Chain pull requests land oldest first, when green, by the operator or the operator's merge tool; only the operator dispatches `deploy` (§11.6).
- **Money and vendors (decomposition prompt "Money"; §11.2 kinds).** No ticket spends money or calls a vendor except the `ag` rows (M1.11, M1.9, M3.9, M4c.10, M4c.7), and only after their HUMAN rows are ticked, within the budget their `Live stage` line names (evaluation spend under Q-27's stop rule, REQ-D3-26). Every other row is offline with fakes. No GitHub Actions spending increase (Q-59).
- **Network (I-5; §11.4.3; §11.6).** No network in tests except the marked steps of §11.6. No cloud credential in CI before M4c, and none ever in `test` (REQ-E1-20).
- **Ratified inputs.** The spec, `docs/spec_src/`, the research ledger and `docs/design/` change only through the spec amendment protocol (the banner above): the operator's approval, a `## Spec amendments applied` line, an ADR. Migration 0001 is `docs/design/schema/0001_init.sql` byte for byte (I-7).
- **Human rows (§11.8 "Deferral rule").** A ticket that runs before its HUMAN row is ticked opens a kind-P D-row (`owner:`, `trigger:`, `withholds:`), reports "gate pending" and withholds the claim: never a failure, never an invented pass. Only the operator ticks a marker.
- **Gates (§11.9).** Only the operator disposes of a gate, in the operator's own words; thresholds are fixed (Q-94); no gate passes while an OPEN D-row is scoped to its stages.
- **Late clauses (§11.1 "Clauses that close later", O2).** A clause in that table keeps its id's seam and is not a deferral: the closing ticket discharges it and names the earlier id. A clause found later joins the table only by an operator-approved line under `## Spec amendments applied`; until then the early ticket opens a kind-H D-row naming the closing ticket.
- **Stop and ask.** Where a contract's input is missing (an Episteme-r2 source to port, an unnamed location, an unavailable wheel or tokenizer), the worker stops and asks rather than re-deriving or inventing a design.
- **Privacy (K10, K13, I-8).** No personal data, local machine paths, secrets or keys in any file or log; nothing names or links a prior design; repository ids, billing ids and addresses are operator-supplied configuration, never committed.
- **Stage exits.** The last row of each stage writes its exit report (`## Phase gates & ownership notes`); the readouts carry the guard sentence.
- **Size and splits.** A ticket over its `Size budget` or the ceiling (Decomposition decisions, Ceiling and run-time cuts) is split before it starts, only through `decompose-spec mode=extend`, recorded under `## Plan extensions`; never silently. Anchors in contracts are re-confirmed at build time.
- **Public safety (OSS.1, HUMAN-H22; operator decisions 2026-12-07T17:59:51Z).** From OSS.1's landing, every ticket keeps `make lint`'s `public` rule green (`tests/lint/public.py`, also run by CI on docs-only changes); reads the public host, registrable domain, API title and problem-type base from `config/brand.toml` (one reader, `es/config/brand.py`; a later key is added there, never a literal, including the MCP allowed hosts, the OAuth callback, the CORS origin, the webhook `User-Agent`, §7.6's host rule and the Caddyfile, which is rendered from it or carries an allowlist entry with its reason); adds a public-lint allowlist entry only per occurrence and with a reason; and never names the prior project or private inputs, or restores counsel-posture text. Contracts written before OSS.1 that carry the host literal (M4a.3, HUMAN-H15, M4c.10) follow this rule when they run. Append-only build records are excluded from the lint's current-content rules, never from its secret, email and path rules.

## Out of scope
No ticket builds these; CAP.1 verifies none crept in. Quoted verbatim from spec §11.10:

<!-- verbatim: spec §11.10, out of scope — begin -->
**Out of scope for this build:**

| Area | Not built |
|---|---|
| Sources | feed polling, publisher fetching, robots and `tdmrep.json` readers (Q-42); the outlet candidate ledger and report (Q-51); non-English outlets and aggregators (Q-31, Q-32); enabling the Episteme adapter (§11.12; its switch-on is withdrawn, Q-114); a shadow run (Q-60) |
| API | a corpus listing endpoint; monitor writes over MCP; the `sections` filter; OAuth for MCP (Q-36); verbatim display and image URLs (K4); paid tiers |
| Retrieval | BM25 extensions and ANN indexes (graduation, §11.11) |
| Generation | the refusal fallback (Q-52; REQ-C4-26 is a MAY) |
| Accounts | email (Q-23, Q-38); storing GitHub email or tokens |
| Edge | a third-party edge network, IPv6, HTTP/3, bot challenges (Q-44, Q-61); a port-80 redirect (Q-68); automatic blocks, an allow-only mode and an outside probe (Q-81) |
| Operations | zero-downtime deploys and automatic rollback; a real-time copy of user state, safety records apart; web forms for legal notices and domain verification; dedup rung 3 switched on (Q-81, Q-86) |
| Hosting | a staging environment; a second VM; Kubernetes or Cloud Run for the app (the capper is the one function); Terraform; a larger VM or a committed-use discount (Q-26, Q-43, Q-54) |
<!-- verbatim: end -->

## Requirement-ID → ticket index
Authoritative for coverage. 483 ids are defined (`docs/spec_src/requirements.csv`; Appendix A):
451 are owned by exactly one runnable ticket or the skeleton M4c.8, each in a row of its own
stage as §11.2 assigns it; 17 are `spec` and 15 are void (REQ-E1-16 withdrawn, Q-114, 2026-12-30). The last column names the §11.1 clause
that closes at a later seam: it is not a deferral and the id keeps its owner. From Round 1 the
index is literal (`req_index_literal_from: 1`): one id per row, one owner.

Not owned by any ticket, so outside the literal index:

- **spec** (discharged by the spec document itself, not by a ticket; §11 term table; the marker
  files and the validator evidence REQ-E1-11 and REQ-E1-12): `REQ-A1-08` (§4.1), `REQ-C1-28` (§3.13), `REQ-C3-22` (§4.1), `REQ-C3-23` (§4.10), `REQ-C4-30` (§6.14), `REQ-C5-18` (§7.14), `REQ-D1-34` (§9.2), `REQ-D2-14` (§10.1), `REQ-D3-28` (§10.16), `REQ-E1-01` (§11.1), `REQ-E1-11` (§11.8), `REQ-E1-12` (§11.9), `REQ-E1-13` (§11.10), `REQ-F1-26` (§9.14), `REQ-F2-14` (§3.2), `REQ-F3-20` (§10.16), `REQ-F3-21` (§10.16).
- **withdrawn** (void; Appendix A gives each reason): `REQ-A2-06` (SHOULD, §2.4; replaced by or governed by REQ-A2-09); `REQ-A2-08` (SHOULD, §2.4); `REQ-B2-08` (MUST, §2.5; replaced by or governed by REQ-C1-10); `REQ-B2-11` (MUST, §2.5); `REQ-C1-12` (MUST, §3.6; replaced by or governed by REQ-F2-04); `REQ-C3-06` (SHOULD, §4.5); `REQ-C6-34` (MUST, §8.13; replaced by or governed by REQ-F1-25); `REQ-D1-07` (SHOULD, §9.4); `REQ-D1-11` (MUST, §9.3; replaced by or governed by REQ-F1-02, REQ-F1-03); `REQ-D1-12` (MUST, §9.4; replaced by or governed by REQ-F1-06, REQ-F1-09, REQ-F1-11); `REQ-D2-13` (SHOULD, §10.5); `REQ-E1-16` (MUST, §11.12; withdrawn by Q-114, 2026-12-30); `REQ-F1-18` (SHOULD, §9.6; replaced by or governed by REQ-F1-19); `REQ-F1-20` (MUST, §9.9; replaced by or governed by REQ-D1-16, REQ-D1-19); `REQ-F1-21` (SHOULD, §9.9; replaced by or governed by REQ-D1-16, REQ-D1-26).

### Round 1

| requirement id | owner | stage | level | section | clause that closes later (§11.1) |
|---|---|---|---|---|---|
| REQ-A1-01 | M0.5 | M0 | MUST | §4.3 | — |
| REQ-A1-02 | M0.5 | M0 | MUST | §4.5 | — |
| REQ-A1-03 | M0.6 | M0 | MUST | §4.7 | — |
| REQ-A1-04 | M0.7 | M0 | MUST | §4.8 | — |
| REQ-A1-05 | M0.8 | M0 | MUST | §4.11 | — |
| REQ-A1-06 | M0.7 | M0 | MUST | §4.9 | — |
| REQ-A1-07 | M0.4 | M0 | MUST | §4.10 | — |
| REQ-A1-09 | M4b.3 | M4b | SHOULD | §4.1 | — |
| REQ-A1-10 | M0.8 | M0 | SHOULD | §4.13 | — |
| REQ-A2-01 | M0.4 | M0 | MUST | §2.4 | — |
| REQ-A2-02 | M0.4 | M0 | MUST | §2.4 | M0.8 |
| REQ-A2-03 | M0.4 | M0 | MUST | §2.5 | — |
| REQ-A2-04 | M3.3 | M3 | MUST | §2.5 | M3.5 |
| REQ-A2-05 | M0.4 | M0 | MUST | §2.5 | — |
| REQ-A2-07 | M0.4 | M0 | SHOULD | §2.4 | M0.8 |
| REQ-A2-09 | M0.4 | M0 | MUST | §2.5 | — |
| REQ-A2-10 | M0.2 | M0 | SHOULD | §2.4 | M0.8 |
| REQ-A3-01 | M0.7 | M0 | MUST | §4.8 | — |
| REQ-A3-02 | M0.7 | M0 | MUST | §4.9 | — |
| REQ-A3-03 | M1.6a | M1 | MUST | §4.15 | — |
| REQ-A3-04 | M1.4 | M1 | MUST | §4.15 | M1.6 (chain: M1.6 → M1.6b) |
| REQ-A3-05 | M1.6a | M1 | SHOULD | §4.15 | — |
| REQ-A3-06 | M1.5 | M1 | MUST | §4.15 | M1.9 |
| REQ-A3-07 | M1.5 | M1 | MUST | §4.15 | — |
| REQ-A3-08 | M0.7 | M0 | SHOULD | §4.9 | M0.8 |
| REQ-A3-09 | M0.4 | M0 | MUST | §4.10 | — |
| REQ-A3-10 | M3.3 | M3 | MUST | §4.15 | — |
| REQ-A3-11 | M1.3 | M1 | MUST | §4.15 | — |
| REQ-A3-12 | M3.5 | M3 | MUST | §4.15 | — |
| REQ-A3-13 | M3.5 | M3 | MUST | §4.15 | — |
| REQ-A3-14 | M3.3 | M3 | MUST | §4.15 | — |
| REQ-A3-15 | M3.1 | M3 | MUST | §4.15 | — |
| REQ-A3-16 | M3.2 | M3 | MUST | §4.15 | M3.5, M3.6, M3.7, M4a.1 |
| REQ-A3-17 | M0.3 | M0 | MUST | §4.2 | M0.8 |
| REQ-A3-18 | M4a.2 | M4a | MUST | §4.15 | — |
| REQ-A3-19 | M4a.4 | M4a | MUST | §4.15 | — |
| REQ-A3-20 | M1.1a | M1 | MUST | §4.15 | — |
| REQ-A3-21 | M1.1b | M1 | SHOULD | §4.15 | — |
| REQ-A3-22 | M4a.5 | M4a | MUST | §4.15 | — |
| REQ-A3-23 | M4b.2 | M4b | MUST | §4.15 | — |
| REQ-A3-24 | M1.5 | M1 | SHOULD | §4.15 | M1.6 (chain: M1.6 → M1.6b) |
| REQ-A3-25 | M0.6 | M0 | MUST | §4.7 | — |
| REQ-A3-26 | M1.8b | M1 | SHOULD | §4.15 | — |
| REQ-A3-27 | M4c.5b | M4c | MUST | §4.15 | — |
| REQ-A3-28 | M0.6 | M0 | SHOULD | §4.6 | — |
| REQ-A3-29 | M0.8 | M0 | MUST | §4.2 | — |
| REQ-A3-30 | M2.1 | M2 | SHOULD | §4.15 | — |
| REQ-B1-01 | M1.1a | M1 | MUST | §1.2 | — |
| REQ-B1-02 | M1.2a | M1 | MUST | §1.3 | — |
| REQ-B1-03 | M1.2a | M1 | MUST | §1.3 | M2.1, M2.2, M3.2, M3.5, M3.7, M4a.1, M4a.5 (chain: M2.2 → M2.1) |
| REQ-B1-04 | M1.1a | M1 | MUST | §1.4 | — |
| REQ-B1-05 | M1.1a | M1 | MUST | §1.7 | — |
| REQ-B1-06 | M1.1a | M1 | MUST | §1.4 | — |
| REQ-B1-07 | M1.1b | M1 | MUST | §1.4 | — |
| REQ-B1-08 | M1.6b | M1 | MUST | §1.6 | — |
| REQ-B1-09 | M1.1a | M1 | MUST | §1.6 | — |
| REQ-B1-10 | M1.1b | M1 | MUST | §1.5 | — |
| REQ-B1-11 | M1.1a | M1 | MUST | §1.5 | — |
| REQ-B1-12 | M1.1a | M1 | MUST | §1.5 | — |
| REQ-B1-13 | M1.1a | M1 | MUST | §1.4 | — |
| REQ-B1-14 | M1.1b | M1 | MUST | §1.4 | — |
| REQ-B1-15 | M1.3 | M1 | MUST | §1.9 | — |
| REQ-B1-16 | M1.3 | M1 | MUST | §1.9 | — |
| REQ-B1-17 | M3.5 | M3 | MUST | §1.9 | M3.7 |
| REQ-B1-18 | M3.5 | M3 | MUST | §1.9 | M3.7 |
| REQ-B1-19 | M2.1 | M2 | MUST | §1.10 | M3.5, M4a.2, M4a.4 |
| REQ-B1-20 | M1.6b | M1 | MUST | §1.10 | — |
| REQ-B1-21 | M1.6b | M1 | SHOULD | §1.10 | — |
| REQ-B1-22 | M1.5 | M1 | MUST | §1.10 | M1.6, M3.5 (chain: M1.6 → M1.6b) |
| REQ-B1-23 | M2.1 | M2 | MUST | §1.10 | — |
| REQ-B1-24 | M2.1 | M2 | MUST | §1.10 | — |
| REQ-B1-25 | M3.7 | M3 | MUST | §1.11 | — |
| REQ-B1-26 | M3.5 | M3 | MUST | §1.11 | — |
| REQ-B1-27 | M3.6 | M3 | MUST | §1.11 | — |
| REQ-B1-28 | M3.4 | M3 | MUST | §1.11 | M3.5, M3.7 |
| REQ-B1-29 | M1.6b | M1 | MUST | §1.10 | — |
| REQ-B1-30 | M4a.1 | M4a | MUST | §1.12 | — |
| REQ-B1-31 | M4a.2 | M4a | MUST | §1.12 | — |
| REQ-B1-32 | M4a.4 | M4a | MUST | §1.12 | — |
| REQ-B1-33 | M3.2 | M3 | MUST | §1.13 | M3.5, M3.7, M4a.1 |
| REQ-B1-34 | M3.1 | M3 | MUST | §1.13 | M3.5, M3.7 |
| REQ-B1-35 | M3.2 | M3 | MUST | §1.13 | — |
| REQ-B1-36 | M3.2 | M3 | MUST | §1.8 | M3.5, M3.6, M3.7, M4a.1 |
| REQ-B1-37 | M3.1 | M3 | MUST | §1.13 | M3.5, M3.7 |
| REQ-B1-38 | M4a.5 | M4a | MUST | §1.14 | — |
| REQ-B1-39 | M4a.6 | M4a | MUST | §1.14 | — |
| REQ-B1-40 | M4a.5 | M4a | SHOULD | §1.14 | — |
| REQ-B1-41 | M4a.6 | M4a | SHOULD | §1.14 | — |
| REQ-B1-42 | M4a.5 | M4a | MUST | §1.14 | — |
| REQ-B1-43 | M1.1b | M1 | MUST | §1.2 | — |
| REQ-B1-44 | M1.2a | M1 | MUST | §1.3 | M2.1, M2.2, M3.2, M3.5, M3.7, M4a.1, M4a.5 (chain: M2.2 → M2.1) |
| REQ-B1-45 | M4c.3a | M4c | MUST | §1.13 | — |
| REQ-B2-01 | M1.3 | M1 | MUST | §2.1 | — |
| REQ-B2-02 | M1.3 | M1 | MUST | §2.1 | M2.1, M2.2, M3.5, M3.7, M4a.2, M4a.4, M4a.6 (chain: M2.2 → M2.1) |
| REQ-B2-03 | M1.3 | M1 | MUST | §2.1 | — |
| REQ-B2-04 | M3.5 | M3 | MUST | §2.2 | M3.7 |
| REQ-B2-05 | M3.7 | M3 | MUST | §2.3 | — |
| REQ-B2-06 | M1.3 | M1 | MUST | §2.3 | — |
| REQ-B2-07 | M0.4 | M0 | MUST | §2.5 | M0.8, M2.1 |
| REQ-B2-09 | M0.4 | M0 | MUST | §2.5 | — |
| REQ-B2-10 | M3.3 | M3 | MUST | §2.5 | — |
| REQ-B2-12 | M0.4 | M0 | MUST | §2.5 | M1.7 (chain: M1.7 → M1.7b) |
| REQ-B2-13 | M0.4 | M0 | MUST | §2.5 | M1.3, M3.7 |
| REQ-B2-14 | M0.4 | M0 | MUST | §2.5 | — |
| REQ-B2-15 | M0.4 | M0 | MUST | §2.6 | M0.8 |
| REQ-B2-16 | M0.4 | M0 | MUST | §2.7 | M0.8 |
| REQ-B2-17 | M0.4 | M0 | SHOULD | §2.7 | M0.8 |
| REQ-B2-18 | M1.7b | M1 | MUST | §2.8 | — |
| REQ-B2-19 | M1.7b | M1 | MUST | §2.8 | M2.1, M2.2, M3.5, M3.7, M4a.2, M4a.4, M4a.5 (chain: M2.2 → M2.1) |
| REQ-B2-20 | M1.7b | M1 | MUST | §2.8 | M3.2 |
| REQ-B2-21 | M4b.4 | M4b | MUST | §2.9 | — |
| REQ-B2-22 | M4b.4 | M4b | MUST | §2.9 | — |
| REQ-B2-23 | M4c.6 | M4c | MUST | §2.9 | — |
| REQ-B2-24 | M4b.4 | M4b | MUST | §2.14 | — |
| REQ-B2-25 | M4b.4 | M4b | MUST | §2.14 | — |
| REQ-B2-26 | M1.5 | M1 | MUST | §2.10 | M1.9 |
| REQ-B2-27 | M3.3 | M3 | MUST | §2.10 | M4a.3, M4b.1, M4c.4, M4c.5 (chain: M4c.4 → M4c.4a, M4c.5 → M4c.5a) |
| REQ-B2-28 | M4b.1 | M4b | MUST | §2.11 | — |
| REQ-B2-29 | M4b.2 | M4b | MUST | §2.11 | M4c.1, M4c.3 (chain: M4c.3 → M4c.3a) |
| REQ-B2-30 | M1.7a | M1 | MUST | §2.12 | — |
| REQ-B2-31 | M1.7a | M1 | MUST | §2.12 | M3.2, M4a.1, M4c.3 (chain: M4c.3 → M4c.3a) |
| REQ-B2-32 | M4c.5b | M4c | MUST | §2.12 | — |
| REQ-B2-33 | M3.5 | M3 | MUST | §2.13 | M3.7, M4a.6, M4b.3, M4b.4 |
| REQ-B2-34 | M3.5 | M3 | MUST | §2.13 | — |
| REQ-B2-35 | M3.7 | M3 | SHOULD | §2.13 | M3.9 |
| REQ-B2-36 | M4b.4 | M4b | MUST | §2.9 | — |
| REQ-B2-37 | M1.3 | M1 | MUST | §2.1 | — |
| REQ-B2-38 | M3.3 | M3 | MUST | §2.10 | — |
| REQ-B2-39 | M4b.4 | M4b | SHOULD | §2.9 | — |
| REQ-B2-40 | M4b.4 | M4b | MAY | §2.9 | — |
| REQ-B2-41 | M0.8 | M0 | MUST | §2.5 | — |
| REQ-B2-42 | M1.3 | M1 | MUST | §2.1 | — |
| REQ-B2-43 | M4b.3 | M4b | SHOULD | §2.14 | — |
| REQ-B2-44 | M4b.1 | M4b | MUST | §2.11 | — |
| REQ-C1-01 | M0.1 | M0 | MUST | §3.1 | — |
| REQ-C1-02 | M0.1 | M0 | MUST | §3.1 | — |
| REQ-C1-03 | M0.2 | M0 | MUST | §3.2 | — |
| REQ-C1-04 | M0.2 | M0 | MUST | §3.3 | M0.8 |
| REQ-C1-05 | M0.8 | M0 | MUST | §3.3 | — |
| REQ-C1-06 | M1.6a | M1 | MUST | §3.4 | — |
| REQ-C1-07 | M1.6a | M1 | MUST | §3.4 | — |
| REQ-C1-08 | M1.7a | M1 | MUST | §3.5 | M3.5 |
| REQ-C1-09 | M0.4 | M0 | MUST | §3.5 | M0.8 |
| REQ-C1-10 | M0.4 | M0 | MUST | §3.5 | — |
| REQ-C1-11 | M0.3 | M0 | MUST | §3.8 | — |
| REQ-C1-13 | M1.7a | M1 | MUST | §3.5 | — |
| REQ-C1-14 | M1.7b | M1 | MUST | §3.6 | — |
| REQ-C1-15 | M3.3 | M3 | MUST | §3.9 | — |
| REQ-C1-16 | M3.1 | M3 | MUST | §3.9 | M3.5, M3.7 |
| REQ-C1-17 | M4c.5a | M4c | MUST | §3.11 | — |
| REQ-C1-18 | M4c.5b | M4c | MUST | §3.11 | — |
| REQ-C1-19 | M4c.10 | M4c | MUST | §3.11 | — |
| REQ-C1-20 | M0.8 | M0 | MUST | §3.12 | — |
| REQ-C1-21 | M0.8 | M0 | MUST | §3.12 | — |
| REQ-C1-22 | M1.2a | M1 | MUST | §3.2 | — |
| REQ-C1-23 | M1.6b | M1 | MUST | §3.4 | — |
| REQ-C1-24 | M3.7 | M3 | MUST | §3.9 | — |
| REQ-C1-25 | M4a.2 | M4a | MUST | §3.9 | — |
| REQ-C1-26 | M0.2 | M0 | SHOULD | §3.7 | M0.7, M1.7 (chain: M1.7 → M1.7a) |
| REQ-C1-27 | M0.2 | M0 | MUST | §3.7 | M3.2, M4a.1 |
| REQ-C1-29 | M4c.3b | M4c | MUST | §3.13 | — |
| REQ-C1-30 | M4c.4a | M4c | MUST | §3.1 | — |
| REQ-C2-01 | M0.1 | M0 | MUST | §5.1 | — |
| REQ-C2-02 | M1.4 | M1 | MUST | §5.1 | — |
| REQ-C2-03 | M1.4 | M1 | MUST | §5.2 | — |
| REQ-C2-04 | M1.4 | M1 | MUST | §5.2 | — |
| REQ-C2-05 | M1.4 | M1 | MUST | §5.2 | — |
| REQ-C2-06 | M1.4 | M1 | MUST | §5.2 | — |
| REQ-C2-07 | M0.8 | M0 | MUST | §5.3 | — |
| REQ-C2-08 | M1.5 | M1 | MUST | §5.3 | — |
| REQ-C2-09 | M1.9 | M1 | MUST | §5.3 | M4c.7 |
| REQ-C2-10 | M1.6b | M1 | MUST | §5.4 | — |
| REQ-C2-11 | M1.4 | M1 | MUST | §5.1 | M1.6 (chain: M1.6 → M1.6b) |
| REQ-C2-12 | M1.6a | M1 | MUST | §5.5 | — |
| REQ-C2-13 | M1.6a | M1 | MUST | §5.6 | — |
| REQ-C2-14 | M1.6a | M1 | SHOULD | §5.6 | M1.9 |
| REQ-C2-15 | M1.6a | M1 | MUST | §5.6 | — |
| REQ-C2-16 | M1.5 | M1 | MUST | §5.11 | M1.6 (chain: M1.6 → M1.6a) |
| REQ-C2-17 | M1.6b | M1 | MUST | §5.7 | — |
| REQ-C2-18 | M2.1 | M2 | MUST | §5.8 | — |
| REQ-C2-19 | M1.5 | M1 | MUST | §5.2 | — |
| REQ-C2-20 | M1.6b | M1 | MUST | §5.7 | — |
| REQ-C2-21 | M1.1b | M1 | MUST | §5.10 | — |
| REQ-C2-22 | M3.5 | M3 | MUST | §5.9 | — |
| REQ-C2-23 | M4c.7 | M4c | SHOULD | §5.12 | — |
| REQ-C2-24 | M1.5 | M1 | SHOULD | §5.3 | — |
| REQ-C2-25 | M1.6a | M1 | MUST | §5.7 | — |
| REQ-C2-26 | M4c.9 | M4c | SHOULD | §5.12 | — |
| REQ-C2-27 | M0.8 | M0 | MUST | §5.3 | — |
| REQ-C2-28 | M3.9 | M3 | SHOULD | §5.6 | — |
| REQ-C2-29 | M1.11 | M1 | MUST | §5.12 | — |
| REQ-C3-01 | M0.8 | M0 | MUST | §4.2 | — |
| REQ-C3-02 | M0.5 | M0 | MUST | §4.3 | — |
| REQ-C3-03 | M0.5 | M0 | MUST | §4.4 | — |
| REQ-C3-04 | M0.5 | M0 | MUST | §4.5 | — |
| REQ-C3-05 | M0.5 | M0 | MUST | §4.5 | — |
| REQ-C3-07 | M0.6 | M0 | MUST | §4.6 | — |
| REQ-C3-08 | M0.6 | M0 | MUST | §4.6 | — |
| REQ-C3-09 | M0.6 | M0 | MUST | §4.6 | — |
| REQ-C3-10 | M0.6 | M0 | MUST | §4.7 | — |
| REQ-C3-11 | M0.7 | M0 | MUST | §4.8 | M2.1 |
| REQ-C3-12 | M0.7 | M0 | MUST | §4.9 | — |
| REQ-C3-13 | M0.4 | M0 | MUST | §4.10 | M0.5 |
| REQ-C3-14 | M0.8 | M0 | MUST | §4.10 | — |
| REQ-C3-15 | M1.5 | M1 | MUST | §4.12 | — |
| REQ-C3-16 | M0.8 | M0 | MUST | §4.13 | — |
| REQ-C3-17 | M0.8 | M0 | MUST | §4.13 | — |
| REQ-C3-18 | M4c.9 | M4c | MUST | §4.14 | — |
| REQ-C3-19 | M4c.7 | M4c | MUST | §4.14 | — |
| REQ-C3-20 | M1.6b | M1 | SHOULD | §4.3 | M4c.3 (chain: M4c.3 → M4c.3b) |
| REQ-C3-21 | M0.4 | M0 | SHOULD | §4.5 | — |
| REQ-C3-24 | M1.7b | M1 | SHOULD | §4.11 | — |
| REQ-C4-01 | M3.3 | M3 | MUST | §6.1 | — |
| REQ-C4-02 | M3.3 | M3 | MUST | §6.1 | — |
| REQ-C4-03 | M3.5 | M3 | MUST | §6.2 | — |
| REQ-C4-04 | M3.3 | M3 | MUST | §6.2 | — |
| REQ-C4-05 | M3.5 | M3 | MUST | §6.3 | M3.9 |
| REQ-C4-06 | M3.3 | M3 | MUST | §6.1 | — |
| REQ-C4-07 | M3.5 | M3 | MUST | §6.4 | — |
| REQ-C4-08 | M3.5 | M3 | MUST | §6.5 | — |
| REQ-C4-09 | M3.6 | M3 | MUST | §6.5 | — |
| REQ-C4-10 | M3.5 | M3 | MUST | §6.6 | M3.7 |
| REQ-C4-11 | M3.5 | M3 | MUST | §6.6 | M3.6 |
| REQ-C4-12 | M3.6 | M3 | MUST | §6.7 | M3.7 |
| REQ-C4-13 | M3.6 | M3 | MUST | §6.7 | M3.7 |
| REQ-C4-14 | M3.7 | M3 | MUST | §6.8 | — |
| REQ-C4-15 | M3.7 | M3 | MUST | §6.8 | — |
| REQ-C4-16 | M3.3 | M3 | MUST | §6.9 | — |
| REQ-C4-17 | M3.3 | M3 | MUST | §6.9 | — |
| REQ-C4-18 | M3.3 | M3 | MUST | §6.1 | — |
| REQ-C4-19 | M3.4 | M3 | MUST | §6.10 | M3.5, M3.6 |
| REQ-C4-20 | M3.4 | M3 | MUST | §6.10 | M3.5, M3.7 |
| REQ-C4-21 | M3.4 | M3 | MUST | §6.10 | — |
| REQ-C4-22 | M4c.6 | M4c | MUST | §6.10 | — |
| REQ-C4-23 | M3.5 | M3 | MUST | §6.11 | M3.9 |
| REQ-C4-24 | M3.5 | M3 | MUST | §6.11 | M3.7 |
| REQ-C4-25 | M4c.3b | M4c | SHOULD | §6.13 | — |
| REQ-C4-26 | M3.3 | M3 | MAY | §6.6 | — |
| REQ-C4-27 | M3.9 | M3 | MUST | §6.13 | — |
| REQ-C4-28 | M3.6 | M3 | MUST | §6.13 | — |
| REQ-C4-29 | M4c.6 | M4c | SHOULD | §6.13 | M4c.8 |
| REQ-C4-31 | M3.5 | M3 | MUST | §6.2 | M3.7 |
| REQ-C4-32 | M3.5 | M3 | MUST | §6.12 | M3.7, M4a.6, M4b.3, M4b.4 |
| REQ-C5-01 | M4a.2 | M4a | MUST | §7.1 | — |
| REQ-C5-02 | M4a.2 | M4a | MUST | §7.2 | — |
| REQ-C5-03 | M4a.2 | M4a | MUST | §7.2 | — |
| REQ-C5-04 | M4a.1 | M4a | MUST | §7.3 | M4a.2 |
| REQ-C5-05 | M4a.1 | M4a | MUST | §7.3 | — |
| REQ-C5-06 | M4a.2 | M4a | MUST | §7.1 | M4c.7 |
| REQ-C5-07 | M4a.1 | M4a | MUST | §7.1 | M4a.2 |
| REQ-C5-08 | M4a.1 | M4a | MUST | §7.4 | M4a.2 |
| REQ-C5-09 | M4a.4 | M4a | MUST | §7.5 | — |
| REQ-C5-10 | M4a.4 | M4a | MUST | §7.5 | — |
| REQ-C5-11 | M4a.4 | M4a | MUST | §7.5 | — |
| REQ-C5-12 | M4a.4 | M4a | MUST | §7.4 | — |
| REQ-C5-13 | M4a.3 | M4a | MUST | §7.6 | — |
| REQ-C5-14 | M4a.3 | M4a | MUST | §7.6 | — |
| REQ-C5-15 | M4a.2 | M4a | MUST | §7.7 | — |
| REQ-C5-16 | M4a.1 | M4a | MUST | §7.3 | — |
| REQ-C5-17 | M4a.2 | M4a | SHOULD | §7.8 | M4c.3 (chain: M4c.3 → M4c.3b) |
| REQ-C5-19 | M4a.5 | M4a | MUST | §7.9 | — |
| REQ-C5-20 | M4a.5 | M4a | MUST | §7.9 | — |
| REQ-C5-21 | M4a.5 | M4a | SHOULD | §7.9 | — |
| REQ-C5-22 | M4a.5 | M4a | MUST | §7.9 | — |
| REQ-C5-23 | M4a.5 | M4a | MUST | §7.10 | — |
| REQ-C5-24 | M4a.5 | M4a | MUST | §7.10 | — |
| REQ-C5-25 | M4a.6 | M4a | MUST | §7.11 | — |
| REQ-C5-26 | M4a.6 | M4a | MUST | §7.11 | — |
| REQ-C5-27 | M4a.5 | M4a | MUST | §7.10 | — |
| REQ-C5-28 | M4a.6 | M4a | MUST | §7.12 | — |
| REQ-C5-29 | M4a.5 | M4a | MUST | §7.13 | — |
| REQ-C5-30 | M4c.7 | M4c | SHOULD | §7.13 | — |
| REQ-C5-31 | M4a.6 | M4a | SHOULD | §7.10 | — |
| REQ-C6-01 | M4b.1 | M4b | MUST | §8.1 | — |
| REQ-C6-02 | M4b.1 | M4b | MUST | §8.1 | — |
| REQ-C6-03 | M4b.1 | M4b | MUST | §8.1 | — |
| REQ-C6-04 | M4b.1 | M4b | MUST | §8.1 | — |
| REQ-C6-05 | M4b.1 | M4b | MUST | §8.1 | — |
| REQ-C6-06 | M4b.2 | M4b | MUST | §8.2 | — |
| REQ-C6-07 | M4b.2 | M4b | MUST | §8.2 | — |
| REQ-C6-08 | M4b.2 | M4b | MUST | §8.2 | — |
| REQ-C6-09 | M1.2a | M1 | MUST | §8.3 | — |
| REQ-C6-10 | M1.2a | M1 | MUST | §8.3 | — |
| REQ-C6-11 | M4b.2 | M4b | MUST | §8.3 | — |
| REQ-C6-12 | M1.2a | M1 | MUST | §8.3 | — |
| REQ-C6-13 | M4b.4 | M4b | SHOULD | §8.4 | — |
| REQ-C6-14 | M4b.4 | M4b | MUST | §8.4 | — |
| REQ-C6-15 | M1.2b | M1 | MUST | §8.4 | M4c.3, M4c.4 (chain: M4c.3 → M4c.3a, M4c.4 → M4c.4a) |
| REQ-C6-16 | M1.2a | M1 | MUST | §8.5 | M4c.4 (chain: M4c.4 → M4c.4a) |
| REQ-C6-17 | M1.2b | M1 | MUST | §8.5 | — |
| REQ-C6-18 | M1.2b | M1 | MUST | §8.5 | — |
| REQ-C6-19 | M3.1 | M3 | MUST | §8.6 | M3.7 |
| REQ-C6-20 | M3.1 | M3 | MUST | §8.6 | — |
| REQ-C6-21 | M3.1 | M3 | MUST | §8.6 | — |
| REQ-C6-22 | M1.1a | M1 | MUST | §8.6 | M3.1, M4a.5 |
| REQ-C6-23 | M3.2 | M3 | MUST | §8.7 | — |
| REQ-C6-24 | M4b.2 | M4b | MUST | §8.11 | — |
| REQ-C6-25 | M4b.3 | M4b | MUST | §8.9 | — |
| REQ-C6-26 | M4b.3 | M4b | MUST | §8.9 | — |
| REQ-C6-27 | M4b.4 | M4b | MUST | §8.10 | — |
| REQ-C6-28 | M4b.4 | M4b | MUST | §8.10 | — |
| REQ-C6-29 | M4b.3 | M4b | MUST | §8.8 | — |
| REQ-C6-30 | M4b.3 | M4b | SHOULD | §8.8 | — |
| REQ-C6-31 | M4b.4 | M4b | MUST | §8.12 | — |
| REQ-C6-32 | M4c.3b | M4c | MUST | §8.12 | — |
| REQ-C6-33 | M4b.2 | M4b | MUST | §8.13 | — |
| REQ-D1-01 | M4c.1 | M4c | MUST | §9.1 | M4c.2, M4c.3 (chain: M4c.3 → M4c.3b) |
| REQ-D1-02 | M4c.1 | M4c | MUST | §9.2 | — |
| REQ-D1-03 | M4c.2 | M4c | MUST | §9.2 | M4c.10 |
| REQ-D1-04 | M3.3 | M3 | MUST | §9.2 | M3.5, M3.7 |
| REQ-D1-05 | M4c.1 | M4c | MUST | §9.1 | M4c.10 |
| REQ-D1-06 | M4c.1 | M4c | MUST | §9.4 | M4c.10 |
| REQ-D1-08 | M4c.10 | M4c | MUST | §9.4 | — |
| REQ-D1-09 | M3.3 | M3 | MUST | §9.7 | M4a.3, M4b.1, M4c.4, M4c.5 (chain: M4c.4 → M4c.4a, M4c.5 → M4c.5a) |
| REQ-D1-10 | M4c.10 | M4c | MUST | §9.3 | — |
| REQ-D1-13 | M3.6 | M3 | MUST | §9.5 | M4a.6 |
| REQ-D1-14 | M4c.4a | M4c | MUST | §9.5 | — |
| REQ-D1-15 | M4c.3a | M4c | MUST | §9.8 | — |
| REQ-D1-16 | M4c.4b | M4c | MUST | §9.9 | M4c.10 |
| REQ-D1-17 | M4c.1 | M4c | MUST | §9.9 | M4c.10 |
| REQ-D1-18 | M4c.1 | M4c | MUST | §9.9 | M4c.4 (chain: M4c.4 → M4c.4b) |
| REQ-D1-19 | M4c.4b | M4c | MUST | §9.9 | — |
| REQ-D1-20 | M0.2 | M0 | MUST | §9.9 | — |
| REQ-D1-21 | M4c.1 | M4c | MUST | §9.10 | M4c.10 |
| REQ-D1-22 | M4c.5b | M4c | MUST | §9.10 | — |
| REQ-D1-23 | M4c.5b | M4c | MUST | §9.10 | M4c.10 |
| REQ-D1-24 | M4c.3a | M4c | MUST | §9.11 | — |
| REQ-D1-25 | M4c.1 | M4c | MUST | §9.11 | — |
| REQ-D1-26 | M4c.3a | M4c | MUST | §9.11 | — |
| REQ-D1-27 | M4c.3b | M4c | MUST | §9.11 | — |
| REQ-D1-28 | M4c.3a | M4c | MUST | §9.12 | M4c.10 |
| REQ-D1-29 | M4c.3a | M4c | SHOULD | §9.12 | — |
| REQ-D1-30 | M4c.6 | M4c | MUST | §9.12 | — |
| REQ-D1-31 | M4c.6 | M4c | MUST | §9.13 | — |
| REQ-D1-32 | M4c.6 | M4c | MUST | §9.13 | — |
| REQ-D1-33 | M4c.6 | M4c | SHOULD | §9.2 | M4c.7 |
| REQ-D2-01 | M0.1 | M0 | MUST | §10.1 | — |
| REQ-D2-02 | M3.4 | M3 | MUST | §10.5 | — |
| REQ-D2-03 | M1.5 | M1 | MUST | §10.4 | M1.6 (chain: M1.6 → M1.6a) |
| REQ-D2-04 | M3.1 | M3 | SHOULD | §10.4 | — |
| REQ-D2-05 | M3.1 | M3 | MUST | §10.5 | — |
| REQ-D2-06 | M4c.1 | M4c | MUST | §10.5 | M4c.2, M4c.6 |
| REQ-D2-07 | M4c.8 | M4c | MUST | §10.1 | — |
| REQ-D2-08 | M4c.3b | M4c | MUST | §10.2 | — |
| REQ-D2-09 | M4c.6 | M4c | MUST | §10.2 | — |
| REQ-D2-10 | M1.6b | M1 | MUST | §10.5 | — |
| REQ-D2-11 | M4c.6 | M4c | SHOULD | §10.5 | M4c.8 |
| REQ-D2-12 | M4c.6 | M4c | MUST | §10.4 | — |
| REQ-D3-01 | M1.9 | M1 | MUST | §10.6 | — |
| REQ-D3-02 | M0.9 | M0 | MUST | §10.6 | M4c.1 |
| REQ-D3-03 | M1.8b | M1 | MUST | §10.7 | M1.9, M3.9 |
| REQ-D3-04 | M0.9 | M0 | MUST | §10.6 | — |
| REQ-D3-05 | M0.9 | M0 | MUST | §10.7 | — |
| REQ-D3-06 | M1.8b | M1 | MUST | §10.8 | — |
| REQ-D3-07 | M1.8a | M1 | MUST | §10.8 | — |
| REQ-D3-08 | M0.9 | M0 | MUST | §10.15 | — |
| REQ-D3-09 | M1.8a | M1 | MUST | §10.8 | — |
| REQ-D3-10 | M1.9 | M1 | MUST | §10.8 | — |
| REQ-D3-11 | M3.9 | M3 | MUST | §10.10 | — |
| REQ-D3-12 | M1.8a | M1 | MUST | §10.8 | — |
| REQ-D3-13 | M3.9 | M3 | MUST | §10.9 | — |
| REQ-D3-14 | M1.9 | M1 | MUST | §10.9 | M4c.7 |
| REQ-D3-15 | M1.9 | M1 | SHOULD | §10.9 | M2.1 |
| REQ-D3-16 | M3.9 | M3 | MUST | §10.10 | — |
| REQ-D3-17 | M4c.7 | M4c | MUST | §10.10 | — |
| REQ-D3-18 | M3.8 | M3 | MUST | §10.10 | — |
| REQ-D3-19 | M3.8 | M3 | SHOULD | §10.10 | — |
| REQ-D3-20 | M0.9 | M0 | MUST | §10.11 | — |
| REQ-D3-21 | M1.10 | M1 | MUST | §10.12 | — |
| REQ-D3-22 | M1.10 | M1 | MUST | §10.12 | — |
| REQ-D3-23 | M3.8 | M3 | MUST | §10.12 | — |
| REQ-D3-24 | M1.10 | M1 | SHOULD | §10.12 | — |
| REQ-D3-25 | M4c.7 | M4c | MUST | §10.13 | — |
| REQ-D3-26 | M0.9 | M0 | MUST | §10.14 | — |
| REQ-D3-27 | M4c.8 | M4c | MAY | §10.7 | — |
| REQ-D3-29 | M4c.9 | M4c | SHOULD | §10.14 | — |
| REQ-D3-30 | M3.8 | M3 | MUST | §10.14 | — |
| REQ-E1-02 | M0.1 | M0 | MUST | §11.3 | — |
| REQ-E1-03 | M0.1 | M0 | MUST | §11.4 | — |
| REQ-E1-04 | M0.2 | M0 | MUST | §11.4 | — |
| REQ-E1-05 | M0.5 | M0 | MUST | §11.4 | — |
| REQ-E1-06 | M0.8 | M0 | MUST | §11.4 | — |
| REQ-E1-07 | M1.1b | M1 | MUST | §11.5 | — |
| REQ-E1-08 | M1.3 | M1 | MUST | §11.5 | — |
| REQ-E1-09 | M0.1 | M0 | MUST | §11.6 | — |
| REQ-E1-10 | M0.1 | M0 | SHOULD | §11.6 | — |
| REQ-E1-14 | M4c.3b | M4c | MUST | §11.11 | M4c.7 |
| REQ-E1-15 | M0.8 | M0 | MUST | §11.12 | — |
| REQ-E1-17 | M1.3 | M1 | MUST | §11.5 | — |
| REQ-E1-18 | M0.2 | M0 | MUST | §11.7 | — |
| REQ-E1-19 | M4c.6 | M4c | MUST | §11.13 | — |
| REQ-E1-20 | M1.8a | M1 | SHOULD | §11.4 | — |
| REQ-E1-21 | M0.1 | M0 | MUST | §11.3 | — |
| REQ-E1-22 | M4c.8 | M4c | MUST | §11.11 | — |
| REQ-F1-01 | M4c.10 | M4c | MUST | §9.3 | — |
| REQ-F1-02 | M4c.4a | M4c | MUST | §9.5 | — |
| REQ-F1-03 | M4c.4a | M4c | MUST | §9.3 | M4c.10 |
| REQ-F1-04 | M4c.4a | M4c | MUST | §9.3 | M4c.10 |
| REQ-F1-05 | M4c.4a | M4c | MUST | §9.4 | M4c.10 |
| REQ-F1-06 | M4c.4a | M4c | MUST | §9.4 | M4c.10 |
| REQ-F1-07 | M4c.4a | M4c | MUST | §9.4 | — |
| REQ-F1-08 | M1.2a | M1 | MUST | §9.6 | M4c.3 (chain: M4c.3 → M4c.3b) |
| REQ-F1-09 | M1.2b | M1 | MUST | §9.6 | — |
| REQ-F1-10 | M1.2b | M1 | SHOULD | §9.6 | — |
| REQ-F1-11 | M4c.10 | M4c | MUST | §9.4 | — |
| REQ-F1-12 | M1.2b | M1 | MUST | §9.6 | — |
| REQ-F1-13 | M3.6 | M3 | MUST | §9.5 | — |
| REQ-F1-14 | M4c.4a | M4c | MUST | §9.5 | — |
| REQ-F1-15 | M4c.4a | M4c | MUST | §9.5 | — |
| REQ-F1-16 | M4c.4a | M4c | SHOULD | §9.5 | — |
| REQ-F1-17 | M4c.4a | M4c | MUST | §9.7 | M4c.10 |
| REQ-F1-19 | M4c.4a | M4c | MUST | §9.6 | — |
| REQ-F1-22 | M4c.4a | M4c | MUST | §9.11 | — |
| REQ-F1-23 | M4c.6 | M4c | MUST | §9.13 | — |
| REQ-F1-24 | M4c.6 | M4c | MUST | §9.14 | — |
| REQ-F1-25 | M4c.7 | M4c | MUST | §9.6 | — |
| REQ-F2-01 | M0.2 | M0 | MUST | §3.2 | — |
| REQ-F2-02 | M0.2 | M0 | MUST | §3.2 | — |
| REQ-F2-03 | M1.4 | M1 | MUST | §3.5 | — |
| REQ-F2-04 | M1.7a | M1 | MUST | §3.6 | — |
| REQ-F2-05 | M1.7a | M1 | MUST | §3.6 | — |
| REQ-F2-06 | M1.7a | M1 | MUST | §3.2 | — |
| REQ-F2-07 | M1.7b | M1 | MUST | §3.6 | — |
| REQ-F2-08 | M1.7b | M1 | MUST | §3.6 | — |
| REQ-F2-09 | M3.2 | M3 | MUST | §3.9 | — |
| REQ-F2-10 | M1.7a | M1 | MUST | §3.6 | — |
| REQ-F2-11 | M1.2a | M1 | MUST | §3.9 | — |
| REQ-F2-12 | M4c.5b | M4c | MUST | §3.11 | — |
| REQ-F2-13 | M1.4 | M1 | MUST | §3.10 | M4a.2 |
| REQ-F2-15 | M0.2 | M0 | SHOULD | §3.2 | M1.2 (chain: M1.2 → M1.2a) |
| REQ-F2-16 | M1.7a | M1 | MUST | §3.5 | — |
| REQ-F2-17 | M1.7a | M1 | MUST | §3.5 | — |
| REQ-F3-01 | M3.4 | M3 | MUST | §10.5 | — |
| REQ-F3-02 | M3.1 | M3 | MUST | §10.5 | M3.2 |
| REQ-F3-03 | M1.7a | M1 | MUST | §10.2 | M2.1, M2.2, M3.5, M3.7, M4a.2 (chain: M2.2 → M2.1) |
| REQ-F3-04 | M4c.6 | M4c | SHOULD | §10.2 | — |
| REQ-F3-05 | M3.4 | M3 | MUST | §10.4 | — |
| REQ-F3-06 | M4c.2 | M4c | MUST | §10.5 | — |
| REQ-F3-07 | M4c.1 | M4c | MUST | §10.5 | M4c.6 |
| REQ-F3-08 | M0.9 | M0 | MUST | §10.6 | — |
| REQ-F3-09 | M1.9 | M1 | MUST | §10.8 | — |
| REQ-F3-10 | M1.9 | M1 | MUST | §10.8 | — |
| REQ-F3-11 | M1.9 | M1 | MUST | §10.8 | — |
| REQ-F3-12 | M3.9 | M3 | MUST | §10.9 | — |
| REQ-F3-13 | M3.8 | M3 | MUST | §10.10 | — |
| REQ-F3-14 | M3.8 | M3 | MUST | §10.10 | — |
| REQ-F3-15 | M3.8 | M3 | MUST | §10.10 | M3.9 |
| REQ-F3-16 | M1.8a | M1 | MUST | §10.15 | — |
| REQ-F3-17 | M0.9 | M0 | MUST | §10.15 | — |
| REQ-F3-18 | M3.8 | M3 | MUST | §10.14 | — |
| REQ-F3-19 | M1.9 | M1 | MUST | §10.8 | — |

## Spec amendments applied
Each line: date · spec section · before → after · approver · ruling · ADR. The operator gave the four
rulings through multiple-choice questions on 2026-12-03, after the seed and before any ticket ran; the
spec records them as Q-97 to Q-100 (Appendix B) and is now v1.1 (status block and delta). The research
ledger is frozen and was not edited.

- 2026-12-03 · Part 11 §11.1 "Clauses that close later"; `docs/spec_src/check_spec.py` · before: 46 ids
  carried a late clause; the 61 rows of the found-later table (Decomposition decisions, "Late-closing
  clauses not in §11.1") waited as kind-H D-rows, ten holding GATE-G1 and ten GATE-G2 → after: every row is
  in §11.1, cited by its §11.2 seam with the split chain row named in the clause: REQ-B2-07, REQ-B2-33 and
  REQ-C1-26 extended in place, 59 ids added in a second table; 105 ids, pinned in `check_spec.py`. None is
  a deferral, so no opener opens a kind-H row for them and the gate hazards are gone; the requirement
  index's last column carries the new closers · approver: the operator, **"Approve the table
  (Recommended)"** · Q-97 · ADR: none (no design decision changes).
- 2026-12-03 · Part 11 §11.1 (M0 and M4c entry; "Clauses that close later"), §11.8 (H2, H15), §11.9
  (opening paragraph; the verbatim copies in § Milestone gates and the three GATE markers updated to
  match) · before: a gate's stages, H15 against H18 and H2's required check were planner readings for the
  operator to confirm (Stage barriers; Open problems, 16) → after: stated in the spec: GATE-G1 = M0 and M1,
  GATE-G2 = M2 and M3, GATE-G3 = M4a, M4b and M4c; H15 before H18, its A record possibly added after H18's
  `pulumi up`; H2 first, its required `test` check added in a second step after M0.1's first CI run ·
  approver: the operator, **"Confirm all (Recommended)"** · Q-98 · ADR: none.
- 2026-12-03 · Part 11 §11.1 (M0 entry), §11.2 (counts: 17 HUMAN markers, 80 and 70 chain rows), §11.8
  (new row H21), §11.10 (Markers: 17), §11.14 REQ-E1-11 (text amended, id kept, amendment note in
  `requirements.csv`), §0.4 (seventeen operator steps), Appendix D.2; `check_spec.py` (17 HUMAN rows
  pinned) · before: 16 HUMAN rows; none covered read access to Episteme-r2 or the commit to port from
  (Open problems, 2) → after: H21 blocks M0.4, M0.6, M0.7 and M0.9; marker
  `04a_HUMAN-H21__episteme-r2-read-access-and-commit.md` inserted (Plan extensions); the four tickets carry
  it in `Depends on` and `Gate status` and port at its pinned commit · approver: the operator, **"Add a
  human step before M0.4 (Recommended)"** · Q-99 · ADR: none.
- 2026-12-03 · Part 09 §9.2 (new bullet "One Voyage project"), §9.8 (`es-voyage`), §9.13 (HP-7, HP-8, the
  after-backfill limits item); Part 11 §11.8 (H3, H11, H19) · before: H3's "dedicated project" for
  evaluation against H11's "Voyage production key" and HP-7's "Voyage project", read as two projects (Open
  problems, 15) → after: one project, H3's, training switched off; H11 supplies its production key; the
  lowering after the backfill covers evaluation too; M1.9 and M3.9 run before any production key, M4c.7's
  evaluation runs before the limits are lowered, and a later bulk run raises the limits for its run as the
  backfill does. Tickets updated: markers H3, H11, H19; M1.9 (`Gate status`), M3.9 (`Live stage`), M4c.6
  (deliverable 2), M4c.7 (production mutation 5, Load, deliverable 8, its AC) · approver: the operator,
  **"One project for both"** · Q-100 · ADR: `docs/adr/ADR-001-one-voyage-project.md`.
- 2026-12-03 · Appendix B (Q-97 row; new row Q-101), status block and delta · before: Q-97 was relayed to the
  operator as §11.1's 46 clauses plus 15 found by the planner, which the applied amendment did not match → after:
  the operator was told the planner found 61 new rows (59 new ids, three extended; 105 ids in §11.1) and confirmed
  the approval; Q-97's row states the applied count. The Q-97 line above already gave 61 rows and 105 ids and is
  unchanged · approver: the operator, **"Approval stands (Recommended)"** · Q-101 · ADR: none.
- 2026-12-03 · Part 11 §11.8 (H21, H11); Part 09 §9.2 ("One Voyage project"), §9.8 (`es-voyage`), §9.13 (HP-7) ·
  before: H21 blocked only the four M0 ports, M3.5's cue list (§6.5) had no access row; H11's Voyage key was "a
  key of the same project", unspecified → after: H21 also blocks M3.5 (M3.5 gains it in `Depends on` and `Gate
  status`, ports at the pinned commit, and keeps §6.5's starting list with a kind-V row as its floor); production
  uses a second API key in the one project, never the evaluation key, so a leaked evaluation key is revoked
  without stopping production. Tickets updated: markers H21, H11, H3; M3.5; M4c.6 (deliverable 2); chain cells
  of rows 4a and 37 · approver: the operator, **"H21 blocks M3.5; second key (Recommended)"** · Q-102 · ADR:
  addendum to `docs/adr/ADR-001-one-voyage-project.md`.
- 2026-12-07 · Part 02 §2.15 (C-7); Part 04 §4.6 (the gate sentence); Part 11 §11.6 (the docs-only bullet);
  Appendix B (Q-20, Q-40, S-33; new row Q-103; the register's preamble); Appendix F (OL-9); the status block (v1.2 and
  its delta) and the Q ranges of Part 0, Part 11 and Appendix B; `docs/spec_src/_PLAN.md` (S-33);
  `docs/spec_src/check_spec.py` (its comment and failure text, the Q pin 102 → 103; the hashes unchanged) · before:
  legal-review framing in C-7, Q-40 and S-33, an earlier design named as such in Q-20 and OL-9, the gate "ported
  unchanged" → after: wording only; no requirement added, withdrawn or changed; every operating default keeps its
  substance; removed text not kept. Frozen inputs edited on the same authority, wording only: the research ledger
  (its §Q rows Q-22 and Q-40, the mid-design gate line, rows A3 and B2 and the private-inputs rule; no row added),
  `docs/research/**` (01_A1, 02_A2, 03_A3, CONVENTIONS, `_meta/briefs/_COMMON.md`), `docs/design/**` (04_B1, 05_B2,
  07_C2, 08_C3, 09_C4, 11_C6, 15_E1), `docs/brief.md` (the opening request, D9, D20, K10),
  `docs/decomposition-prompt.md` (K10), `docs/OUTLINE_TRACE.md` (OL-1, OL-9) and `AGENTS.md` (K10); operator words
  that changed carry "[reworded for publication, OSS.1, 2026-12-07]" · approver: the operator, **"Yes, that's the
  plan"** (with **"Yes, Apache-2.0 (Recommended)"**; GATE DECISIONS 2026-12-07T17:59:51Z) · Q-103 · ADR:
  `docs/adr/ADR-025-oss-1-public-release-readiness.md`.
- 2026-12-08 · Part 10 §10.7, §10.8 (Roles), §10.10, §10.14 (prices, lines 11 to 15, Mandatory and reserve rows, the
  stop rule, the doubled-output sentence, the after-launch sentence, Reports), §10.15 (Imports, Keys, the Gemini row
  now "Google", Vendor record), §10.16 (the Q-27 reading), §10.17 (twelve REQ rows); Part 02 §2.10 (evaluation-only
  recipients, Google not one); Part 11 §11.3 (Evaluation vendors; the lock baseline's eval row), §11.8 (H4), §11.14
  (the `google-genai` wheel item void); Appendix B (new row Q-104; scoped notes on Q-27, Q-56, Q-70, S-102; the
  register's preamble), Appendix C (18_F3), Appendix G (M0.1); the status block (v1.3 and its delta), §0.2's counts,
  §0.3's Q-56/Q-70/Q-71 row and the Q ranges of Part 0, Part 11 and Appendix B; `docs/spec_src/_PLAN.md` (S-102);
  `docs/spec_src/requirements.csv`; `docs/spec_src/check_spec.py` (the Q pin 103 → 104) · before: Answer labels by
  `gemini-4-carbon` (Gemini API, billed project) and `gpt-6.2-sol`; Carbon reviews GA and GA-N drafts; a Terra–Sol
  lead over Terra–Carbon above 0.05 flagged as shared-vendor bias; stop rule $19.50 (mandatory $15.76, with the
  reserve $19.01); `openai` and `google-genai` in the `eval` extra; OpenAI, Gemini and Anthropic evaluation keys → after:
  `gpt-6.2-sol` and `gpt-6.2-astra` label, both OpenAI; Astra reviews GA and GA-N (not Claude, not the drafter, not the
  judge); Terra–Sol and Terra–Astra reported apart, the shared-vendor flag withdrawn and stated in every
  answer-evaluation report as a known limitation; lines 11 to 15 name Astra (Δ = $3.02 at Astra's read of 2026-12-08,
  $8 / $40, k = 2), mandatory $18.78, with the reserve $22.03, stop figure $19.50 + Δ = $22.52; `openai` only, Google
  not called and refused by the vendor gate; OpenAI and Anthropic keys. **Not wording-only: requirements change.**
  Amended in place (ids kept, `amended_by` gains Q-104): REQ-D3-03, REQ-D3-07, REQ-D3-08, REQ-D3-11, REQ-D3-26,
  REQ-D3-28 (already amended; a "; Q-104: …" clause appended) and REQ-F3-13, REQ-F3-14, REQ-F3-16, REQ-F3-17,
  REQ-F3-18, REQ-F3-20 (live → amended); none added or withdrawn; §0.2 reads 226 standing, 243 amended. Tickets
  updated by appended `> Amended 2026-12-08` notes: M0.9, M0.1, M1.8a, M1.8b (executed), M1.9 (Gate status H4 line;
  `Depends on` gains M1.8c), M3.8 (deliverables 4 and 5, AC6, AC8), M3.9 (lines 19, 50, 159), HUMAN-H6 (line 30;
  D-M1.8c-1 added), M4c.7 (Live stage). Manifest lines left as history: § Human prerequisites' HUMAN-H4 row, chain
  row 27, the sentence with "H4's OpenAI and Gemini keys" in § Phase gates & ownership notes (Shared decisions and
  their owners), and the M0.1 `google-genai` wheel item (§ Decomposition decisions, Open problems for the operator,
  item 4). The research ledger and design notes are frozen and unedited · approver: the operator, **"Drop Gemini
  now"** and **"Yes, drop Gemini, two OpenAI labelers"** (GATE DECISIONS 2026-12-08T07:19:09Z; the cap rise read as
  at most $3.50 over $19.50) · Q-104 · ADR: `docs/adr/ADR-027-m1-8c-drop-gemini-two-openai-labelers.md`.
- 2026-12-09 · Part 10 §10.7 (the item paragraph's `labeler` vocabulary; the set table's GS-K row), §10.17 (REQ-D3-04);
  Appendix A (regenerated); Appendix B (new row Q-105; the register's preamble); the status block (v1.4 and its delta),
  the decisions-summary row "Who labels evaluation data?" and the Q ranges of Part 0, Part 11 and Appendix B;
  `docs/spec_src/requirements.csv`; `docs/spec_src/check_spec.py` (the Q pin 104 → 105) · before: four labeler kinds
  (`judge:`, `reference:`, `consensus:`, `operator`); GS-K's labels had no kind that was not a human's or a model's
  judgment, so GS-K was held back (D-M1.9-2, ADR-028 decision 7); S1's 186,078 documents sat below §10.6's derived
  0.20 to 0.35 M with no ruling (D-M1.9-4 (b), ADR-029 decision 3) → after: a fifth kind, `construction:<rule>`, for a
  label that follows deterministically from how a set was built, from a closed registry of rules (one today,
  `anchor-syndication-group`); never `operator`, not a model label (no banner by itself), no settlement; GS-K's
  labeler is exactly `construction:anchor-syndication-group`; S1's size accepted as built, §10.6's rule and derived
  range unchanged and no extension made. **Not wording-only: requirements change.** Amended in place (id kept,
  `amended_by` gains Q-105, "; Q-105: …" appended to its `amendment` cell): REQ-D3-04 (already amended, so §0.2's
  counts are unchanged); none added or withdrawn. Q-56 is not superseded. Tickets updated by appended `> Amended 2026-12-09`
  notes: M1.9 (`Depends on` gains M1.9a; GS-K's labeler; S1 the repaired snapshot), M0.9 (REQ-D3-04), M0.3
  (deliverable 4 and AC 4's no-op, ADR-031) and M1.5 (`embed_stall`'s orphan clause, ADR-031). The research ledger
  and design notes are frozen and unedited · approver: the operator, **"Add a construction kind (Recommended)"**
  (D-M1.9-2) and **"Accept as built (Recommended)"** (D-M1.9-4 (b)) (GATE DECISIONS 2026-12-09T06:10:18Z) · Q-105 ·
  ADR: `docs/adr/ADR-032-m1-9a-construction-labeler-kind-v1-4-q-105.md`.
- 2026-12-21 · Part 06 §6.5 ("Number check"; REQ-C4-08's source cell in §6.16), Part 10 §10.10 (check 2); Appendix A
  (regenerated); Appendix B (new row Q-106; the register's preamble); the status block (v1.5 and its delta) and the Q
  ranges of Part 0, Part 11 and Appendix B; `docs/spec_src/requirements.csv`; `docs/spec_src/check_spec.py` (the Q pin
  105 → 106) · before: a unit's digit tokens had to occur in the headline, description, stored body or publication date
  of a cited document; in M3.9's R1 to R3, 14 of 15 number drops were digits of a broadcaster's name that Claude reads in
  the request's `outlet` attribute, so no prompt version met §6.13's number drops ≤ 1% (D-M3.9-3) → after: the outlet
  name of a cited document (for a summary, the document) supports its digits too; §10.10's check 2 reads the same; the
  gate rules are a new version (§6.5 "Versioning"). **Not wording-only: a requirement's rule changes.** Amended in place
  (`amended_by` gains Q-106, "; Q-106: …" appended to its `amendment` cell): REQ-C4-08 (already amended, so §0.2's
  counts are unchanged); none added or withdrawn. Tickets updated by appended `> Amended 2026-12-21` notes: M3.5 (the
  gate's number check), M3.8 (check 2, the second implementation) and M3.9 (deliverable 7, AC6). The research ledger
  and design notes are frozen and unedited · approver: the operator, **"Amend: check reads Outlet line
  (Recommended)"** (GATE DECISIONS 2026-12-21T19:50:20Z) · Q-106 · ADR:
  `docs/adr/ADR-059-m3-9-number-check-reads-outlet-name-v1-5-q-106.md`.
- 2026-12-22 · Part 03 §3.5.1 (the states table's `pending` → `live, lexical only` row; "The 6-hour sweep" bullet);
  Appendix B (new row Q-107; the register's preamble); Appendix D (S-142); the status block (v1.6 and its delta) and the Q ranges of Part
  0, Part 11 and Appendix B; `docs/spec_src/check_spec.py` (the Q pin 106 → 107) · before: the age was "the
  `created_at` of the `embed` job that holds the document", read by ADR-048 decision 9 as the newest job, so each
  replacement by the sweep restarted it and a `pending` document caught in an outage or behind a refused key was never
  published lexical-only (D-M3.4a-1) → after: the row reads "6 h after the first embed job of its run was enqueued";
  the bullet's age is the `created_at` of the first `embed` job of the document's run: a job that ends without a vector
  and is followed by a new one, from the sweep or from a recapture, does not restart it, and only the operator's cancel
  of a job starts a new run; Appendix D's S-142 follows. **Wording only:** no requirement is added,
  withdrawn or changed; Part 04 §4.12's "Voyage down or over budget" row ("lexical-only after 6 h") already says the
  same. Tickets updated by appended `> Amended 2026-12-22` notes: M3.4a (deliverable 1a, AC-2; executed). The research
  ledger and design notes are frozen and unedited · approver: the operator, **"Run from the first job
  (Recommended)"** (GATE DECISIONS 2026-12-22T04:15:13Z, D-M3.4a-1) · Q-107 · ADR: ADR-060, written by M3.4d
  (`44a_M3.4d__embed-age-from-first-job.md`), superseding ADR-048 decision 9.
- 2026-12-24 · Part 09 §9.1 (the **Identities** paragraph) and §9.9 (the **Build** paragraph); Appendix B (new row
  Q-108; the register's preamble); the status block (v1.7 and its delta) and the Q ranges of Part 0, Part 11 and
  Appendix B; `docs/spec_src/check_spec.py` (the Q pin 107 → 108) · before: §9.1's identities table named five
  accounts, `es-vm@`, `es-app@`, `es-ci@`, `es-deployer@` and `es-capper@`, read by M4c.1 as their account ids; GCP
  refuses `es-vm` and `es-ci`, because an account id has 6 to 30 characters (HUMAN-H18's first live `pulumi preview`,
  2026-12-24) → after: "A row names an account by its role. GCP takes account ids of 6 to 30 characters, so the
  accounts of `es-vm@` and `es-ci@` are `es-vm-sa@` and `es-ci-sa@`; the other three roles are their own ids (Q-108).
  No other name changes: the VM, its network tag and every other `es-vm` name stay as written." §9.9's push "as
  `es-ci@`" adds "(the account `es-ci-sa@`, §9.1)". The role names stay in prose throughout the spec.
  **Wording only:** no requirement, grant, claim or other name is added, withdrawn or changed. Tickets updated by
  appended `> Amended 2026-12-24` notes: M4c.1 (deliverable: the accounts; executed) and M4c.4b (the federated push;
  executed). The research ledger and design notes are frozen and unedited · approver: the operator's delegation
  **"just do this all for me"** (GATE DECISIONS 2026-12-24T04:17:36Z, pre-authorization of HUMAN-H11, H12, H15 and
  H18 items). The orchestrator chose the two ids under it and applied them to the live stack. The operator has not
  ruled on these words separately and may rule otherwise; a change of id replaces the live accounts · Q-108 · ADR:
  written by M4c.9a (`67a_M4c.9a__first-pulumi-up-from-the-repository.md`).
- 2026-12-28 · Part 09 §9.13 (the RB-5 row's quarterly cold path); Appendix B (new row Q-109; the register's
  preamble); the status block (v1.8 and its delta) and the Q ranges of Part 0, Part 11 and Appendix B;
  `docs/spec_src/check_spec.py` (the Q pin 108 → 109) · before: "Quarterly also the cold path: newest `userstate/`
  plus a one-day CC-NEWS re-ingest." (D-M4c.6-3: drill mode starts no worker and builds no vendor client, §9.10,
  REQ-D1-23, so a drill cannot ingest or embed) → after: "Quarterly also the cold path: newest `userstate/` loaded
  into an empty, migrated database and counted; no re-ingest, because drill mode starts no worker and calls no vendor
  (§9.10; Q-109)." The real cold path keeps Part 03 §3.11.3's re-ingest and Part 10 §10.4's budget move. No
  requirement id is added, withdrawn or changed; the drill's design changes, so an ADR is owed. Tickets updated:
  M4c.10a carries RB-5 step 8, the ADR (ADR-087) and D-M4c.6-3's closure (`72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md`);
  no executed contract cites the removed words (M4c.6's RB-5 text is a runbook, changed by M4c.10a). The research
  ledger and design notes are frozen and unedited · approver: the operator, **"Drop the re-ingest from the drill
  (Recommended)"** (GATE DECISIONS 2026-12-28T17:53:24Z, D-M4c.6-3) · Q-109 · ADR: ADR-087, written by M4c.10a.
- 2026-12-29 · Part 02 §2.4 (a new paragraph, **The operator's load**, after **Loading**); Part 03 §3.11.3 (the cold
  path's step 4 names the command); Part 04 §4.14 (the Seeding row's refusal; a new Reset row); Part 08 §8.12 (a new
  `registry` row; the backfill row gains `backfill reset`); Part 09 §9.13 (a checklist row: the registry loaded);
  Appendix B (new row Q-110; the register's preamble); the status block (v1.9 and its delta) and the Q ranges of Part 0,
  Part 11 and Appendix B; `docs/spec_src/check_spec.py` (the Q pin 109 → 110) · before: §2.4 described the loader but no
  operator act ran it, §8.12 listed no registry command, and nothing stopped a backfill on an empty registry, so
  HUMAN-H19 read 17 files to `done` with every capture `unlisted` and no document (OPEN FINDINGS 2026-12-29) → after:
  `es-admin registry load <n> --reason` and `registry show` (§8.12); production loads the committed versions in order
  from version 1 before its first backfill; while no version is stored no file is read (`registry_missing`, a §4.13
  failure row) and the backfill commands refuse (§2.4, §4.14); `es-admin backfill reset` (`--reason` or `--dry-run`)
  re-queues afresh every window file read before the first version or with no stored document, and every `listed`
  file without a live job, records an unfinished one outside the window `skipped`, and is the cold path's step 4
  (§4.14, §3.11.3); §9.13's checklist gains the load. No requirement id is added, withdrawn or
  changed; a design decision is added, so an ADR is owed. Tickets updated: M4c.10b carries the code, the runbook and
  checklist steps and the ADR (`72b_M4c.10b__the-production-outlet-registry-load.md`); HUMAN-H19's marker gains the
  dependency; no executed contract cites the changed words. The research ledger and design notes are frozen and
  unedited · approver: the operator, **"Insert M4c.10b, then I finish H19 (Recommended)"** (GATE DECISIONS
  2026-12-29T08:28:15Z: "`es-admin registry load <file>` (§2.4's loader, audited), … a reset that re-queues files
  ingested before the registry, … and §8.12's list amended"); the §2.4, §3.11.3, §4.14 and §9.13 sentences and the
  version-number argument are the planner's reading under those words, which the operator may rule otherwise · Q-110 ·
  ADR: ADR-088, written by M4c.10b.
- 2026-12-30 · Part 08 §8.12 (a new `account plan` row in the table); Part 09 §9.10 (the drill paragraph's timer
  sentence); Appendix B (new row Q-111; the register's preamble); the status block (v1.10 and its delta) and the Q ranges
  of Part 0, Part 11 and Appendix B; `docs/spec_src/check_spec.py` (the Q pin 110 → 111) · before: §10.13's benchmark
  runs on the operator's account at plan `bench` and returns it to `free`, but §8.3 set a plan only at `account create`
  and §8.12 listed no command that changes one (OPEN FINDINGS 2026-12-24, M4c.9 / §10.13); and §9.10 said only the dump
  and ops-check timers stay off on the drill VM, which started `es-snapshot-sweep.timer` and `es-reboot-window.timer` as
  `es-vm@` (OPEN FINDINGS 2026-12-28, the D-M4c.10a-1 drill) → after: §8.12 lists `account plan <login or acc_id> <plan>
  --reason`, which sets `accounts.plan` to a plan of `config/quotas.toml`, refuses an unknown plan, writes nothing for the
  plan the account already has, and is read by the next request; §9.10: "`proxy` does not start, and neither do the
  dump, ops-check, snapshot-sweep and reboot-window timers (Q-111: the drill VM runs as `es-vm@`, so a sweep there would
  delete production's `predeploy-*` snapshots, a production write no drill makes)." No requirement id is added, withdrawn
  or changed; design decisions are added, so an ADR is owed. Tickets updated: M4c.10c carries the command, the two units,
  RB-5 step 1 and the ADR (`72c_M4c.10c__the-nightly-jobs-the-plan-command-and-the-drill-timers.md`); M4c.7's Depends on
  gains M4c.10c and its Notes name the path (`74_M4c.7__launch-readiness-run.md`, not yet executed). The research ledger
  and design notes are frozen and unedited · approver: the operator, **"can you do the human stuff for me, and raise
  anything you absolutely need from me interactively. in parallel, start the other work that is not blocked"** (GATE
  DECISIONS 2026-12-30T07:30:30Z, the recorder's reading: a go for the insert M4c.10c as proposed, which named the
  audited plan command and the two timers gated off on a drill VM); the command's name and shape and the §9.10 sentence
  are the planner's reading under those words, which the operator may rule otherwise · Q-111 · ADR: ADR-089, written by
  M4c.10c.
- 2026-12-30 · Part 02 §2.9 (the intake line; the one reply's last line and the sentence after it; a new paragraph
  before "The designated agent"), §2.10 (the evaluation-only rows of the Opus sessions and the Anthropic API), §2.14 (a
  sentence before the tables; the Terms rows of the DMCA agent, the identity move and governing law), the Part 02 open
  items table (the H13 and H14 row), REQ-B2-23; Part 08 §8.8 (the versions value's `effective`, in the policy table and
  the "Terms changes" paragraph), §8.10 (a new "Versions and dates" paragraph; the placeholders; the `/legal` row),
  REQ-C6-27; Part 09 §9.11 (the renewal row), §9.13 (HP-9), REQ-D1-32; Part 10 §10.15 (Keys); Part 11 §11.8 (H13),
  §11.9 (GATE-G3 rows 11, 12 and 15; row 10 unchanged); Appendix B (new row Q-112; Q-39 noted; the preamble); the status
  block (v1.11 and its delta) and the Q ranges of Part 0, Part 11 and Appendix B; `requirements.csv` and Appendix A
  (REQ-B2-23, REQ-C6-27, REQ-D1-32 amended); `docs/spec_src/check_spec.py` (the Q pin 111 → 113) · before: H13 asked for
  Episteme's entity, a registered DMCA agent with its date, three addresses and governing law before GATE-G3; REQ-B2-23
  required the agent before public launch; the placeholders were eight; a version was named by its effective date
  (ADR-070), so a launch date set at launch needed a renamed file; §2.10 and §10.15 said evaluation's Anthropic key was
  separate from the product's, which the waiver of 2026-12-24T04:17:36Z made untrue → after: until the entity exists the
  pages name the operator, a person, and claim no company; REQ-B2-23 is waived, not withdrawn: no agent is registered,
  `/legal` says so and gives the address for notices, no page implies a registration or a safe harbor, an empty
  `dmca_registered` means no designation and its alert is quiet until a date is set; `{{LEGAL_EMAIL}}` is the one
  address, which `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render; the agent and governing-law placeholders have no value
  and no text in force uses them; the launch check fails on a stand-in value; the Terms carry no governing-law clause; a
  version is named by the date its file was written and takes effect on the date `terms publish` gives it, kept in
  `effective`; §2.10 and §10.15 record the operator's waiver of the Anthropic key's separation (production and
  evaluation share one key until a product key exists; the rule, REQ-F3-17, H6 and H11 stand as written); GATE-G3 rows 11, 12 and 15 show
  H13, HP-9 and the DMCA date waived by the operator, never done. Requirements change: REQ-B2-23 is waived until the
  entity exists, and it, REQ-C6-27 and REQ-D1-32 are amended in place; no id is added or withdrawn; design decisions
  change, so an ADR is owed. Tickets updated: M4c.10d carries the code, the texts, the checklist, RB-12 and the ADR
  (`72d_M4c.10d__launch-before-the-legal-entity-and-model-settled-labels.md`); the GATE-G3 marker's verbatim rows 11,
  12 and 15 and § Milestone gates' copy follow §11.9, each with an appended note; HUMAN-H13's and HUMAN-H14's markers
  take appended notes, H14's with one added item, unticked; M4c.7's Depends on gains M4c.10d and its Notes say why
  (`74_M4c.7__launch-readiness-run.md`, not yet executed). The research ledger and design notes are frozen and unedited
  · approver: the operator, **"let's launch before legal entity"** (GATE DECISIONS 2026-12-30T07:54:23Z), then **"Me, by
  name (Recommended)"**, **"Launch without it"**, **"One address for all three"**, **"Leave the clause out for now"**
  (2026-12-30T07:55:48Z), **"Change the privacy text"** (2026-12-30T07:46:22Z) and **"The launch date (Recommended)"**
  (2026-12-30T07:46:53Z); the representation of "no agent registered", the one key and its aliases, the stand-in rule,
  `effective` and the GATE-G3 row wording are the planner's reading under those words, which the operator may rule
  otherwise · Q-112 · ADR: ADR-090, written by M4c.10d.
- 2026-12-30 · Part 02 §2.10 (the Opus sessions' row: the settlement use); Part 10 §10.7 (the labeler vocabulary and
  the model-settlement sentence), §10.10 (the Agreement row, the Report row, a paragraph after the table, the
  estimator's line), REQ-D3-04, REQ-D3-11, REQ-F3-08, REQ-F3-13, REQ-F3-15; Part 11 §11.8 (H7); Part 0's summary row
  of Q-56 and its kin; Appendix B (new row Q-113; Q-56 noted); `requirements.csv` and Appendix A (the five ids amended)
  · before: the operator settled every answer-label disagreement on the one-key screen (H7), and a sentence nobody
  settled counted as unsupported and left the judge's calibration → after: until the operator settles one, three blind
  Claude Opus 5.5 reads at `xhigh`, each a fresh session that sees the sentence and its cited passages and never the
  labelers' labels, settle it: the label at least two give, citations as the operator's key takes them, no majority
  leaving it unsettled; recorded as `model-settlement:claude-opus-5.5-xhigh@<prompt>`, never `operator`; an operator
  settlement made later replaces it; every report resting on one prints the banner and says Claude also wrote the
  answers judged; H7 stays open. Requirements change: REQ-D3-04, REQ-D3-11, REQ-F3-08, REQ-F3-13 and REQ-F3-15 are
  amended in place; no id is added or withdrawn; design decisions change, so an ADR is owed. Tickets updated: M4c.10d
  carries the vocabulary, the record, the command and the reports; HUMAN-H7's marker takes an appended note; M4c.7's
  Notes name the path. The four H7 verdicts already taken stay outside git and are the orchestrator's to import
  (D-M4c.10d-4) · approver: the operator, **"wait pause, I don't want to do human labeling yet, for now let's just use
  frontier models at xhigh effort, e.g. opus 5.5 xhigh instead"** and **"but otherwise, continue as we planned"** (GATE
  DECISIONS 2026-12-30T07:35:59Z, 07:36:04Z); the number of reads (three, as were taken for H7), the majority rule, the
  blindness and the labeler value are the planner's reading under those words, which the operator may rule otherwise ·
  Q-113 · ADR: ADR-090, written by M4c.10d.
- 2026-12-30 · Part 01 §1.15 (a paragraph; the catalog-diff sentence); Part 03 §3.12 (the intro, adapter 2, the
  sentence after E-1 to E-5, REQ-C1-21); Part 04 §4.1, §4.2; Part 08 §8.13 (a paragraph, the merge column, REQ-C6-33);
  Part 08 §8.9 (the coverage page's "Not in the corpus" item); Part 01 §1.2 and Part 04 §4.1 (a merge or adapter
  mention each); Appendix B S-107, S-230, S-306, Appendix F OL-7 and Appendix G's Episteme row (marked);
  Part 10 §10.6, §10.14 (the switch-on rows); Part 11 §11.10 (the tail line, the Sources line), §11.11.1 (Step 3),
  §11.11.2 (the OAuth row, the merge paragraph), §11.12 (heading, a withdrawal paragraph, the setting, the steps, the
  diff bullet), §11.14 (REQ-E1-15, REQ-E1-16 moved under Withdrawn, the E-1 to E-5 open item), a note that the frozen
  `docs/decomposition-prompt.md` keeps the ratified tail line (REQ-E1-13), §11.1's count row and the Q ranges; Part 0's
  status line (v1.12), delta, summary rows (Q-60 and Q-76; the corpus line; Part 11 and Appendix B rows); Appendix B
  (new row Q-114; Q-60 and Q-76 marked withdrawn); `requirements.csv` and Appendix A (REQ-C1-21, REQ-E1-15, REQ-C6-33
  amended; REQ-E1-16 void); `docs/spec_src/check_spec.py` (the Q pin 113 → 114) · before: the corpus was to move to
  Episteme in a later round (§11.12, five steps; Q-60, Q-76), behind E-1 to E-5, with a merge prepared by E-6 and E-7,
  the §1.15 catalogs diffed before it, and REC.3 reading the other repository at a pinned commit for E-1 to E-7 → after:
  "§11.12's Episteme switch-on and adapter 2 are withdrawn by operator ruling 2026-12-30. episteme-search continues on
  CC-NEWS. Episteme rebuilds retrieval independently." Each of those legs is marked withdrawn and kept as ratified; the
  `DocumentSource` port and its fake feed stay (REQ-C1-20 unchanged); `sources.episteme.enabled` stays false and
  refused without E-2's version and E-5's hash, so the code and the configuration test that satisfy REQ-C1-21 and
  REQ-E1-15 are unchanged; §8.13's "Rule now" rules, §1.15's name lists and both lints stay; §11.10's tail line reads
  "REC.3 reads committed state and the check state of the chain's pull requests." Requirements change: REQ-E1-16 is
  withdrawn (spec 18 → 17, void 14 → 15; § Requirement-ID → ticket index follows); REQ-C1-21, REQ-E1-15 and REQ-C6-33
  are amended in place; no id is added. No product code changes. Tickets updated: REC.3 amended before it ran
  (`84_REC.3__integration-plan.md`, a dated note), REC.1's and REC.2's quoted tail line by appended notes; the chain
  row 84, § Phase gates & ownership notes, § Out of scope's verbatim copy and § Decomposition decisions' tail record
  carry dated amendments. The research ledger, the design notes and `docs/decomposition-prompt.md` are frozen and
  unedited · approver: the operator, **"yes on 1."** (GATE DECISIONS 2026-12-30T09:27:24Z), with the ruling's wording
  above; keeping the port, the refusal and the two lints, and voiding only REQ-E1-16, are the planner's reading under
  those words, which the operator may rule otherwise · Q-114 · ADR: ADR-091 (written with this amendment).
- 2027-01-01 · Part 09 §9.11 (the policy table: A2's row, new rows A7 to A10, and a sentence under the table), §9.2
  (the capper's ratio-1.2 row: A7), §9.9 (the failure paragraph: A7), §9.13 (RB-3's trigger: A1–A10), §9.15
  (REQ-D1-27); Appendix B (the header's dates and new rows Q-115, Q-116 and Q-117), Appendix D (the alerts row); Part 0's
  status line (v1.13), delta, the synthesis line and the Appendix B row; `requirements.csv` (REQ-D1-27's summary);
  `docs/spec_src/check_spec.py` (the Q pin 114 → 117) · before: A2 was one log match on `ops.alert`, `deploy.failed` or
  `capper.stopped`, and REQ-D1-27 named policies A1 to A6 → after: A2 matches `ops.alert` for any check not routed to A8
  to A10; A7 `deploy.failed` or `capper.stopped`; A8 `ccnews_stalled`; A9 the data and backup checks; A10 the renewals;
  each $0.35 a month from 2027-09-01, at most one notification per 5 min; "Cloud Monitoring allows each log-match policy
  20 alerts and 20 notifications a day; the split keeps one check from spending another group's allowance"; REQ-D1-27
  "policies A1 to A10 exist". Requirements change: REQ-D1-27 is amended in place; no id is added or withdrawn. Q-115
  (asked 2026-12-31 and answered "Just document it", not applied) and Q-116 (reserved by M4c.7z, not asked) get their
  rows so the register stays whole; the status line says Q-116 is unanswered. Code: `ops/infra/es_infra/alerts.py`
  (M4c.7y). Tickets updated: none (every ticket that names A1 to A6 or A2's events has run; the unrun M4c.7b, M4c.7c and
  the tail name neither) · approver: the operator, **"Yes, split into five (Recommended)"** (GATE DECISIONS
  2027-01-01T03:52:59Z), on Q-117 as drafted in M4c.7y's Notes; the §9.2, §9.9 and §9.13 edits and the Q-115 and Q-116
  rows are the worker's reading under those words · Q-117 · ADR: ADR-096, written with this amendment.
- 2027-01-01 · Part 05 §5.2.4 step 3; Appendix B (the header's dates and a new row Q-118); Part 0's status line
  (v1.14), delta, the synthesis line and the Appendix B row; `docs/spec_src/check_spec.py` (the Q pin 117 → 118) ·
  before: "The relaxed query is `(OR of every k-lexeme AND combination) & hard`, at most 56 clauses" → after: "The
  relaxed query is `(at least k of the n′ lexemes) & hard`": the same set, written by halves (at least i of the first
  half AND at least k − i of the second, ORed over i, recursively), with the same documents and the same `ts_rank`, in
  48 operands at n′ = 8 where the combinations take 280. Requirements change: none. Code: `es.search.lexical.at_least`
  (M4c.7b). Tickets updated: none (no unrun ticket names the combinations form) · approver: the operator, **"Yes, use
  the shorter form (Recommended)"** (GATE DECISIONS 2027-01-01T07:17:50Z), asked by the driving session on Q-118 part
  (i); part (ii), §5.1.1's sentence on `es_api`'s parallel worker, was not asked and is not applied (migration 0004
  stands on §3.1.1's tuning rule; §5.1.1 and `07_C2` go to reconciliation as a dated finding) · Q-118 · ADR: ADR-093,
  written with this amendment.
- 2027-01-02 · Part 05 §5.11.3 (a new row before the database row, and the database row's wording); Part 01 §1.6.3
  (`retrieval-degraded`'s template and its `served` values); Part 09 §9.11 (a new row, `anthropic-key-refused`);
  Appendix B (the header's dates and new rows Q-119 and Q-120); Part 0's status line (v1.15), delta, the synthesis line
  and the Appendix B row; `docs/spec_src/check_spec.py` (the Q pin 118 → 120) · before: "database error or statement
  timeout in a leg" gave 503 in every mode, and §9.11 had no check of the Anthropic key → after: a statement timeout in
  the lexical leg of a `hybrid` request serves `semantic` from the dense leg of the same snapshot with
  `retrieval-degraded` and `served: "semantic"` (metric `search_lexical_timeout`), every other database error or
  statement timeout still 503; `anthropic-key-refused`: the Anthropic key answered 401 or 403 to an hourly
  `count_tokens` call, which the vendor documents as free, made by one api process. Requirements change: none (§9.8 and
  REQ-D1-15 unchanged). Code: `es.search.pipeline._lexical_leg`, `es.llm.key_check`, `Claude.check_key` (M4c.7d).
  Tickets updated: none (no unrun ticket names §5.11.3's rows or §9.11's table) · approver: the operator, **"Yes, show
  the meaning results (Recommended)"** (Q-119) and **"Yes, hourly in the web service (Recommended)"** (Q-120) (GATE
  DECISIONS 2027-01-02T06:25:19Z), on Q-119 (a) and Q-120 (a) as drafted in M4c.7d's Notes · Q-119, Q-120 · ADR:
  ADR-098, written with this amendment.

## Decomposition decisions

### Parameters and inputs
- Run line, from `docs/decomposition-prompt.md` (= spec §11.10): `spec=docs/episteme-search-spec.md
  build_name=episteme-search dispatch_target=headless granularity=balanced mode=seed tail=full
  sequence_prefix=true ledger=true tickets_dir=docs/tickets`, with the `req_id_pattern` above.
- `build-memory init` ran in committed mode; nothing pre-existing was overwritten.
- No operator pre-authorization was given at planning time; GATE DECISIONS holds no rows.

### Partition
1. **balanced = §11.2's seams, cut at the ceiling:** §11.2's 50 runnable seams and the skeleton
   M4c.8, none of the ten ⊕ merges applied as `coarse` would, then cut at the ceiling (Ceiling and
   run-time cuts, below): eight seams in two halves (M4c.4 at seed, M1.1, M1.2, M1.6, M1.7, M1.8,
   M4c.3 and M4c.5 at the Phase-4 adversarial review) and one merge, M2.1 with M2.2. 451 ids over
   57 runnable tickets is about 7.9 a ticket, Q-82's "about 8".
2. **One split: M4c.4 → M4c.4a (edge) then M4c.4b (release path),** which §11.2 invites. M4c.4a
   takes REQ-C1-30, D1-14, F1-02 to -07, F1-14 to -17, F1-19 and F1-22 (proxy and certificates,
   GCP and host firewall, sysctls and boot order, shaper and ceiling, `es-edge`, edge alerts,
   Compose networks); M4c.4b takes REQ-D1-16 and D1-19 (`deploy.yml`, `es-deploy`, `images`
   push by digest on `main` with `release.json`, the probe script). The edge goes first because
   the release path consumes it (`es-deploy`'s Compose test relies on Caddy's hold and health
   check, REQ-D1-14; the probe runs through the proxy and the staging-CA switch, REQ-F1-04): a
   producer-to-consumer cut that shares no implicit decision. With the cuts and the merge of
   decision 1 the chain has 86 rows, not §11.2's 79. The spec's "before M4c.4" landing barrier applies before M4c.4a; "`images` …
   from M4c.4 also every merge to `main`" (§11.6) is M4c.4b's.
3. **Agentic seams stay single tickets.** In M1.9 and M3.9, H5 and H7 are gate-status items
   inside the ticket (two passes), not cuts. M1.11 stays a separate `ag` ticket after M1.6b (one
   throwaway VM under H20); M4c.10 and M4c.7 stay separate `ag` tickets after H18 and H19.
   Merging any of them into a `d` seam would mix deterministic and operator-time acceptance.
4. **Order = §11.2's row order:** M1.11 between M1.6b and M1.7a; M4c.9, M4c.10, M4c.7 after
   M4c.6; each pair of halves in its seam's slot, first half first; the merged M2.1 in M2.1's slot; the skeleton M4c.8 after GATE-G3 (with H17 between), then
   the tail.
5. **HUMAN placement:** each marker immediately before the first row it blocks, within §11.8's
   "When". H3 depends on M1.3 (its audited `policy set` writes `voyage_training_opt_out_at`) and
   on M1.8b (its `es-eval s1 create` makes the evaluation database), so H3 follows M1.8b. H13
   sits at M4b entry (lead time; blocks only GATE-G3). H14 follows M4b.4. H11, H12 and H15 sit
   just before H18; H18 after M4c.9; H19 after M4c.10; H17 after GATE-G3. H5 and H7 trigger on
   pass 1 of M1.9 and M3.9, so their `Depends on` is empty and their Scheduled field names that
   trigger.
6. **Gates (§11.9):** GATE-G1 after M1.10 (the last M1 row), GATE-G2 after M3.9, GATE-G3 after
   M4c.7 (the M4c exit is "the readout of GATE-G3 is complete"; REQ-E1-14 closes at M4c.7). Each
   gate depends on the HUMAN rows that block it.
7. **Coverage** (checked by script against `requirements.csv`, re-checked at assembly): each of
   the 451 ticket-stage ids sits in exactly one row of its own stage — M0 86, M1 122, M2 5, M3
   86, M4a 41, M4b 33, M4c 78. The 18 `spec` and 14 void ids sit in no row. Amended 2026-12-30 (Q-114): 17 `spec`
   and 15 void, REQ-E1-16 withdrawn.
8. **Late-closing clauses:** the 46 clauses of §11.1 keep their id's seam; each closing contract
   names the earlier ids whose clause it discharges (index, last column, with the chain row that
   closes a split seam's clause in brackets). Clauses found later are tabled below, one row per
   closing contract; the operator approved the table on 2026-12-03 (Q-97) and §11.1 now carries it
   (105 ids; `## Spec amendments applied`).
9. **Depends on** lists logical prerequisites only, every entry backward. Contract authors added
   four backward dependencies, order unchanged: M3.7 on M3.6 (summary lease, Claude slot, 30 s
   deadline); M4c.3a on M4c.2 (control-file reader, `variable_month` cut); M4c.5b on M4c.4b
   (`es-deploy`'s step-4 user-state hook); M4c.9 on M4c.6 (REQ-D3-29: RB-9 cites the replay
   report). The Phase-4 adversarial review added HUMAN-H3 on M1.8b and M3.8 on M1.8a. The
   contracts carry them; every entry points backward.
10. **Run-line flags.** Most rows carry none. M4a.1 to M4b.4 carry `autonomous=true`, which is
    `implement-spec`'s default and changes nothing; M4c.10 and M4c.7 carry `autonomous=false`
    (live, operator-gated, with listed production mutations); the tail rows carry the template's
    flags. Run-time autonomy is `orchestrate-build`'s (`autonomy:` in the ledger).
11. **Markers** add three lines to the build-memory templates: `Depends on:`, `Sequence: NN of 86`
    and `Source:`; each also names the earlier owners of the decisions it touches.

### Tail (tail=full)
The line `tail=full` requires, quoted from §11.10: "REC.1 reads live state (the deployed service's alerts, uptime check, last restore drill and budget configuration), because the chain ends in a public deploy. REC.2 reads committed state only. REC.3 reads Episteme-r2 at a pinned commit for E-1 to E-7." Amended 2026-12-30
(Q-114): its last sentence now reads "REC.3 reads committed state and the check state of the chain's pull requests."

Departures from the tail templates, by design:

- **CAP.2** is `Live stage: offline-only`, not operator-gated: the binding "Money" constraint lets
  only `ag` seams call vendors or spend, so CAP.2 runs the composed path on Compose with the fakes
  and, for production, cites the GATE-G3 readout and the operator's latest `es-probe` record
  (Part 09 §9.9: the operator runs the probe, on the VM).
- **REC.1** is `operator-gated: $0`: read-only reads of the four live items in the line above,
  under the operator's login or from reads the operator exports; a read it cannot make is left
  out or recorded as an OPEN D-row (owner: the operator).
- **REC.2:** the spec has no ADR appendix, so BM-ADR-04 does not apply; each ADR is
  dispositioned against Appendix B (decision register). Amendments are made only in
  `docs/spec_src/`, then `BUILD.sh` and `check_spec.py`, and only where the operator ticked them.
- **REC.3** records who merged by role, not by name (K13); reads Episteme-r2 at one pinned sha
  with its read date, compares it with §11.12's commit, gives one row per item E-1 to E-7, states
  whether the §1.15 catalog diff §11.12 requires has been done, and writes nothing to Episteme-r2.
  Amended 2026-12-30 (Q-114): REC.3 reads no other repository; its note holds the ruling's wording only.
- **ticket_count** in the tail is "57 runnable implement-spec tickets" (M0.1 to M4c.7 with the
  cuts and merge of Partition 1; the skeleton M4c.8 apart); `last_ticket` is M4c.7. CAP.1 does not wait for M4c.8.
- **Probe freshness (BM-TAIL-04).** The probe is run only by the operator, so each tail row that
  states production state (CAP.1, REC.1, GATE-ACCEPT) needs an operator probe record no older
  than 24 h at its commit; otherwise the statement is left out. A D-row written in the tail never
  names GATE-G3 (the validator fails an OPEN row naming a PASSED gate).

### Phase-4 review record (assembly-time)
Mechanical checks made from disk while assembling this manifest, by the assembling session (not
an independent fresh-context critique; one that runs later appends its findings here):

- **Coverage:** every id of `requirements.csv` is in the index above or in the `spec`/withdrawn
  lists; each ticket's "Requirement IDs to satisfy and stamp" section equals its plan row; no
  id is owned twice; every owner is in its id's stage.
- **Stamp sections:** in M2.1 and M2.2 (since merged), M3.1, M3.2, M3.5, M3.6, M3.7 and M3.9 the line naming the
  clauses discharged for other tickets' ids sat inside the stamp section; at assembly it was moved,
  text unchanged, under its own heading "Clauses discharged here", as the other stages' contracts
  already do, so each stamp section equals its plan row and the literal index check runs clean.
- **Ordering:** 86 rows, filename prefixes 01 to 86 in chain order; every `Depends on` points
  backward (validator); no cycle.
- **Verbatim:** the §11.9 gate block, the I-1 to I-16 table, the out-of-scope table and the tail
  line are cut from `docs/spec_src/` and asserted present byte for byte in the built spec.
- **Fragmented decisions found and ruled here:** the host-pinned client (M0.5 against M1.5),
  ruling (a); the vendor-block setter (M3.3, proved by M4c.6), ruling (c).
- **Orphan seams found and assigned here:** the M1 and M3 exit reports (no contract wrote them)
  and the M2 report, assigned under Stage barriers.
- **Over-factoring:** none merged. The ten ⊕ merges are §11.2's `coarse` merges; at `balanced`
  none is applied (Partition, decision 1).
- **Overflow:** at assembly, recorded as proposed run-time splits; replaced by the ceiling at the
  Phase-4 adversarial review (below).

### Phase-4 adversarial review
A fresh-context adversarial review of the seeded plan raised eleven findings, d-01 to d-11. None
needed the operator. Each was fixed in the contracts, the chain and this manifest, before any
ticket ran, so no contract carries an `> Amended` note for them. Dispositions:

- **d-01, ceiling and splits: fixed.** The ceiling below replaces the soft ceiling and the table of
  proposed splits. Seven seams over it were cut at seed (M1.1, M1.2, M1.6, M1.7, M1.8, M4c.3,
  M4c.5), each producer first, the first half owning the shared type. Every `Size budget` line is
  restated against the ceiling, and the cuts that stay run-time cuts are labelled as such.
- **d-02, owner of `config/quotas.toml`: fixed.** M0.2 owns the file with all of §10.5's tables
  and its one loader (deliverable 10, AC 14). M3.1 is narrowed to plan selection, M3.4 reads
  `[budgets]`, and M1.2a, M1.2b, M1.5, M1.6b, M4a.1, M4b.1 and M4c.2 read through the loader.
- **d-03, owner of the secret-file reader: fixed.** M1.2a owns the in-process reader and its path
  convention (deliverable 7, AC-9). M1.5, M3.3, M4a.1, M4a.2, M4b.1 and M4c.4b read through it,
  and M4c.3a's host side matches its paths through a shared path table.
- **d-04, rulings and Load lines: fixed.** Ruling (a) is M1.5's AC-11. Ruling (c) is M4c.6's
  deliverable 6 and its AC: M4c.6 proves M3.3's setter and adds none. Every runnable contract's
  Load line now names § Phase gates & ownership notes.
- **d-05, opt-out key and policy path: fixed.** M1.3's key registry includes
  `voyage_training_opt_out_at` (AC-12). M3.7 is narrowed to REQ-B2-05's cross-key proof on M1.3's
  path.
- **d-06, summary-validity read: fixed.** M2.1 owns the one read. M1.3's conditional ownership is
  removed, and M3.7 reuses M2.1's read.
- **d-07, exit reports: fixed.** M1.10 (AC-7), M2.1 (AC12) and M3.9 pass 2 (AC12) write their
  stage exit reports in M0.9's form, citing M1.3's coverage file. The "amended before dispatch"
  stop-gap is gone.
- **d-08, late-closing ACs and discharge lines: fixed.** The found-later table below has one row
  per closing contract (61 rows). Each closer carries an AC naming the id, plus a discharge line
  "opened by <opener> (`D-<opener>-<n>`, kind H)". A script found no gaps. The table still waits
  for the operator's words (Open problems, 1).
- **d-09, landing barriers: fixed.** M1.1a, M2.1, M3.1, M4a.1, M4a.3, M4b.1 and M4c.1 carry the
  previous stage's landing barrier in their `Gate status` and gate cell.
- **d-10, M2.1 and M2.2: fixed by merge.** They share five ids, one endpoint family and one stage,
  and §11.2 lists this merge itself (`d ⊕ M2.2`). The merged M2.1 (≤ 1,300 lines) owns the M2
  exit report and closes REQ-D3-15's similar P@5.
- **d-11, H3, M1.8 and M1.9 ordering: fixed (option A).** M1.8b's tool creates the evaluation
  database before H3 writes the date. H3 depends on M1.3 and M1.8b. `es-eval s1 create` is
  idempotent, never resets `policy_config` and stops before embedding while the date is unset.
  M1.9 pass 1 creates or verifies the database, confirms H3's date, then builds and embeds.

Conscious tradeoffs:

- **More runs.** The ceiling adds eight runs, each with a fixed cost (Load, gap analysis, pull
  request). This is accepted because every cut seam was over the line limit at seed, and a
  run-time split costs more.
- **A different M1.2 cut.** The cut differs from the assembly-time proposal. The secret reader and
  `client_ip` sit with authentication in M1.2a, next to their first consumers. Revocation and
  redaction sit with the throttles in M1.2b.
- **One merge.** Merging M2.1 and M2.2 departs from `balanced`'s "no ⊕ merges". §11.2 lists the
  merge, and the merged ticket is far under the ceiling.
- **M0.2 owns a file it does not read.** M0.2 owns `config/quotas.toml` but reads none of its
  keys. The file is §10.5's single home, and M0.2 is the first ticket that writes configuration;
  M1.2a is the first reader.

### Ceiling and run-time cuts
**The ceiling.** A runnable ticket fits one fresh headless run only if both limits hold:

- its `Size budget` is at most 2,000 changed lines, excluding generated files and fixtures;
- its estimated working set is at most 90k tokens. The estimate is the spec slice its Load line
  names, plus 25 tokens per changed line.

A seam over either limit is cut at seed at its next-weakest seam, producer first. Every runnable
contract's `Size budget` line states its working-set figure. The largest after the cuts are M1.5
(≈ 83k), M0.8 (≈ 82k), M4a.2 (≈ 81k), M4b.4 (≈ 80k, at 2,000 lines) and M3.5 (≈ 77k).

Cuts and the merge applied at seed:

| §11.2 seam | budget before | chain rows now (changed lines) | the first row owns |
|---|---|---|---|
| M1.1 | 2,400 | M1.1a framework, registry, problems, versions (1,300) → M1.1b OpenAPI, snapshots, contract suite (1,200) | the registry, hook points and envelopes |
| M1.2 | 2,400 | M1.2a 0002, keys, authentication, scopes, client IP, secret reader (1,300) → M1.2b L1b, L2, GCRA, revocation, redaction (1,100) | the authentication outcome, `client_ip`, `config/edge.toml` |
| M1.6 | 2,800 | M1.6a pipeline, fusion, rerank (1,300) → M1.6b frozen sets, cursors, EP-01, EP-07 (1,500) | the result type |
| M1.7 | 2,200 | M1.7a predicates, window, retention (1,300) → M1.7b suppressions, purge, put-back (1,000) | the purge call pattern and the `retention` step list |
| M1.8 | 2,600 | M1.8a vendor layer and guards (1,100) → M1.8b database create, S1, golden, pool, metric tools (1,600) | the clients, payload audit and vendor-pass gate |
| M4c.3 | 2,400 | M4c.3a bootstrap, host secrets, health, logs (1,300) → M4c.3b ops check, alerts, graduation (1,200) | the request line, `/healthz`, the uptime check |
| M4c.4 | (at seed) | M4c.4a edge → M4c.4b release path (Partition 2) | the Caddy, nftables and `es-edge` configuration |
| M4c.5 | 2,600 | M4c.5a safety records (1,100) → M4c.5b restore gate, user state, drills (1,500) | the store port and the record |
| M2.1 ⊕ M2.2 | two rows | M2.1 (≤ 1,300) | — |

These run-time cuts remain. They are not applied: each ticket is within the ceiling at seed, and a
cut is made only if a run still overflows, through `decompose-spec mode=extend` before the ticket
starts, recorded under `## Plan extensions`. Each contract's Notes hold the id lists.

| ticket | budget (changed lines) | working set | run-time cut |
|---|---|---|---|
| M0.4 | 1,800 | ≈ 70k | rights resolution → registry (the loader's re-resolution calls the resolver) |
| M0.5 | 1,500 | ≈ 50k | fixture tooling → S1–S3 and P2 |
| M0.8 | 1,900 | ≈ 82k | pipeline core → embedding stage and fakes |
| M3.3 | 1,400 | ≈ 72k | `es/llm`, builder boundary, prompt v1, cap loop, pinned client, FakeClaude → reserve and settle, outcomes, `spend_sweep`, vendor block |
| M3.5 | 1,600 | ≈ 77k | retrieval, pack, abstain (owns the pack type) → protocol, gate, refusals, labels, injection, privacy, EP-06 route |
| M3.8 | 1,200 | ≈ 45k | AC1–AC4 (deterministic checks, replay) → AC5–AC8 (labeling, judge, estimator, ledger) |
| M4b.4 | 2,000 | ≈ 80k | legal surface and RB-12 → leaked keys, command sweep, M4b exit |
| M4c.4a | 2,000 | ≈ 73k | proxy and TLS → host network |
| CAP.1 | 150 + records | ≈ 10k | by requirement family, CAP.1 keeping the matrix columns |
| CAP.3 | 800 | ≈ 20k | scoped `80a_` inserts if the routed closures exceed the budget |

### Late-closing clauses not in §11.1 at seed (approved by the operator, Q-97; applied 2026-12-03)
Contract authors found acceptance clauses that only a later ticket can show and that §11.1's
table does not list. §11.1: "A clause found later joins it under `## Spec amendments applied`."
None is applied without the operator's words. Until a line is approved, each opener opens one
kind-H D-row per closing ticket (`D-<opener>-<n>`), and each closer's contract carries an AC naming
the id and a discharge line that flips that row to DONE (Phase-4 adversarial review, d-08). One row
per closing contract. **Gate hazard:** a
D-row whose closing ticket comes after its stage's gate holds that gate shut under §11.9 (marked
below). Recommendation: the operator approves the whole table as one `## Spec amendments
applied` line before M0.2 runs, or rules row by row.

| id(s) | clause, as the contracts name it | opens at (D-row) | closes at | gate hazard |
|---|---|---|---|---|
| REQ-C1-26 | rung 3 stays off (no sketch is written while rung 3 is off) | M0.2 (`D-M0.2-<n>`, kind H) | M0.7 | — |
| REQ-F2-15 | the per-role privilege test, once 0002 exists | M0.2 (`D-M0.2-<n>`, kind H) | M1.2a | — |
| REQ-A3-17 | the document clause | M0.3 (`D-M0.3-<n>`, kind H) | M0.8 | — |
| REQ-A2-02, A2-07, B2-07, B2-15, B2-16, B2-17, C1-09 | the pipeline legs (B2-07: publication refuses null `rights_signals`) | M0.4 (`D-M0.4-<n>`, kind H) | M0.8 | — |
| REQ-C3-13 | the egress test | M0.4 (`D-M0.4-<n>`, kind H) | M0.5 | — |
| REQ-A3-08 | the Voyage call count | M0.7 (`D-M0.7-<n>`, kind H) | M0.8 | — |
| REQ-D3-02 | the bucket lifecycle test, once the bucket exists | M0.9 (`D-M0.9-<n>`, kind H) | M4c.1 | GATE-G1 |
| REQ-C6-15 | the journald case (read live at GATE-G3 row 14) | M1.2b (`D-M1.2b-<n>`, kind H) | M4c.3a | GATE-G1 |
| REQ-C6-15 | proxy logs carry no URI, query or header | M1.2b (`D-M1.2b-<n>`, kind H) | M4c.4a | GATE-G1 |
| REQ-C6-16 | the proxy half (Caddy's `X-Forwarded-For`, trusted only from Caddy's address) | M1.2a (`D-M1.2a-<n>`, kind H) | M4c.4a | GATE-G1 |
| REQ-F1-08 | the alert of the non-global rule | M1.2a (`D-M1.2a-<n>`, kind H) | M4c.3b | GATE-G1 |
| REQ-A3-06 | the ρ report for the shipped configuration | M1.5 (`D-M1.5-<n>`, kind H) | M1.9 | — |
| REQ-B2-26 | sample runs cite the recorded date | M1.5 (`D-M1.5-<n>`, kind H) | M1.9 | — |
| REQ-C2-14 | the evaluation report records the tuned values | M1.6a (`D-M1.6a-<n>`, kind H) | M1.9 | — |
| REQ-C3-20 | the `ccnews_stalled` alert policy | M1.6b (`D-M1.6b-<n>`, kind H) | M4c.3b | GATE-G1 |
| REQ-B2-31 | the TTL test of the idempotency store (24 h) | M1.7a (`D-M1.7a-<n>`, kind H) | M3.2 | GATE-G1 |
| REQ-B2-31 | the TTL test of a monitor's stored `q` (kept while the monitor exists) | M1.7a (`D-M1.7a-<n>`, kind H) | M4a.1 | GATE-G1 |
| REQ-B2-31 | the TTL test of the request log (30 days) | M1.7a (`D-M1.7a-<n>`, kind H) | M4c.3a | GATE-G1 |
| REQ-D3-15 | similar P@5 (needs EP-04 and GS-M) | M1.9 (`D-M1.9-<n>`, kind H) | M2.1 | GATE-G1 |
| REQ-B1-34, B1-37, C1-16 | the Ask legs (a refused Ask and `ask_daily`; Ask with and without a call) | M3.1 (`D-M3.1-<n>`, kind H) | M3.5 | — |
| REQ-B1-34, B1-37, C1-16, C6-19 | the paid-summary 409 legs (one unit for a paid 409, none for a cached negative; the rebuild agrees) | M3.1 (`D-M3.1-<n>`, kind H) | M3.7 | — |
| REQ-F3-02 | the API example shows 3 and 10 | M3.1 (`D-M3.1-<n>`, kind H) | M3.2 | — |
| REQ-B1-33 | the `ask_daily` spend leg against EP-15 | M3.2 (`D-M3.2-<n>`, kind H) | M3.5 | — |
| REQ-B1-33 | the `summary_daily` spend leg against EP-15 | M3.2 (`D-M3.2-<n>`, kind H) | M3.7 | — |
| REQ-B1-33 | the `monitors_active` leg against EP-15 | M3.2 (`D-M3.2-<n>`, kind H) | M4a.1 | GATE-G2 |
| REQ-B1-36, A3-16 | EP-06 JSON replay and a stored Ask with a removed document | M3.2 (`D-M3.2-<n>`, kind H) | M3.5 | — |
| REQ-B1-36, A3-16 | an SSE Ask lost after `done` and replayed | M3.2 (`D-M3.2-<n>`, kind H) | M3.6 | — |
| REQ-B1-36, A3-16 | EP-05 replayed through injected timeouts (one call, one charge) | M3.2 (`D-M3.2-<n>`, kind H) | M3.7 | — |
| REQ-B1-36, A3-16 | EP-08 and EP-14 through injected timeouts, with a webhook-secret canary | M3.2 (`D-M3.2-<n>`, kind H) | M4a.1 | GATE-G2 |
| REQ-A2-04 | the Answer leg through EP-06 | M3.3 (`D-M3.3-<n>`, kind H) | M3.5 | — |
| REQ-D1-04 | the 503 surfaced by EP-06 on a vendor spend refusal | M3.3 (`D-M3.3-<n>`, kind H) | M3.5 | — |
| REQ-D1-04 | the 503 surfaced by EP-05 on a vendor spend refusal | M3.3 (`D-M3.3-<n>`, kind H) | M3.7 | — |
| REQ-B2-27, D1-09 | the webhook client's row in the client inventory test | M3.3 (`D-M3.3-<n>`, kind H) | M4a.3 | GATE-G2 |
| REQ-B2-27, D1-09 | the GitHub client's row in the client inventory test | M3.3 (`D-M3.3-<n>`, kind H) | M4b.1 | GATE-G2 |
| REQ-B2-27, D1-09 | the proxy's ACME egress row in the client inventory test | M3.3 (`D-M3.3-<n>`, kind H) | M4c.4a | GATE-G2 |
| REQ-B2-27, D1-09 | the Google client's row in the client inventory test | M3.3 (`D-M3.3-<n>`, kind H) | M4c.5a | GATE-G2 |
| REQ-B1-28, C4-20 | the EP-06 503 at a zero budget | M3.4 (`D-M3.4-<n>`, kind H) | M3.5 | — |
| REQ-B1-28, C4-20 | the EP-05 503 at a zero budget and the summary suspension state | M3.4 (`D-M3.4-<n>`, kind H) | M3.7 | — |
| REQ-C4-19 | the EP-06 turn leg of the quota sequence | M3.4 (`D-M3.4-<n>`, kind H) | M3.5 | — |
| REQ-C4-19 | the lease leg of the quota sequence | M3.4 (`D-M3.4-<n>`, kind H) | M3.6 | — |
| REQ-B1-17, B1-18, B2-04, B2-33, C4-10, C4-24, C4-31, C4-32 | the summary legs | M3.5 (`D-M3.5-<n>`, kind H) | M3.7 | — |
| REQ-C4-32 | the label fields in the MCP rendering | M3.5 (`D-M3.5-<n>`, kind H) | M4a.6 | GATE-G2 |
| REQ-C4-32 | the label fields in the docs | M3.5 (`D-M3.5-<n>`, kind H) | M4b.3 | GATE-G2 |
| REQ-C4-32 | the label fields in the terms | M3.5 (`D-M3.5-<n>`, kind H) | M4b.4 | GATE-G2 |
| REQ-C4-11 | the SSE leg | M3.5 (`D-M3.5-<n>`, kind H) | M3.6 | — |
| REQ-C4-23 | live runs of the injection fixtures | M3.5 (`D-M3.5-<n>`, kind H) | M3.9 | — |
| REQ-C4-12, C4-13 | the summary legs | M3.6 (`D-M3.6-<n>`, kind H) | M3.7 | — |
| REQ-D1-13 | the MCP leg of the 90 s deadline | M3.6 (`D-M3.6-<n>`, kind H) | M4a.6 | GATE-G2 |
| REQ-B2-35 | the attribution gates measured | M3.7 (`D-M3.7-<n>`, kind H) | M3.9 | — |
| REQ-F3-15 | the readout | M3.8 (`D-M3.8-<n>`, kind H) | M3.9 | — |
| REQ-C5-04, C5-07, C5-08 | cap stop with EP-13's dropped count; zero Voyage calls in evaluation; no match in the suspended time | M4a.1 (`D-M4a.1-<n>`, kind H) | M4a.2 | — |
| REQ-C5-06 | the calibration report when θ is set | M4a.2 (`D-M4a.2-<n>`, kind H) | M4c.7 (if θ is set) | GATE-G3 if θ stays unset |
| REQ-B2-29 | backups age out within 14 days | M4b.2 (`D-M4b.2-<n>`, kind H) | M4c.1 | — |
| REQ-B2-29 | logs age out within 30 days | M4b.2 (`D-M4b.2-<n>`, kind H) | M4c.3a | — |
| REQ-D1-01 | "declares §9.1 to §9.11": the §9.2 capper | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.2 | — |
| REQ-D1-01 | "declares §9.1 to §9.11": the §9.11 resources | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.3b | — |
| REQ-D1-18 | the `es-deploy` refusal and the workflow tag test | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.4b | — |
| REQ-D2-06 | the capper stop at $76.80 | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.2 | — |
| REQ-D2-06 | the checklist clause | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.6 | — |
| REQ-F3-07 | the checklist clause | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.6 | — |
| REQ-D1-06 | the outside scan, through REQ-F1-05 | M4c.1 (`D-M4c.1-<n>`, kind H) | M4c.10 | — |

The operator's line, when given, names each row it approves; the contracts hold the exact wording.
**Applied 2026-12-03:** the operator approved the whole table (Q-97, `## Spec amendments applied`). Every
row is now a §11.1 clause: no opener opens the kind-H row described above, each closer discharges its
clause through the AC that names the id with no D-row to flip, and the gate-hazard column no longer applies. The table stays as the seed record.

### Open problems for the operator
Each is also recorded in the named contract, which stops and asks rather than guessing.

1. **Resolved 2026-12-03 (Q-97): approved whole and folded into §11.1.** Was: **Late-closing clauses** (table above): approve, amend or rule row by row. Ten rows hold
   GATE-G1 shut while their D-rows are open (their closers run after M1, REQ-D3-15's at M2.1
   among them) and ten hold GATE-G2 (M3.2's EP-08 and EP-14 leg among them, which M3.2's Notes
   want kept out of M3-scoped D-rows); approving them into §11.1's table before M0.2 runs removes
   the hazard, otherwise each gate needs the operator's ruling on those rows.
2. **Resolved 2026-12-03 (Q-99): HUMAN-H21 inserted before M0.4.** Was: **Episteme-r2 sources at build time.** M0.4 (RightsSignalParser, AccessRouting), M0.6
   (ContentQualityGuard, MetadataExtractor, `benchmark_gate.py`, `gate.json`), M0.7
   (UrlCanonicalizer and its spec cases, the dedup code, the seeds) and M0.9 (GoldenExample)
   port code from Episteme-r2. No HUMAN row covers read access, and the research read a commit
   other than the one §11.12 names. Confirm read access and the commit before M0.4, or insert a
   HUMAN row with `mode=extend`.
3. **M0.8:** if the Voyage tokenizer cannot ship offline (Part 05 open item 4; Appendix G), the
   word-cut fallback amends REQ-C2-07 and needs the operator's words; M0.8's `Gate status` is a
   conditional stop, so the orchestrator does not pause before dispatch.
4. **M0.1:** a CPython 3.14 wheel for `google-genai` (Appendix G); without one M0.1 stops and
   reports before M0.9 needs it (§11.14).
5. **M0.1:** the minutes report (REQ-E1-10) uses run timings the workflow's own token can read;
   GitHub's billing endpoint needs a user token, which I-8 forbids in CI.
6. **M0.6:** the extraction benchmark's repository is not named in the spec; M0.6 takes it from
   the ported `gate.json` and stops if it is not there.
7. **M1.1a:** the API version identifier before launch (Part 01 §1.4.4 dates it on launch day):
   M1.1a records an ADR and raises a re-dating step for M4c.6.
8. **M2.1 → M3.9:** GS-M labels are paid (§10.14) but M2.1 is offline; a kind-V D-row opened at
   M2.1 is closed by M3.9's pass-2 top-up before GATE-G2.
9. **M3.5 (since Q-102, HUMAN-H21 gives the access and the commit):** if the fuller normative cue list of §6.5 cannot be read at build time, M3.5 ships
   §6.5's starting list and opens a kind-V D-row, read by GATE-G2 row 7.
10. **M3.9 risks:** GA, GA-U, GA-N, GA-X and GSum may need drafting in pass 1; the spread rule
    may need more Opus sessions (stop and ask, never start one); flag confirmations after H7 may
    force a third pass; a second deferral of H7 stops the chain; verbatim drops above 2% after
    prompt v2 put Q-53's k question to the operator at GATE-G2.
11. **M4a.6:** `tiktoken`'s o200k encoding is downloaded over the network, which §11.4.3's socket
    guard blocks; an ADR decides how the file reaches CI offline (pinned, cached or committed,
    licence noted).
12. **M4c.3b:** §9.11's ops-check row on block entries older than 30 days needs a read of the
    `es-deny-incident` firewall rule, and §9.1 grants `es-vm@` no firewall read: the host half is
    built, the GCP half opens a D-row, and adding a grant is a spec amendment.
13. **Resolved 2026-12-30 (Q-111): `es-admin account plan`, built by M4c.10c.** Was: **M4c.9 / M4c.7:** §10.13 returns the operator's account from plan `bench` to `free`, but no
    plan-change command exists (§8.12); M4c.7 stops and asks rather than writing `accounts.plan`.
14. **M4c.10:** REQ-D1-17's negative case needs another workflow to start `deploy.yml`, which Q-77
    forbids a ticket to do; the operator triggers it. The live capper test cuts `variable_month`
    for the rest of the month, before H19's backfill spends Voyage against it: choose the month.
15. **Resolved 2026-12-03 (Q-100; ADR-001): one project for both.** Was: **H11:** whether production uses H3's Voyage project (Part 09 §9.13 HP-7 against H3's
    "dedicated project"); record the ruling in H11's readout.
16. **Resolved 2026-12-03 (Q-98): all confirmed and stated in §11.1, §11.8, §11.9.** Was: **Readings to confirm:** the gate DEFERRALS scope (Stage barriers), H15 against H18 and H2's
    `test` check (Stage barriers).

## Plan extensions
- 2026-12-03 · Round 1 · insert `04a_HUMAN-H21__episteme-r2-read-access-and-commit.md` (HUMAN-H21, Sequence
  4a of 86) between M0.3 and M0.4, by the operator's ruling Q-99 (spec §11.8 row H21): read access to
  Episteme-r2 and the pinned commit to port from; blocks M0.4, M0.6, M0.7 and M0.9, which gain it in
  `Depends on` and `Gate status`. A marker, not a contract: no run line; written from the build-memory
  HUMAN template at planning time, before any ticket ran. No file renamed; the chain is 87 rows.
- 2026-12-03 · Round 1 · HUMAN-H21 also blocks M3.5 (Q-102); row 37's gate cell and M3.5's `Depends on` and
  `Gate status` gain it. No row added or moved.
- 2026-12-03 · Round 1 · dispatch (operator ruling, ledger GATE DECISIONS): every unit runs headless on Opus 5.5
  with the 1M context window, at effort xhigh for M0.2, M1.6a, M1.7b, M3.3, M3.6, M4a.3, M4c.2 and M4c.5b and
  at high for every other unit, through `docs/build/tools/headless-agent.sh` (drive-build.sh `--agent-cmd`).
  No row added, moved or changed.
- 2026-12-07 · Round 1 · insert `26b_M1.11a__benchmark-outcomes-lexical-tail-idle-snapshot-vm-rerun.md` (M1.11a,
  Sequence 26b of 86) after HUMAN-H3 and before HUMAN-H4, on the operator's decision (ledger GATE DECISIONS
  2026-12-07T17:34:54Z, "Unblock + insert a fix ticket (Recommended)") and within the pre-authorization of the same
  time (at most two more throwaway VMs). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3
  contract, Phase 4 fresh-context review). Suffix 26a is left free for a later insert. Scope: benchmark outcomes
  instead of aborts; the one-keyword lexical tail and the idle-in-transaction second connection root-caused and fixed
  within the spec (stop and ask on any spec change); the live re-run, its report, D-M1.11-1 closed, H20 item 3's
  evidence; dense-leg and other budget misses kept as findings. Depends on M1.11 and HUMAN-H20 (H3 precedes it by
  placement only). REQ-C2-29 stays indexed to M1.11 (this row completes its live stage); no row moved, no file
  renamed; `nextTicket` unchanged (HUMAN-H3). Size: 1,100 changed lines, working set ≈ 77k of 90k; not split (one
  decision set; the VM measures the committed fix). Phase-4 review (fresh-context subagent, 14 findings): 3 blockers
  fixed (a new index is stop-and-ask because REQ-F2-02 pins 98 indexes; the fixes are committed before any VM since
  the lifecycle archives the committed tree; "success" defined and a second VM only when the first left no report,
  with the gate refusing after a committed report), 8 should-fix fixed (same-UTC-day start guard on `DEADLINE_S`;
  `statement_timeout` of Part 03 §3.1.1 applied by default via `test_roles`; percentiles also over all requests,
  a non-`ok` share is a finding; the benchmark's parallel row shares the fix; both idle directions tested; query
  bands not narrowable; AC-2 without wall-clock, a lasting reference, a runtime cap and a stop if not reproducible;
  per-transaction planner overrides are stop-and-ask), 3 nits fixed (outcome by underlying cause and the
  mode-mismatch abort; VM plan capture and budget proposals as findings; coordinator owns `returnPass` and OPEN
  FINDINGS, budget 800 → 1,100).
- 2026-12-07 · Round 1 · insert `26a_OSS.1__public-release-readiness.md` (OSS.1, Sequence 26a of 86) after HUMAN-H3
  and before M1.11a, on the operator's decisions (ledger GATE DECISIONS 2026-12-07T17:59:51Z, ticket column "OSS":
  "Yes, that's the plan", "Yes, Apache-2.0 (Recommended)", "OSS.1 first, then the fix (Recommended)") and the
  operator's insert brief of the same day (PHASE LOG). Authored by `decompose-spec mode=extend` scoped to the two OSS
  inserts (Phase 3 contracts, one Phase 4 fresh-context review covering both). Scope: counsel posture and the prior
  project's and prior input's mentions out of the current files by a wording-only v1.2 amendment (no requirement row
  changed; §4.6 and §11.6 sentences reworded with it); brand and domain into `config/brand.toml` with byte-identical
  wire output; ported-code provenance neutralised (two pins converted); LICENSE, NOTICE, SECURITY, CONTRIBUTING,
  `.gitleaks.toml`; the public-safety lint (`tests/lint/public.py`, rule `public`, CI before the docs-only split);
  the README rewritten. Depends on M1.8b only. Owns no requirement id. Size: 1,900 changed lines, working set ≈ 68k of
  90k; not split (the cleaning and the lint share one definition of clean); pre-declared run-time cut OSS.1a
  (cleaning, brand, README, ADR) → OSS.1b (lint, public files). Standing rule added to § Operating rules ("Public
  safety"). No row moved, no file renamed; `nextTicket` unchanged (HUMAN-H3).
- 2026-12-07 · Round 1 · insert `26c_HUMAN-H22__make-repository-public.md` (HUMAN-H22, Sequence 26c of 86) after
  M1.11a and before HUMAN-H4, on the same decisions: the operator makes the repository public with its history as it
  is, enables secret scanning, push protection and Dependabot alerts (optional: noreply commit email); the
  orchestrator reads back visibility and the public-safety lint on a fresh clone. A marker from the build-memory HUMAN
  template, not a contract; trigger: OSS.1 merged to `main`; blocks nothing; added to § Human prerequisites as a
  run-time row (not a §11.8 row). Phase-4 review of both inserts (fresh-context subagent, 26 findings: 4 blockers,
  13 should-fix, 9 nits): applied — the contract and the lint hold no literal of what the lint seeks (hashed name
  tokens as `check_spec.py` does, joined pieces); the golden mapping's provenance data keys become a converted pin;
  `benchmark_gate.py`'s edit carries a §4.6 wording amendment; ACs use the lint instead of platform-dependent greps;
  `ALLOWED_TOP_LEVEL`; a self-contained stdlib lint (not the workflow-name patterns), lazily wrapped by the harness;
  token-start home-path rule (M1.11a's remote paths); §11.6 wording, CI step before `scope`, not a make target; AC-2
  scoped to the spec's requirement tables; marked paraphrase for verbatim operator words; frozen inputs listed in the
  amendment entry on the decisions' authority; the neutral form "a private input" with the extra anchors; disclaimers
  kept; the standing rule and a `registrable_domain` key; the builders take an optional brand; budget 1,500 → 1,900
  with a cut; §2.15 targets narrowed to C-7, Q-40, S-33; `check_spec.py` and OL-9 anchors; Appendix D.2 reserved
  strings; rule-class names; SECURITY fallback; a read-only pre-flip history scan in H22's readout. Kept against the
  review: the README framing and the CONTRIBUTING policy (the operator's insert brief) and Dependabot alerts in H22
  item 2 (the same brief).
- 2026-12-08 · Round 1 · insert `27a_M1.8c__drop-gemini-two-openai-labelers.md` (M1.8c, Sequence 27a of 86) after
  HUMAN-H4 and before HUMAN-H5, on the operator's decisions (ledger GATE DECISIONS 2026-12-08T07:19:09Z: "Drop Gemini
  now" and "Yes, drop Gemini, two OpenAI labelers"; the OSS row of the same time keeps the name; the HUMAN-H4
  confirmation of 06:39:39Z). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase
  4 fresh-context review). Scope: spec v1.2 → v1.3 under a new Q-104, which amends requirements (not wording-only;
  REQ-D3-03, -07, -08, -11, -26, -28, REQ-F3-13, -14, -16, -17, -18, -20). Code: `label-astra` in place of
  `label-carbon`, GA/GA-N review by Astra, spend lines 11 to 15 and the cap at $19.50 + Δ (Δ = $3.02 at the
  audit's $8 / $40 read, giving $22.52; stop and ask above $3.50), the Gemini transport, key and `google-genai`
  removed, and Google refused by the vendor gate. The import lint refuses `google.genai` everywhere; the key lint
  keeps its refusals. `eval/vendor_passes.toml` records HUMAN-H4's OpenAI pass, plus Astra's live price read with
  verdict `pending`, confirmed by the operator through D-M1.8c-1 at HUMAN-H6. The insert closes D-M1.8a-1's Gemini
  half and appends notes to the affected contracts. Depends on M1.8a, M1.8b and HUMAN-H4 (closed by the drive unit
  before it); M1.9 gains it in `Depends on`. Owns no requirement id. Size: 900 changed lines, working set ≈ 84k of
  90k; not split, because spec, lines, roles and record must state one figure set. Pre-declared cut: M1.8c-a (read, Δ,
  amendment, ADR) → M1.8c-b (code, lock, record, notes). No row moved, no file renamed; `nextTicket` unchanged
  (HUMAN-H4). Phase-4 review (fresh-context subagent, 20 findings: 0 blockers, 12 should-fix, 8 nits), all applied:
  - the six `live` REQ rows flip to `amended`, with the §0.2 counts re-counted, and the earlier amendment notes are
    appended to, not replaced;
  - every Gemini branch of `judges.py` is named, and a non-`openai` role raises;
  - the Q-56 and Q-70 supersessions are scoped (Opus relevance, the banner and the cut order stand);
  - the doubled-output figure has a stated method ($18.81 + Δ(1 + s), about $24.10, above the cap: a stated risk,
    not a stop);
  - Δ is k × each Carbon share, rounded to the nearest cent, and a split ratio is stop-and-ask;
  - Astra's verdict is `pending`, not agent-set (D-M1.8c-1);
  - the grep's unrelated `genai` files are listed, and `$19.50` in `cli.py` and `spend.py` is covered;
  - three page reads, consistently;
  - the later contracts' anchored lines are in Load, with the working set re-estimated;
  - ADR-010 joins the supersessions, with one appended "Superseded in part" line on each of ADR-002, -010, -023 and
    -024;
  - the chain row and this line are registered;
  - the import lint is two composed checks under one id, and the lock-baseline row keeps its parseable shape;
  - `uv lock` may reach the index;
  - the Carbon model table is removed, not marked;
  - Q-104 quotes the two recorded answers;
  - the spend test parses the spec;
  - the stale manifest passages (H4's keys in § Shared decisions, the M0.1 wheel item in § Open problems) are
    named, along with M0.1 and Appendix C;
  - each contract note names the line it replaces.
- 2026-12-09 · Round 1 · insert `29a_M1.9a__enqueue-embed-fix-s1-repair-construction-labeler.md` (M1.9a, Sequence
  29a of 86) after M1.9 (pass 1 done, gate-pending) and before M1.10. It runs before M1.9 pass 2 and does not wait for
  HUMAN-H5. It rests on the operator's decisions (ledger GATE DECISIONS 2026-12-09T06:10:18Z):
  - D-M1.9-4 (a): "Fix + repair S1 (Recommended)";
  - D-M1.9-4 (b): "Accept as built (Recommended)";
  - D-M1.9-2: "Add a construction kind (Recommended)".

  The fourth row of that time (HUMAN-H5 item 1's check procedure) is not this insert's. The contract was authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). Scope:
  - **The fix.** `enqueue_embed` and `_enqueue_embeds` never drop a batch whose key a live `embed` job holds. The new
    job carries every document, headed by one whose key is free; a queued job is relied on only under its row lock; a
    running one makes the call retry. The key's form and §3.8.1's rule are unchanged, and a key-rule change is
    stop-and-ask. `embed_stall` also re-enqueues `pending` documents that sit in no embed job (the defect's footprint
    only; D-M1.5-1's terminal-job and lexical-only backlog stays the operator's).
  - **The repair.** A new `es-eval s1 repair` embeds S1's 7,222 orphans with the fixed code (Voyage, projected about
    $0.10 with one determinism rerun; stop and ask above $0.50; §10.14's Voyage line and the database's
    `voyage_month` and `variable_month`, not Q-27's $22.52). The manifest is rewritten with an additive repair
    record and the ingest pin kept. The GS-T drafts are re-pinned, never redrawn: a rerun draws at the recorded
    watermark 179236 with no call, and the exported review packets are untouched. REQ-D3-01's re-materialization and
    determinism checks are rerun. The database's 97-day bound stays 2027-03-15T08:49:56Z.
  - **The amendment.** Spec v1.3 → v1.4 under Q-105, not wording-only: REQ-D3-04 is amended in place. §10.7 gains
    the `construction:<rule>` labeler kind, a label that follows deterministically from how the set was built: never
    a human's or a model's judgment, never `operator`, not a model label. GS-K's labeler is exactly
    `construction:anchor-syndication-group`. The size ruling is recorded in Q-105, with §10.6 unchanged.
  - **The validator and the records.** The label validator and the `GoldenExample` mapping take the kind. ADR-031
    covers the fix and the repair, and ADR-032 the amendment. Superseded-in-part lines go on ADR-004, -017, -028 and
    -029, and notes are appended to M1.9, M0.9, M0.3 and M1.5.
  - **Deferrals.** D-M1.9-2 and D-M1.9-4 go to DONE when the insert lands.

  Depends on M1.9 pass 1. M1.9 gains it in `Depends on` through the worker's appended note. It owns no requirement
  id. Size: 1,500 changed lines, working set ≈ 85k of 90k. It is not split, because the repair needs the fix, the
  re-pin needs the repair's manifest, and pass 2 needs all of it. Pre-declared cut: M1.9a-a (fix, labeler kind,
  amendment, their tests, ADR-032; offline) → M1.9a-b (the paid repair, manifest, re-pin, checks, ADR-031, notes,
  DEFERRALS). No row moved, no file renamed. `nextTicket` becomes M1.9a; `returnPass` stays HUMAN-H5, M1.9.

  Phase-4 review: a fresh-context subagent returned 17 findings (1 blocker, 7 should-fix, 9 nits). Applied:
  - the sweep clause scoped to `pending` documents in no job, distinguished from D-M1.5-1 with a test that it touches
    neither class of that row, with ADR-017 supersession and an M1.5 note added, and its basis stated (the operator's
    insert brief asks for the sweep test);
  - the race in leaving out queued-held documents: the new job carries every document, and a relied-on queued job is
    row-locked (with a claim-interleaving test);
  - §4.12's full "Needs a vector" predicate, with a 0-count precondition for `live` documents with NULL `space_id`;
  - the rerun after the re-pin plans 192 anchors, with no top-up round and the report's draw record kept;
  - DONE, not CLOSED; D-M1.9-2's ρ and MRR words pointed at M1.9's own deliverables 8 and 9, with a 400-item GS-K
    fixture;
  - the public-lint allowlist re-keyed for a fourth manifest part;
  - the spend corrected to one determinism run (about $0.043), with the cap read stated;
  - the spec AC checked by file and heading range;
  - a named injection point for the collision test;
  - the appendix preamble date, the front-matter row 118 disposition and REQ-C1-09 added;
  - GS-K's model-kind refusal given a §10.7 basis;
  - changed pass-1 manifest rows counted;
  - the retry bound stated in ADR-031;
  - `--fix-commit` as the ancestor source;
  - the budget raised from 1,000 to 1,500 lines.

  Kept against the review:
  - Q-105 records the size ruling (the operator's insert brief asks for it; §10.6 is unchanged);
  - the determinism rerun runs ADR-029's four steps (the brief asks for "the determinism check"; about $0.043).
- 2026-12-14 · Round 1 · insert `30a_M1.10a__eval-replay-resumable-materialization.md` (M1.10a, Sequence 30a of 86)
  after M1.10 and before GATE-G1, on the operator's decision (ledger GATE DECISIONS 2026-12-14T17:13:04Z, gate
  "row 6": "Insert a fix ticket (Recommended)"), with the dispatch leave of 2026-12-14T16:53:10Z (Q2). Authored by
  `decompose-spec mode=extend` scoped to the two 2026-12-14 inserts (Phase 3 contracts, one Phase 4 fresh-context
  review covering both). The reason: run 49340756689 on `main` failed in its materialize step on the archive's 503
  SlowDown, and the workflow saves the copy cache only after a wholly successful fetch, so the slice can never finish
  in CI. Scope:
  - each run on `main` saves what it verified under a run-unique partial key, also after a failed or timed-out
    fetch;
  - the next run restores the newest partial of the same month key by prefix;
  - the measure runs only on a complete, verified slice; otherwise the run reports "materializing: k of 1,367";
  - §4.3's rate and single ranged reads to `data.commoncrawl.org`, the `main`-only write, §10.12's 15-minute
    limit and pull requests' "not run, cold cache" are kept;
  - an in-step deadline binds inside the client's retry chain;
  - `CopyCache.put` becomes atomic;
  - concurrency on `main` no longer cancels in progress;
  - `ops/ci/minutes.py --work-step` counts a materializing run, or a run from an earlier UTC month, as not
    completed;
  - D-M1.10-1's check is restated as an appended note;
  - an ADR, with the month-boundary refill and the month-seeding option for the operator.

  Depends on M1.10. Owns no requirement id (REQ-D3-21 and -22 stay indexed to M1.10). AC-7, the live read on `main`
  of a partial save and a later restore that continues, needs the PR landed: it is the ticket's own DEFERRALS row,
  closed by the GATE-G1 unit, and GATE-G1 row 6 then reads the first complete run (D-M1.10-1). Size: 1,000 changed
  lines, working set ≈ 50k of 90k; not split. No row moved, no file renamed; `nextTicket` becomes M1.10a and
  `returnPass` is unchanged (HUMAN-H5, M1.10, GATE-G1). Dispatch: headless, Opus 5.5, 1M, effort high.
- 2026-12-14 · Round 1 · insert `36a_M3.4a__re-enqueue-dead-embed-backlog.md` (M3.4a, Sequence 36a of 86) after
  M3.4 and before M3.5, on the operator's decision (ledger GATE DECISIONS 2026-12-14T16:53:10Z, Q3: "Re-scope to a
  later ticket (Recommended)"; the option read: name a later ticket, picked through decompose-spec mode=extend, that
  re-enqueues dead `embed` jobs, and its gate becomes the closing seam). Scope (D-M1.5-1):
  - `embed_stall`, made stage-bound through a factory, gives an ordinary `embed` job to a document that needs a
    vector (§4.12), has no live holder, and whose newest surviving holder is `dead` or purged;
  - batches follow §4.12's Queue row at priority 100, with a per-batch, non-counting precheck of the opt-out and
    the budget rows (`room` against the stage's estimate; the stage's own check stays the only spend gate);
  - `_STALE` ages a document by its newest holding job (§3.5.1);
  - an ADR, with supersede lines on ADR-017 and ADR-031, notes on M0.8, M1.5 and M1.9a, and D-M1.5-1 flipped to
    DONE.

  Placement by dependency: the code it touches landed in M0 and M1, and the budget reader and configuration are
  M3.4's to reshape, so it follows M3.4. No unstarted ticket owns the embed sweep (M3.4 owns the LLM budgets; M4c.9
  only reads `backfill_open`), so this is a new row, not an amendment. **D-M1.5-1's closing seam is GATE-G2**, the
  first milestone gate after the row, which falls before M4a.2's monitors read late `ingest_seq` bumps and before
  production's backfill (HUMAN-H19). Owns no requirement id (REQ-C3-15, REQ-C2-16 and REQ-D2-03 stay indexed to
  M1.5). Size: 900 changed lines, working set ≈ 50k of 90k; not split. FakeVoyage only, no paid call. No row moved,
  no file renamed. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review of both inserts (fresh-context subagent): 2 blockers, 11 should-fix and 8 nits, all applied except
  the two below. M1.10a:
  - the deadline binds inside the retry chain through a deadline-aware sleeper, and AC-2 tests a mid-chain deadline
    (blocker);
  - a `grew` string output replaces a numeric comparison of outputs;
  - `decide` reads `cache-hit` only, since the bare key prefix-matches partials;
  - the concurrency wording is corrected (one pending run per group), and the recorder dispatches only when no run
    is pending;
  - D-M1.10-1's check is restated by note;
  - the month boundary: the throttle's month scope, the minutes departure from §10.12's assumed 465, and the
    seeding option raised to the operator at GATE-G1;
  - AC-7's single-run branch;
  - `es-eval replay materialize` is pinned as the CI entry, keeping the network test's full assertion;
  - the 10 GB cache cap.

  M3.4a:
  - `_STALE` ages by the newest holder, since the dead job made AC-2 fail (blocker);
  - the precheck is non-counting (`allows` counts refusals), and `read_budget`'s row creation is stated;
  - the stage-bound factory and the estimate are defined;
  - purged holders are accepted whatever their state;
  - the precheck runs per batch and stops at the first refusal;
  - the soft M3.4 dependency is stated;
  - the outage loop is stated in the ADR.

  Kept against the review: the placement after M3.4, not just after GATE-G1 (it avoids reworking the precheck; both
  close at GATE-G2), and month-seeding stays out of scope, as an operator question (it changes ADR-039's
  month-age rule).
- 2026-12-14 · Round 1 · insert `30b_M1.10b__eval-replay-month-seeding.md` (M1.10b, Sequence 30b of 86) after
  GATE-G1 (skipped by the operator) and before M2.1, on the operator's decision (ledger GATE DECISIONS
  2026-12-14T20:41:38Z, gate "ADR-040 seeding": "Yes, seed from last month (Recommended)"). Authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). The chain
  row sits after GATE-G1's row, in chain order, while its sequence 30b sorts before 31 lexically. That follows the
  operator's brief: the decision was taken at GATE-G1, which is skipped and stays on `returnPass`. The reason: the
  copy cache on `main` is keyed by UTC month (§10.12, ADR-039), so a new month starts from nothing. It must re-fetch
  all 1,367 records from the throttled archive, about 30 records a run at the median, and 400 to 900 minutes
  against the 1,800-minute throttle (GATE-G1 readout, addendum 3). Scope:
  - `es-eval replay key` also writes `seed_key` (the previous UTC month), `seed_allowed` (the first 7 days of the
    month) and the month's admission horizon;
  - on `main` only, when the current month's restore matched nothing, a separate seed restore takes the previous
    month's month key, or failing that its newest partial;
  - an allowlist prune keeps only slice records that verify as a fresh fetch would, are unexpired, and whose
    97-day bound is at or after the horizon. The horizon is the next month's first instant + the 7-day window +
    GitHub's 7-day eviction of an unused entry + a margin, so no Actions cache entry holds a copy past its bound.
    Seeding never resets a fetch time;
  - only the missing records are fetched;
  - a computed save decision (`month` | `partial` | `none`) drives `main`-only saves under the current month's
    keys. A seeded run saves a current-month partial even without growth;
  - `decide` reads only the current month's `cache-hit`;
  - pull requests never seed;
  - ADR-042 supersedes in part ADR-039/040's "at most a month old" and the month-boundary consequences;
  - a stop-and-ask on any recorded retention date covering the CI copies (D-M1.9-5's dates cover M1.9's
    build-machine copies at authoring), and on Actions cache retention configured past 7 days.

  Done before 2027-01-01T00:00Z without a month boundary: unit tests of the keys for January dates, the window and
  the horizon, the restore order, the prune, the save decision, and an offline month-boundary simulation (January,
  and a March case that drops December's copies). AC-8, the live read, is the ticket's own DEFERRALS row, closed by
  the first January run on `main` that restores December's copy. **Landing:** the operator lands the PR before
  2027-01-01T00:00Z, before the first January run on `main`. Depends on M1.10a. Owns no requirement id (REQ-D3-21
  and -22 stay indexed to M1.10; REQ-D3-02 and REQ-E1-05 are cited). Size: 1,000 changed lines, working set ≈ 50k
  of 90k; not split. No row moved, no file renamed; `nextTicket` is M1.10b, and `returnPass` (HUMAN-H5, M1.10,
  GATE-G1) and `lastCompleted` are unchanged. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 2 blockers, 7 should-fix and 6 nits, all applied:
  - deliverable 8's retention rule was inverted; a recorded date must now be at or after the horizon (blocker);
  - the prune is an allowlist after `purge()`, so orphan `.bin` and `.tmp` files cannot ride across months in a
    seed that skips materialize (blocker);
  - AC-5 narrows ADR-040's `cache-matched-key` pin and states four cache steps;
  - the landing line: an older first January run saves a January partial and pre-empts the seed;
  - AC-7 accepts a PASS on an exact December hit;
  - the eviction margin is a named constant, the timing is undocumented, and there is a stop-and-ask on longer
    retention; `cache-matched-key` is cited from the action's README;
  - the `seeded` producer is named;
  - the save decision is computed by the tested function, not mirrored in YAML;
  - AC-6 adds a March case that drops copies at the horizon;
  - clock wording, a horizon-failing fixture and a boundary-equality case, "all of them" in February, "warm only
    if the seed is complete", I-6 versus Q-57's bound, `--month` refused with `--github-output`, and a cut order
    for the size budget.
- 2026-12-14 · Round 1 · amend `30b_M1.10b__eval-replay-month-seeding.md` (M1.10b; id, sequence, file and branch
  unchanged) in place, before any code: both attempts stopped before coding, so no executed contract is rewritten. On
  the operator's decision, ledger GATE DECISIONS 2026-12-14T21:56:59Z (M1.10b, "deliverable 4, attempt 2"): "CI
  deletes last month's copies (Recommended)". It supersedes for the horizon the 7-day reading of
  2026-12-14T21:38:06Z ("Keep 7 as a standing rule"). Authored by `decompose-spec mode=extend` scoped to this one
  contract (Phase 3 contract, Phase 4 fresh-context review). The reason: attempt 2 read 24 of the repository's 43
  Actions cache entries unused for more than 7 days, the oldest 11 d 14 h (`docs/build/runs/M1.10b.md`). So
  GitHub's eviction cannot bound how long a seeded entry holds a copy. What changed:
  - deliverable 4: the horizon of month M is the first instant of M+1 + `SEED_WINDOW` (7 d) + `DELETION_CADENCE`
    (1 d, the daily schedule; the deletion job is not throttled) + `DELETION_MARGIN` (2 d). December's horizon is
    2027-01-11, January's 2027-02-11 and March's 2027-04-11. GitHub's eviction is no longer a term. The 21:38:06Z
    rule survives only as a fallback reading, its stop-and-ask on a longer retention setting is retired, and the
    ADR states the residual risk of no run on `main`;
  - deliverable 9 (new): a separate job on `main`. It has `needs` on `eval-replay` and the condition `!cancelled()`,
    not a pull request, `refs/heads/main`. It holds no cache step and installs nothing, and runs a standard-library
    module under `ops/ci/`. It lists `eval-replay-` entries and deletes, by a pure plan:
    - earlier months' entries, once `main` holds the current month key or the seed window has ended (until then it
      keeps only the previous month's seed-readable entry);
    - the current month's superseded partials;
    - late deletions past a horizon, reported as an error.

    Unparseable or future-month keys on `main` fail the job. Only `main`'s entries decide what is kept. The plan is
    recomputed from the live list on every run, so a failed or skipped deletion is retried. Stop-and-ask if the
    cache-deletion API cannot be called with the job's `GITHUB_TOKEN`;
  - deliverable 10 (new): `actions: write` is held at job level by that job alone, with an exact condition, the key
    passed only through `env`, no `secrets.` or `vars.`, and no `pull_request_target`, `workflow_run` or
    `workflow_call` trigger. It is pinned by a workflow lint over every workflow, and the ADR states the trust
    boundary;
  - the ACs:
    - AC-1, AC-3 and AC-6 take the new dates;
    - AC-9 (new): the deletion plan at December, January and March instants, including other refs, a late deletion
      and a fake transport;
    - AC-10 (new): the permission lint;
    - AC-8 adds the deletion read: December's entries gone before 2027-01-11. Its pre-January proxy is the first
      run on `main` deleting December's superseded partials with the token;
  - size: 1,600 lines, ≈ 72k of 90k; not split.

  Landing deadline unchanged: before 2027-01-01T00:00Z, ahead of the scheduled run at 04:53 UTC. `nextTicket` stays
  M1.10b (it re-runs from the amended contract). M1.10b's RETURN PASS row is closed, and `returnPass` reads HUMAN-H5,
  M1.10, GATE-G1. The chain row's scope is updated to match. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 1 blocker, 5 should-fix and 4 nits, all applied. Every date was
  re-computed and found correct.
  - the plan decided "complete" and "newest" from every ref, so a pull request's planted entry could delete `main`'s
    seed. Now only `main`'s entries decide (blocker);
  - "never silent" was narrowed to "visible at the next run on `main`", with the no-run risk stated;
  - future-month keys are handled;
  - the untrusted key input is pinned to `env` and validated, the condition is an exact string, and `workflow_call`
    is forbidden;
  - this manifest line and the chain row were added;
  - the size budget rose from 1,400 to 1,600;
  - the refill timing was corrected to two to three months, and AC-6's March fixture now uses fetch times from
    2026-12-04;
  - a landing after the horizon, and AC-8's proxy when nothing is superseded, are covered;
  - the trust-boundary limit of a same-repository pull request is stated.
- 2026-12-15 · Round 1 · amend `36a_M3.4a__re-enqueue-dead-embed-backlog.md` (M3.4a; id, sequence, file and branch
  unchanged) in place, before any code: the first run stopped on the contract's own stop-and-ask, so no executed
  contract is rewritten. On the operator's decision, ledger GATE DECISIONS 2026-12-15T07:30:03Z (M3.4a, "contract
  stop-and-ask"): "Yes, except cancelled (Recommended)". Authored by `decompose-spec mode=extend` scoped to this one
  contract (Phase 3 contract, Phase 4 fresh-context review). The reason: real paths leave a document that needs a
  vector behind a `failed`, `succeeded` or `cancelled` job (`docs/build/runs/M3.4a.md`). What changed:
  - deliverable 1: the newest surviving holder's state decides. `dead` and `succeeded` are replaced at the next
    sweep, `failed` once at least one hour has passed since it failed, `cancelled` never; a purged holder as before.
    The stop-and-ask on these states is retired;
  - deliverable 4: the documents left behind a `cancelled` job are counted and logged at each sweep;
  - deliverable 5: the ADR also records the rule per state, the refused-key loop (about one refused call an hour a
    batch) and the lexical-only consequence below;
  - AC-7 to AC-10 (new): one for `succeeded`, `failed` and `cancelled` each, and one that `dead` and purged are
    unchanged;
  - size: 1,050 lines, ≈ 55k of 90k; not split.

  Unchanged: the budget and opt-out precheck, the M3.4 settings it reads, the age rule (deliverable 1a), the
  idempotence rule, and D-M1.5-1's how-to-verify. The wider scope closes D-M1.5-1 as before (closing seam GATE-G2).

  **For the operator, not decided here.** Each new job restarts the 6-hour age (deliverable 1a, kept as the brief
  asks). So while a Voyage outage or a refused key lasts, a `pending` document that keeps getting new jobs is not
  published for keyword search, where today it is after 6 hours. M3.4a builds the rule as written and opens a
  deferral row asking whether the age should run on across replacements (trigger GATE-G2, before anything is
  deployed).

  `nextTicket` stays M3.4a (it re-runs from the amended contract). M3.4a's RETURN PASS row is closed, and
  `returnPass` reads HUMAN-H5, M1.10, GATE-G1. The chain row's scope is updated to match. Dispatch: headless,
  Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 0 blockers, 6 should-fix and 3 nits, all applied:
  - AC-3 and AC-10 except M1.9a's orphans, whose clause has no precheck;
  - no second live job rests on the clause's own predicate and the ingest clock, since `enqueue_embed` checks only
    the first document's key;
  - the estimates add up across one sweep's batches, with a two-batch case in AC-5;
  - the timing of a job's death in an outage is corrected to 1 to 1.5 hours or more;
  - `FakeVoyage` gains a `VoyageError` fault;
  - this line and the chain row were added;
  - the `cancelled` set is explicit, the backfill consequence is stated, and the new deferral row says what it
    withholds.
- 2026-12-15 · Round 1 · insert `36b_M3.4b__resume-interrupted-archive-reads.md` (M3.4b, Sequence 36b of 86) after
  M3.4a and before M3.5, on the operator's decision (ledger GATE DECISIONS 2026-12-15T07:42:24Z, GATE-G1 / D-M1.4-1:
  "Insert a fix ticket next (Recommended)"). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3
  contract, Phase 4 fresh-context review). The reason: two `nightly` runs on `main` (49463961954, 49488268838) failed
  because the archive closed a connection inside a body and the reader threw away what it held (OPEN FINDINGS,
  2026-12-15). Scope:
  - a body that breaks is resumed by one ranged `GET` for the missing bytes, in single-record reads and in segments;
  - the first answer's strong `ETag` and total length pin the object. A changed object is `ObjectChangedError`, and a
    read that cannot be pinned is not resumed;
  - 503s, timeouts and broken bodies of one read share one count of §4.3's 8 tries. Spent on a broken body, the read
    raises `ReadInterruptedError` as before;
  - the digest check, the 503 handling of an unbroken read, `eval-replay`, `nightly.yml` and the known-item test are
    unchanged.

  The spec reading it rests on (the ticket's ADR records it; no spec row changes): §4.4 rules out parallel ranges, and
  §4.3 fixes the rate, one file stream in steady state and 8 tries. The broken response is closed before the rest is
  asked for, so a resume is the same read continued, with one range in flight, and a broken body counts as a failed
  try in §4.3's "Backoff" row.

  **D-M1.4-1** stays OPEN and scoped to GATE-G1. The first green `nightly` on `main` after the PR lands closes it
  (AC-9). The insert's brief allows the recorder one dispatch of `nightly` on `main` after landing for that read, under
  the same decision; otherwise the schedule (04:23 UTC) serves. A red run is not dispatched again without the
  operator's words.

  Forks from the chain tip (M3.4a's branch once M3.4a closes); it depends on M3.4a for chain order only. Owns no
  requirement id (REQ-C3-02 and REQ-C3-03 stay indexed to M0.5, REQ-C2-04 to M1.4). Size: 600 changed lines, working
  set ≈ 40k of 90k; not split. No row moved, no file renamed; `nextTicket` (M3.4a), `lastCompleted` and `returnPass`
  (HUMAN-H5, M1.10, GATE-G1) are unchanged. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 0 blockers, 7 should-fix and 6 nits, all applied:
  - the body closes its last response on every exit, so a corrupt scan or the next segment never overlaps it;
  - `resume_offset` after a spent segment is the last record the reader finished (warcio reads ahead), tested on a
    fixture over 16 KiB;
  - the converted M0.5 test states the drops that do spend 8 tries;
  - a wrong continuation fails the digest check or the parser, and is never cached;
  - the validator rule covers a continuation with no `ETag` or no numeric total, and a clamped range;
  - the single dispatch cites the insert's brief, and D-M1.4-1's check is restated by note, since the first run it
    names was red;
  - fakes and the sleeper are named, the resume log line is tested, the wait in `fetch_missing` and the job's
    15-minute limit are stated, and this line and the chain row were added.
- 2026-12-15 · Round 1 · insert `36c_M3.4c__test-job-within-budget.md` (M3.4c, Sequence 36c of 86) after M3.4b and
  before M3.5, on the operator's decision (ledger GATE DECISIONS 2026-12-15T12:09:24Z, M3.4b / REQ-E1-09: "Insert a
  fix ticket next (Recommended)"). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3 contract,
  Phase 4 fresh-context review). The reason: the `test` job's median is 11.17 min (`ops/ci/ci_median.py`, read
  2026-12-15T12:23:31Z) against §11.6's 8, and two runs met the 15-minute timeout (OPEN FINDINGS, 2026-12-15). Scope:
  - `pytest-xdist`, hash-locked, in `make pytest` and `make contract`; `make canary` and `make migrations` stay serial;
  - the Postgres layer isolated per worker: one template each, no sweep of a live run's templates, and migrations one
    at a time, because 0002 and 0003 alter a cluster-wide role;
  - the public-safety scan made faster with equal findings: the job runs it three times;
  - a committed check that the job's steps collect exactly the default selection, and a before and after comparison;
  - no test removed, skipped, deselected or loosened. Edits to existing tests: fixed ids for four parameters that hold
    a random key, one narrowing predicate in two `pg_locks` probes, and a lock in one fixture.

  The spec reading it rests on (the ticket's ADR records it; no spec row changes): §11.4.2 itself adds `pytest-xdist`
  "with one template per worker" once the database layer passes 3 minutes in CI, and it now takes 4.5 to 5. The job is
  not split: §11.6 has one `test` job, and its branch-protection rule rests on the one required check of that name.

  **Live read.** REQ-E1-09's median needs 10 runs after landing, so the run opens D-M3.4c-1 (GATE-G2). Before closing
  it must show a median of at most 6.0 min over 5 runs of its own pull request, or stop and ask.

  **For the operator, not decided here.** §11.6 says 2-core runners and counts minutes against about 2,000 included.
  The repository is public since 2026-12-08; GitHub documents 4 vCPUs and free standard minutes for public
  repositories. The contract measures the runner and changes neither sentence.

  Forks from the chain tip (M3.4b's branch); it depends on M3.4b for chain order only. M3.5 now forks from M3.4c's
  branch (row 37). Owns no requirement id (REQ-E1-09 stays indexed to M0.1, REQ-E1-04 to M0.2). Size: 900 changed
  lines, working set ≈ 51k of 90k; not split. No row moved, no file renamed; `nextTicket` becomes M3.4c;
  `lastCompleted`, `chainTip` and `returnPass` (HUMAN-H5, M1.10, GATE-G1) are unchanged. Dispatch: headless, Opus 5.5,
  1M, effort high.

  Phase-4 review (fresh-context subagent): 2 blockers, 13 should-fix and 4 nits, all applied:
  - blockers: the S1 tests migrate databases of their own and need the lock too; two `pg_locks` probes read the whole
    server and get one predicate each, which AC-4 now allows;
  - the selection check does not trust `addopts`, covers `collect_ignore`, never writes a canary report, and compares
    two refs; a crashed worker ends the run;
  - reporting tells a worker by pytest's `config`, since subprocesses inherit the environment variable; tests that
    sweep share one file; the lock is proved by a wait, not by a race;
  - the readers of `pg_stat_statements` are listed and its size is expected to rise; ports and paths are listed with
    their isolation;
  - the scan's target, its line separators and where a process pool may run are stated; `ci_median.py` can leave a run
    out by id; more files with tight clocks are named; local comparisons run with `CI=1`;
  - the check's cost, the meaning of `auto`, the recipe that prints `nproc`, and this line.
- 2026-12-22 · Round 1 · insert `44a_M3.4d__embed-age-from-first-job.md` (M3.4d, Sequence 44a of 86) after GATE-G2
  and before M4a.1, on the operator's decision (ledger GATE DECISIONS 2026-12-22T04:15:13Z, GATE-G2 / D-M3.4a-1: "Run
  from the first job (Recommended)"; the option read: matches the spec's aim of letting search work through an
  embedding outage; a small fix ticket with a test, inserted before M4c deploys anything). Authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). Scope:
  - `_STALE` ages a `pending` document by the first job of its run: the newest surviving `cancelled` `embed` job that
    lists it, else the oldest surviving one, read from `jobs` as stored (no migration); today it is the newest job
    (ADR-048 decision 9), so each replacement restarted the 6-hour age;
  - every other rule of M3.4a stays: which finished jobs are replaced and when, `cancelled` left alone, the
    non-counting precheck (a refusing budget or an unset opt-out enqueues nothing), the clause order and
    `embed_backlog_enqueued` with its warning;
  - D-M3.4a-1's two tests (published lexical-only 6 hours after the first job while every job is younger; a document
    whose old job is past 6 hours is published and still gets its new job in the same sweep), the run's boundaries,
    the one M3.4a test that pinned the restart converted in its own commit (BM-TEST-01), ADR-060 superseding ADR-048
    decision 9, D-M3.4a-1 to DONE with the PR.

  The spec reading it rests on: §3.5.1 clarified as Q-107 (spec v1.6, wording only; § Spec amendments applied, the
  2026-12-22 line), approved by the same GATE DECISIONS row. The planner's reading, written into §3.5.1 and Q-107: a
  job ingest enqueues when a recapture rewrites a document's text continues the run like the sweep's replacement (the
  stored rows cannot tell them apart, and a recapture during an outage must not restart the age either), and only the
  operator's cancel of a job starts a new run, so M3.4a's AC-9 (`test_cancelled_is_never_replaced_until_its_purge`)
  stands unchanged. No other spec rule conflicts: §4.12's "Voyage down or over budget" row already reads
  "lexical-only after 6 h".

  Forks from the chain tip (`build/m3.9-answer-evaluation-run`, merged into `main`); depends on M3.4a for its code and
  on GATE-G2 for chain order. M4a.1 now forks from M3.4d's branch, `build/m3.4d-embed-age-from-first-job` (row 45). Owns
  no requirement id (REQ-C3-15 and REQ-C2-16 stay indexed to M1.5). Size: 400 changed lines, working set ≈ 35k of 90k;
  not split. FakeVoyage only, no paid call. No row moved, no file renamed; `nextTicket` becomes M3.4d; `lastCompleted`,
  `chainTip`, `returnPass` and `pauseRequested` are unchanged. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 1 blocker, 5 should-fix and 5 nits, all applied:
  - blocker: the first draft walked back from the newest job through `dead`, `failed` and `succeeded` jobs, so a newest
    `cancelled` job inherited an older `dead` job's age and M3.4a's cancelled test failed; the rule became "the newest
    `cancelled` job, else the oldest", and AC-3 covers both cancelled cases;
  - the recapture reading was beyond the first Q-107 text; the uncommitted amendment was widened through the protocol
    and the reading is named for the operator;
  - AC-1's self-contradiction (the run longer than 6 hours, each job younger) restated; its `dead` job made by helper,
    since `max_attempts` makes a real one slow; the purged-first-job case built by deleting that job alone; the speed
    clause made checkable on ADR-048's 20,000-document case;
  - Load gains `write.py`'s recapture path, `enqueue_embed` and `test_merge_and_embed.py`; the states-table row reads
    "the first embed job of its run"; Appendix D's S-142 amended; ADR-060 states that the rule reads current states
    (an older live job is in the run); AC-3 parametrised to stay in the size budget.
- 2026-12-23 · Round 1 · insert `59a_M4c.2a__test-and-images-jobs-within-budget.md` (M4c.2a, Sequence 59a of 86) after
  M4c.2 and before M4c.3a, on the operator's decision (ledger GATE DECISIONS 2026-12-23T01:28:07Z, M4c.2 / REQ-E1-09
  `images`: "Insert a fix ticket next (Recommended)"). The recorder's reading of the same row adds the `test` job.
  Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review).
  The reason:
  - PR #62's `images` job met its 15-minute timeout twice in its serial `pytest tests/db` step. Over the 22 green
    runs since 2026-12-22T06:52Z the job's median is 13.3 min, and the step takes 478 to 822 s.
  - The `test` median is 11.53 min over the 10 newest runs (`ops/ci/ci_median.py`, read 2026-12-23T01:33:54Z), against
    §11.6's 8.

  Scope:
  - `images`' db step on workers. The options sit inline in `images.yml`, with a fixed count measured for the built
    db, which allows 50 connections. The files that read counts from `pg_stat_statements` run after the others, on no
    worker. The built db keeps its own configuration;
  - `test`: what grew since M3.4c, measured on the runner by step and by file, and fixed by M3.4c's family of means.
    At authoring, pytest went from 225 to 345 s at the median, contract from 37 to 108, canary from 10 to 24, and mypy
    from 15 to 46–62 since M4c.1 brought in `pulumi_gcp`. The means are the count, the hand-out mode and order, files
    run alone, work outside a test's own inputs made cheaper, and a mypy cache under stated conditions;
  - the selection check extended to `images`, additively; `ci_median.py` reads either job; an `images` frame test;
    three existing pins converted in their own commits if their decisions change;
  - no test removed, skipped, deselected or loosened, and `images`' id set identical. `timeout-minutes: 15`, the check
    names, the docs-only skip and the public-safety lint's place stay as they are.

  The spec reading it rests on (the ticket's ADR records it; no spec row changes):
  - §11.4.2 says `pytest-xdist` "joins with one template per worker" once the database layer passes 3 minutes in CI.
    That covers `images`' step, at 8 to 14 min, as it covered `test`.
  - §11.4.2 (O1) has `images` test the built db, so its configuration stays: no `-c` option and no second server.
  - The "Clones" bullet of §11.4.2 (durability off) is the spec-backed option offered at AC-8's stop. The ticket does
    not take it.

  **Targets.** Live reads become D-M4c.2a-1 and D-M4c.2a-2 (GATE-G3).
  - `test`: a median of at most 6.0 min over 5 runs before landing (M3.4c's bound), and at most 8 live (REQ-E1-09).
  - `images`: at most 6.0 before landing and 7.5 live, half the timeout (the operator's "comfortably under 15"; the 22
    runs spread 1.66 from fastest to slowest). It is reported against §11.6's "≤ 5 min" row, which no requirement's
    acceptance reads.
  - The run also closes D-M3.4c-1, whose own read passes: 6.19 min over the first 10 runs after PR #44.

  **For the operator, not decided here.**
  - §11.6's 5-minute `images` budget was not met on 2026-12-15 (462 and 533 s) or since.
  - "Comfortably under 15" is read as 7.5.
  - "Identical" is read per job, as M3.4c's AC-1 read it: `images`' id set is identical, and `test`'s gains only the
    unit tests this ticket adds, each listed.

  Forks from M4c.2's branch, `build/m4c.2-budget-capper`, the chain tip once M4c.2 is closed. It depends on M4c.2 for
  chain order only. M4c.3a now forks from M4c.2a's branch, `build/m4c.2a-test-and-images-jobs-within-budget` (row 60).
  Owns no requirement id (REQ-E1-09 stays indexed to M0.1, REQ-E1-04 to M0.2). Size: 900 changed lines, working set
  ≈ 67k of 90k; not split.

  No row moved and no file renamed. `nextTicket` stays M4c.2 for its done closeout. After it the next row in table
  order is M4c.2a, not M4c.3a as M4c.2's run ledger § CI lists. `lastCompleted`, `chainTip`, `returnPass`,
  `blockedOn` and `pauseRequested` are unchanged. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 1 blocker, 16 should-fix and 7 nits, all applied:
  - **blocker:** AC-5 asked that no `es_tpl_*` database be left, but the harness keeps the current digest's templates
    by design (ADR-050 decision 5);
  - **pins and readers:**
    - the selection check's existing API and its tests pin its shapes, so the images side is additive;
    - `test_the_poller_s_file_runs_on_no_worker` and the `--dist` assertions are named conversions;
    - `test_leaks.py` and `test_query_text_stores.py` read the statement store, and every counting reader runs alone,
      as a rule;
  - **the images step:**
    - AC-1 contradicted itself on where new tests go, and "step" now means a CI step;
    - the options are inline, since `images`' path filter does not include the `Makefile` and the built db may need
      another count;
    - §11.4.2's Clones bullet is addressed, and AC-3's local setup includes the migrate step;
  - **numbers and the `test` half:**
    - the `images` numbers are recomputed over all 22 green runs, and the 25% arithmetic and the "twice the median"
      reason corrected;
    - "eleven" targets corrected to twelve;
    - fixture scope kept out of "work made cheaper", with a feasibility note and a pre-drafted AC-7 question;
    - `images` comes first, and a stop on `test` never holds back a met AC-8;
  - **the rest:**
    - the mypy cache's exact condition, and the 10 GB cache quota (4.08 GB in use);
    - an `images` frame test that pins only what M4c.4b will not change;
    - D-M4c.2a-2's wording, events and owner;
    - a Load list that greps the server-state files;
    - the reason inner sessions load xdist, the I-1 gloss, `ops/capper`, the ADR index and the "started again" clause.
- 2026-12-23 — amendment to M4c.2a (59a), operator decision GATE DECISIONS 2026-12-23T03:37:08Z ("Temporary 20-min limit in #62 (Recommended)"): M4c.2's PR #62 raises the `images` job's `timeout-minutes` from 15 to 20 as a temporary unblock, because the serial DB step timed out at 15 in 3 of 4 runs and M4c.2a can only land after M4c.2. M4c.2a's constraint "`timeout-minutes: 15` unchanged on both jobs" reads instead: `test` stays 15; `images` is restored from 20 to 15 by M4c.2a, and its acceptance checks `images.yml` at 15. No test changes.
- 2026-12-24 · Round 1 · insert `67a_M4c.9a__first-pulumi-up-from-the-repository.md` (M4c.9a, Sequence 67a of 86)
  after M4c.9 and before HUMAN-H11, on the orchestrator's findings at HUMAN-H18's first live `pulumi preview` and
  `pulumi up` (2026-12-24), performed under the operator's delegation (ledger GATE DECISIONS 2026-12-24T04:17:36Z,
  "just do this all for me"). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3 contract,
  Phase 4 fresh-context review). The reason, three facts:
  - GCP refuses the account ids `es-vm` and `es-ci` (6 to 30 characters), which M4c.1's mocks could not see. The
    live stack holds `es-vm-sa` and `es-ci-sa`, so the ticket uses exactly those (Q-108, spec v1.7; § Spec amendments
    applied, 2026-12-24);
  - `toolchain: pip` fails on the uv venv, which has no pip;
  - the first `pulumi up` needed `cloudbilling.googleapis.com` enabled by hand, and the import line needs
    `--provider`.

  Forks from M4c.9's branch, `build/m4c.9-launch-readiness-code-on-fixtures` (the chain tip). Branch
  `build/m4c.9a-first-pulumi-up-from-the-repository`. HUMAN-H18 now depends on M4c.9a (its marker and § Human
  prerequisites). Owns no requirement id (REQ-D1-01 and REQ-D1-17 stay indexed to M4c.1). Size: 400 changed lines,
  working set ≈ 42k of 90k; not split. Its one live act is a read-only, filtered `pulumi preview --stack prod`.

  No row moved and no file renamed. `nextTicket` → M4c.9a, then HUMAN-H18; HUMAN-H11, H12 and H15 stay on RETURN
  PASS. `lastCompleted`, `chainTip`, `returnPass`, `blockedOn` and `pauseRequested` are unchanged. Dispatch: headless,
  Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent): 2 blockers, 4 should-fix and 5 nits, all applied:
  - **blockers:**
    - `pulumi import --provider` names a provider already in state, so the first-run sequence (how `es-gcp` entered
      state) is a stop-and-ask input from the orchestrator, never reconstructed by a live write;
    - the workflow test reads the expected account id from the program under the mocks, so an `iam.py`-only revert
      fails it;
  - **should-fix:**
    - `test_infra_vm.py`'s `es-vm@` pin is named, and the IAP and OS Login keys that name the instance are kept
      (the conversion trap);
    - the preview is read only through a `jq` filter, because its JSON carries the project id, the billing account
      and the alert address;
    - the backend is accepted from the current login when `pulumi stack ls` lists `prod`, without printing the URL;
    - the readout addendum ends with a `## Signature (continued)` heading;
  - **nits:** "any op other than `same`"; a preview lock means stop-and-ask; AC-3's wording; nine required keys plus
    two optional; `__main__.py`'s docstring; `uv lock` adds only pip; never `pulumi install`.
- 2026-12-24 · Round 1 · insert `67b_M4c.9b__release-push-finds-its-digest.md` (M4c.9b, Sequence 67b of 86) after
  M4c.9a and before HUMAN-H11, on the failed `images` run 51530027098 on `main` @ 5893fd5 (PR #81's merge), found at
  HUMAN-H18, which the orchestrator performs under the operator's delegation (ledger GATE DECISIONS
  2026-12-24T04:17:36Z, "just do this all for me"). Authored by `decompose-spec mode=extend` scoped to this insert
  (Phase 3 contract, Phase 4 fresh-context review). The reason: `ops/ci/release.py` pushed `<registry>/app:main`, then
  inspected the untagged `<registry>/app`, which Docker reads as `:latest` ("No such image"). So `db` was never pushed,
  no `release.json` exists, and H18 item 3 has no release to deploy. `tests/unit/test_ci_deploy.py` pins the untagged
  argv, and its fake answers any inspect.

  Forks from M4c.9a's branch, `build/m4c.9a-first-pulumi-up-from-the-repository` (the chain tip). Branch
  `build/m4c.9b-release-push-finds-its-digest`. HUMAN-H18 now depends on M4c.9b (its marker and § Human
  prerequisites). Commit 5893fd5 can never deploy, because a re-run runs the same code. H18's first `deploy.yml` takes
  M4c.9b's merge or a later commit. No spec amendment: §9.9 **Build** and REQ-D1-18 are unchanged, and only how the
  script learns the digest changes. The live read is D-M4c.9b-1 unless observable at close.

  Phase-4 review (fresh context): 2 blockers, 5 should-fix, 3 nits.
  - **blockers:**
    - the "existing refusals" had no tests, so the contract now asks for a new parametrized refusal test;
    - the Load anchors (this row, this line, the OPEN FINDINGS row) did not exist yet; they land in this same commit;
  - **should-fix:**
    - `digest_of(run, repository, tag)`, filtered on the untagged repository, and the fake keyed on the reference with
      its tag stripped;
    - the containerd image store: `RepoDigests` can name a tagged image before any push, so the push's own digest
      line is required and must equal the inspect's (exactly one line; absent or several fails). The script logs
      Docker's version and driver, and the PR's own `images` check is not evidence, because `release.py` never runs
      on a pull request;
    - the audit gains `es-stack`, an index's child manifests against the cleanup policy, and the Compose test's
      `{{.Id}}` (one digest kind against another);
    - no `gcloud` call of any kind against the project; read-only `gh run view` of the failed run only;
  - **nits:** AC-5 calls `digest_of` directly (`push()` refuses `localhost`); the cleanup policy's `keep-tagged`
    covers `applied-` only; the ADR amends ADR-077 decision 9 by addition, and a quoted error has its host elided.
- 2026-12-25 · Round 1 · insert `67c_M4c.9c__the-deployer-can-reach-the-vm.md` (M4c.9c, Sequence 67c of 86) after
  M4c.9b and before HUMAN-H11. The trigger: `deploy.yml` run 51837972478 on `main` @ f6e165b (PR #82's merge), action
  `deploy`, started 2026-12-25T19:40:45Z by the orchestrator under the operator's delegation (ledger GATE DECISIONS
  2026-12-24T04:17:36Z, "just do this all for me"), failed at step 2. `gcloud compute ssh es-vm --tunnel-through-iap`
  as `es-deployer@` reads the project, and gcloud answered "Required 'compute.projects.get' permission for
  'projects/…'". Step 1 had read the release. Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3
  contract, Phase 4 fresh-context review).

  The choice is option (b), with (a) refused, both weighed in the contract's § Notes and owed to ADR-084:
  - **(b):** `ops/ci/deploy.py` imports a run-scoped OS Login key with a 150-minute TTL (`gcloud compute os-login
    ssh-keys add --account`), logs in with plain `ssh` through a `start-iap-tunnel` ProxyCommand, and removes the key
    in `finally`. No IAM, metadata, spec or live change.
  - **(a) refused:** `compute.projects.get` at project scope. Read against Cloud SDK 594.0.1's source, it stops one
    call later. The federated `external_account` credential makes gcloud treat the account as a third-party user, and
    with `core/account` unset it crashes on `quote(None)`. Setting the account leads to an OS Login certificate path
    never used here.

  The contract also audits every cloud call on the deploy and rollback paths against `es-deployer@`'s grants. It adds
  a permission-model test over the program under mocks that fails on the old call, and stateful fakes in the unit and
  Compose tests.

  Forks from M4c.9b's branch, `build/m4c.9b-release-push-finds-its-digest` (the chain tip). Branch
  `build/m4c.9c-the-deployer-can-reach-the-vm`. HUMAN-H18 now depends on M4c.9c (its marker and § Human
  prerequisites). Owns no requirement id; it cites REQ-D1-19 and REQ-D1-17. No spec amendment: Part 09's
  `es-deployer@` row and §9.9 step 3 hold verbatim. Size: 550 changed lines, working set ≈ 48k of 90k; not split. The
  live read is D-M4c.9c-1 unless observable at close. No row moved and no file renamed. `nextTicket` → M4c.9c, then
  HUMAN-H18. `lastCompleted`, `chainTip` and `returnPass` are unchanged. Dispatch: headless, Opus 5.5, 1M, effort
  high.

  Phase-4 review (fresh-context subagent, which re-read the SDK source): 2 blockers, 10 should-fix and 11 nits, all
  applied.
  - **blockers:**
    - the contract's own text carried a service-account email the public lint refuses; it now writes `<project>` and
      warns the worker;
    - the Load anchors (this line, the OPEN FINDINGS row) did not exist yet; they land in this same commit;
  - **should-fix:**
    - the permission model's scope rule: a binding covers its resource and descendants, never a parent;
    - conditions modelled per resource and symbolic resource names;
    - the `ssh` row carries the tunnel's and the guest's needs, and no-IAM rows are explicit;
    - four facts corrected:
      - `iap.tunnelResourceAccessor` has no `compute.instances.get`;
      - GA `start-iap-tunnel` with `--zone` reads nothing before connecting;
      - `gcloud compute ssh` under this credential signs a certificate and imports no key;
      - setting the account does not change the branch;
    - the import's acceptance with `projectId` listed as live-unverified, with a triage line, and a row for the
      removal;
    - the key's life inside `Deployer.deploy`, behind a keyword seam;
    - a pinned import log line;
    - AC-8's sudo-rule precondition (H18 item 2) and triage;
    - stateful fakes plus four more mutations: `--ttl 0`, `--key-file` on the private key, the removal moved before
      step 3, and a hard-coded login;
    - the `UserKnownHostsFile` mutation's real reason;
    - the guest's metadata `nft` rule listed;
  - **nits:**
    - TTL wording, and removal as best effort;
    - the options `-n`, `-F none`, `ConnectTimeout` and `LogLevel`;
    - eliding the login name from the home-directory line;
    - step 2's non-JSON answer failing the step, not raising;
    - the private-key wording;
    - exact `Fake.fail` prefixes;
    - pinned role subsets as a dated assumption;
    - the POSIX-account choice rules;
    - the env-block wording and `ssh-keygen -C es-deploy`;
    - the version line moved before step 1.
- 2026-12-26 · Round 1 · insert `67d_M4c.9d__the-probe-reads-the-whole-issuer.md` (M4c.9d, Sequence 67d of 86) after
  M4c.9c and before HUMAN-H11. The trigger: at HUMAN-H18 item 4 (2026-12-26T17:10Z), after `deploy.yml` run
  51980005350 on `main` @ 597ee3b applied the first release, `sudo es-probe` on `es-vm` printed checks 1 and 3–9 `pass`
  and check 2 `tls` fail: `issuer "Let's Encrypt", not "(STAGING) Let's Encrypt"`. The proxy runs with the staging
  `ES_ACME_DIR`, Caddy obtained the certificate from `acme-staging-v02.api.letsencrypt.org-directory`, and the served
  issuer is `C=US, O=Let's Encrypt, CN=(STAGING) Artificial Amaranth YE1`. Let's Encrypt's current staging hierarchy
  puts the marker in the common name; `probe.py` compares the organisation alone (`ISSUER`, `check_2`, `parse_x509`).
  H18 is performed by the orchestrator under the operator's delegation (ledger GATE DECISIONS 2026-12-24T04:17:36Z).
  Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review).

  The decision the contract owns: the issuer read whole. `parse_x509` keeps every issuer attribute; a `(STAGING)`
  marker in any attribute means staging, with organisation `Let's Encrypt` once a leading marker is removed;
  production needs organisation `Let's Encrypt` and no marker anywhere, its root proved by the verified handshake (no
  served-chain parsing). The expectation stays driven by `ES_ACME_DIR`, read as Compose reads `/etc/es/host.env`.
  Check 2's detail names the issuer's organisation and common name, on a pass as on a fail. Swapping the organisation
  string alone was refused: it would make both expectations accept the same issuer.

  The contract also asks for: the pinned tests converted in their own commit (green on the old rule), recorded
  `openssl` output for the current staging, an older staging and a production chain, the rule by table, six mutation
  checks (among them the old organisation-only rule, which lets a staging certificate pass the production
  expectation), an audit of every place that tells staging from production, and ADR-085, amending ADR-077 decision 13
  by addition. The planner's audit pre-read lists one gap outside the probe: `es_host.ops_check`'s certificate reading
  takes the soonest end over every issuer directory of the store, so after the production switch the stale staging
  certificate would raise `cert-days-left` about ten days before it expires; routed by the worker (OPEN FINDINGS,
  owner M4c.10 or a later insert), not changed here.

  Forks from M4c.9c's branch, `build/m4c.9c-the-deployer-can-reach-the-vm` (the chain tip). Branch
  `build/m4c.9d-the-probe-reads-the-whole-issuer`. HUMAN-H18 now depends on M4c.9d (its marker and § Human
  prerequisites). Owns no requirement id; it cites REQ-D1-16 and REQ-F1-04. No spec amendment: Part 09 §9.3 and §9.9
  name no issuer organisation or common name string. Size: 350 changed lines, working set ≈ 35k of 90k; not split.
  The live read (a `deploy.yml` deploy at the merge or later, RB-10 step 2, then `sudo es-probe` passing check 2 on
  the staging certificate; es-deploy's step 8 only compares host files) is D-M4c.9d-1 unless observable at close. No
  row moved and no file renamed. `nextTicket` → M4c.9d, then HUMAN-H18. `lastCompleted`, `chainTip` and `returnPass`
  are unchanged. Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent, which re-read Let's Encrypt's pages and ran the public lint): 2 blockers,
  9 should-fix and 9 nits, all applied.
  - **blockers:**
    - the conversion commit could not be green if it also moved the good reading to the current staging chain; it now
      changes only `CertInfo`'s shape on the old rule, and the next commit brings the rule and the new fixture;
    - the Load anchors (this line, the OPEN FINDINGS row, the PHASE LOG entry) did not exist yet; they land in this
      same commit;
  - **should-fix:**
    - a mutation check named the wrong failing test (the marker read from the common name only); it now names the
      `organizationalUnitName` row and a staging row with an unmarked common name;
    - a permanent lower-case marker row, and the organisation's leading marker matched case-insensitively;
    - five `ES_ACME_DIR` cases, the empty value among them;
    - `/etc/es/host.env` read as Compose's `--env-file` reads it (duplicates, both quotes, a trailing comment), or
      the point listed;
    - the test certificates' SAN is the test host, never the live name, and no live PEM is pasted;
    - a test that an indented attribute outside the issuer block is not read as the issuer's, and the block's end;
    - separate inputs for the two `ValueError`s;
    - the spec stop-and-ask narrowed to an issuer attribute string or `(STAGING)`, since "Let's Encrypt" as the CA's
      name is in §9.3 and §9.9;
    - the audit grep gains `let's encrypt`, and the pre-read gains `adapt-acme.json`, `es-stack` and the runbook
      README;
  - **nits:**
    - the privacy rule cited from § Operating rules, not K13;
    - "pure function" corrected (it reads a file);
    - AC-7's `ES_ACME_DIR` states and its JSON-escaped detail;
    - the served-chain check left out for scope only (the VM's `debian-13` has Python 3.13), and the production
      default chain's cross-signs recorded;
    - the OpenSSL fixtures preferably on `debian:trixie-slim`;
    - multi-valued RDNs kept as one attribute;
    - D-M4c.9d-1's form (`withholds:`, the proxy now);
    - "an ACME endpoint" in the gate words;
    - the working set re-estimated (≈ 35k).
- 2026-12-28 · Round 1 · insert `72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md` (M4c.10a, Sequence 72a of 86)
  after M4c.10 and before HUMAN-H19. The trigger: M4c.10's first RB-5 drill printed `drill.result` `fail`, failed `db`,
  in 0.381 s (2026-12-28T17:16:56Z). On `es-drill`, `es-stack start` asked the registry for the release's `db` image by
  digest with no credentials and was refused ("Unauthenticated request"; D-M4c.10-1). es-vm holds its images only
  because `es-deploy` step 2 logs in. The operator chose the insert and one drill (GATE DECISIONS 2026-12-28T17:53:24Z,
  three rows; RETURN PASS 2026-12-28T17:46:34Z). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3
  contract, Phase 4 fresh-context review).

  The decision the contract owns: one shared `es_host` image helper, es-deploy step 2's login (the VM's metadata
  token, a docker configuration under `/run`, removed at the end).
  - It is present-or-pulled from `release.env`: no token and no connection while both images are present, so es-vm's
    boot keeps no registry dependency.
  - `es-stack start` calls it first, `es-drill` calls it as a timed `images` step, and RB-4 step 5 and RB-5's real
    cold path step 3 call it before their raw `compose`. RB-2's `compose@<sha>` and RB-9's rehearsal are audited.
  - No new IAM: es-vm@ reads the `es` repository, the drill VM runs as es-vm@, and the subnet has Private Google
    Access.

  The contract also carries M4c.10's fixable findings:
  - `predeploy-*` with `--storage-location us-central1`, and RB-9 step 4 (D-M4c.10-9);
  - every Python host entry inserts `/opt/es/host/lib` (D-M4c.10-8);
  - `cert-days-left` reads only the `ES_ACME_DIR` issuer's certificate, by code, not a runbook step (D-M4c.10-5);
  - RB-10's reload step, es-deploy step 6's command, with `--force` only for REQ-F1-03's unchanged-config serial
    check;
  - `jobs-failed` leaves out the closed code set `{ccnews_client_disabled}`; `domain_expires` set from RDAP (Q-45:
    auto-renew; never raised with the operator); the pre-H13 `dmca-designation` alert accepted, not quieted
    (D-M4c.10-10);
  - RB-5 step 8 and the ops-log `drill` keys by Q-109 (D-M4c.6-3);
  - ADR-087.

  The spec amendment Q-109 (§9.13's RB-5 row, v1.8) lands with this line (§ Spec amendments applied).

  The live part:
  - `test_drill_compose.py` green first, since the 2026-12-28 nightly failed it at the gate;
  - then, after the merge and its `deploy.yml` deploy, ONE RB-5 drill on the snapshot path, recorded against §9.10;
  - then the post-merge reads after RB-10 step 2.

  The drill's words expire at the ticket's close, so the post-merge drill needs them renewed. The deploy and RB-10
  step 2 need the operator's words too, all in one question. The live part is D-M4c.10a-1 unless observable at close.
  D-M4c.5a-1's write side and D-M4c.5b-2's rewrite 412 cannot be seen in a drill (drill mode refuses storage writes),
  so rule 5 stops the chain for the operator's choice on them.

  Forks from M4c.10's branch, `build/m4c.10-live-acceptance-after-first-deploy` (the chain tip). Branch
  `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images`. HUMAN-H19 now depends on M4c.10a (its marker and
  § Human prerequisites). Owns no requirement id; it discharges REQ-D1-23 and REQ-C1-19 live and cites REQ-D1-05 and
  REQ-D1-21.
  - Size: ≤ 900 changed lines, working set ≈ 29k of 90k by the manifest's formula (≈ 110k full read, for the 1M
    worker); not split.
  - Pre-declared cut: M4c.10a-a (the drill path) → M4c.10a-b (the two ops-check fixes).
  - Out of scope: D-M4c.10-2, -3, -4, -6 (the deploy hold times, owner REC.2) and -7.
  - No row moved and no file renamed. `nextTicket` → M4c.10a, then HUMAN-H19. `lastCompleted`, `chainTip`,
    `returnPass` and `blockedOn` are unchanged.
  - Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent; read the code, the captures and the records): 1 blocker, 13 should-fix and
  11 nits, all applied.
  - **blocker:**
    - the nightly failure of `test_drill_compose.py` at the gate made "stays green" unmeetable; it is now
      deliverable 11: run on the base first, fixed here or the run blocks, and no live drill unless it is green on
      the merge;
  - **should-fix:**
    - the Compose test's own `images` callable (its `local.invalid` registry and id-based digests), the `s > 0` step
      assertion, and `Drill`'s new keyword field;
    - the registry check reads the metadata project only when a pull is needed ("no token, no connection" made true);
    - the words' expiry stated plainly, renewed for the post-merge drill;
    - RB-10 step 2 not a drill prerequisite;
    - the `ops.toml` comment without the literal domain (public lint);
    - the `--force` rule's false "retry after a failed reload" dropped;
    - no manifest row count (`es-restore`'s line instead);
    - D-M4c.5a-1 can show only a listing (`safety/` is empty), and the rule-5 chain stop for both rows' undrillable
      halves;
    - D-M4c.5b-2's 412 half named;
    - the ops-log `drill` keys owned;
    - the audit grep widened (`compose@<sha>`, RB-9 step 2, the missing rebuild runbook listed);
    - the code set narrowed to `{ccnews_client_disabled}`, with `real_client_refused` counted;
    - the Load anchors landing in this commit;
  - **nits:**
    - the cut's D-rows and ADR split by half;
    - the working-set lines corrected;
    - `es-stack`'s text pins or an override;
    - the re-ingest test wording;
    - ADR-075 amended too;
    - capture sanitising made explicit;
    - the snapshot path only, even in January;
    - a failed drill recorded, not retried;
    - D-M4c.10-5's unit-test verify allowed;
    - the live "Unauthenticated" evidence for no new IAM;
    - RB-10's realistic trigger.
- 2026-12-29 · Round 1 · insert `72b_M4c.10b__the-production-outlet-registry-load.md` (M4c.10b, Sequence 72b of 86)
  after M4c.10a and before HUMAN-H19. The trigger: HUMAN-H19's backfill found production has no outlet registry
  (OPEN FINDINGS 2026-12-29, observed 08:26Z). Only `es_eval s1` and tests call `load_registry`, `es-admin` had no
  registry command and §8.12 listed none, so every capture was `unlisted`: 17 files done with 0 documents, 1 left
  `processing` when the worker was stopped at 08:28:34Z. And the seed could not run in `api` without
  `ES_CCNEWS_CONTACT_URL` (OPEN FINDINGS 2026-12-29, observed 08:12:41Z). The operator chose the insert and its live
  part (GATE DECISIONS 2026-12-29T08:28:15Z, two rows). Authored by `decompose-spec mode=extend` scoped to this insert
  (Phase 3 contract, Phase 4 fresh-context review).

  The decisions the contract owns:
  - `es-admin registry load <n> --reason` takes a version number. It loads the image's committed
    `us-outlets-v<n>.csv` through §2.4's loader, actor `es-admin`. Refusals exit 1 with a named message, and a
    same-SHA reload is a no-op. `registry show` prints the stored and committed versions.
  - Production loads v1 then v2. The loader allows v2 first and both admit the same pages, but this order gives the
    committed history, runs the later-version path once, and is what the operator's words name.
  - No file is read while no version is stored: an `ingest_file` job fails `registry_missing`, permanently (a
    retryable refusal would burn every queued job's attempts), its file untouched, and `jobs-failed` counts it.
    `backfill seed`, `--file` and `backfill reset` refuse.
  - `es-admin backfill reset` (`--reason` or `--dry-run`, no network) re-queues afresh:
    - every window file read before the first version, or the current origin of no stored document;
    - every `listed` file without a live job: a refusal, a purged job, or a cold path's restored row.
    It records an unfinished candidate outside the window `skipped`, so H19's backfill can reach "Done". It keeps
    `listed_at` and the job's priority, locks jobs before files, skips in-flight reads, and is idempotent. A re-read
    of a file that had stored documents undercounts its redeliveries; that is accepted.
  - `ES_CCNEWS_CONTACT_URL` on `api`, with a compose test.
  - RB-5's cold path checks for a registry at the head of step 5 and names the reset. Launch row L-9. ADR-088.

  The spec amendment Q-110 (§2.4, §3.11.3, §4.13, §4.14, §8.12, §9.13; v1.9) lands with this line (§ Spec amendments
  applied).

  The live part is D-M4c.10b-1, the orchestrator's after the merge under the 08:28:15Z words: pre-state, one deploy,
  a settle check, `registry load 1` and `2`, the reset's dry run then the reset, one seed with no `-e`, the worker
  check, and a watch to the end with `es.ops.backfill_state`. `es-deploy` recreates `worker`, so the stopped worker
  restarts at the deploy, before any load. The guard makes that harmless, but it differs from the words, so the
  orchestrator asks one pre-flight question first. The question also covers the mass `registry_missing` refusals and
  `jobs-failed`, and the planner's readings of Q-110.

  Forks from M4c.10a's branch, `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images` (the chain tip). Branch
  `build/m4c.10b-the-production-outlet-registry-load`. HUMAN-H19 now depends on M4c.10b (its marker and § Human
  prerequisites). Owns no requirement id and changes none.
  - Size: ≤ 1,250 changed lines, working set ≈ 36k of 90k by the manifest's formula (≈ 115k full read, for the 1M
    worker); not split.
  - Pre-declared cut: M4c.10b-a (the registry and its guards) → M4c.10b-b (the reset and the contact URL).
  - Not taken: OPEN FINDINGS 2026-12-28's drill-VM timers and `pd-balanced` row (its trigger is an insert touching
    `ops/vm`; this one does not), the registry's contents (Q-51), H19's ticks and D-M4c.10a-1's snapshot clause.
  - No row moved and no file renamed. `nextTicket` stays M4c.10b, then HUMAN-H19. `lastCompleted`, `chainTip`,
    `returnPass` and `blockedOn` are unchanged.
  - Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (fresh-context subagent; read the code, the captures, the records and the Q-110 diff): 3 blockers, 9
  should-fix and 8 nits, all applied.
  - **blockers:**
    - the reset stranded `listed` files with no job: a cold path's restored rows (the copy holds no `jobs`, and the
      seed never queues an existing row) and refusals whose job was purged. Clause (b) is now "job absent, `failed` or
      `dead`";
    - window-bounding the reset left seeded files that had moved out of the window `listed` forever, so
      `backfill_state`'s "Done" could not hold. They are now recorded `skipped` (`before_window`);
    - the reset locked files before jobs, the reverse of a worker batch: it now locks jobs first, and the timeout
      exit is stated (the load's lock wait too).
  - **should-fix:**
    - idempotence: a second reset selects nothing;
    - `--dry-run` needs no `--reason` (§8.12 amended to "`--reason` or `--dry-run`");
    - RB-5's registry check moved to the head of step 5, where `api` runs;
    - the existing seed tests gain a fixture registry;
    - the live order gained a settle check, expected totals, `backfill_state` and a fuller pre-state;
    - the pre-flight question names the planner's readings;
    - the re-read undercount is decided;
    - "no stored document" reads the current origin, and in-flight reads are excluded;
    - the size budget is 1,250 lines, not 900.
  - **nits:**
    - the `last_error` code-suffix match, and not a `RealClientRefusedError` subclass;
    - the job's priority kept;
    - `listed_at` kept;
    - the refusal-test seam;
    - three factual slips;
    - §4.14's Reset row reworded;
    - a §4.13 failure row;
    - the alert mail in the pre-flight.
- 2026-12-30 · Round 1 · insert `72c_M4c.10c__the-nightly-jobs-the-plan-command-and-the-drill-timers.md` (M4c.10c,
  Sequence 72c of 86) after M4c.10b and before HUMAN-H19. The trigger: run 52224716014 (2026-12-28, `main` @ 6702bb8) is
  the only real run of `nightly`'s `compose`, `edge` and `deploy` jobs; the throttle skipped them since (OPEN FINDINGS
  2026-12-30, the correction). `edge` passed; `compose`, `deploy` and `nightly` failed (OPEN FINDINGS 2026-12-28 and
  2026-12-21). With it: the plan command M4c.7's mutation 1 lacks (OPEN FINDINGS 2026-12-24) and the drill VM's two
  ungated timers and `pd-standard` disk (OPEN FINDINGS 2026-12-28, the D-M4c.10a-1 drill). The operator gave the go
  (GATE DECISIONS 2026-12-30T07:30:30Z). Authored by `decompose-spec mode=extend` scoped to this insert (Phase 3
  contract, Phase 4 fresh-context review).

  The decisions the contract owns:
  - Each failure's root cause, shown on Linux permission semantics before and after the fix, fixed where the defect
    is, and never by a loosened, skipped or retried test. The planner's leads, which the worker confirms or refutes:
    - `compose`: `es_host.userstate.DirectoryStore` makes its objects 0600. The restore gate in `migrate` (uid 10001)
      reads a manifest's body only on a restored database, so both drill paths fail at `gate`. The fix is in the store
      (`0o666 & ~umask`), which is also a product path on a VM (`ES_BACKUP_DIR`).
    - `deploy`: `install.sh` makes `var/lib/es/proxy` 0700, the test's scratch root is the runner's, and the proxy runs
      as uid 0 with no DAC capabilities, so it cannot read its Caddyfile. Every other failure cascades from that. The
      fix is in the test harness (a `tests/support` helper, ADR-074's "opened to all off the VM"); es-vm, where root
      owns the directory, is right. The planted `deploy.failed` lines (steps 1, 2, 4, 5, 6, 8) are set apart.
    - `nightly`: the known-item test builds its `CcNewsClient` inline and never closes it (the traceback's one frame,
      line 38). The product read paths are checked by a loopback test, and no warning is filtered.
  - `es-admin account plan <login or acc_id> <plan> --reason`: audited (`account.plan`), an unknown plan refused, the
    current plan a no-op, a suspended account allowed, the counters and GCRA state carried over, and no safety record
    (§3.11.1's capacity precedent).
  - `es-snapshot-sweep` and `es-reboot-window` gated by `/etc/es/drill`; `test_snapshot_sweep.py`'s no-`Condition`
    pin converted in its own commit; RB-5 step 1's drill disk `pd-balanced` and step 3's four timers; ADR-089.

  The spec amendment Q-111 (§8.12, §9.10; v1.10) lands with this line (§ Spec amendments applied).

  The live parts are DEFERRALS rows, never acceptance clauses:
  - D-M4c.10c-1, the `nightly` jobs green on `main`. A dispatch needs the operator's yes; otherwise the next real
    scheduled run, which is 2027-01-01T04:23Z if the merge lands first. With it D-M1.4-1, D-M4c.3a-1 and D-M4c.4b-1 can
    close.
  - D-M4c.10c-2, one `deploy.yml` deploy and RB-10 step 2, not before HUMAN-H19's backfill has ended, because a deploy
    restarts the worker. It needs the operator's own yes. M4c.7's mutation 1 waits for it, and so does any RB-5 drill
    (a note on D-M4c.10a-1).

  Forks from M4c.10b's branch, `build/m4c.10b-the-production-outlet-registry-load` (the chain tip; PR #87 merged).
  Branch `build/m4c.10c-the-nightly-jobs-the-plan-command-and-the-drill-timers`. M4c.7 now depends on M4c.10c (its
  Depends on line, and its Notes name the path); HUMAN-H19 does not. Owns no requirement id and changes none.
  - Size: ≤ 900 changed lines, working set ≈ 29k of 90k by the manifest's formula (≈ 125k full read, for the 1M
    worker); not split.
  - Pre-declared cut: M4c.10c-a (the nightly root causes) → M4c.10c-b (the plan command and the drill VM).
  - Not taken: the `test` job's median (D-M4c.2a-1), `test_ask_stream.py`'s timing flake, Dependabot PRs, HUMAN ticks,
    the minutes throttle (a failed `compose` or `deploy` job already leaves `main` "changed"), and the gate's
    re-wrapped error message.
  - No row moved and no file renamed. `nextTicket` → M4c.10c, then HUMAN-H19, whose backfill keeps running.
    `lastCompleted`, `chainTip`, `returnPass` and `blockedOn` are unchanged.
  - Dispatch: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (a fresh-context subagent; it read the code, the failed log and the Q-111 diff, and confirmed all
  three leads): 1 blocker, 8 should-fix and 5 nits, all applied.
  - **blocker:** `tests/unit/test_snapshot_sweep.py` pins "no `Condition`" on the sweep's units. It is now converted in
    its own commit (BM-TEST-01), not left to break.
  - **should-fix:**
    - the deploy cascade restated: the rollback was refused at deploy.yml step 1, and F6 and F8 failed at `applied`;
    - the throttle "gap" dropped: `last_completed_sha` reads only successful runs;
    - the known-item evidence corrected: the 12-16 to 12-20 runs skipped that job and were not green, so the frame
      evidence replaces "intermittent", and the network run needs a cold cache;
    - RB-5 step 3's two-timer sentence;
    - the reboot service's existing condition;
    - the store's mode chosen (`0o666 & ~umask`, with the root as the access control);
    - the DEFERRALS rows' triggers, scopes, the deploy's owner (the operator's own yes) and its rollback;
    - no drill before D-M4c.10c-2.
  - **nits:**
    - step 1's planted case has no failed-log line;
    - the non-root-bind claim replaced by the fidelity reason, and a `user:` override refused;
    - the safety store left unchanged, with the reproduction's volume mode and the `es_host` path;
    - `account show` already prints the plan, plus the update's no-row case and the GCRA carry-over;
    - ADR-080 and ADR-049 in the amends list, and the sweep's harm worded as a production write.
- 2026-12-30 · Round 1 · insert `72d_M4c.10d__launch-before-the-legal-entity-and-model-settled-labels.md` (M4c.10d,
  Sequence 72d of 86) after M4c.10c and before HUMAN-H19, on the operator's decisions of 2026-12-30 (GATE DECISIONS
  2026-12-30T07:35:59Z, 07:46:22Z, 07:46:53Z, 07:54:23Z and 07:55:48Z): launch before the legal entity exists, and
  settle answer-label disagreements by model reads while the operator labels nothing. Authored by `decompose-spec
  mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review).

  The decisions the contract owns:
  - Legal: `es-legal`'s key set becomes three (`ENTITY_NAME`, the operator's name; `LEGAL_EMAIL`, the one address,
    which `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render; `MAIL_PROVIDER`), start-up still accepting the eight old
    keys; the launch check fails on a retired key, a reserved or malformed address, a pending word or a set
    `dmca_registered`; new versions `<D>` of the Terms, Privacy and the AUP (person, not company; no agent and no safe
    harbour implied; no governing-law clause; the shared key); the approved 2026-12-22 files untouched.
  - "Not registered" is one fact: `dmca_registered = ""`. The pages say none is registered and give the address; the
    `dmca-designation` alert is quiet while unset and keeps its three-year expiry once set; the one reply's pre-entity
    last line; RB-12; the launch checklist shows HP-9 and L-8 waived, never done.
  - The `effective` member and the launch-day `es-admin terms publish … --effective` commands, so the launch date
    needs no code change; a never-published older draft is neither listed nor served.
  - Labels: `model-settlement:claude-opus-5.5-xhigh@<prompt>`, three blind reads, the label at least two give, never
    `operator`, replaced by any later operator row; `es-eval settle-model run|import`; every report prints
    "model-labelled, not human-validated" and that Claude also wrote the answers; unsettled R-run flags written as
    packets. ADR-090.

  Spec v1.10 → v1.11 under Q-112 and Q-113 lands with this line (§ Spec amendments applied); REQ-B2-23 is waived, not
  removed. GATE-G3 rows 11, 12 and 15 and the H7, H13 and H14 markers carry dated notes; H7 stays open and no HUMAN box
  is ticked; the gate's disposition stays the operator's.

  The live parts are DEFERRALS rows, never acceptance clauses: D-M4c.10d-1 (the operator's new `es-legal` version,
  `provided: yes/no` only, after the deploy), D-M4c.10d-2 (the operator's approval of the agent-drafted diff by its
  sha256 prefix, before any publish), D-M4c.10d-3 (the deploy, in D-M4c.10c-2's window: not before HUMAN-H19's
  backfill has ended, on the operator's recorded yes), D-M4c.10d-4 (the orchestrator brings in the four H7 verdicts and
  their packets from outside git; by default retaken with `settle-model run`; then M3.9's return pass).

  Size: ≤ 1,600 changed lines, working set ≈ 60k of 90k; not split, with the pre-declared cut M4c.10d-a (legal and
  launch, deliverables 1 to 9) → M4c.10d-b (labels, 10 to 13). M4c.7 gains it in `Depends on` (R6 is where model
  settlement and its disclosure are first used, and its exit report reads rows 11, 12 and 15); GATE-G3 does not,
  because it already depends on M4c.7. No row moved, no file renamed; `nextTicket` → M4c.10d, then HUMAN-H19, whose
  backfill keeps running; `lastCompleted`, `chainTip`, `returnPass` and `blockedOn` unchanged. Dispatch: headless,
  Opus 5.5, 1M, effort high.

  Phase-4 review (a fresh-context subagent): 2 blockers, 9 should-fix and 9 nits, all applied.
  - **blockers:** §2.9's reply block kept byte for byte (RB-12's test reads it), with the pre-entity line in its own
    block and the rb12 pins converted; D-M4c.10d-1 triggered by the deploy, since the running release refuses a
    three-key `es-legal` at the next boot.
  - **should-fix:** a version published before `effective` stays listed; R-run flags written as packets; imported
    reads checked against the command's own prompt, the H7 reads retaken by default; HP-7, L-4 and the budget rows
    left open as a GATE-G3 finding; §2.10 and §10.15 worded as the waiver; `/legal` unapproved at the deploy only on
    the operator's words; the separation sweep widened (`keys.py`, RB-07's reconciliation); the AUP versioned.
  - **nits:** Load and pin lists completed (canary, console, rb12, RB-07, audit, cli); the pending rule whole-word;
    `Versions`' default; a replaced `next` leaves `effective`; an operator `x` replaces a model majority; M4c.7's row 12
    needs the deploy and the values.

- 2026-12-30 · Round 1 · amendment to REC.3 (row 84; Sequence 84 unchanged; no new chain row, no file renamed), by
  `decompose-spec mode=extend` before REC.3 ran, on GATE DECISIONS 2026-12-30T09:27:24Z and OPEN FINDINGS 2026-12-30
  (REC.3). Spec v1.11 → v1.12 under Q-114 lands with this line (§ Spec amendments applied; ADR-091). Deliverables 1
  (the landing and release plan) and 3 (the release-notes draft) unchanged; deliverable 2 is a note holding the
  ruling's wording only; the Live stage, Load list, the E-1 to E-7 acceptance clause, Notes, out-of-scope lines and
  tail line lose the read of the other repository; deliverable 4's memo skeleton covers (a) the bounded public run (a
  60 to 90 day measurement window, the questions real usage must answer, the legal and sign-in items still open),
  (b) one sentence pointing at a separate private sandbox for graph and entity experiments on the frozen evaluation
  snapshot, with no detail, (c) §11.11's graduation candidates and M4c.8 if not landed; lessons-learned links only to
  committed `eval/reports/` and `docs/build/readouts/` files. Other unstarted rows checked (74, 75, 77 to 86): REC.1 and
  REC.2 take appended notes on the tail line; M4c.7, GATE-G3, M4c.8, CAP.1 to CAP.3, GATE-ACCEPT, DOC.1 and DOC.2 rely
  on no withdrawn leg and are unchanged. Size: REC.3 stays ≤ 200 changed lines, working set ≈ 12k of 90k (smaller:
  no other repository to read). `nextTicket` (HUMAN-H19), `lastCompleted`, `chainTip`, `returnPass` and `blockedOn`
  unchanged. Dispatch unchanged: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (a fresh-context subagent): 0 blockers, 7 should-fix, 5 nits; all applied but one nit (the code
  docstring of `es/sources/port.py`, left: no code change).
  - **should-fix:** §8.9's coverage item and the served `coverage.html` still promised the missing outlets with
    Episteme's corpus (spec marked; the template is product text, recorded as an OPEN FINDINGS line, not changed);
    REQ-E1-16's void row moved under §11.14's Withdrawn; the front matter's and this file's void counts noted;
    §11.12's "open (Q-60)", S-107, S-230, S-306, OL-7 and Appendix G's Episteme row marked; REC.3's link AC narrowed
    to `eval/reports/*.md`, `readouts/GATE-*.md` and `readouts/*-EXIT.md` (a HUMAN readout names the other
    repository); the window's and the sandbox sentence's source cited (the PHASE LOG entry quotes the brief); the
    frozen prompt file's tail line noted in §11.10.
  - **nits:** §1.2's and §4.1's merge or adapter mentions marked; REQ-E1-16 placed in id order; one working-set
    figure; the AC's "status" wording; the v1.12 delta wrapped and ADR-091's ticket field a bare id.

- 2026-12-31 · Round 1 · insert `74a_M4c.7a__rho-on-the-production-corpus-and-two-small-fixes.md` (Sequence 74a),
  `74b_M4c.7b__the-search-speed.md` (74b) and `74c_M4c.7c__r6-on-every-item-with-the-reserve.md` (74c), between M4c.7
  and GATE-G3. The source is `decompose-spec mode=extend` on GATE DECISIONS 2026-12-31T08:19:09Z (two rows, kind
  decision): "Build and run both (Recommended)" (R6 and ρ on the production corpus, with the backfill check's
  timeout and the benchmark's false alerts) and "Fix it first (Recommended)" (the search speed).
  - **The split of the first insert.** One ticket would be about 2,800 changed lines (ρ and the fixes about 1,000;
    R6's steps, its gate report and row 9 about 1,800), over the 2,000-line ceiling (Ceiling and run-time cuts). It is
    split at its weakest seam: the search side and production reads (M4c.7a) against the answer side and evaluation
    spend (M4c.7c). The two share no symbol. The read-only production path R-1 is owned by M4c.7a, and M4c.7b and
    M4c.7c cite it.
  - **The order.**
    - M4c.7a first: M4c.7b needs its ρ tool and path, and its two fixes ride M4c.7b's deploy.
    - The speed ticket second, keeping the id M4c.7b.
    - R6 last: the reserve may be read once (§10.7), so R6 judges the configuration that ships after M4c.7b. Its
      Gate status waits if M4c.7b leaves a result-changing decision pending.

    All three land before GATE-G3 and before D-M4c.7-4. The Voyage lowering waits for R6, ρ and M4c.7b's
    re-measurement.
  - **Readings, no spec amendment.**
    - §10.7's and §11.9's "N = 120 at R6" reads 265 by ADR-038 (GS-T grew by §10.7's power rule). M4c.7c says so.
    - D-M4c.7-1's wording stands.
    - M4c.7's Load anchor "the R6 harness (M3.8, M3.9)" pointed at tooling that did not exist. It is corrected by an
      appended note on `74_M4c.7__launch-readiness-run.md`. GATE-G3's marker takes a note.
  - **Proposed, not applied: Q-115** (Part 09 §9.6 item 3). `client-ip-lost` would be quiet for a request that did not
    come through the proxy and carries a key on plan `bench`. It is drafted in M4c.7a's Notes and asked at dispatch;
    the other choice, (b), is the runbook accepting the page.
  - **Sizes** (working set = spec slice + 25 tokens a changed line):
    - M4c.7a ≤ 1,000 lines, ≈ 40k of 90k;
    - M4c.7b ≤ 1,200 lines, ≈ 55k;
    - M4c.7c ≤ 1,800 lines, ≈ 70k, with the declared run-time cut M4c.7c-a (the answer gates) → M4c.7c-b (row 9).
  - **New D-rows the workers open:** D-M4c.7a-1 (V: the fixes read in production) and D-M4c.7b-1 (V: the deploy, the
    acts a fix needs and the search-only re-measurement, on the operator's recorded yes). No row moved, no file
    renamed.
  - **State.** `nextTicket` → M4c.7a. `lastCompleted`, `returnPass`, `chainTip` and `blockedOn` are unchanged.
    Dispatch is unchanged: headless, Opus 5.5, 1M, effort high.

  Phase-4 review (a fresh-context subagent): 3 blockers, 13 should-fix and 9 nits, all applied.
  - **Blockers:**
    - M4c.7b's concurrent replay moved off es-vm to the drill copy or S1, and its session experiments may never raise
      parallelism or disable an index scan.
    - The drill path is RB-5 steps 1 to 7 with step 3's marker first (Q-111), then step 9.
    - R-1 bounds disk and cache as well as CPU: batched passes, a 3-hour cap, and a stop rule on the live statements'
      mean time, with the drill copy offered at dispatch.
  - **Should-fix:**
    - ρ is scored as S1 was: 200 rows, GS-T condensed and GS-K not, M1.9's gate grades.
    - The shipped statement is rendered from `es.search.dense`, at any configured C. "Fewer candidates" is §5.12.2's
      option with ρ held.
    - Re-runnability is shown by `--rescore` with the pin.
    - §5.1.3's idle-only rule and §3.1.1's 2 × 8 are the spec's own. RB-8's lever 3 stops and asks. Tuned variants
      follow §10.9's adoption rule.
    - D-M4c.7b-1 gains the role-setting, `ANALYZE`, lever-2 and fill acts with rollbacks, and its rule without a yes
      (an OPEN row blocks the gate).
    - M4c.7a opens D-M4c.7a-1.
    - Q-115 also requires a non-proxy peer, and the third option is dismissed with a reason.
    - The breach list, the transport errors and the selection of the slowest queries are completed.
    - GS-K texts go to es-vm only as bind parameters.
    - No Voyage call in M4c.7a or M4c.7b.
    - M4c.7c's spend rests on the decision alone, with the $4.00 line labelled the planner's, and its start condition.
  - **Nits:**
    - per-read limits;
    - R-2's tables and window;
    - no `es_owner` fallback;
    - the addendum's hash and Appendix G row;
    - D-M4c.7-5 stays the operator's at GATE-G3 if unanswered;
    - the window ladder's reason below 4.0 GB;
    - the per-item comparison of the 30 Asks;
    - the merge tool's newest-PR rule.
- 2026-12-31 · Round 1 · insert `74_M4c.7z__the-worker-survives-its-metrics-line.md` (M4c.7z, Sequence 74: the
  second file at 74, since the filename grammar takes one letter and none sorts before `74a_`; `z` leaves `d` to `y`
  for inserts after M4c.7c), after M4c.7 and before M4c.7a, as the next row to run. Source: the orchestrator's brief
  on OPEN FINDINGS 2026-12-31T20:20:09Z and `runs/M4c.7a.md` (M4c.7a blocked at its boundary read: the production
  worker dies on the first ops-check pass of every start, since 04:33:21Z). The brief is the orchestrator's, not the
  operator's words; the insert is the fix ticket that `runs/M4c.7a.md` lists as the first way to unblock. Authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). M4c.7a, M4c.7b
  and M4c.7c are unchanged; M4c.7b's contract gains an appended note on D-M4c.7b-1's rollback target and checks.
  - **Scope:** plain numbers in `llm_metrics`; the ops-check pass guard (a narrowing of ADR-004 decision 9 for that
    loop only); `/healthz`'s heartbeat from completed ops-check passes after a process's first, bounded by the api's
    start, so §9.11's existing `worker-heartbeat` row sees a crash loop with no spec amendment (ADR-095); why no
    alert named the fault, from the code; the recovery, from the code; the live part as D-M4c.7z-1 (kind V, the
    orchestrator on the operator's recorded yes). About 250 changed lines; no migration, no host file.
  - **Phase-4 review** (fresh context, this contract only). It confirmed the types, the run order, the per-process
    throttle, the listing months, the roles, the supervision statement and the host-file diff. Changes made:
    - **Blocker:** the merge tool leaves the newest PR alone, and M4c.7a waits on this fix. The header now says the
      operator lands this PR by hand or answers M4c.7a's option 2.
    - **Should-fix:**
      - the heartbeat counts from the later of the key and the api's start, since a key-only source paged after
        every long stop (reboot, RB-7 start, restore, stack restart, rollback then roll-forward);
      - the existing `llm_metrics` guard stays, and the new one wraps `write_metrics_line`;
      - a null stays null;
      - the note on M4c.7b is now written;
      - the pre-state reads the applied sha, the absent key and the host check's state;
      - the `host_files` reason rests on the diff since 59d4adc.
    - **Nits:** anchors; `_every`'s interval argument; where the database error is raised in the test; the key's
      precedent; 4a's 09:20Z assumption; the largest heartbeat age recorded after the deploy.
  - **Drafted, not applied:** a §9.11 host row `worker-restarts` (Docker's restart count), for the operator (the
    contract's Notes); the fix does not wait for it.
- 2027-01-01 · Round 1 · insert `74a_M4c.7y__one-noisy-check-does-not-silence-another.md` (M4c.7y, Sequence 74a: the
  second file at 74a, since the filename grammar takes one letter and `y` is the only one that sorts after
  `74a_M4c.7a__` and before `74b_`; `d` to `x` stay free for inserts after M4c.7c), after M4c.7a and before M4c.7b.
  Source: the orchestrator's brief on OPEN FINDINGS 2026-12-31T23:46:20Z ("A2's daily cap silences alerts") and
  `reports/live/M4c.7z/a2-notifications.txt`. The brief is the orchestrator's, not the operator's words. Authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). M4c.7a stays
  `nextTicket`; M4c.7a, M4c.7b and M4c.7c are unchanged; M4c.7b's contract gains an appended note (D-M4c.7b-1 carries
  D-M4c.7y-2 and RB-10 step 2 for the host-carried `es/obs/ops_alert.py`).
  - **Scope:**
    - under Q-117 (a), asked at dispatch: A2 splits into five disjoint log-match policies (A2 the rest, A7 deploy
      and capper, A8 the feed, A9 data and backups, A10 renewals), with a test that every check id in the code's
      inventory is matched by exactly one;
    - the worker's throttle kept in a state file in its container. It survives a crash loop and needs no database;
      a database row was weighed and refused (ADR-096);
    - a repeat that doubles while a check stays breached (0, 1, 3, 7, 15, 31 h, then daily), every wait at least an
      hour, read as inside §9.11's "at most once an hour";
    - the live parts: D-M4c.7y-1 (V, under (a): a no-change `pulumi preview` at the base, then a preview holding only
      A2's in-place update and A7 to A10, `pulumi up`, one test line per policy, the operator's word that the test
      emails arrived, rollback by `pulumi up` from the previous commit) and D-M4c.7y-2 (V: the application half, read
      after D-M4c.7b-1's deploy).

    ≤ 400 changed lines, with the declared cut M4c.7y-b (deliverable 1) if (a) runs over.
  - **Cost** (Cloud pricing, read 2026-12-31: $0.35 a month per metric reference, one per log-match policy, no
    sooner than 2027-09-01; uptime-metric policies free). §9.11's charged policies go from A2 to A5 ($1.40 a month) to
    A2 to A5 and A7 to A10 ($2.80 a month), which is $1.40 a month more. Today it is $0.
  - **What stays capped:** 20 alerts and 20 notifications a day and 2 new alerts a minute per policy, with the reset
    at a random time. A shared policy (A2, A9, A10) can still be spent by one of its checks, less so under the
    doubling.
  - **Drafted, not applied: Q-117** (§9.11's policy table and REQ-D1-27), in the contract's Notes. Q-116 stays
    M4c.7z's drafted `worker-restarts` row.
  - **Phase-4 review** (fresh context, this contract only): 1 blocker, 9 should-fix and 4 nits, all applied.
    - **Blocker:** the shared `a2_matches` test helper and its three callers. The helper keeps its name and now means
      "matched by exactly one policy"; `A2_EVENTS` stays.
    - **Should-fix:**
      - the doubling is stated as a formula;
      - a breach restarts after 2 h, not 15 min, since alerts that fire on events repeat irregularly;
      - Q-117's file list gained `requirements.csv`, Appendix B's alerts row, two `es_infra` docstrings and RB-07;
      - the rate limit and the label extractors apply to A2 and A7 to A10 only;
      - the host's `<row>-unreadable` ids and `max_tokens-<route>` joined the inventory and the groups;
      - D-M4c.7y-1 gained the baseline preview, A2's spent-cap rule and the closing of moved alerts;
      - D-M4c.7y-2 lost its live rollback check for a unit test, and M4c.7b's note is written;
      - the state file is written atomically, saved only on change, and its path is kept out of tests;
      - the budget rose from 300 to 400 lines, with a declared cut.
    - **Nits:** where Q-117's answer is recorded; the stack stop and start reuse the container; three anchors; the
      test emails are named as tests in the yes question.
- 2027-01-01 · Round 1 · amendment of the unrun `74c_M4c.7c__r6-on-every-item-with-the-reserve.md` (an appended note, by
  the orchestrator; not the operator's words). No row, order or id changes. Source: D-M4c.7b-2 (M4c.7b closed without
  its S1 comparison) and OPEN FINDINGS 2027-01-01T10:03:49Z (a degraded search is scored as its variant).
  - D-M4c.7b-2 runs before M4c.7c's first S1 run or paid call; a differing query stops and goes to the operator.
  - Two guards, each with a test, before any paid call: the runners write no list for a query not served in its
    variant's mode or not reranked, and the rerank gate refuses a run whose counts fall short or are missing.
  - Size: a few dozen lines, inside M4c.7c's 1,800.
- 2027-01-02 · Round 1 · insert `74d_M4c.7d__bench-with-rerank-key-alert-long-query.md` (M4c.7d, Sequence 74d), after
  M4c.7c and before GATE-G3. Source: the orchestrator's brief on D-M4c.7c-1 and OPEN FINDINGS 2027-01-02T03:24:41Z (the
  bench refuses a reranking deployment; the Claude key refused for up to two days with no alert; one long query ended
  at the 5 s statement timeout). The brief is the orchestrator's, not the operator's words. Authored by
  `decompose-spec mode=extend` scoped to this insert (Phase 3 contract, Phase 4 fresh-context review). `nextTicket`
  moves to M4c.7d; no other row, order or id changes; no other contract is amended.
  - **Scope, in the brief's order:**
    - the benchmark against the reranking deployment: a mismatch with the deployed `rerank_enabled` refused both
      ways; the `rerank-rows` plan (the `hybrid` first pages of GS-T and GS-K with GS-T's page 2, one warm pass at
      concurrency 1 and one at 4, on consecutive UTC dates because plan `bench`'s `rerank_daily` is 1,000; warm-ups in
      `semantic` with a clamped `published_before`, so the window is empty and no rerank call is made); rows marked
      reranked, `rerank-skipped` counted by reason, the 1.2 s target, a per-invocation Voyage cap checked against an
      upper bound before each pass. About $0.22 expected, capped at $0.30 per invocation;
    - under Q-120, an hourly `count_tokens` call (documented free) in the api through the one door, one process
      owning it by an `instance_state` row; 401 or 403 raises `anthropic-key-refused`, which A2 alone matches, with
      no `ops/infra` change. Not the worker, because REQ-D1-15 says "the worker no Anthropic key". Voyage is not
      covered: it documents no call that costs nothing;
    - under Q-119, a lexical-leg statement timeout in `hybrid` served `semantic` by a savepoint (§5.11.3 requires the
      503 today, so it is an amendment); the declared cut;
    - ADR-098; D-M4c.7d-1 (V: the deploy and the two bench invocations on es-vm, each act with its path, pre-state
      and rollback), which closes D-M4c.7c-1.

    ≤ 1,300 changed lines; the cut order is deliverable 3, then deliverable 2.
  - **Drafted, not applied:** Q-119 (§5.11.3, §1.6.3, §5.9) and Q-120 (§9.11's row; options (a) api, (w) worker, (c)
    passive, (b) refuse), in the contract's Notes, both asked at dispatch.
  - **Phase-4 review** (fresh context, this contract only): 3 blockers, 9 should-fix and 7 nits, all applied.
    - **Blockers:**
      - the worker form's live order was impossible (RB-10 installs host files only from the applied release, so
        compose would mount a missing file), and it reversed REQ-D1-15's MUST. The check moved to the api, and the
        worker form became option (w), cut to its own ticket if chosen;
      - the key check through the one door is now specified so the prompt-rights lint passes unchanged (a builder
        request, one call site, the status surfaced);
      - REQ-D1-15 is cited and left unchanged.
    - **Should-fix:**
      - D-M4c.7c-1's check is narrowed to `hybrid` by a dated note;
      - the cap is per invocation, with a $0.60 total;
      - the token bound carries a stated 1.5 allowance for the tokenizer gap, a test against 2027-01-02's total, and a
        stop before invocation B;
      - the mismatch check is injected in `command`, so the rerank-off stack test stays as it is;
      - the secret anchors went with the worker form;
      - invocation B gets its own pre-state;
      - Q-119 covers §1.6.3's message and §5.9;
      - the budget rose from 1,100 to 1,300 lines, with a second cut.
    - **Nits:** anchors; the derived estimate at the same concurrency; warm-ups on new connections, with the ledger's
      embed count as the control; a per-query allowance in the embedding bound; (c)'s per-process lines; the owner
      row settles the in-between passes and `BREACH_GAP`; drill starts no worker.
