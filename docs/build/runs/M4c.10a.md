# Run ledger — M4c.10a (the drill and rebuild paths pull their images, and M4c.10's other fixable findings)

- **Spec:** `docs/tickets/72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md` (Part 09 §9.1, §9.9, §9.10,
  §9.11, §9.13; REQ-D1-05, -21, -22, -23, -27, REQ-C1-17, -19, REQ-F2-12, REQ-B2-23; Appendix B Q-45, Q-109)
- **Base:** chain tip `build/m4c.10-live-acceptance-after-first-deploy` @ 0cab0c8 (PR #85 merged to `main` as
  cd2f158; the chain tip carries two docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images`, created 2026-12-28T19:01Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's answers at
  GATE DECISIONS 2026-12-28T17:53:24Z and 19:00:33Z as the go-ahead; this worker makes no production mutation (the
  deploy, the install and the drill come after the merge, the orchestrator's, D-M4c.10a-1)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-28T19:09:59Z
- **Closed:** 2026-12-28T20:03:50Z
- **ci:** ci: pass #86@8b62f07 (test 52373142108; images 52373142147)

## Boundary read before the start

- `ci: pass #85@8282644 (images 52352169879; test 52352169865; federation refused 52352169910; outside scan
  52352169910)` (`ci-boundary.sh --ticket M4c.10 --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.10)` under `ext:merge-in-order`; origin/main @
  cd2f158.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.

## Gate status

Copied into the contract's Gate status block in the first commit from GATE DECISIONS 2026-12-28T19:00:33Z (two rows):
the post-merge deploy, RB-10 step 2 on es-vm and ONE RB-5 drill pre-authorized for the orchestrator after the merge
(expires when D-M4c.10a-1 is verified); the write clauses of D-M4c.5a-1 and D-M4c.5b-2 verified at first real use
(the operator's rule-5 choice). The three rows of 17:53:24Z were already copied by the planner.

## Deferrals read

DEFERRALS read first (rows of deliverable 10): D-M4c.10-1, -5, -8, -9, -10 OPEN; D-M4c.6-3 OPEN; D-M4c.5a-1 OPEN
(DEFERRED-AGAIN 2026-12-28); D-M4c.5b-2 PARTIAL (DEFERRED-AGAIN 2026-12-28); D-M4c.3b-2 PARTIAL. Read only:
D-M4c.10-2, -3, -4, -6, -7.

## Deliverable 11 first: the Compose drill test on the base

The base tree (`git archive 0cab0c8`) with images built from it (`es-app:m4c10a-base`, `es-db:m4c10a-base`,
built 2026-12-28T19:01Z to 19:05Z), `ES_COMPOSE_LOG_DRIVER=json-file` (the Mac's Docker has no journald):
`pytest -m compose tests/images/test_drill_compose.py` three consecutive times: 6 passed in 58.96 s (19:06:34Z),
6 passed in 61.51 s (19:07:34Z), 6 passed in 64.60 s (19:08:37Z). OPEN FINDINGS 2026-12-28 (b)'s
`SafetyStoreError` at the gate does not reproduce: environmental, as the finding supposes. The 2026-12-29 nightly
does not exist yet (the clock reads 2026-12-28).

## Requirements

Deliverables 1–11 of the contract (§ In scope). This run does 1–8, 10 and 11 and the offline half of 9. The live drill
and the post-merge reads (9, AC-9) are D-M4c.10a-1's, after the merge, under GATE DECISIONS 2026-12-28T19:00:33Z.

## Acceptance criteria

AC-1 to AC-11 and the universal phase-gate AC, as the contract lists them (layers: AC-1, 3–7 engineered; AC-2, 8, 11
engineered + CI; AC-9 live-executed, deferred; AC-10 n-a).

## Plan

1. `ops/vm/lib/es_host/images.py`, new: `Login` (the one registry login, moved out of `SystemHost.login`), `metadata`,
   `own_registry`, `release_references` (`release.env` by `probe.read_env_file`, both through `digest.pinned`),
   `ensure` (present or pulled), `main`. `ops/vm/bin/es-images` is its entry. `deploy.SystemHost.login` / `.close` /
   `.pull` / `.registry` call it (argv unchanged).
2. `es-stack start` runs `${ES_IMAGES:-/opt/es/host/bin/es-images} "$release"` first; `ES_DOCKER` seam for the test
   (choice: the overridable path, not a text pin; a behavioural test runs the real script under bash).
3. `es_host.drill`: `images` first in `STEPS`; `Drill.images` a required keyword-only field; `main` passes
   `images.ensure(release)`.
4. `ops/ci/deploy.py` `snapshot()` gains `--storage-location REGION`; RB-9 step 4 too.
5. Every Python entry in `ops/vm/bin/` inserts the fixed library path; docstrings drop "PYTHONPATH=…".
6. `es_host.ops_check`: `issuer_folder` (certmagic v0.25.6's rule), `active_certificate`, `certificate_end`; the
   ACME directory from `probe.acme_directory` (new; `acme_staging` uses it).
7. `es.vendors.factory`: `CONFIGURATION_REFUSALS`, `FAULT_REFUSALS`; `es.ops.ops_check._COUNTS` leaves out
   configuration refusals of `failed` jobs.
8. `config/ops.toml` `domain_expires` from RDAP; `dmca_registered` unchanged.
9. Runbooks: RB-2 step 3, RB-4 step 5, RB-5 steps 7 and 8, § Record, its real cold path step 3, RB-9 step 4, RB-10
   step 4 + Verify + Record; `docs/ops-log/README.md`'s `drill` row.
10. ADR-087; `adr-index.sh docs/adr`; DEFERRALS rows; D-M4c.10a-1.

## Test matrix

| AC | Test |
|---|---|
| AC-1 | `tests/unit/test_es_images.py`: absent → one login, pulls by digest, directory gone; present → two lookups, no token, no registry call; mixed; tag / upper-case digest / other registry / other repository refused before any command; another project's registry refused before the token; missing keys; login or pull failure names the reference, no token, directory gone; unreadable token; `main`'s exit codes and one line; `es-stack start` under bash: `es-images` before the first `compose up` on both VMs, its status stops `start`, `stop` never calls it; es-deploy's step 2 through the shared login. `tests/unit/test_es_deploy.py` unchanged and green |
| AC-2 | `tests/unit/test_userstate.py`: `images` first, both orders (after `es-stack`: lookups only; alone: the pull), a failing `images` ends the drill with no compose, a `Drill` without `images` refused; `tests/images/test_drill_compose.py` both paths with its own callable (no login) and the narrowed step assertion; `tests/images/test_deploy_compose.py`; `tests/unit/test_runbooks.py` RB-2/RB-4/RB-5 pins |
| AC-3 | `tests/unit/test_ci_deploy.py` (whole argv); `test_runbooks.py::test_rb_9_step_4_makes_the_predeploy_snapshot_regional` |
| AC-4 | `test_es_images.py::test_every_python_host_entry_inserts_the_fixed_library_path_before_es_host` (fails on the old tree for seven entries) |
| AC-5 | `tests/unit/test_host_ops_check.py`: the folder rule on both live names (+ a port and a user); five fake cases; mutation: the store-wide `min` |
| AC-6 | `test_runbooks.py::test_rb_10_names_the_proxy_reload_and_when_force_is_added` |
| AC-7 | `tests/db/test_ops_check.py::test_a_job_refused_a_client_disabled_by_configuration_is_not_counted_failed`; `tests/unit/test_refusal_codes.py`; `config/ops.toml` |
| AC-8 | `test_runbooks.py::test_rb_5_step_8_loads_the_copy_by_es_restore_and_runs_no_re_ingest`, `::test_rb_5_step_7_records_es_stacks_duration_with_the_pull`; ADR-087 indexed; `make lint`, `make pytest`, `tests/images`, `tests/db` |
| AC-11 | the base run above; the drill test on this branch's images |

No test pins a living record (BM-TEST-01): the pins are code constants, runbook text and frozen captures' names.

## Progress

- 2026-12-28T19:01Z to 19:09Z: base images built; the Compose drill test green three times on the base (above).
- 2026-12-28T19:09:04Z: the RDAP read (below).
- 2026-12-28T19:10Z to 19:21Z: deliverables 1–8 implemented with their tests; `make lint` clean.
- 2026-12-28T19:19Z: mutation checks (below), all five caught.
- 2026-12-28T19:21Z: images rebuilt from this tree (`es-app:m4c10a`, `es-db:m4c10a`); the Compose runs.

## The RDAP read (deliverable 6)

- Bootstrap: `https://data.iana.org/rdap/dns.json` names `https://rdap.identitydigital.services/rdap/` for the TLD of
  `config/brand.toml`'s registrable domain.
