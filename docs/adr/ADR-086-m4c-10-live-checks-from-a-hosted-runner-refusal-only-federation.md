# ADR-086: M4c.10: the outside scan and the federation refusals run from a GitHub-hosted runner (`live-checks.yml`)

- **Status:** Accepted
- **Date:** 2026-12-28
- **Ticket:** M4c.10
- **Requirement ids:** none owned; cited REQ-F1-05 and REQ-D1-06 (the outside scan), REQ-D1-17 (no token for another
  workflow, event, branch or fork), REQ-F1-03 (the serial after a reload)
- **Spec:** Part 09 §9.4 (the outside scan), §9.9 (the two pools' attribute conditions), §11.2 row M4c.10; I-8

## Context

Two of M4c.10's live clauses need a vantage outside Google Cloud. The first is the outside scan: 443 open, 80
refused, 22 and udp 443 unanswered. The second is the federation negative cases: a token request that matches
neither pool's attribute condition must get no token.

The build machine was tested first and is not a clean vantage (`docs/build/reports/live/M4c.10/vantage.txt`,
`local-network.txt`, 2026-12-28T16:47–16:51Z):
- A transparent relay answers TCP 80 and 443 for any address. TEST-NET-1 (`192.0.2.1`), where nothing can answer,
  completes a handshake on 80.
- Outbound DNS to public resolvers is blocked, and so is UDP 443.
- Egress leaves through a rotating NAT pool.
Its scan therefore read port 80 "open" (3 of 4). A tcpdump on `es-vm`'s `ens4` showed the real answer at the same
time: an RST to every outside SYN on port 80.

The federation cases need an OIDC token from GitHub, and only a workflow run can mint one. The repository's lint
(`tests/lint/workflows.py` `check_cloud_credentials`) and `tests/unit/test_workflows.py` allowed `id-token: write` in
exactly two workflows, those that federate (`images.yml`, `deploy.yml`).

Mutation 4 was "a Caddy reload". A reload with an unchanged config is a no-op for Caddy, so it proves nothing about
the certificate path.

## Decision

1. **One workflow, `.github/workflows/live-checks.yml`.** It runs on `pull_request` and on `push` to `main`, each only
   when the workflow, `ops/ci/federation_check.py` or `ops/outside_scan.py` changes, and on `workflow_dispatch`.
   Top-level permissions are `contents: read`. Its two jobs run on `ubuntu-24.04` with no cloud credential.
2. **The job `outside-scan`** reads the public host from `config/brand.toml` (`public_base_url`), resolves it with
   `getent ahostsv4` and runs `ops/outside_scan.py` against the address. A GitHub-hosted runner sits in Azure, outside
   Google Cloud and outside the build machine's relay.
3. **The job `federation` is refusal-only.** It holds `id-token: write` and runs only `python3
   ops/ci/federation_check.py --project-number … --pool es-github-deployer --pool es-github-ci`. The script asks
   GitHub for an OIDC token with each provider's audience and exchanges it at `sts.googleapis.com/v1/token`. It exits 0
   only when every pool answers a refusal (400/401/403 with `unauthorized_client`, `invalid_grant`, `access_denied` or
   `invalid_request`). Any granted token exits 1, and the token is never printed. Anything else exits 2. It prints
   only the `ref`, `event_name` and `workflow_ref` claims. A run of this workflow is, by construction, "another
   workflow" for both pools, and on a PR it is also another event and another ref.
4. **A third workflow class, `REFUSAL_ONLY_WORKFLOWS = {"live-checks.yml"}`** (`tests/lint/workflows.py`;
   `REFUSAL_ONLY` in `tests/unit/test_workflows.py`). Such a workflow may hold the OIDC token in one job and never a
   federated login. The lint still flags `google-github-actions/auth` and `workload_identity_provider` there, and the
   unit test pins that:
   - `id-token` appears only in that job;
   - the job's permissions are exactly `{contents: read, id-token: write}`;
   - every `run` step is the federation check;
   - neither the auth action nor `gcloud auth` appears.
5. **The reload is forced.** The header names "the path RB-1 and RB-10 name", but neither runbook has a Caddy reload
   step; the only scripted reload is `es-deploy` step 6, which RB-1's deploy runs. Mutation 4 ran that command with
   `--force` added (disclosed to the operator in the M4c.10 RETURN PASS).
   `es-deploy` runs `compose exec -T proxy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile`
   (`ops/vm/lib/es_host/deploy.py` step 6), and `--force` makes Caddy load the unchanged config instead of keeping
   it. Caddy logged "load complete" and placed no new order, so the serial held.

## Consequences

- REQ-F1-05 and REQ-D1-06 are met from a clean vantage, run 52348009023. REQ-D1-17's PR-event cases are met. Each
  pool answered `400 unauthorized_client: The given credential is rejected by the attribute condition`.
- The workflow re-runs whenever its scripts change, and on `main` after merge. That gives the `main`-ref case (another
  workflow on the deploy branch) at no extra cost (D-M4c.10-2).
- A third credential class exists. A careless edit could grow it into a login, so the lint and the unit test both
  fail on the auth action, the provider input or `gcloud auth` in it, and on `id-token` in any other job.
- Runner minutes: two jobs of under 30 s each, only on path changes or on demand.

## Alternatives considered

- **Scan from the build machine.** Rejected: the relay makes port 80 look open (measured above).
- **Scan from a second GCP VM.** Rejected: it is not outside Google Cloud, so it would not test the firewall's
  internet path, and it is a mutation the header does not list.
- **Write the federation cases into `deploy.yml` or `images.yml`.** Rejected: those workflows federate, and a
  negative case inside them tests the wrong workflow name.
- **A plain `caddy reload`.** Rejected: with an unchanged config it is a no-op and proves nothing.

## Revisit trigger

Reopen if GitHub-hosted runners stop being outside Google Cloud, if either pool's attribute condition changes (§9.9),
if a fourth workflow needs the OIDC token, or if the fork and workflow-started cases (D-M4c.10-2) need a workflow of
their own.
