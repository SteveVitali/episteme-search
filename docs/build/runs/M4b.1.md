# Run ledger — M4b.1 (GitHub sign-in, sign-up gates)

- **Spec:** `docs/tickets/52_M4b.1__github-sign-in-sign-up-gates.md` (+ Part 08 opening, §8.1, §8.2 "Session" and
  "CSRF", §8.5, §8.9 rows `/signin`, `/auth/github/*`, `/signup/accept`, §8.11 "Never stored", §8.14 REQ-C6-01 to -05;
  Part 02 §2.11, §2.16 REQ-B2-28, -44; Part 03 §3.6.1 `banned_identities`; Part 09 §9.7, §9.8; Part 10 §10.5; Part 11
  §11.4.5, §11.5.2)
- **Base:** `build/m4a.6-mcp-rendering-ask-news-resources` @ 5e13c14 (the chain tip). PR #56 was merged to `main` at
  2026-12-22T14:38:06Z (d7fa930), which contains c0a13f3; the two docs commits after it (the HUMAN-H13 pause and the
  operator's answer) land with this PR, which targets `main`.
- **Branch:** `build/m4b.1-github-sign-in-sign-up-gates`, created 2026-12-22T14:57:59Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T14:57:59Z

## Boundary read before the start

- `ci: pass #56@c668b0a (test 51081592598; eval-replay 51081592724; images 51081592628; extraction-gate 51081592604)`
  (`ci-boundary.sh --ticket M4a.6 --stack --no-wait`).
- External state: expected, `chain-merged(… M4a.1 … M4a.6)` under the pre-authorized `ext:merge-in-order` (GATE
  DECISIONS 2026-12-14T21:38:06Z, confirmed 2026-12-22T05:39:38Z); `origin/main` @ d7fa930.
- `check-build-memory.sh .`: 1 violation, the drive-build loop's own `LEDGER.md.drive-lock` (known; not a record
  fault), and warnings only (reqindex notes of earlier tickets).
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.
- HUMAN-H13 is open on the operator's decision (GATE DECISIONS 2026-12-22T14:56:03Z, "Continue to M4b, H13 later");
  nothing in this ticket needs its values.

## Gate status

The contract's one item, the landing barrier (§11.1 "Landing on `main`"): the chain through M4a.6 is on `main` before
this ticket starts. Read live at 2026-12-22T14:57Z: PR #56 (M4a.6) merged 2026-12-22T14:38:06Z as d7fa930, and
`git merge-base --is-ancestor c0a13f3 origin/main` is true. **Met.** No operator answer was needed: the item is a fact
read from the repository, as at M4a.1.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row names M4b.1, GitHub or the console. The
contract's late clause (REQ-B2-27, REQ-D1-09: the GitHub client's row in the client inventory test, opened by M3.3)
has no D-row: M3.3's run ledger records AC10's GitHub row as a leg "that only a later ticket can show (named in the
PR; the contract says they open no deferral row)", so it is discharged here and named in the PR, as M4a.3 did for the
webhook row.

## Requirements

Stamped: REQ-B2-28, REQ-B2-44, REQ-C6-01, REQ-C6-02, REQ-C6-03, REQ-C6-04, REQ-C6-05. Discharged (named, not stamped):
REQ-B2-27, REQ-D1-09 (the GitHub row of the client inventory).

1. D1 the GitHub client under `es/vendors/`, pinned to `github.com` and `api.github.com` through M1.5's pattern: the
   token exchange, one `GET /user`, the revocation, with §8.1's headers and timeouts; the client id and secret from
   `es-github-oauth`, `cookie_key` and `identity_key` through M1.2a's reader.
2. D2 FakeGitHub: authorize, token, `GET /user`, revoke, every call recorded.
3. D3 `GET /auth/github/start` and `GET /auth/github/callback`: state cookie, PKCE `S256` from `cookie_key`, no scope,
   `allow_signup=false`; the decision table (a renamed login keeps its account); one generic failure page; logging
   without code, state or token.
4. D4 sign-up gates 1 to 7 in order: the pending-identity cookie; `POST /signup/accept`'s re-check, charge and insert
   order and the lost-race rule; the account row's fields (no GitHub date; `tos_version`, `tos_accepted_at`,
   `eligibility_affirmed_at`); gates 6 and 7 on M1.2b's GCRA with `[service]` values through M0.2's loader; a global
   refusal emits the alert event.
5. D5 `banned_identities` helpers: the identity hash, the live check, the upsert (cooldown to the next 00:00 UTC,
   `abuse` replaces it, never the reverse); expired rows in `purge_limits`.
