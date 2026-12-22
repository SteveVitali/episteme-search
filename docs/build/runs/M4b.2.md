# Run ledger — M4b.2 (Sessions, CSRF, key and account pages, deletion, export)

- **Spec:** `docs/tickets/53_M4b.2__sessions-console-deletion-export.md` (+ Part 08 §8.2, §8.3 "States", "Operations",
  `key_mint`, `keys_active`, §8.4 rows "User | the console" and the banner rule, §8.6 "Settlement", §8.7, §8.8's banner
  row, §8.9, §8.11, §8.12's last paragraph, §8.13, §8.14 REQ-C6-06, -07, -08, -11, -24, -33; Part 02 §2.11, §2.12,
  §2.16 REQ-B2-29; Part 03 §3.6.1 `console_sessions`, §3.9.6, §3.11.1; Part 04 §4.15 A3-23, §4.16 REQ-A3-23; Part 07
  §7.4; Part 11 §11.1 M4b exit row, §11.11.2)
- **Base:** `build/m4b.1-github-sign-in-sign-up-gates` @ 5866dda (the chain tip). PR #57 was merged to `main` as
  18998ad, which contains 5866dda; this PR targets `main`.
- **Branch:** `build/m4b.2-sessions-console-deletion-export`, created 2026-12-22T16:30:30Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T16:30:30Z

## Boundary read before the start

- `ci: pass #57@5866dda (extraction-gate 51106713267; test 51106713305; images 51106713283; eval-replay 51106713515)`
  (`ci-boundary.sh --ticket M4b.1 --stack --no-wait`).
- External state: expected, `chain-merged(… M4b.1)` under the pre-authorized `ext:merge-in-order`; `origin/main` @
  18998ad.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row names M4b.2, sessions, the console's key
pages, deletion or export, so none closes here. The manifest's late-closing table names two rows this ticket opens
(REQ-B2-29: backups within 14 days → M4c.1; logs within 30 days → M4c.3a), both kind H.

## Requirements

Stamped: REQ-A3-23, REQ-B2-29, REQ-C6-06, REQ-C6-07, REQ-C6-08, REQ-C6-11, REQ-C6-24, REQ-C6-33.

1. D1 session validation: hash lookup, absolute 8 h and idle 30 min on the database clock, `last_seen_at` written at
   most once a minute, the purge every 15 minutes, and a session-deletion hook for suspension.
2. D2 CSRF on every console POST, the session's hash as the binding; the four page headers on every HTML response;
   `no-store` on §8.2's paths.
3. D3 the key lifecycle in the console: create (name, scopes, expiry; `keys_active`; `key_mint`), reveal once in the
   POST response under `no-store`, rotate (successor first, one transaction, 7-day grace), revoke (next request; the
   safety-record call point), last use and calls a day.
4. D4 the account pages: `/account`, `/account/usage`, `/account/export`, `/account/delete` (§8.11 steps 1 to 4 in one
   transaction), `/signout`, `/account/sessions/revoke-all`, and the suspended account's read-only console.
5. D5 banners derived at render (every §8.8 banner but pending terms).
6. D6 the store table as one committed machine-readable source; a schema test on user-linked columns.
7. D7 the merge-alignment lint of §8.13.

## Acceptance criteria

- AC1 REQ-C6-06: 29 and 31 minutes idle, 8 h absolute, a stolen hash, "everywhere". *(fixture-verified)*
- AC2 REQ-C6-07: cross-site, foreign-origin, header-less or wrong-token POST → 403; same-origin succeeds.
  *(fixture-verified)*
- AC3 REQ-C6-08: a crawl of every console route, no `<script>`, every header, `no-store`. *(fixture-verified)*
- AC4 REQ-C6-11: both keys at day 6, the old one fails at day 8; a revoked key fails on its next call; the secret
  cannot be fetched again; a 4th active key and an 11th mint in 24 h refused. *(fixture-verified)*
- AC5 REQ-A3-23: the secret cannot be read back; a revoked key fails on its next request. *(fixture-verified)*
- AC6 REQ-B2-29: deletion of an active and a suspended account; only the cooldown ban; a TTL check of the in-database
  rows. *(fixture-verified)*
- AC7 REQ-C6-24: an unlisted user-linked column fails; after deletion only `usage_events` and `audit_log` hold the id;
  the export has every listed field. *(fixture-verified)*
- AC8 REQ-C6-33: the lint, and the E-6 and E-7 check. *(engineered)*
- AC9 canary: a case per new console route; the `KEY` canary only in the one POST response that reveals it.
  *(fixture-verified)*
