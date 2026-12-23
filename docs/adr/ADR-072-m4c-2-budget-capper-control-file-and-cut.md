# ADR-072: M4c.2: the budget capper, its identity and source, the control-file reader and the `variable_month` cut

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4c.2
- **Requirement ids:** REQ-D1-03, REQ-F3-06 (and the §11.1 clauses of REQ-D1-01, the §9.2 capper, and REQ-D2-06, the
  stop at $76.80)
- **Spec:** Part 09 §9.1, §9.2, §9.11, §9.13; Part 10 §10.5; Part 06 §6.10; Part 03 §3.9.2; Part 11 §11.3, §11.4.5

## Context

§9.2 fixes the capper's table (ignore another month; replace the control file on every other notification; at 1.2
also stop the VM and log `capper.stopped`), its identity's rights (§9.1: get and stop instances, replace one object)
and the VM's cut (§10.5's formula). The ticket owns `es-capper@` and its role, the control-file reader and the cut
function, which M4c.3a and M4c.3b consume. Deploying a Python function from Pulumi also needs choices the spec leaves
open: where its source lives, which identities build and invoke it, and how its dependencies are pinned. Google's
documentation was read for the facts below on 2026-12-22 (run ledger, evidence log).

## Decision

1. **The notification.** The ratio is `costAmount / budgetAmount` (actual spend), computed in decimals, so $76.80 of
   $64 is exactly 1.2. A forecast threshold changes nothing. The month is the UTC month of `costIntervalStart`.
   Google's page does not name that start's time zone, but its example, `2021-02-01T08:00:00Z`, falls eight hours
   into the UTC month. If the account's months start that way, the notifications in a UTC month's first hours
   still carry the previous month's start, and the capper ignores them. Every current-month
   notification replaces the file, a lower or late figure included: `es-capper@` has no read right (§9.1), and §9.2
   says "any other".
2. **Failures.** A message that is not a budget notification is logged at WARNING and dropped, because it would fail
   every retry. A failed write or stop is logged at ERROR as `capper.failed`, with the step, the error's class and an
   HTTP status, never its text. The other step still runs, and an error chaining the first failure is raised; its
   traceback carries that failure's message, which for urllib is the status and reason. The trigger's retry policy
   is on, so Eventarc retries the event. A retry that arrives after the month turned is
   ignored. The function runs one instance at a time. "Stop if it runs" means Compute Engine's status `RUNNING`;
   every other status is left alone, so a duplicate at 1.2 only reads the instance.
3. **Identities.** The function runs as `es-capper@`, and its Pub/Sub trigger invokes it as `es-capper@` too.
   `roles/run.invoker` is granted on the function's own service only, and Pub/Sub triggers need no
   `eventarc.eventReceiver`. Left unset, both identities would be the Compute Engine default account, an Editor.
   `esCapper` holds `compute.instances.get` and `.stop` on the project. `esCapperControl` holds
   `storage.objects.create` and `.delete`, bound on the control bucket under
   `resource.name == "projects/_/buckets/<bucket>/objects/control/gcp-budget.json"`. Replacing an object needs both
   (Google's IAM table).
4. **Build identity.** The function is built by the project's default Cloud Build account: the legacy one or the
   Compute Engine default one, depending on the project's first build (Google's documentation). Making `es-capper@`
   the builder would give it `logging.logWriter`, `artifactregistry.writer` and storage reads. A dedicated builder
   would be an identity §9.1 does not list.
5. **Source.** The program adds one bucket, `<project>-es-source`, with the same hardening as the others and no
   grant. It holds the archive: `ops/capper/`'s Python files, `es/__init__.py` and `es/clock.py` (I-12, as ADR-071
   decision 1 does for host tools), and a `requirements.txt` derived from `uv.lock` when the program runs. That file
   lists the Functions Framework's closure on Linux x86-64 CPython 3.14, each package pinned to its locked version
   with every hash the lock records, so pip installs in hash-checking mode. A dependency with an extra is refused,
   not half followed. The archive's object name carries its content digest, so a change redeploys the function. The
   runtime is `python314`, the project's Python and the only one whose wheels the lock records.
