# Run ledger — M4c.1 (Infrastructure as code (mock tests) and the evaluation bucket)

- **Spec:** `docs/tickets/58_M4c.1__infrastructure-as-code-eval-bucket.md` (+ Part 09 §9.1, §9.2 budget bullet, §9.4
  GCP firewall and port 80, §9.8, §9.9 Build and Credentials, §9.10, §9.11 Metrics, §9.15 rows; Part 10 §10.5,
  §10.6; Part 11 §11.1, §11.3, §11.4.5, §11.6)
- **Base:** chain tip `build/m4b.4-legal-pages-notices-operator-commands` @ 9097030 (PR #60 merged to `main` at
  2026-12-22T20:50:49Z as 275c6c4; the six docs-only ledger commits after it land with this PR). This PR targets
  `main`.
- **Branch:** `build/m4c.1-infrastructure-as-code-eval-bucket`, created 2026-12-22T22:22:30Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T22:22:30Z

## Boundary read before the start

- `ci: pass #60@22b124a (eval-replay 51163551811; test 51163551647; extraction-gate 51163551563; images 51163551572)`
  (`ci-boundary.sh --ticket M4b.4 --stack --no-wait`, 2026-12-22T22:24:17Z).
- External state: expected, `chain-merged(M4b.4)` under the pre-authorized `ext:merge-in-order`; `origin/main` @
  275c6c4.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- Landing barrier (the M4b chain on `main`): met, PR #60 merged at 2026-12-22T20:50:49Z (gh).
- HUMAN-H8: the operator's words, GATE DECISIONS 2026-12-22T22:13:24Z (kind confirmation, chat): "Both yes:
  Episteme's account, I hold the roles". Copied into the ticket's Gate status block. The marker's two boxes stay the
  operator's to tick, so HUMAN-H8 stays on RETURN PASS for the ticks only. No kind-P row is opened: both items are
  answered, and this ticket makes no claim that a real project is targeted or that the budget exists (that is
  HUMAN-H18's `pulumi up` and M4c.10's).
- `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud` or cloud call was made.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket unblocks: D-M4b.2-1 (REQ-B2-29's
"backups age out within 14 days", unblocked by M4c.1), closed here. No D-M0.9 row exists for REQ-D3-02: its bucket
lifecycle is §11.1's late clause (the manifest's 2026-12-03 amendment moved the found-later table into §11.1), so it
is discharged in the PR with nothing to flip. D-M4b.4-3 (`es-legal` mounted and held by Secret Manager) stays OPEN for
M4c.3a; this ticket creates the empty `es-legal` secret, the mount is M4c.3a's. The contract's "clauses a later seam
verifies" (REQ-D1-18 to M4c.4b, REQ-D2-06 to M4c.2 and M4c.6, REQ-F3-07 to M4c.6, REQ-D1-06 to M4c.10, REQ-D1-01 to
M4c.2 and M4c.3b) are all in §11.1's table, so no kind-H row is opened for them.

## Requirements

