# ADR-061: M4a.1: the monitor rule, lifecycle, daily cap, secrets and the guard and ping seams

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.1
- **Requirement ids:** REQ-B1-30, REQ-C5-04, REQ-C5-05, REQ-C5-07, REQ-C5-08, REQ-C5-16
- **Spec:** Part 07 §7.1 to §7.5; Part 01 §1.8, §1.9.1, §1.12; Part 03 §3.8.1, §3.9.5; Part 05 §5.3.4, §5.3.6 step 5,
  §5.11; Part 09 §9.8

## Context

M4a.1 builds the monitor endpoints and the rows, states and transitions the sweep (M4a.2), the URL guard (M4a.3) and
delivery (M4a.4, M4b.4) act on. The contract (Notes, "Decisions owned here") asks for a record of the form of each
decision later tickets cite: the predicate expressions and the collapse key, the lifecycle transition functions, the
daily-cap rule and its notice, the webhook-secret primitives and signing set, the URL-guard call point and the ping
port. The spec leaves a few points open, recorded here as well.

## Decision

1. **One match rule, as SQL expressions (`es/monitors/rules.py`).** `lexical_match`, `cosine`, `semantic_match`,
   `collapse_key` and `outlets_pass` return SQL text over the column names the caller passes, so §7.2's sweep and the
   dry run evaluate the same rule. `DRY_RUN_SQL` is built from them. θ is a bind parameter, NULL while the leg is off,
   so `semantic_match` is false then. `leg_state(θ, has_embedding)` gives `off`, `pending` or `on`.
2. **The dry run.** It counts distinct collapse keys among `search_text` rows that are `listable`, in
   `listable_documents`, have `now() - 24 h < published_at <= now()` (bounded on the indexed
   `search_text.published_at`; a future-dated document, §4.7, is not in the last 24 hours),
   pass the outlets and match the per-mode predicate, without `watch_from` or the seen-set. It reads the vector made
   for the request and never calls Voyage. More than 200 is §7.3's 400 on `query.q`; otherwise the request gets
   `monitor-preview`.
3. **Sources.** `sources` and `exclude_sources` are resolved as EP-01 resolves them and stored as outlet ids; the
   response shows `src_` ids. A value that matches no source adds `unknown-source`. A `sources` list in which no
   value matches is refused, 400 on `query.sources`. Storing it would store an empty filter, which means every
   outlet.
