# M4c.7: launch readiness run (the benchmark, the CPU factor and the M4c exit report)

Implements `docs/tickets/74_M4c.7__launch-readiness-run.md` (row 74, the last row before GATE-G3). Spec v1.12:
Part 04 §4.14; Part 10 §10.9, §10.13; Part 11 §11.1, §11.9, §11.11.1; Appendix G.

Base: `main`. The branch carries the chain tip's commits after the last merge (#90): the return-pass closeout, the
Q-114 amendment and its coverage-page fix, the backfill's end and the deploy record, and HUMAN-H19's and HUMAN-H6's
ticks. They land with this PR.

- **Requirement ids stamped:** REQ-C2-23, REQ-C3-19, REQ-C5-30, REQ-D3-17, REQ-D3-25, REQ-F1-25. Clauses named and
  **not** closed: REQ-C2-09 and REQ-D3-14 (ρ on the production corpus: not measured), REQ-D1-33 (the Voyage limits
  after the backfill: the operator's, after R6 and ρ). REQ-E1-14: every trigger's current value is in the exit report.
  REQ-C5-06: θ stays unset, which is the operator's choice, and `semantic` monitors are refused.
- **DEFERRALS:** opened D-M4c.7-1 (H: R6 over every item with the reserve), D-M4c.7-2 (H: ρ on the production corpus),
  D-M4c.7-3 (P: the hosted-client check, mutation 6), D-M4c.7-4 (P: the Voyage limits lowered, mutation 5, L-6) and
  D-M4c.7-5 (D: the benchmark's loopback leg trips `client-ip-lost`). Closed: D-M4c.10d-3. Step 4 found no
  `dmca-designation` alert in the hour after the deploy.
- **Production (pre-authorized, GATE DECISIONS 2026-12-31T03:18:21Z and 03:20:06Z):** mutation 1, the operator's
  account plan `free → bench`, rolled back to `free`. One temporary key: created, kept in a 0600 file, never printed,
  then revoked and the file shredded. Mutation 2, one `systemctl restart es-stack` and one OS cache drop. Mutation 3,
  the benchmark itself (03:33:32Z to 04:31:53Z). Each had its pre-state read first, and `/healthz` returned ok after.
  Spend from the product's ledger: Claude $0.94 (30 Asks) and Voyage $0.001. θ was not set, no Voyage limit was
  touched and no hosted client was run. Nothing was resized, and no threshold or budget moved.

## Summary

- **Backfill (deliverable 1):** done. 1,027 of 1,027 files: 1,026 done, 1 skipped as older than the window, 0 failed.
  775,545 documents admitted, 772,947 embedded and 0 awaiting a first vector.
- **CPU factor (deliverable 2, REQ-C3-19):** §4.14's fixture benchmark in the release's image on es-vm gives
  0.00443 s a file and 3.10 ms a page. The build machine gives 0.00184 s and 1.12 ms, so `vm_cpu_factor` is 2.69
  against the assumed 1.5. That is within 2×, so §10.3 stands. The figures are recorded in RB-8's new section.
- **The benchmark (deliverable 3):** `eval/reports/bench-2026-12-31.json` (schema `es-bench/1`; `validate` clean; no
  query text). It has 57 rows and 29 breaches, all reported, none dispositioned:
  - warm c1 GS-K: `lexical` 831 ms and `hybrid` 1.19 s;
  - every concurrency-4 search row, up to 3.2 s;
  - similar 432 ms;
  - cold `semantic` 0.76 to 0.80 s.

  Both §11.11.1 leg triggers fire. The 30 deployed Asks: first sentence p95 8.1 s, turn p99 12.0 s.
- **R6 and ρ on the production corpus (deliverables 4, 5): not run.** No `es-eval` step runs R6 over every item
  with the reserve, and no tool reaches the production corpus for ρ. Building them is a new kind of work, past the
  ticket's size. The RETURN PASS proposes an insert, M4c.7a. GATE-G3 rows 1 and 5 read "not measured", with
  proxies named.
- **θ (deliverable 6):** unset (NULL for the active space), as the operator chose; `semantic` is refused.
- **The M4c exit report (deliverable 9):** `docs/build/readouts/M4c-EXIT.md`, `Status: PENDING`. It holds GATE-G3
  rows 1 to 15 with value, source, read time and layer; each §11.11.1 trigger; and Appendix G's M4c.7 row. It also
  records `make canary` (18 passed, 101 surfaces, 0 violations) and the journald scan (978,931 lines, 0 matches). The
  agent-drafted block has sha256 prefix 21926612b97e. It states that the readout is **not** complete, so §11.1's M4c
  exit does not yet hold.
- **A tool fix:** `tests.lint`'s eval-text rule read vmbench's `query_embedding.method` label (29 words) as prose. The
  label is now 16 words, and a test checks that no string in a built report is prose. The committed report's one
  label was replaced by the new text and no figure changed (the precedent is M3.9's `LEFT_OUT_MODEL`).

## Acceptance criteria

| AC | Verdict | Evidence |
|---|---|---|
| AC-1 backfill | met, live-executed | `docs/build/reports/live/M4c.7/backfill-and-triggers.txt` |
| AC-2 CPU per file and page | met, live-executed | `cpu-bench.txt`; `ops/runbook/RB-08.md`; exit report Appendix G |
| AC-3 benchmark report | met, live-executed | `eval/reports/bench-2026-12-31.json`; `mutation2-and-bench.txt` |
| AC-4 R6 | **missed** | D-M4c.7-1; RETURN PASS (insert M4c.7a) |
| AC-5 ρ, production | **missed** | D-M4c.7-2; the same insert |
| AC-6 θ | met, live-executed (read); refusal fixture-verified | `prestate.txt`; `tests/db/test_monitor_lifecycle.py` |
| AC-7 hosted client | met-engineered; human-completed in D-M4c.7-3 | probe check 9 at 200 (2026-12-30) |
| AC-8 Voyage limits | met-engineered; human-completed in D-M4c.7-4 | waits on R6 and ρ (L-6) |
| AC-9 exit report | met, live-executed | `docs/build/readouts/M4c-EXIT.md`; `canary.txt`; `journald-scan.txt` |
| AC-10 universal | met | `date -u` stamps; harness header; append-only records |

## Verification

- `make lint`: clean (ruff, format, mypy, the lint harness with `eval-text` and `public`).
- `tests/unit/test_vmbench.py`, `test_runbooks.py`, `test_launch_checklist.py`: 97 passed. The tests that read
  `eval/reports/`: 290 passed. `make pytest`: see the run ledger's evidence log.
- `make canary`: 18 passed. Captures: `docs/build/reports/live/M4c.7/` with `SHA256SUMS`. They were scanned for
  private values and none were found.

Run ledger: `docs/build/runs/M4c.7.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
