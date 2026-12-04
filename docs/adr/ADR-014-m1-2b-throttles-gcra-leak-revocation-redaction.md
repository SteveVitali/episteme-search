# ADR-014: M1.2b: the per-IP layers and where step 3 runs, the `rate_limits` class registry and `purge_limits`, the revocation function, leak detection, and the redaction filter

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.2b
- **Requirement ids:** REQ-C6-15, REQ-C6-17, REQ-C6-18, REQ-F1-09, REQ-F1-10, REQ-F1-12
- **Spec:** Part 01 §1.3.1, §1.7; Part 03 §3.6.1, §3.8.1, §3.9.6; Part 08 §8.3, §8.4, §8.5, §8.6; Part 09 §9.6; Part 10 §10.5

## Context
M1.2b bounds `/v1` before any data endpoint exists. It builds on M1.2a's authentication outcome, client-IP helper,
`config/edge.toml` and mint function, and on M1.1a's admission hook points. The contract names the decisions it owns,
which later tickets build on:
- the revocation function, which M4b.2 and M4b.4 call and to which M4c.5a adds the safety record;
- the `rate_limits` class registry, to which M4b.1 adds `signup_ip` and `signup_global`;
- `purge_limits`, to which M4b.1 adds `banned_identities`;
- the L2 route classes, to which M4b's pages, `/auth/*` and the public forms attach;
- the redaction filter;
- the throttle keys of `config/edge.toml`.

