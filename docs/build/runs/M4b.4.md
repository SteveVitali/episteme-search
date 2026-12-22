# Run ledger — M4b.4 (Legal pages, notice entry and checklist, leak report, operator commands)

- **Spec:** `docs/tickets/55_M4b.4__legal-pages-notices-operator-commands.md` (+ Part 02 §2.3, §2.8 to §2.16; Part 03
  §3.2.3, §3.6.1, §3.11.1; Part 07 §7.4; Part 08 §8.4, §8.5, §8.8, §8.10 to §8.12, §8.14; Part 09 §9.13 RB-12;
  Part 11 §11.1, §11.4.5, §11.8 H13, H14, H17)
- **Base:** `main` @ 4474703 (PR #59 merged; it contains the chain tip
  `build/m4b.3-docs-coverage-changelog-notices` @ da25c66). This PR targets `main`.
- **Branch:** `build/m4b.4-legal-pages-notices-operator-commands`, created 2026-12-22T19:07:34Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T19:07:34Z

## Boundary read before the start

- `ci: pass #59@da25c66 (images 51140837292; test 51140837063)` (`ci-boundary.sh --ticket M4b.3 --stack --no-wait`,
  2026-12-22T19:04:26Z).
- External state: expected, `chain-merged(… M4b.3)` under the pre-authorized `ext:merge-in-order`; `origin/main` @
  4474703.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`. HUMAN-H13 is open on RETURN PASS: the
operator chose (GATE DECISIONS 2026-12-22T14:56:03Z) "Continue to M4b, H13 later", with M4b.4 recording a deferral
for the missing values and its launch check failing until H13 is done.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row names M4b.4, the legal pages, intake, the
leak paths or the operator commands. The contract's late clause for REQ-C4-32 names a kind-H row `D-M3.5-<n>`; no
such row exists (M3.5 opened none; M4b.3's run ledger says the same for the docs leg), so the clause is discharged in
the PR and the gap table, with nothing to flip.

## Requirements

Stamped: REQ-B2-21, REQ-B2-22, REQ-B2-24, REQ-B2-25, REQ-B2-36, REQ-B2-39, REQ-B2-40, REQ-C6-13, REQ-C6-14,
REQ-C6-27, REQ-C6-28, REQ-C6-31. Discharged (named): REQ-B2-33 (terms), REQ-C4-32 (terms).

Deliverables 1 to 11 of the contract (legal texts and pages; the eight placeholders; `legal` intake; the
`request_ref` check; the AI-output path; audit events; transparency; RB-12; leaked keys; the remaining §8.12
commands and the per-command harness; the M4b exit report).

## Acceptance criteria

The contract's 16 AC rows: REQ-B2-21, -22, -24, -25, -36, -39, -40, REQ-C6-13, -14, -27, -28, -31, REQ-B2-33
(terms), the M4b exit, REQ-C4-32 (terms), the universal phase-gate AC.

## Plan

Re-confirmed anchors: `es/ops/admin.py` (the entry, M0.8 to M4b.3), `es/db/suppressions.py` (M1.7b's write function
and lift; no `es-admin` suppression command exists yet), `es/registry/flags.py` (`outlet flag`, no `--request`), no
`llm clear-vendor-block` anywhere (manifest: M4b.4 builds it), `es/shell/revoke.py`, `es/shell/deletion.py`,
`es/shell/sessions.py::end_account_sessions`, `es/monitors/lifecycle.py::account_suspended`, `es/console/routes.py`,
`es/console/site.py` (`_SERVED_ELSEWHERE`: "/legal joins with M4b.4"), `config/store_table.toml`, FakeGitHub
(`tests/fakes/github.py`: "The secret-scanning sender is M4b.4's addition"), `es/worker/retention.py`
(`retention_monthly`: "M4b.4 adds closed legal_requests").

1. `es/shell/legal.py`: intake rules (checklists, the DMCA elements, the due reply and its date, states and
   transitions, DMARC, the `request_ref` check, operator-text escaping, `legal.decide` audit).
2. `es/ops/` command modules + `es/ops/admin.py` parsers: `account show|suspend|unsuspend|terminate`, `key revoke`,
   `signup pause|resume`, `legal list|show|add|state|replied`, `ai-output purge`, `suppression apply|lift`,
   `llm clear-vendor-block`, `outlet flag --request`; `--mirror-later` accepted and audited where §8.12 shows it.
3. Audit: `outlet.rights` (flag and registry load), `registry.load` per version, `ai_output.purge`, `legal.decide`.
4. Legal texts `legal/{terms,acceptable-use,privacy}/2026-12-22.md` and `legal/index.md`; `es/config/legal.py` (the
   eight values, `es-legal` secret file); `es/console/legal.py` (render, pages, transparency, launch check);
   production start-up refusal.
5. Leaked keys: `/keys/report-leak`, `/internal/github/secret-scanning` (`es/shell/secret_scanning.py`), the GitHub
   client's key fetch, `secret_scanning_enabled` key and seed, FakeGitHub's sender.
6. `retention_monthly` closed `legal_requests`; `ops/runbook/RB-12.md`; the M4b exit report; ADR-070; D-rows.

## Test matrix

| AC | Tests (planned) |
|---|---|
| REQ-B2-21 | `tests/unit/test_legal_rules.py` (each element missing: reply due for (i), (v), (vi), not for (ii) to (iv); due date); `tests/db/test_legal_intake.py` (`replied` once and only when due); `tests/unit/test_runbook_rb12.py` (template byte for byte); `tests/db/test_legal_intake.py` (a decided suppression applies on every path within 60 s) |
| REQ-B2-22 | `tests/db/test_legal_intake.py`: one command test per scope with only the DMARC result; DMARC fail stays `needs_info`; out-of-domain suppression and flag refused |
| REQ-B2-24, -25, REQ-C6-27, REQ-B2-33, REQ-C4-32 | `tests/unit/test_legal_texts.py` (content checklists per page, privacy rows, store table verbatim, window = `window_days`, no blurb mention, no `{{` with fixture values, sign-in and docs link the privacy page); `tests/db/test_legal_pages.py` (pages served, earlier versions, launch check fails with values absent / no published version); start-up refusal test |
| REQ-B2-36 | `tests/db/test_ai_output.py` (purge, document `ai_off` basis `policy`, outlet `summary_disabled`) |
| REQ-B2-39 | `tests/db/test_audit_events.py` (one row per §2.9 event type) |
| REQ-B2-40 | rendering test with small cells (`tests/unit/test_legal_texts.py`) |
| REQ-C6-13 | `tests/db/test_secret_scanning.py` (signed vectors, bad signature 401, unknown id refetch, fetch failure 503, match revoked + banner, flag off 404, repeat no-op) |
| REQ-C6-14 | `tests/db/test_report_leak.py` (live, dead, garbage byte-identical; live revoked; throttle) |
| REQ-C6-28 | `tests/db/test_legal_intake.py` (each kind complete and incomplete; publisher scopes; refusals; retention clock) |
| REQ-C6-31 | `tests/db/test_es_admin_commands.py` (every §8.12 command through `main` as `es_api`; harness completeness; suspension 403 on REST and MCP) |
| M4b exit | `make pytest`, `make contract`, `make canary`, `make docs`; the exit report |

## Progress

- 2026-12-22T19:07:34Z — branch created; orient, deferrals and contract read; plan and matrix written.
- 2026-12-22T19:35:45Z — implementation and tests in place; D-M4b.4-1 to D-M4b.4-5 appended to `DEFERRALS.md`;
  the fresh-context review running.
- 2026-12-22T20:03:42Z — the review's items applied with tests (item 9 recorded in ADR-070); the final green gate
  started on the final tree.
- 2026-12-22T20:13:12Z — the gate read green (lint, `make docs`, `make pytest`, `make contract`, `make canary`); the
  M4b exit report written; records next.

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 legal texts and pages | MET | `legal/{terms,acceptable-use,privacy}/2026-12-22.md`, `legal/index.md`; `es/console/legal.py` (`render_text`, `listing`, `shown_version`, `LEGAL_ROUTES`: `/legal`, `/legal/{doc}`, `/legal/{doc}/{version}`); `tests/unit/test_legal_texts.py`, `tests/db/test_legal_pages.py` |
| D2 the eight placeholders | MET (values deferred) | `PLACEHOLDERS`, the `es-legal` secret file (`es/config/secrets.py`, `compose.yaml`, `make local-secrets` with invented `example.invalid` values); production start-up refuses without it; the real values are H13's (D-M4b.4-1) |
| D3 `legal` intake | MET | `es/shell/legal.py` (kinds, checklists, DMCA elements, states, DMARC, the due reply, `legal.decide`); `es-admin legal list\|show\|add\|state\|replied`; `tests/unit/test_legal_rules.py`, `tests/db/test_legal_intake.py` |
| D4 `request_ref` check | MET | `es/db/suppressions.py` (`_cite`), `es/registry/flags.py` (`--request`), `check_citation` with the effect check; LR-1 tests now use accepted rows |
| D5 AI-output path | MET | `es/ops/content.py::ai_output_purge`; `tests/db/test_ai_output.py` |
| D6 audit events | MET | `outlet.rights`, `registry.load` per version, `ai_output.purge`, `legal.decide`, `llm.clear_vendor_block`; `tests/db/test_audit_events.py` |
| D7 transparency | MET | `/legal/transparency`, `transparency_cells` (small cells shown as a range); `tests/unit/test_legal_texts.py` |
| D8 RB-12 | MET | `ops/runbook/RB-12.md` (Trigger, Steps, Verify, checklist, the elements, the template block byte for byte); `tests/unit/test_runbook_rb12.py` |
| D9 leaked keys | MET | `/keys/report-leak` (`es/console/leaks.py`), `/internal/github/secret-scanning` (`es/shell/secret_scanning.py`), `GitHubClient.secret_scanning_keys`, `secret_scanning_enabled` (default false), FakeGitHub's signer; `tests/db/test_report_leak.py`, `tests/db/test_secret_scanning.py` |
| D10 §8.12 commands and the harness | MET | `es/ops/accounts.py`, `es/ops/content.py`, `es/ops/admin.py` parsers; `tests/db/test_es_admin_commands.py` (a `CASES` table and a completeness test over the parser) |
| D11 M4b exit report | MET (PENDING the operator) | `docs/build/readouts/M4b-EXIT.md` |
| AC REQ-B2-21 | MET (fixture-verified) | element rules and the due date (`test_legal_rules.py`); `replied` once and only when due; the RB-12 template; a decided suppression on EP-02 within 60 s (`tests/db/test_takedown_safety.py`) |
| AC REQ-B2-22 | MET (fixture-verified) | one test per publisher scope; DMARC fail stays `needs_info`; out-of-domain suppression and flag refused (`test_legal_intake.py`) |
| AC REQ-B2-24 | MET (engineered) | each page's content checklist (`test_legal_texts.py`) |
| AC REQ-B2-25 | MET (engineered) | privacy rows from `config/store_table.toml` verbatim, the window equal to `window_days` |
| AC REQ-B2-36 | MET (fixture-verified) | purge, document `ai_off` basis `policy`, outlet `summary_disabled` (`test_ai_output.py`) |
| AC REQ-B2-39 | MET (fixture-verified) | one row per §2.9 event type (`test_audit_events.py`) |
| AC REQ-B2-40 | MET (engineered) | the transparency page with small cells |
| AC REQ-C6-13 | MET (fixture-verified) | signed vectors with ECDSA P-256 from FakeGitHub; bad signature 401; unknown key id refetch (throttled, stale keys kept); fetch failure 503; match revoked; flag off 404; repeat a no-op; 64 KiB limit |
| AC REQ-C6-14 | MET (fixture-verified) | live, dead and garbage answers byte-identical; live revoked with `leak_reported`; CSRF 403; throttle |
| AC REQ-C6-27 | MET (fixture-verified) | the launch check fails naming H13 and H14 on a migrated database; passes only with values and versions in force; production start-up refusal |
| AC REQ-C6-28 | MET (fixture-verified) | each kind complete and incomplete; refusals; closed rows deleted after 3 years (`es/worker/retention.py`) |
| AC REQ-C6-31 | MET (fixture-verified) | every §8.12 command through `main` as `es_api`; harness completeness; suspension 403 on REST and MCP |
| AC REQ-B2-33 (terms) | MET (engineered) | the terms carry the accuracy notice (`test_legal_texts.py`) |
| AC M4b exit | MET (fixture-verified; PENDING the operator) | `docs/build/readouts/M4b-EXIT.md`, items (1) to (7) |
| AC REQ-C4-32 (terms) | MET (engineered) | the terms describe the AI label model; no `D-M3.5-<n>` row exists to flip |
| AC universal phase-gate | MET | this ledger, ADR-070, BUILD_INDEX and LEDGER at close |
| Accepted → closed without a suppression id (review item 9) | MET DIFFERENTLY | a request answered by `outlet flag --request` stores no suppression id (the `outlet.rights` row names the request); ADR-070 decision 6 records the deviation |
| Out of scope (H13, H14, M4c) | RESPECTED | no real placeholder values, no version published, no production secret mount (D-M4b.4-3), safety records UNWIRED (D-M4b.4-4), alerts not wired (D-M4b.4-5) |
| I-8 / K13 | MET | fixtures use invented values under `example.invalid`; no H13 value or address in the repository |
| I-14 no email | MET | the reply is text the operator sends; nothing here sends mail |
| K10 | MET | no prior design named |
| Changed earlier invariants | MET | audit names `outlet.rights` and `registry.load`; the start-up secret chain adds `es-legal`; the console crawl and the canary coverage add the new routes; the image copies `legal/` |
| Size budget (≤ 2,000) | EXCEEDED, not split | about 2,405 non-test lines (378 of them legal texts and RB-12), about 3,800 test lines; one context sufficed |
| Image build | NOT RUN locally | disk was tight on the build machine; CI's `images` job builds it (read at close) |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` |
| CI (BM-CI-01) | MET at close | the `ci:` line read by `ci-boundary.sh` |
| Status layers (BM-STATUS-01) | MET | AC layers stated; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | MET | no gate on this row; the M4b exit report is PENDING for GATE-G3 |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | no living-record pin; runtime-patch mutation checks on the secret-scanning and report-leak tests killed every mutant |
| Harness (BM-HARNESS-01) | MET | claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended |
| Reporting (BM-DIGEST-01) | MET at close | the last row under the M4b banner: the digest is written after closeout |

## Evidence log

- Local, on this run's test server (port 55453, started for this run), on the final tree, 2026-12-22T20:03Z to
  20:11Z:
  - `make lint` clean (ruff, mypy, the lint harness, including the clock, public and secret rules).
  - `make docs`: 12 pages and the feed.
  - `make pytest`: 5,238 passed, 1 skipped, then the serial leg 22 passed.
  - `make contract`: 455 passed, `shapes: ok (0 problem(s))`.
  - `make canary`: 16 passed; `build/canary/report.json` outcome `pass`, 91 surfaces (56 routes).
- Earlier runs failed only on earlier tests whose invariants this ticket changes (audit names, the secret chain, the
  crawl, the canary coverage, `terms publish` without a file); each was updated with the reason above.
- Subagent checks: a test agent found `legal add` dropping flags of another kind (now refused). Runtime-patch
  mutation checks on the secret-scanning and report-leak tests killed every mutant.
- Fresh-context review (spec, contract and diff only): 12 items. Fixed with tests: the key refetch throttle and stale
  keys; the route answering every method; a missing client as 503; the vendor-block row lock; `SafetyRecordError`
  caught; a naive `--received` as UTC; a bad report body as the same 200; the effect check; the launch check
  requiring a version in force; newlines escaped; the store table header and full stop. Item 9 (closing without a
  suppression id) is recorded in ADR-070.

## Evidence report

PR: see `docs/build/pr/M4b.4.md`. Every AC is met at its required layer (gap table above). Deferrals opened:
D-M4b.4-1 (P, H13 values), D-M4b.4-2 (P, H14 publish), D-M4b.4-3 (H, M4c.3a), D-M4b.4-4 (H, M4c.5a), D-M4b.4-5 (H,
M4c.3b); none closed. Deviations: size over budget; closing without a suppression id (ADR-070); the image not built
locally. The M4b exit report is PENDING the operator; the launch check fails while H13 and H14 are open, as intended.

## CI

`ci: pass #60@05566dd (eval-replay 51159193325; test 51159193320; extraction-gate 51159193372; images 51159193523)`
(`ci-boundary.sh --pr 60`). The `test` job ran 12m48s (M4b.3's #59: 12m54s); `images` 14m52s built the app image
with `legal/`, the build this run did not make locally.

Correction to the gap table's BM-DIGEST-01 row: the last row under the M4b banner is HUMAN-H14 (manifest row 56), not
M4b.4. The digest is written at this session's end (trigger `session-end`), which BM-DIGEST-01 also requires.

Validation at close: `check-build-memory.sh . --staged` no violations; `check-build-memory.sh .` one violation, the
untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop holds as its lock (not a record of this run).
