# Run ledger — M4b.3 (Docs, coverage page, changelog, notices)

- **Spec:** `docs/tickets/54_M4b.3__docs-coverage-changelog-notices.md` (+ Part 08's `policy_config` rows
  `console_banner`, `terms_version`, `aup_version`, `privacy_version`; §8.8; §8.9; §8.12 rows `banner set|clear` and
  `terms publish`; §8.14 REQ-C6-25, -26, -29, -30; Part 01 §1.4.6, §1.6.3, §1.7, §1.10.5, §1.12.5; Part 02 §2.13,
  §2.14, §2.16 REQ-B2-43; Part 04 §4.1, §4.16 REQ-A1-09; Part 07 §7.5, §7.9; Part 10 §10.5; Part 11 §11.1, §11.6)
- **Base:** `build/m4b.2-sessions-console-deletion-export` @ 795ce05 (the chain tip). PR #58 was merged to `main` as
  deddbe9, which contains 795ce05; this PR targets `main`.
- **Branch:** `build/m4b.3-docs-coverage-changelog-notices`, created 2026-12-22T17:43:28Z (git reflog, branch
  creation)
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T17:43:28Z (git reflog, branch creation)
- **Closed:** 2026-12-22T18:48:47Z
- **ci:** pass #59@af9bdc1 (test 51137719639; images 51137719745)

## Boundary read before the start

- `ci: pass #58@795ce05 (eval-replay 51123789192; test 51123788953)` (`ci-boundary.sh --ticket M4b.2 --stack
  --no-wait`).
- External state: expected, `chain-merged(… M4b.2)` under the pre-authorized `ext:merge-in-order`.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row names M4b.3, the docs, the coverage page,
the changelog, terms changes or the notice codes. The contract's late clause for REQ-C4-32 names a kind-H row
`D-M3.5-<n>`; no such row exists (M3.5 opened none for the docs leg), so the clause is discharged in the PR and the gap
table, with nothing to flip. REQ-B2-33's docs leg is in §11.1's table for M4b.3.

## Requirements

Stamped: REQ-A1-09, REQ-B2-43, REQ-C6-25, REQ-C6-26, REQ-C6-29, REQ-C6-30. Discharged (named): REQ-B2-33 (docs),
REQ-C4-32 (docs).

1. D1 the docs build: `docs/site/` Markdown rendered at build time; the reference generated from OpenAPI; quotas from
   configuration; fails on a broken link or a missing operation; no CDN, no client rendering; joins `test`.
2. D2 the docs content: quickstart, keys and authentication, MCP setup, webhooks (receiver duties and guidance),
   errors, coverage lag and exclusions, the CC-NEWS credit and the CCBot block, the accuracy notice; the `/` page.
3. D3 `/coverage` per §8.9 items 1 to 5, through EP-07's query, cached 10 minutes, naming `window_days`.
4. D4 `/changelog` and `/changelog.atom` from `CHANGELOG.md`; the feed validates.
5. D5 terms changes: the four members; `terms publish` (30 days, `--editorial`); the acceptance page first, with
   sign-out, export and deletion reachable, deferrable only during the notice; acceptance writes `tos_version` and
   `tos_accepted_at`; the pending-terms banner; the Acceptable Use and privacy rules.
6. D6 the four notice codes on success envelopes, each at most once; `banner set|clear`; MCP pass-through.
7. D7 the status line on every console page.

## Acceptance criteria

- AC1 REQ-A1-09: both statements, the median and p95 lag and the CCBot exclusion. *(engineered)*
- AC2 REQ-B2-43: a docs checklist test for the CC-NEWS credit. *(engineered)*
- AC3 REQ-C6-25: a fixture render; totals equal EP-07's sums; the window equals `window_days`. *(fixture-verified)*
- AC4 REQ-C6-26: the build fails on a broken link and a missing operation; the Atom feed validates; the build runs in
  `test`. *(engineered)*
- AC5 REQ-C6-29: 29 days refused; the notice only to accounts that have not accepted; acceptance updates
  `tos_version`. *(fixture-verified)*
