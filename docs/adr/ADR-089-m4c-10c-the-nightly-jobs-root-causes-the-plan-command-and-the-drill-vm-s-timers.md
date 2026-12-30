# ADR-089: M4c.10c: the nightly jobs' root causes, the plan command and the drill VM's timers

- **Status:** Accepted
- **Date:** 2026-12-30
- **Ticket:** M4c.10c
- **Requirement ids:** none owned and none changed (Q-111); cited REQ-C2-04 (D-M1.4-1), REQ-D1-15 and REQ-D1-24
  (D-M4c.3a-1), REQ-D1-16 and REQ-D1-19 (D-M4c.4b-1), REQ-D1-22 and REQ-D1-23 (the drill), REQ-D3-25 (the benchmark
  that needs `bench`), REQ-E1-09 and REQ-E1-10 (§11.6)
- **Spec:** Part 03 §3.11.1 (the store port; "They only restrict"), §3.11.2 (the gate, steps 2 and 5); Part 08 §8.3,
  §8.12 (the `account plan` row, Q-111); Part 09 §9.3, §9.9 (es-deploy steps 6 and 8), §9.10 (the drill paragraph as
  Q-111 amends it), §9.12; Part 10 §10.5, §10.13; Part 11 §11.4.3, §11.6; Appendix B Q-111
