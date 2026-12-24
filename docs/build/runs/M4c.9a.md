# Run ledger — M4c.9a (HUMAN-H18's first `pulumi up` from the repository as committed)

- **Spec:** `docs/tickets/67a_M4c.9a__first-pulumi-up-from-the-repository.md` (+ its amendment of 2026-12-24T05:04:05Z;
  Part 09 §9.1 as amended by Q-108, §9.9, §9.11; Appendix B Q-108)
- **Base:** chain tip `build/m4c.9-launch-readiness-code-on-fixtures` @ 6881e70 (PR #80 merged to `main` @ 89e4878;
  the chain tip carries docs-only commits after the merge)
- **Branch:** `build/m4c.9a-first-pulumi-up-from-the-repository`, created 2026-12-24T05:05:20Z (the `date -u` of the
  orient read; the branch was cut right after it)
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-24T05:05:20Z
- **Closed:** 2026-12-24T05:50:27Z (blocked)
- **ci:** `ci: unknown — branch not pushed, no PR (GitHub unreachable from this session: gh TLS verify OSStatus -26276,
  gh auth token and git's credential helper fail; see Evidence log)`

## Boundary read before the start

- `ci: pass #80@ef95564 (images 51488500490; eval-replay 51488500533; test 51488500465)` (`ci-boundary.sh --ticket
  M4c.9 --stack --no-wait`).
- `check-build-memory --planning`: no violations (before).
- `pauseRequested: false`; `blockedOn` empty. Harness: the ledger's `harness:` names this session; no switch.

## Gate status

