# M4b.4: the legal pages, legal intake, leaked keys and the operator commands

Implements `docs/tickets/55_M4b.4__legal-pages-notices-operator-commands.md`. Spec: Part 02 §2.3, §2.8 to §2.16;
Part 03 §3.2.3, §3.6.1, §3.11.1; Part 07 §7.4; Part 08 §8.4, §8.5, §8.8, §8.10 to §8.12, §8.14; Part 09 §9.13 RB-12;
Part 11 §11.1, §11.4.5, §11.8 H13, H14, H17. Decision record: ADR-070. Base: `main` @ 4474703 (PR #59 merged). M4b's
last row: it writes the M4b exit report.

**Requirement ids:** REQ-B2-21, REQ-B2-22, REQ-B2-24, REQ-B2-25, REQ-B2-36, REQ-B2-39, REQ-B2-40, REQ-C6-13,
REQ-C6-14, REQ-C6-27, REQ-C6-28, REQ-C6-31.

**Clauses discharged here (named, not stamped):** REQ-B2-33's terms leg (the accuracy notice in the terms) and
REQ-C4-32's terms leg (the AI label model in the terms; opened by M3.5, no `D-M3.5-<n>` row exists to flip).

## Summary

- **Legal texts and pages**: drafts of the Terms, the Acceptable Use policy and the Privacy notice
  (`legal/<doc>/2026-12-22.md`) served at `/legal`, `/legal/<doc>` and `/legal/<doc>/<version>`. The privacy page's
  store table comes from `config/store_table.toml` and its window from configuration. Console footer and sign-in link
  them. The texts are drafts: HUMAN-H14 approves and publishes them.
- **The eight placeholders** (§8.10) are a secret file, `es-legal`, so H13's values never enter the repository. The
  api's production start refuses without it; tests and the local stack use invented `example.invalid` values.
- **The launch check** (`python -m es.console.legal launch-check`, REQ-C6-27) fails while the values are absent, a
  page holds `{{`, or a document has no version in force. It fails now, naming H13 and H14, as M4b's exit intends.
- **Legal intake** (§2.9, RB-12): `es-admin legal list|show|add|state|replied`; per-kind checklists, the DMCA
  elements and the due reply (2 business days, the template byte for byte from the spec), the state table, DMARC for
  publisher requests, requester text escaped. Closed requests are deleted after three years.
- **Citations**: a suppression, a lift or `outlet flag --request` cites an accepted request by id; scope, basis and
  effect are checked against the request.
- **Operator commands** (§8.12): `account show|suspend|unsuspend|terminate`, `key revoke`, `signup pause|resume`,
  `suppression apply|lift`, `ai-output purge`, `llm clear-vendor-block`. One harness runs every command through `main`
  as `es_api`; a completeness test fails on a command the table lacks.
- **Audit events** follow §2.9's table: `outlet.rights`, `registry.load` per version, `ai_output.purge`,
  `legal.decide`, `llm.clear_vendor_block`.
- **Leaked keys**: `/keys/report-leak` (one fixed answer for any input; a live key is revoked) and
  `/internal/github/secret-scanning` (signed with ECDSA P-256, keys from GitHub cached 24 h with a throttled refetch;
  `secret_scanning_enabled`, default off). FakeGitHub signs deliveries.
- **Transparency** (`/legal/transparency`): suppressions per basis per quarter, small counts as "fewer than 10".

## What changed

- New: `es/shell/legal.py`, `es/shell/secret_scanning.py`, `es/ops/accounts.py`, `es/ops/content.py`,
  `es/console/legal.py`, `es/console/leaks.py`; templates `legal.html`, `transparency.html`, `report_leak.html`;
  `legal/`; `ops/runbook/RB-12.md`.
- Changed: `es/ops/admin.py` (the parsers and handlers; `terms publish` refuses a version without its file),
  `es/db/suppressions.py`, `es/registry/flags.py`, `es/registry/loader.py`, `es/worker/retention.py`,
  `es/ops/policy.py` and `config/policy_defaults.toml`, `es/api/app.py` and `__main__.py`, `es/config/secrets.py`,
  `es/console/{routes,signin,site}.py` and templates, `es/vendors/github.py`, `docs/site/index.md`, `Makefile`,
  `compose.yaml`, `Dockerfile`, `.dockerignore`, `pyproject.toml` and `uv.lock` (`cryptography` pinned).
- Tests: 11 new files (unit and DB); updated invariants in `test_suppressions.py`, `test_outlet_flag.py`,
  `test_registry_load.py`, `test_secrets.py`, `test_compose.py`, `test_console_public.py`, `test_console_account.py`,
  `test_app_image.py` and the canary coverage.

## Design decisions (ADR-070)

1. The placeholder values are the `es-legal` secret file.
2. A version's name is its file's date; H14 renames and publishes the approved texts.
3. The launch check fails while H13 or H14 is open.
4. RB-12 holds the spec's reply template byte for byte, checked by a test.
5. Intake takes the kind's checklist as flags; the due reply is computed.
6. Citations name an accepted request; scope, basis and effect are checked. Closing a request needs no stored
   suppression id (an outlet flag stores none): a deviation from §2.9, recorded.
7. Audit names follow §2.9's table.
8. Secret scanning: flag first, cached keys, throttled refetch, stale keys kept on a failed refresh.
9. `/keys/report-leak` answers one fixed page; at most three revocations per post.
10. One per-command harness with a completeness test.
11. Transparency is built (the MAY).

## Deviations and findings

- Size: about 2,405 non-test lines (378 of them legal texts and RB-12), over the 2,000 budget; one context
  sufficed, not split.
- Closing a request without a suppression id (ADR-070 decision 6).
- The app image was not built locally (disk); CI's `images` job builds it.
- Deferrals opened: D-M4b.4-1 (P, H13 values), D-M4b.4-2 (P, H14 approval and publish), D-M4b.4-3 (H, M4c.3a, the
  production `es-legal` mount), D-M4b.4-4 (H, M4c.5a, the safety records), D-M4b.4-5 (H, M4c.3b, the alerts). None
  closed.

## Verification

Local, on a test server started for this run, on the final tree:

- `make lint` clean (ruff, mypy, the lint harness).
- `make docs`: 12 pages and the feed.
- `make pytest`: 5,238 passed, 1 skipped; the serial leg 22 passed.
- `make contract`: 455 passed, shapes ok. `make canary`: 16 passed (91 surfaces, 56 routes).
- Mutation checks on the secret-scanning and report-leak tests killed every mutant. A fresh-context review: 12 items;
  11 fixed with tests, one recorded in ADR-070.

| AC | Layer (required → achieved) | Status | Evidence |
|---|---|---|---|
| REQ-B2-21 DMCA elements and reply | fixture-verified → fixture-verified | met | `test_legal_rules.py`, `test_legal_intake.py`, `test_runbook_rb12.py`, `test_takedown_safety.py` |
| REQ-B2-22 publisher requests | fixture-verified → fixture-verified | met | `test_legal_intake.py` (each scope, DMARC, out-of-domain) |
| REQ-B2-24 page contents | engineered → engineered | met | `test_legal_texts.py` |
| REQ-B2-25 privacy notice | engineered → engineered | met | `test_legal_texts.py` (the store table, the window) |
| REQ-B2-36 AI output | fixture-verified → fixture-verified | met | `test_ai_output.py` |
| REQ-B2-39 audit events | fixture-verified → fixture-verified | met | `test_audit_events.py` |
| REQ-B2-40 transparency | engineered → engineered | met | `test_legal_texts.py` |
| REQ-C6-13 secret scanning | fixture-verified → fixture-verified | met | `test_secret_scanning.py` |
| REQ-C6-14 report a leak | fixture-verified → fixture-verified | met | `test_report_leak.py` |
| REQ-C6-27 launch check | fixture-verified → fixture-verified | met (fails while H13/H14 open, as intended) | `test_legal_intake.py`, `test_legal_texts.py`, `test_secrets.py` |
| REQ-C6-28 intake | fixture-verified → fixture-verified | met | `test_legal_intake.py` |
| REQ-C6-31 operator commands | fixture-verified → fixture-verified | met | `test_es_admin_commands.py` |
| REQ-B2-33 terms | engineered → engineered | met | `test_legal_texts.py` |
| REQ-C4-32 terms | engineered → engineered | met | `test_legal_texts.py` |
| M4b exit | fixture-verified → fixture-verified | met; PENDING the operator | `docs/build/readouts/M4b-EXIT.md` |

Run ledger: `docs/build/runs/M4b.4.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