- Read: `https://rdap.identitydigital.services/rdap/domain/<config/brand.toml's registrable_domain>` at
  2026-12-28T19:09:04Z. Events: `expiration` 2028-01-07T07:08:23.174Z (`registration` 2026-01-07, `last changed`
  2026-12-23); status includes `renew period`.
- Value written: `domain_expires = "2028-01-07"`. No registrant or contact data kept.

## Mutation checks (each in a copy of the tree, restored after)

| Mutation | Failing tests |
|---|---|
| the `es-images` call removed from `es-stack` | 4: `test_es_stack_start_has_the_images_first_on_both_vms[es-vm, the drill VM]`, `test_a_failed_es_images_stops_es_stack_start_with_its_status[×2]` (+1) |
| the present-check dropped (an unconditional pull) | 4: `test_absent_images_are_pulled…` (the lookups), `test_present_images_read_no_token…`, `test_a_mixed_store_pulls_only_the_missing_image`, `test_userstate.py::test_the_images_step_is_a_lookup_after_es_stack…[after es-stack]` |
| the store-wide certificate `min` restored | 5: `test_the_certificate_end_is_the_active_issuers_never_another_issuers[all five]` |
| `ccnews_client_disabled` removed from the set | 2: `tests/db/test_ops_check.py::test_a_job_refused_a_client_disabled_by_configuration_is_not_counted_failed`, `test_refusal_codes.py::test_every_refusal_code_is_classified_exactly_once` |
| `--storage-location` dropped | 3: `test_ci_deploy.py::test_the_predeploy_snapshot_is_requested_only_when_the_release_adds_migrations[three cases]` |

