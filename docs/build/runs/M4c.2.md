# Run ledger — M4c.2 (Budget capper)

- **Spec:** `docs/tickets/59_M4c.2__budget-capper.md` (+ Part 09 §9.1 `es-capper@` row and "One replaceable object",
  §9.2 whole, §9.11 control-file and GCP-ratio rows, §9.13 RB-7 and the live capper line, §9.15 REQ-D1-03; Part 10
  §10.5 and REQ-F3-06; Part 06 §6.10; Part 03 §3.9.2; Part 11 §11.1, §11.3, §11.4.5)
- **Base:** chain tip `build/m4c.1-infrastructure-as-code-eval-bucket` @ 52f640f (PR #61 merged to `main` at
  2026-12-22T23:32:23Z as 647ee35, gh). This PR targets `main`.
- **Branch:** `build/m4c.2-budget-capper`, created 2026-12-22T23:40:36Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T23:40:36Z
- **Closed:** 2026-12-23T01:11:28Z (blocked: CI)

## Boundary read before the start

- `ci: pass #61@52f640f (test 51195965084; images 51195965280)` (`ci-boundary.sh --ticket M4c.1 --stack`,
  2026-12-22T23:33Z).
- External state: expected, `chain-merged(M4b.4,M4c.1)` under the pre-authorized `ext:merge-in-order`; `origin/main`
  @ 647ee35.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud` or cloud call
  is made; the function is deployed by HUMAN-H18's `pulumi up`, and the live capper test is M4c.10's.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. No `OPEN` row names M4c.2 or is unblocked by it. The two
clauses this ticket discharges (REQ-D1-01's §9.2 capper, REQ-D2-06's capper stop) are §11.1 late clauses (the
manifest's 2026-12-03 amendment): M4c.1 opened no kind-H row for them (its run ledger, "Deferrals read"), so they are
named in the PR with no row to flip. D-M4c.1-1 (the host's `es.clock` install) stays OPEN for M4c.3a and M4c.4b.

## Requirements

Stamped: REQ-D1-03, REQ-F3-06. Discharged (named): REQ-D1-01 (the §9.2 capper of "declares §9.1 to §9.11"), REQ-D2-06
(the capper stop at $76.80).

Deliverables: (1) `es-capper` under `ops/capper/`, a Python Cloud Run function on `es-budget-topic`: current UTC month
only; replaces `control/gcp-budget.json` on every current-month notification; at ratio ≥ 1.2 stops `es-vm` if it
runs and logs `capper.stopped`; idempotent; never touches billing, never starts or deletes. (2) Its resources in
M4c.1's program: the function, its trigger on the topic, `es-capper@` with a custom least-privilege role, the
create-and-delete grant conditioned on the one object name. (3) The VM side: the control-file reader (month, ratio,
age) and the cut of `variable_month` (§10.5's formula, REQ-F3-06's floor), idempotent, ignoring another month and
ratios below 1.0, as a function the ops check's worker half calls.

## Acceptance criteria

AC-1 sample messages (0.5, 0.8, 1.0, 1.2 below/at/over; forecast 1.0; another month; duplicate; every current-month
message rewrites; stop once when running, untouched when stopped; `capper.stopped`). AC-2 mock role and grants (no
`billing.*`, no `instances.delete` or `.start`, the object grant names exactly the control object, the function runs
as `es-capper@` on `es-budget-topic`). AC-3 no billing client and no call outside the stop, the get and the object
write. AC-4 Postgres cut at 0.9, 1.0, 1.2 (formula from configuration; no claw-back; second run no change; another
month ignored). AC-5 REQ-D1-01's §9.2 capper declared. AC-6 REQ-D2-06: a $76.80 message stops the VM, one below
does not. AC-7 the universal phase-gate AC.

## Plan

Re-confirmed anchors: `ops/infra/es_infra/` (`budget()` makes `es-budget-topic`; `storage()` the control bucket with no
grant to `es-capper@`; `iam.py` says the capper's identity is M4c.2's); `tests/support/infra.py` (the mock harness);
`es.search.budget` (`ensure_rows`, `configured_cap`: `variable_month` is only ever lowered by configuration);
`es.config.quotas` (`cap`, `other_fixed`, `gcp_budget`, `capper_stop_ratio` in `[budgets]`); `es.clock`; the `ops`
extra holds `functions-framework==3.10.2` and `uv.lock` its closure (cp314 wheels only). Facts read from Google's
documentation on 2026-12-22 (pages listed in the evidence log): Cloud Run functions run `python314`; a budget message
is base64 JSON with `costAmount`, `budgetAmount`, `costIntervalStart` and the threshold keys only when crossed, sent
several times a day, at least once and possibly out of order; an Eventarc Pub/Sub trigger's identity needs
`roles/run.invoker` on the service (no `eventarc.eventReceiver` for Pub/Sub) and defaults to the Compute Engine
default account; replacing an object needs `storage.objects.create` and `storage.objects.delete`.

1. `ops/capper/`: `main.py` (the Functions Framework entry `es_capper`), `es_capper/core.py` (the notification, the
   month rule, the action table; clients and clock injected), `es_capper/gcp.py` (metadata token, instance get and
   stop, the object upload; standard library, pinned to three hosts, no redirects).
2. `ops/infra/es_infra/capper.py`: `es-capper@`, the roles `esCapper` (`compute.instances.get`, `.stop`) and
   `esCapperControl` (`storage.objects.create`, `.delete`) bound on the control bucket under a condition naming the
   one object, the function (`python314`, one instance, internal ingress, retry on), its Pub/Sub trigger running as
   `es-capper@` with `run.invoker` on its own service, the source bucket and the archive (the function's files,
   `es/__init__.py`, `es/clock.py` and a requirements file with hashes built from `uv.lock`); settings gain the
   stop ratio from `[budgets]` and an optional `capperInstance` (`es-vm` or `es-drill`, for M4c.10's live test).
3. `es/ops/control_file.py` (the reader: month, ratio, age; standard library and `es.clock` only) and
   `es/ops/budget_cut.py` (the cut, from `[budgets]`, on the current month's row, never below committed + reserved).
4. Tests per the matrix; pytest, mypy and ruff paths for `ops/capper`; ADR-072 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| AC-1 sample messages | `tests/unit/test_capper.py`: each threshold below, at and over; forecast 1.0 with actual below; no threshold key; another month (an interval starting eight hours into the UTC month, read at the month turn); duplicate; every current-month message rewrites; stop once when `RUNNING`, untouched when `TERMINATED`; `capper.stopped` logged once; a malformed message dropped with a log; a failed write still stops and raises; a failed stop raises after the write |
| AC-2 role and grants | `tests/unit/test_infra_capper.py`: the account; both roles' permissions exactly; no `billing.*`, `instances.delete` or `instances.start` in any role `es-capper@` holds; the object grant's condition names exactly `control/gcp-budget.json`; the function's runtime and trigger identity are `es-capper@` on `es-budget-topic`; `run.invoker` only on its own service |
| AC-3 no billing client, three calls | `tests/unit/test_capper_gcp.py`: every request a 1.2 run makes over a recording transport (token, get, stop, upload) and nothing else; another host refused; the modules import only the standard library, `es.clock`, the Functions Framework and their own; the entry served by the Functions Framework end to end |
| AC-4 the cut | `tests/db/test_budget_cut.py` (as `es_worker`): 0.9 nothing; 1.0 and 1.2 the formula's value from `[budgets]` (and another budget's value under changed quotas); committed or reserved above the cut kept; a second run nothing; released reservations lower it again, never below what is held; another month's file nothing; a missing row created first |
| AC-5 REQ-D1-01 | `tests/unit/test_infra_capper.py` (the program declares every capper resource of §9.2) |
| AC-6 REQ-D2-06 | `tests/unit/test_capper.py`: $76.80 of $64 stops; $76.79 does not |
| reader | `tests/unit/test_control_file.py`: the capper's file read back; month, ratio, age; missing, malformed, extra key |

## Progress

- 2026-12-22T23:40:36Z — branch created; orient, deferrals, contract and spec sections read.
- 2026-12-22T23:59:19Z — implemented: `es/ops/control_file.py`, `es/ops/budget_cut.py`, `ops/capper/` (rule, transport, entry point), `ops/infra/es_infra/capper.py` (identity, roles, one-object grant, source archive, function, trigger, invoker), the `source` bucket and the `capperInstance` key; tests alongside (unit, DB, infra mocks); ADR-072 written and the index regenerated. Google's pages read for the notification format, runtimes, build and trigger identities and retries (evidence log). Targeted suites, ruff, mypy and the lint harness green.
- 2026-12-23T00:33:23Z — fresh-context review (two passes) and its fixes; full lint, pytest, contract and canary green; gap table, evidence log and the PR body written.

## Gap table

| Item (contract) | Required layer | Achieved | Status | Evidence |
|---|---|---|---|---|
| D1 `es-capper` (`ops/capper/`): current UTC month only; replaces the control file on every current-month notification; at ≥ 1.2 stops `es-vm` if `RUNNING` and logs `capper.stopped`; idempotent; no billing, start or delete | engineered | engineered | MET | `ops/capper/main.py`, `es_capper/core.py`, `es_capper/gcp.py`; `test_capper.py`, `test_capper_gcp.py` |
| D2 its resources in M4c.1's program: function, trigger on `es-budget-topic`, `es-capper@`, least-privilege roles, the create-and-delete grant conditioned on the one object | engineered | engineered | MET | `ops/infra/es_infra/capper.py` (+ the `source` bucket, `capperInstance`); `test_infra_capper.py`, `test_infra_iam.py`, `test_infra_storage.py` |
| D3 the VM side: the control-file reader (month, ratio, age) and the `variable_month` cut (§10.5, REQ-F3-06), idempotent, ignoring another month and ratios below 1.0, callable by the ops check's worker half | engineered | engineered | MET | `es/ops/control_file.py`, `es/ops/budget_cut.py` (`apply_cut`); `test_control_file.py`, `tests/db/test_budget_cut.py` |
| AC-1 sample messages: 0.5, 0.8, 1.0, 1.2 below, at and over; forecast 1.0; another month; duplicate; every current-month message rewrites; stop once when running, untouched when stopped; `capper.stopped` | engineered | engineered | MET | `test_capper.py` (12 threshold cases, forecast, another month ×3, duplicate, out of order, stop once, `TERMINATED`); the production log line `test_capper_gcp.py::test_the_functions_framework_serves_the_entry_with_a_pubsub_cloud_event` |
| AC-2 mock role and grants: no `billing.*`, no `instances.delete` or `.start`; the object grant names exactly the control object; the function runs as `es-capper@` on `es-budget-topic` | engineered | engineered | MET | `test_infra_capper.py` (exact bindings, exact permissions, the forbidden list, the condition string, the function's identity and trigger, `run.invoker` on its own service only) |
| AC-3 no billing client; no call but the stop, the get and the object write | engineered | engineered | MET | `test_capper_gcp.py` (the recording transport's exact requests; another host refused; no redirect, no proxy; the import scan); `test_capper.py` (the `Gcp` interface has the three operations) |
| AC-4 Postgres cut at 0.9, 1.0, 1.2: the formula from configuration; no claw-back; a second run no change; another month ignored | engineered | engineered | MET | `tests/db/test_budget_cut.py` (19, as `es_worker`; a concurrent reservation waited for and kept) |
| AC-5 REQ-D1-01: the §9.2 capper declared | engineered | engineered | MET | `test_infra_capper.py`; the program registers 91 resources under the mocks (82 before) |
| AC-6 REQ-D2-06: $76.80 stops the VM, one below does not | engineered | engineered | MET | `test_capper.py::test_req_d2_06_*` |
| AC-7 universal phase-gate AC | agentic | engineered | MET | this ledger; ADR-072; DEFERRALS read; BUILD_INDEX and LEDGER at close; CI read at close |
| The live capper test (REQ-D2-06 live clause) | live-executed | engineered | NOT IN SCOPE | M4c.10's (§9.13); `capperInstance` exists for it |
| Out of scope: alert A2 and the ops check's rows (M4c.3b), RB-7's text (M4c.6), the host mount of the control file (M4c.3b), running the program (HUMAN-H18) | — | — | RESPECTED | no alert policy, runbook or host unit added; no `pulumi`/`gcloud`/cloud call |
| I-5 no network in tests | — | — | MET | the socket guard; the transport tests use a loopback server and an in-process app only |
| I-8 no secret or key | — | — | MET | no key; the token comes from the metadata server and is never logged (`test_capper.py`, `test_capper_gcp.py`) |
| I-12 `es.clock` only | — | — | MET | the rule takes a `Clock`; the entry uses `SYSTEM_CLOCK`; the archive carries `es/clock.py`; the clock lint's check over `ops/capper` (`test_capper_gcp.py`) |
| I-13 the cut never below committed or reserved | — | — | MET | `test_budget_cut.py` (claw-back cases; the concurrent reservation) |
| I-16 clients pinned to their hosts | — | — | MET | three pinned prefixes, no redirect, no proxy (`test_capper_gcp.py`) |
| Operating rules: no merge, no `deploy.yml` start, no paid or vendor call, no production mutation, no personal data | — | — | RESPECTED | none made; the public lint clean |
| Size budget (≤ 700) | — | — | EXCEEDED, not split | 1,740 changed lines without `docs/`: 751 code and configuration, 989 tests (8 of them the theta fix); one context sufficed |

## Review

A fresh-context review (contract, spec sections, ADR, diff; no implementation history) found no blocker. It found
§9.2's table, the §10.5 cut and the grants as the spec has them. Its findings and what was done:

- S1 a failed stop alerts no one (`capper.failed` is not one of A2's matches, §9.11): OPEN FINDINGS (M4c.3b, the
  operator) and ADR-072's Consequences; a `pulumi up` warning while `capperInstance` names `es-drill` (tested).
- S2 the failure logs drop the HTTP status: `_why` logs the class and the status, never the text; the error is
  raised from the first failure (tested).
- S3 the default build account may lack rights: ADR-072's Consequences, conditionally (the pages read name the
  rights a build needs, not this project's grants).
- S4 two records not yet written: this evidence log; the OPEN FINDINGS line at close.
- S5 the production logger untested: the Functions Framework test asserts the exact lines on stdout.
- N1 per-call timeout 10 s; N2 the token read at the first call (tested: an ignored message makes no request); the
  proxy nit, no proxy (tested against urllib's default under `http_proxy`); N3 `Cache-Control` dropped; N4 the lock
  reader refuses another lock version and a forked package (tested; `packaging` not declared, no lock change); N6
  the tautology replaced by the `Gcp` interface's operations; N7 the size row above.
- Not done: N5 (an IAM condition naming the two VMs): §9.1 asks for no narrower scope, and a wrong condition would
  show only live (ADR-072 Alternatives).

A second pass by the same reviewer on the fixes found them sound and raised four points, all applied: the claim
"never its text" narrowed to the `capper.failed` line (the raised error chains the cause, whose urllib message is
the status and reason; `_why` and ADR-072 decision 2 reworded); the end-to-end test now proves the target is read
before any client is made (the old order fails it); the log key renamed `http_status`, so `status` keeps one type;
the OPEN FINDINGS lines written at close.

## Evidence log

- Google's pages read on 2026-12-22 (a fetch agent; every `cloud.google.com` URL answered 301 to the same path on
  `docs.cloud.google.com`): `functions/docs/runtime-support`, `run/docs/runtimes/python` (`python314`, google-24;
  `python312` the newest first-generation runtime); `billing/docs/how-to/budgets-programmatic-notifications` (the
  data fields, the attributes, threshold keys only when crossed, several a day, at least once, possibly duplicated
  or out of order; no time zone named for `costIntervalStart`); `functions/docs/securing/build-custom-sa`,
  `build/docs/cloud-build-service-account-updates` (the default build account, the rights a custom one needs);
  `functions/docs/calling/pubsub`, `eventarc/docs/roles-permissions` (the trigger's identity, `run.invoker` on the
  service, no `eventarc.eventReceiver` for Pub/Sub, the Compute Engine default account granted Editor);
  `eventarc/docs/retry-events`, `run/docs/tips/function-retries` (10 s to 600 s backoff; 24 h or 7 days, the pages
  differ); `storage/docs/access-control/iam-permissions` (replacing an object needs create and delete). One page
  answered 404 (`eventarc/docs/run/create-trigger-pubsub-gcloud`).
- The requirements file installs: `uv pip install -r requirements.txt --require-hashes --python-platform
  x86_64-manylinux_2_28 --python-version 3.14` into a temporary directory outside the tree resolved all 20 pinned
  packages from PyPI; the archive's files imported `main` under `python -I` with only the archive and those
  packages on the path. A verification step, not a test (I-5).
- Spot mutations in a scratch copy, each restored: the stop at `>` (killed), any status but `TERMINATED` stopped
  (killed), the event renamed (killed), `instances.start` added (killed), the object condition widened (killed), the
  host pin removed (killed), the reader's `>=` and its month check (killed), the cut's `least` and `greatest` each
  dropped (killed), `other_fixed` dropped (killed), the ratio check dropped (killed), the lazy token made eager
  (killed), the cause dropped (killed), the fork check dropped (killed), the proxy handler dropped (killed), the
  entry's old read order (killed). `FOR UPDATE` dropped first survived; the concurrent-reservation test now kills it.
- A full `make pytest` before the review fixes: 5,409 passed, 2 failed. `tests/db/test_monitor_theta.py::test_the_procedure_on_fake_vectors_writes_theta_with_its_audit_row`
  fails alone between 00:00 and 01:00 UTC (it published an hour before `now` and read `now.date()`): fixed in the
  test, passing at 00:13Z. `tests/db/test_llm_spend.py::test_the_sweep_settles_what_a_killed_process_left_open`
  passed alone and in the next full run (a load flake).
- Final tree, test server `es-testdb-55451` (local Python 3.14.10): `make lint` clean (ruff, format, mypy over 684
  files, 29 lint rules); `make lock-check`, `migrations` (11 passed), `worksheet-check`, `docs` clean; `make pytest`
  5,416 passed and 2 skipped, the serial leg 22 passed; `make contract` 455 passed, shapes ok; `make canary` 16
  passed; exit 0. The program registers 91 resources under the mocks; no provider call.
- After the second review pass (log key, entry-order test, wording): `make lint` clean; `pytest -n 4 tests/unit
  tests/db/test_budget_cut.py tests/db/test_monitor_theta.py` 3,700 passed. The full targets above ran before it;
  the pass changed only `ops/capper/es_capper/core.py`'s log key and docstring and the capper tests.
- Not run: the program against a project (HUMAN-H18); the function deployed, the trigger, the grants live (M4c.10).

## Evidence report

See `docs/build/pr/M4c.2.md` (the PR body): summary, the AC → evidence table, the review and the deviations.

## CI

`ci: fail #62@deef7ad (images 51209441728 cancelled at its 15-minute job timeout, twice; test 51209441815 pass)`