- The contract's gate block is the operator's pre-authorization of GATE DECISIONS 2026-12-24T04:17:36Z, already copied
  into the contract; read, never widened. The one live act was a read-only `pulumi preview --stack prod` (H18 item 1's
  own check). It ran three times, all read-only and all filtered: (1) at 05:1x on the changed tree, operation counts;
  (2) right after, the JSON's key structure, because `steps` lists only the stack when every step is `same`; (3) the
  AC-6 read from the committed tree @ 6492b72 at 2026-12-24T05:24:46Z. Backend from `PULUMI_BACKEND_URL` (the
  amendment's item 4); no `pulumi login`, `up`, `refresh`, `import`, `state`, `config set` or `cancel`; no `gcloud`
  write; no raw JSON, config value, error text or `--diff` printed or saved. Production mutations: none.

## Deferrals read

`docs/tickets/DEFERRALS.md` read first. No OPEN row names this scope. D-M4c.4b-2 (the live release path, `es-ci@`
federating on `main`) is unblocked only once this lands on `main` and the operator's first deploy runs (HUMAN-H18),
so it stays OPEN. Opened: **D-M4c.9a-1** (D, A5's "≥ 85%" against Monitoring's GT/LT; REC.2). Closed: none.

## Requirements

1. `accounts()` gives `es-vm@`/`es-ci@` the ids `es-vm-sa`/`es-ci-sa`; logical names as the live stack; no aliases;
   every other name unchanged; identifier emails follow (images.yml, RB-5).
2. The Pulumi runtime runs from `make sync`'s venv with nothing installed by hand (pip option recommended); `uv lock`
   adds only pip.
3. RB-1 step 1 gains the first-run steps (backend, empty passphrase, stack file, cloudbilling, import with
   `--provider`, preview, up); `base.py`, `settings.py`, `__main__.py` docstrings; cloudbilling not in `APIS`.
4. HUMAN-H18 readout addendum, append-only, ending in an empty `## Signature (continued)`.
5. Tests: the GCP id rule; the old-id pins converted, each in its own commit; the workflow test reads the id from the
   program; `_SERVICE_ACCOUNT` widened; the toolchain pin; RB-1's terms.
6. ADR (ADR-082) and `adr-index.sh docs/adr`.
7. Amendment: A5 `COMPARISON_GT` at 85 plus a no-GE/LE test and the wording note; the import sequence as fact; the two
   APIs; the release tree wording (install.sh, RB-1) and an install test if cheap; no reliance on the hand-installed pip.

## Acceptance criteria

AC-1 … AC-7 and the universal phase-gate AC, as in the contract (§ Acceptance criteria).

## Plan

- One code commit for the ids and A5, then the toolchain and runbook commit, then one commit per pin conversion
  (BM-TEST-01), then the new tests in groups, then ADR + deferral.
- The live logical names are read from a filtered preview; with the ids as logical names the plan is all `same`, so
  the helper stays.
- Toolchain: pin `pip==26.3.1` in `ops` (the recommended option); `toolchain: uv` not tried (it re-syncs without the
  extras, ADR-082 alternatives).

## Test matrix

| AC | test |
|---|---|
| AC-1 | `test_infra_iam.py::test_the_five_accounts_of_the_identities_table` (converted), `::test_every_account_id_is_one_gcp_accepts`, `::test_the_account_id_rule_is_gcps` |
| AC-2 | `test_workflows.py::test_no_workflow_holds_a_long_lived_credential_and_only_two_federate` (reads `federated_account_id` from the program); the Load grep, classified in the PR |
| AC-3 | run step: `rm -rf .venv && make sync`, `uv pip show pip` = 26.3.1, preview past discovery, `uv sync … --check` "Would make no changes"; `test_infra_grep.py::test_the_pulumi_runtime_runs_from_the_locked_venv_with_the_pip_its_toolchain_needs` |
| AC-4 | `test_runbooks.py::test_rb_1_step_1_gives_the_first_pulumi_up_in_order_before_the_variables` (also `base.py`'s docstring), `::test_the_placeholder_account_pattern_takes_hyphenated_ids_and_leaves_a_real_address`, `::test_no_runbook_holds_an_email_address_an_address_or_a_key` |
| AC-5 | `check-build-memory.sh . --staged` at closeout |
| AC-6 | run step: the filtered preview from the committed tree |
| AC-7 | `make pytest`, `make lint`, `BUILD.sh --check`, PR checks |
| amendment | `test_infra_alerts.py::test_every_threshold_compares_by_gt_or_lt_the_only_two_monitoring_takes`, A5 row of `::test_a3_to_a6_conditions` (converted); `test_vm_install.py::test_the_usage_and_header_name_every_top_level_directory_the_install_reads_from_the_release`, `::test_a_release_copy_without_config_is_refused_before_any_change`; `test_infra_grep.py::test_an_ignored_stack_file_may_hold_the_billing_id_but_never_a_credential` |

## Progress

- 05:05Z orient, validator, CI read; branch cut.
- pip pinned, `uv lock` (added pip v26.3.1 only); `.venv` removed and rebuilt by `make sync`.
- ids and A5 changed; preview (1) and (2): `changeSummary {same: 101}`, no other op.
- pins converted (5 commits); new tests; a pre-existing defect found and fixed: the infra grep test read the git-ignored
  stack file, which H18 created on this machine, and flagged its billing id (ADR-082 decision 7).
- A `git commit -a` swept unrelated files into the first pin commit; the unpushed branch was rebuilt so that the
  toolchain/runbook change is its own commit (tree identical, checked with `git diff --quiet`).
- Fresh-context review (Pass 2): no blockers; should-fixes applied (RB-1 wrap; the GT/LT test lists every condition;
  the jq anchored on `::es-gcp`; why `cloudresourcemanager` is enabled by hand); nits applied (`check-ignore -z`;
  install.sh refuses a copy without `config/brand.toml`; the exemption's wiring tested through `violations(…,
  ignored=)`).
- Mutation checks (9), preview (3) from the committed tree, readout addendum.
- 05:3xZ the session lost GitHub: `gh` TLS verify fails (OSStatus -26276), `gh auth token` fails, `git push` fails
  ("could not read Username … Device not configured"); Docker Desktop's daemon went away mid-session and
  `open /Applications/Docker.app` reports its executable missing; `pgrep` cannot list processes (sysmond not found).
  Read as the user's macOS login session (keychain, trust service, LaunchServices) being unavailable to this process.

## Gap table

| item | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| AC-1 ids | engineered | engineered | met | `ops/infra/es_infra/iam.py:56,58`; the three AC-1 tests; mutation `es-vm-sa→es-vm` fails 8 tests incl. the rule test |
| AC-2 identifiers | engineered | engineered | met | `images.yml:156`, `RB-05.md:18`; mutations `iam.py` alone and `images.yml` alone each fail the workflow test; grep classification in the PR body |
| AC-3 toolchain | engineered | engineered | met | `pyproject.toml` ops extra, `uv.lock` pip 26.3.1; clean `make sync`; preview ran; `uv sync --check` no changes; full `make pytest` on that venv (see Evidence) |
| AC-4 RB-1 | engineered | engineered | met | `RB-01.md` step 1.1–1.7; `base.py` `new_ctx` docstring; the RB-1 order test; mutations `--provider` dropped (RB-1, base.py) fail it |
| AC-5 addendum | engineered | engineered | met at closeout | `docs/build/readouts/HUMAN-H18.md` addendum (agent-drafted sha256 4a132e565044), one `Status:` line; `--staged` validator |
| AC-6 preview | live-executed (read-only) | live-executed (read-only) | met | 2026-12-24T05:24:46Z @ 6492b72: `{same: 101}`, 0 non-`same`, 0 account steps |
| AC-7 verification | engineered, CI | locally-green; CI unread | **partial** | `make lint` clean; `BUILD.sh --check` PASSED; `make pytest` 6167 passed / 1 failed (`tests/db/test_ask_stream.py::test_a_retrieval_past_the_deadline_is_a_503_in_both_forms`, wall clock at load 50–68), the file then 58/58 on rerun; serial leg 22/22; no `es/` code changed; PR checks: no PR (blocked) |
| amendment 1, A5 | engineered | engineered | met | `alerts.py` A5 `COMPARISON_GT`, 85, display text unchanged; GT/LT test; D-M4c.9a-1 |
| amendment 2–3, import sequence and APIs | engineered | engineered | met | RB-1 step 1.4–1.6; readout addendum (3) |
| amendment 5, release tree | engineered | engineered | met | `install.sh:2-4,47-50`; RB-1 step 1; two install tests |
| amendment 6, no hand pip | engineered | engineered | met | `.venv` removed and rebuilt by `make sync` before every preview |
| out of scope | — | — | met | no other resource name, grant, API or output changed (preview all `same`); no `pulumi up`/write; H11/H12/H15 untouched; `deploy.yml` unchanged |
| BM-CLOCK-01 | — | — | met | every stamp from `date -u` |
| BM-CI-01 | — | — | **not met** | no PR, CI unread → blocked |
| BM-STATUS-01, BM-TEST-01, BM-HIST-01, BM-HARNESS-01, BM-GATE-05…09, BM-PROD-01 | — | — | met | layers stated; pins converted in own commits; records appended only; harness in header; gate words read not widened; no production mutation |
| K13 / I-8 / I-5 | — | — | met | no project id, number, billing id, email or bucket name in a committed file; no network in tests |

## Evidence log

- `uv lock`: "Resolved 147 packages … Added pip v26.3.1"; lock diff +11 lines, the pip entry only.
- `rm -rf .venv && make sync`; `uv pip show pip` → 26.3.1; `.venv/bin/python --version` → 3.14.10.
- Preview (3), committed tree @ 6492b72: `{"changeSummary":{"same":101},"nonsame":[],"accounts_nonsame":0}`.
- `uv sync --locked --extra dev --extra ops --check` after the previews: "Would make no changes".
- Mutations (scratch copy, no `.git`, no stack file): `es-vm-sa→es-vm` (8 failures incl.
  `test_every_account_id_is_one_gcp_accepts`); `es-ci-sa→es-ci` in `iam.py` only (5, incl. the workflow test);
  `images.yml` alone (the workflow test); pip dropped and `toolchain: uv` (the toolchain test); `--provider` dropped
  from RB-1, and from `base.py` (the RB-1 test); A5 back to GE (2); the old usage line (the usage test).
- `make lint`: ruff, format, mypy (767 files), the harness lint incl. `public`: clean.
- `docs/spec_src/BUILD.sh --check`: PASSED, 0 failures.
- `make pytest ES_TEST_DB_PORT=55461` (fresh server): `1 failed, 6167 passed, 4 skipped in 568.67s`; the failure is the
  deadline test the project's local-run notes name as load-sensitive (load 50–68 at the time). A rerun was impossible:
  the Docker daemon disappeared minutes later, and with it the test server (connection refused).
- The touched suites alone after the review fixes: `94 passed, 2 skipped`.
- With Docker back (2026-12-24T05:43Z) and a fresh `es-testdb-55461`: `tests/db/test_ask_stream.py` failed 1 of 58 on
  its first rerun at load ~15, then `58 passed in 111.50s`; the serial leg `tests/pipeline/test_poller.py`: `22 passed`.
  `git diff --stat 6881e70 HEAD -- es eval config` is empty: no product code changed.
- Validator at close: `check-build-memory.sh .` exit 1 with one violation, `docs/build/LEDGER.md.drive-lock` (the
  drive loop's own lock directory, untracked; not a block) and 62 warnings; `check-build-memory.sh . --staged`: no
  violations (5 record dates, 160 changed protected lines judged).
- GitHub from this session at 05:3xZ: `gh pr view 80` → `tls: failed to verify certificate: x509: OSStatus -26276`
  (also with `SSL_CERT_FILE`); `gh auth token` fails; `git push -u origin …` → `fatal: could not read Username for
  'https://github.com': Device not configured`; `git ls-remote` and `curl https://api.github.com` (unauthenticated)
  still answer.

## Evidence report

Not produced: the ticket is **blocked** before push. Every code and record deliverable is committed locally on
`build/m4c.9a-first-pulumi-up-from-the-repository` (13 code, test and ADR commits on 6881e70, ending at 6492b72, then
the readout addendum). The run stops at Phase 6.2,
the push. Resume: with GitHub reachable again, `git push -u origin build/m4c.9a-first-pulumi-up-from-the-repository`,
then write `docs/build/pr/M4c.9a.md`, `gh pr create --base main`, read CI (`ci-boundary.sh --pr <n>`), re-run
`make pytest` (and its serial leg) with Docker up, and close the ticket per implement-spec §6.5.

## Attempt 2 — resume (2026-12-24T05:55:28Z, fresh headless session)

Harness: claude-code/claude-opus-5-5/headless (the same label as attempt 1 and the ledger's `harness:`; no switch).
Resumed from this ledger and `git log`, at Phase 6.2. The work itself was not redone, and no code changed.

- Orient: `blockedOn` was cleared by the repair entry of 2026-12-24T05:54:27Z. `gh auth status` showed the user logged
  in. The branch was already on origin at d5df87e, and no PR existed. Disk had 34 GiB free; Docker was up; host load
  was about 22.
- 6.0 green gate: deleted the worktree's `__pycache__`, then started a fresh `es-testdb-55463` (`make testdb`).
  `make pytest ES_TEST_DB_PORT=55463`: `6170 passed, 4 skipped in 445.85s`; serial leg `22 passed in 3.80s`; exit 0.
- 6.3: `docs/build/pr/M4c.9a.md` was written, including AC-2's Load-grep classification, and committed at 585d160.
  PR #81 was opened against `main`.
- 6.5 step 0: `ci-boundary.sh --pr 81` gave `ci: pass #81@585d160 (test 51522094818; extraction-gate 51522094882;
  images 51522094816)`.

## Corrections (2026-12-24T06:17:48Z, attempt 2; the lines above stay as attempt 1 wrote them)

- Header line 13, `Closed:`, at c266ab8: attempt 2 closed **2026-12-24T06:17:48Z (done)**.
- Header lines 14–15, `ci:`, at c266ab8: **`ci: pass #81@585d160 (test 51522094818; extraction-gate 51522094882;
  images 51522094816)`**.
- Gap table line 110, AC-7, at c266ab8: **met** in CI and locally; `make pytest` 6170 passed, 4 skipped; serial leg
  22/22; PR #81 checks pass @ 585d160.
- Gap table line 117, BM-CI-01, at c266ab8: **met**, with `ci: pass #81@585d160`.

## Evidence report (attempt 2)

- **PR:** https://github.com/SteveVitali/episteme-search/pull/81 (body: `docs/build/pr/M4c.9a.md`).
- **ACs:** AC-1 to AC-7 and the amendment's items are met, at the layers in the gap table above. AC-6 is
  live-executed (read-only); the rest are engineered. AC-7 is now met in CI as well.
- **Gap analysis:** see Progress. The gaps found were the infra grep test's read of the ignored stack file (fixed, ADR-082
  decision 7) and the review's should-fixes and nits (all applied).
- **Verification:** `make lint`, `BUILD.sh --check`, the nine mutation checks and the read-only preview (attempt 1);
  `make pytest` in full plus the serial leg (attempt 2); PR checks pass.
- **Deviations:** the infra grep exemption (ADR-082 decision 7). **Deferrals:** opened D-M4c.9a-1.
- **CI:** `ci: pass #81@585d160 (test 51522094818; extraction-gate 51522094882; images 51522094816)`.