Stamped: REQ-D1-01, REQ-D1-02, REQ-D1-05, REQ-D1-06, REQ-D1-17, REQ-D1-18, REQ-D1-21, REQ-D1-25, REQ-D2-06,
REQ-F3-07. Discharged (named): REQ-D3-02 (the evaluation bucket's lifecycle), REQ-B2-29 (backups gone within 14 days).

Deliverables 1 to 11: the program (project, APIs, labels, network, address, VM, disks, identities); the three
firewall rules; the budget and topic; federation; the registry and the digest rule; snapshots, backup and control
buckets, the sweep; the evaluation bucket; the secrets; the Ops Agent file; the post-provision check; the mock suite
and the grep test.

## Acceptance criteria

The contract's 12 rows: resources (AC-1), federation and keys (AC-2), registry and digest rule (AC-3), backup bucket,
snapshots and sweep (AC-4), evaluation bucket (AC-5), agent configuration (AC-6), grep (AC-7), post-provision check
(AC-8), mock suite in `test` (AC-9), REQ-D3-02 (AC-10), REQ-B2-29 (AC-11), the universal phase-gate AC (AC-12).

## Plan

Re-confirmed anchors: `pyproject.toml` `ops` extra (pulumi 3.278.0, pulumi-gcp 10.5.0, functions-framework, in
`uv.lock`); `Dockerfile` and `.dockerignore` (an allow-list without `ops/`); `.github/workflows/ci.yml` `test` runs
`make sync` (dev extra only before this ticket); `compose.prod.yaml`; `ops/` held `ci/`, `runbook/`,
`postgresql.conf`; `es.config.quotas` (the one reader of `gcp_budget = 64`); `es.config.secrets.SECRET_FILES` (six
secrets, `es-legal` among them since ADR-070).

1. `ops/infra/es_infra/`: `settings`, `base`, `network`, `compute`, `storage`, `iam`, `budget`; `__main__.py`,
   `Pulumi.yaml`; stack files ignored by git.
2. `ops/vm/`: `lib/es_host/` (`digest`, `snapshot_sweep`, `gce`, `post_provision`), `bin/`, `systemd/`
   (`es-snapshot-sweep.{service,timer}`), `ops-agent/config.yaml`.
3. `tests/support/infra.py` (the mock harness) and one test module per resource group; unit tests for the digest
   rule, the sweep, the post-provision check, the agent file, the grep test.
4. `make sync` with the `ops` extra; pytest and mypy paths; ruff py313 for `ops/vm/**`.
5. ADR-071; D-M4b.2-1 closed; D-M4c.1-1 opened.

## Test matrix

| AC | Tests |
|---|---|
| AC-1 resources | `test_infra_project_network.py`, `test_infra_vm.py`, `test_infra_firewall.py`, `test_infra_iam.py`, `test_infra_storage.py`, `test_infra_budget.py`, `test_infra_secrets.py` |
| AC-2 federation, keys | `test_infra_federation.py` (conditions parsed and compared with the test's own §9.9 table; one pool per account); `test_infra_iam.py::test_no_service_account_key_exists_anywhere` |
| AC-3 registry, digest rule | `test_infra_registry.py`; `test_digest_rule.py` (tag, tag beside digest, foreign registry, other region, project or repository, nested path, malformed digests) |
| AC-4 backup, snapshots, sweep | `test_infra_storage.py`; `test_snapshot_sweep.py` (fake compute and `FakeClock`; boundary at 11 days; other names untouched; one failure does not stop the others; no release input; the units) |
| AC-5, AC-10 evaluation bucket | `test_infra_storage.py::test_the_evaluation_bucket_deletes_text_at_97_days_and_nothing_else` |
| AC-6 agent | `test_ops_agent.py` |
| AC-7 grep | `test_infra_grep.py` (clean tree; five planted findings; stack files ignored) |
| AC-8 post-provision | `test_post_provision.py` (conforming host; 17 seeded deviations, each its own message) |
| AC-9 suite in `test` | `make sync` (ops extra), `make pytest`; `test_infra_grep.py` (socket guard, no credential variables, image exclusion) |
| AC-11 REQ-B2-29 | `test_infra_storage.py::test_no_backup_or_user_state_copy_outlives_14_days` |

## Progress

- 2026-12-22T22:22:30Z — branch created; orient, deferrals, contract and spec sections read; plan and matrix set.
- 2026-12-22T22:38:24Z — program, host files, harness and 87 tests in place; ruff, mypy, lint harness and public
  lint clean; D-M4b.2-1 closed and D-M4c.1-1 appended; the fresh-context review and the first full `make test`
  started.
- 2026-12-22T22:46:10Z — the first full `make test` exit 0 (pre-review tree); the review's findings applied (below);
  90 tests; nine spot mutations each failed the suite; the second full `make test` started on the final tree.
- 2026-12-22T22:55:42Z — the final tree green (evidence log); commit, push and PR next.

## Review (fresh context, spec + diff only)

| # | Finding | Disposition |
|---|---|---|
| 1 | Blocker: Billing Budgets refuses user credentials without `billing_project` and `user_project_override` | fixed: both on the provider; tested |
| 2 | `keep-tagged` without tag prefixes may be rejected; redundant | fixed: `tag_prefixes=["applied-"]`; the test asserts the only DELETE rule matches untagged versions |
| 3 | `esDeployerSnapshots` could snapshot the boot disk (ACME key, §9.3) | fixed: condition limiting disk permissions to `es-data`; tested |
| 4 | adoption diff on org, folder, name | fixed: `ignore_changes` on `orgId`, `folderId`, `autoCreateNetwork`; the display name matches H20's (`episteme-search`) |
| 5 | region unchecked | fixed: only `us-central1`; tested |
| 6 | `describe()` raises on the deviations it should report | fixed: `findmnt` on the data disk optional, secure boot from the EFI variable |
| 7 | image test would fail once M4c.4b adds `ops/vm/` | fixed: checks `ops/infra` and a wholesale `ops` only |
| 8 | 97 days from fetch vs from creation; `text/` top level only | recorded (ADR-071 decision 10): the AC's bound is from creation; the from-fetch bound stays `es-eval cache purge`'s |
| 9 | boot disk `auto_delete=False` blocks a rebuild | fixed: `auto_delete=True` |
| 10 | `serviceAccountTokenCreator` broader than "mint tokens" | fixed: custom `esVmMintToken` (`getAccessToken` only) |
| 11 | weak or dead test checks | fixed: exact `control/` condition; dead check removed; the agent catalog limit recorded in ADR-071 |
| 12 | six secrets, not five | recorded as a deviation (ADR-071 decision 6) and named in the PR |

## Gap table

| Item (contract) | Required layer | Achieved | Status | Evidence |
|---|---|---|---|---|
| D1 program: project, APIs, labels, VPC, subnet, PGA, Standard IPv4, `es-vm`, disks, identities and grants | engineered | engineered | MET | `ops/infra/es_infra/{base,network,compute,iam}.py`; `test_infra_project_network.py`, `test_infra_vm.py`, `test_infra_iam.py` |
| D2 three firewall rules, incident disabled while empty, udp 443 closed | engineered | engineered | MET | `network.py` (`_rule`, `INCIDENT_PLACEHOLDER`); `test_infra_firewall.py` |
| D3 budget and `es-budget-topic` | engineered | engineered | MET | `budget.py`; `test_infra_budget.py` (amount from `config/quotas.toml`) |
| D4 federation, claims by value, no key | engineered | engineered | MET | `iam.py` (`claims`, `condition`, `_federate`); `test_infra_federation.py`; `test_infra_iam.py` |
| D5 `es` repository, retention; digest rule as a standalone tested function | engineered | engineered | MET | `storage.py`; `ops/vm/lib/es_host/digest.py`; `test_infra_registry.py`, `test_digest_rule.py` |
| D6 `es-data-4h`, backup and control buckets, grants; sweep host script and timer | engineered | engineered | MET | `compute.py`, `storage.py`, `iam.py`; `ops/vm/lib/es_host/{snapshot_sweep,gce}.py`, `ops/vm/bin/es-snapshot-sweep`, `ops/vm/systemd/`; `test_infra_storage.py`, `test_snapshot_sweep.py` |
| D7 evaluation bucket | engineered | engineered | MET | `storage.py` (`EVAL_TEXT_DAYS`); `test_infra_storage.py` |
| D8 secrets created empty | engineered | engineered | MET DIFFERENTLY | six, not five: `es-legal` (ADR-070 decision 1) added; ADR-071 decision 6; `test_infra_secrets.py` (equal to the path table, no version) |
| D9 Ops Agent file, metrics limited | engineered | engineered | MET | `ops/vm/ops-agent/config.yaml`; `test_ops_agent.py` |
| D10 post-provision check | engineered | engineered | MET (live leg late) | `ops/vm/lib/es_host/post_provision.py`, `ops/vm/bin/es-post-provision-check`; `test_post_provision.py`; on the VM: §11.1 late clause, M4c.10 |
| D11 mock suite in `test`, grep test | engineered | engineered | MET | `tests/support/infra.py`; `make sync` installs `ops`; `test_infra_grep.py` |
| AC-1 resources with §9.1, §9.4, §9.9, §9.10 values (REQ-D1-01, -02, -05, -06, -21; REQ-D2-06, REQ-F3-07 budget clauses) | engineered | engineered | MET | the seven resource test modules |
| AC-2 federation by value; zero user-managed keys (REQ-D1-17) | engineered | engineered | MET | `test_infra_federation.py`, `test_infra_iam.py`; the no-token-elsewhere clause is §11.1's late row (M4c.10) |
| AC-3 cleanup policy; digest rule refusals (REQ-D1-18) | engineered | engineered | MET | `test_infra_registry.py`, `test_digest_rule.py`; `es-deploy`'s refusal and the workflow tag test are §11.1's late rows (M4c.4b) |
| AC-4 backup lifecycles, soft delete, versioning, uniform access, PAP; schedule; sweep on a fake client (REQ-D1-21) | engineered | engineered | MET | `test_infra_storage.py`, `test_snapshot_sweep.py`; the oldest-snapshot live check is §11.1's late row (M4c.10) |
| AC-5 evaluation bucket: only age 97 on `text/` (REQ-D1-01) | engineered | engineered | MET | `test_infra_storage.py` |
| AC-6 agent configuration (REQ-D1-25) | engineered | engineered | MET | `test_ops_agent.py` |
| AC-7 grep: no credential, secret value, project or billing id, edge resource (REQ-D1-01; I-8) | engineered | engineered | MET | `test_infra_grep.py` (clean tree; planted findings fail) |
| AC-8 post-provision check on fixtures (REQ-D1-05) | engineered | engineered | MET | `test_post_provision.py` |
| AC-9 suite in `test` with the socket guard, no credential; image excludes `ops/infra/` (I-5; REQ-E1-02, -20) | engineered | engineered | MET | `make test` exit 0; `test_infra_grep.py`; `tests/unit/test_compose.py`; the cloud-credentials lint clean |
| AC-10 REQ-D3-02 bucket lifecycle at 97 days from creation | engineered | engineered | MET | `test_infra_storage.py::test_the_evaluation_bucket_deletes_text_at_97_days_and_nothing_else` |
| AC-11 REQ-B2-29 no copy past 14 days (D-M4b.2-1) | engineered | engineered | MET | `test_infra_storage.py::test_no_backup_or_user_state_copy_outlives_14_days`; D-M4b.2-1 DONE |
| AC-12 universal phase-gate AC | agentic | engineered | MET | this ledger; ADR-071; DEFERRALS; BUILD_INDEX and LEDGER at close; CI read at close |
| Out of scope (capper and `es-capper@`, §9.11 resources, host bootstrap, Caddy, nftables, `deploy.yml`, safety records, secret values, running the program) | — | — | RESPECTED | no such resource, file or call; no `SecretVersion`; no `pulumi`/`gcloud` run |
| I-5 no network in tests | — | — | MET | the socket guard test; the harness fails on any provider call |
| I-6 no third-party text | — | — | MET | none added |
| I-8, K13 no secret, personal data or local path | — | — | MET | synthetic stack values; stack files ignored; grep and public lint clean |
| I-12 `es.clock` only | — | — | MET | the sweep takes a `Clock`; its entry uses `SYSTEM_CLOCK`; D-M4c.1-1 for the host install |
| Size budget (≤ 1,400) | — | — | EXCEEDED, not split | 2,264 changed lines without `docs/` (820 program, 393 host files, 1,034 tests, 17 config); one context sufficed |

## Evidence log

- `make test ES_TEST_DB_PORT=55447` on the pre-review tree (fresh test server): lint clean, migrations 11 passed,
  docs, `make pytest` 5,324 passed and 2 skipped, the serial leg 22 passed, `make contract` 455 passed, `make canary`
  16 passed; exit 0.
- The mock suite after the review: 90 passed in 1.6 s (`pytest tests/unit/test_infra_*.py test_digest_rule.py
  test_snapshot_sweep.py test_post_provision.py test_ops_agent.py`); `mypy` clean over 671 files (ops/infra and
  ops/vm/lib included); `ruff check`/`format --check` clean; `python -m tests.lint` clean (28 rules);
  `tests/lint/public.py` clean.
- Spot mutations, each restored after: soft delete 7 days (3 failed), backup age 15 (2 failed), vTPM off (1), the
  sweep's name condition widened (1), `actor_id` dropped (1), the sweep's boundary `<=` (1), the tag check removed
  (1), CPU metrics kept (1), a firewall source widened (2).
- The program registers 82 resources under the mocks; no provider call is made (the harness fails on one).
- `make test ES_TEST_DB_PORT=55447` on the final tree: lint, migrations (11), docs, `make pytest` 5,327 passed and
  2 skipped; the serial leg failed once on `tests/pipeline/test_poller.py::test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler`
  (the known loaded-host flake of ADR-050, a row the worker's last hook writes), then passed alone (22 passed);
  `make contract` 455 passed and `make canary` 16 passed, run after it on the same server.
- Not run: the program against any GCP project (HUMAN-H18), the post-provision check and the sweep on a VM (M4c.10).

## Evidence report

See `docs/build/pr/M4c.1.md` (the PR body): summary, the AC → evidence table, the review and the deviations.

## CI

`ci: pass #61@3ea5805 (test 51191893778; images 51191893812)`

Validation at close: `check-build-memory.sh . --staged` no violations; `check-build-memory.sh .` one violation, the
untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop holds as its lock (not a record of this run).
