# Part 11 — Build ladder, tests, human prerequisites, graduation

This part fixes the order of the build, how each step is proved, what only the operator can do, the three gates, and
what happens after launch when a limit is reached. Base note: 15_E1, amended by 16_F1 (D1, D9 to D12), 17_F2 (F1) and
18_F3 (D7), under rulings Q-25, Q-39 to Q-41, Q-43, Q-45 to Q-47, Q-50 to Q-60, Q-67, Q-70, Q-71, Q-76 to Q-83, Q-86
to Q-88, Q-93 and, after ratification, Q-97 to Q-114. "O1" marks a point that no note settles and the synthesis decided; "O2" one the review decided.

**Owned here:** the stages, the seams, the repository layout with its import and clock rules, the test layers, fixture
classes and fakes, the contract-test and canary rules, the CI jobs, migration ownership, the HUMAN rows, GATE-G1 to
GATE-G3, the `decompose-spec` inputs with I-1 to I-16, the out-of-scope list, the graduation map, the Episteme
switch-on (withdrawn, Q-114) and the setting `sources.episteme.enabled`.

| Term | Meaning |
|---|---|
| stage | M0, M1, M2, M3, M4a, M4b or M4c; `spec` is discharged by this document, not by a ticket |
| seam | a unit of work that can become one ticket (§11.2) |
| build gate | GATE-G1 to GATE-G3 (§11.9); separate from the research gates that produced this spec |
| HUMAN row | a step only the operator can take, written as a marker file (§11.8) |
| exit report | the canary coverage and the exit results of a stage, kept in `docs/build/readouts/` (O1 on the place) |
| synthetic WARC, locator fixture, test registry | fixture classes (§11.4) |
| projection, replay | the two modes of the fake Voyage client (§11.4) |
| template clone | a database cloned per test from one migrated template (§11.4) |
| canary | a unique invented token planted in text or a secret, whose allowed places are listed (§11.5) |

## 11.1 Stages with entry and exit criteria

(E1 01.) The order is data, reads, money, the public, the deploy. A stage is left only when every exit criterion holds.
An exit that turns out to need a later stage's work moves the id, recorded under the manifest's `## Spec amendments
applied`.

| Stage | Entry |
|---|---|
| **M0** data | spec canonical, decomposition validated, H2 done; H2's required `test` check is added in its second step, after M0.1's first CI run (Q-98). H21 before M0.4 (Q-99) |
| **M1** search | M0. H20 before M1.11. For the evaluation tickets: H3 before the first real Voyage call, then H4 and H5 |
| **M2** documents | GATE-G1 |
| **M3** generation | M2. For the evaluation tickets: H6 and H7 |
| **M4a** monitors, MCP | GATE-G2 |
| **M4b** accounts, console, legal | M4a, because the console lists monitors and MCP shares the admission order |
| **M4c** deploy, operations, launch | M4b; H8 before M4c.1; H11, H12 and H15 before H18, the first deploy (H15's A record may wait for H18's `pulumi up`, §11.8; Q-98); H18 before M4c.10; H19 before M4c.7; H13 and H14 before GATE-G3 |

| Stage | Exit: all hold |
|---|---|
| **M0** | (1) `make up` migrates on a clean machine and passes the startup test (REQ-C1-02). (2) The synthetic fixtures ingest end to end through S1–S4 and P1–P6 (Part 04 §4.2) with the fake Voyage; ids match across two databases (REQ-C1-04); kill-and-resume equals an uninterrupted run (REQ-C3-16). (3) The adapter contract suite passes (REQ-C1-20). (4) The extraction gate passes (REQ-C3-07). (5) `test` is green with a median of at most 8 min, and the worksheet check passes. (6) No test touches the network or can build a real vendor client (REQ-E1-03, -06). (7) 0001 applies on the pinned image and the schema tests pass (REQ-F2-01, -02). |
| **M1** | (1) EP-01, EP-07, EP-16 and EP-17 pass the contract tests; the canary is green on every registry entry. (2) Removal and filter property tests pass (REQ-C2-10), as do the window fixtures (REQ-C1-13, REQ-F2-16, -17): at 89, 91 and 98 days with `window_days` 90, and at 59, 61 and 89 days with `window_days` 60. (3) The 200-query replay is deterministic (REQ-C2-20). (4) S1 is built (REQ-D3-01). Luna is calibrated against the Opus reference, or Opus labels the gate unions (REQ-D3-10, REQ-F3-11). ρ is reported (REQ-C2-09). Known-item MRR@10 ≥ 0.80 (REQ-C2-04). (5) `eval-replay` is live (REQ-D3-21). (6) The early measurement is reported (REQ-C2-29). |
| **M2** | EP-02, EP-03 and EP-04 pass the contract and canary tests. A merged id resolves with `document-merged`. Similar documents make zero Voyage calls (REQ-B1-24). The GS-M report is committed. |
| **M3** | (1) The fake-client suites pass with egress blocked (REQ-C4-28). The canary covers EP-05 and EP-06 in JSON and SSE, with the copy fixtures (REQ-B2-04). (2) Concurrency at the cap never exceeds it (REQ-C1-15). At a zero budget, Ask and summaries answer 503 while search works (REQ-C4-20). (3) Counters rebuild to the live values (REQ-C1-16), refunds work (REQ-C6-19), EP-15 equals the headers (REQ-C6-23). (4) Abstain floors and the faithfulness judge are calibrated (REQ-D3-16, -11). R1 to R3 are reported. The rerank default is decided (REQ-D3-13). Ask replay runs in CI (REQ-D3-23). |
| **M4a** | Part 07's suites pass: the state machine, the sweep kill test, the SSRF table, the signature vector, MCP conformance through the SDK client, and the footprint budgets. The canary covers webhooks and MCP `content` and `structuredContent`. |
| **M4b** | Sign-in works against the fake GitHub; sessions and CSRF pass; the console has no `<script>`; deletion and export work; the docs build from the OpenAPI document. REQ-C6-27's launch check fails while H13 or H14 is open, as intended. |
| **M4c** | the readout of GATE-G3 is complete (§11.9) |

**One stage per id.** `requirements.csv` gives every id exactly one stage. The counts, with REQ-F2-16 and REQ-F2-17
(17_F2 section 6) included:

| M0 | M1 | M2 | M3 | M4a | M4b | M4c | spec | void | All |
|---|---|---|---|---|---|---|---|---|---|
| 86 | 122 | 5 | 86 | 41 | 33 | 78 | 17 | 15 | 483 |

These placements are the ones a naive reading gets wrong; the index script of REQ-E1-01 checks each of them:

| Stage | Ids | Why |
|---|---|---|
| M0 | REQ-D1-20 | the migration lint precedes the first migration |
| M0 | REQ-A2-10, B2-41, A3-29, C1-20, C1-21, C3-21, D2-01 | their acceptance is code or data |
| M1 | REQ-B2-30 | retention deletes by REQ-C1-13 |
| M1 | REQ-A3-11 | the display ceiling of 0 belongs to the projection |
| M1 | REQ-B2-26, A3-26, B1-43, C2-21 | the opt-out guard, the splits, the name lint, the no-`sections` test |
| M3 | REQ-B1-18, C4-31 | need the model client and the pack |
| M3 | REQ-D2-04, A3-16 | per-account counters and idempotency start there; until then `voyage_day` bounds rerank |
| M4b | REQ-C6-33 | the merge-key lint |
| M4c | REQ-B2-23, B2-32, C1-30, D1-01, D1-30 to D1-32, D2-09 | need the deployed VM, its backups or its proxy |

**Clauses that close later (O2).** An acceptance clause that names a surface, a vendor run or a live host that a later
seam builds is discharged by that seam. The id keeps its stage and its seam, and the open clause is not a deferral: a
gate waits for the closing seam only when that seam precedes it. A gate's stages are the ones it closes: M0 and M1 for
GATE-G1, M2 and M3 for GATE-G2, M4a, M4b and M4c for GATE-G3 (Q-98). The clauses known at ratification follow;
`check_spec.py` reads the table. A clause found later joins it under `## Spec amendments applied`.