The bins rule on the base tree: fails for `es-db-roles`, `es-edge` (docstring), `es-gcp-token`, `es-ops-check`,
`es-post-provision-check`, `es-secrets`, `es-snapshot-sweep`; passes on this tree.

## Runbook audit (deliverable 1)

`grep -nE 'compose(@<sha>)? (up|run)|systemctl start es-stack' ops/runbook/*.md`, each place that can be the first start
on a VM whose image store may be empty (the same table as ADR-087 decision 5 and the PR body):

| Place | Verdict | Why |
|---|---|---|
| RB-2 step 3.3 `compose@<sha> up/run` | fixed | `es-images /opt/es/releases/<sha>` first: the previous release's images, absent after a prune |
| RB-4 step 5 `compose up db`, `run migrate` | fixed | before `es-stack` on a disk-swapped or rebuilt VM |
| RB-4 step 7 `systemctl start es-stack` | sound | `es-stack start` runs `es-images` first |
| RB-5 step 7 `systemctl start es-stack`, `es-drill` | sound | both run it first; the drill VM pulls |
| RB-5 real cold path step 3 | fixed | `es-images /opt/es/current` first |
| RB-5 real cold path step 4 `systemctl start es-stack` | sound | as RB-4 step 7 |
| RB-6 step 5, RB-10 step 4, RB-11 `compose up proxy` | sound | the proxy's image is public; es-vm only |
| RB-8 `compose up worker extract api` | sound | es-vm, the running release's images |
| RB-9 step 2 rehearsal "with the new image" | listed | not the applied release's: pulled by `es-images` on a release copy whose `release.env` names the new `ES_DB_DIGEST`, once RB-9 step 1's change has pushed it |
| RB-9 step 9 `compose up api` | sound | after RB-1's deploy on es-vm |
| §9.10 "Rebuild the VM from IaC and a snapshot" | listed (gap) | no runbook; owner REC.1's readiness pass or a later insert |

