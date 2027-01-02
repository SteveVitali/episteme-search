# M4c exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row. The `Evidence` section gives one
line per criterion with its source, the `date -u` of the read and the layer reached. The agent-drafted block holds
the reading per row, the open deferrals scoped to the stage and the landing state read. M4c.7 writes it (contract
deliverable 9). GATE-G3 reads it. It never writes a disposition: GATE-G3 is the operator's.

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M4c: "the readout of GATE-G3 is complete (§11.9)".

The M4c.7 contract (deliverable 9) adds: "each GATE-G3 row's value and source, rows 1 to 15; each §11.11.1 trigger's
current value from M4c.3b's report (REQ-E1-14's clause); the canary at M4c exit with journald (row 14); the Appendix G
M4c.7 items."

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-31T03:25Z to 04:39Z by M4c.7 (claude-code/claude-opus-5-5/headless) on es-vm over IAP SSH (release
59d4adc, app image `sha256:ff3032a5…`) and on the build machine at e940ea8. Captures: `docs/build/reports/live/M4c.7/`
(with `SHA256SUMS`); the benchmark report `eval/reports/bench-2026-12-31.json` (schema `es-bench/1`, `validate` clean).

### GATE-G3 rows (§11.9; thresholds as ratified)

| # | Criterion | Value | Source, read | Layer |
|---|---|---|---|---|
| 1 | R6 on S1, every item, reserve included | **not measured**: no `es-eval` step runs R6 (D-M4c.7-1). Proxy: GATE-G2's R1 to R3 on the non-reserve items (judge calibration pass; 0 confirmed bad sentences; labels settled by the model, disclosed, Q-113) | the `es_eval.passtwo` and `answerpass` code at e940ea8; `eval/reports/m3.9-*.json` | not reached |
| 2 | VM p95, first pages, legs in parallel: `lexical` ≤ 450 ms; `hybrid` without rerank ≤ 0.8 s, with rerank ≤ 1.2 s | warm, concurrency 1, loopback: `lexical` GS-T 398 ms, broad 218 ms, **GS-K 831 ms**; `hybrid` GS-T 689 ms, broad 565 ms, **GS-K 1,192 ms** (warm pass 2). Cold: `lexical` GS-K 844 ms; `hybrid` GS-T 1,168 ms, GS-K 1,227 ms. Concurrency 4: every set breaches (`lexical` 592 to 2,710 ms; `hybrid` 2.0 to 3.2 s). Public name, warm, c1: `lexical` GS-T 351 ms, `hybrid` GS-T 703 ms. With rerank: not run (`rerank_enabled = false` as shipped, REQ-C2-28; the fused target applies, §10.9) | `bench-2026-12-31.json` rows; run 03:33:32Z to 04:31:53Z | live-executed |
| 3 | VM p95, other reads: later pages ≤ 100 ms; similar ≤ 400 ms | page 2: c1 28 to 34 ms; c4 92.5 ms (warm 1), **102.5 ms** (warm 2). Similar: **432 ms** and 457 ms (warm c1), 559 ms (cold), about 1,580 ms (c4). Document reads 14 to 60 ms (≤ 100, assumed) | the same | live-executed |
| 4 | 30 deployed Asks, latency only: first served sentence p95 ≤ 10 s; turn p99 ≤ 80 s | first sentence p95 **8,101 ms** (n 22; 8 Asks served no sentence, `no-sentence`); turn p99 **11,987 ms** (the maximum of 30, O1). Grounding not judged (§10.13). $0.94 of Claude from `llm_month` | `bench-2026-12-31.json` `ask`; `spend_calls` read 04:34:07Z (`after.txt`) | live-executed |
| 5 | ρ on the production corpus, as GATE-G1 row 1 (≥ 0.97 at the shipped C) | **not measured**: no tool runs it against the production corpus (D-M4c.7-2). Proxy: ρ on S1 0.9915 at C = 200 (M1) | `eval/reports/m1.9-search-gates.json` | not reached |
| 6 | θ precision ≥ 0.7, or θ unset and `semantic` monitors refused | θ **unset**: `embedding_spaces.monitor_theta` NULL for the active space 1; the operator left it unset (GATE DECISIONS 2026-12-31T03:18:21Z). `semantic` is refused while θ is off (400 on `query.retrieval`; `tests/db/test_monitor_lifecycle.py:196`); 0 monitors exist | `prestate.txt` 03:30:58Z; `table-sizes.txt` 04:36:27Z | live-executed (θ read); the refusal fixture-verified |
| 7 | Backfill complete (REQ-C3-18) | **done**: 1,027 of 1,027 files (1,026 done, 1 skipped as older than the window, 0 failed); 775,545 admitted, 772,947 embedded, 0 awaiting a first vector, 0 excepted; seeded 2026-12-29T10:31:15Z, last file 2026-12-31T02:29:22Z | `python -m es.ops.backfill_state` 03:27:25Z (`backfill-and-triggers.txt`) | live-executed |
| 8 | Restore drill passed and timed (REQ-C1-18, -19) | RB-5 snapshot-path drill 2026-12-28: `drill.result` pass, 28.458 s; setup to `/healthz` 3 min 41 s (≤ 1 h). D-M4c.10a-1 stays PARTIAL for the next `predeploy-*` snapshot's `storageLocations` | `docs/build/reports/live/M4c.10a/`; `docs/ops-log/2026-12.md` (drill record) | live-executed (2026-12-28) |
| 9 | The operator's probe and the capper tests with the live one; probe check 9 at 200 under `probe_api_key` | es-probe 9 of 9, check 9 under the key (GATE DECISIONS 2026-12-30T07:46:22Z); the live capper test ran at M4c.10 (December's `variable_month` cap reads $22.93, the cut); L-2, L-3, L-5 and L-7 unticked (D-M4c.10-7, the operator's) | `docs/build/readouts/M4c.10-LIVE.md`; `after.txt` 04:34:07Z | live-executed; ticks owed |
| 10 | Budgets equal `output.md` §9 | `config/quotas.toml`: `llm_month` 20, `voyage_month` 11, `variable_month` 31, `anthropic_workspace_limit` 22, `gcp_budget` 64 × `capper_stop_ratio` 1.2 = 76.80. Production `spend_budgets` for December: `llm_month` cap $20.00, `voyage_month` $11.00, `variable_month` $22.93 (the live capper test's cut, REQ-F3-06). The $22 workspace limit has no workspace of its own (the shared key, GATE DECISIONS 2026-12-24T04:17:36Z): a finding for the operator | `config/quotas.toml` at e940ea8; `after.txt` | live-executed (the ledger rows); the vendor limit not set |
| 11 | HUMAN rows ticked: H3, H14, H15, H18, H19; H13 shown waived | H15 and H18 ticked (GATE DECISIONS 2026-12-28T16:17:01Z); H19 ticked (2026-12-31T03:18:21Z, readout SIGNED). **H3**: items answered 2026-12-07 (item 4 waived), no tick recorded, readout PENDING. **H14**: texts approved (2026-12-22T22:01:15Z; block 161c63ee03fd 2026-12-30T11:51:11Z), effective on launch day, the publish owed (D-M4b.4-2, D-M4c.10d-2): not ticked. **H13**: waived by the operator until the entity exists (Q-112; 2026-12-30T07:54:23Z, 07:55:48Z), never done; its remaining values D-M4c.10d-1 | LEDGER GATE DECISIONS; readouts' `Status:` lines | human rows: open |
| 12 | Rendered pages: no `{{` and no stand-in value | **open**: the real `es-legal` values are D-M4c.10d-1 (OPEN); never read as passed on the stand-in | DEFERRALS | not reached |
| 13 | Graduation triggers: each current value (REQ-E1-14) | the table below | `python -m es.ops.triggers` 03:27:31Z; the benchmark | live-executed |
| 14 | Canary suite at M4c exit, journald included | `make canary` 18 passed, 101 surfaces, 0 violations (fresh server, port 55447, e940ea8). journald on es-vm: 978,931 lines since 2026-12-24T04:35Z, 0 matches for API keys, vendor key shapes, GitHub tokens, Authorization values, private keys or OAuth codes in URLs (counts only). D-M4c.3a-2 stays PARTIAL | `canary.txt` 03:37:22Z; `journald-scan.txt` 04:34:18Z | fixture-verified (suite); live-executed (scan) |
| 15 | Launch checklist: every blocking item done; HP-9 and the DMCA date shown waived | HP-9 and L-8 waived (Q-112). Not done: HP-3, HP-8, HP-14 (the publish), L-2 to L-7, the budget row; L-6 waits on R6 and ρ (D-M4c.7-4). No box is ticked by an agent | `ops/launch-checklist.md` at e940ea8 | human rows: open |

### §11.11.1 triggers (current values; REQ-E1-14)

| Component | Current value | Trigger | Source |
|---|---|---|---|
| Dense leg | warm `semantic` p95 568.5 ms at c1 (an upper bound: a page time) **above 350 ms**; corpus 791,351 documents (below 1.5 M); ρ after C = 1,000 not measured | §5.12.3 | `bench-2026-12-31.json` `graduation`; `triggers` |
| Lexical leg | warm `lexical` p95 833.0 ms at c1 (GS-K; an upper bound) **above 400 ms**; BM25 gap 0.145 (S1, M1.9) **at least 0.03** | §5.12.3, REQ-D3-15 | the same; `m1.9-search-gates.json` |
| Rescoring | ρ not measured on the production corpus (D-M4c.7-2); 0.9915 on S1 | ρ < 0.97 | — |
| Hot set | 2.42 GB | 3.5 GB ticket; 4.0 GB alert | `triggers` 03:27:31Z |
| Disk | data disk 20.0% | 70% | the same |
| CPU | 15-minute load 35.4% of the vCPUs (at the read; not a sustained figure) | sustained > 70% | the same |
| Rerank money | no data (rerank off) | > 10% of eligible pages a month | the same |
| LLM budget | `llm_day` exhausted on 0 days in December | > 5 days a month | the same |
| Ask latency | the 30 deployed Asks: turn p99 12.0 s; the report's 30-day figure: no data | p99 > 80 s | `bench-2026-12-31.json`; `triggers` |
| Declines | no data | > 0.5% of Ask turns a week | `triggers` |
| Monitors | evaluation lag 161 ingest positions; 0 monitors | lag > 15 min, or a window > 30 s | `triggers`; `table-sizes.txt` |
| Floods | 0 in 30 days | two in 30 days | `triggers` |
| Egress | 0.13 GiB in December | > 20 GiB a month | `triggers` |

### Appendix G, the M4c.7 row

| Item | Value | Source |
|---|---|---|
| VM CPU factor | **2.69** (es-vm over the M3 Pro laptop, the same fixture reads): 0.00443 s a file and 3.10 ms a page on es-vm against §4.14's assumed 1.5 (1.0 to 2.5); within 2× of 1.5, so §10.3 stands; recorded in RB-8 | `cpu-bench.txt` 03:29:55Z; `ops/runbook/RB-08.md` |
| Backfill time | about 40 h for 1,027 files (2026-12-29T10:31Z to 2026-12-31T02:29Z) against 20.5 h planned | HUMAN-H19's readout |
| Latency per mode, legs in parallel | rows 2 and 3 above | the benchmark |
| Latency in the serial fallback | not measured (the job has no switch for it) | — |
| Dense leg, cold `doc_embeddings` | cold `semantic` p95 802 ms (GS-T), 764 ms (GS-K), with the query embedding (budget 350 ms) | the benchmark |
| Voyage query latency | p50 165 ms, p95 384 ms, p99 752 ms over 620 queries (derived, an upper bound; deadline 800 ms); rerank latency not run | the benchmark `voyage` |
| ρ on the production corpus | not measured (D-M4c.7-2) | — |
| θ and its precision | unset (operator's choice) | row 6 |
| Time to first served sentence | p50 4.5 s, p95 8.1 s (n 22 of 30) | the benchmark `ask` |
| Sweep cost | not measured: 0 monitors in production | `table-sizes.txt` |
| Table sizes at about 0.79 M documents | `search_text` 4.16 GB total (1.00 GB heap), `doc_embeddings` 2.28 GB, `document_texts` 1.84 GB, `documents` 1.45 GB, `search_docs` 0.37 GB; database 10.2 GB; data disk 10.5 of 52.5 GB | `table-sizes.txt` 04:36:27Z |
| Hot-set bytes a document | 2,415,337,472 B ÷ 789,102 documents (the report's corpus) ≈ 3,061 B | `triggers` 03:27:31Z |
| Hosted MCP clients and structured output | not run (D-M4c.7-3, the operator's) | — |
| Anthropic rate limits | not measured: 30 serial Asks met no limit | the benchmark |

<!-- agent-drafted:begin sha256=21926612b97e9924d1bd4b214f8041cde2ab4f18d0d7b6c5dcddaa89957ee721 -->
**Reading (agent-drafted, M4c.7, 2026-12-31T04:39Z): the readout of GATE-G3 is not complete, so M4c's exit
criterion does not hold.** Rows 1 (R6) and 5 (ρ on the production corpus) have no value: the tools they need were never
built (D-M4c.7-1, D-M4c.7-2), and the operator is asked whether to insert a ticket for them (RETURN PASS). Every other
row has a value and a source.

- Measured and within the threshold: rows 4 (the Asks), 6 (θ unset, `semantic` refused), 7 (the backfill done), 8 (the
  drill), 9 (probe check 9 under the key), 13 (every trigger has its current value) and 14 (canary green, journald
  clean).
- Measured and breached: rows 2 and 3. At concurrency 1, GS-K's `lexical` and `hybrid` first pages are above target,
  and so are similar documents. At concurrency 4, every first page is above target. A breach is the operator's to
  accept (Q-78 disclosed that `lexical` might miss), or it opens a ticket from §11.11.1. The dense and lexical legs'
  triggers both fire (HNSW; the `pg_textsearch` spike); the window ladder comes first. The VM is not resized to pass.
- Open by the operator's own acts: rows 11, 12 and 15 (H3 and H14 unticked; the real `es-legal` values; the checklist's
  blocking rows). Row 10's workspace limit is a finding: the product shares the evaluation key and has no workspace of
  its own.
- Also found: §10.13's loopback leg paged A2 twice through `client-ip-lost` (D-M4c.7-5); 8 of the 30 Asks served no
  sentence (a latency sample only, not judged); 20 of 400 GS-K `hybrid` pages at concurrency 4 answered `unavailable`.

**Open deferrals scoped to M4a, M4b and M4c (GATE-G3 does not pass while any is open, §11.9):** D-M4a.1-4, D-M4a.4-2,
D-M4a.5-2, D-M4a.6-1, D-M4b.2-3, D-M4b.4-1, D-M4b.4-2, D-M4c.2a-1, D-M4c.3a-2, D-M4c.3b-1, D-M4c.3b-2, D-M4c.4b-1,
D-M4c.5a-1, D-M4c.5b-2, D-M4c.6-1, D-M4c.6-2, D-M4c.9a-1, D-M4c.9b-1, D-M4c.9c-1, D-M4c.9d-1, D-M4c.10-2, D-M4c.10-3,
D-M4c.10-4, D-M4c.10-6, D-M4c.10-7, D-M4c.10-9, D-M4c.10a-1, D-M4c.10c-1, D-M4c.10d-1, D-M4c.10d-2, D-M4c.7-1 to
D-M4c.7-5 (36 rows read 2026-12-31T04:38Z; D-M4c.10d-3 closed by this run).

**Landing state.** This report claims no merge. M4c.7's PR is open against `main` @ a4bfc35; the stage exits only when
GATE-G3's readout is complete and the operator disposes of it.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->

## Addendum 2027-01-01T00:52:30Z — row 5, the Rescoring trigger and Appendix G's ρ row (M4c.7a, claude-code/claude-opus-5-5/headless)

<!-- agent-drafted:begin sha256=c00f7fa41eb872430abe25334db806e650ce2eb52a2ade5d908b78e2e0be5cf8 -->
Read 2027-01-01T00:27:47Z to 00:48:25Z by M4c.7a on es-vm over R-1 (IAP SSH, `psql` as `es_api` in the `db` container, each statement in a READ ONLY transaction; no write, no restart, no vendor call), from the tree at `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes`. Report: `eval/reports/rho-prod-2027-01-01.json` (+ `.md`); ADR-092. Layer: live-executed.
- **Row 5 (ρ on the production corpus, ≥ 0.97 at the shipped C):** ρ **0.9864** at C = 200 over 531 queries: GS-T 0.9924 (n 211; recall@100 0.9176 binary with rescoring, 0.9246 exact), GS-K 0.9823 (n 320; 0.8688 and 0.8844). Grades are S1's (model-labelled, not human-validated), carried to production by `url_key`: 211 of 211 and 320 of 320 queries keep a relevant document, 10,018 of 10,018 distinct relevant documents found, so the primary measure holds and no fallback is used. Pin: watermark 800118 before and after, window [2026-10-03T00:27:51Z, 2027-01-01T00:27:51Z), active space digest dc457d0421a2 (S1's). The lists are the two legs' own rows; on S1 the same reading gives 0.9918 against M1.9's 0.9915.
- **§11.11.1, Rescoring:** current value ρ 0.9864 on the production corpus (0.9915 on S1); the trigger (ρ < 0.97) does not fire.
- **Appendix G, ρ on the production corpus:** 0.9864 at C = 200, the row above; label-free overlap@100 of the two lists 0.816 (not §10.9's ρ).
- The read's cost on es-vm: 35 passes, 1,238 s in all, the longest 24.2 s, under a per-statement limit of 72.7 s that never cancelled; `/healthz` 200 before, at the 10-minute read and after; `search_docs` read no block from disk.
- The tool refuses from 2027-02-08, when S1's first day leaves production's window; `es-eval rho-prod rescore` reproduces the report byte for byte from the lists kept outside git.

This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Addendum 2027-01-01T17:33:11Z — rows 2 and 3, and the Dense and Lexical triggers, re-measured after M4c.7b's deploy (claude-code/claude-opus-5-6/interactive)

<!-- agent-drafted:begin sha256=6811aad7a2add84d2b2e053b285b8290b86651efd2c384fb6725e29bba30875d -->
Read 2027-01-01T16:41:17Z to 17:32:36Z by the orchestrator on es-vm, release ca86d5c (deployed 16:38:25Z on GATE DECISIONS 2027-01-01T16:34:29Z), plan `bench`, one temporary key (revoked), a cold start, no Asks and no rerank. Report: `eval/reports/bench-2027-01-01.json` (`es-bench/1`; 57 rows, 21 breaches against 29 on 2026-12-31). Captures: `docs/build/reports/live/M4c.7b/`. Layer: live-executed. Milliseconds, p95; the 2026-12-31 value in brackets.
- **Row 2, concurrency 1, warm pass 2, loopback:** `lexical` GS-T 168 (398), GS-K 196 (831), broad 197 (218): all within 450. `hybrid` GS-T 519 (689), GS-K 597 (1,192), broad 557 (565): all within 800; the highest warm value is GS-T's 794 in pass 1. Public name: `lexical` GS-T 175 (351), `hybrid` GS-T 620 (703). Cold: `hybrid` GS-T **928** (1,168) and GS-K 575 (1,227); `semantic` **803** and **765** against 350 (802, 764).
- **Row 2, concurrency 4, both warm passes:** every set still breaches. `hybrid` 1,757 to 2,484 (2,003 to 3,178) against 800; `lexical` 495 to 808 (592 to 2,710) against 450. The operator accepted this gap for launch (GATE DECISIONS 2027-01-01T16:34:29Z, second row).
- **Answers:** 0 `unavailable` of 9,625 searches (51 of 9,623); journald for the run holds 0 statement timeouts and 0 `database unavailable on EP-01` lines.
- **Row 3:** page 2 at concurrency 1, 23 to 40; at concurrency 4, 73 to 75 (92.5 to 102.5): within 100. Similar documents **453** to **463** warm (432 to 457), **550** cold, **1,527** to **1,636** at concurrency 4, against 400. Document reads 18 to 45, within 100.
- **§11.11.1:** Lexical VM p95 228 (833), below 400; its BM25 gap, 0.145, still fires. Dense VM p95 541 (569), above 350, fires; the corpus is 792,353 documents.
- **Not re-measured:** ρ (the dense leg is unchanged), row 4's Asks, rerank. **Not run:** D-M4c.7b-2, the comparison of old and new lexical results on S1.

This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Addendum 2027-01-02T04:21:42Z — row 1, R6 with the reserve, and row 9 again (M4c.7c, claude-code/claude-opus-5-5/headless)

<!-- agent-drafted:begin sha256=6f1a952da1f3ce24fe8e36e10d5775fd0609f23be0a78f00d7f348cd98a1c3f1 -->
Read 2027-01-02T03:29:00Z to 04:17:44Z by M4c.7c on the build machine, against S1 on the temporary VM `es-eval` (watermark 186458, snapshot 4c42117c…), from the tree at `build/m4c.7c-r6-on-every-item-with-the-reserve` (pin bd4648c, `rerank_enabled` true by GATE DECISIONS 2027-01-02T03:17:01Z and ADR-097). Report: `eval/reports/r6-2027-01-02.json` (+ `.md`); run ledger `docs/build/runs/M4c.7c.md` § Session 4.
- **Row 1 (GATE-G3: R6 on S1, every item with the reserve, GATE-G2 rows 1 to 7 by the confirmed-flag estimator):** every row passes on its figures. 140 turns (94 Asks, 40 summaries, GA-X's 6); checks 1, 2, 4 and 6 fail on none; every Ask reranked. Terra flagged 4 of 359 sentences; both labelers confirmed none of the 4; no disagreement, so no settlement (R6: 0 by the model, 0 by the operator). No sentence is counted for the operator's reading.
- **The figures (95% Wilson intervals computed from the report's counts; they do not gate):** unsupported + contradicted, confirmed, 0 of 255 Ask sentences (0 to 0.015) and 0 of 104 summary sentences (0 to 0.036); citation precision 1.00; false abstains 13 of 315 = 0.041 (0.024 to 0.069) against 0.05; true abstains 35 of 40 = 0.875 (0.739 to 0.945) against 0.80; verbatim drops 5 of 262 = 0.019 (0.008 to 0.044) against 0.02; number drops 2 of 262 = 0.008 against 0.01; `max_tokens` 0 of 98; line protocol 98 of 98; normative 4 of 4; adversarial 6 of 6. The miss rate, reported and never gating, is 0 of 176 on the calibration slice.
- **Beside the figures:** GA alone abstained on 13 of 50 (§10.10 pools GA with GS-T's 265 proxies, which abstain on 0). In `ga-be90b84c0d` both labelers call a sentence the judge did not flag contradicted, naming a person; as a judge miss it is outside the estimator's counted set (OPEN FINDINGS 2027-01-02).
- **Row 9 again, with the reserve (N 265, m 96):** passes on Opus's reading (Δ +0.0716, lower bound +0.0529, worst slice `deep-detail` −0.0195); `eval/reports/r6-rerank-gate-2027-01-02.md`.
- **Cost:** R6's ledger rows $1.604432 of the $6.00 go cap; `eval/ledger.jsonl` $9.462809; the $3.25 reserve held.
- **Not measured here:** GATE-G3's speed rows with rerank on (D-M4c.7c-1).

This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->
