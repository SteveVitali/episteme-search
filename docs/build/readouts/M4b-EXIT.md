# M4b exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row. The `Evidence` section gives one
line per criterion, with its ticket, tests, the `date -u` of the read and the layer reached. The agent-drafted block
holds the verdict per criterion, the open deferrals scoped to the stage and the landing state read. Nothing here claims
a merge: the landing barrier is the operator's act (§11.1). M4b.4 writes this report as M4b's last row (contract
deliverable 11).

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M4b: "Sign-in works against the fake GitHub; sessions and CSRF pass; the console has
no `<script>`; deletion and export work; the docs build from the OpenAPI document. REQ-C6-27's launch check fails while
H13 or H14 is open, as intended."

The M4b.4 contract adds: "`make canary` coverage and the stage's exit results."

## Evidence (per item: source, `date -u` of the read, layer reached)
The reads ran from 2026-12-22T20:03Z to 2026-12-22T20:12Z on the build machine. The tree was
`build/m4b.4-legal-pages-notices-operator-commands`, the final tree of this PR. The test database was started from the
recipe (`make testdb`, port 55453) for this run.

Results:
- `make lint`: clean.
- `make docs`: 12 pages and the feed.
- `make pytest`: 5,238 passed and 1 skipped; the serial leg 22 passed.
- `make contract`: 455 passed, `shapes` ok.
- `make canary`: 16 passed.

CI on this PR is in the run ledger (`docs/build/runs/M4b.4.md`, `ci:` line).

- (1) Sign-in against the fake GitHub (M4b.1; REQ-C6-01, REQ-C6-02). Read 2026-12-22T20:09Z; layer: fixture-verified.
  - Tests: `tests/db/test_signin.py` (30 tests through FakeGitHub's transport behind the host pin). Among them:
    - `::test_start_sets_the_state_cookie_and_redirects_to_github_without_a_scope`;
    - `::test_the_token_serves_one_user_call_is_revoked_and_reaches_no_store`.
  - M4b.4 also signs up end to end through FakeGitHub in `tests/db/test_legal_pages.py`, which records the on-disk
    terms version as `tos_version`.
  - Passed in `make pytest`.
- (2) Sessions and CSRF (M4b.1, M4b.2; REQ-C6-03 to REQ-C6-05). Read 2026-12-22T20:09Z; layer: fixture-verified.
  - Sessions: the session tests in `tests/db/test_console_account.py`, among them
    `::test_purge_sessions_deletes_expired_and_idle_rows_as_the_worker`.
  - CSRF: `tests/unit/test_signin_parts.py::test_the_csrf_header_checks_in_order` and
    `::test_the_csrf_field_must_match_its_binding`.
  - M4b.4's report form: `tests/db/test_report_leak.py::test_a_post_that_fails_the_csrf_checks_is_403_and_revokes_nothing`.
  - Passed in `make pytest`.
- (3) The console has no `<script>` (M4b.2, M4b.3, M4b.4; §8.2). Read 2026-12-22T20:09Z; layer: fixture-verified.
  - `tests/db/test_console_account.py::test_a_crawl_of_every_console_route_finds_no_script_and_every_header`.
  - It crawls every console route, signed out and signed in, including from M4b.4 `/legal`, `/legal/transparency`,
    `/legal/<doc>`, `/legal/<doc>/<version>`, a legal 404 and `/keys/report-leak`: 25 HTML pages.
  - Also `tests/unit/test_docs_site.py::test_no_page_carries_script_or_fetches_from_elsewhere`.
  - Passed in `make pytest`.
- (4) Deletion and export (M4b.2; REQ-B2-29, REQ-C6-24). Read 2026-12-22T20:09Z; layer: fixture-verified.
  - Tests in `tests/db/test_console_account.py`:
    - `::test_deletion_leaves_the_id_only_in_usage_events_and_audit_log`;
    - `::test_deletion_needs_the_login_retyped_and_changes_nothing_otherwise`;
    - `::test_a_deletion_whose_safety_record_fails_changes_nothing`;
    - `::test_the_export_has_every_listed_field`.
  - Also `es-admin account terminate`'s deletion in `tests/db/test_es_admin_commands.py`.
  - Passed in `make pytest`.
- (5) The docs build from the OpenAPI document (M4b.3; REQ-C6-26). Read 2026-12-22T20:04Z; layer: fixture-verified.
  - `make docs` built 12 pages and the Atom feed. `/docs/reference` is generated from the application's own OpenAPI
    document, as `tests/unit/test_docs_site.py` checks.
  - The build's link check now also serves `/legal/terms`, `/legal/acceptable-use` and `/legal/privacy`. The docs
    index links the privacy page.
- (6) REQ-C6-27's launch check fails while H13 or H14 is open. Read 2026-12-22T20:11Z; layer: fixture-verified.
  - `tests/db/test_legal_intake.py::test_the_launch_check_fails_on_a_migrated_database_with_nothing_published` runs
    `python -m es.console.legal launch-check` as `es_api` on a migrated database. It exits 1, prints `FAIL`, and
    names HUMAN-H13 (the eight placeholder values are absent) and HUMAN-H14 (no document has a version in force).
  - `tests/unit/test_legal_texts.py` shows the check passes only with both the values and versions in force.
  - `tests/unit/test_secrets.py::test_the_api_refuses_to_start_without_ip_key_outside_test_mode` shows production
    start-up refuses without `es-legal`.
  - The failure is the intended state, not a defect: the values are H13's and the texts' approval and effective
    dates H14's (D-M4b.4-1, D-M4b.4-2).
- (7) `make canary` coverage (M1.3's coverage file `build/canary/report.json`, written by `make canary`,
  git-ignored). Read 2026-12-22T20:11Z; layer: fixture-verified.
  - Outcome `pass`, `failed: []`, `violations: []`.
  - 91 surfaces, 56 of them console and public routes. Every M4b route has its case:
    - sign-in and sign-up (M4b.1);
    - the signed-in console (M4b.2);
    - the docs, changelog, coverage and acceptance pages (M4b.3);
    - the legal pages, `/keys/report-leak` and `/internal/github/secret-scanning` under every method (M4b.4,
      `tests/canary/test_canaries.py::test_the_legal_pages_and_the_leak_paths_carry_no_canary`).

<!-- agent-drafted:begin sha256=cf72353f68dcda9be41d002170f7d05abb865dc44ae558aa433e359c0bf2d3ce -->
**Reading (agent-drafted, M4b.4, 2026-12-22T20:12Z): §11.1's M4b row holds at the fixture-verified layer. Items (1)
to (5) pass on the final tree. Item (6) holds as intended: the launch check fails, because HUMAN-H13 and HUMAN-H14
are open. This report does not claim H13 or H14, and no agent ticks either. This ticket's landing on `main` is the
operator's act.**

- Open rows scoped to M4b (`docs/tickets/DEFERRALS.md`, read 2026-12-22T20:12Z):
  - D-M4b.4-1 (P, H13's values) and D-M4b.4-2 (P, H14's approval and publish) are the operator's, before GATE-G3.
  - These rows are handoffs to M4c tickets that own the missing half:
    - D-M4b.1-1, D-M4b.4-3 (M4c.3a: the production api's secret mounts);
    - D-M4b.2-1 (M4c.1); D-M4b.2-2 (M4c.3a);
    - D-M4b.2-4, D-M4b.4-4 (M4c.5a: the safety-record function);
    - D-M4b.4-5 (M4c.3b: the alerts).
  - D-M4b.2-3 is REC.2's (kind D).
- The next chain row is HUMAN-H14, the operator's. GATE-G3 reads this report together with the M4a and M4c reports.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->