## Raise-site audit (deliverable 6)

| Site | Code | Verdict |
|---|---|---|
| `es/vendors/factory.py:54` `require_real_client`, the mode | `real_client_refused` | counted |
| `es/vendors/factory.py:56` the missing secret file | `real_client_refused` | counted |
| through it: `es/vendors/client.py:63`, `es/vendors/google.py:114`, `es/llm/evaluation.py:385` | `real_client_refused` | counted |
| `es/monitors/guarded.py:129` the webhook in drill mode | `real_client_refused` | counted (no worker in drill mode) |
| `es/sources/ccnews/client.py:284` the mode refusal re-raised | `ccnews_client_disabled` | excluded |
| `es/sources/ccnews/client.py:286` no contact URL | `ccnews_client_disabled` | excluded |

`ccnews_stalled` (`es.ingest.freshness.read_stall`): no age before the first live path, so it is silent today; once
HUMAN-H19 stamps `ccnews_last_new_path_at`, a client left disabled fires it after 6 h. No new check (ADR-087 decision
10).

## Self-review (fresh context)

One general-purpose sub-agent in a fresh context, given only the contract and the diff: 0 blockers, 3 should-fix, 7
nits. Applied:
- should-fix 1: `VmSources.cert_not_after` now tested (`test_the_vms_source_reads_the_active_issuers_file_only`);
  `HOST_ENV` read at call time.
- should-fix 2: es-deploy's login drift. `SystemHost.login` passes its own `_run` to `Login`, so step 2's 600 s timeout
  and `HostError` form are as before (`test_es_deploy_step_2s_login_runs_through_its_own_run_and_fails_as_a_host_error`).
  ADR-087 decision 1 names the one difference, the directory removed at a failure.
- should-fix 3: the run ledger's RDAP source, audit tables and mutation results (above).
- nits 4–6 and 9: `OSError` is a failure line, not a traceback (`test_a_missing_docker_is_a_failure_line_not_a_traceback`).
  SIGTERM exits through `finally`, `Login.login` closes a previous login first, and the fakes moved to
  `tests/support/images.py`.

Not applied:
- nit 7: the failure line names the full reference. The contract asks for "naming the failing reference", and
  captures are sanitised.
- nit 8: style only.
- nit 10: accepted as the reviewer says.

## Gap table