6. **Calls.** The function's three calls and its token use the standard library, against three pinned URL prefixes,
   with no proxy, no redirect and 10 s per call (four calls fit the function's 60 s). The token is read from the
   metadata server at the first call, so an ignored message makes no request.
7. **Configuration.** The program sets `ES_CAPPER_PROJECT`, `_ZONE`, `_INSTANCE`, `_BUCKET` and `_STOP_RATIO` as the
   function's environment. The stop ratio is `[budgets] capper_stop_ratio`, read through the one loader. The optional
   stack key `es-infra:capperInstance` is `es-vm` by default. It accepts `es-drill` only, for M4c.10's live test,
   which points the target at the drill VM and back. While it names `es-drill`, every `pulumi up` prints a warning.
8. **The VM side.** `es.ops.control_file` reads `CONTROL_FILE = /run/es/control/gcp-budget.json`, the path M4c.3b's
   host half mounts read-only into the worker and `api`. It accepts exactly the three keys. A missing file reads as
   `None`, and a malformed one raises without echoing its content. `over_budget(now)` is the "current month and ≥ 1.0"
   test that M4c.3a's sampling and M4c.3b's ratio row share, and `age(now)` serves the freshness row. The module
   uses only the standard library, so a host tool can carry it. `es.ops.budget_cut.apply_cut(conn, reading, clock)`
   applies §10.5's formula to the current month's row:
   `least(cap, greatest(cap − other_fixed − capper_stop_ratio × gcp_budget, committed + reserved))`, with every term
   from `[budgets]`. It creates missing rows first, locks only that row and logs a warning when the cap changes. It
   returns a `CutResult` for the caller's alert.
9. **Logs.** Each event is one JSON line on stdout with `severity`, `message` and `event` (`capper.written`,
   `capper.ignored`, `capper.not_running`, `capper.failed`, and `capper.stopped` at `ALERT`). Cloud Run turns these
   into `jsonPayload`, and policy A2 (M4c.3b) matches `jsonPayload.event`.

## Consequences

- **RB-7's "start the VM" does not hold for the rest of the month.** Once a month's spend reaches the stop, it stays
  there, because costs only accrue. Each later notification, several a day, stops the VM again if the operator
  started it, until the month turns or the operator also acts on the capper. RB-7's text is M4c.6's; the ledger's
  OPEN FINDINGS carries this.
- **A failed stop alerts no one.** `capper.failed` is not one of A2's matches (§9.11: `ops.alert`, `deploy.failed`,
  `capper.stopped`). A failed write ages the control file, which the freshness row catches. A stop refused by a grant,
  or aimed at `es-drill` after RB-5 deleted it, leaves the file fresh and the VM running. The event is retried and the
  next notification tries again, but nobody is told. Adding `capper.failed` to A2 is a change to §9.11, so it is
  M4c.3b's or the operator's. The ledger's OPEN FINDINGS carries it, with M4c.10's step of setting `capperInstance`
  back to `es-vm`.
- A lower figure that arrives late rewrites the file below 1.0 until the next notification. The cut stands, because
  the cut only lowers the cap and configuration never raises it again. Request-log sampling may lapse for that
  interval.
- Any budget made to publish to `es-budget-topic` is acted on. The program configures only `es-budget`.
- The first `pulumi up` (HUMAN-H18) builds the function under the default build account. That works only while that
  account holds the rights a build needs (Google's list: `logging.logWriter`, `artifactregistry.writer` and reads of
  the source). A project whose default accounts were never granted roles would fail at the build, and the fix would
  then be a builder identity, which needs §9.1 amended. M4c.10's live test is the
  first proof that the trigger, the invoker grant and the archive work together. No `pulumi`, `gcloud` or cloud call
  was made here.
- M4c.3b mounts the file at `CONTROL_FILE` and calls `apply_cut` from its GCP-ratio row; M4c.3a samples while
  `over_budget` holds.

## Alternatives considered

- **Keep the month's highest ratio.** This needs `storage.objects.get`, which §9.1 does not grant, and §9.2 says every
  notification rewrites the file.
- **Act only on `budgetDisplayName == "es-budget"`.** This is narrower than §9.2's "any other".
- **Put the source in the control bucket.** That would mix §9.1's one-object bucket with deploy artefacts.
- **A first-generation function.** Google's table lists Python 3.12 as the newest runtime for the first generation.
- **Unpinned or committed requirements.** Unpinned, the build would resolve transitive packages at deploy time. A
  committed copy would be a second lock to keep in step.
- **Limit the stop right to `es-vm` and `es-drill` by an IAM condition.** §9.1 asks for no narrower scope, and a
  wrong condition would only show in M4c.10's live test.
- **Stop in `STAGING` or `PROVISIONING` too.** That reads more than "if it runs" says. The next notification catches
  an instance that has come up meanwhile.

## Revisit trigger

M4c.10's live capper test fails at the build, the trigger or a grant. Google changes the notification format or
retires `python314`. The operator rules on RB-7's restart within a stopped month. §9.1 gains a build identity. A
second budget is pointed at the topic.
