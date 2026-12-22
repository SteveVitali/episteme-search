# M4b.3: the docs, the coverage page, the changelog, terms changes and the API notices

Implements `docs/tickets/54_M4b.3__docs-coverage-changelog-notices.md`. Spec: Part 08 §8.8, §8.9, §8.12 (`banner
set|clear`, `terms publish`), §8.14; Part 01 §1.6.3, §1.7, §1.10.5, §1.12.5; Part 02 §2.13, §2.14; Part 04 §4.1;
Part 07 §7.5, §7.9; Part 10 §10.5; Part 11 §11.1, §11.6. Decision record: ADR-069. Base: `main` @ deddbe9 (PR #58
merged); the branch forks from the chain tip 795ce05, whose closeout commit lands with this PR.

**Requirement ids:** REQ-A1-09, REQ-B2-43, REQ-C6-25, REQ-C6-26, REQ-C6-29, REQ-C6-30.

**Clauses discharged here (named, not stamped):** REQ-B2-33's docs leg (the accuracy notice in the docs; §11.1's
M4b.3 entry) and REQ-C4-32's docs leg (the AI label, `model` and `provenance` fields described in the docs built from
OpenAPI; opened by M3.5 — no `D-M3.5-<n>` row exists, so there is no row to flip).

## Summary

- **The docs build** (`make docs`, part of `test` and of the image): `docs/site/*.md` and `CHANGELOG.md` rendered at
  build time into one `build/site/site.json`, served by the api inside the console's base page. The endpoint
  reference is generated from the application's own OpenAPI document. Quotas and problem types come from
  configuration and the registry, never typed. The build fails on a broken internal link or anchor, on an operation or
  schema missing from the rendered reference, on an unknown template value, on a non-`http(s)`/path link and on a
  malformed changelog. No script, no CDN; the Markdown subset renderer is in-house and escapes everything.
- **The docs content**: `/`, `/docs`, quickstart, keys and authentication, quotas, MCP setup, webhooks (the receiver
  duties and guidance), errors (the problem table), AI output (the accuracy notice and the label fields), coverage
  (the lag figures, the exclusions, the CC-NEWS credit and the CCBot `robots.txt` block), and the reference.
- **`/coverage`** (§8.9 items 1 to 5): EP-07's own statement and the registry's counts, the window from
  `search_window()`, cached 10 minutes (`max-age=600`); a failed read keeps the last page.
- **`/changelog` and `/changelog.atom`** from `CHANGELOG.md` (RFC 4287 feed).
- **Terms changes** (§8.8): `es-admin terms publish <doc> <version> --effective <date> [--editorial]` (30 days;
  editorial changes `current` only; an Acceptable Use change needs the Terms version of its date); the acceptance page
  `/account/terms` as the first page of a session for an account that has not accepted, with export, deletion and
  sign-out reachable and "Later" only during the notice; accepting writes `tos_version` and `tos_accepted_at`; the
  pending-terms banner.
- **The four API notices** at admission step 7: `credential-rotating`, `credential-expiring`, `terms-update`,
  `service-notice` (from `es-admin banner set|clear`), each at most once on a success, none on a refusal, passed
  through by MCP.
- **The status line** on every console page: ingest completeness and whether Ask and summaries are available.

## What changed

- `es/shell/terms.py`, `es/shell/notices.py`; `es/ops/policy.py` (the banner and version kinds), `es/ops/admin.py`
  (`banner set|clear`, `terms publish`); `es/api/app.py` (the notices hook, the site, the status line).
- `es/console/markdown.py`, `site.py`, `coverage.py`, `status.py`; `account.py` (`/account/terms`, the gate),
  `signin.py` (the landing page), `banners.py` (`terms-pending`), `routes.py`, `pages.py`; templates and CSS.
- `es/shell/sessions.py` (`tos_version` on the session's account); `es/api/routes/sources.py` (`LIST_SQL` exported).
- `docs/site/`, `CHANGELOG.md`; `Makefile` (`docs` in `test`), `.github/workflows/ci.yml` (the "Docs build" step),
  `Dockerfile` (the `site` stage), `.dockerignore`.
- Tests: `tests/unit/test_terms.py`, `tests/unit/test_docs_site.py`, `tests/db/test_console_public.py`,
  `tests/contract/test_account_notices.py`, a canary case and 15 coverage rows; updated invariants in
  `test_compose.py` (per stage), `test_api_registry.py` and `test_api_endpoints.py` (`/docs` and `/` are product
  routes now), `test_console_account.py` (the crawl), `test_workflows.py`.

## Design decisions (ADR-069)

1. One built file, `site.json`, enters the image; `docs/` never does.
2. The reference's anchors are read back from the rendered HTML, so a template that drops an operation fails the build.
3. Markdown in-house (no dependency); links only to paths, anchors and `http(s)`.
4. Terms: 30 days counted in UTC calendar dates; a first version needs no notice; editorial changes only `current`,
   never while a version is pending; the Acceptable Use banner follows the Terms version it ships with.
5. A pending privacy version reaches every account's console banner and sends no API notice (the `terms-update`
   condition is acceptance, which privacy does not take). **MET DIFFERENTLY** reading, recorded in ADR-069.
6. `PolicyCache` (60 s, assumed) for `terms_version` and `console_banner`; the banner is one line of at most 280
   characters (assumed).

## Deviations and findings

- Size: 1,497 product lines, 303 of docs Markdown and `CHANGELOG.md`, 975 test lines — over the 1,600 budget; one
  context sufficed, not split.
- Links to `/legal/...` (the notice URL, the coverage page, the acceptance page) answer 404 until M4b.4.
- No `DEFERRALS.md` row opened or closed.

## Verification

Local, on a test server started for this run (PostgreSQL 18.7), on the final tree:

- `make lint` clean (ruff, mypy, the lint harness); `make lock-check`, `make migrations`, `make worksheet-check`.
- `make pytest`: 4,910 passed, 1 skipped; the serial leg 22 passed.
- `make contract`: 455 passed, shapes ok. `make canary`: 15 passed.
- `make docs`: 12 pages and the feed in 0.98 s — the `test` job's added time.
- The app image builds; `Site.load()` in the image reads 12 pages.
- A mutation pass: 11 mutants, all killed. A fresh-context review: every item fixed with a test or recorded in
  ADR-069.

| AC | Layer (required → achieved) | Status | Evidence |
|---|---|---|---|
| REQ-A1-09 lag and exclusions in the docs | engineered → engineered | met | `test_req_a1_09_…` |
| REQ-B2-43 CC-NEWS credit | engineered → engineered | met | `test_req_b2_43_…` |
| REQ-C6-25 `/coverage` | fixture-verified → fixture-verified | met | `test_the_coverage_page_totals_equal_ep_07s_sums_and_name_the_window`, the cache and failure tests |
| REQ-C6-26 build refusals, Atom, `test` | engineered → engineered | met | the broken-link, missing-operation and Atom tests; `test_workflows.py` |
| REQ-C6-29 terms | fixture-verified → fixture-verified | met | 29 days refused; the gate, deferral, banner and acceptance tests |
| REQ-C6-30 notices | fixture-verified → fixture-verified | met | `tests/contract/test_account_notices.py`; the end-to-end `PolicyCache` test |
| REQ-B2-33 docs | engineered → engineered | met | `test_req_b2_33_the_docs_carry_the_accuracy_notice` |
| REQ-C4-32 docs | engineered → engineered | met | `test_req_c4_32_…` |
| Canary | fixture-verified → fixture-verified | met | `test_the_public_pages_and_the_terms_page_carry_no_canary` |

Run ledger: `docs/build/runs/M4b.3.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