| item | verdict | layer | evidence |
|---|---|---|---|
| AC-1 shared helper, `es-stack`, `es-drill`, es-deploy unchanged | met | engineered | `test_es_images.py`; `test_es_deploy.py` unchanged, green; mutations 1 and 2 caught |
| AC-2 `images` first, both orders, Compose drill and deploy, runbook pins, audit table | met | engineered (CI at the PR) | `test_userstate.py`; `tests/images` 10 + 10 passed on this tree's images; `test_runbooks.py`; audit above, ADR-087, PR body |
| AC-3 regional predeploy snapshot | met | engineered | `test_ci_deploy.py` whole argv; RB-9 pin; mutation 5 caught |
| AC-4 the fixed library path in every Python host entry | met | engineered | the glob test, red on the old tree for 7 entries |
| AC-5 `cert-days-left` reads the active issuer only | met | engineered | `test_host_ops_check.py` (folder rule on both live names, 5 cases, `VmSources`); mutation 3 caught; `test_edge_alerts.py`'s D-M4c.3b-3 case now writes the VM's `ES_ACME_DIR` (below) |
| AC-6 RB-10 reload step | met | engineered | `test_rb_10_names_the_proxy_reload_and_when_force_is_added` |
| AC-7 `jobs-failed`, `domain_expires`, DMCA accepted | met | engineered | `tests/db/test_ops_check.py` new case; `test_refusal_codes.py`; RDAP read above; ADR-087; mutation 4 caught |
| AC-8 RB-5 step 8 by Q-109, ADR-087, the suites | met (CI at the PR) | engineered | runbook pins; D-M4c.6-3 DONE; `make lint` rc 0; `make pytest` (evidence log); PR checks (`ci:`) |
| AC-9 the live drill and post-merge reads | deferred: D-M4c.10a-1 (V) | live-executed (pending) | after the merge, the deploy and GATE DECISIONS 2026-12-28T19:00:33Z; the orchestrator's |
| AC-10 D-rows flipped or noted | met | n-a | DEFERRALS (D-M4c.10-1, -5, -8, -9, -10, D-M4c.6-3, D-M4c.5a-1, D-M4c.5b-2, D-M4c.3b-2); rule 5 answered by the operator at 2026-12-28T19:00:33Z ("Verify at first real use"), so no stop |
| AC-11 the base run first | met | engineered | 6 passed × 3 on 0cab0c8's images; finding (b) not reproduced |
| universal: verification green | met: `make lint` rc 0; `make pytest` green after reruns (evidence log); `tests/images` and `tests/db` green | engineered | evidence log |
| universal: failing-if-removed tests | met | engineered | test matrix; mutation table |
| universal: ids stamped in the PR | met | n/a | `docs/build/pr/M4c.10a.md` |
| universal: ADRs | met: ADR-087, indexed | n/a | docs/adr |
| op: dates from the clock | met | n/a | this ledger |
| op: PR checks read and recorded | at the PR | n/a | `ci:` line |
| op: protected records only appended | met | n/a | `check-build-memory.sh --staged` |
| op: gate words verbatim; nothing ticked for the operator | met: the two Gate status items carry the operator's words; no HUMAN box ticked | n/a | contract Gate status |
| op: BM-PROD-01 | met: no production mutation; one public RDAP read | n/a | Progress |
| op: size budget ≤ 900 changed lines | exceeded: code ≈ 414 (budget ≈ 250), tests ≈ 625 (≈ 400), with runbooks, ADR and records about 1545 in all. The review fixes (es-deploy through `_run`, `VmSources`, the OSError and SIGTERM paths) and the classification test added most of it. Disclosed in the PR | n/a | `git diff --shortstat` |

## Evidence log

- Base, 0cab0c8's images: `tests/images/test_drill_compose.py` 6 passed × 3 (58.96 s, 61.51 s, 64.60 s).
- `make lint` rc 0 at 2026-12-28T19:52Z (mypy: 774 source files; `tests.lint` clean, `public` included).
- This tree's images (`es-app:m4c10a`, `es-db:m4c10a`, rebuilt after the review fixes), with `ES_COMPOSE_LOG_DRIVER=json-file`:
  - `tests/images/test_prod_compose.py` + `test_drill_compose.py`: 10 passed (73.41 s, 19:33Z).
  - `tests/images/test_deploy_compose.py`: 10 passed (278.99 s, 19:34Z).
