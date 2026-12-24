# ADR-082: M4c.9a: the account ids GCP accepts, the Pulumi toolchain and the first run

- **Status:** Accepted
- **Date:** 2026-12-24
- **Ticket:** M4c.9a
- **Requirement ids:** none owned; cited REQ-D1-01 (the program, its mock tests, no secret in state) and REQ-D1-17
  (federation, no key)
- **Spec:** Part 09 §9.1 ("APIs", "IaC", "Who runs it", **Identities** as amended by Q-108), §9.9 ("Build", the claims
  table), §9.11 (A5); Appendix B Q-108

## Context

HUMAN-H18's first `pulumi preview` and `pulumi up` (2026-12-24, run by the orchestrator under the operator's
delegation, GATE DECISIONS 2026-12-24T04:17:36Z) found four things the committed tree could not do, and that M4c.1's
Pulumi mocks could not see:

1. GCP refuses the account ids `es-vm` and `es-ci`, because an account id has 6 to 30 characters. The live stack was
   made from a copy that changed only those two ids, to `es-vm-sa` and `es-ci-sa` (Q-108, spec v1.7).
2. `Pulumi.yaml` sets `toolchain: pip`, and Pulumi's Python runtime lists the venv's packages with `python -m pip list`
   to find their plugins. A venv that uv builds has no pip, so `pulumi preview` stopped at package discovery until pip
   was installed by hand.
3. The program's `es-project` reads its billing account before the program's own API enables run, so the first `up`
   needed `cloudbilling.googleapis.com` and `cloudresourcemanager.googleapis.com` enabled by hand. The documented
   import of the existing project also lacked `--provider`, which the program's explicit provider `es-gcp` requires.
4. Monitoring refuses `COMPARISON_GE` on a threshold condition, so A5 could not be created. The live A5 compares with
   `COMPARISON_GT` at 85.

## Decision

1. **Only the two ids change.** `accounts()` registers `es-vm-sa` and `es-ci-sa`. Every other name stays: the display
   names, the instance and tag `es-vm`, the filters, `CAPPER_TARGETS`, the binding and pool names, and `_federate`'s
   key `ci`. The places that use an email as an identifier follow: `images.yml`'s `service_account` and RB-5's drill
   VM. Prose that names a role (`es-vm@`, `es-ci@`) stays, as §9.1 now reads.
2. **The logical names were read from the live stack.** The helper passes one string as both the Pulumi logical name
   and `account_id`. A read-only `pulumi preview --stack prod` of the changed tree, filtered to operation counts,
   planned `same` for all 101 resources, with no create, replace or delete. So the live logical names are the new ids
   too, and the helper stays as it is. No `aliases`.
3. **The toolchain stays `pip`, and `pip` is pinned in the `ops` extra** (`pip==26.3.1`, a hashed wheel in `uv.lock`,
   ADR-002). `uv lock` added pip alone and moved no other package, so the capper's closure and archive are unchanged
   (the preview confirms it). `make sync` is exact and keeps pip. `virtualenv: ../../.venv` stays. Never `pulumi
   install`, which would look for a `requirements.txt`.
4. **The first-run steps are runbook text, not program code.** RB-1 step 1 gives them in the order the live run took:
   the backend, the empty `PULUMI_CONFIG_PASSPHRASE` (the stack holds no secret), the stack file, then the two APIs
   enabled by hand. The first `pulumi up` creates the stack and `es-gcp` and stops on the existing project. The import
   follows, with `--protect --provider es-gcp=<urn>::<id>` read from `pulumi stack export`, then preview and `up`.
   `cloudbilling` is not added to `APIS`: §9.1's list is unchanged (Q-108 is wording only), and a `Service` resource
   cannot run before the `Project` resource that needs it. For the same reason `cloudresourcemanager`, which is in
   `APIS`, is also enabled by hand: its `Service` runs only after the project read it serves.
5. **A5 uses `COMPARISON_GT` at 85**, matching the live policy; its display text "disk >= 85%" is unchanged. A
   percentage reading of exactly 85.0 no longer fires. §9.11's "disk ≥ 85%" is now worded differently from what
   Monitoring can do; that gap is D-M4c.9a-1 (D), to be settled at the next spec amendment.
6. **Guards the mocks cannot give.** A test holds every registered account id to GCP's rule (6 to 30 characters, a
   lowercase letter first, a letter or digit last). Another holds every threshold to GT or LT. The workflow test reads
   each federated account's id from the program, so a change to `iam.py` alone fails it.
7. **The infra grep test spares only a git-ignored stack file** from its billing-id check, since the stack file is
   where the billing account goes (`es_infra.settings`). No file may hold a credential. Before this, `make pytest`
   failed on the machine that runs `pulumi`, once H18 had made the stack file.
8. **The release directory for `install.sh` is the whole tree.** The first install stopped on `config/brand.toml` from a
   copy holding only `es/` and `ops/`. The script's header and usage line, and RB-1, now say `es/`, `config/` and
   `ops/vm/`, and a test keeps them equal to the directories the script reads. The argument check also requires
   `config/brand.toml`, so a partial copy stops at the usage line before any change. Every release directory
   `es-deploy` builds already holds `config/` (`RELEASE_DIRS`).

## Consequences

- `pulumi preview` and `up` run from `make sync`'s venv with nothing installed by hand. `make pytest` passes on the
  same venv after the preview.
- Until this lands on `main`, `images.yml`'s push on `main` federates as `es-ci@…`, an account that does not exist, so
  no `release.json` is made; HUMAN-H18's later items wait for it.
- `pip` is now a locked dependency of the `ops` extra, which Dependabot will offer to bump like any other.

## Alternatives considered

- **`toolchain: uv`.** Pulumi's uv toolchain runs its own `uv sync` for the project, without the `ops` and `dev`
  extras this repository needs, which would take `pulumi` out of the venv and break `make pytest`. Not taken; the
  ticket allowed it only if the run showed otherwise, and pinning pip changed nothing else.
- **Renaming the roles in §9.1** (`es-vm-sa@` everywhere). Q-108 keeps the role names, and changing them would touch
  every prose mention for no runtime effect.
- **`aliases` on the two accounts.** These would hide a mismatch between the tree and the live stack, and the preview
  showed none.
- **`cloudbilling` in `APIS`.** That cannot order before the project read, and it would change §9.1's API list.

## Revisit trigger

- A `pulumi preview` that plans any non-`same` step on a `gcp:serviceaccount/account:Account`.
- Pulumi's Python runtime no longer needs pip for `toolchain: pip`, or its uv toolchain learns to keep extras.
- The Monitoring API accepts `COMPARISON_GE`, or §9.11's A5 wording is amended (D-M4c.9a-1).
- A new GCP project built from scratch, where the first-run order in RB-1 step 1 is run again.