- AC10 handoff: REQ-B2-29's logs and backups as kind-H rows. *(engineered)*
- AC11 the universal phase-gate AC. *(agentic)*

## Plan

1. `es/shell/sessions.py` (validate, end, end-all, the purge SQL), `es/shell/purge.py` and `es/worker/kinds.py`
   (`purge_sessions`, 15 min).
2. `es/console/headers.py` and `ApiMiddleware` (the page headers); `es/console/routes.py` (the routes,
   `is_console_path`).
3. `es/shell/keys.py` (`rotate_key`, `MintError.retry_after`), `es/shell/revoke.py` (the account filter and the
   safety-record call point), `es/shell/safety.py` (the call shape, `UNWIRED`).
4. `es/shell/deletion.py` (`delete_account`, `export_account`), `config/store_table.toml` and
   `es/config/store_table.py`; the fold joined to `accounts`.
5. `es/console/account.py`, `es/console/banners.py`, the templates and the stylesheet.
6. `tests/lint/merge.py` and its harness row.
7. Tests: the DB flows, the store table against the spec and the schema, the lint, the headers, the canary case and its
   coverage rows. ADR-068, the D-rows, the PR.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 REQ-C6-06 | `tests/db/test_console_account.py::test_a_session_is_valid_at_29_minutes_idle_and_refused_at_31`, `…::test_a_session_is_refused_at_8_hours_however_recently_it_was_used`, `…::test_last_seen_is_written_at_most_once_a_minute`, `…::test_a_stolen_session_hash_cannot_authenticate`, `…::test_sign_out_ends_this_session_only_and_clears_the_cookie`, `…::test_sign_out_everywhere_ends_every_session_of_the_account`, `…::test_the_suspension_hook_ends_every_session_of_the_account`, `…::test_purge_sessions_deletes_expired_and_idle_rows_as_the_worker`, `…::test_a_page_without_a_session_redirects_to_sign_in_and_a_post_changes_nothing`, `…::test_a_sign_up_lands_on_the_account_page` |