- `make pytest ES_TEST_DB_PORT=55471` (19:39Z, load 6 to 13): 5639 passed, 4 skipped, 7 failed, 702 errors.
  - 704 of the failures and errors were `psycopg.OperationalError … server closed the connection unexpectedly` at
    connect time. The server's log showed no restart; this is the known local flake.
  - One failure was this ticket's own: `tests/unit/test_edge_alerts.py::test_cert_days_left_reads_the_certificate_where_the_proxy_keeps_it`.
    It puts a certificate under the production CA's folder and writes no `host.env`, and the new rule then reads the
    staging folder. The test now writes the VM's `ES_ACME_DIR` (production) to its own `host.env`. The assertion is
    unchanged, and the file passes 8 of 8.
  - The 62 files listed under FAILED/ERROR were rerun with `-n 4 --dist loadfile`: 832 passed. The serial leg,
    `tests/pipeline/test_poller.py`, was not reached by `make`; run by hand, 22 passed.
- `make contract`, `make canary` and `make eval-replay-measure` were not run locally. The diff changes no response,
  route, write path, ingest, search or registry load: `es/` gains a SQL filter in the worker's ops-check count and two
  constants. CI runs them on the PR.
- PR #86 checks on 8b62f07: `ci: pass #86@8b62f07 (test 52373142108; images 52373142147)`.

## Evidence report

PR #86 (https://github.com/SteveVitali/episteme-search/pull/86), `ci: pass #86@8b62f07`.

| AC | Required layer | Achieved | Status | Evidence |
|---|---|---|---|---|
| AC-1 | engineered | engineered | met | `tests/unit/test_es_images.py`; `test_es_deploy.py` unchanged and green; mutations 1–2 |
| AC-2 | engineered, CI | engineered, CI | met | `test_userstate.py`; `tests/images` drill, prod and deploy green on this tree's images; CI `images` pass; runbook pins; audit table |
| AC-3 | engineered | engineered | met | whole argv pinned; RB-9 pin; mutation 5 |
| AC-4 | engineered | engineered | met | the glob test (red on the old tree for 7 entries) |
| AC-5 | engineered | engineered | met | folder rule, 5 cases, `VmSources`; mutation 3 |
| AC-6 | engineered | engineered | met | RB-10 pin |
| AC-7 | engineered | engineered | met | DB case, classification test, RDAP date 2028-01-07, ADR-087; mutation 4 |
| AC-8 | engineered, CI | engineered, CI | met | runbook pins, D-M4c.6-3 DONE, ADR-087 indexed, `make lint`, `make pytest`, CI `test` pass |
| AC-9 | live-executed | engineered | met-engineered(D-M4c.10a-1) | post-merge deploy, RB-10 step 2 and one RB-5 drill under GATE DECISIONS 2026-12-28T19:00:33Z |
| AC-10 | n-a | n-a | met | DEFERRALS flips and notes; rule 5 answered by the operator |
| AC-11 | engineered, CI | engineered | met | base run 6 passed × 3 |
| universal | — | — | met | gap table |

The gap analysis found these after the first implementation:
- The fresh-context review raised three should-fix items, all closed (Self-review).
- The full run caught one test of this ticket's own: `test_edge_alerts.py`'s D-M4c.3b-3 case. It now names its CA as
  the VM does.

Verification: `make lint` rc 0; `make pytest` green after the known connect-time flake (62 files rerun, 832 passed; the
serial leg 22 passed); `tests/images` 10 + 10; base drill test 6 × 3. Not run locally: `make contract`, `canary`,
`eval-replay-measure`. No response, route or write path changed; CI ran its own set.

Deviations: the size budget was exceeded (about 1545 changed lines against 900). This is disclosed in the PR.

Deferred: AC-9 is D-M4c.10a-1 (V), for the orchestrator after the merge. The DEFERRALS changes:
- DONE: D-M4c.10-5, D-M4c.6-3.
- PARTIAL: D-M4c.10-1, -8, -9, -10.
- Notes added: D-M4c.5a-1 and D-M4c.5b-2 (the write parts at first real use), D-M4c.3b-2.

Production: none by this worker. One public RDAP read.