- AC6 REQ-C6-30: envelope contract tests for each code, each at most once; MCP passes them through.
  *(fixture-verified)*
- AC7 REQ-B2-33 (docs): a docs checklist test finds the accuracy notice. *(engineered)*
- AC8 canary: a case per new console route; `DESC` never appears while the blurb switch is off. *(fixture-verified)*
- AC9 REQ-C4-32 (docs): the docs built from OpenAPI describe the AI label, `model` and `provenance`. *(engineered)*
- AC10 the universal phase-gate AC. *(agentic)*

## Plan

1. `es/ops/policy.py` (the banner and version kinds), `es/shell/terms.py` (versions, offer, publish),
   `es/ops/admin.py` (`banner set|clear`, `terms publish`).
2. `es/shell/notices.py` (`PolicyCache`, `AccountNotices` at step 7) and `es/api/app.py` wiring.
3. `es/console/markdown.py`, `es/console/site.py` (build, reference, changelog, Atom, routes), `docs/site/`,
   `CHANGELOG.md`, `Makefile` `docs`, CI step, Dockerfile stage.
4. `es/console/coverage.py`, `es/console/status.py`, templates; `/account/terms` in `es/console/account.py`,
   `signin.py` landing, the `terms-pending` banner.
5. Tests: unit (terms, docs site), DB (publish, gate, banners, coverage, status), contract (notices, MCP), canary.
   ADR-069, the PR.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 REQ-A1-09 | `tests/unit/test_docs_site.py::test_req_a1_09_the_coverage_docs_state_the_lag_and_the_ccbot_exclusion` |
| AC2 REQ-B2-43 | `…::test_req_b2_43_the_docs_credit_cc_news_and_say_how_a_publisher_blocks_ccbot` |
| AC3 REQ-C6-25 | `tests/db/test_console_public.py::test_the_coverage_page_totals_equal_ep_07s_sums_and_name_the_window`, `…::test_the_coverage_page_is_kept_ten_minutes` |
| AC4 REQ-C6-26 | `test_docs_site.py::test_a_broken_internal_link_or_anchor_fails_the_build`, `…::test_an_operation_or_schema_missing_from_the_reference_fails_the_build`, `…::test_the_changelog_feed_is_valid_atom`, `…::test_the_repository_docs_build_with_every_operation_and_schema_in_the_reference`, `…::test_no_page_carries_script_or_fetches_from_elsewhere`; `tests/unit/test_workflows.py` (`docs` in `test`) |
| AC5 REQ-C6-29 | `tests/unit/test_terms.py` (10 tests); `test_console_public.py::test_terms_publish_refuses_29_days_and_publishes_30_with_its_audit_row`, `…::test_editorial_changes_current_only_and_policy_set_cannot_write_the_members`, `…::test_an_acceptable_use_change_needs_the_terms_version_of_its_date`, `…::test_an_account_that_has_not_accepted_reaches_the_acceptance_page_first_with_export_and_deletion_open`, `…::test_the_notice_and_banner_reach_only_accounts_that_have_not_accepted_and_can_be_deferred` |
| AC6 REQ-C6-30 | `tests/contract/test_account_notices.py` (5 tests, MCP included); `test_console_public.py::test_banner_set_and_clear_reach_the_console_and_the_api` |
| AC7 REQ-B2-33 | `test_docs_site.py::test_req_b2_33_the_docs_carry_the_accuracy_notice` |
| AC8 canary | `tests/canary/test_canaries.py::test_the_public_pages_and_the_terms_page_carry_no_canary`; `tests/canary/coverage.py` (15 `route:` rows) |
| AC9 REQ-C4-32 | `test_docs_site.py::test_req_c4_32_the_docs_describe_the_ai_label_model_and_provenance_fields` |
| D7 status line | `test_console_public.py::test_every_console_page_carries_the_status_line` |

## Progress

- 2026-12-22T17:43:28Z — Phase 0 done: orient, boundary reads, branch created (git reflog time), spec and anchors read.
- 2026-12-22T18:14:29Z — implementation, unit, DB, contract and canary tests; lint, contract and canary green; a
  mutation pass; ADR-069; the fresh-context review running.
