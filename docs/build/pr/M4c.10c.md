# M4c.10c: the nightly jobs' three root causes, `es-admin account plan`, and the drill VM's timers

Implements `docs/tickets/72c_M4c.10c__the-nightly-jobs-the-plan-command-and-the-drill-timers.md` (a run-time insert,
row 72c, after M4c.10b and before HUMAN-H19). Spec: Part 03 §3.11.1, §3.11.2, Part 08 §8.3, §8.12, Part 09 §9.3,
§9.9, §9.10, §9.12, Part 10 §10.13, Part 11 §11.6, as Q-111 (v1.10, applied by the planner) amends them. Decision
record: ADR-089.

Base: `main`. The branch carries the chain tip's docs-only commits after the last merge (the insert, the gate answers,
the H19 record).

- **Requirement ids:** none owned and none changed (Q-111). Cited, not stamped: REQ-C2-04, REQ-D1-15, REQ-D1-24,
  REQ-D1-16, REQ-D1-19, REQ-D1-22, REQ-D1-23, REQ-D3-25, REQ-E1-09, REQ-E1-10.
- **DEFERRALS:** opened D-M4c.10c-1 (V: the `compose`, `deploy` and `nightly` jobs green on `main` after the merge) and
  D-M4c.10c-2 (V: one `deploy.yml` deploy and RB-10 step 2, not before HUMAN-H19's backfill has ended). Notes appended
  to D-M1.4-1, D-M4c.3a-1, D-M4c.4b-1 (they move to D-M4c.10c-1) and D-M4c.10a-1 (no RB-5 drill before D-M4c.10c-2).
  None closed.
- **Production:** none in this PR. No SSH, no `es-admin` against production, no `deploy.yml`, no `workflow_dispatch`,
  no `compose` on es-vm. es-vm was not touched while the backfill runs.

## Summary

Run 52224716014 (2026-12-28) was the only real run of the `nightly` workflow's `compose`, `deploy` and `nightly` jobs,
and all three failed. Docker Desktop could not show the first two: both are Linux permission checks against a uid that
is not the file's owner. Both were reproduced on named volumes with the failing run's uids.

- **`compose` (the drill test's 6 failures): the product's directory store.** `es_host.userstate.DirectoryStore.put`
  made each object with `mkstemp` (0600, the writer's). `migrate` runs as uid 10001 and could not read the manifest
  that the test process (uid 1001) had dumped, so the gate failed with `SafetyStoreError`. Objects now take a plain
  file's mode (0666 less the umask), still create-only. The store's root directory is the access control, as a
  bucket's grant is. This is a product path too (`ES_BACKUP_DIR`).
- **`deploy` (9 failures and 1 error): the test harness's scratch host.** `install.sh` makes `var/lib/es/proxy` 0700.
  On es-vm that directory is root's and the proxy's uid 0 owns it. In the test it is the runner's, and a uid-0 proxy
  with `cap_drop: ALL` has no DAC override, so Caddy looped on `open /etc/caddy/Caddyfile: permission denied`. Every
  real failure follows from that one. The planted `deploy.failed` lines (step 1, F2, F4, F5, F6, F8) are listed apart
  in ADR-089 §2. Off the VM only, `tests/support/scratch_host.py` opens the directory to 0711. `install.sh` and
  `compose.prod.yaml` are unchanged.
- **`nightly` (the unclosed socket): the test callers.** `test_known_item.py:38` dropped an open `client_from_env()`
  client. Loopback tests show that every product read path closes the responses it abandons. They also show that a
  client left open leaves exactly one socket for the collector on each of four paths. The callers now close their
  clients (`with`). An `ast` check pins every `client_from_env` caller in `tests/` and `eval/`. No warning is filtered.
- **`es-admin account plan <acc_id or login> <plan> --reason <text>`** (§8.12 as Q-111 amends it):
  - it refuses a plan `config/quotas.toml` does not define, writing nothing;
  - the change is one guarded update and one `account.plan` audit row (old plan, new plan and reason; no login);
  - the plan it already has is a no-op that exits 0;
  - a suspended account can be moved and stays suspended;
  - a concurrent change is refused;
  - the next request reads the new plan with no restart; the day's counters and the rate state carry over;
  - there is no safety record, since §3.11.1's records only restrict.
- **The drill VM's timers.** `es-snapshot-sweep` and `es-reboot-window` (timers and services) now carry
  `ConditionPathExists=!/etc/es/drill`, as the dump and ops-check units do. A drill VM runs as `es-vm@`: its sweep
  would delete production's old `predeploy-*` snapshots, and the reboot window could cut a drill. es-vm has no marker
  and is unchanged. `test_snapshot_sweep.py`'s pin was converted in its own commit (2268041), not relaxed.
- **RB-5:** step 1's drill disk is `pd-balanced`, as `es-data` is, on both paths. Step 3 names the four timers.

## Acceptance criteria → evidence

| AC | Layer | Status | Evidence |
|---|---|---|---|
| AC-1 | engineered | met (CI in D-M4c.10c-1) | reproduction (run ledger); `test_userstate.py` fails on the old code; drill + prod Compose 10 passed locally |
| AC-2 | engineered | met (CI in D-M4c.10c-1) | reproduction with the pinned Caddy and the proxy's flags; `test_scratch_host.py`; deploy module 10/10 in 277.93 s |
| AC-3 | engineered | met (CI in D-M4c.10c-1) | `tests/pipeline/test_client.py` loopback tests and the callers' check; mutations |
| AC-4 | engineered | met | `tests/db/test_es_admin_commands.py` as `es_api` (harness row + 7 tests, EP-15 reads the new plan) |
| AC-5 | engineered | met | `test_vm_install.py`, the converted `test_snapshot_sweep.py`, `test_runbooks.py` |
| AC-6 | engineered, CI | met at the PR's checks | ADR-089 indexed; `make lint`; `make pytest` (run ledger); `test` and `images` checks |
| AC-7 | live-executed | met-engineered(D-M4c.10c-1, D-M4c.10c-2) | rows opened; four notes |

## Verification

- `make lint` clean (ruff, format, mypy over 779 files, the lint harness with `public`).
- `make pytest` locally: the parallel leg dropped many DB connections on the shared machine. A rerun of the 76 files
  concerned gave 1150 passed and 1 failed: `tests/db/test_ops_check.py::test_renewal_dates`. It fails the same way at
  the base 182ed35 and is calendar-dependent (a 29 February registration read in a non-leap year), so it was left as
  is (OPEN FINDINGS). The serial leg passed (22).
- Local Compose on Docker Desktop: drill + prod 10 passed in 71.65 s; the deploy module 10 passed in 277.93 s.
- Mutation checks: ten, each caught by a named test (run ledger).
- Not run: `make contract`, `make canary` and eval-replay. No response, route, search or eval path changed.

## Size

About 915 changed lines before records, against the contract's 900: code ≈ 115, tests ≈ 580, ADR ≈ 220. The review's
caller-check cases and the four-path parametrisation account for the excess.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
