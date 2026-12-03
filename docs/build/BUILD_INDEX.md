# BUILD_INDEX — one row per landed chain row

| seq | ticket | kind | branch | PR | base | landed | ADRs | deferrals opened → closed | live verification (live-executed / staging / fixture-only / engineered / n-a / gate-pending) | evidence | harness |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | M0.1 | ticket | build/m0.1-toolchain-clock-socket-guard-ci | #1 | main (= build/episteme-search @ c3931f5) | 2026-12-03 | ADR-002 | D-M0.1-1, D-M0.1-2 → none | engineered | runs/M0.1.md#evidence-report, pr/M0.1.md | claude-code/claude-opus-5-5/headless |
| 3 | M0.2 | ticket | build/m0.2-migration-0001-ids-schema-tests | #2 | main (= build/m0.1-toolchain-clock-socket-guard-ci @ 625c166) | 2026-12-03 | ADR-003 | none → none | engineered | runs/M0.2.md#evidence-report, pr/M0.2.md | claude-code/claude-opus-5-5/headless |
| 4 | M0.3 | ticket | build/m0.3-queue-and-worker | #3 | main (= build/m0.2-migration-0001-ids-schema-tests @ 5608d1a; PR #2 merged 09:11:16Z as 1b5c5a5) | 2026-12-03 | ADR-004 | none → none | engineered | runs/M0.3.md#evidence-report, pr/M0.3.md | claude-code/claude-opus-5-5/headless |
| 5 | M0.4 | ticket | build/m0.4-registry-and-rights-resolution | #4 | main (= build/m0.3-queue-and-worker @ 0b7fc6b; PR #3 merged 10:38:50Z as 6a1862c) | 2026-12-03 | ADR-005 | D-M0.4-1 → none | engineered | runs/M0.4.md#evidence-report, pr/M0.4.md | claude-code/claude-opus-5-5/headless |
| 6 | M0.5 | ticket | build/m0.5-discovery-reader-prefilter-fixtures | #5 | main (= build/m0.4-registry-and-rights-resolution @ 5c4e40f; PR #4 merged 11:37:51Z as 0705782) | 2026-12-03 | ADR-006 | none → none | fixture-only | runs/M0.5.md#evidence-report, pr/M0.5.md | claude-code/claude-opus-5-5/headless |