6. D6 the console base: the Jinja2 environment, base layout, one CSS file, the HTML error page; `/signin` and refusal
   pages that say when to try again; the session mint (token, cookie attributes, hash row, the old cookie's session
   deleted); the CSRF check of §8.2 on `/signup/accept` with the sign-up nonce.

## Acceptance criteria

- AC1 REQ-C6-01 with the fake: the authorize URL has no `scope`, carries `allow_signup=false` and `S256`; a foreign
  `state`, a missing cookie and a replayed callback each fail with the one generic page. *(fixture-verified)*
- AC2 REQ-C6-02: the fake records the revocation; a canary token is absent from every table, the application's log
  stream and the response headers; code and state reach no table, log, session or cookie but the binding one.
  *(fixture-verified)*
- AC3 REQ-C6-03: a renamed login keeps its `account_id`; an `Organization` and a `Bot` are refused.
  *(fixture-verified)*
- AC4 REQ-C6-04: a 29-day-old GitHub account is refused with its eligible date; a 4th sign-up from one IP within 8 h of
  three is refused; an abandoned acceptance page leaves no row and no charge; the schema has no GitHub-date column.
  *(fixture-verified)*
- AC5 REQ-C6-05: the same day a re-sign-up is refused with the reopening time; the next day it is allowed, with fresh
  quotas; the cooldown row is written through the upsert helper. *(fixture-verified)*
- AC6 REQ-B2-28: an OAuth fixture after which no table, log or session holds the token; a schema test on `accounts`.
  *(fixture-verified)*
- AC7 REQ-B2-44: no account row, and so no key, exists until both boxes are ticked. *(fixture-verified)*
- AC8 canary: a case for each new console route; `signup_open` set in tests only through the audited write path.
  *(fixture-verified)*
- AC9 late clause REQ-B2-27, REQ-D1-09: the inventory lists the GitHub client with `github.com` and `api.github.com`,
  and `BODY` and `QUERY` canaries never reach it. *(engineered)*
- AC10 the universal phase-gate AC. *(agentic)*

## Plan

1. `es/vendors/github.py`: the client over M1.5's pattern (`VendorSpec`, the pin to both hosts, the real-client rule),
   the credentials file, `GitHubError(step, kind)`.
2. `es/shell/oauth.py`, `csrf.py`, `sessions.py`, `accounts.py`: the state and PKCE derivations, §8.2's CSRF check, the
   session mint, the decision table, the gates, the pending cookie, the charge, the insert and the ban upsert.
   `es/shell/limits.py`: the two GCRA classes; `es/shell/purge.py`: expired bans.
3. `es/console/`: the Jinja2 pages, the stylesheet, the four handlers and their routes, mounted on every app
   (`es/api/app.py`), with `Console` built in `production_app` and the two keys in `API_SECRETS`.
4. Policy keys `signup_open` and `signup_min_github_age_days` (`es/ops/policy.py`, `config/policy_defaults.toml`);
   `Brand.oauth_callback_url`; the local compose mounts.
5. Tests: FakeGitHub (`tests/fakes/github.py`), the console helpers (`tests/support/console.py`), the DB flow tests,
   the unit tests, the canary case and its coverage rows, the client inventory row, the egress and limit-class lists.
