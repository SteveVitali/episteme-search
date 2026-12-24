# M4c.9a: HUMAN-H18's first `pulumi up` works from the repository as committed

Implements `docs/tickets/67a_M4c.9a__first-pulumi-up-from-the-repository.md` (run-time insert after M4c.9) and its
amendment of 2026-12-24T05:04:05Z. Spec: Part 09 §9.1 (APIs, IaC, "Who runs it", **Identities** as amended by
Q-108, spec v1.7), §9.9 ("Build", the claims table), §9.11 (A5); Appendix B Q-108. Decision record: ADR-082.
Base: `main` (PR #80 merged). The branch also carries the chain tip's docs-only commits after that merge: the
HUMAN-H11, H12, H15 and H18 pauses and answers, the M4c.9a insert and the H18 progress entry.

**Requirement ids:** none owned. Cited: REQ-D1-01 (the program, its mock tests, no secret in state) and REQ-D1-17
(federation, no key), both indexed to M4c.1. Q-108 is wording only; no requirement row changes.

**DEFERRALS:** opened D-M4c.9a-1 (D: §9.11's "disk ≥ 85%" against Monitoring's GT/LT; REC.2). None closed.
D-M4c.4b-2 stays OPEN: it waits for this on `main` and the first deploy.

**Production:** no change in this run. The one live act was a read-only `pulumi preview --stack prod` from the
committed tree, filtered to operation counts. The live stack the tree now matches was made earlier by the
orchestrator at HUMAN-H18, under the operator's delegation (GATE DECISIONS 2026-12-24T04:17:36Z).

## For the operator

- **Merge before `deploy.yml`.** Until this is on `main`, `images.yml`'s push on `main` federates as `es-ci@…`, an
  account that does not exist. Then no `release.json` is made, and HUMAN-H18's later items wait on it.
- The HUMAN-H18 readout gains an agent-drafted addendum (sha256 `4a132e565044`) with the first-run facts. It ticks
  no box, and `Status:` stays PENDING.

## Summary

The first live run found four things the committed tree could not do, and M4c.1's mocks could not see them:

1. **Account ids GCP accepts.** `accounts()` registers `es-vm-sa` and `es-ci-sa`, the ids already live (GCP requires
   6 to 30 characters). The roles keep their names (`es-vm@`, `es-ci@`), as §9.1 reads. Only the places that use an
   email as an identifier follow the new ids: `images.yml`'s `service_account` and RB-5's drill VM.
2. **The Pulumi runtime runs from the locked venv.** `toolchain: pip` needs pip, and uv builds venvs without it.
   `pip==26.3.1` is in the `ops` extra. `uv lock` added that one package and moved no other.
3. **The first-run steps are in RB-1 step 1, sub-steps 1 to 7:** the backend, the empty passphrase, the stack file,
   then `cloudbilling` and `cloudresourcemanager` enabled by hand. Next come the first `up` and the import with
   `--protect --provider`, then preview and `up`. `base.py`'s import docstring now carries `--provider`.
4. **A5 uses `COMPARISON_GT` at 85**, the same as the live policy, because Monitoring refuses GE. The wording gap
   with §9.11 is D-M4c.9a-1.
5. **The release tree:** the usage line of `install.sh` and RB-1 name `es/`, `config/` and `ops/vm/`. A copy without
   `config/brand.toml` is refused before any change.
6. **Infra grep test:** a git-ignored stack file may hold the billing id but never a credential. Without this
   exemption, `make pytest` fails on the machine that runs `pulumi` (ADR-082 decision 7, the run's one deviation).

## Design decisions (ADR-082)

1. Only the two ids change, with no `aliases`. The preview showed the live logical names are the new ids.
2. The live logical names were read from a filtered preview.
3. The toolchain stays `pip`, with pip pinned in `ops`. `toolchain: uv` was rejected because it re-syncs without the
   extras.
4. The first-run steps are runbook text. `cloudbilling` is not in `APIS`: a `Service` cannot run before the project
   read.
5. A5 is GT 85.
6. Guards the mocks cannot give: GCP's id rule, GT/LT only, and the workflow test reading the id from the program.
7. The ignored stack file is exempt from the billing-id grep.
8. The release directory is the whole tree.

## AC → evidence

| AC | layer | status | evidence |
|---|---|---|---|
| AC-1 ids | engineered | met | `ops/infra/es_infra/iam.py`; `test_infra_iam.py::test_the_five_accounts_of_the_identities_table`, `::test_every_account_id_is_one_gcp_accepts`, `::test_the_account_id_rule_is_gcps`; the mutation `es-vm-sa→es-vm` fails 8 tests |
| AC-2 identifiers | engineered | met | `images.yml` `service_account` `es-ci-sa@…`; RB-5 step 2 `es-vm-sa@<project>…`; the workflow test reads `federated_account_id` from the program (mutating `iam.py` alone, or `images.yml` alone, fails it); grep below |
| AC-3 toolchain | engineered | met | `rm -rf .venv && make sync`; `uv pip show pip` → 26.3.1; preview past discovery; `uv sync … --check` "Would make no changes"; `make pytest` on that venv |
| AC-4 RB-1 | engineered | met | `ops/runbook/RB-01.md` step 1.1–1.7; `test_runbooks.py::test_rb_1_step_1_gives_the_first_pulumi_up_in_order_before_the_variables`; mutations that drop `--provider` fail it |
| AC-5 addendum | engineered | met | `docs/build/readouts/HUMAN-H18.md` addendum, one `Status:` line; `check-build-memory.sh . --staged` |
| AC-6 preview | live-executed (read-only) | met | 2026-12-24T05:24:46Z @ 6492b72: `{same: 101}`, no non-`same` step, no account step |
| AC-7 verification | engineered, CI | see the CI line in `docs/build/runs/M4c.9a.md` | `make lint` clean; `BUILD.sh --check` passed; `make pytest` (run ledger, Evidence log); PR checks |
| amendment (A5, import, APIs, release tree, no hand pip) | engineered | met | `alerts.py`; `test_infra_alerts.py::test_every_threshold_compares_by_gt_or_lt_the_only_two_monitoring_takes`; `test_vm_install.py` (two tests); `test_infra_grep.py` (two tests) |

## AC-2: the Load grep's remaining hits

`git grep -nE "es-(vm|ci)@|\"es-(vm|ci)\"|'es-(vm|ci)'" -- ops tests .github` finds no identifier email
(`es-vm@<project>…`, `es-ci@<project>…`) and no account id `"es-vm"` or `"es-ci"`. Each remaining hit is one of these:

- **A role named in prose** (`es-vm@`, `es-ci@` with no domain; §9.1 keeps the role names):
  - `.github/workflows/images.yml:2,147,148,150` (comments, and the step name "Federation as es-ci@");
  - `ops/ci/release.py:5`;
  - `ops/infra/es_infra/iam.py:73,160,197,205`;
  - `ops/runbook/RB-05.md:15`;
  - `ops/vm/lib/es_host/gce.py:1`, `google.py:1,3,55,84`, `secrets.py:3`, `snapshot_sweep.py:6`, `userstate.py:106`;
  - `ops/vm/nftables/es-docker-user.nft:2`;
  - comments and docstrings in `tests/unit/test_edge_privacy.py:103`, `test_infra_capper.py:70`,
    `test_infra_federation.py:1,66`, `test_infra_iam.py:35,111`, `test_userstate.py:225` and
    `test_workflows.py:80,694`.
- **The instance `es-vm`, its tag or a filter:**
  - `ops/ci/deploy.py:48`;
  - `ops/infra/es_infra/alerts.py:31`, `compute.py:32,33`, `network.py:13`, `settings.py:43`;
  - `tests/pipeline/test_cpubench.py:54,65`, `tests/support/budget_messages.py:27`;
  - `tests/unit/test_capper.py:99,114,203`, `test_capper_gcp.py:94,194,213`, `test_ci_deploy.py:87`;
  - `tests/unit/test_infra_capper.py:90,196`, `test_infra_firewall.py:20`, `test_infra_iam.py:135,136`,
    `test_infra_vm.py:11,24,33`.
- **The id rule's refused inputs:** `tests/unit/test_infra_iam.py:53` (`"es-vm"` and `"es-ci"`, both expected
  `False`).
- **The VM's account email,** asserted on the new id: `tests/unit/test_infra_vm.py:23` (`es-vm-sa@`).

## Verification

The run ledger `docs/build/runs/M4c.9a.md` holds the local runs, the nine mutation checks, the preview's filtered
counts and the CI line. The run was blocked from 05:3xZ to 05:54Z when the session lost GitHub (the host ran out of
disk). It resumed in a fresh session with push, PR, a full `make pytest` and the CI read. None of the work was
redone.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
