# ADR-071: M4c.1: the infrastructure program, its mock harness, the `ops/vm/` host layout and the digest rule

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4c.1
- **Requirement ids:** REQ-D1-01, REQ-D1-02, REQ-D1-05, REQ-D1-06, REQ-D1-17, REQ-D1-18, REQ-D1-21, REQ-D1-25,
  REQ-D2-06, REQ-F3-07 (and the late clauses of REQ-D3-02 and REQ-B2-29)
- **Spec:** Part 09 §9.1, §9.2, §9.4, §9.8, §9.9, §9.10, §9.11; Part 10 §10.5, §10.6; Part 11 §11.3, §11.4.5, §11.6

## Context

M4c.1 writes the GCP footprint of Part 09 as one Pulumi (Python) program that nobody runs until HUMAN-H18, proved
only by mock tests in `test`. The spec fixes the resources and their values. The ticket owns four decisions that
later tickets follow (the program's module layout, stack configuration keys and mock harness; the digest-reference
rule; the `ops/vm/` file layout, set by its first host unit; the Ops Agent file), and a few points the spec leaves
open had to be settled to make the program real: how the existing project is adopted, how the two federated
accounts are kept apart, what the empty incident rule holds, and which secrets exist.

## Decision

1. **`ops/vm/` layout.** `bin/` holds host executables (`#!/usr/bin/python3 -P`), `lib/es_host/` their modules,
   `systemd/` units and timers, `ops-agent/` the agent file. Host modules use the standard library only and run on
   Debian 13's Python 3.13 (ruff targets py313 for `ops/vm/**`). On the VM they are installed under `/opt/es/host/`
   (`bin/`, `lib/`) and units run `/usr/bin/python3 -P /opt/es/host/bin/<tool>` with `PYTHONPATH=/opt/es/host/lib`.
   A host tool reads the time through `es.clock` (I-12), so the install also places the release's `es/__init__.py`
   and `es/clock.py` at `/opt/es/host/lib/es/`; the install script is M4c.3a's and the release contents M4c.4b's
   (D-M4c.1-1). Tests import `es_host` with `ops/vm/lib` on the path and the repository's `es` package.
2. **The program.** `ops/infra/` holds `Pulumi.yaml` (project `es-infra`, the repository's `.venv` from
   `uv sync --locked --extra ops`), `__main__.py` and the package `es_infra`: `settings` (the stack keys), `base`
   (one explicit provider with the §9.1 labels as default labels, `billing_project` = the project and
   `user_project_override`, which the Billing Budgets API needs under user credentials; the project; the 18 APIs;
   every resource depends on the APIs), `network`, `compute`, `storage`, `iam`, `budget`. The stack keys are `es-infra:project`, `region`,
   `zone`, `billingAccount`, `githubRepository` (`owner/name`), `githubRepositoryId`, `githubOwnerId` and
   `operatorGithubId`; all are required, checked for shape and named, never echoed, in errors. The region is
   configuration but only `us-central1` is accepted (§9.1 "Location"), and the zone must lie in it. Stack files
   (`ops/infra/Pulumi.<stack>.yaml`) are ignored by git. The budget amount is `config/quotas.toml`'s `gcp_budget`,
   read through `es.config.quotas` (the one reader), so `__main__.py` puts the repository root on the path. Later
   tickets add their resources as modules of their own and call them from `es_infra.build`.
