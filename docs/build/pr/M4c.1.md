# M4c.1: the infrastructure program (mock tests), the host layout, the digest rule and the evaluation bucket

Implements `docs/tickets/58_M4c.1__infrastructure-as-code-eval-bucket.md`. Spec: Part 09 §9.1, §9.2 (the GCP budget),
§9.4 (the GCP firewall), §9.8, §9.9 (Build, Credentials), §9.10, §9.11 (Metrics); Part 10 §10.5, §10.6; Part 11 §11.1,
§11.3, §11.4.5, §11.6. Decision record: ADR-071. Base: chain tip `build/m4b.4-legal-pages-notices-operator-commands`
@ 9097030 (PR #60 merged to `main`; its six docs-only ledger commits land with this PR). First row of M4c.

**Requirement ids:** REQ-D1-01, REQ-D1-02, REQ-D1-05, REQ-D1-06, REQ-D1-17, REQ-D1-18, REQ-D1-21, REQ-D1-25,
REQ-D2-06, REQ-F3-07.

**Clauses discharged here (named, not stamped):** REQ-D3-02's bucket lifecycle (§11.1's late clause, opened at M0.9)
and REQ-B2-29's "backups age out within 14 days" (opened at M4b.2; D-M4b.2-1 flipped to DONE).

**Nothing here touches a cloud.** No `pulumi up`, no `pulumi preview` against a project, no `gcloud` call. The
operator runs the program at HUMAN-H18 with their own credentials and stack file.

## Summary

- **`ops/infra/`, a Pulumi (Python) program** (`es_infra`). It declares the project (adopted with `pulumi import`,
  `PREVENT` and `protect`) with §9.1's labels and 18 APIs; `es-vpc`, its subnet with Private Google Access and the
  Standard-tier IPv4; `es-vm` (e2-standard-2, Debian 13, Shielded VM, OS Login, project SSH keys blocked, serial port
  off) with its 20 GB boot and 50 GB `es-data` disks; the three firewall rules; four service accounts and their
  grants, with no key; Workload Identity Federation for `es-ci@` and `es-deployer@`; the `es` repository and its
  cleanup policy; `es-data-4h` and the snapshot recycle bin; the backup, control and evaluation buckets; six empty
  secrets; the $64 budget and `es-budget-topic`. Project, region, zone, billing account and the GitHub ids come from
  the operator's stack file. Git ignores that file, so no id is committed.
- **The mock suite** (`tests/support/infra.py`, `tests/unit/test_infra_*.py`) runs the whole program under Pulumi's
  mocks in `test`, with no engine, provider, credential or network. It records every registered resource (82) and
  asserts its inputs. `make sync` now installs the `ops` extra. mypy covers the program, so a misspelt pulumi-gcp
  argument fails statically.
- **The `ops/vm/` host layout** (`bin/`, `lib/es_host/`, `systemd/`, `ops-agent/`). Its first host unit is the
  daily `predeploy-*` sweep (`es-snapshot-sweep.{service,timer}`), which runs as `es-vm@` through the metadata
  token, reads the time through `es.clock` and no release state. Also here:
  - the post-provision check (`es-post-provision-check`), run on the VM at M4c.10;
  - the Ops Agent file, which sends memory, disk usage and swap only.
- **The digest rule** `es_host.digest.check_reference`. M4c.4b's `es-deploy` calls it at step 1, and it refuses a
  tag, a foreign registry, another project or repository, a nested path and a malformed digest.

## Design decisions (ADR-071)

- One workload identity pool per federated account, each provider comparing every §9.9 claim by value, so a token
  admitted for one account can impersonate nothing else.
- Narrow custom roles:
  - the sweep may delete only `predeploy-*` snapshots;
  - the deployer may snapshot only `es-data`, never the boot disk with the certificate key;
  - `es-vm@` may only mint access tokens for `es-app@`.
- Prefix-limited bucket access uses `objectListPrefix` for listing. No account can delete or overwrite in the
  backup bucket.
- The incident rule is disabled and holds TEST-NET-1's address while empty: GCP would read an empty source as
  `0.0.0.0/0`. Its entries are `ignore_changes`, owned by the incident runbooks.
- Every bucket has soft delete 0 and versioning off, so a lifecycle bound is the real bound (97 days for `text/` in
  the evaluation bucket; 2 and 13 days in the backup bucket; snapshots 11 + 3 recycle-bin days).