- 2026-12-22T18:33:08Z — the review's items applied with tests; the green gate rerun (lint, `make pytest`,
  `make contract`, `make canary`, the image); ADR-069 written.

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 docs build | MET | `es/console/site.py` (`build_site`, `reference`, `_check_links`), `make docs` (0.98 s), the `test` job's "Docs build" step and `Makefile` `test`; `Dockerfile` stage `site` (only `site.json` in the image); AC4 tests |
| D2 docs content | MET | `docs/site/` (home, index, quickstart, keys, quotas, mcp, webhooks, errors, ai-output, coverage) and the generated reference; AC1, AC2, AC7, AC9 tests; quotas rendered from configuration (`test_the_quotas_page_renders_the_values_of_configuration`) |
| D3 `/coverage` | MET | `es/console/coverage.py` (EP-07's `LIST_SQL`, `search_window()`, 600 s); AC3 tests and the failed-read test |
| D4 changelog and Atom | MET | `changelog_entries`, `atom_feed`; `test_the_changelog_feed_is_valid_atom`; duplicate and malformed entries refused |
| D5 terms changes | MET | `es/shell/terms.py`, `es-admin terms publish`, `/account/terms`, the `terms-pending` banner; AC5 tests; the Acceptable Use banner test |
| D6 notice codes | MET | `es/shell/notices.py` at step 7; `tests/contract/test_account_notices.py`; the end-to-end `PolicyCache` test |
| D7 status line | MET | `es/console/status.py`; `test_every_console_page_carries_the_status_line`, `test_a_failing_budget_reader_says_the_status_is_unavailable` |
| Privacy notice over the API | MET DIFFERENTLY | §8.8's `terms-update` condition is acceptance, which privacy does not take: a privacy `next` reaches every account's console banner and no API notice (ADR-069 decision 6) |
| AC1 REQ-A1-09 | MET (engineered) | `test_req_a1_09_the_coverage_docs_state_the_lag_and_the_ccbot_exclusion` |
| AC2 REQ-B2-43 | MET (engineered) | `test_req_b2_43_the_docs_credit_cc_news_and_say_how_a_publisher_blocks_ccbot` |
| AC3 REQ-C6-25 | MET (fixture-verified) | `test_the_coverage_page_totals_equal_ep_07s_sums_and_name_the_window` (totals against EP-07's own response; the window from `policy_config`) |
| AC4 REQ-C6-26 | MET (engineered) | the broken-link, missing-operation (anchors read back from the rendered HTML) and Atom tests; `docs` in `test` (`tests/unit/test_workflows.py`) |
| AC5 REQ-C6-29 | MET (fixture-verified) | 29 days refused, 30 published with its audit row; the gate and the deferral tests; `tos_version`/`tos_accepted_at` written |
| AC6 REQ-C6-30 | MET (fixture-verified) | each code once on EP-02, none on a refusal, conditions, terms-update after acceptance and in force, MCP `get_document` structured content and `Notice [code]` lines |
| AC7 REQ-B2-33 (docs) | MET (engineered) | `test_req_b2_33_the_docs_carry_the_accuracy_notice` |
| AC8 canary | MET (fixture-verified) | `test_the_public_pages_and_the_terms_page_carry_no_canary` (15 `route:` cases; blurb switch off; `DESC` absent) |
| AC9 REQ-C4-32 (docs) | MET (engineered) | `test_req_c4_32_the_docs_describe_the_ai_label_model_and_provenance_fields`; no `D-M3.5-<n>` row exists to flip |
| AC10 universal phase-gate | MET | this ledger, ADR-069, BUILD_INDEX and LEDGER at close |
| Out of scope (M4b.4, HUMAN-H14, the opening entry) | RESPECTED | no `/legal` pages or legal texts (links to `/legal/...` answer 404 until M4b.4), no other §8.12 command, fixture versions only; `CHANGELOG.md` has one starting entry, not the opening one |
| I-6 no third-party text | MET | docs and fixtures are written here; the CC-NEWS credit is our sentence with a link |
| I-10 one registry | MET | the reference is the application's own OpenAPI document |
| I-14 no email | MET | no address, no `mailto:` (the renderer refuses it) |
| I-15 writer lint | MET | `console_banner` and the three version keys only through `set_policy` from `banner` and `terms publish`; `policy set` refuses them |
| K10 | MET | no prior design named |
| Changed earlier invariants | MET | `test_compose` checks the final stage and the site stage separately; `/docs` and `/` are now product routes (`test_api_registry`, `test_api_endpoints`) |
| Size budget (≤ 1,600) | EXCEEDED, not split | 1,497 product lines + 303 of docs Markdown and `CHANGELOG.md`, 975 test lines; one context sufficed |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` or a named git time |
| CI (BM-CI-01) | MET at close | the `ci:` line read by `ci-boundary.sh` |
| Status layers (BM-STATUS-01) | MET | AC layers stated; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | MET | no gate on this row |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | no living-record pin (the changelog test derives its count from the file); 11 mutants, all killed |
| Harness (BM-HARNESS-01) | MET | claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended |
| Reporting (BM-DIGEST-01) | N/A | not a block, a gate or the last row under a banner |

## Evidence log

- Local, on this run's test server (PostgreSQL 18.7, port 55460, started for this run), on the final tree:
  - `make lint` clean (ruff, mypy over 625 files, the lint harness); `ruff format --check` clean; `make lock-check`,
    `make migrations`, `make worksheet-check` clean.
  - `make pytest`: 4,910 passed, 1 skipped (342.86 s), then the serial leg 22 passed.
  - `make contract`: 455 passed, `shapes: ok (0 problem(s))`.
  - `make canary`: 15 passed (coverage included).
  - `make docs`: 12 pages and the feed in 0.98 s (the `test` job's added cost).
  - `docker build` of the app image: the `site` stage builds `site.json`; the image holds `build`, `config`, `data`,
    `es` and `Site.load()` reads 12 pages.
- An earlier full run lost about 260 tests to dropped connections at connect time (the known local flake, the server's
  log shows only the harness's own `DROP DATABASE … WITH (FORCE)` terminations); the 21 files involved passed on
  re-run (431 passed), and the next two full runs were clean. That run's real failures were three earlier tests whose
  invariants this ticket changes (above).
- Mutation pass (a scratch copy): the `service-notice` add removed; `NOTICE_DAYS` 29; the link check emptied; the
  coverage cache 0 s; the gate always open; the expiring window 9 days; the Acceptable Use banner keyed to its own
  version; the coverage read's period not kept on failure; the status line catching only database errors; the policy
  read without `console_banner`; the reference's anchors taken from the document instead of the HTML. All 11 killed.
- Fresh-context review (spec, contract and diff only): two bugs (the missing-operation check compared the document
  with itself; the Acceptable Use banner checked the wrong version), one spec reading (privacy over the API), two test
  gaps (`PolicyCache`'s own read; the coverage failure path), two robustness items (the coverage cache on failure; the
  status line on a non-database error) and nits (list numbering after a code block, `javascript:` links, duplicate
  changelog entries, the 30-day count, a docstring). All fixed with tests, or recorded in ADR-069 (privacy, the
  30-day count); the unlinked `/account/terms` text in the banner is left as text, as every banner is.

## Evidence report

PR: see `docs/build/pr/M4b.3.md`. Every AC is met at its required layer (gap table above); no deferral opened or
closed; one MET-DIFFERENTLY reading (privacy over the API, ADR-069). Verification: lint, `make pytest`,
`make contract`, `make canary`, `make docs` and the image build, all green locally; CI is read at close.

## CI

`ci: pass #59@af9bdc1 (test 51137719639; images 51137719745)` (`ci-boundary.sh --pr 59`). The `test` job ran 12m54s
(M4b.2's #58: 11m11s); its "Docs build" step took 3 s. The job's length against §11.6's 8-minute median is the open
D-M3.4c-1 row and the 2026-12-15 OPEN FINDINGS line, not this ticket's: the docs build is 3 s of it.

Validation at close: `check-build-memory.sh . --staged` no violations; `check-build-memory.sh .` one violation, the
untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop holds as its lock (not a record of this run).