3. **Mock harness.** `tests/support/infra.py` runs the program under `pulumi.runtime.set_mocks` inside
   `run_pulumi_func`, records every registration (type token, logical name, resolved inputs) and answers with the
   inputs plus the outputs the program reads (an account's email and name, the project's number, a pool's and a
   custom role's name, the address). A provider call fails the run: the program reads nothing from GCP. Python 3.14
   has no implicit event loop, so the harness gives the mock monitor's executor threads loops of their own and closes
   them. The arguments use pulumi-gcp's typed `…Args` classes and mypy covers `ops/infra`, so a misspelt nested key
   fails statically rather than at HUMAN-H18. `make sync` installs the `ops` extra for this.
4. **The digest rule** is `es_host.digest.check_reference(reference, registry)` (and `pinned(registry, image,
   digest)`, for `es-deploy`'s digest arguments): accepted only as `<registry>/<image>@sha256:<64 lowercase hex>`,
   where `<registry>` is the project's `<region>-docker.pkg.dev/<project>/es`; a tag alone or beside a digest,
   another registry, project or repository, a nested path and a malformed digest raise `ReferenceRefused`. M4c.4b's
   `es-deploy` calls it at step 1.
5. **Identities.** Grants follow §9.1's table with custom roles where no predefined role is narrow enough:
   `esVmSnapshotRead` (list and get snapshots and disks), `esVmSnapshotSweep` (`compute.snapshots.delete`, bound
   only under `resource.name.startsWith("projects/<project>/global/snapshots/predeploy-")`), `esVmMintToken`
   (`iam.serviceAccounts.getAccessToken` alone, on `es-app@`: "mint tokens", without the signing rights of
   `serviceAccountTokenCreator`), `esDeployerSnapshots` (bound under `resource.type != Disk ||
   name.endsWith("/disks/es-data")`, so no account can snapshot the boot disk, which holds the certificate store's
   private key, §9.3) and `esDeployerTags`. Both name conditions are assumed until M4c.10. Prefix-limited Cloud Storage access uses a condition on the object name plus, for listing, the
   `storage.googleapis.com/objectListPrefix` attribute. No account holds a delete or overwrite right in the backup
   bucket (`objectCreator` and `objectViewer` only). The deployer gets `compute.osLogin` (not `osAdminLogin`), the
   IAP tunnel on `es-vm` and `serviceAccountUser` on `es-vm@`; whether that is enough to log in is M4c.10's.
6. **Secrets.** Six empty secrets: §9.8's five and `es-legal`, the row ADR-070 decision 1 added to the shared path
   table. The program's list equals the path table's secret set (a test), and `es-vm@` reads all six. No version is
   ever created.
7. **Federation.** One workload identity pool per account (`es-github-ci`, `es-github-deployer`), each with one
   GitHub provider whose attribute condition compares every claim of §9.9's table by value
   (`assertion.<claim> == "<value>"`, joined by `&&`; a value with a quote, backslash or newline is refused), and a
   `principalSet://…/<pool>/*` binding on that pool's account only, so a token one condition admits can impersonate
   nothing else. Only `google.subject` is mapped.
8. **The incident rule** is created disabled with TEST-NET-1's `192.0.2.1/32` as its only source, because GCP reads
   an ingress rule with no source as `0.0.0.0/0`; enabling it by mistake blocks no one. Its `sourceRanges` and
   `disabled` are `ignore_changes`: the incident controls (RB-3, RB-13) own them, and a later `pulumi up` does not
   undo an incident block.
9. **Adoption and protection.** The project exists (HUMAN-H20, H8); the operator adopts it once with
   `pulumi import gcp:organizations/project:Project es-project <id>`. It carries `deletion_policy=PREVENT` and
   `protect`; the data disk and the three buckets are `protect`ed too, and the VM has deletion protection.
10. **Buckets.** All three are regional (`US-CENTRAL1`), Standard, uniform access, public access prevention
    enforced, soft delete 0 and versioning off, so a lifecycle bound is the bound: the backup bucket deletes
    `userstate/hourly/` at 2 days and everything at 13; the evaluation bucket only `text/` at 97 days (an object
    elsewhere has no lifecycle); the control bucket none. Lifecycle age counts from the object's creation, which is
    the AC's bound; §10.6's "97 days per copy, from fetch" stays `es-eval cache purge`'s, so an uploader that copies
    text into the bucket later than its fetch purges it by the fetch date. `text/` is a top-level prefix (a lifecycle
    condition matches prefixes from the start of the name): the uploader writes article text only under it.
    The repository's cleanup keeps the 10 newest versions and the `applied-*` tagged ones, and its only DELETE rule
    matches untagged versions older than 30 days, so no tagged image is ever deleted. The boot disk is deleted with
    the VM (deletion protection guards the VM), so a rebuild from IaC (§9.10) finds no stale disk. Snapshots keep 11 days, then the recycle bin's `default`
    rule keeps a deleted snapshot 3 days (`SnapshotRecycleBinPolicy`), 14 in all.
11. **The Ops Agent file** keeps the `hostmetrics` receiver and drops `processes/*`, `interface/*`, `network/*`,
    `cpu/*`, the agent's own `agent/*` metrics and the eight disk I/O metrics by name, leaving memory, swap and
    disk usage. It has no logging section yet: M4c.3a adds the journald pipeline. The test checks the exclusions
    against a catalog of the agent's documented Linux metrics that it holds itself, so a metric a later agent
    version adds is not seen until that catalog is updated.
12. **The sweep** runs daily at 03:30 UTC (`Persistent=true`), reads the snapshot list through the metadata token as
    `es-vm@`, deletes `predeploy-*` older than 11 days, never another name, and reads no release state.

## Consequences

- Nothing here touches a real project: the first `pulumi up` is HUMAN-H18's, with the operator's credentials and
  stack file; every "on the VM" clause stays M4c.10's.
- M4c.2 (capper, `es-capper@`), M4c.3a (uptime check, log retention, install script), M4c.3b (alerts) add modules to
  `es_infra` and reuse the harness. M4c.3a's install script must place `es/clock.py` for the host tools (D-M4c.1-1).
- `test` installs pulumi and pulumi-gcp (about 150 MB from the lock's hashed wheels, from the package cache) and
  mypy reads pulumi-gcp's stubs (about 20 s on a cold cache).
- `ignore_changes` on the incident rule means the program never restores it; the runbook (M4c.6) says how entries
  are added and removed.

## Alternatives considered

- **Host tools inside the app container.** Containers cannot reach the metadata server (§9.4) and hold no compute
  right, so the sweep could not authenticate there.
- **A copy of the clock in `es_host`.** Simpler to install, but a second wall-clock reader breaks I-12.
- **One pool with two providers.** A principal set on the pool would let either provider's token impersonate either
  account unless the binding also matched an attribute; separate pools make that impossible by construction.
- **An empty, disabled incident rule.** GCP would read it as `0.0.0.0/0`, so enabling it would shut every client out.
- **Five secrets as §9.8 lists.** `es-vm@` could then not deliver `es-legal`, which the api refuses to start without
  (ADR-070); M4c.3a would have to add it to this program anyway.

## Revisit trigger

M4c.10's live checks fail on a grant (the deployer's login, the sweep's name condition, prefix-limited listing),
Debian's Python moves past what `ops/vm/` targets, pulumi-gcp's typed arguments change on an upgrade, or an
operator ruling changes §9.8's secret list or the incident controls.
