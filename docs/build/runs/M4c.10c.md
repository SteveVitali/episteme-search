# Run ledger — M4c.10c (the nightly jobs' root causes, the operator's plan command, and the drill VM's timers)

- **Spec:** `docs/tickets/72c_M4c.10c__the-nightly-jobs-the-plan-command-and-the-drill-timers.md` (Part 03 §3.11.1,
  §3.11.2, Part 08 §8.3, §8.12, Part 09 §9.3, §9.9, §9.10, §9.12, Part 10 §10.5, §10.13, Part 11 §11.4.3, §11.6;
  Appendix B Q-111)
- **Base:** chain tip `build/m4c.10b-the-production-outlet-registry-load` @ 182ed35 (PR #87 merged to `main`; the tip
  carries docs-only commits after the merge: the insert, the gate answers, the H19 record). The PR targets `main`.
- **Branch:** `build/m4c.10c-the-nightly-jobs-the-plan-command-and-the-drill-timers`
- **Config:** implement-spec full; the go is GATE DECISIONS 2026-12-30T07:30:30Z (copied into the contract's Gate
  status by the planner); this worker makes no production mutation (the contract's Production clause); the one
  pre-authorised `workflow_dispatch` of `nightly` (GATE DECISIONS 2026-12-30T07:46:22Z) is the orchestrator's, after the
  merge, not this worker's
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-30T08:00:51Z

## Boundary read before the start

- `ci: pass #87@d80d694 (test 52496826788; images 52496826731; eval-replay 52496827019)` (`ci-boundary.sh --ticket
  M4c.10b --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4…M4c.10b)` under `ext:merge-in-order`; origin/main @
  edec59b.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- `check-build-memory.sh .`: two violations, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory) and the
  ADR index stale against the planner's new ADR-089 file (regenerated in this run); 93 warnings, the contract's cited
  ids' `reqindex` notes among them (it cites, never stamps).
- The machine is shared and low on disk (16 GiB free at the start). The orchestrator's limits, agreed: one Docker-heavy
  step at a time, `df` before each image build (none started below 12 GiB), only this run's containers, volumes and
  images removed, no blanket prune; no test dropped or loosened for disk.

## Gate status

The contract's Gate status block already holds the insert's go, copied by the planner from GATE DECISIONS
2026-12-30T07:30:30Z. No box ticked by this worker.

## Deferrals read

DEFERRALS read first. No OPEN row is this ticket's to close: D-M1.4-1, D-M4c.3a-1 and D-M4c.4b-1 need the `nightly`
jobs green on `main`, which no ticket can show (they move to D-M4c.10c-1, notes appended). D-M4c.10a-1 (PARTIAL) keeps
its `storageLocations` clause (no migration here) and gains the note that no RB-5 drill runs before D-M4c.10c-2.
D-M4c.10b-1 is the backfill's, untouched.

## Requirements

None owned and none changed (Q-111). Cited, not stamped: REQ-C2-04, REQ-D1-15, REQ-D1-24, REQ-D1-16, REQ-D1-19,
REQ-D1-22, REQ-D1-23, REQ-D3-25, REQ-E1-09, REQ-E1-10.

## Acceptance criteria

AC-1 the drill test's root cause (engineered; CI in D-M4c.10c-1) · AC-2 the deploy test's (engineered; CI in
D-M4c.10c-1) · AC-3 the unclosed socket (engineered; CI in D-M4c.10c-1) · AC-4 `account plan` (engineered) · AC-5 the
four gated timers, the pin converted, RB-5 (engineered) · AC-6 ADR-089, the suites and CI (engineered, CI) · AC-7
D-M4c.10c-1 and -2 opened, four notes (live-executed, deferred) · the universal phase-gate AC.

## Plan

1. Reproduce each of the three failures of run 52224716014 on Linux semantics (named volumes; the uids 1001, 10001,
   0), then fix each where its defect is: the product's directory store (D1), the test harness's scratch host (D2),
   the test callers of `client_from_env` (D3).
2. `es/ops/accounts.py` `account_plan`; `es/ops/admin.py` parser and dispatch (D4).
3. The two timer pairs gated on `/etc/es/drill`; `install.sh`'s header; RB-5 steps 1 and 3 and § Record (D5); the
   sweep pin converted in its own commit first.
4. ADR-089 (the planner's file, completed), the index, the records (D6, D8).

## Test matrix

| Behaviour | Test |
|---|---|
| D1 a stored object takes a plain file's mode (022 → 0644, 002 → 0664, 077 → 0600), no temp file left | `tests/unit/test_userstate.py::test_a_stored_object_has_a_plain_file_s_mode_so_another_uid_with_the_grant_reads_it` |
| D2 off the VM the proxy dir is 0711, the others 0700; as root 0700; `install.sh --check` clean both ways; install.sh still 0700 | `tests/unit/test_scratch_host.py` (4) |
| D2 the deploy module on the helper | `tests/images/test_deploy_compose.py` (10, local) |
| D3 every response closed on four read paths, exact response and backoff counts, closed client leaves no socket | `tests/pipeline/test_client.py::test_a_ranged_read_closes_every_response…` (4 paths), `…materialize…` |
| D3 a client left open leaves one socket for the collector, every path | `…left_open_after_a_read…` (4 paths) |
| D3 the known-item helper closes its client | `…known_item_helper_closes…` |
| D3 every `client_from_env` caller in `tests/` and `eval/` is closed (`with`, or bound then `with` later in the same function; attribute calls too) and the check's own cases | `…every_caller_of_client_from_env…`, `…caller_check_refuses…` |
| D4 `account plan`: by id and login, bench and back, one audit row each, no login in old/new; unknown plan, ambiguous login, empty reason refused writing nothing; same plan no-op exit 0; `--reason` required; suspended moved and stays suspended; a concurrent change refused; the next request reads the new plan (EP-15), counters and rate state carried over | `tests/db/test_es_admin_commands.py` (harness row + 7 tests, as `es_api`) |
| D5 four gated timers and services; the reboot service's two conditions; no other timer gated; the header names the four | `tests/unit/test_vm_install.py` |
| D5 the sweep pin converted (only the drill marker; no release-state reference) | `tests/unit/test_snapshot_sweep.py` |
| D5 RB-5 step 1 `--type pd-balanced` both paths; step 3 names four timers | `tests/unit/test_runbooks.py` (2) |

## Progress

- 08:00Z orient; the failed run's log saved outside the repository and split by job (no address or secret committed).
- D1, D2 reproduced and fixed (below); D3 probed on loopback; D4, D5 built with their tests; mutation checks; local
  Compose; `make lint`; `make pytest`; a fresh-context review, its should-fix items applied (the caller check widened
  to attribute calls and the same function's later `with`, with its own cases; exact backoff counts; the left-open
  test over every path; the docstring bullet order; line reflows).
- No production act: no SSH, no `es-admin` against production, no `deploy.yml`, no `workflow_dispatch`, no `compose`
  on es-vm, no bucket or snapshot act.

## Reproductions (Linux semantics, named volumes, on Docker Desktop's VM)

- **D1** (`es-app` built at 182ed35; volume `m10c-store`, root 0777 as uid 0, as the harness makes its bucket):
  - before: as uid 1001, `es_host.userstate.DirectoryStore.put` → object `0o600`, uid 1001 (umask 022, dir 0755); as
    uid 10001, `es.shell.safety.DirectoryStore.get` → `SafetyStoreError get userstate/manifests/000000000001.json:
    PermissionError`; `list` names it.
  - after (the worktree's `ops/vm/lib` mounted): the next object `0o644`, uid 1001; uid 10001 reads its bytes; the old
    object stays unreadable.
  - unit: the [022] and [002] cases fail on HEAD's `userstate.py`, pass on the fix.
- **D2** (pinned `caddy:2.11.9@sha256:4851e54a…`, `--user 0 --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt
  no-new-privileges:true --read-only`, the directory mounted read-only at `/etc/caddy` from a volume subpath):
  - dir 0700 uid 1001, Caddyfile 0644: `cat` → Permission denied; `caddy validate` → `reading config from file: open
    /etc/caddy/Caddyfile: permission denied` (CI's line).
  - dir 0711 uid 1001: both read the file (`validate` fails later at TLS provisioning, not at the read).
  - dir 0700 uid 0 (the VM's case): read, no capability needed.
  - The CI log: the planted lines (step 1 passed with no line; F2, F4, F5, F6, F8) set apart; the 9 failures and 1
    error all follow from the proxy's restart loop; it came up at 04:42:19Z, a minute after its last denial at
    04:41:19Z, after F6's `finally` chmod 0755 (ADR-089 §2).
- **D3** (a loopback probe under `-X dev`): an unclosed client leaves one `unclosed <socket.socket` on the plain, 503,
  cut and timeout paths; a closed one leaves none. The product paths close every response they abandon;
  `eval/es_eval/replay.py` already used `with client`. The network run was not made: `ES_CCNEWS_CONTACT_URL` provided:
  no (D-M4c.10c-1 carries it).
- Checked against the tip: `git diff 6702bb8..HEAD` changes none of the files the three causes sit in (ADR-089
  Context). Deploy runs 51980005350, 52379466329, 52501099475 read `success` (production's proxy reads its root-owned
  0700 directory).

## Mutation checks (each restored with `cp`; the failing test named)

| # | Mutation | Caught by |
|---|---|---|
| 1 | the store's mode reverted (HEAD's `userstate.py`) | `test_userstate.py::…plain_file_s_mode…[022]`, `[002]` |
| 2 | the scratch helper's chmod removed | `test_scratch_host.py::test_off_the_vm_the_proxy_directory_admits_a_non_owner…` |
| 3a | `materialized_articles` without `with` | `…known_item_helper_closes…`, `…every_caller_of_client_from_env…` |
| 3b | HEAD's `known_item.py` and `test_materialize.py` (rerun after the review's widening) | the same two |
| 3c | `_send` not closing a retried response | `…ranged_read…[a 503 then the 206]`, `…materialize…` |
| 4 | `account plan`'s unknown-plan check removed | `test_account_plan_refuses_an_unknown_plan_and_an_ambiguous_login_writing_nothing` |
| 5 | the same-plan no-op removed (an audit row written) | `test_account_plan_to_the_plan_it_has_writes_nothing_and_exits_0` |
| 6 | `es-reboot-window.timer`'s condition removed | `test_vm_install.py::test_the_four_gated_timers…[es-reboot-window.timer]` |
| 7 | RB-5 step 1's `--type` removed | `test_rb_5_step_1_makes_both_drill_disks_pd_balanced_as_es_data_is` |
| 8 | an extra `Condition` in `es-snapshot-sweep.service` | `test_snapshot_sweep.py` (the converted pin) |

## Local Compose (images rebuilt after the last `es/ops` edit; `ES_COMPOSE_LOG_DRIVER=local`; Docker Desktop)

- `tests/images/test_prod_compose.py` + `test_drill_compose.py`: 10 passed in 71.65 s (08:17:03Z–08:18:16Z).
- `tests/images/test_deploy_compose.py` (the whole module): 10 passed in 277.93 s (to 08:23:04Z; §11.6's ≤ 15 min).
- Mutation 8 ran for a few seconds while the deploy module ran; it touches a unit file the module does not read, and
  the module passed 10 of 10.
- The other `tests/images` modules were not run locally: this diff touches no image, Dockerfile or Compose file they
  read; the PR's `images` check runs them.

## Self-review (fresh context)

No blocker. Should-fix applied: the caller check (attribute calls; the `with` in the same function after the binding;
its own positive and negative cases); exact backoff counts per fault; the ADR's "every path" claim made true by
running the left-open test over all four paths; the pin conversion in its own commit (2268041). Nits applied: the
docstring bullet order, RB-05's and the ADR's long lines. Kept: the converted pin reads `in ([], DRILL_ONLY)`, so its
own commit is green before the units change; the unit tests then pin the gate itself.

## Gap table

| item | verdict | layer | evidence |
|---|---|---|---|
| D1 / AC-1 the store's object mode | met (CI in D-M4c.10c-1) | engineered | reproduction; `test_userstate.py`; drill + prod Compose 10 passed; mutation 1 |
| D2 / AC-2 the scratch host's proxy dir; planted lines apart | met (CI in D-M4c.10c-1) | engineered | reproduction; `test_scratch_host.py`; deploy module 10/10 in 277.93 s; `install.sh`, `compose.prod.yaml` unchanged; mutation 2 |
| D3 / AC-3 the unclosed socket: the callers' | met (CI in D-M4c.10c-1) | engineered | loopback tests; mutations 3a–3c; no warning filtered |
| D4 / AC-4 `account plan` | met | engineered | DB tests as `es_api`; mutations 4, 5 |
| D5 / AC-5 four gated timers; pin converted; RB-5 | met | engineered | unit pins; mutations 6–8; pin commit 2268041 |
| D6 / AC-6 ADR-089 indexed; suites | met (CI at the PR) | engineered, CI | `adr-index.sh docs/adr`; `make lint`; `make pytest` (below); `ci:` line |
| D7 no other change | met | n/a | the diff: no `nightly.yml`, `minutes.py`, `compose.prod.yaml`, `install.sh` mode, gate logic or retry change |
| D8 / AC-7 the live parts | met-engineered(D-M4c.10c-1, D-M4c.10c-2) | live-executed (deferred) | rows opened; notes on D-M1.4-1, D-M4c.3a-1, D-M4c.4b-1, D-M4c.10a-1 |
| universal: failing-if-removed tests | met | engineered | mutation table |
| universal: requirement ids | met: cited, none owned, not stamped | n/a | PR body |
| op: BM-CLOCK-01 | met | n/a | `date -u` at each write |
| op: BM-CI-01 / BM-STATUS-01 | at the PR | n/a | `ci:` line |
| op: BM-GATE-05…09 | met: nothing ticked for the operator | n/a | Gate status |
| op: BM-PROD-01 | met: no production act | n/a | Progress |
| op: BM-TEST-01 | met: the pin converted in its own commit, nothing relaxed | n/a | 2268041 |
| op: BM-HARNESS-01 | met | n/a | header |
| op: BM-HIST-01 | met | n/a | `check-build-memory.sh --staged` |
| op: BM-DIGEST-01 | met at the stop | n/a | digest |
| op: size budget ≤ 900 changed lines | exceeded slightly: about 915 before records (code ≈ 115, tests ≈ 580, ADR ≈ 220); the review's caller-check cases and the four-path parametrisation added most of the excess | n/a | `git diff --shortstat` |

## Evidence log

- Test server: `make testdb ES_TEST_DB_PORT=55461` (PostgreSQL 18.7, pgvector 0.8.7).
- `make lint`: clean after the review fixes (ruff, format, mypy over 779 files, `tests.lint` with `public`).
- `tests/pipeline/test_client.py`: 24 passed after the review fixes. Unit set (`test_runbooks`, `test_vm_install`,
  `test_snapshot_sweep`, `test_userstate`, `test_scratch_host`): 124 passed, 2 skipped. `tests/db/test_es_admin_commands.py`:
  66 passed.
- `make pytest ES_TEST_DB_PORT=55461` (parallel leg, `__pycache__` cleared first): 26 failed, 5583 passed, 4 skipped,
  806 errors in 190.72 s. 831 of them are `psycopg.OperationalError … server closed the connection unexpectedly` at
  connect, with no restart in the server's log (the shared machine under load). The 76 files concerned, rerun with
  `-n 4 --dist loadfile`: 1150 passed, 1 failed: `tests/db/test_ops_check.py::test_renewal_dates`, which fails the same
  way at the base 182ed35 (a detached worktree, removed after). It is calendar-dependent and untouched by this diff
  (OPEN FINDINGS 2026-12-30).
- The serial leg (`PYTEST_ALONE`, `tests/pipeline/test_poller.py`): 22 passed.
- `make contract`, `make canary`, eval-replay: not run. The diff changes no response, route, search or eval path; CI
  runs what it runs.
- PR #88 checks on 7b1b082 (read 2026-12-30T08:53:43Z, `ci-boundary.sh --pr 88`): `ci: fail #88@7b1b082 (test 52714706785;
  images 52714706792)`. Each job has one failure and it is the same test,
  `tests/db/test_ops_check.py::test_renewal_dates` (`AssertionError: {'dmca': datetime.date(2024, 2, 29), 'domain':
  datetime.date(2027, 1, 14)}`). `test`: 1 failed, 6418 passed, 3 skipped. `images`: the migrate and schema step
  passed 40, and the db step had 1 failed, 1743 passed, 1 skipped.
- **The red is inherited, not caused here.** The diff touches neither `tests/db/test_ops_check.py`, nor
  `es/ops/ops_check.py`, nor `es/config/ops.py`. The same test fails at the base 182ed35 run locally on 2026-12-30.
  The base PR's head read green (`ci: pass #87@d80d694`), but that read was made on 2026-12-29, the day before the
  failure begins.
- **Why the failure depends on the date.** `OpsConfig.dmca_expires` (`es/config/ops.py`) ends a 29 February
  registration on 28 February, three years on. The test sets `dmca_at = today.replace(year=today.year - 3)` and
  expects `dmca_at + 61 days` to leave 61 days. When that date range includes 29 Feb 2024, the registration is
  2024-02-29 and its expiry is 2027-02-28, which is 60 days from today, so the case alerts. Recomputed by the
  product's rule, every day from 2026-12-30 to 2027-02-28 reads red: on every branch and on `main`.
- Not fixed here: the rule is "a red it inherited is reported as blocked, never silently fixed or relaxed here". The
  contract also limits changes to its deliverables. Recorded in OPEN FINDINGS 2026-12-30 for the operator to decide.

## Evidence report

PR #88 (https://github.com/SteveVitali/episteme-search/pull/88), `ci: fail #88@7b1b082`, red inherited from the base
on today's date (above).

| AC | Required layer | Achieved | Status | Evidence |
|---|---|---|---|---|
| AC-1 | engineered | engineered | met (CI in D-M4c.10c-1) | reproduction; `test_userstate.py`; local Compose 10 passed |
| AC-2 | engineered | engineered | met (CI in D-M4c.10c-1) | reproduction; `test_scratch_host.py`; deploy module 10/10 in 277.93 s |
| AC-3 | engineered | engineered | met (CI in D-M4c.10c-1) | loopback tests; the callers' check; mutations 3a–3c |
| AC-4 | engineered | engineered | met | DB tests as `es_api`; mutations 4, 5 |
| AC-5 | engineered | engineered | met | unit pins; mutations 6–8; 2268041 |
| AC-6 | engineered, CI | engineered | **not met at CI**: `test` and `images` red only on the inherited `test_renewal_dates`; every other test green | `ci:` line above |
| AC-7 | live-executed | engineered | met-engineered(D-M4c.10c-1, D-M4c.10c-2) | rows opened; four notes |
| universal | agentic | — | met but for AC-6's CI clause | gap table |

- **Blocked:** 2026-12-30T08:59:26Z
- **ci:** fail #88@7b1b082 (test 52714706785; images 52714706792)
- **blockedOn:** CI fail on #88 (test)

## Close (orchestrator, 2026-12-30T09:16:20Z)

- The inherited red was repaired on this PR in 07ab6d9, test only: `test_renewal_dates` runs on a fixed clock
  (2027-06-15). Every case is kept, and the product's 29 February rule is unchanged. 23 of 23 in the file passed locally.
- **ci:** pass #88@e13051c (test 52717713674; images 52717713574), read with `ci-boundary.sh --pr 88`. This supersedes the
  `fail #88@7b1b082` lines above. AC-6 is met at CI.
- **blockedOn:** cleared. Open after the merge: D-M4c.10c-1 and D-M4c.10c-2.
- Harness of the build: claude-code/claude-opus-5-5/headless. Harness of this close: claude-code/claude-opus-5-6/orchestrator.