- `test` passed in 12m14s. `images` was cancelled twice in "Migrate and schema tests on the built db" (`pytest
  tests/db`, serial): 13m54s (attempt 1) and 13m52s (attempt 2, re-run at 2026-12-23T00:52:57Z), with about 1m20s of
  build steps before it inside `timeout-minutes: 15`. All the tests it reached passed (99% at the cancel).
- Not this ticket's code: per file, every `tests/db` file ran about 18% slower than in M4c.1's green run 51195965280
  (691 s against 816 s over the same 97 files); `tests/db/test_budget_cut.py` took about 1 s. Not inherited: PR
  #61's `images` passed (11m44s and 12m14s for the step). The step sat 2 to 3 minutes inside its job timeout before
  this ticket.
- Not fixed here: the job's timeout or parallelism is CI configuration outside the contract (§11.6; M0.1's
  workflow), and a red check is never relaxed in a ticket. Options for the operator: re-run when runners are faster;
  `timeout-minutes: 20` on `images`; or `pytest -n 4 --dist loadfile tests/db` in that step, as `make pytest` runs
  the same files in `test` (ADR-050's per-worker templates).
- Owed at the done closeout, once CI is green: the BUILD_INDEX row; `lastCompleted: M4c.2`, `nextTicket: M4c.3a`,
  `chainTip: build/m4c.2-budget-capper`; the OPEN FINDINGS lines of ADR-072's Consequences (RB-7's restart within a
  stopped month, M4c.6 and the operator; a failed stop alerts no one, `capper.failed` not in A2, M4c.3b and the
  operator, with M4c.10 setting `capperInstance` back to `es-vm`) and the `images` margin above.