| Id | Clause | Closes at |
|---|---|---|
| REQ-B1-03 | the matrix row of each later endpoint; MCP tools | M2.1, M2.2, M3.2, M3.5, M3.7, M4a.1, M4a.5 |
| REQ-B1-44 | each later endpoint; MCP; monitors | M2.1, M2.2, M3.2, M3.5, M3.7, M4a.1, M4a.5 |
| REQ-B1-19 | the Ask, EP-13 and pending-webhook cases | M3.5, M4a.2, M4a.4 |
| REQ-B2-02 | each later endpoint, MCP tool and webhook | M2.1, M2.2, M3.5, M3.7, M4a.2, M4a.4, M4a.6 |
| REQ-B2-19 | each later path | M2.1, M2.2, M3.5, M3.7, M4a.2, M4a.4, M4a.5 |
| REQ-F2-13 | the monitor shapes | M4a.2 |
| REQ-C1-04 | one WARC record ingested into two databases | M0.8 |
| REQ-A2-10 | every stored document resolves | M0.8 |
| REQ-C3-11 | EP-03 | M2.1 |
| REQ-B2-07 | M0.8: publication refuses null `rights_signals`; M2.1: the answer for a pending document | M0.8, M2.1 |
| REQ-B2-12 | the purge lag | M1.7 |
| REQ-B2-13 | the operator command; the next read shows no summary | M1.3, M3.7 |
| REQ-C1-26 | M0.7: no sketch is written while rung 3 is off; M1.7: sketches gone at 7 days | M0.7, M1.7 |
| REQ-C1-27 | the workload over idempotency records and monitors | M3.2, M4a.1 |
| REQ-A3-04 | the cached hit that becomes a miss | M1.6 |
| REQ-C2-11 | page 2 of an earlier set | M1.6 |
| REQ-C2-16 | the rerank stage | M1.6 |
| REQ-A3-24 | rerank and EP-01 notices | M1.6 |
| REQ-B1-22 | EP-01; the Ask cases | M1.6, M3.5 |
| REQ-D2-03 | rerank stops first | M1.6 |
| REQ-C1-08 | the fake Claude cases | M3.5 |
| REQ-B2-20 | the idempotent replay that cites a removed document | M3.2 |
| REQ-C6-22 | the ledger's id; the MCP twin | M3.1, M4a.5 |
| REQ-F3-03 | EP-02 to EP-06; monitors | M2.1, M2.2, M3.5, M3.7, M4a.2 |
| REQ-D3-03 | σ of GS-T; σ of GA | M1.9, M3.9 |
| REQ-C4-05 | the calibration report | M3.9 |
| REQ-B2-33 | M3.7: the summary legs; M4a.6, M4b.3, M4b.4: tool descriptions, docs, terms | M3.7, M4a.6, M4b.3, M4b.4 |
| REQ-C5-17 | the alert policy | M4c.3 |
| REQ-C2-09 | ρ on the production corpus | M4c.7 |
| REQ-D3-14 | ρ on the production corpus | M4c.7 |
| REQ-D1-03 | the live capper test | M4c.10 |
| REQ-D1-05 | the post-provision check | M4c.10 |
| REQ-D1-16 | the probe through the public name | M4c.10 |
| REQ-D1-17 | no token for another workflow, event, branch or fork | M4c.10 |
| REQ-D1-21 | the age of the oldest snapshot | M4c.10 |
| REQ-D1-23 | the first drill's record | M4c.10 |
| REQ-D1-28 | the drill reboot | M4c.10 |
| REQ-F1-03 | the serial after a deploy, a reload and a reboot | M4c.10 |
| REQ-F1-04 | both probes recorded | M4c.10 |
| REQ-F1-05 | the outside scan | M4c.10 |
| REQ-F1-06 | the clauses on the VM | M4c.10 |
| REQ-F1-17 | the clauses on the VM | M4c.10 |
| REQ-D1-33 | the Voyage limits after the backfill | M4c.7 |
| REQ-E1-14 | the readout of GATE-G3 | M4c.7 |
| REQ-C4-29 | the first month's record | M4c.8 |
| REQ-D2-11 | the first month's record | M4c.8 |

**Found at decomposition (Q-97).** The contract authors found further clauses of this kind: the 61 rows of the
manifest's late-closing table. The operator approved them whole (Q-97), so none is a deferral. Their clauses for
REQ-B2-07, REQ-B2-33 and REQ-C1-26 extend those ids' rows above; the other 59 ids follow, one row per id. Where a seam
was split into chain rows, or more than one seam closes an id, the clause names its closing chain row first.

| Id | Clause | Closes at |
|---|---|---|
| REQ-F2-15 | M1.2a: the per-role privilege test, once 0002 exists | M1.2 |
| REQ-A3-17 | the document clause | M0.8 |
| REQ-A2-02 | the pipeline legs | M0.8 |
| REQ-A2-07 | the pipeline legs | M0.8 |
| REQ-B2-15 | the pipeline legs | M0.8 |
| REQ-B2-16 | the pipeline legs | M0.8 |
| REQ-B2-17 | the pipeline legs | M0.8 |
| REQ-C1-09 | the pipeline legs | M0.8 |
| REQ-C3-13 | the egress test | M0.5 |
| REQ-A3-08 | the Voyage call count | M0.8 |
| REQ-D3-02 | the bucket lifecycle test, once the bucket exists | M4c.1 |
| REQ-C6-15 | M4c.3a: the journald case (read live at GATE-G3 row 14); M4c.4a: proxy logs carry no URI, query or header | M4c.3, M4c.4 |
| REQ-C6-16 | M4c.4a: the proxy half (Caddy's `X-Forwarded-For`, trusted only from Caddy's address) | M4c.4 |
| REQ-F1-08 | M4c.3b: the alert of the non-global rule | M4c.3 |
| REQ-A3-06 | the ρ report for the shipped configuration | M1.9 |
| REQ-B2-26 | sample runs cite the recorded date | M1.9 |
| REQ-C2-14 | the evaluation report records the tuned values | M1.9 |
| REQ-C3-20 | M4c.3b: the `ccnews_stalled` alert policy | M4c.3 |
| REQ-B2-31 | M3.2: the TTL test of the idempotency store (24 h); M4a.1: the TTL test of a monitor's stored `q` (kept while the monitor exists); M4c.3a: the TTL test of the request log (30 days) | M3.2, M4a.1, M4c.3 |
| REQ-D3-15 | similar P@5 (needs EP-04 and GS-M) | M2.1 |
| REQ-B1-34 | M3.5: the Ask legs (a refused Ask and `ask_daily`; Ask with and without a call); M3.7: the paid-summary 409 legs (one unit for a paid 409, none for a cached negative; the rebuild agrees) | M3.5, M3.7 |
| REQ-B1-37 | M3.5: the Ask legs (a refused Ask and `ask_daily`; Ask with and without a call); M3.7: the paid-summary 409 legs (one unit for a paid 409, none for a cached negative; the rebuild agrees) | M3.5, M3.7 |
| REQ-C1-16 | M3.5: the Ask legs (a refused Ask and `ask_daily`; Ask with and without a call); M3.7: the paid-summary 409 legs (one unit for a paid 409, none for a cached negative; the rebuild agrees) | M3.5, M3.7 |
| REQ-C6-19 | the paid-summary 409 legs (one unit for a paid 409, none for a cached negative; the rebuild agrees) | M3.7 |
| REQ-F3-02 | the API example shows 3 and 10 | M3.2 |
| REQ-B1-33 | M3.5: the `ask_daily` spend leg against EP-15; M3.7: the `summary_daily` spend leg against EP-15; M4a.1: the `monitors_active` leg against EP-15 | M3.5, M3.7, M4a.1 |
| REQ-B1-36 | M3.5: EP-06 JSON replay and a stored Ask with a removed document; M3.6: an SSE Ask lost after `done` and replayed; M3.7: EP-05 replayed through injected timeouts (one call, one charge); M4a.1: EP-08 and EP-14 through injected timeouts, with a webhook-secret canary | M3.5, M3.6, M3.7, M4a.1 |
| REQ-A3-16 | M3.5: EP-06 JSON replay and a stored Ask with a removed document; M3.6: an SSE Ask lost after `done` and replayed; M3.7: EP-05 replayed through injected timeouts (one call, one charge); M4a.1: EP-08 and EP-14 through injected timeouts, with a webhook-secret canary | M3.5, M3.6, M3.7, M4a.1 |
| REQ-A2-04 | the Answer leg through EP-06 | M3.5 |
| REQ-D1-04 | M3.5: the 503 surfaced by EP-06 on a vendor spend refusal; M3.7: the 503 surfaced by EP-05 on a vendor spend refusal | M3.5, M3.7 |
| REQ-B2-27 | M4a.3: the webhook client's row in the client inventory test; M4b.1: the GitHub client's row in the client inventory test; M4c.4a: the proxy's ACME egress row in the client inventory test; M4c.5a: the Google client's row in the client inventory test | M4a.3, M4b.1, M4c.4, M4c.5 |
| REQ-D1-09 | M4a.3: the webhook client's row in the client inventory test; M4b.1: the GitHub client's row in the client inventory test; M4c.4a: the proxy's ACME egress row in the client inventory test; M4c.5a: the Google client's row in the client inventory test | M4a.3, M4b.1, M4c.4, M4c.5 |
| REQ-B1-28 | M3.5: the EP-06 503 at a zero budget; M3.7: the EP-05 503 at a zero budget and the summary suspension state | M3.5, M3.7 |
| REQ-C4-20 | M3.5: the EP-06 503 at a zero budget; M3.7: the EP-05 503 at a zero budget and the summary suspension state | M3.5, M3.7 |
| REQ-C4-19 | M3.5: the EP-06 turn leg of the quota sequence; M3.6: the lease leg of the quota sequence | M3.5, M3.6 |
| REQ-B1-17 | the summary legs | M3.7 |
| REQ-B1-18 | the summary legs | M3.7 |
| REQ-B2-04 | the summary legs | M3.7 |
| REQ-C4-10 | the summary legs | M3.7 |
| REQ-C4-24 | the summary legs | M3.7 |
| REQ-C4-31 | the summary legs | M3.7 |
| REQ-C4-32 | M3.7: the summary legs; M4a.6: the label fields in the MCP rendering; M4b.3: the label fields in the docs; M4b.4: the label fields in the terms | M3.7, M4a.6, M4b.3, M4b.4 |
| REQ-C4-11 | the SSE leg | M3.6 |
| REQ-C4-23 | live runs of the injection fixtures | M3.9 |
| REQ-C4-12 | the summary legs | M3.7 |
| REQ-C4-13 | the summary legs | M3.7 |
| REQ-D1-13 | the MCP leg of the 90 s deadline | M4a.6 |
| REQ-B2-35 | the attribution gates measured | M3.9 |
| REQ-F3-15 | the readout | M3.9 |
| REQ-C5-04 | cap stop with EP-13's dropped count | M4a.2 |
| REQ-C5-07 | zero Voyage calls in a monitor's evaluation | M4a.2 |
| REQ-C5-08 | no match in the suspended time | M4a.2 |
| REQ-C5-06 | the calibration report when θ is set | M4c.7 |
| REQ-B2-29 | M4c.1: backups age out within 14 days; M4c.3a: logs age out within 30 days | M4c.1, M4c.3 |
| REQ-D1-01 | M4c.2: the §9.2 capper; M4c.3b: the §9.11 resources (both of "declares §9.1 to §9.11") | M4c.2, M4c.3 |
| REQ-D1-18 | M4c.4b: the `es-deploy` refusal and the workflow tag test | M4c.4 |
| REQ-D2-06 | M4c.2: the capper stop at $76.80; M4c.6: the checklist clause | M4c.2, M4c.6 |
| REQ-F3-07 | the checklist clause | M4c.6 |
| REQ-D1-06 | the outside scan, through REQ-F1-05 | M4c.10 |