- **Amends by addition (none edited):** ADR-074 (the Compose test's host files off the VM: the proxy's directory too),
  ADR-077 (es-deploy's Compose test: the scratch root's proxy directory entered off the VM; `install.sh`'s 0700 kept),
  ADR-079 (the directory store's objects are a plain file's mode), ADR-080 (the drill VM's install: four timers gated,
  not two), ADR-070 (the account commands gain `account plan`). ADR-049 is not amended: no product read path leaked.

## Context

Run 52224716014 (2026-12-28, `main` @ 6702bb8) is the first and only real run of the `nightly` workflow's `compose`,
`edge` and `deploy` jobs: every later scheduled run ran only `minutes`, because the throttle (`ops/ci/minutes.py`,
§11.6) skipped the rest (OPEN FINDINGS 2026-12-30, the correction). `edge` passed; `compose` (job 161500740937),
`deploy` (161500740922) and `nightly` (161500740867) failed. D-M1.4-1, D-M4c.3a-1 and D-M4c.4b-1 need those jobs
green. Separately, §10.13's benchmark needs the operator's account on plan `bench` and back on `free`, and §8.3 set a
plan only at `account create` (OPEN FINDINGS 2026-12-24). And the drill VM started `es-snapshot-sweep.timer` and
`es-reboot-window.timer` as `es-vm@`, while RB-5 step 1 made a `pd-standard` drill disk (OPEN FINDINGS 2026-12-28, the
D-M4c.10a-1 drill). The operator gave the go for this insert at GATE DECISIONS 2026-12-30T07:30:30Z.

Each root cause below was checked against the tip: `git diff 6702bb8..HEAD` (34 commits, M4c.10a and M4c.10b) changes
none of `ops/vm/lib/es_host/userstate.py`, `es/shell/safety.py`, `es/ops/restore_gate.py`, `ops/vm/install.sh`,
`ops/vm/lib/es_host/deploy.py`, `tests/images/test_deploy_compose.py`, `es/sources/ccnews/{client,reader,locator}.py`
or `tests/support/known_item.py`; it adds the drill's `images` step to `tests/images/test_drill_compose.py` (ADR-087)
and `ES_CCNEWS_CONTACT_URL` to the api in `compose.prod.yaml` (ADR-088), neither of which bears on these failures.

**Why Docker Desktop could not show the first two.** Both are Linux permission checks against a uid that is not the
file's owner. Docker Desktop's file sharing of a macOS directory into its VM does not enforce the owner-only modes the
way a Linux filesystem does, so M4c.10a's runs (6 of 6, three times) and M4c.4b's (10 of 10) passed locally. Each
reproduction below therefore ran in a named volume, a Linux filesystem inside the Docker VM, with the uids of the
failing run (the runner's 1001, the app image's 10001, the proxy's 0).

## Decision

### 1. `compose`: the user-state store's objects are a plain file's mode (the product's directory store)

- **Evidence.** Both drill paths fail at `gate` with `migrate_and_gate: gate: failed: get
  userstate/manifests/000000000001.json: SafetyStoreError`. The other two tests per path follow: the api never
  starts, so `gate` reads `closed`, not `open`, and only `db` ran. `test_prod_compose.py`'s 4 passed ("6 failed, 4
  passed in 77.82s").
- **The lead, confirmed.** `es_host.userstate.DirectoryStore.put` created each object through `tempfile.mkstemp`:
  mode 0600, owned by the writer. The drill test's `dump` runs in the test process (the runner's uid 1001); `migrate`
  runs as the app image's uid 10001. The gate lists the store, and reads a manifest's body only on a restored database
  (§3.11.2 step 5): the drill does, the deploy test's gate never does. `es.shell.safety.DirectoryStore.get` raised
  `get …: PermissionError`, and `restore_gate._read` re-wrapped it as `get …: SafetyStoreError`.
- **The reproduction** (`es-app` built at 182ed35, named volume `m10c-store`, its root made 0777 by uid 0 as the
  harness makes its bucket): as uid 1001, `es_host.userstate.DirectoryStore('/s').put('userstate/manifests/
  000000000001.json', …)` left the object `0o600`, uid 1001 (umask 022; its directory 0755). As uid 10001,
  `es.shell.safety.DirectoryStore('/s').get(…)` raised `SafetyStoreError get userstate/manifests/000000000001.json:
  PermissionError`, while `list('userstate/')` named it. After the fix (the worktree's `ops/vm/lib` mounted over the
  image's), the next object was `0o644`, uid 1001, and uid 10001 read its bytes; the old object stayed unreadable.
- **The cause and the fix.** The defect is in the store, which stands in for the backup bucket, where every reader with
  the grant reads every object (§3.11.1, §9.1). `put` now creates the object with `os.open(…, O_CREAT | O_EXCL,
  0o666)`, so the umask applies as it does to a plain file (0644 under the usual 022), under a `.put-<16 hex>` name,
  then links it to its name. The create-only rule (the `os.link`, `FileExistsError` on an existing name) is unchanged.
  **The store's root directory, not each object, is the access control**: the store holds the user-state copy
  (accounts, monitors' query text; I-9), and whoever can enter its root reads it, as whoever holds the bucket's grant
  does. This is not only the harness's: `ES_BACKUP_DIR` makes this store a product path on a VM, where root-written
  0600 objects would fail `migrate`'s uid the same way.
- **Not changed.** `es.shell.safety.DirectoryStore` (the api writes its records as 10001 and only processes of that uid
  read them; the host-side tests only list them), the real `Bucket` and the Google store, the drill test's assertions.
- **Not taken: the gate's message.** `restore_gate._read` re-wraps a store error as `SafetyStoreError`, and the log lost
  the inner class (`PermissionError`). That is a diagnostic gap, but the restore gate's messages are out of this
  ticket's scope; recorded here for a later change.

### 2. `deploy`: the scratch host's proxy directory is entered off the VM (the test harness)

- **Planted, expected.** These `deploy.failed` lines are the test's own faults, not causes: step 1, a tag refused (that
  test passed, so the failed log has no line for it); F2 at step 2 (a bad Caddyfile: `docker run --rm --network none …
  caddy validate …`); F4 at step 4 (`migrate_and_gate: failed: DivisionByZero: division by zero`); F5 at step 5
  (`/healthz did not report sha256:58a274c7… with the gate open within 60 s`); F6 at step 6 (`[Errno 13] Permission
  denied: '…/var/lib/es/proxy/.Caddyfile.z9tir356'`, `proxy_dir` made 0555); F8 at step 8 (`[Errno 13] Permission
  denied: '…/var/lib/es/deploy/.applied.json.5a5ezcmf'`, `state_dir` made 0555).
- **The real failure.** The proxy logged `reading config from file: open /etc/caddy/Caddyfile: permission denied` and
  restarted in a loop. Test 1 failed "the proxy's local CA never appeared", so `World.context` stayed `None`. Test 2's
  step 6 `caddy reload` met a restarting container ("… is restarting, wait until the container is running"), so
  release B was never applied. Each later failure follows: F2, F4 and F5's `applied` (`['6dcd4ce2…'] ==
  ['ae4f281d…', …]`: B absent); the rollback, refused in deploy.yml step 1 (no `applied-<B>` tag; the log has no step-1
  line for it, and the `deploy.failed` step 5 event its assertion prints is F5's leftover); the probe's `context`; F6
  and F8's `applied()[0]`; and the load test's six thread errors (`assert self.world.context is not None`). The proxy
  came up ("using config from file", 04:42:19Z) one minute after its last denial (04:41:19Z), right after F6's
  `finally: target.chmod(0o755)` opened the directory: the converse.
- **The lead, confirmed.** `install.sh` creates `var/lib/es/proxy` with mode 0700. In the test the scratch root is the
  runner's. The proxy runs as uid 0 with `cap_drop: [ALL]` (no `CAP_DAC_OVERRIDE`, no `CAP_DAC_READ_SEARCH`), so only
  the "other" bits apply to it. On es-vm the directory is root's, and the container's uid 0 owns it, so production
  reads it (deploys 51980005350, 52379466329 and 52501099475 applied, and the proxy serves). The Caddyfile itself is
  0644 (`_write_atomic`).
- **The reproduction** (the pinned `caddy:2.11.9@sha256:4851e54a…`, run with the proxy service's `--user 0 --cap-drop
  ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges:true --read-only`, the directory mounted read-only at
  `/etc/caddy` from a named volume's subpath): a 0700 directory of uid 1001 holding a 0644 Caddyfile gave `cat: can't
  open '/etc/caddy/Caddyfile': Permission denied`, and `caddy validate` gave CI's exact line, `reading config from
  file: open /etc/caddy/Caddyfile: permission denied`. With the directory 0711 both read the file. A 0700 directory of
  uid 0 (the VM's case) was read with no capability.
- **The cause and the fix.** The product is right on the VM; the defect is the harness's stand-in for root ownership,
  which the test cannot make (no `chown` to root). The fix is where `test_prod_compose.py` already handles host files
  off the VM (`os.geteuid() != 0`, ADR-074): `tests.support.scratch_host.install_host_files` runs `install.sh --root
  <root> --files-only` and then `admit_the_proxy`, which, when the test is not root, adds the execute bits for group
  and other to the proxy directory (0711: entered, not listed, as `var/lib/es` is) and, as root, leaves it as
  installed. `install.sh` still creates it 0700, `compose.prod.yaml`'s proxy service is unchanged (production's proxy
  keeps uid 0), and `install.sh --check` compares files, not directories (its `dir` helper does nothing under
  `--check`), so step 8's `host_files` stays `match`. F6 and F8 are untouched.

### 3. `nightly`: the known-item test's client is closed (the test code; the product reads close what they abandon)

- **Evidence.** `ResourceWarning: unclosed <ssl.SSLSocket …>` raised at `test_known_item.py:38`, made a failure by
  `PytestUnraisableExceptionWarning` and `filterwarnings = ["error", …]`, on 2026-12-21 (50728372916) and 2026-12-28.
  Those are the only two real runs of the `nightly` job since M3.4b (the runs of 2026-12-16 to 2026-12-20 skipped
  it), so nothing showed it intermittent. The metric itself passed (MRR@10 0.9505 over 293 articles).
- **The lead, confirmed.** Line 38 called `articles(client_from_env(), entries, default_cache())`: a `CcNewsClient`
  (an httpx client with a pooled TLS connection) that nothing closed. The traceback's one frame, with the caret under
  the whole call, fits a temporary dropped when the call returned. A warm copy cache opens no socket, which is why
  M1.4's local run was green; CI's cache is cold.
- **The product paths, read by test.** On the loopback fixture server, under the socket guard (I-5), with every
  response `send` returned recorded: a ranged read plain, after a 503, with its body cut at 3,000 bytes and resumed
  (ADR-049), and after a timeout, and `locator.materialize` with a 503 and a cut body. Every response was closed by
  the read, and a closed client left no socket after `gc.collect()`. A client left open after a read left exactly one
  `unclosed <socket.socket …>` for the collector on every path: the nightly's warning, on loopback. So the leak was the
  callers', and only theirs: `tests/network/nightly/test_known_item.py` now reads through
  `tests.support.known_item.materialized_articles`, which owns its client (`with`), and
  `tests/network/eval_replay/test_materialize.py` and the fixture's `select` (`known_item.main`) use `with`.
  `eval/es_eval/replay.py`'s `_materialize` already closed its client with `with client`. No warning is filtered.
- **The checks.** The loopback tests (`tests/pipeline/test_client.py`) fail when `_send` stops closing a retried
  response; the helper's test fails when its `with` is removed; an `ast` check of every `client_from_env` caller in
  `tests/` and `eval/` fails on the old known-item and materialize tests.

### 4. `es-admin account plan <login or acc_id> <plan> --reason <text>` (§8.12 as Q-111 amends it)

- **Shape.** Beside `account suspend` in `es/ops/accounts.py`, through `find_account`, as `es_api`, in one
  transaction: the plan named is checked against `config/quotas.toml` first (`Quotas.plan`'s message names the plans);
  the old plan is read; `UPDATE accounts SET plan = %s WHERE account_id = %s AND plan = %s RETURNING plan`, guarded on
  it; one `audit_log` row, actor `es-admin`, action `account.plan`, object the `acc_` id, `old` `{"plan": <old>}` and
  `new` `{"plan": <new>, "reason": <text>}`, with no login or GitHub id (as `account_create`'s). A guarded update
  that matches no row (a concurrent change) exits 1 naming it and writes nothing. `--reason` is required and
  `_reason`'s rule applies. The log line is `<acc_id>: plan <old> → <new>`. The command takes the account first and a
  verb, as §8.12's other `account` rows do.
- **The same plan** writes nothing (no update, no audit row), exits 0 and prints `<acc_id> is already on plan <plan>`:
  unlike `signup pause` twice, it is not refused, because §10.13's runbook step may run when the account is already
  where it should be.
- **A suspended account** can be moved: a plan is not a status, and the suspension is unchanged.
- **The effect.** §8.3's lookup (`es.shell.keys.LOOKUP_SQL`) reads `a.plan` on every request, and nothing caches keys
  (`es/shell/keys.py`'s module docstring), so the next request reads the new plan with no restart (shown through EP-15
  on one running app). Today's `quota_counters` and the `api_rate` GCRA state (`rate_limits`) are not reset: the day's
  usage and the rate state carry over under the new plan's limits (a benchmark started mid-day keeps the day's count).
- **No safety record.** §3.11.1's records only restrict, and it already names a capacity change, a lower
  `window_days`, that writes none. A plan is a quota, so a change waits for the hourly user-state copy, which holds
  `accounts`: its RPO is §9.10's 1 hour. `--mirror-later` is not offered.

### 5. The drill VM's two timers, and RB-5's disk type (§9.10 as Q-111 amends it)

- `es-snapshot-sweep.{timer,service}` and `es-reboot-window.{timer,service}` carry `ConditionPathExists=!/etc/es/drill`,
  as `es-ops-check` and `es-userstate-dump` do; the reboot service keeps `ConditionPathExists=/run/reboot-required`
  beside it, and systemd ANDs the two. **Why:** the drill VM runs as `es-vm@`, so its sweep would delete the same
  `predeploy-*` snapshots older than 11 days that es-vm's sweep deletes: no data loss, but a production write by a
  drill, which §9.10 rules out; and the reboot window could cut a drill. `es-gcp-token.timer` and `es-edge.timer` stay
  ungated: the drill VM needs its token and its edge.
- **es-vm is unchanged:** it has no marker, so the sweep still runs daily at 03:30Z and the reboot window on Sundays at
  09:00Z. `install.sh` still enables and starts every unit of `UNITS` and `TIMERS`; `systemctl start` of a timer whose
  condition fails succeeds as a no-op (`es-ops-check.timer` on the drill VM, 2026-12-28), so `set -e` is not tripped.
  Its header names the four timers that never run on the drill VM.
- `tests/unit/test_snapshot_sweep.py`'s pin "no `Condition` in the sweep's units" was converted in its own commit: the
  one condition allowed is the drill marker, any other is refused, and no `es-deploy` or release-state reference is
  allowed, as before.
- **RB-5 step 1:** the snapshot path's `disks create --source-snapshot` gains `--type pd-balanced`, the type of `es-data`
  (`ops/infra/es_infra/compute.py`), so the drill's restore time is production's disk's; § Record says so. Step 3
  names the four timers.

### Live-unverified

- **D-M4c.10c-1:** the `compose`, `deploy` and `nightly` jobs green on `main` after the merge (tickets never merge;
  `nightly` runs on `main` only), with the known-item report (the contact URL was not in this run's environment, so the
  network run is that row's too). The operator pre-authorized one `workflow_dispatch` of `nightly` after the merge
  (GATE DECISIONS 2026-12-30T07:46:22Z).
- **D-M4c.10c-2:** one `deploy.yml` deploy and RB-10 step 2, not before HUMAN-H19's backfill has ended (a deploy
  recreates `worker`): the release with `account plan` and the gated units on es-vm. No RB-5 drill runs before it
  applies, because RB-5 step 4 copies es-vm's applied release, and an older one installs the ungated timers.

## Consequences

- The three nightly jobs can pass on `main`, each failure fixed at its root and none loosened, skipped or retried.
  Local Compose runs: the drill and production tests 10 passed in 71.65 s, and the whole deploy module 10 passed in
  277.93 s (Docker Desktop, the `local` log driver).
- The directory store's objects are readable by any uid that can enter its root; its root's mode is what guards the
  user-state copy wherever `ES_BACKUP_DIR` points.
- Off the VM, the deploy test's proxy directory is 0711, not 0700. The test no longer exercises the VM's ownership
  arrangement, which it never could; `install.sh`'s mode and production are as they were.
- M4c.7's mutation 1 has an audited path. A plan change is lost by a restore older than the newest hourly copy, by
  design (§3.11.1): the operator repeats it.
- A drill VM changes nothing in production and measures its restore on `pd-balanced`.

## Alternatives considered

- **`chmod` the bucket's files in the drill test after `dump`, run `migrate` as another uid, or `cap_add` in the
  override.** Each would make the test pass while the store kept owner-only objects that a product path
  (`ES_BACKUP_DIR`) would refuse. Rejected by the contract and on the merits.
- **A fixed 0644 in `put`.** Equivalent under the usual umask, but it would ignore an operator's tighter umask; the
  plain file's rule is the bucket's semantics with the root as the control.
- **Change `install.sh`'s 0700 or give the proxy a `user:` or `CAP_DAC_READ_SEARCH`.** Production is right and reads its
  root-owned directory; changing it to fit a test harness would widen the proxy's rights or the directory's mode on the
  VM. Rejected.
- **0755 for the scratch proxy directory** (what F6's `finally` restores). 0711 is the least that lets the proxy open
  the file by name.
- **Make `client_from_env` a context manager**, so a caller cannot forget. It would break `replay._materialize`'s
  separate build-then-`with` and its unit test's monkeypatch for no gain over the `ast` check.
- **A `--plan` flag on another verb, or a refusal for the same plan.** §8.12's `account` rows take the account and a
  verb; a no-op for the plan already set keeps the benchmark's runbook idempotent.

## Revisit trigger

- A `nightly` job red on `main` after this merge for a reason other than these (D-M4c.10c-1).
- A store other than the bucket and this directory (the store's access model changes).
- A second process on the VM that writes `userstate/` as a uid other than root's, or a change to the proxy's uid or
  capabilities.
- A plan change that must survive a restore (a safety record would then be needed), or a plan cache.
- A new host timer: it needs the same drill-VM decision.