The spec gives the limits, the statements and the admission order. It leaves the code's shape open, and four points
need a reading:
- what happens at step 3 when step 2 has already refused (§8.6 says "a refusal charges nothing later in it", yet REQ-C6-17
  wants "the 121st 4xx" to get 429, and §8.4 runs a URL key's revocation "after step 3 has admitted the request");
- when a token-bucket throttle that counts outcomes (4xx, failed authentication) refuses;
- what "without a session" means before sessions exist;
- how far URL detection reaches.

## Decision
1. **Where steps 2 and 3 run** (`es/api/app.py`, `es/shell/admission.py`). Both run in the middleware, before routing,
   for every `/v1` request. Step 3 runs whether step 2 admitted the request or refused it; a step-2 refusal is held
   while step 3 runs. A per-IP 429 replaces a held refusal. A detected leak is revoked at step 3 (after the per-IP hook)
   and then refused. Otherwise the held refusal goes out. Nothing after step 3 runs for a refused request.
   - The chain gains `run_per_ip`, and `run_after_transport` now runs steps 4 to 11.
   - Reasons: every request meets L1b, so a flood of 404s or 405s is bounded too. A spent 4xx budget answers 429 even
     to a request that would have been another 4xx (REQ-C6-17's acceptance). §8.4 needs step 3 between detection and
     revocation.
   - L1b and L2 charge only process memory; "charges nothing later" still holds for every database charge.
2. **The per-IP layer** (`es/shell/limits.py` `PerIpLayer`). Token buckets on `es.clock` with capacity equal to the
   rate, L1b's `ip_rate` included (capacity 100, refilled at 10 a second). §9.6's "100 per 10 s" is read as that
   bucket, as §8.5 reads L2's limits: a full bucket admits 100 at once and then 10 a second, so a 10-second window can
   admit up to about 200. The live drive measured the first 429 at the 103rd request of a 0.37-second burst. All of it is in process, keyed by M1.2a's `client_ip` group, and a non-global caller skips it. It has two
   entry points:
   - `admit` (step 3) checks, in order:
     - L1b `ip_rate`, then `ip_inflight` (the slot is held until `finish`);
     - the 4xx throttle: refuses while it is spent;
     - the failed-auth throttle, for a request that carries a Bearer credential not exempt from it: refuses while it is
       spent, then blocks for `block_s`;
     - the request's arrival class: `unauthenticated`, `anonymous_pages`, `auth` or `public_forms` (takes a token);
     - last, for that credential request, a **reservation**: it takes its `failed_auth` token at arrival. That way, up to
       `ip_inflight` concurrent bad keys cannot all pass before the first 401 is counted. REQ-C6-17's "no SQL after the
       first 30" then holds for a concurrent flood too. While reserved tokens are still in flight, a spent bucket refuses
       with `Retry-After: 1` and does not start the block: a legitimate client's parallel first burst is not locked out
       for 60 s.
   - A second `admit` of the same request (a hook installed twice) holds no second slot and charges nothing.
   - `finish` (once the response is known):
     - releases the slot;
     - gives a reservation back unless the request ended 401;
     - records a successful authentication (step 5 accepted the key) in the exemption map, keyed by (address group,
       key SHA-256);
     - charges `failed_auth` for a 401 with a credential;
     - charges `client_errors` for any 4xx except a 429 that L1b or L2 made.
   - A shared-egress address (`shared_egress_cidrs`) gets `shared_egress_factor` × L1b, both rate and in-flight; L2 is
     unchanged.
   - Every map (L1b's included) is a least-recently-seen map of at most `max_entries` (50,000).
   - A refusal on `/v1` is 429 `rate-limited` with `retry_after` and no `quota` member; outside `/v1` it is a plain-text
     429 with `Retry-After`. A per-IP refusal reaches no settlement (step 13): nothing ran, so M3.1's refunds have
     nothing to refund, and REQ-C6-17's "writes nothing for refused traffic" does not depend on them.
3. **Route classes** (`RouteClasses`):
   - `/v1` without a credential: `unauthenticated`;
   - `/auth` and `/auth/*`: `auth`;
   - a POST to a public form path (`/keys/report-leak`): `public_forms`;
   - any other GET or HEAD without the `__Host-es_session` cookie: `anonymous_pages`.
   The cookie is tested for presence, not validity. Validating it costs a statement, and §8.5 makes L2 coarse and
   SQL-free. A forged cookie therefore skips this one class, while L1b and the 4xx throttle still hold. M4b adds its
   form paths here.
4. **GCRA** (`es/shell/limits.py`).
   - The `rate_limits` class registry `LIMIT_CLASSES` holds `api_rate` (1) and `key_mint` (2); no number is reused.
   - §8.5's upsert and `retry_after` SELECT are verbatim.
   - The subject is `HMAC-SHA-256(ip_key, "acct:" ‖ the account id's canonical text)[:16]`.
   - Step 9 is `ApiRate`. It runs on the API pool's autocommit connections and refuses to run on one that is not
     autocommit. It reads `rate_minute` and `rate_burst` of plan `free` through M0.2's loader (M3.1 adds plan
     selection). A refusal carries `quota: "rate_minute"`. An admission leaves `tat` in `ctx.extras["api_rate_tat"]`
     for §8.7's headers (M3.2).
   - `key_mint` gets burst ⌊n ÷ 2⌋ and T = 86,400 s ÷ (n − burst) from `key_mint_daily`. It is charged inside
     `mint_key`'s transaction after the `keys_active` cap, so a creation the cap refuses, or one rolled back, is not
     charged.
   - `mint_key` now requires `ip_key`. `es-admin key create` reads it through the secret-file reader.
5. **`purge_limits`** (`es/shell/purge.py`) deletes `rate_limits` rows with `tat < now() − 23 h` in one fenced step. It
   is hourly in the maintenance slot. It is its own module so the worker imports nothing of the API.
6. **The revocation function** (`es/shell/revoke.py` `revoke_key`). Exactly one of `secret_hash` and `key_id` names the
   key, and the reason must be one of §3.9.6's (`rotation_end` is an expiry, not a revocation). In one transaction it:
   - takes `SELECT … FOR UPDATE` on a live key (`active` or `rotating`);
   - updates `status`, `revoked_at` and `revoked_reason`;
   - writes one `audit_log` row: action `key_revoke`; old status; new status, reason, display prefix, `acc_` id and the
     caller's details (a leak's `source` and `position`).

   A key that is not live returns `None` and writes nothing, so a repeat is a no-op. The caller's details add fields;
   they may not replace the row's own (`status`, `reason`, `display_prefix`, `account`). The API's own actor is
   `system:api`. M4c.5a adds the safety record inside this transaction.
7. **Leak detection** (`es/shell/leaks.py`). Installed `first` in step 2, it checks in this order:
   - **Plain HTTP:** a global address with a scheme other than `https` gets 403 `invalid-request`. Header values,
     query and body are scanned; the detector reads the body itself, up to 16 KiB. Outside `/v1` the middleware applies
     the same rule.
   - **URL (on `/v1` only, as §8.6's step 2):** any credential-named parameter (compared case-insensitively) or any key
     in a query name or value, or in the path. Both raw and percent-decoded text are scanned.

   A key is a match of the scanner regex without its word boundaries whose checksum holds, so a key glued to other text
   (`Bearer%20esk_…`, `esk_…_x`) counts. At most three distinct keys (`MAX_LEAKED_KEYS`) are taken from one request,
   because each costs a revocation transaction and well-formed keys cost nothing to forge. The rest are logged as
   skipped. Detection raises the held refusal. At step 3 the revocation
   hook revokes every live key found, then raises the refusal, whose `detail` claims a revocation only when one
   happened. A database failure is logged as `leak-revocation-failed` and the refusal goes out without the claim.
8. **Redaction** (`es/shell/redaction.py`). `redact()` applies §8.4's four rules:
   - the callback's query is stripped first;
   - credential query values are replaced;
   - `Authorization`, `Cookie`, `Set-Cookie` and `Proxy-Authorization` values are replaced, as header lines, mapping
     entries or ASGI pairs;
   - every key becomes its display prefix. The match is the scanner regex without its word boundaries and with at
     least 20 characters after `esk_` or `esk%5F`, so glued and percent-encoded keys are caught too.

   The credential names are matched wherever a query can be printed: after `?`, `&`, `;`, a space, a quote or `=`, so
   a bare query (`QueryParams('code=…')`) is covered. They are also matched as mapping entries and pairs. A header value
   is replaced whole: a header line to its end, and a quoted value to the quote that closes it.

   `RedactionFilter` sits on **handlers**, not loggers, so it sees every propagating record. It redacts:
   - the merged message (so an argument's `repr` is covered);
   - the exception text;
   - the stack text.

   uvicorn's access records keep their argument tuple, because their formatter unpacks it. The filter is installed by:
   - `configure_logging` (the api process and the worker);
   - `es-admin`'s handler;
   - `python -m es.api`'s uvicorn `log_config`, on every uvicorn handler.
9. **`config/edge.toml`** gains `[l1b]` and `[l2]` (six throttle tables, `max_entries`, `exemption_s`) with §9.6's and
   §8.5's values. The one loader refuses an unknown, missing or non-positive key.

## Consequences
- A refused flood reaches no SQL, and neither does a leaked key past L1b: it is refused 429 and stays live until a
  request with it is admitted, as §8.4 states (O1).
- M1.1a's chain contract changed in one place: step 3 follows a step-2 refusal. The M1.1a test that pinned the old
  trail now asserts `[2, 3]`.
- The plain-HTTP rule makes any test or local client at a global address over `http` answer 403. Starlette's test peer
  (`testclient`) and the Compose bridge are not global, so they are unaffected. `tests.support.api.client` gains
  `address` and `scheme`.
- The worker registry gains `purge_limits`. The schedule-row test now derives its expected list from the registry.
- Size: about 1,330 product and 1,370 test lines changed, against the 1,100 budget (about 20% over); not split. The
  overage is mostly docstrings and the strict loader, plus the review's hardening (the reservation, the leak bound,
  the redaction forms).

## Alternatives considered
- **Run step 3 only after step 2 admits** (the strict reading of "a refusal charges nothing later"). It leaves 404 and
  405 floods outside L1b. It cannot answer REQ-C6-17's 121st 4xx with 429. It needs a separate path for leaks anyway.
- **Apply the failed-auth block to every request from the address.** That would lock out unauthenticated EP-16 callers
  and a shared address's other users, which is what the exemption exists to prevent. The block applies to requests
  carrying a credential.
- **Validate the session for the anonymous class.** It costs a statement per page; rejected for L2 (see 3).
- **Put `purge_limits` in `limits.py`.** The worker would then import the API's problem registry.
- **Run the `key_mint` charge in its own autocommit statement.** A creation refused by the cap would still be charged.
- **A logger-level filter.** It misses records that propagate from child loggers and uvicorn's handlers.
- **Charge `failed_auth` only on a 401** (no reservation). A concurrent flood of up to `ip_inflight` bad keys would pass
  arrival before the first 401 is counted, about 30 + 32 lookups a process.
- **Revoke every key a request carries.** One request could then cost about 70 revocation transactions (a 4 KiB query
  of forged, well-formed keys).

## Revisit trigger
- M3.1 adds plan selection (step 9's plan).
- M4b.1 adds the signup classes and `banned_identities`.
- M4b.2 makes sessions real; reconsider the presence-only cookie test if anonymous-page abuse appears.
- L2 refusals exceed the alert threshold that M4c.3b sets.
- The 2-worker × 2 inexactness of L2 matters.
- More than one leak revocation a week (§8.4).