**Landing on `main` (O2).** Pull requests of the chain land oldest first, when green, while the build runs; the operator
or the operator's merge tool does it, never a ticket. The chain is on `main` at every stage exit, before M1.10 and
before M4c.4, because `images`, `nightly`, the replay cache and the deploy run there (§11.6).

**Why:** M4 is cut in three so that a checkpoint precedes the deploy, and no deploy happens before M4c because an early
production VM would cost about $15 a week (derived, 15_E1 D1) and need operations before there is a product.

## 11.2 Stage map and ticket seams

(Plan for `decompose-spec`.) The seam list is an input to the partition, not the partition. Every id of stages M0 to M4c
sits in exactly one seam of its stage. Where two seams share a decision, the earlier one owns it. Ids are written
without the `REQ-` prefix.

**Kinds:** d, deterministic acceptance; ag, runs with real vendors and operator time; sk, skeleton whose body is written
after its gate; ⊕, merge target at `coarse`. The order of the rows is the order of work; a seam number only names it
(O2).

| Seam | Scope | Ids | Kind |
|---|---|---|---|
| M0.1 | Toolchain, `es.clock`, socket guard, `test` job, `db` pin | C1 01, 02 · C2 01 · D2 01 · E1 02, 03, 09, 10, 21 | d |
| M0.2 | Migration 0001, ids, schema tests, clone harness, migration lint | A2 10 · C1 03, 04, 26, 27 · D1 20 · E1 04, 18 · F2 01, 02, 15 | d |
| M0.3 | Queue and worker | A3 17 · C1 11 | d ⊕ M0.2 |
| M0.4 | Registry and rights resolution | A1 07 · A2 01–03, 05, 07, 09 · A3 09 · B2 07, 09, 12–17 · C1 09, 10 · C3 13, 21 | d |
| M0.5 | Discovery, ranged reader, pre-filter, fixture generator, fixture server, locator tool | A1 01, 02 · C3 02–05 · E1 05 | d |
| M0.6 | `extract` service, guard, metadata and clocks, `extraction-gate` | A1 03 · A3 25, 28 · C3 07–10 | d |
| M0.7 | `url_canon/1` and the dedup ladder (rung 3 behind its setting, off) | A1 04, 06 · A3 01, 02, 08 · C3 11, 12 | d |
| M0.8 | P1–P6, source port, embedding stage on FakeVoyage, counters, fakes | A1 05, 10 · A3 29 · B2 41 · C1 05, 20, 21 · C2 07, 27 · C3 01, 14, 16, 17 · E1 06, 15 | d |
| M0.9 | Evaluation skeleton, shared guard normalizer | D3 02, 04, 05, 08, 20, 26 · F3 08, 17 | d |
| M1.1 | API framework, endpoint registry, EP-16, EP-17, contract tests | A3 20, 21 · B1 01, 04–07, 09–14, 43 · C2 21 · C6 22 · E1 07 | d |
| M1.2 | Keys, scopes, roles (0002), throttles, GCRA, client IP, redaction | B1 02, 03, 44 · C1 22 · C6 09, 10, 12, 15–18 · F1 08–10, 12 · F2 11 | d |
| M1.3 | Projection, blurb switch (off), audited `policy set`, canary harness | A3 11 · B1 15, 16 · B2 01–03, 06, 37, 42 · E1 08, 17 | d |
| M1.4 | Retrieval tables, the `listable` writer, lexical leg | A3 04 · C2 02–06, 11 · F2 03, 13 | d |
| M1.5 | Voyage client, embedding worker, dense leg, Voyage budget | A3 06, 07, 24 · B1 22 · B2 26 · C2 08, 16, 19, 24 · C3 15 · D2 03 | d |
| M1.6 | Collapse, fusion, rerank, recency, frozen sets, EP-01, EP-07 | A3 03, 05 · B1 08, 20, 21, 29 · C1 06, 07, 23 · C2 10, 12–15, 17, 20, 25 · C3 20 · D2 10 | d |
| M1.11 | Early measurement on a throwaway VM (Q-78) | C2 29 | ag (H20) |
| M1.7 | Read predicates and window, suppressions, purge, retention | B2 18–20, 30, 31 · C1 08, 13, 14 · C3 24 · F2 04–08, 10, 16, 17 · F3 03 | d |
| M1.8 | Search evaluation tooling | A3 26 · D3 03, 06, 07, 09, 12 · E1 20 · F3 16 | d |
| M1.9 | Search evaluation run: S1, Opus reference sessions (H5), ρ, baseline, recordings | C2 09 · D3 01, 10, 14, 15 · F3 09–11, 19 | ag (H3–H5), two passes ⊕ M1.10 |
| M1.10 | `eval-replay` CI gate | D3 21, 22, 24 | d |
| M2.1 | EP-02, EP-03, aliases, provenance | A3 30 · B1 19, 23 | d ⊕ M2.2 |
| M2.2 | EP-04 similar documents; GS-M | B1 24 · C2 18 | d |
| M3.1 | Admission, quotas, metering, `rerank_daily` | A3 15 · B1 34, 37 · C1 16 · C6 19–21 · D2 04, 05 · F3 02 | d |
| M3.2 | EP-15, quota headers, idempotency | A3 16 · B1 33, 35, 36 · C6 23 · F2 09 | d ⊕ M3.1 |
| M3.3 | LLM module, prices, reserve and settle, pinned clients | A2 04 · A3 10, 14 · B2 10, 27, 38 · C1 15 · C4 01, 02, 04, 06, 16–18, 26 · D1 04, 09 | d |
| M3.4 | LLM budgets, pacing, shut-off | B1 28 · C4 19–21 · D2 02 · F3 01, 05 | d ⊕ M3.3 |
| M3.5 | Ask (JSON): pack, abstain, protocol, citations, gate, refusals, injection | A3 12, 13 · B1 17, 18, 26 · B2 04, 33, 34 · C2 22 · C4 03, 05, 07, 08, 10, 11, 23, 24, 31, 32 | d |
| M3.6 | Ask streaming, deadlines, leases, disconnect | B1 27 · C4 09, 12, 13, 28 · D1 13 · F1 13 | d |
| M3.7 | Summaries and the versioned policy configuration | B1 25 · B2 05, 35 · C1 24 · C4 14, 15 | d |
| M3.8 | Answer evaluation tooling | D3 18, 19, 23, 30 · F3 13–15, 18 | d |
| M3.9 | Answer evaluation run: pilot, answer labels (H7), R1–R3, prompt v2, recordings | C2 28 · C4 27 · D3 11, 13, 16 · F3 12 | ag (H6, H7), two passes ⊕ M3.8 |
| M4a.1 | Monitors API, lifecycle, dry run, limits | B1 30 · C5 04, 05, 07, 08, 16 | d |
| M4a.2 | Sweep, match rule, polling; the monitor query shapes | A3 18 · B1 31 · C1 25 · C5 01–03, 06, 15, 17 | d |
| M4a.3 | SSRF-guarded client | C5 13, 14 | d ⊕ M4a.4 |
| M4a.4 | Outbox, signing, retries, suspension | A3 19 · B1 32 · C5 09–12 | d |
| M4a.5 | MCP transport, authentication, catalog, errors, limits | A3 22 · B1 38, 40, 42 · C5 19–24, 27, 29 | d ⊕ M4a.6 |
| M4a.6 | MCP rendering, `ask_news`, resources, footprint | B1 39, 41 · C5 25, 26, 28, 31 | d |
| M4b.1 | GitHub sign-in, sign-up gates | B2 28, 44 · C6 01–05 | d |
| M4b.2 | Sessions, CSRF, key and account pages, deletion, export | A3 23 · B2 29 · C6 06–08, 11, 24, 33 | d |
| M4b.3 | Docs, coverage page, changelog, notices | A1 09 · B2 43 · C6 25, 26, 29, 30 | d ⊕ M4b.4 |
| M4b.4 | Legal pages, notice entry and checklist, leak report, operator commands | B2 21, 22, 24, 25, 36, 39, 40 · C6 13, 14, 27, 28, 31 | d |
| M4c.1 | Infrastructure as code (mock tests); evaluation bucket | D1 01, 02, 05, 06, 17, 18, 21, 25 · D2 06 · F3 07 | d |
| M4c.2 | Budget capper | D1 03 · F3 06 | d ⊕ M4c.1 |
| M4c.3 | VM bootstrap, secrets, health, logs, alerts | B1 45 · C1 29 · C4 25 · C6 32 · D1 15, 24, 26–29 · D2 08 · E1 14 | d |
| M4c.4 | `deploy.yml` and `es-deploy`; proxy, certificates, host firewall, `es-edge`, probe script | C1 30 · D1 14, 16, 19 · F1 02–07, 14–17, 19, 22 | d |
| M4c.5 | Safety records, restore gate, user-state copies, `es-restore`, drill mode; local drills | A3 27 · B2 32 · C1 17, 18 · D1 22, 23 · F2 12 | d |
| M4c.6 | Runbooks, launch checklist, reconciliations | B2 23 · C4 22, 29 · D1 30–33 · D2 09, 11, 12 · E1 19 · F1 23, 24 · F3 04 | d |
| M4c.9 | Launch-readiness code on fixtures: the benchmark job and report (REQ-C2-23, D3-25), the fixture benchmark of REQ-C3-19, the recorded three-file backfill | C2 26 · C3 18 · D3 29 | d |
| M4c.10 | Live acceptance after the first deploy: every "on the VM" clause of M4c.1 to M4c.6, the first restore drill, the live capper test | C1 19 · D1 08, 10 · F1 01, 11 | ag (H8, H11, H12, H15, H18) |
| M4c.7 | Launch readiness run on the VM: readout of the backfill, benchmarks, R6, θ if ready (REQ-C5-06), hosted-client check | C2 23 · C3 19 · C5 30 · D3 17, 25 · F1 25 | ag (H6, H18, H19) |
| M4c.8 | First-month fold (§11.11.3) | D2 07 · D3 27 · E1 22 | sk (GATE-G3) |