| AC2 REQ-C6-07 | `…::test_every_console_post_refuses_a_cross_site_foreign_header_less_or_wrong_token_request` (8 cases × the 6 POST routes), `…::test_a_same_origin_form_succeeds_by_fetch_metadata_origin_or_referer` |
| AC3 REQ-C6-08 | `…::test_a_crawl_of_every_console_route_finds_no_script_and_every_header`; `tests/unit/test_console_headers.py` |
| AC4, AC5 REQ-C6-11, REQ-A3-23 | `…::test_a_created_key_is_revealed_once_in_its_post_response_and_works`, `…::test_create_refuses_a_bad_name_scope_or_expiry_and_writes_nothing`, `…::test_a_fourth_active_key_is_refused`, `…::test_an_eleventh_mint_within_24_hours_is_refused`, `…::test_a_refused_rotation_mid_charge_count_is_honest`, `…::test_after_a_rotation_both_keys_work_at_day_6_and_the_old_one_fails_at_day_8`, `…::test_only_an_active_unexpired_key_rotates`, `…::test_a_revoked_key_fails_on_its_next_call_without_a_restart`, `…::test_a_key_of_another_account_cannot_be_rotated_or_revoked`, `…::test_a_revocation_whose_safety_record_fails_changes_nothing`, `…::test_a_revocation_saves_its_safety_record_in_the_change`, `…::test_the_keys_page_shows_each_keys_calls_a_day_and_last_use`, `…::test_a_revoked_key_that_was_rotating_is_not_shown_as_working`; `tests/unit/test_merge_alignment.py::test_the_key_hash_input_is_frozen` |
| D5 banners, §8.12 | `…::test_banners_are_derived_at_render`, `…::test_a_suspended_account_reads_but_cannot_change_keys_and_can_export_sign_out_and_delete` |
| AC6 REQ-B2-29 | `…::test_deletion_leaves_the_id_only_in_usage_events_and_audit_log[False/True]`, `…::test_deletion_needs_the_login_retyped_and_changes_nothing_otherwise`, `…::test_a_deletion_whose_safety_record_fails_changes_nothing`, `…::test_after_deletion_the_remaining_rows_age_out`, `…::test_the_nightly_fold_skips_a_deleted_account`, `…::test_an_upsert_after_an_earlier_abuse_ban_keeps_the_abuse_ban` |
| AC7 REQ-C6-24 | `tests/db/test_store_table.py` (every user-linked table and column listed, planted ones fail), `tests/unit/test_store_table.py` (§8.11 verbatim, the loader's refusals, the export columns); `…::test_the_export_has_every_listed_field`, `…::test_the_usage_page_shows_30_days_per_key_and_class_and_each_keys_last_use`, the deletion tests |
| AC8 REQ-C6-33 | `tests/unit/test_merge_alignment.py` (the harness row, the clean tree, each planted violation, E-6/E-7), `tests/db/test_store_table.py::test_github_identity_lives_only_on_accounts_keyed_by_account_id`; `make lint-harness` (`merge-keys`) |
| AC9 canary | `tests/canary/test_canaries.py::test_the_signed_in_console_carries_no_canary`; `tests/canary/coverage.py` (16 `route:` rows) |
| AC10 handoff | `docs/tickets/DEFERRALS.md` D-M4b.2-1, D-M4b.2-2 |

## Progress

- 2026-12-22T16:30:30Z — Phase 0 done: orient, boundary reads, branch created, spec and anchors read.
- 2026-12-22T16:51:20Z — implementation (shell, console, store table, lint), the DB, unit and canary tests; ruff and
  mypy clean; the fresh-context review running.
- 2026-12-22T17:03:42Z — the review's items applied with tests; mutation pass; ADR-068; D-M4b.2-1 to -4 opened.

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 sessions | MET | AC1 tests; `purge_sessions` in the registry (maintenance, 15 min) and run as the worker; `end_account_sessions` for M4b.4 |
| D2 CSRF, headers | MET | AC2, AC3 tests; `ApiMiddleware` applies `page_headers` to every response outside `/v1` |
| D3 key lifecycle | MET | AC4, AC5 tests; rotation in one transaction (successor first); revocation's safety-record call point; calls a day and last use on the keys page |
| D4 account pages | MET | the deletion, export, usage, sign-out and suspended-console tests |
| D5 banners | MET | `test_banners_are_derived_at_render` (leak, grace, expiry, monitor, LLM, `console_banner`; none stored) |
| D6 store table | MET | `config/store_table.toml` (§8.11 verbatim, tested), the schema test with planted columns and tables |
| D7 merge lint | MET | `merge-keys` harness row; the live-catalog check |
| §8.11 text vs schema | MET DIFFERENTLY | three columns the text does not name map to covering phrases: ADR-068 decision 2, D-M4b.2-3 (D, REC.2) |
| Safety records named in `ops_journal` | DEFERRED | D-M4b.2-4 (H, M4c.5a): once the function writes rows, the deletion record names the account for up to 13 days |
| Out of scope (M4b.3, M4b.4, M4c.5a, M4c.3a, M4c.1) | RESPECTED | no terms banner or notice codes, no privacy page or `es-admin` commands, no safety-record function, no log or snapshot retention |
| AC1 to AC7, AC9 | MET (fixture-verified) | the test matrix |
| AC8 | MET (engineered) | the lint and its planted cases |
| AC10 handoff | MET (engineered) | D-M4b.2-1 (H, M4c.1, backups), D-M4b.2-2 (H, M4c.3a, logs); no manifest amendment records it |
| AC11 universal phase-gate | MET | this ledger, ADR-068, DEFERRALS, BUILD_INDEX and LEDGER at close |
| I-8 key secrets | MET | the secret only in the 201/200 answer (canary: `KEY` in that response only, in no table, log, header or other response) |
| I-9 query text | MET | the export carries `q`; no other page or log does (canary) |
| I-12 lifetimes | MET | sessions, bans and GCRA on `now()`; key grace on the app clock (FakeClock in the day-6/day-8 test); days are UTC days under a +14 h session zone |
| I-14, K13 | MET | no email; fixture logins and ids invented |
| Pre-existing: the fold re-created a deleted account's `usage_daily` | FIXED | `_FOLD_USAGE` joins `accounts`; `test_the_nightly_fold_skips_a_deleted_account` |
| Pre-existing: a 1-in-60 flake in M4b.1's age-gate test | FIXED | the fixture's creation time pinned mid-minute (`tests/db/test_signin.py`) |
| Size budget (≤ 1,700) | EXCEEDED, not split | 3,351 changed lines without `docs/` (1,805 product incl. 316 of `config/store_table.toml`, 1,546 tests); one context sufficed |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` |
| CI (BM-CI-01) | MET at close | the `ci:` line read by `ci-boundary.sh` |
| Status layers (BM-STATUS-01) | MET | AC layers stated; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | MET | the landing barrier read live; no answer needed |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; 24 mutants, all killed (two only together, see below) |
| Harness (BM-HARNESS-01) | MET | claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended |
| Reporting (BM-DIGEST-01) | N/A | not a block, a gate or the last row under a banner |

## Evidence log

- Local, on this run's test server (PostgreSQL 18.7, port 55452), on the final tree:
  - `ruff format --check` and `ruff check` clean; `mypy` clean over 559 files; `make lint-harness` clean (with
    `merge-keys` and `public`); `make lock-check`, `make migrations`, `make worksheet-check` clean.
  - `make pytest`: 4,867 passed, 1 skipped (335.40 s), then the serial leg 22 passed.
  - `make contract`: 450 passed, `shapes: ok (0 problem(s))`.
  - `make canary`: 14 passed (coverage included).
- An earlier full run lost 220 tests to `server closed the connection unexpectedly` at connect (the server did not
  restart; its log shows no crash). The files involved, re-run, passed but one: M4b.1's
  `test_a_29_day_old_github_account_is_refused_with_its_eligible_date`, a time-of-minute flake (fixed above). That
  run's one real failure was REQ-F3-01's config grep (`tests/unit/test_quotas.py`) flagging the store table's
  `spend_calls.budgets` column key; the grep now skips the store table's column maps (ADR-068 consequences).
- Mutation pass (a scratch copy; each mutant run against `tests/db/test_console_account.py` or the lint's tests):
  idle check removed; purge predicate without idle; purge every 60 min; grace 9 days; revoke without the account
  filter; step 2 without `usage_daily`; step 2 without nulling `spend_calls`; the cooldown ban as `abuse`; the fold
  without the join; CSRF check 3 unbound; page headers not applied; `no-store` not applied; `secret_sha256` exported;
  "works until" on a revoked key; rotation without the `key_mint` charge; create allowed while suspended; revoke's and
  delete's safety records skipped (2); the day from `current_date` (2); times not converted to UTC; the E-6/E-7 check
  removed — 22 killed singly. The two halves of "`last_seen_at` once a minute" (the stale flag, the UPDATE's guard)
  each survived alone (each masks the other) and were killed together.
- Fresh-context review (an independent subagent given the code and the contract, not this ledger's conclusions): no
  blockers. Dispositions:
  1. A revoked key that had been rotating still read "works until … replaced by". Fixed: shown for `rotating` only
     (and "revoked: revoked" tidied); a test.
  2. A failed safety-record upload answered the generic 503 page, not saying the key was not revoked (§8.3 "says
     so"). Fixed: `SafetyRecordError` through `save_record`; the page says what was not changed; tests.
  3. Days and times followed the session's time zone. Fixed: UTC days in SQL, times converted to UTC; the usage and
     keys tests run under a UTC+14 session zone.
  4. The deletion record will name the account in `ops_journal` once M4c.5a writes rows. Deferred: D-M4b.2-4.
  5.–7. The 13-month export window, the 30-day usage window, calls a day and last use were not pinned. Fixed: rows at
     12 and 29 days/months in, a test of the keys page's 7 columns and last use.
  8. `monitor_matches` was not in the deletion fixture. Fixed: a match is seeded and gone after deletion.
  9. The sign-out forms' refusal pages were not crawled. Not changed: every response goes through the same middleware,
     and the CSRF test asserts their 403 HTML pages.
  10. ADR-068 and the D-rows were missing at review time. Written.

## Evidence report

AC1 to AC7 and AC9 are met (fixture-verified), AC8 and AC10 are met (engineered) and AC11 is met (agentic).
- Deferrals: opened D-M4b.2-1 (H, M4c.1: backups within 14 days), D-M4b.2-2 (H, M4c.3a: logs within 30 days),
  D-M4b.2-3 (D, REC.2: §8.11's wording of three columns), D-M4b.2-4 (H, M4c.5a: the deletion record in
  `ops_journal`); none closed.
- Decisions: ADR-068 (13 decisions).
- The size budget was exceeded (3,351 lines against 1,700) and the ticket was not split.
- CI at c49fd1b: `test` and `eval-replay` pass (`test` 8 min 35 s); `images` and `extraction-gate` did not run (no
  path of theirs changed).
- **Closed:** 2026-12-22T17:30:15Z
- **ci:** pass #58@c49fd1b (test 51119995376; eval-replay 51119995223)