Validation at close: `check-build-memory.sh . --staged` no violations; `check-build-memory.sh .` one violation, the
untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop holds as its lock (not a record of this run).

## Closeout attempt 2 — 2026-12-23T02:20:31Z (blocked: CI)

- Unit: M4c.2's done closeout, the work this ledger's § CI lists as owed. The ledger's `nextTicket` read M4c.2,
  with the block cleared at 2026-12-23T01:28:43Z on the third `images` run (#62@4e5948e) and M4c.2a inserted at
  02:02:43Z. Harness: claude-code/claude-opus-5-5/headless (the ledger's `harness:` names it; no switch).
- DEFERRALS read (the rules and every `OPEN` row). No row names M4c.2 or is unblocked by its close. D-M3.4c-1 is
  M4c.2a's.
- CI read on the PR's head at the closeout (`ci-boundary.sh --pr 62`, 2026-12-23T02:18:59Z): `ci: fail #62@3ea46fc
  (images 51224292723 cancel; test 51224292740 pass)`. 3ea46fc is the docs-only M4c.2a insert commit, with no code
  change since deef7ad. `images` was cancelled at its 15-minute `timeout-minutes` in "Migrate and schema tests on
  the built db" (serial `pytest tests/db`): the step ran 14m02s (02:04:42Z to 02:18:44Z) and stopped at 99%
  (`tests/db/test_window_concurrency.py`), and every test it reached passed. `test` passed in 13m21s.
- `images` on this PR, every full run: deef7ad cancelled twice (13m54s and 13m52s in the step), 4e5948e passed, c3dcab3
  passed, 3ea46fc cancelled. The 20effa1 run was superseded at 2 minutes by the next push. So 3 of 5 complete runs
  timed out, with no change to code or tests between them. This is the margin M4c.2a is inserted to fix (GATE
  DECISIONS 2026-12-23T01:28:07Z), and M4c.2a forks from this branch only once M4c.2 closes.
- Not done: the done closeout (the BUILD_INDEX row, `lastCompleted`, `chainTip`, the OPEN FINDINGS lines of
  ADR-072's Consequences). A red check is not closed past, not re-run by this unit (the operator's decision chose a
  fix ticket over "rerun on failure"), and not relaxed. `blockedOn` is set, and `nextTicket` stays M4c.2.
- Pushing this blocked commit starts a new `images` run on #62. Its result is the next boundary's to read, not this
  unit's.
- Validation: `check-build-memory.sh . --staged` no violations; `check-build-memory.sh .` one violation, the
  untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop holds as its lock (not a record of this run),
  plus 58 warnings.

## Closeout attempt 3 — 2026-12-23T05:35:53Z (done)

- Unit: M4c.2's done closeout, the work § CI lists as owed, with `nextTicket: M4c.2a` where § CI says `M4c.3a`
  (M4c.2a was inserted after M4c.2 at 2026-12-23T02:02:43Z). The ledger's `nextTicket` read M4c.2, `blockedOn` was
  cleared at 2026-12-23T05:20:21Z (#62 green at c9f292c) and `pauseRequested` read false. Harness:
  claude-code/claude-opus-5-5/headless (the ledger's `harness:` names it; no switch). Started 2026-12-23T05:21:21Z.
- Since attempt 2: the operator's temporary limit for `images`, `timeout-minutes: 20` (GATE DECISIONS
  2026-12-23T03:37:08Z), was committed at c9f292c, and M4c.2a's contract was amended there to restore 15. The M4c.2b
  insert was withdrawn ("Wait for upstream fixes", 2026-12-23T03:36:14Z). The block-clear commit 6518242 is
  docs-only. `git diff --stat deef7ad..6518242` touches only `.github/workflows/images.yml` (the one line) and
  build memory (the ledger, the digest, this file, its trace, the manifest, M4c.2a's contract). No product code or
  test changed.
- DEFERRALS read (the rules and every `OPEN` and `PARTIAL` row): no row names M4c.2 or is unblocked by its close.
  D-M3.4c-1 is M4c.2a's. D-M4c.1-1 stays OPEN for M4c.3a and M4c.4b.
- CI read on the PR's head (`ci-boundary.sh --pr 62 --stack`, 2026-12-23T05:33Z):
  `ci: pass #62@6518242 (test 51255285337; images 51255285379)`. `test` took 9m28s. `images` took 12m43s, with
  11m33s in "Migrate and schema tests on the built db" (05:21:47Z to 05:33:20Z, `gh api` job 158324100789). No other
  PR is open, so the stack is #62 alone.
- External state (`external-state.sh`): expected. It names `chain-merged(M4b.4,M4c.1)` under the pre-authorized
  `ext:merge-in-order`. `origin/main` is at 647ee35 (PR #61 merged 2026-12-22T23:32:23Z, gh). The only open PR is #62.
- Written: the BUILD_INDEX row (seq 59). CURRENT STATE: `lastCompleted: M4c.2`, `nextTicket: M4c.2a`,
  `chainTip: build/m4c.2-budget-capper`, `updatedAt`. The PHASE LOG `done` entry. Four OPEN FINDINGS lines:
  RB-7's restart within a stopped month (M4c.6, the operator); a failed stop alerts no one, `capper.failed` not in A2
  (M4c.3b, the operator), with M4c.10 setting `capperInstance` back to `es-vm`; the default build account (HUMAN-H18,
  M4c.10); and the `images` margin (M4c.2a). `pr/M4c.2.md` gained a "CI at the closeout" section before its
  attribution line, about the temporary limit and this read. The PR's body on GitHub was updated from the file.
- Not done here: no re-run, no relaxed check, no product change. The closeout commit starts a new CI run on #62, and
  the next boundary reads it (orchestrate-build §2.1).
- Closed: 2026-12-23T05:35:53Z (done).
- Validation at close: `check-build-memory.sh . --staged` no violations (5 record dates, 56 protected lines judged);
  `check-build-memory.sh .` one violation, the untracked `docs/build/LEDGER.md.drive-lock` directory the driving loop
  holds as its lock (not a record of this run), and 58 warnings, the same count as before this closeout.