**Decisions that sit in an earlier seam (O1):**

- **M1.3 builds the audited write path** `es-admin policy set` (Part 02 §2.3: one transaction, value, version and
  `audit_log` row). Two rules need it before REQ-B2-05 (M3.7) completes the command and M4b.4 the rest of
  Part 08 §8.12: the blurb switch has no other writer (REQ-E1-17), and H3's date must reach
  `voyage_training_opt_out_at` before the first Voyage call in M1.9 (REQ-B2-26).
- **M1.2 owns migration 0002** (roles and grants, Part 03 §3.2).
- **M4c.5 builds the safety-record function** (Part 03 §3.11.1) and calls it from the operations that M0.4, M1.2, M1.3,
  M1.7, M4b.2 and M4b.4 built (O2).
- **Other operator commands (O2):** M0.8 builds `backfill seed`, `ingest-file skip` and `job cancel`, and M1.3 builds
  `outlet flag`, because Parts 02 and 04 use them before M4b.4 completes Part 08 §8.12's table.
- **M1.4 builds the read lints** of REQ-C1-08 and REQ-F2-16 with the first search query, so M1.4 to M1.6 are written
  under them; M1.7 keeps the ids and the rest of their acceptance (O2).
- **Two passes (O2).** H5 and H7 are gate-status items inside M1.9 and M3.9, not cuts between tickets. Pass 1 runs to
  the exported packets or the pilot, records the deferral and opens its pull request; the ticket is listed under RETURN
  PASS. After the operator's work the same ticket is re-run, which is idempotent, and finishes.
- **M4c.1 to M4c.6 and M4c.9 are offline** (mocks, Compose, containers). H18 is the first deploy, M4c.10 reads the live
  host, H19 starts the backfill, and M4c.7 reads its result (O2).
- **M1.7 carries REQ-F2-16 and REQ-F2-17.** M0.2's `migrate` already seeds `window_days`, because admission in M0.8
  reads `search_window()`.

**Counts** (estimates for planning):

| Item | `balanced` | `coarse` |
|---|---|---|
| Runnable seams | 50 (9, 11, 2, 9, 6, 4, 9) | 40, after the 10 ⊕ merges |
| Skeleton | 1 (M4c.8) | 1 |
| Build gates | 3 | 3 |
| HUMAN markers | 17 (H2 to H8, H11 to H15, H17 to H21) | 17 |
| Tail rows | 9 | 9 |
| **Chain rows** | **80** | **70** |

Q-82 rules `balanced` with the full tail; T7 (20 to 35 tickets) holds in part (Appendix F). About 12 ids a ticket would
be needed to reach 35 tickets, which overflows the Ask, MCP and pipeline seams. The cuts of Q-81 empty no seam: they
take three ids, all of them in M4c.4, and Q-78 adds one seam and one HUMAN row; Q-99 adds the HUMAN row H21. M4c.4 carries 16 ids;
`decompose-spec` may split it into release path and edge. Only M1.11 and M4c need cloud credentials. M1.9 and M3.9 need
the operator's vendor keys and time.

## 11.3 Repository layout, import and clock rules

(E1 02, 21.) One Python 3.14 project, one lock file with hashes, one deployable image.

```text
pyproject.toml, uv.lock    Python 3.14; extras dev, eval, ops; hash-locked
Makefile                   up, test, lint, fixtures, openapi, canary, eval-replay, s1
Dockerfile                 the app image (api, worker, extract, migrate); excludes eval/, tests/, ops/infra/
compose.yaml               local stack, one api; compose.prod.yaml: Part 03 §3.1
docker/db/                 FROM the base digest of Part 03 §3.1
es/clock.py                the only wall-clock reader
es/config/                 settings, policy_config reader, quotas.toml loader
es/ids.py                  restore-stable UUIDv7, typed prefixes
es/db/                     pool, roles, snapshot transactions, raw-SQL repositories, migrations/NNNN_*.sql, migrate.py
es/domain/                 Observation, Tombstone, rights types
es/registry/               outlet registry versions
es/sources/                port.py; ccnews/ (S1-S4); episteme/ (contract only, refuses to enable)
es/ingest/                 canon, admission, rights, dedup, write, embed, publish (P1-P6)
es/search/                 lexical, dense, fuse, collapse, rerank, recency, frozen, similar, pipeline
es/guard/                  verbatim normalizer and guard (Part 10 §10.11)
es/llm/                    client, prompts/, pack, gate, stream, summaries, spend
es/vendors/                voyage (opt-out guard), github, host-pinned HTTP clients
es/monitors/  es/mcp/      Part 07
es/shell/                  keys, oauth, sessions, csrf, limits, admission, metering, usage, accounts, legal
es/api/                    app, registry.py (the endpoint registry), envelope, problems, versioning, openapi, routes/
es/console/                pages and one CSS file
es/worker/                 queue and jobs
es/extract/                the extract service (Part 04 §4.6)
es/ops/  es/obs/           migrate_and_gate, safety records, healthz, es-admin; logging and metrics
config/                    quotas.toml, prices.toml, policy_defaults.toml, edge.toml
data/registry/             us-outlets v1 (from docs/research/data/us-outlets.csv); v2 (the Q-31 row)
legal/<doc>/<date>.md      terms, acceptable-use, privacy
docs/                      spec, ledgers, notes, build/, tickets/, adr/, api/ (OpenAPI per version), site/
eval/                      package es_eval: harness, golden/, manifests/, fixtures/ci/, reports/, ledger.jsonl,
                           vendor_passes.toml
tests/                     unit/, db/, pipeline/, contract/, canary/, fixtures/{warc,locators,listings,streams}, fakes/
ops/                       infra/ (Pulumi), capper/, vm/ (Part 09 §9.9's host files), Caddyfile, postgresql.conf,
                           runbook/, launch-checklist.md
.github/workflows/         ci, extraction-gate, eval-replay, images, deploy, nightly
```

The tree doubles as the spec's integration anchors; a ticket confirms them at build time.

| Rule | Detail | Checked by |
|---|---|---|
| Anthropic | only `es/llm` imports `anthropic` (evaluation reaches Claude through it) | import lint |
| Evaluation vendors | `openai` is imported only under `eval/`, and `google-genai` nowhere (S-102, Q-104; Part 10 §10.15) | import lint; image test |
| Ingest | `es/ingest` imports neither `warcio` nor `lxml` (Part 03 §3.12) | import lint |
| Clock | only `es/clock.py` reads the wall clock. Code receives a clock object, so tests can set it | clock lint |
| Database time | predicates use the transaction clock (Part 03 §3.4, §3.5). Tests age rows; they do not move the database clock (O1). Evaluation databases follow Part 10 §10.6 | review |
| Public surface | routes, OpenAPI operations, MCP tools and metering ids appear only through `es/api/registry.py` (Part 01 §1.2.3) | registry check (§11.5) |
| Name | the evaluation package is `es_eval`, so it does not shadow the built-in `eval` | layout test |
| Migration 0001 | `es/db/migrations/0001_init.sql` equals `docs/design/schema/0001_init.sql` by SHA-256 (Part 03 §3.2.2) | unit test |

**Clock lint.** It refuses, outside `es/clock.py`: `datetime.now`, `datetime.utcnow`, `datetime.today`, `date.today`,
`time.time`, `time.time_ns`, and any import of these names. `time.monotonic` is allowed for durations (O1).

**Lock baseline** (measured 2026-12-01, 15_E1 F3). Every planned dependency resolved to a CPython 3.14 binary wheel for
CI, the VM and a laptop: 101 product pins, 19 dev, 23 evaluation, 57 operations. The product and dev sets installed and
imported under 3.14.10.

| Set | Pins that were resolved |
|---|---|
| product | fastapi 0.165.0, uvicorn 0.55.0, uvloop 0.23.0, pydantic 2.14.4, psycopg 3.3.9 (binary), psycopg-pool 3.3.3, httpx 0.29.0, anthropic 2.16.0, voyageai 0.6.0, trafilatura 2.0.0, warcio 1.8.2, lxml 6.2.1, py3langid 0.4.0, tldextract 5.4.0, mcp 2.3.0, jsonschema 4.26.0 |
| eval | openai 3.61.0, bm25s 0.3.17, tiktoken 0.14.0; `google-genai` left the set under Q-104 |
| ops | pulumi 3.278.0, pulumi-gcp 10.5.0, functions-framework 3.10.2 |
| dev | pytest 9.2.0, hypothesis 6.170.27, ruff 0.17.6, mypy 2.4.1, trustme 1.2.1 |

Where another part pins a version (Part 04 §4.6, Part 07 §7.9), that pin governs. **Why one project:** there is one
deployable, and the ticket chain stacks in one repository.

## 11.4 Tests, fixtures, fakes, where evaluation runs

(E1 03, 04, 05, 06, 20.)

### 11.4.1 Layers

| Layer | Runs | Covers | Rules |
|---|---|---|---|
| Unit | every push | canonicalizer, fingerprints, RRF, GCRA, guard, line protocol, pacing, signatures, SSRF tables | pytest and hypothesis; no I/O; fake clock |
| Postgres | every push | migrations, roles, queue fences, snapshot clock, triggers, quotas and spend at their edges, retention, sweep | real commits; one clone per test |
| Pipeline | every push | S1–S4 and P1–P6 end to end; kill-and-resume; the adapter contract with a fake change feed | a loopback fixture server with `Range` and `If-Range`; the fake Voyage |
| Contract | every push | OpenAPI, wire shapes, problems, the registry check, MCP conformance | §11.5 |
| Canary | every push | every registry entry, surface and sink | §11.5 |
| Evaluation tier 1 | every push | Part 10 §10.12 | no network |
| Real text | `nightly`, `eval-replay` | extraction realism, rights shares, the dedup cases of Part 04 §4.9, the MRR fixture of REQ-C2-04, search regression | locator fixtures; recorded vendor output |
| On the VM | M4c, then by trigger | CPU, latency per mode, Voyage latency, time to first sentence, restore time, the probe | REQ-C3-19, C2-23, D3-25, C1-19, D1-16 |