- The provider sets `billing_project` and `user_project_override`, which the Billing Budgets API needs under user
  credentials.

## Deviations

- **Six secrets, not §9.8's five:** `es-legal` (ADR-070 decision 1) is created too, so the program equals the shared
  path table and `es-vm@` can deliver it (ADR-071 decision 6). D-M4b.4-3 (its mount) stays M4c.3a's.
- **Size:** 2,264 changed lines without `docs/` against the 1,400 budget (820 program, 393 host files, 1,034 tests);
  one context sufficed; not split.
- **Handoff opened:** D-M4c.1-1 (H). The VM's install places the release's `es/clock.py` under
  `/opt/es/host/lib/es/` for the host tools; the install script is M4c.3a's work and the release contents M4c.4b's.

## Review

A fresh-context review (spec + diff only) found one blocker, the Billing Budgets quota project. It also raised
these should-fixes, all applied with tests:

- the untagged-only DELETE rule made explicit;
- the deployer's disk condition;
- ignored adoption diffs;
- the region pinned to `us-central1`;
- a sturdier `describe()`;
- an image test that survives M4c.4b's `ops/vm/`;
- the boot disk deleted with the VM;
- the token-only mint role.

The 97-days-from-fetch point is recorded in ADR-071: the bucket bounds from creation, as the AC says, and
`es-eval cache purge` keeps the from-fetch bound. The run ledger lists every finding.

## Acceptance criteria → evidence

| AC | Layer (required → achieved) | Status | Evidence |
|---|---|---|---|
| AC-1 resources (REQ-D1-01, -02, -05, -06, -21; REQ-D2-06, REQ-F3-07 budget) | engineered → engineered | met | `test_infra_project_network.py`, `test_infra_vm.py`, `test_infra_firewall.py`, `test_infra_iam.py`, `test_infra_storage.py`, `test_infra_budget.py`, `test_infra_secrets.py` |
| AC-2 federation by value; zero keys (REQ-D1-17) | engineered → engineered | met | `test_infra_federation.py`, `test_infra_iam.py` |
| AC-3 cleanup policy; digest rule (REQ-D1-18) | engineered → engineered | met | `test_infra_registry.py`, `test_digest_rule.py` |
| AC-4 backup bucket, snapshots, sweep (REQ-D1-21) | engineered → engineered | met | `test_infra_storage.py`, `test_snapshot_sweep.py` |
| AC-5 evaluation bucket | engineered → engineered | met | `test_infra_storage.py` |
| AC-6 agent configuration (REQ-D1-25) | engineered → engineered | met | `test_ops_agent.py` |
| AC-7 grep (REQ-D1-01; I-8) | engineered → engineered | met | `test_infra_grep.py` |
| AC-8 post-provision check (REQ-D1-05) | engineered → engineered | met | `test_post_provision.py` |
| AC-9 suite in `test`, socket guard, image excludes `ops/infra/` | engineered → engineered | met | `make test` exit 0; `test_infra_grep.py` |
| AC-10 REQ-D3-02 (97 days from creation) | engineered → engineered | met | `test_infra_storage.py::test_the_evaluation_bucket_deletes_text_at_97_days_and_nothing_else` |
| AC-11 REQ-B2-29 (no copy past 14 days) | engineered → engineered | met | `test_infra_storage.py::test_no_backup_or_user_state_copy_outlives_14_days` |
| AC-12 universal phase-gate | agentic → engineered | met | run ledger, ADR-071, DEFERRALS, BUILD_INDEX, LEDGER |

§11.1's late clauses are not deferrals, and they close later:

- REQ-D1-05 (on the VM), REQ-D1-17 (no token elsewhere) and REQ-D1-21 (the oldest snapshot) close at M4c.10.
- REQ-D1-18's `es-deploy` refusal and the workflow tag test close at M4c.4b.
- REQ-D2-06's stop at $76.80 closes at M4c.2.
- REQ-D1-01's §9.2 and §9.11 resources close at M4c.2 and M4c.3b.

## Verification

- `make test` on a fresh test server: exit 0. That covers lint, migrations, docs, `pytest` (5,324 passed), the
  serial leg, `contract` (455) and `canary` (16).
- The mock suite: 90 tests. Nine spot mutations each fail it.
- Not run: the program against GCP (HUMAN-H18), and the check and sweep on a VM (M4c.10).

Run ledger: `docs/build/runs/M4c.1.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
