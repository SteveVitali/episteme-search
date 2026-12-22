# M4b.2: sessions, CSRF, the key and account pages, deletion, export

Implements `docs/tickets/53_M4b.2__sessions-console-deletion-export.md`. Spec: Part 08 §8.2, §8.3, §8.4, §8.6, §8.7,
§8.8, §8.9, §8.11, §8.12, §8.13, §8.14; Part 02 §2.11, §2.12, §2.16; Part 03 §3.6.1, §3.9.6, §3.11.1; Part 04 §4.15,
§4.16; Part 07 §7.4; Part 11 §11.1, §11.11.2. Decision record: ADR-068. Base: `main` @ 18998ad (PR #57 merged); the
branch forks from the chain tip 5866dda, whose closeout commit lands with this PR.

**Requirement ids:** REQ-A3-23, REQ-B2-29, REQ-C6-06, REQ-C6-07, REQ-C6-08, REQ-C6-11, REQ-C6-24, REQ-C6-33.

## Summary

- **Sessions** (§8.2): a cookie's token is looked up by its SHA-256. A session is valid for 8 hours from sign-in and 30
  minutes from its last use, both on the database clock. `last_seen_at` is written at most once a minute.
  `purge_sessions` runs every 15 minutes in the worker. Sign-out ends one session and sign-out-everywhere ends them
  all. `end_account_sessions` is the hook M4b.4's suspension calls.
- **CSRF on every console POST**: Fetch Metadata, then Origin or Referer, then the form token bound to the session's
  hash. A refusal is a 403 page ("Nothing was changed"). **Page headers**: every HTML response carries the CSP (no
  `script-src`; the console ships no script), `Referrer-Policy`, `nosniff` and COOP. `/account*`, `/signin`,
  `/signup/*`, `/auth/*` and `/keys/*` are `no-store`.
- **Keys**:
  - Create: name, scopes and expiry, with `keys_active` 3 and `key_mint`. The secret appears once, in the 201 answer.
  - Rotate: the successor is inserted first, then the old key is set `rotating` with a 7-day grace, in one
    transaction. The successor's secret appears once, in the 200 answer.
  - Revoke: holds from the next request. The safety-record call point sits inside the transaction.
  - The keys page shows each key's last use and its calls on each of the last 7 days.
- **Account pages**:
  - `/account`: keys, today's quotas, banners and monitors (read-only).
  - `/account/usage`: 30 UTC days per key and endpoint class.
  - `/account/export`: one JSON document with the account, key metadata without hashes, monitors with `q`, and 13
    months of daily usage. Its columns come from the store table.
  - `/account/delete`: the login is retyped, then §8.11's steps 1 to 4 run in one transaction.
- **Suspended accounts** (§8.12): the console is read-only. Key actions get a 403; sign-out, export and deletion still
  work.
- **Banners**, derived at render: a leaked-key revocation in the last 30 days, a key in grace, a key within 7 days of
  expiry, a suspended monitor with its reason, the account's suspension, a suspended LLM feature, and
  `console_banner`. The pending-terms banner is M4b.3's.
- **The store table** (§8.11) is `config/store_table.toml`: the policy text word for word, plus each user-linked
  table's columns mapped to the phrase that discloses them. A schema test fails on a user-linked table or column the
  file does not list. M4b.4's privacy page renders this file.
- **The merge-key lint** (§8.13): GitHub identity only on `accounts`, no index or foreign key on `github_login`
  elsewhere, foreign keys to `accounts` on `account_id`, and §11.11 naming E-6 and E-7. The key-hash vector is pinned.

## What changed

- `es/shell/sessions.py`: validation, end one, end all, the purge SQL. `purge.py` and `es/worker/kinds.py`:
  `purge_sessions` (maintenance, 15 min).
- `es/shell/keys.py`: `rotate_key`; `MintError.retry_after`. `revoke.py`: an account filter and the safety-record call
  point. `safety.py` (new): the call shape, `save_record`, `SafetyRecordError`, `UNWIRED`.
- `es/shell/deletion.py` (new): `delete_account` (M4b.4's `account terminate` reuses it), `export_account`.
- `config/store_table.toml`, `es/config/store_table.py` (new): the store table and its one reader.
- `es/console/account.py`, `banners.py`, `headers.py` (new), `routes.py`, `signin.py` (`Console.safety`); eight
  templates; the stylesheet.
- `es/api/app.py`: the page headers in `ApiMiddleware`; console paths matched by route pattern.
- `es/worker/retention.py`: the nightly fold joins `accounts`. Before this change, the fold re-created a deleted
  account's `usage_daily` rows from its remaining events.
- `tests/lint/merge.py` (new) and the `merge-keys` harness row.
- Tests:
  - `tests/db/test_console_account.py` (44) and `tests/db/test_store_table.py` (3).
  - `tests/unit/test_store_table.py`, `test_merge_alignment.py`, `test_console_headers.py`.
  - The canary case and its 16 coverage rows.
  - `tests/support/console.py` helpers.
  - The minimal lint tree gains a graduation map.
  - REQ-F3-01's config grep skips the store table's column maps.
  - A time-of-minute flake fixed in M4b.1's age-gate test.

## Design decisions (ADR-068)

- The store table's source format and location. Three columns that §8.11's wording does not name map to the phrase
  that covers them (D-M4b.2-3 for REC.2).
- The banners are one ordered list of sources, all derived from live state.
- `end_account_sessions` is the suspension hook. `delete_account` is the deletion path. The safety records have three
  call points, `UNWIRED` until M4c.5a. A failed save rolls the change back and the page says what was not done.
- Page headers are applied in the middleware.
- Status codes: create 201; rotate 200; a refused form 400, or 429 with `Retry-After`; CSRF and suspended 403; a key
  that is not this account's live key 404; revoke and sign-out 303.
- Times are shown in UTC, and days are UTC days computed in SQL.
- Self-deletion writes no audit row of its own. The key revocations' audit rows are the record.

## Deviations and findings

- **Size:** 3,351 changed lines without `docs/` (1,805 product, including 316 in `config/store_table.toml`; 1,546
  tests), against the contract's 1,700. One context was enough, so the ticket was not split.
- **D-M4b.2-1 (H, M4c.1)** and **D-M4b.2-2 (H, M4c.3a)**: REQ-B2-29's backups within 14 days and logs within 30 days.
  The in-database half is tested here.
- **D-M4b.2-3 (D, REC.2)**: §8.11's wording does not name `api_keys.account_id`, `rate_limits.limit_class` or
  `monitors.account_id`.
- **D-M4b.2-4 (H, M4c.5a)**: once the safety-record function writes rows, a deletion record names the account in
  `ops_journal` for up to 13 days. §8.11's snapshot row discloses this.

## Verification

- Local runs on this run's test server (PostgreSQL 18.7):
  - ruff, format and mypy clean (559 files).
  - `make lint-harness` clean, with `merge-keys` and `public`.
  - `make lock-check`, `make migrations` and `make worksheet-check` clean.
  - `make pytest`: 4,867 passed, 1 skipped; the serial leg 22 passed.
  - `make contract`: 450 passed, `shapes: ok`.
  - `make canary`: 14 passed, coverage included.
- Mutation pass: 24 mutants, all killed. 22 died on their own. The two halves of the once-a-minute `last_seen_at`
  write guard each other, so they died only when mutated together.
- An independent fresh-context review found no blockers. Fixed, each with a test:
  - a revoked key that had been rotating was shown as still working;
  - the safety-record failure page did not say what was not done;
  - days and times followed the session's time zone;
  - the export and usage windows, calls a day and last use were not pinned;
  - `monitor_matches` was missing from the deletion fixture.

  The `ops_journal` naming is deferred (D-M4b.2-4).
- No external service was called. No production mutation.

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C6-06 | fixture-verified | `tests/db/test_console_account.py::test_a_session_is_valid_at_29_minutes_idle_and_refused_at_31`, `…::test_a_session_is_refused_at_8_hours_however_recently_it_was_used`, `…::test_a_stolen_session_hash_cannot_authenticate`, `…::test_sign_out_everywhere_ends_every_session_of_the_account`, `…::test_last_seen_is_written_at_most_once_a_minute`, `…::test_purge_sessions_deletes_expired_and_idle_rows_as_the_worker` |
| REQ-C6-07 | fixture-verified | `…::test_every_console_post_refuses_a_cross_site_foreign_header_less_or_wrong_token_request` (8 cases × 6 routes, state unchanged), `…::test_a_same_origin_form_succeeds_by_fetch_metadata_origin_or_referer` |
| REQ-C6-08 | fixture-verified | `…::test_a_crawl_of_every_console_route_finds_no_script_and_every_header`; `tests/unit/test_console_headers.py` |
| REQ-C6-11 | fixture-verified | `…::test_after_a_rotation_both_keys_work_at_day_6_and_the_old_one_fails_at_day_8`, `…::test_a_revoked_key_fails_on_its_next_call_without_a_restart`, `…::test_a_created_key_is_revealed_once_in_its_post_response_and_works`, `…::test_a_fourth_active_key_is_refused`, `…::test_an_eleventh_mint_within_24_hours_is_refused` |
| REQ-A3-23 | fixture-verified | `…::test_a_created_key_is_revealed_once_in_its_post_response_and_works` (not on any later page, in no table), `…::test_a_revoked_key_fails_on_its_next_call_without_a_restart` |
| REQ-B2-29 | fixture-verified | `…::test_deletion_leaves_the_id_only_in_usage_events_and_audit_log[False/True]` (keys revoked; monitors, matches, sessions, idempotency, the account gone; only the cooldown ban), `…::test_after_deletion_the_remaining_rows_age_out` (the TTL check), `…::test_the_nightly_fold_skips_a_deleted_account`; logs and backups: D-M4b.2-1, D-M4b.2-2 |
| REQ-C6-24 | fixture-verified | `tests/db/test_store_table.py` (an unlisted column or table fails), `tests/unit/test_store_table.py` (§8.11 verbatim), `…::test_deletion_leaves_the_id_only_in_usage_events_and_audit_log`, `…::test_the_export_has_every_listed_field` |
| REQ-C6-33 | engineered | `tests/unit/test_merge_alignment.py` (the lint, planted violations, E-6/E-7, the frozen hash), `tests/db/test_store_table.py::test_github_identity_lives_only_on_accounts_keyed_by_account_id` |
| Canary (§11.5.2) | fixture-verified | `tests/canary/test_canaries.py::test_the_signed_in_console_carries_no_canary` (the `KEY` canary only in the create answer); 16 `route:` rows in `tests/canary/coverage.py` |
| Handoff | engineered | D-M4b.2-1 (M4c.1), D-M4b.2-2 (M4c.3a) |
| Phase gate | agentic | run ledger, ADR-068, DEFERRALS (D-M4b.2-1 to -4), BUILD_INDEX, LEDGER |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
