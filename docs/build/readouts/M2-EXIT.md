# M2 exit report
Status: ACCEPTED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row. The `Evidence` section gives one line
per criterion, with its ticket, tests, the `date -u` of the read and the layer reached. The agent-drafted block holds
the verdict per criterion, the open deferrals scoped to the stage and the landing state read. Nothing here claims a
merge: the landing barrier is the operator's act (§11.1). M2.1 writes it as M2's only row.

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M2: "EP-02, EP-03 and EP-04 pass the contract and canary tests. A merged id
resolves with `document-merged`. Similar documents make zero Voyage calls (REQ-B1-24). The GS-M report is committed."

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-14T23:55Z to 2026-12-15T00:06Z on the build machine, from the tree at
`build/m2.1-document-reads-similar-aliases` (c7abaa6, 81ed22f).

- (1) Contract and canary tests for EP-02, EP-03 and EP-04 (M2.1, ADR-043). The registry holds
  `(EP_01, EP_02, EP_03, EP_04, EP_07, EP_16, EP_17)` (`es/api/registry.py`). Contract tests:
  `tests/contract/test_documents_endpoint.py` (EP-02, EP-03), `tests/contract/test_similar_endpoint.py` (EP-04), and
  the registry-wide `test_endpoints.py`, `test_responses.py`, `test_auth_matrix.py`, `test_display.py` and
  `test_k4_conformance.py`. `make contract` gave 283 passed and 1 failed: the inherited EP-01 fuzz example of OPEN
  FINDINGS (OSS.1). `shapes check --base origin/main` gave ok, 0 problems. Canary coverage (M1.3's coverage file
  `tests/canary/coverage.py`, written by `make canary` to `build/canary/report.json`, git-ignored): `surfaces` names
  `endpoint:EP-01`, `EP-02`, `EP-03`, `EP-04`, `EP-07`, `EP-16`, `EP-17` and six log sinks, each mapped to a test;
  every registry entry runs in `make canary`. `make canary`: 7 passed, outcome `pass` (2026-12-15T00:00Z). Layer:
  fixture-verified.
- (2) Merged id: `test_a_merged_id_resolves_to_its_survivor_with_document_merged_on_ep02_and_ep03` and
  `test_a_merged_anchor_resolves_to_its_survivor_with_document_merged` (EP-04). After the survivor's deletion the alias
  cascades and the old id is 404 (`test_after_the_survivor_is_deleted_the_alias_cascades_and_the_old_id_is_404`).
  Layer: fixture-verified.
- (3) Zero Voyage calls: every EP-04 test runs under a fixture that asserts FakeVoyage recorded no embedding and no
  rerank call (`tests/contract/test_similar_endpoint.py`, fixture `world`). On S1, `es-eval gsm` made 0 paid calls
  (`spend_calls` 15019 → 15019). No Voyage or model client is reachable from `es/search/similar.py` or
  `es/api/routes/similar.py`. Layer: fixture-verified, with the S1 run live-executed.
- (4) GS-M report: `eval/reports/m2.1-gs-m.{json,md}` (commit 81ed22f). Run at c7abaa6 on S1 at watermark 186458
  (the seeds' own), manifest `4c42117c…`. All 30 seeds served 10 similar documents. Banner "model-labelled, not
  human-validated"; labelers none; verdict "undecided: unlabelled"; `eval/ledger.jsonl` 1969 → 1969 lines. Layer:
  live-executed (S1), unlabelled.

<!-- agent-drafted:begin sha256=6b5d74d579fd52d652844b3b5a0027aabf8ecfaf7ac3d38fed713ee21e4ca5a5 -->
**Reading (agent-drafted, M2.1, 2026-12-15T00:06Z): all four M2 exit criteria hold at the layers above. Two caveats:
the GS-M report is committed unlabelled, and this ticket's CI and landing on `main` are read at close, not here.**

- Criterion 4 is met as the contract's Notes allow: the report exists, with the banner and no article text, but
  P@5 and nDCG@10 are null and §10.9's verdict reads "undecided: unlabelled". Whether §5.8 is reopened is decided
  only once D-M2.1-1's labels exist (M3.9, before GATE-G2).
- Criterion 1's contract suite has one known failing example, in EP-01's fuzz test (`params=[('KEY','')]`; OPEN
  FINDINGS, OSS.1). It predates M2 and is not in EP-02, EP-03 or EP-04.

**Open DEFERRALS rows from the M2 stage** (`docs/tickets/DEFERRALS.md`, status cells read 2026-12-15T00:06Z):

| row | kind | owed by | before GATE-G2? |
|---|---|---|---|
| D-M2.1-1 | V | M3.9 (GS-M labels and the re-scored report) | yes: its text says before GATE-G2 |
| D-M1.9-3 | H | PARTIAL: the seam is handed over; the measurement rides D-M2.1-1 | as D-M2.1-1 |

D-M1.7b-1 (REQ-B2-19 over HTTP) is DONE, so no `OPEN` kind-H row of M2.1 remains.

**Landing state.** This report claims no merge. M2.1 is the stage's only row, and the stage exits when its pull
request lands on `main` by the operator's act (§11.1).
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->

**Signature (operator, 2026-12-15T02:54:21Z).** The operator's words, verbatim: "Accept, hash 6b5d74d579fd (Recommended)" (chat, 2026-12-15T02:54:21Z), answering whether they accept
this report (agent-drafted sha256 6b5d74d579fd). Recorded by the orchestrator (claude-code/claude-opus-5-5) at 2026-12-15T03:27:11Z;
GATE DECISIONS 2026-12-15T02:54:21Z.