4. **The lifecycle (`es/monitors/lifecycle.py`).** `STATES` is §7.4's status table; `EVALUATED` is the sweep's
   predicate over `m` and `a`. `API_FIELDS` derives `evaluated_through` and `last_evaluated_at` (§7.2).
   - **Frozen fields.** A transition out of an evaluated state sets `watch_from = max(watch_from,
     monitor_eval_through)` and `last_evaluated_at = monitor_eval_at`. It uses the evaluated state's own rule: null
     unless `monitor_eval_at` is later than `created_at`. So the API fields read the same before and after the
     transition.
   - **Account suspension.** `webhook_failing` monitors keep their state but stop being evaluated, so their fields
     are frozen too. On unsuspension they get `watch_from` = the clock.
   - **Transition functions.** Each runs in the caller's transaction:
     - `suspend_for_failure` (M4a.4): an `active` monitor becomes `webhook_failing`; nothing is frozen; its
       `pending` deliveries are cancelled (§7.4's event row). A `delivering` row is left to its attempt, so M4a.4
       calls this after writing the triggering attempt's outcome.
     - `master_replaced` (M4a.4): every webhook monitor becomes `secret_reset_required`; fields are frozen only for
       the monitors that were evaluated; `prev_secret_valid_until` is cleared; open deliveries are cancelled.
     - `account_suspended` and `account_unsuspended` (M4b.4). Each locks the account row first, the order EP-08,
       EP-11 and EP-14 take (account, then monitor), so a suspension and an activation run in turn and cannot
       deadlock.

     Elsewhere "open" deliveries are `pending` and `delivering`: a cancelled `delivering` row's attempt finishes and
     its outcome update, which M4a.4 guards on `delivering`, touches no row.
5. **EP-11.**
   - **Plan.** `plan_patch(row, members sent)` decides the plan and raises §7.4's 400s. Each refusal names its member;
     EP-14 is named for `secret_reset_required`.
   - **Before the transaction.** With a `query`, the monitor is read and planned first, so a 404 or a plan's 400
     spends no Voyage call. The URL guard, the Voyage call and, for a re-activation, both caps (a short transaction
     of its own) and then the ping run with no lock held: §7.4's order is URL guard, caps, ping, so a monitor over a
     cap is refused before anything is sent.
   - **Transaction.** When the plan activates the monitor, it takes the account lock and checks both caps. It then
     locks the monitor row and compares the row's (status, reason, channel, URL) with the plan's start. If they
     differ, the request plans once more, then answers 503 with `Retry-After: 1`.
   - **Special cases.**
     - Setting `status` to its current value changes nothing.
     - A new `webhook_url` on `secret_reset_required` or `account_suspended` is 400.
     - A query change sets `watch_from` = the clock. That overrides a pause's frozen value, which can never be later.
     - An EP-11 without a `query` on a non-lexical monitor carries `retrieval-degraded` while its leg is off or
       pending (§7.1), read in the transaction.
6. **The daily cap (`es/monitors/caps.py`).**
   - `record_day(conn, [(monitor, kept, dropped)])` writes the three counters on the transaction's UTC day. A new day
     resets both counts.
   - `used_today` is §7.2's `used_today`.
   - `cap_notice(counters, notices)` adds `monitor-match-cap-reached` with `{day, dropped}` while `dropped > 0`.
   - M4a.2 owns the sweep that calls it and EP-13; M4a.4 owns the deliveries.
7. **Secrets (`es/monitors/secrets.py`).**
   - **Master.** It is the member file `es-app-keys.webhook_master`, read through `SecretFiles`. Its bytes are the
     HMAC key as they are; the §7.5 test vector holds with a master of 32 zero bytes.
   - **Derivation.** `secret_for` derives `whs_` plus base64url (no padding) of HMAC-SHA256(master,
     `whs:<mon_id>:<version>`). `secret_prefix` is its first 8 characters.
   - **Signing.** `signature_v1` gives the `v1` value. `signing_secrets(…, at)` is the current secret first, then
     version − 1's while `at < prev_secret_valid_until`, so after a second rotation only the last two sign.
   - **Idempotent replay.** `rederiver(master)` is the idempotency store's hook: the stored body names the monitor in
     `data.monitor_id`, the record keeps the version, and no secret is ever stored.
   - **Start-up.** The api refuses to start without the master file (`API_SECRETS`).
8. **The seams (`es/monitors/ports.py`).**
   - **The URL guard.** The `UrlGuard.check(url) -> reason code | None` call runs at create (webhook), at a new
     `webhook_url`, at poll → webhook and at re-activation (the stored URL unless a new one is sent). A code is 400 on
     `webhook_url`. Until M4a.3 the guard is `StrictInputOnly`.
   - **The ping.** `PingPort.ping(PingRequest(monitor, url, version, resume_seq))` returns `ok` or a §7.5 failure
     code; a failure is 400 on `webhook_url` with that code. The wire's `last_failure_reason` is an open set listing
     §7.5's fixed codes (`timeout`, `connect`, `tls`, `redirect`, `ssrf_refused`) and `http_410`; any other
     `http_<status>` is a value of the same open set. Until M4a.4 the port is `NoPing`, which answers 503:
     this ticket sends nothing to any URL (I-16).
   - **Wiring.** `MonitorPorts(master, url_guard, ping)` reaches the handlers as `ApiServices.monitors`.
9. **The query embedding (`es/monitors/embedding.py`).**
   - **Create and query change.** One call per create or query change, in every mode, through the search pipeline's
     `QueryEmbedder` (its deadline, budget, opt-out gate and cache), metered by step 11. A degradation stores no
     vector.
   - **`monitor_embed`.** It runs hourly in the embed slot. It fills any monitor whose `query_embedding` is NULL while
     a space is active, guarded on `q` being unchanged. It does not touch `watch_from`, `updated_at` or the cursor.
     Spend is recorded with the monitor's account.
   - **Only the active space is stored.** EP-08, EP-11 and `monitor_embed` write `query_space_id` and
     `query_embedding` only while the vector's space is the active one when the statement runs, and null both
     otherwise (the leg is pending until `monitor_embed` fills it). A transaction that overlaps the switch's commit
     can still keep a vector of the old space; closing that window is the switching transaction's (D-M4a.1-4).
   - **Space switch.** `stage_space_vectors` and `switch_space` are the monitor steps of §5.3.6 step 5: both columns,
     or both NULL. Staging calls the new space's encoder while the old space is still active. §5.3.6's switching transaction is not built: M1.5 built space identity only. `switch_space` joins
     it when it is built (D-M4a.1-4).
10. **Locks.** The account row and the monitor row are taken `FOR NO KEY UPDATE`: enough to serialise one account's
    creations, activations, rotations and suspension, without blocking a foreign-key insert against either row (the
    sweep's `monitor_matches`, for one). Under the account lock, `limits.check` also reads the account's `status` and
    refuses a suspended account with 403 `account-suspended`: admission read it before the lock, and a suspension
    committed in between must not leave an `active` monitor on a suspended account.
11. **Size budget.** The contract's budget is 1,600 changed lines. The code and tests come to about 2,600 (the
    OpenAPI snapshot and the plan baseline excluded); the contract allows about 1,600. Six endpoints, six modules and
    the required tests did not fit. The overrun is recorded here and in the PR rather than cutting a deliverable.

## Consequences

- M4a.2 builds its sweep statement from decision 1's expressions and calls `record_day`, `cap_notice` and `EVALUATED`.
- M4a.3 replaces `StrictInputOnly` with §7.6's guard, and M4a.4 replaces `NoPing` with the signed ping. Until then,
  re-activating a `webhook_failing` monitor answers 503. No monitor can be `webhook_failing` before M4a.4's
  deliveries exist.
- A monitor whose embedding failed is pending, with `retrieval-degraded`, until `monitor_embed` fills it. A hybrid
  monitor whose `query_tsq` is empty is refused unless the leg is on when it is created.

## Alternatives considered

- **Store `sources` as given and resolve them at each sweep.** Lost: the sweep would read the outlet registry for
  every monitor in every window. An unknown value would also change meaning when a source is later added.
- **Store an unresolvable `sources` list as empty.** Lost: an empty filter means every outlet, so the monitor would
  match far more than was asked.
- **Bound the dry run on `listable_documents.published_at` alone.** Lost: the indexed clock is
  `search_text.published_at` (§7.3, O1).
- **Lock the monitor row first in EP-11.** Lost: EP-08 and EP-14 take the account lock first, and taking the locks
  in the same order everywhere avoids a deadlock.

## Revisit trigger

- M4a.2's sweep needs a predicate form these expressions cannot give.
- §5.3.6's switching transaction is built (D-M4a.1-4).
- M4a.4's delivery outcome must update a `cancelled` row, or must cancel the attempt in flight on suspension.
- The master's file format changes from raw key bytes.