- **Latency is measured on the VM only.** CI checks plan shapes and buffer counts (Part 10 §10.12).
- **Randomness and time** are seeded and injected.
- **`make test`** runs the `test` job's list locally, so a red build is reproducible without CI minutes.

### 11.4.2 Database tests

- **Image.** The production `db` digest in REQ-E1-04 is the base digest that `docker/db` builds `FROM` (Part 03 §3.1),
  read from that file so there is one pin. The `test` job holds no cloud credential and so cannot pull the built image
  from M4c's registry; instead `images` migrates and runs the schema tests on the built `db` image before it is pushed
  (O1).
- **Clones.** One session template is migrated once and cloned per test with `CREATE DATABASE … TEMPLATE … STRATEGY
  FILE_COPY`, with `fsync`, `synchronous_commit` and `full_page_writes` off. The template is rebuilt when a migration
  checksum changes.

Median and maximum clone time is 17 and 21 ms that way, against 24 and 42 ms with `WAL_LOG`, and 84 and 148 ms for
`FILE_COPY` with durability on; a drop takes 7 ms (measured, 15_E1 F4: 20 clones on a laptop, an earlier composed
schema). Rollback isolation is not used, because the queue, the snapshot clock and the triggers need real commits.
A container per test costs 1.3 s. When the database layer passes 3 minutes in CI, `pytest-xdist` joins with one
template per worker.

### 11.4.3 The socket guard

A session fixture replaces `socket.socket.connect`, `connect_ex`, `sendto` and `socket.getaddrinfo`. It admits loopback
addresses and Unix sockets (event loops use them), and raises otherwise (O1 on the mechanism). Postgres connections are
made by libpq, which the guard cannot see, so the database fixture refuses a DSN whose host is not loopback (O1). Tests
that need the network carry the mark `network`; the default selection excludes it, and only `extraction-gate`,
`eval-replay` and `nightly` select it. A marker audit fails on a `network` test outside their directories.

### 11.4.4 Fixtures

No third-party article text, HTML or headline is committed (I-6).

| Class | What | Lifetime |
|---|---|---|
| **Synthetic WARC** | pages authored for the project, over reserved names (`*.example`, `*.test`) mapped by a **test registry**; built byte-identically by a committed generator. They cover: hosts listed, unlisted and denylisted; languages; wire datelines; paywall JSON-LD; `noai` and `X-Robots-Tag`; `Content-Signal`; snippet directives; cross-domain canonicals; menu pages; every date source; mirror, reprint, shared-quote and trimmed-wire pairs; canaries | committed |
| **Locator** | real CC-NEWS records named by WARC path, offset, length and payload SHA-256, with no text; materialized by range read into a cache outside the repository | each copy deleted within 97 days **of its fetch** (Q-57); never committed, backed up or uploaded |
| **Recorded vendor output** | `warc.paths.gz` listings; fake Voyage vectors and rerank scores; at most 30 Claude outputs (Part 10 §10.12); GitHub and webhook exchanges | committed |

- The bound is per copy: S1, the CI cache and developer caches are all copies. Each cache entry records its fetch
  time; a read of an older entry is refused, and `es-eval cache purge` deletes it (Part 10 §10.6).
- The serving corpus keeps its own rule (Part 02 §2.12).
- The real outlet registry is tested by round-tripping its rows (REQ-C1-10). No fixture page imitates a real outlet.
- Where a note says "recorded WARC", a behavior test uses a synthetic fixture and a realism test a locator fixture.

### 11.4.5 Fakes

Real clients are built only when `ES_MODE` is not `test` **and** their secret file exists (O1 on the mode name; `drill`
refuses them too, Part 09 §9.10). Every fake records its inputs, which the canary suite scans.

| Fake | Behavior |
|---|---|
| FakeVoyage, **projection** mode | 1,024-dimension vectors from a seeded random projection of hashed token counts, so overlapping text has a higher cosine; rerank scores by lexical overlap. Deterministic |
| FakeVoyage, **replay** mode | strict: keyed by `sha256(model, dims, input_type, text)`; a miss fails `unrecorded-call` |
| FakeVoyage faults | timeout, 429, 5xx, a batch answered 400 |
| FakeClaude | replays recorded event streams; exact `count_tokens`; request snapshots; the scripted cases of Part 06 §6.13, with fabricated markers, URLs, normative cues and unsupported numbers among them |
| FakeGitHub | authorize, token, `GET /user`, revoke; a secret-scanning sender with a test key pair |
| Receiver, resolver | a webhook receiver (2xx, 4xx, 410, `Retry-After`, a redirect to the metadata address); a rebinding resolver; trustme certificates |
| Clock; GCP | `es.clock` time travel; Pulumi mocks and sample budget messages |

Live sandbox keys are never used in CI (REQ-C4-28, REQ-D3-08).

### 11.4.6 Where evaluation runs

Evaluation, S1 included (Part 10 §10.6), runs on the build machine with keys from the operator's local environment file.
No stage before M4c needs a cloud credential, but for the throwaway VM of M1.11, which the operator's own login creates
and deletes; no workflow before M4c uses one. Evaluation must sit beside the operator's keys and sessions (Q-71), which
a remote machine would not. A spot VM for S1 stays optional if bandwidth is short; it needs H8 early, and the database
then moves to the build machine by `pg_dump`. VM-class measurements (REQ-C3-19, C2-23, D3-25) run on the production VM
at M4c, after REQ-C2-29's early one. Reconsider this when S1 passes its 97-day bound or the build machine cannot hold
its database (about 4.5 GB, derived).

## 11.5 Contract tests, the canary, the blurb flag in both states

(E1 07, 08, 17.)

### 11.5.1 Contract tests

The OpenAPI 3.1 document that the app generates and post-processes is the contract.

| # | Check | Fails on |
|---|---|---|
| 1 | Registry: registry ↔ route ↔ operation ↔ MCP tool (REQ-B1-01, C6-22, C5-23) | a member without its counterparts |
| 2 | Responses: every response in the integration tests is validated against its schema (JSON Schema 2020-12); errors against the problem schema; SSE events against their event schemas | an undeclared, missing or retyped field |
| 3 | Wire shapes: `docs/api/openapi-<version>.json` is committed for each dated version; CI regenerates and compares | any change that is not additive (REQ-B1-07, A3-21); a deleted operation |
| 4 | Verbatim classes: every response field carries `x-episteme-verbatim` (Part 01 §1.9.3) | a missing class, a field fed from the body, a float array, an image URL (REQ-B2-01, -37, -42) |
| 5 | Registry snapshots: problem slugs and notice codes (REQ-B1-05) | an unreviewed change |

### 11.5.2 The canary suite

One M1 ticket (M1.3) owns `tests/canary/`; later tickets add cases. A registry entry, MCP tool, webhook event, console
route or log sink without a case fails the suite. The suite runs on every push and at every stage exit, where `make
canary` writes the coverage and the result into the exit report that each gate quotes.

Each canary is one invented lowercase word of letters and digits, unique per class and fixture document, so that no
stemmer or normalizer splits it (O1).

| Canary | Planted in | May reach | Never reaches |
|---|---|---|---|
| `BODY` | full-text bodies | FakeClaude, for documents eligible by Part 02 §2.5; FakeVoyage (Q-35); `document_texts` and `search_text` | REST, SSE, MCP, webhooks, console, problems, logs, metrics, `usage_events`, `spend_calls`, `safety/`, `userstate/`; a scripted copy is dropped by the gate |
| `TEASER_BODY` | bodies seen at extraction of wire or paywalled pages | nothing | everything above, the two fakes and every table (REQ-C3-14, C4-31) |
| `DENY_BODY` | bodies with `ai_input = deny` | FakeVoyage (Q-63); the two tables of `BODY` | FakeClaude; every surface; any payload for an evaluation vendor (REQ-F3-16) |
| `DENY_TEASER` | headline and description of a teaser-only document with `ai_input = deny` (O2) | where `DESC` may be, without FakeClaude; the headline also every surface | FakeClaude; any payload for an evaluation vendor, judges included (REQ-D3-09) |
| `DESC` | publisher descriptions | `documents`, `search_text`, FakeVoyage, and FakeClaude for eligible documents; `publisher_blurb`, truncated, only with the switch on | every surface while the switch is off |
| `QUERY` | `q`, `question`, `query.q` | the request log, `monitors.q` with its derived `query_tsq` and their copies in `userstate/`, `idempotency_records`; FakeVoyage, and FakeClaude for Ask | usage tables, metrics, webhooks, `spend_calls`, the proxy's log (REQ-F1-14) |
| `KEY`, `TOKEN`, `SECRET` | an `esk_` key, a GitHub token, a secret file, a webhook secret | the one response that reveals a new key or webhook secret | tables (`idempotency_records` included, REQ-F2-09), logs, response headers, URLs, `docker inspect` |

The retention of the allowed stores is Part 02 §2.12. `docker inspect` and the proxy's log are scanned by the Compose
tests of `nightly`.

### 11.5.3 The blurb switch

Part 02 §2.3 owns the switch. From M1 the display, contract and canary tests run with `display_publisher_description`
off and on. A lint finds every statement that writes `policy_config` and fails unless it is the audited command path,
the seed or `es-restore` (Part 03 §3.11.3). The switch ships off and turns on only after a recorded operator ruling
(Q-22, Q-40; §11.11.2).

## 11.6 CI and its minutes

