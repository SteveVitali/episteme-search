# M4b.1: GitHub sign-in, the sign-up gates, the console base

Implements `docs/tickets/52_M4b.1__github-sign-in-sign-up-gates.md`. Spec: Part 08 opening, §8.1, §8.2 ("Session",
"CSRF"), §8.5, §8.9, §8.11, §8.14; Part 02 §2.11, §2.16; Part 03 §3.6.1; Part 09 §9.7, §9.8; Part 10 §10.5; Part 11
§11.4.5, §11.5.2. Decision record: ADR-067. Base: `main` @ d7fa930 (PR #56 merged); the branch forks from the chain
tip 5e13c14, whose two docs commits after the merge (the HUMAN-H13 pause and the operator's answer) land with this PR.

**Requirement ids:** REQ-B2-28, REQ-B2-44, REQ-C6-01, REQ-C6-02, REQ-C6-03, REQ-C6-04, REQ-C6-05.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B2-27, REQ-D1-09**, the GitHub row of M3.3's client inventory: `tests/unit/test_client_inventory.py` lists
  `es/vendors/github.py` with `github.com` and `api.github.com`, and the canary case shows FakeGitHub never receives a
  `BODY`, `QUERY` or any other document-class canary. M3.3 opened no D-row for it, so there is none to flip.

## Summary

- **Sign-in** (§8.1): `GET /auth/github/start` puts a fresh `state` in `__Host-es_oauth` (Lax, 10 minutes) and sends
  the person to GitHub with no `scope`, `allow_signup=false` and an `S256` challenge. The PKCE verifier is derived
  from the state with `cookie_key`, so nothing else is stored.
- **The callback** checks the state against the cookie in constant time, exchanges the code, makes one `GET /user`,
  and revokes the token after the response is sent. A failure in any of those steps renders one generic page (400)
  and logs the step and the failure's class only. No code, state or token reaches a table, a log line, a session or a
  cookie but the binding one.
- **The decision table** in §8.1's order: an `Organization` or a `Bot` is refused; a live `abuse` ban is refused; a
  known GitHub id signs in, the login following a rename; a live cooldown is refused with its reopening time; anyone
  else goes to the sign-up gates.
- **Sign-up gates 1 to 7**: `signup_open`; the type; no live ban; the GitHub account's age (the page names the
  eligible date, the GitHub date is never stored); the two boxes; then `signup_ip` (3 per 8 h) and `signup_global`
  charged at submit, in that order. Only then is the account row written, with `tos_version`, `tos_accepted_at` and
  `eligibility_affirmed_at`. A lost race signs in to the existing row. A global refusal logs
  `ALERT signup-global-refused` (its channel is M4c.3b's).
- **The pending identity** between the callback and the form is `__Host-es_signup`, HMAC-signed with `cookie_key`, 15
  minutes. Its nonce is the form's CSRF binding.
- **Bans**: the identity hash with `identity_key`, the live check, and one upsert. A cooldown ends at the next 00:00
  UTC; `abuse` replaces a cooldown, never the reverse; the later expiry wins. Expired rows go in `purge_limits`.
- **The console base**: Jinja2 pages (autoescape, strict), one stylesheet, no script, the HTML error and refusal pages
  (each says when to try again); the session mint (32 random bytes, `__Host-es_session`, the SHA-256 row, the old
  cookie's session deleted); §8.2's CSRF check on `/signup/accept`.

## What changed

- `es/vendors/github.py`: the GitHub client (pinned to both hosts, 10 s per call, no redirects), the credentials file.
- `es/shell/oauth.py`, `csrf.py`, `sessions.py`, `accounts.py`: the derivations, the CSRF check, the session mint, the
  decision table, the gates, the pending cookie, the charge, the insert, the bans.
- `es/shell/limits.py`: `signup_ip` (class 3) and `signup_global` (class 4) from `config/quotas.toml`'s `[service]`.
  `es/shell/purge.py`: expired bans deleted hourly.
- `es/console/`: `pages.py`, `signin.py`, `routes.py`, `templates/`, `static/console.css`.
- `es/api/app.py`: the console routes mounted on every app (outside the registry and OpenAPI); a 405 on a console path
  renders HTML; `Console` built in `production_app`; `cookie_key` and `identity_key` required at start.
- `es/ops/policy.py`, `config/policy_defaults.toml`: `signup_open` (false) and `signup_min_github_age_days` (30).
- `es/config/brand.py`: `oauth_callback_url`, derived from the public base URL.
- `compose.yaml`, `Makefile`: the two keys mounted in the local api.
- `pyproject.toml`, `uv.lock`: `jinja2==3.1.6` (already locked through flask).
- Tests: `tests/fakes/github.py` (FakeGitHub), `tests/support/console.py`, `tests/db/test_signin.py` (36),
  `tests/unit/test_signin_parts.py` (26), the canary case and its nine coverage rows, the client inventory's GitHub
  row, and the egress, limit-class, secrets and compose lists.

## Design decisions (ADR-067)

- `es-github-oauth` is one JSON file with `client_id` and `client_secret`, read when the client is first built; the
  two keys are read at start.
- Console routes sit beside the registry, on every app; without a `Console` they answer a 503 page.
- Status codes: the generic callback page is 400; a refusal 403; a rate refusal 429 with `Retry-After`.
- Revocation is a background task of the response.
- Sign-up stays closed while no terms version is in force (M4b.3 writes it); tests seed it and set `signup_open`
  through the audited write path only.
- The age gate and the pending cookie use the application clock; bans, sessions and the GCRA the database clock.
- An expired ban row not yet purged is replaced whole by a new ban.
- GitHub's two routes are GET only (HEAD answers 405 and runs nothing); a failure of ours behind a console page is the
  503 HTML page, with the token still revoked; return times are printed rounded up to the minute.

## Deviations and findings

- **Size**: 2,782 changed lines without `uv.lock` and `docs/` (1,451 product, 1,320 tests, 11 other) against the
  contract's 1,500. One context sufficed; the ticket was not split.
- **D-M4b.1-1 (H, M4c.3a)**: the production api mounts `cookie_key`, `identity_key` and `es-github-oauth`. From here
  the api refuses to start without the two keys outside test mode; `compose.prod.yaml` is M4c.3a's.
- `/account`, where a session lands, is M4b.2's page; until then it is not routed.

## Verification

- Local runs on this run's test server (PostgreSQL 18.7):
  - ruff, format and mypy clean (603 files); `make lint-harness` clean, with `public` and `policy-writer`;
  - `make pytest`: 4,783 passed, 1 skipped, and the serial leg 22 passed;
  - `make contract`: 450 passed, `shapes: ok`;
  - `make canary`: 13 passed, coverage included.
- Mutation pass: twelve mutants, all caught (`allow_signup` dropped, the old session kept, `abuse` losing in the
  upsert, a charge before the boxes, no revocation, the state not compared, no age gate, CSRF skipped, gate 1 or 3
  not re-checked at submit, the ban purge removed, no revocation after a step-5 failure).
- An independent fresh-context review found no blockers. It raised 4 should-fix items and 6 nits, all fixed with
  tests: revocation and the HTML page after a step-5 failure; every `httpx.RequestError` mapped; the submit's
  re-checks and the job's ban purge tested; HEAD off the GitHub routes; return times rounded up in UTC; the sign-in
  page's wording; a cancel logged as `no code`; two hollow assertions removed.
- No external service was called. No production mutation.
- CI at a330269: all four jobs pass (`pass #57@a330269 (eval-replay 51102574910; test 51102574596; extraction-gate 51102575247; images 51102574462)`). `test` took 11 min 19 s.

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C6-01 | fixture-verified | `tests/db/test_signin.py::test_start_sets_the_state_cookie_and_redirects_to_github_without_a_scope`, `…::test_a_foreign_state_a_missing_cookie_and_a_replayed_callback_each_get_the_one_generic_page`, `…::test_a_github_failure_at_steps_2_and_3_renders_the_generic_page_and_still_revokes`; PKCE against RFC 7636's example (unit) |
| REQ-C6-02 | fixture-verified | `…::test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store` (tables, the product log, headers, cookies, sessions); `tests/canary/test_canaries.py::test_console_sign_in_carries_no_canary` (the `TOKEN` canary); the client's headers, pin and errors (unit). The journald scan is GATE-G3 row 14's |
| REQ-C6-03 | fixture-verified | `…::test_a_renamed_login_keeps_its_account_and_the_login_follows`, `…::test_an_organization_and_a_bot_are_refused` |
| REQ-C6-04 | fixture-verified | `…::test_a_29_day_old_github_account_is_refused_with_its_eligible_date`, `…::test_a_fourth_sign_up_from_one_address_within_8_hours_of_three_is_refused`, `…::test_an_abandoned_acceptance_page_leaves_no_row_and_no_charge`, `…::test_the_account_table_stores_only_what_section_8_11_lists`, `…::test_a_global_refusal_pauses_sign_up_and_raises_the_alert` |
| REQ-C6-05 | fixture-verified | `…::test_a_self_deleted_identity_is_refused_until_00_utc_then_allowed_with_fresh_quotas` (the cooldown written through `upsert_ban`), `…::test_the_ban_upsert_keeps_the_later_expiry_and_abuse_wins_in_either_order` |
| REQ-B2-28 | fixture-verified | `…::test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store`, `…::test_the_account_table_stores_only_what_section_8_11_lists` |
| REQ-B2-44 | fixture-verified | `…::test_no_account_and_so_no_key_exists_until_both_boxes_are_ticked` |
| Canary (§11.5.2) | fixture-verified | `test_console_sign_in_carries_no_canary`, nine `route:` rows in `tests/canary/coverage.py`; `signup_open` set only through `set_policy` (`policy-writer` lint clean) |
| REQ-B2-27, REQ-D1-09 (GitHub row) | engineered | `tests/unit/test_client_inventory.py`, `tests/unit/test_egress.py`, the canary case's `fake.saw` checks |
| Phase gate | agentic | run ledger, ADR-067, DEFERRALS (D-M4b.1-1), BUILD_INDEX, LEDGER |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