6. ADR-067, D-M4b.1-1, the PR.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 REQ-C6-01 | `tests/db/test_signin.py::test_start_sets_the_state_cookie_and_redirects_to_github_without_a_scope`, `…::test_a_foreign_state_a_missing_cookie_and_a_replayed_callback_each_get_the_one_generic_page`, `…::test_a_github_failure_at_steps_2_and_3_renders_the_generic_page_and_still_revokes`; `tests/unit/test_signin_parts.py::test_the_verifier_is_derived_from_the_state_with_cookie_key_and_the_challenge_is_s256` (RFC 7636's example), `…::test_the_state_must_equal_the_cookie` |
| AC2 REQ-C6-02 | `tests/db/test_signin.py::test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store`; `tests/unit/test_signin_parts.py::test_the_client_makes_the_three_calls_with_their_headers`, `…::test_a_failed_call_is_a_github_error_naming_only_its_step_and_class`, `…::test_the_client_is_pinned_to_github_and_follows_no_redirect`, `…::test_the_credentials_file_and_the_real_client_rule`; the canary case |
| AC3 REQ-C6-03 | `tests/db/test_signin.py::test_a_renamed_login_keeps_its_account_and_the_login_follows`, `…::test_an_organization_and_a_bot_are_refused`, `…::test_a_suspended_account_still_signs_in`; `tests/unit/test_signin_parts.py::test_the_decision_table_in_its_order` |
| AC4 REQ-C6-04 | `tests/db/test_signin.py::test_a_29_day_old_github_account_is_refused_with_its_eligible_date`, `…::test_the_age_gate_reads_its_policy_value`, `…::test_a_fourth_sign_up_from_one_address_within_8_hours_of_three_is_refused`, `…::test_a_global_refusal_pauses_sign_up_and_raises_the_alert`, `…::test_an_abandoned_acceptance_page_leaves_no_row_and_no_charge`, `…::test_the_account_table_stores_only_what_section_8_11_lists`, `…::test_sign_up_is_refused_while_closed`, `…::test_the_pending_identity_expires_after_15_minutes`, `…::test_a_lost_race_signs_in_to_the_existing_row`; `tests/unit/test_signin_parts.py::test_the_pending_identity_round_trips_and_is_refused_once_altered_or_15_minutes_old`, `…::test_the_eligible_date_and_the_identity_hash`, `…::test_the_terms_version_in_force` |
| AC5 REQ-C6-05 | `tests/db/test_signin.py::test_a_self_deleted_identity_is_refused_until_00_utc_then_allowed_with_fresh_quotas`, `…::test_an_abuse_ban_refuses_sign_in_and_sign_up`, `…::test_the_ban_upsert_keeps_the_later_expiry_and_abuse_wins_in_either_order` (with the purge) |
| AC6 REQ-B2-28 | `tests/db/test_signin.py::test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store`, `…::test_the_account_table_stores_only_what_section_8_11_lists` |
| AC7 REQ-B2-44 | `tests/db/test_signin.py::test_no_account_and_so_no_key_exists_until_both_boxes_are_ticked` |
| D6 session, CSRF, pages | `tests/db/test_signin.py::test_a_sign_in_mints_a_session_row_and_deletes_the_one_the_old_cookie_named`, `…::test_the_sign_up_form_refuses_a_cross_site_post_and_changes_nothing`, `…::test_the_signin_page_and_the_stylesheet`, `…::test_without_a_console_every_console_route_answers_the_html_error_page`; `tests/unit/test_signin_parts.py::test_the_csrf_token_is_the_first_32_characters_of_the_mac_of_the_binding`, `…::test_the_csrf_header_checks_in_order`, `…::test_the_csrf_field_must_match_its_binding` |
| AC8 canary | `tests/canary/test_canaries.py::test_console_sign_in_carries_no_canary`; `tests/canary/coverage.py` (nine `route:` rows); `make lint-harness` (`policy-writer`) |
| AC9 late clause | `tests/unit/test_client_inventory.py` (the GitHub row, both hosts), `tests/unit/test_egress.py::test_the_product_reaches_common_crawl_voyage_anthropic_and_github_only_today`; the canary case (`fake.saw`) |
| Secrets, I-8 | `tests/unit/test_secrets.py` (the api's missing-file chain for both keys), `tests/unit/test_compose.py` |

## Progress

- 2026-12-22T15:02:34Z — Phase 0 done: orient, boundary reads, landing barrier met, branch created, spec and anchors
  read.
- 2026-12-22T15:20Z — implementation, the DB and unit tests, the canary case and the inventory row; lint clean.
- 2026-12-22T15:26:53Z — ADR-067; the fresh-context review started; D-M4b.1-1 opened (2026-12-22T15:27:09Z).
- 2026-12-22T15:52:35Z — the review's items applied with tests; mutation pass; full verification.

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 GitHub client | MET | `es/vendors/github.py`; unit tests (headers, pin, no redirect, errors, credentials, real-client rule) |
| D2 FakeGitHub | MET | `tests/fakes/github.py` (authorize, token, `/user`, revoke, faults, every call recorded) |
| D3 start and callback | MET | AC1, AC2, AC3 tests; HEAD answers 405 on both (the review's item 5) |
| D4 gates 1 to 7 | MET | AC4, AC7 tests; the submit's re-checks of gates 1 and 3; the global refusal logs `ALERT signup-global-refused` (the channel is M4c.3b's, REQ-C6-32) |
| D5 bans | MET | AC5 tests; the job-level purge (`tests/db/test_limits_db.py`) |
| D6 console base | MET | pages, stylesheet, session mint, CSRF tests |
| Out of scope (M4b.2 to M4b.4, email) | RESPECTED | no session validation, sign-out, page headers, terms writer, legal texts or `signup` command built; `/account` is M4b.2's |
| AC1 to AC8 | MET (fixture-verified) | the test matrix |
| AC9 late clause | MET (engineered) | the inventory row, the egress hosts, the canary's `fake.saw` checks |
| AC10 universal phase-gate | MET | this ledger, ADR-067, DEFERRALS (D-M4b.1-1), BUILD_INDEX and LEDGER at close |
| I-5 no network in tests | MET | FakeGitHub through `GitHubClient.over`; the real client refused outside production (unit test) |
| I-8 secrets | MET | the keys and the OAuth file through M1.2a's reader, never in env; the token, code and state in no table, log or header (AC2, the canary) |
| I-12, K13 | MET | fixture identities invented (`fixture-person`, ids 5,000,001+); no personal data |
| I-14 no email | MET | no email requested, read or stored; the page says so |
| I-16 host pin | MET | `GITHUB.pin`, the client inventory and the egress test |
| Production api mounts | DEFERRED | D-M4b.1-1 (H, M4c.3a): `compose.prod.yaml` is M4c.3a's |
| Size budget (≤ 1,500) | EXCEEDED, not split | 2,782 changed lines without `uv.lock` and `docs/` (1,451 product, 1,320 tests, 11 other); one context sufficed |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` |
| CI (BM-CI-01) | MET at close | the `ci:` line read by `ci-boundary.sh` |
| Status layers (BM-STATUS-01) | MET | AC layers stated; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | MET | the landing barrier read live; no answer needed |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; 12 mutants killed |
| Harness (BM-HARNESS-01) | MET | claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended |
| Reporting (BM-DIGEST-01) | N/A | not a block, a gate or the last row under a banner |

## Evidence log

- Local, on this run's test server (PostgreSQL 18.7, port 55451), on the final tree:
  - `ruff format --check` and `ruff check` clean; `mypy` clean over 603 files; `make lint-harness` clean (with
    `public` and `policy-writer`); `make lock-check`, `make migrations`, `make worksheet-check` clean.
  - `make pytest`: 4,783 passed, 1 skipped (544.05 s), then the serial leg 22 passed.
  - `make contract`: 450 passed, `shapes: ok (0 problem(s))`.
  - `make canary`: 13 passed (coverage included).
- An earlier full run had two failures, both lists of the product's set that this ticket grows: the GCRA classes
  (`tests/db/test_limits_db.py`) and the egress hosts (`tests/unit/test_egress.py`). Both were updated. One serial-leg
  run failed `tests/pipeline/test_poller.py::test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler`
  once; it passed alone and in the final run (timing on a loaded host; the file is not touched here).
- Mutation pass (a scratch copy; each mutant killed by the named tests):
  - `allow_signup` dropped: 2 failed; the old session not deleted: 1; `abuse` losing to a cooldown in the upsert: 1;
  - a charge before the boxes: 1; no revocation: 1; the state not compared: 1; no age gate: 1; CSRF skipped: 4;
  - after the review: gate 1 not re-checked at submit: 1; gate 3 not re-checked: 2; the job's ban purge removed: 1;
    no revocation on a step-5 failure: 1.
- Fresh-context review (an independent subagent given the code, not this ledger's conclusions): no blockers; 4
  should-fix and 6 nits. Dispositions:
  1. A step-5 exception skipped the revocation and the cookie clearing, and answered a plain-text 500. Fixed: the
     503 HTML page, revocation and clearing kept (also on `/signup/accept`); a test.
  2. `httpx.DecodingError` escaped `GitHubError`. Fixed: any `httpx.RequestError`; a FakeGitHub `decode` fault and a
     test.
  3. The submit's gate 1 and gate 3 re-checks were untested. Fixed: a parametrized test (closed, abuse, cooldown) and
     an abuse ban on a new identity at the callback.
  4. The job-level ban purge was untested. Fixed: the worker test seeds an expired and a live ban.
  5. HEAD ran the GitHub routes' side effects. Fixed: GET only (405 on HEAD), a test; ADR-067 decision 12.
  6. Return times were truncated and assumed UTC. Fixed: converted to UTC and rounded up; ADR-067 decision 14.
  7. The "fresh quotas" check was circular. Fixed: removed; the new `account_id` is the check.
  8. An always-true assertion. Removed.
  9. The sign-in page understated what is read. Fixed: it names the id, login, type and creation date read, and the
     two kept.
  10. A cancel at GitHub was logged as a state failure. Fixed: logged as `no code`; a test.

## Evidence report

AC1 to AC8 are met (fixture-verified), AC9 is met (engineered) and AC10 is met (agentic).
- Deferrals: opened D-M4b.1-1 (H, M4c.3a: the production api mounts); none closed. The late clause REQ-B2-27,
  REQ-D1-09 (the GitHub row) is discharged and named in the PR; M3.3 opened no D-row for it.
- Decisions: ADR-067 (14 decisions).
- The size budget was exceeded (2,782 lines against 1,500) and the ticket was not split.
- CI at a330269: all four jobs pass. `test` took 11 min 19 s and `images` 14 min 6 s.
- **Closed:** 2026-12-22T16:14:53Z
- **ci:** pass #57@a330269 (eval-replay 51102574910; test 51102574596; extraction-gate 51102575247; images 51102574462)