(E1 09, 10.) GitHub Actions on `ubuntu-24.04` 2-core runners. A new push cancels the running jobs of its ref. Nothing
merges without a green `test` (H2's branch protection).

| Job | Trigger | Content | Network | Budget |
|---|---|---|---|---|
| `test` | every push and pull request | `uv sync --locked`, `uv lock --check`, ruff, mypy, the lints of §11.3, the migration lint (REQ-D1-20), the 0001 hash test, `worksheet.py --check`, unit, Postgres, pipeline, contract, canary, evaluation tier 1; MCP conformance from M4a.5; the docs build from M4b.3 | package cache only | ≤ 8 min |
| `extraction-gate` | pull requests touching extraction or `uv.lock`; weekly | Part 04 §4.6: the benchmark is fetched by commit and hash at setup, then tested offline | GitHub at setup | ≤ 4 min |
| `eval-replay` | pull requests touching `es/search`, `es/llm`, `es/ingest`, migrations or `eval/`; nightly when `main` changed | Part 10 §10.12 | Common Crawl, in the materialize step | ≤ 6 min |
| `images` | pull requests touching `Dockerfile`, `docker/`, `uv.lock`, a Compose file or `ops/`; from M4c.4 also every merge to `main` | build `app` and `db`; image content test (REQ-E1-02, F3-17); migrate and schema tests on the built `db`; `caddy validate`; `nft -c`; from M4c.4, on `main` only, push by digest through Workload Identity Federation and keep `release.json` (Part 09 §9.9) | registries | ≤ 5 min |
| `deploy` | the operator's dispatch on `main`, with `action` `deploy` or `rollback` (Q-77) | the steps of Part 09 §9.9; it runs no test and no probe | Artifact Registry, Compute Engine, IAP | about 5 min (assumed) |
| `nightly` | when `main` changed | locator tests; the `es-deploy` Compose test (REQ-D1-19); once a week the `tls internal` Compose test (REQ-F1-15); the Compose canary scans; the minutes report | Common Crawl | ≤ 15 min |

- **Docs-only changes skip `test`.** "Docs" is `docs/` without `docs/api/`, `docs/site/`, `docs/design/schema/`,
  `docs/design/capacity/` and `docs/research/data/`, whose files are inputs of the build (the last three O1). A skipped
  `test` reports success, so that branch protection does not block ledger and ticket commits. The public-safety lint
  (`tests/lint/public.py`) still runs on a docs-only change, before the classification.
- **`images` is path-filtered** on pull requests, so that the image content test of M0.1 and M0.9 runs before a merge
  (O2), and runs on every merge from M4c.4 (O1). The note's minutes do not count it.
- **No cloud credential** exists in CI before M4c (REQ-E1-20), and none ever in `test`.

**Minutes** for a busiest month that holds the whole build:

| Item | Runs | Minutes | Evidence |
|---|---|---|---|
| `test` | about 45 tickets × 4 pushes × 8 min | 1,440 | derived, 15_E1 D10 |
| `eval-replay` | | 465 | assumed, Part 10 §10.12 |
| `extraction-gate` | about 10 × 4 | 40 | derived |
| `nightly` | about 20 × 12 | 240 | derived |
| `images` | about 15 × 5, path-filtered | 75 | derived, assumed run count (O1) |
| **Busiest month** | | **about 2,260** | against about 2,000 included (documented, 14_D3 F7) |
| Typical build month; after launch | | about 1,600; under 600 | derived, 15_E1 D10, before the rows for `eval-replay` and `images` changed |

- **The report** (`nightly`) logs the month's minutes. Above **1,800**, `nightly` and the scheduled `eval-replay` run
  weekly until the month ends (Q-59). That saves about 190 and 100 minutes (derived), so the busiest month lands near
  1,970.
- **No spending increase** (Q-59). If the included minutes still run out, nothing merges until the month turns; work and
  `make test` go on locally, and no ticket claims a CI result (O1).

## 11.7 Migration ownership

(E1 18.) The runner, the roles and the checksum rule are Part 03 §3.2; expand-then-contract is Part 09 §9.9.

| File | Seam | Content |
|---|---|---|
| 0001 | M0.2 | the whole schema, byte for byte `docs/design/schema/0001_init.sql`; applied as 17_F2 F1 records |
| 0002 | M1.2 | roles, grants and role settings |
| any other | the ticket whose rule needs it | additive only, one number per ticket |

- An applied file never changes; a wrong migration is followed by a later one. A change to 0001 itself is a spec
  amendment, made before any database holds data worth keeping.
- The chain is serial, so two tickets never take one number. The runner refuses a gap (Part 03 §3.2.2).
- The migration lint (REQ-D1-20) runs from M0.2, before the second file exists.

## 11.8 Human prerequisites

(E1 11.) Each row is one marker file naming the tickets it blocks; the owner is the operator. Nothing is ticked or
signed by an agent.

**Deferral rule.** A ticket that runs before its row is ticked opens a deferral, reports "gate pending" and withholds
the claim: never a failure, never an invented pass. M1.9 without H3, for example, reports no ρ.

| Row | Action | HP item; ruling | Blocks | When |
|---|---|---|---|---|
| H2 | the repository under the operator's own account, which alone may write to it; branch protection requiring `test`; no Actions spending increase. Two steps (Q-98): first the repository, the protection of `main` and the spending setting; then, after M0.1's first CI run, `test` added as the required check, because GitHub offers a check for branch protection only once it has run. The second step is done before the first pull request lands | HP-10; Q-47, Q-59, Q-77, Q-98 | M0.1 (first step); the first landing on `main` (second step) | M0 entry; the second step after M0.1's first CI run |
| H3 | Voyage: payment method; training on API data switched off, its date written to `voyage_training_opt_out_at` of the evaluation database; the one Voyage project, which serves evaluation and production alike (Q-100), with the limits of Part 09 §9.2; its evaluation key in the local environment file | HP-8; Q-41, Q-100 | M1.9 (first Voyage call); GATE-G1; GATE-G3 | before M1.9 |
| H4 | the evaluation key in the local environment file only: OpenAI (judge, Sol and Astra). Its terms re-read and the pass recorded (Part 10 §10.15); `store: false` and batch deletion confirmed | Q-64, Q-70, Q-104 | M1.9; GATE-G1 | before M1.9 |
| H5 | Opus reference labeling: the account's model-improvement setting is off (or the account is Team or Enterprise), with the date in the marker, and no Anthropic API key is in the environment; the operator starts the sessions with one loop command (Part 10 §10.8). About 10 min of attention and some hours unattended, and a second sitting at least a day later for the retest; $0 API (assumed) | Q-56, Q-71 | M1.9's second pass; GATE-G1 | during M1.9 |
| H6 | an evaluation Anthropic key in a workspace separate from the product's, local environment file only | Q-27 | M3.9; GATE-G2; M4c.7 (R6) | before M3.9 |
| H7 | settle about 40 answer-label disagreements (17 to 83), about 40 min (assumed, Part 10 §10.10). Until the operator does, three blind Opus reads settle them (§10.10; Q-113): M3.9's second pass reads that settlement, the row stays open, and an operator settlement made later replaces the model's | Q-56, Q-113 | M3.9's second pass; GATE-G2 | during M3.9 |
| H8 | the GCP project on Episteme's billing account with budget rights | HP-4; Q-25 | M4c.1 | before M4c.1; creating the project early costs nothing |
| H11 | secret versions: the product Anthropic key (workspace limit $22), a second API key of H3's Voyage project for production, apart from the evaluation key (Q-100: no second project; Q-102: a second key, so a leaked evaluation key is revoked without stopping production), the GitHub OAuth apps (Part 08 §8.1), `es-app-keys`, `es-db` | HP-7, HP-C6-1; Q-100, Q-102 | H18 | M4c |
| H12 | the alert role address and the Cloud Monitoring app | HP-11; Q-47 | H18 | M4c |
| H13 | Episteme's entity and DMCA agent registered with alternate names, the registration date in configuration; legal, privacy and abuse addresses (mail to the legal one is the notice intake, Q-81) and the provider that receives their mail, which the privacy page names (Q-93); governing law. Values stay outside the repository (Part 08 §8.10). Until the entity exists the operator waived the entity, the agent's registration and its date, and governing law (Q-112); what remains owed is the operator's own name for the pages, one contact address for legal, privacy and abuse mail, and its mail provider | HP-9, HP-C6-2; Q-39, Q-93, Q-112 | GATE-G3 (REQ-C6-27, B2-23) | during M4b |
| H14 | approve the rendered Terms, Acceptable Use and Privacy texts and set their effective dates | HP-14; Q-40 | GATE-G3 | after M4b.4 |
| H15 | find the zone's host, add the three records of Part 09 §9.3, note them in Episteme's DNS plan, accept the certificate authority's subscriber agreement | HP-3, HP-F1-1; Q-98 | H18 (first proxy start); GATE-G3 | before H18 (Q-98). The A record names the static address that H18's `pulumi up` creates, so unless the operator reserves the address earlier it is added within H18, after `pulumi up` and before the first proxy start |
| H17 | GitHub secret-scanning enrolment; the feature stays behind its flag until then | HP-C6-3 | nothing | after launch, optional |
| H18 | first deploy (O2): `pulumi up` with the program of M4c.1, host files installed (RB-10), `main` deployed by the operator's first start of `deploy.yml`, the operator's probe on the staging and then on the production certificate | HP-4; Q-77 | M4c.10; GATE-G3 | after M4c.9 |
| H19 | production Voyage (O2): the opt-out date of H3's project (Q-100) written to `voyage_training_opt_out_at` of the production database, then `es-admin backfill seed`, about 20.5 h unattended | HP-8; Q-41, Q-100 | M4c.7; GATE-G3 | after M4c.10 |
| H20 | the GCP project of H8 created early, with leave to create one e2-standard-2 VM and its disk and to delete them the same day, under the operator's own login; about $2 to $4, once, at build time | HP-4; Q-25, Q-78 | M1.11; GATE-G1 | before M1.11 |
| H21 | the build agents' read access to the Episteme repository (Episteme-r2) confirmed, and the commit to port from named: §11.12 cites `7f69402d` and the research read another commit, so the operator pins one, recorded in the row's readout. M0.4, M0.6, M0.7 and M0.9 port from that commit, and M3.5 ports Part 06 §6.5's normative cue list from it (Q-102) | Q-99, Q-102 | M0.4, M0.6, M0.7, M0.9, M3.5 | before M0.4 |

| Not scheduled | Reason |
|---|---|
| H1 | closed: the domain renews automatically (Q-45; HP-1) |
| H9, H10 | removed: no DNS move and no origin certificate (Q-44, Q-61; HP-2, HP-5, HP-6, HP-13) |
| H16 | void: no committed-use discount (Q-26, Q-54; HP-12) |

The mapping of HP-C6-1 to HP-C6-3 and HP-F1-1 is O1's (S-106).

## 11.9 Build gates GATE-G1 to GATE-G3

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

## 11.10 `decompose-spec` parameters, invariants I-1 to I-16, out of scope

(E1 13.) `docs/decomposition-prompt.md` carries this section.

```text
decompose-spec spec=docs/episteme-search-spec.md build_name=episteme-search dispatch_target=headless
  granularity=balanced mode=seed tail=full sequence_prefix=true ledger=true tickets_dir=docs/tickets

req_id_pattern: REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}
```

| Input | Value |
|---|---|
| `balanced` | about 8 ids a ticket (Q-82, with the full tail) |
| Line required by `tail=full` | "REC.1 reads live state (the deployed service's alerts, uptime check, last restore drill and budget configuration), because the chain ends in a public deploy. REC.2 reads committed state only. REC.3 reads committed state and the check state of the chain's pull requests." Amended by Q-114: the line's last sentence read "REC.3 reads Episteme-r2 at a pinned commit for E-1 to E-7", a read withdrawn with §11.12 |
| Markers | the 17 HUMAN rows of §11.8; GATE-G1 to GATE-G3 |
| Landing | chain pull requests land on `main` oldest first, as §11.1 states; tickets never merge and never start `deploy.yml` (Q-77) |
| Skeleton | M4c.8, after GATE-G3. The tail does not wait for it; until it runs, its three ids are reported open (O1) |
| Seams | §11.2, as an input to the partition |
| Revision | the plan is revisable at run time |

`docs/decomposition-prompt.md` is frozen and keeps the ratified tail line; the line above, as amended by Q-114,
supersedes it (REQ-E1-13).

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

## 11.11 Graduation map and first-month fold

(E1 14, 22.) Every trigger's metric is emitted, with an alert or report, before GATE-G3. Leaving one VM is an operator
ruling under K7. A money figure is a list price a month (documented, 12_D1 F6) unless labeled.

### 11.11.1 Triggers

| Component | Trigger | Metric | Move | Decides |
|---|---|---|---|---|
| Dense leg | Part 05 §5.12.3's: VM p95, corpus size, or ρ after C = 1,000 | REQ-C2-23, D3-25 | HNSW per REQ-C2-26; embedding partitions return with it. The window ladder comes first | operator, at a ticket |
| Lexical leg | Part 05 §5.12.3's: VM p95 or the BM25 gap | REQ-D3-25, -15 | the `pg_textsearch` spike | a ticket |
| Rescoring | ρ < 0.97 | REQ-C2-09, D3-14 | Part 05 §5.3's ladder for C; at its end the operator decides (Q-88) | a ticket |
| Hot set | 3.5 GB opens a ticket; 4.0 GB alerts | REQ-D2-08, C1-29 | Part 10 §10.2: confirm on the VM, the levers (to about 2.15 M documents by the worksheet, about 2.0 M by the bytes of 17_F2 F7; derived), then shorten `window_days`. Below 30: ask. Never a larger VM (Q-43) | RB-8; operator below 30 |
| Disk | data disk ≥ 70% | REQ-C1-29 | online resize (RB-8) | operator |
| CPU | sustained > 70% | REQ-D1-27 | t2d-standard-2, +$12.76; the $100 cap does not carry it at the ruled budgets, so a ruling precedes it (S-92) | operator |
| Rerank money | refused on > 10% of eligible pages for a month | REQ-C2-16 | rebalance `voyage_month` against `llm_month` | operator |
| LLM budget | exhausted on > 5 days in a month | REQ-C4-25 | weigh a higher cap against K6 | operator |
| Ask latency | p99 > 80 s | REQ-C4-25 | lower the deadline (Part 06 §6.7) | a ticket |
| Declines | `model_declined` > 0.5% of Ask turns in a week | REQ-C4-25 | the refusal fallback (Q-52) | operator |
| Monitors | lag > 15 min, or a window > 30 s | REQ-C5-17 | smaller windows, then step 1 below | a ticket |
| Floods | two in 30 days, or more than 4 h of service lost to floods in a month | `edge-flood` (Part 09 §9.11); incident notes (RB-3) | a ruling on a network in front of the VM, which would replace Q-61 | operator |
| Egress | ceiling alert 30 GiB, shut 60 GiB (Q-67); real egress > 20 GiB a month | `web_tx` (Part 09 §9.7); monthly cost review | find the source (RB-7); above 20 GiB revisit the shaper and the ceiling | operator |

| Past one VM | Trigger | Move | Cost |
|---|---|---|---|
| Step 1 | API p95 over budget during ingest, embedding or sweeps, after the CPU row | `worker` moves to a second VM | e2-medium $24.46 to e2-standard-2 $48.92; needs a new cap (K6, K7) |
| Step 2 | the window ladder would go below 30 days (O1), or an availability target is set | Postgres on its own VM, or a standby | a new cap |
| Step 3 | the index must leave Postgres (03_A3 F13) | a ruling under K7; the Episteme merge this row named is withdrawn (Q-114) | a new cap |

Step 2's trigger replaces the note's "largest VM the cap affords", because Q-43 rules that no larger VM is bought.

### 11.11.2 Switches

| Switch | Today | Trigger | Move |
|---|---|---|---|
| **OAuth 2.1 for MCP** (Q-36) | `esk_` Bearer keys; no OAuth metadata is published (Part 07 §7.9) | a target host that can use only OAuth, seen in REQ-C5-30's record or reported; or the merge (withdrawn, Q-114) | **Alone:** a resource server by Episteme's convention (RFC 9728 metadata, RFC 8707 audience, PKCE S256; 03_A3 F25). Its authorization server rests on the GitHub identity of Part 08 §8.1, with a consent page and tokens mapped to `account_id` under the same admission order. About 2 to 3 tickets (estimate). **At the merge** (withdrawn, Q-114): Episteme's authorization server |
| **Publisher blurb** (Q-22, Q-40) | built, guarded, off | only a later operator ruling, recorded in the ledger or an ADR | the steps of Part 02 §2.3; the canary's `DESC` row then allows the blurb; no API version change |
| Refusal fallback | not built (O2) | the declines row above | a ruling, then REQ-C4-26 |
| Verbatim display | ceiling 0 | none under K4 | — |

**At the merge with Episteme (withdrawn, Q-114):** E-6 (GitHub sign-in in Episteme, accounts to organizations) and
E-7 (`esk_` keys imported without re-issue) were Episteme's work for a merge that is no longer planned; their content
stays recorded in Part 08 §8.13, and no ticket or round schedules them. They gated the merge, not the switch-on of
§11.12.

### 11.11.3 The first-month fold

Seam M4c.8 is a skeleton until GATE-G3 is recorded. It runs within 30 days of opening.

| Item | Where |
|---|---|
| REQ-D2-07: assumed worksheet inputs replaced by dated, measured CSV edits; output regenerated | Part 10 §10.1 |
| REQ-D3-27: the near-duplicate golden set, only if rung 3 is to be switched on | Part 10 §10.17; Part 04 §4.9 |
| Assumed limits reviewed: account quotas and `rate_minute` (Part 01, Part 10 §10.5), monitor limits (Part 07 §7.3), L2 throttles, sign-up budgets and `key_mint` (Part 08 §8.5), L1 numbers (Part 09 §9.6), clock-margin and lease constants (Part 03) | the open-item lists of those parts |
| Cache hit rates and Claude per-call means | Part 06 §6.13 |
| The trigger values of §11.11.1, read once on real traffic | this section |

A changed value is a configuration change with its CSV row (Part 10 §10.1), not a spec change, unless a ruling set it.

## 11.12 Episteme switch-on (withdrawn)

**Withdrawn (Q-114).** §11.12's Episteme switch-on and adapter 2 are withdrawn by operator ruling 2026-12-30.
episteme-search continues on CC-NEWS. Episteme rebuilds retrieval independently. This section stays as the record
of what was ratified; no round plans it.
What stays in force: the port and its fake feed (Part 03 §3.12, REQ-C1-20), and the setting's refusal below, so
adapter 2 stays off (REQ-E1-15, REQ-C1-21). REQ-E1-16 is withdrawn.

(E1 15; 16 withdrawn.) As ratified, the corpus was to move from CC-NEWS to Episteme in a later round, planned with
`decompose-spec mode=extend`; that round is withdrawn (Q-114).
Nothing here blocks this build: the owner and date of E-1 to E-5 were open (Q-60), and are withdrawn (Q-114). The port, the field mapping and the
rows E-1 to E-5 are Part 03 §3.12 (E-2 and E-1 verified absent at Episteme-r2 `7f69402d`, 15_E1 F5); E-6 and E-7 are
Part 08 §8.13.

**Setting.** `sources.episteme.enabled` (default false) is refused at start-up unless both
`sources.episteme.contract_version` (E-2's published contract) and `sources.episteme.fixture_sha256` (E-5's recorded
fixture) are set, and the hash equals that of the committed fixture (O1 on the two key names and the comparison). In
this build adapter 2 exists only as the contract and its fake feed (REQ-C1-20), so it stays off. With the switch-on
withdrawn (Q-114) the refusal stands as written, and nothing records E-2's version or E-5's hash.

The steps and the three rules after them are withdrawn (Q-114) and kept as ratified:

| Step | Action | Done when |
|---|---|---|
| 1 | E-1 to E-5 land in Episteme; the configuration records E-2's version and E-5's hash | the setting is no longer refused |
| 2 | Build adapter 2 against the fixture: entry at P1, Episteme's document id kept, the most restrictive rights of both sources applied (Part 04 §4.2, Part 02 §2.5) | the adapter contract suite passes on it |
| 3 | Re-run the worksheet with Episteme's volume; the hot-set row of §11.11.1 comes first | `output.md` regenerated, the window decision recorded |
| 4 | Build snapshot S2 and re-draw the golden set. This needs a new evaluation budget: the ledger of Part 10 §10.14 refuses the spend otherwise | a ruling; S2's report |
| 5 | Switch: Episteme replaces CC-NEWS **at once**. No shadow run and no trial period (Q-60). Same release: stored CC-NEWS documents are removed (below), coverage page, docs, changelog notice | CC-NEWS schedules are off; Episteme documents are listable; no CC-NEWS document remains |

- Q-42 still holds after the switch: Episteme fetches, this service does not.
- **Stored CC-NEWS documents are removed at the switch (Q-76).** In the release of step 5 the CC-NEWS schedules stop; an
  Episteme document with the same `url_key` first takes the CC-NEWS id over as an alias (Part 04 §4.2); every other
  CC-NEWS document is then deleted through `purge_documents` (Part 03 §3.6; O2 on the order).
- **Before the merge is planned,** the name catalogs of Part 01 §1.15 are diffed in full against Episteme-r2.
  Withdrawn with the switch-on (Q-114): no merge is planned, so the diff is owed by no ticket.

## 11.13 Runbook and checklist placement

(E1 19.) Part 09 §9.13 owns the content.

| File | Content |
|---|---|
| `ops/runbook/RB-01.md` to `RB-13.md` | RB-1 to RB-13, each with Trigger, Steps and Verify |
| `ops/runbook/RB-C6-1.md` | the sign-up wave, a further file under its own id (S-97) |
| `ops/launch-checklist.md` | HP-1 to HP-14, HP-C6-1 to HP-C6-3 and HP-F1-1, each mapped to its HUMAN row of §11.8 or marked closed, removed or void |
| `docs/build/readouts/` | gate, HUMAN-row and exit reports |

M4c.6 writes them and M4c.10 uses them first.

## 11.14 Requirements

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-E1-01 | MUST | spec | The ladder is §11.1's: M0 to M4, with M4 cut into a, b and c, each stage with its entry and exit criteria. Every id, the REQ-F ids included, has exactly one stage, or `spec` or `void`; REQ-B1-18 is at M3. | A script over the requirement index finds no unstaged id and none of §11.1's misplacements. | 15_E1 D1, D2; 16_F1; S-19 |
| REQ-E1-02 | MUST | M0 | Layout per §11.3: one Python 3.14 project with a hash-locked lock file. The image excludes `eval/`, `tests/` and `ops/infra/`. | A layout test; an image content test; `uv lock --check` in CI. | 15_E1 D4 |
| REQ-E1-03 | MUST | M0 | Tests make no network call. A socket guard admits only loopback (§11.4.3). Network tests are marked, and only the jobs of §11.6 that select the mark run them. | An external socket in a test fails; a marker audit passes. | 15_E1 D5 |
| REQ-E1-04 | MUST | M0 | Database tests run on the production `db` digest as §11.4.2 defines it. Each test gets a clone of a session template, rebuilt when the migration checksum changes. | The fixture clones and drops per test; two committing tests pass in either order; CI logs the digest. | 15_E1 D5, F4 |
| REQ-E1-05 | MUST | M0 | Fixtures per §11.4.4. No third-party text in git. Synthetic WARC fixtures come from a committed generator over reserved domains. Locator copies are deleted within 97 days from fetch, per copy. | A scan of `tests/` and `eval/` finds no WARC payload outside the generator's manifest; the cache refuses entries older than 97 days. | 15_E1 D6; Q-57 |
| REQ-E1-06 | MUST | M0 | The fakes of §11.4.5 record their inputs. FakeVoyage has projection and strict replay modes. Real clients cannot be built in tests. | Building a real client in a test fails; a replay miss fails `unrecorded-call`. | 15_E1 D7 |
| REQ-E1-07 | MUST | M1 | Contract tests per §11.5.1. | A deleted operation, an undeclared field, a retyped field, or a field without a verbatim class each fails CI. | 15_E1 D8 |
| REQ-E1-08 | MUST | M1 | One canary suite (§11.5.2) covers every registry entry, MCP tool, webhook event, console route and log sink that exists at the stage, and gains a case with each new one. It runs at each stage exit. | The exit report shows full coverage, and every canary only in its allowed stores. | 15_E1 D9; S-20 |
| REQ-E1-09 | MUST | M0 | CI per §11.6. No edge-range job exists; `images` also runs `caddy validate` and `nft -c`; heavy jobs become weekly when minutes run short. | The workflow files; a median `test` run ≤ 8 min over 10 runs; docs-only changes skip `test`. | 15_E1 D10; 16_F1 D10; Q-59 |
| REQ-E1-10 | SHOULD | M0 | A monthly minutes report. Above 1,800 minutes in a month, nightly jobs become weekly (§11.6); no spending increase. | The report job and a threshold test. | 15_E1 D10; Q-59 |
| REQ-E1-11 | MUST | spec | The HUMAN rows of §11.8 (H2 to H8, H11 to H15, H17 to H21) are marker files naming the tickets they block. H1 is closed, H9 and H10 are removed, H16 is void. H4, H5 and H7 are the model-labeling rows; H15 falls before H18, the first deploy; H2 sets no spending increase; H20 precedes the early measurement; H21 precedes the first port from Episteme-r2 (M0.4). | The validator exits 0; the manifest lists them. | 15_E1 D11; 16_F1 D12; 18_F3 D7; Q-45, Q-47, Q-59, Q-71, Q-77, Q-78, Q-99 |
| REQ-E1-12 | MUST | spec | GATE-G1 to GATE-G3 carry §11.9's thresholds verbatim. The operator approves them at ratification, and they are fixed before the gated work. | The gate files quote §11.9. | 15_E1 D12; 18_F3 D7; Q-58, Q-78, Q-80, Q-87, Q-88 |
| REQ-E1-13 | MUST | spec | `docs/decomposition-prompt.md` carries §11.10's invocation, the id pattern with F1 to F3, the required tail line, I-1 to I-16 (I-4 with `voyage_training_opt_out_at`) and the out-of-scope list. | The ratification row O4 reviews the file. | 15_E1 D13; S-103, S-104 |
| REQ-E1-14 | MUST | M4c | Every trigger of §11.11.1 has its metric emitted, and an alert or report configured, before GATE-G3; the flood trigger and the egress ceiling are among them, and the window ladder stands where a larger VM stood. | GATE-G3's readout lists each trigger's current value. | 15_E1 D15; 16_F1 D1, D9; 18_F3 D2 |
| REQ-E1-15 | MUST | M0 | `sources.episteme.enabled` is refused without E-2's contract version and E-5's fixture hash (§11.12; extends REQ-C1-21). The switch-on it guarded is withdrawn (Q-114): the setting stays false, and the refusal stays. | A configuration test. | 15_E1 D16; Q-114 |
| REQ-E1-17 | MUST | M1 | The blurb switch is tested in both states from M1. Only the audited command writes it, and only after a recorded operator ruling. | A lint finds no other writer; tests run with the switch on and off. | 15_E1 D17; Q-22, Q-40 |
| REQ-E1-18 | MUST | M0 | One M0 ticket owns migration 0001, which is `docs/design/schema/0001_init.sql`. Later migrations are additive. | 0001 applies on the pinned image as 17_F2 F1 records; later migrations pass the lint. | 15_E1; 17_F2 F1 |
| REQ-E1-19 | MUST | M4c | Runbooks are at `ops/runbook/RB-01.md` to `RB-13.md`, with `RB-C6-1.md` as a further file. The launch checklist at `ops/launch-checklist.md` maps HP-1 to HP-14, HP-C6-1 to HP-C6-3 and HP-F1-1 to the HUMAN rows, or marks them closed, removed or void. | REQ-D1-31's documentation test; a checklist test. | 15_E1 D4; 16_F1 D11, D12; S-97, S-106 |
| REQ-E1-20 | SHOULD | M1 | S1 and evaluation run on the build machine with local keys. No workflow before M4c uses a cloud credential. | `eval/README`; a workflow lint. | 15_E1 D3 |
| REQ-E1-21 | MUST | M0 | Only `es.clock` reads the wall clock. | A lint rejects `datetime.now`, `time.time` and their kin (§11.3) elsewhere in `es/`. | 15_E1 D4 |
| REQ-E1-22 | MUST | M4c | A skeleton ticket after GATE-G3 runs REQ-D2-07, and REQ-D3-27 if rung 3 is to be switched on, within 30 days of opening (§11.11.3). | The manifest row and its readout. | 15_E1 D15; Q-81 |

### Withdrawn

| Id |
|---|
| REQ-E1-16 — void: the Episteme switch-on of §11.12 is withdrawn (Q-114); episteme-search continues on CC-NEWS, so no round follows the five steps (Q-60, Q-76) → none |

### Open items

| Item | State | Resolved at |
|---|---|---|
| A CPython 3.14 binary wheel for `google-genai` | void (Q-104): the package left the evaluation set | — |
| Clone and drop times with the final 0001, on a CI runner | measured on a laptop with an earlier schema | M0.2 |
| CI minutes: run counts and job lengths | derived and assumed | the first build month, by the minutes report |
| Ticket count at `balanced` and `coarse` | estimate | decomposition |
| The gate thresholds of §11.9 | proposed, with the ruled rows of Q-80, Q-87 and Q-88; the operator approves them (Q-58) | ratification |
| Median `test` run of at most 8 min | target, not measured | M0 exit, over 10 runs |
| First run of the Caddyfile and the nftables table outside a container | Part 09 §9.15's open items | M4c.10 |
| Owner and date of E-1 to E-5 | withdrawn with the switch-on (Q-114); block nothing | none |
