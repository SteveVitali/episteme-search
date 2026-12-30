# Part 08 — Platform shell

This part defines who may use the service and how use is counted: GitHub sign-in, sessions, API keys, limits, metering,
the console, the legal pages, and the operator's account commands.

**Sources:** 11_C6 (base); 16_F1 D5, D7, D8, D10, D12 and 17_F2 D1 (amendments); 15_E1 D2 (stages); Q-34, Q-35, Q-38 to
Q-40, Q-42, Q-47 to Q-49, Q-55, Q-65, Q-72 to Q-74, Q-81, Q-86, Q-88, Q-90 to Q-93. "O1" marks a point no note settles,
decided by the synthesis; "O2" one decided by the review.

**Code homes** (layout: Part 11 §11.3): `es/shell/` (oauth, sessions, csrf, keys, limits, admission, metering, usage,
accounts, legal), `es/api/registry.py` (the endpoint registry), `es/vendors/` (the GitHub client), `es/console/`
(Jinja2 pages and one CSS file), `es/ops/` (`es-admin`), `legal/<doc>/<date>.md`, `config/quotas.toml`.

**Tables whose rules live here** (definitions: migration 0001, Part 03 §3.2): `accounts`, `banned_identities`,
`api_keys`, `console_sessions`, `rate_limits`, `usage_events`, `usage_daily`, `quota_counters`. The rules of
`legal_requests` and `audit_log` are Part 02 §2.9's; this part builds the commands that write them.

**Secrets used:** the `cookie_key`, `ip_key` and `identity_key` members of `es-app-keys`, and the OAuth client secret
(storage and rotation: Part 09 §9.8).

| Key | Used for | Effect of rotating it |
|---|---|---|
| `cookie_key` | OAuth binding, PKCE verifier, sign-up cookie, CSRF token | Open forms and in-flight sign-ins fail once; sessions survive. Rotated every 90 days. |
| `ip_key` | every `rate_limits.subject` | All throttles reset; nothing else |
| `identity_key` | `banned_identities.github_id_hash` | Bans stop matching, so it is never rotated while a ban is live |

**`policy_config` keys defined here** (every change is audited, Part 02 §2.3):

| Key | Value | Seed | Changed by |
|---|---|---|---|
| `signup_open` | boolean | `false`; `true` after GATE-G3 (Part 11 §11.9) | `es-admin signup` |
| `signup_min_github_age_days` | integer ≥ 0 | 30 (Q-48) | `es-admin policy set` |
| `console_banner` | `null` or `{"message": string}` | `null` | `es-admin banner` |
| `terms_version`, `aup_version`, `privacy_version` | `{"current", "required", "next", "next_effective_at"}`, versions being `YYYY-MM-DD` (§8.8; O1), and `effective`, each published version's effective date (Q-112; absent reads as none published) | the launch versions | `es-admin terms publish` |
| `secret_scanning_enabled` | boolean | `false`; `true` after H17 (Part 11 §11.8) | `es-admin policy set` |

## 8.1 GitHub identity and sign-up gates

(C6 01–05.) Sign-in is GitHub OAuth with no scope; no email is asked for or stored (Q-38).

**Registered apps** (H11, Part 11 §11.8; owned by the operator's own account, Q-47):

| App | Callback | Use |
|---|---|---|
| `episteme-search` | `https://search.episteme.live/auth/github/callback`, device flow off | production |
| `episteme-search-dev` | `http://127.0.0.1/auth/github/callback` | local runs only; CI uses the fake GitHub (Part 11 §11.4) |

**`GET /auth/github/start`** (a link, not a form):

1. Draw `state` = 32 random bytes, base64url without padding.
2. Set `__Host-es_oauth=<state>; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=600`. Lax, because the cookie rides
   GitHub's top-level redirect back.
3. `code_verifier = base64url(HMAC-SHA-256(cookie_key, "pkce|" ‖ state))`, derived again at the callback, so nothing
   is stored.
4. 303 to `https://github.com/login/oauth/authorize` with `client_id`, `redirect_uri`, `state`, `code_challenge`,
   `code_challenge_method=S256` and `allow_signup=false`, and no `scope` parameter.

**`GET /auth/github/callback`:**

1. Require the `state` parameter to equal the cookie (constant-time compare), and clear the cookie in every outcome.
2. Exchange the code at GitHub with the client secret and the verifier (`Accept: application/json`, 10 s timeout).
3. Call `GET https://api.github.com/user` once, with `X-GitHub-Api-Version: 2022-11-28` (10 s timeout). Keep `id`,
   `login`, `type` and `created_at` in memory only.
4. Revoke the token with `DELETE /applications/{client_id}/token`, without waiting for the answer. The grant stays, so
   the next sign-in is one click. A failed revocation is logged without the token.
5. Decide, in this order:

| Condition | Outcome |
|---|---|
| `type` is not `User` | refused |
| a live `abuse` ban matches the identity | refused |
| an account has this GitHub id | update `github_login` and `last_sign_in_at`, open a session (§8.2); a suspended account gets the read-only console (§8.12) |
| a live `deletion_cooldown` ban matches | refused, naming the reopening time |
| otherwise | go to the sign-up gates |

6. Every failure in steps 1 to 4 renders one generic page. The log line names the failed step and holds no code, state
   or token. The callback is logged without its query.

The account key is the numeric GitHub id; the login is a display value that follows renames. A replayed callback fails
at step 1, because the cookie is gone.

**Sign-up gates.** A first sign-in creates nothing until all gates pass. Each refusal is a plain page that says when to
try again. The budget values are assumed (`config/quotas.toml`, Part 10 §10.5); the age is Q-48.

| # | Gate | Rule | Stored |
|---|---|---|---|
| 1 | Open | `signup_open` is true | nothing |
| 2 | Type | `type == "User"` | nothing |
| 3 | Ban | no live row for `HMAC-SHA-256(identity_key, "gh:" ‖ decimal id)`; live means `expires_at > now()` | the hash, for bans only |
| 4 | GitHub age | `now − created_at ≥ signup_min_github_age_days`; the page names the eligible date | nothing: the GitHub date is never stored |
| 5 | Terms and eligibility | two unticked boxes: "I am at least 18" and "I accept the Terms and Acceptable Use Policy and have read the Privacy Policy" | `tos_version`, `tos_accepted_at`, `eligibility_affirmed_at` |
| 6 | Per-IP budget, charged at submit | GCRA class `signup_ip` (§8.5): T = 8 h, burst 3 | a `rate_limits` row |
| 7 | Global budget, charged at submit | GCRA class `signup_global`: T = 60 s, burst 60 | a `rate_limits` row |

- **The pending identity.** When gates 1 to 4 pass, the callback sets `__Host-es_signup` (Secure, HttpOnly, Lax,
  `Path=/`, `Max-Age=900`) = `base64url(payload) "." base64url(HMAC-SHA-256(cookie_key, "signup|" ‖ payload))`, where
  payload is JSON `{github id, login, issued_at, nonce}`. It is refused 15 minutes after `issued_at`.
- **Submit.** `POST /signup/accept` re-checks the cookie, gates 1 and 3, and the form, then charges gates 6 and 7 in
  that order, then inserts the `accounts` row and opens a session. An abandoned page leaves no row and charges nothing.
- **A global refusal** is the pause: sign-ups resume as the bucket refills, and an alert fires (§8.12). Only the
  operator changes `signup_open` (O1).
- **Lost race.** The insert relies on `accounts.github_user_id` being unique; a conflict signs in to the existing row.
- **Self-deletion** (§8.11) writes a `deletion_cooldown` ban that expires at the next 00:00 UTC. Deleting and
  re-creating an account therefore cannot reset a day's quotas.
- **Ban upsert.** A second ban on one identity keeps the later `expires_at`, and `abuse` replaces
  `deletion_cooldown`, never the reverse (O1). Expired rows are purged hourly.

**Why:** identity needs no scope, the state cookie blocks login CSRF without a table, and quotas multiply with accounts,
so farms are slowed before any row exists. **Revisit when:** more than about 2% of first sign-ins are refused for age,
one /24 holds more than 20 accounts in a week, or MCP adopts OAuth 2.1.

## 8.2 Sessions, CSRF, console headers

(C6 06–08.)

**Session.** `__Host-es_session` carries 32 random bytes (base64url); `Secure; HttpOnly; SameSite=Lax; Path=/`, no
`Max-Age`. `console_sessions` keeps `session_hash` = SHA-256 of the token.

| Rule | Value |
|---|---|
| Absolute lifetime | `expires_at = created_at + 8 h` |
| Idle lifetime | valid while `now() < last_seen_at + 30 min` |
| `last_seen_at` | written at most once a minute |
| Minted | at every sign-in; the session named by the old cookie is deleted (O1) |
| Deleted | sign-out (one row); "sign out everywhere", suspension and account deletion (all of the account's rows) |
| Purged | expired or idle rows, every 15 minutes |

There is no session-signing key. Signing everyone out is `DELETE FROM console_sessions` (RB-6, Part 09 §9.13).

**CSRF, on every console POST,** in this order; a failure is a 403 page and changes nothing:

1. `Sec-Fetch-Site`, when present, is `same-origin`.
2. When it is absent, `Origin` is `https://search.episteme.live`; when `Origin` is absent too, `Referer` starts with
   that origin followed by `/`. With none of the three headers the request is refused.
3. The hidden field equals the first 32 characters of `base64url(HMAC-SHA-256(cookie_key, "csrf|" ‖ session_hash))`,
   compared in constant time. The sign-up form uses the `__Host-es_signup` nonce in place of `session_hash`.
   The one form with neither session nor sign-up cookie (`/keys/report-leak`) relies on checks 1 and 2.

`/internal/github/secret-scanning` is not a console POST: its signature is its authentication (§8.4). `Lax` is the
second fence, not the first, because `search.episteme.live` shares its registrable domain with other hosts.

**Headers on every HTML page:**

| Header | Value |
|---|---|
| `Content-Security-Policy` | `default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'` |
| `Referrer-Policy` | `same-origin` |
| `X-Content-Type-Options` | `nosniff` |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Cache-Control` | `no-store` on `/account*`, `/signin`, `/signup/*`, `/auth/*` and `/keys/*` |

The console ships no JavaScript. A new secret is copied from a read-only input. A later feature that needs client code
takes a nonce-based `script-src`, never `'unsafe-inline'`.

**Why:** server-side sessions can be revoked at once, and re-authorizing is one click, so short lifetimes cost little.

## 8.3 API keys

(C6 09–12.)

**Format** (17_F2 D1):

| Element | Value |
|---|---|
| Alphabet, in value order | `0-9A-Za-z` |
| Body | 43 base62 characters drawn from 256 random bits (62^43 ≈ 2^256.03), left-padded with `0` |
| Checksum | CRC32 of the 43 ASCII characters, base62, left-padded with `0` to 6 characters |
| Key | `esk_` + body + checksum = 53 characters |
| Scanner regex | `\besk_[0-9A-Za-z]{49}\b` |
| `display_prefix` | the first 12 characters |
| `secret_sha256` | SHA-256 of the UTF-8 bytes of the whole key, 32 raw bytes |

Test vector (synthetic; it can never be issued): body `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefg`, checksum
`37cCQ0`, prefix `esk_01234567`, hash `043a463f15aa19828c3dcb5552e37f1c146e54c2fdf3de2c9b867037a6a67af5`. The vector
was recomputed for this part.

- A malformed key or a wrong checksum answers 401 `invalid-credential` before any database read, and counts as a failed
  authentication (§8.5).
- There is no pepper and no slow hash, because the secret has full entropy. The hash input, prefix included and never
  normalized, is frozen for the merge (§8.13).
- Nothing caches keys. A cache would save about 50 µs (measured, 11_C6 F11) and would delay revocation.

```sql
SELECT k.key_id, k.account_id, k.status, k.scopes, k.name, k.display_prefix, k.created_at, k.last_used_at,
       k.expires_at, k.grace_until, s.display_prefix AS successor_prefix,
       a.status AS account_status, a.plan, a.tos_version
FROM api_keys k JOIN accounts a USING (account_id) LEFT JOIN api_keys s ON s.key_id = k.replaced_by
WHERE k.secret_sha256 = $h;
```

**States** (`api_keys.status`):

| From | Event | To | Writes |
|---|---|---|---|
| — | create | `active` | one row |
| `active` | rotate | `rotating` | successor row first; then `grace_until = now() + 7 days`, `replaced_by` |
| `active`, `rotating` | revoke | `revoked` | `revoked_at`, `revoked_reason` |
| `active`, `rotating` | `expires_at` passed (daily job) | `expired` | status only |
| `rotating` | `grace_until` passed (daily job) | `expired` | `revoked_reason = 'rotation_end'` (O1) |

Authentication does not wait for the daily job: it refuses `expires_at ≤ now()`, and `rotating` at or past
`grace_until`, at once. `revoked` and `expired` are final.

`revoked_reason` values: `user`, `operator`, `leak_github`, `leak_reported`, `leak_url`, `leak_http`,
`account_deleted`, `rotation_end`.

**Operations:**

| Operation | Rule |
|---|---|
| Create | Name of 1 to 40 characters. Scopes are a non-empty subset of the six (Part 01 §1.3); the form starts with all six. Optional expiry of 30, 90 or 365 days. Refused at `keys_active` = 3 keys in `active`. Charges `key_mint`. |
| Reveal | The secret appears once, in the POST response itself under `no-store`. There is no redirect, so it is never in a URL. |
| Rotate | `active`, unexpired keys of a non-suspended account. One transaction: insert the successor (same name, scopes, `expires_at`), then `UPDATE … SET status = 'rotating' … WHERE key_id = $k AND status = 'active'`; 0 rows rolls back. Charges `key_mint`. The successor counts toward `keys_active`; the rotating key does not. |
| Grace | Both keys work for 7 days. Responses to the old key carry `credential-rotating` (§8.8). The keys page shows each key's last use and calls a day. |
| Revoke | Saved as a safety record before it commits (Part 03 §3.11): if the upload fails, the console action fails and says so, and the operator has `--mirror-later` (§8.12). Effective on the next request. |
| Expire | Within 7 days of `expires_at`, responses carry `credential-expiring`. |
| Last use | `last_used_at`, at most once a minute, inside settlement (§8.6). |
| Scopes | Immutable; a change is a new key. |

- `key_mint` allows at most n = `key_mint_daily` (10, assumed; Part 10 §10.5) creations or rotations in any 24 hours:
  GCRA with burst ⌊n ÷ 2⌋ = 5 and T = 86,400 s ÷ (n − burst) = 17,280 s (O1). A burst of 10 would admit 19 or 20.
- `keys_active` is enforced under `SELECT … FROM accounts WHERE account_id = $a FOR UPDATE` in the creating
  transaction, so two concurrent creations cannot pass it together (O1).
- **Before the console exists (M1 to M4a),** `es-admin key create` runs the same function as the console, prints the
  secret once to its own standard output, and logs only the display prefix.
- **The operator's account** (S-64): `es-admin account create --github-id <n> --login <name> [--plan <plan>]` inserts
  the `accounts` row with `tos_version = 'pre-launch'`, so the acceptance page appears at the first console sign-in
  (O1). Benchmark quotas are the plan `bench` (Part 10 §10.5).

**Why:** a checksum lets scanners and the service reject garbage offline, and plain SHA-256 keeps Episteme able to
import the same digests.

## 8.4 Leaked keys

(C6 13–15.) There is no email, so a leaked key is killed first and explained in the console second.

| Path | Detection | Result |
|---|---|---|
| GitHub secret scanning | `POST /internal/github/secret-scanning`, behind `secret_scanning_enabled` (flag off: 404) | each matching live key revoked, `leak_github`; `audit_log` records `url` and `source` |
| Anyone who finds a key | form at `/keys/report-leak` | a pasted live key is revoked, `leak_reported` |
| A key in a request URL (Q-49) | admission step 2 (§8.6) | 400 `invalid-request`; a live key is revoked, `leak_url`, and `detail` says so |
| A key sent over plain HTTP | the rule of Part 09 §9.6 | the response defined there; a live key is revoked, `leak_http` |
| Operator | `es-admin key revoke <prefix or key_id>` | `operator` |
| User | the console | `user` |

"Live" means status `active` or `rotating`. Every leak revocation writes `audit_log` and shows a console banner with the
key's display prefix for 30 days. Possession of the secret is authority enough to kill it.

**Secret-scanning verification:**

1. The body is at most the proxy's 64 KiB (Part 09 §9.5).
2. Read `Github-Public-Key-Identifier` and `Github-Public-Key-Signature`. Fetch the public keys from
   `https://api.github.com/meta/public_keys/secret_scanning`, cache them for 24 h, and refetch once on an unknown
   identifier.
3. Verify ECDSA P-256 with SHA-256 over the raw body. An invalid signature, an unknown identifier after the refetch, or
   a missing header answers 401 and touches no key. If the key list cannot be fetched, answer 503 so GitHub retries.
4. For each array item, match `token` by the regex, checksum and `secret_sha256`. Revoke a live key; ignore the rest.
   Answer 200 with an empty JSON array. A repeated delivery is a no-op.

**`/keys/report-leak`.** The page and status are byte-identical for a live, dead, malformed or unknown key. It is
throttled with the public forms (§8.5).

**URL keys.** Step 2 finds a key in any query value or a credential-named parameter (`api_key`, `apikey`,
`access_token`, `token`, `key`). It only detects. The lookup and revocation run after step 3 has admitted the request
and before the 400 is sent, so a flood still reaches no SQL (O1).

**Upload failure.** A revocation whose safety record cannot be uploaded rolls back (Part 03 §3.11) and alerts. The
GitHub endpoint then answers 503, so GitHub retries. A URL key still gets its 400, whose `detail` claims a revocation
only when one happened. The report form answers as always. The operator revokes with `es-admin key revoke
--mirror-later`, or suspends the account first, which commits without its upload and stops every key at once (RB-6, Part
09 §9.13) (O1, O2).

**Log redaction.** Before any log line or error report is written:

- the values of `api_key`, `apikey`, `access_token`, `token`, `key`, `code` and `state` in a query are replaced;
- any match of the scanner regex is replaced by its display prefix, in the URL, headers and messages;
- `/auth/github/callback` is logged without its query;
- `Authorization` and `Cookie` values are never logged.

The proxy's own logs carry no URI, query or header (Part 09 §9.5).

**Blast radius.** An unnoticed key reaches one account's daily quotas, nothing more. Claude spend is bounded per account
by `summary_daily` and `ask_daily`, and globally by the budgets of Part 06 §6.10. **Revisit when:** leak revocations
exceed one a week, or GitHub refuses enrolment (the form then carries the load).

## 8.5 Client IP, throttles, GCRA

(C6 16–18.)

**Client IP.** The client IP is the TCP peer the proxy saw (Part 09 §9.6), read through one helper,
`client_ip(request)`; no other code reads a forwarding header. IPv4 is keyed on the full address and IPv6 on its /64.
A non-global address is not a client: per-IP layers skip it, and account limits still apply. In Postgres an IP exists
only inside a `rate_limits` subject, as an HMAC.

| Layer | Where | Key | Limit | Exactness |
|---|---|---|---|---|
| L1a connections | host firewall | IP and total | Part 09 §9.4 | exact per host |
| L1b requests | API process, before any SQL | IP | `ip_rate`, `ip_inflight`: Part 09 §9.6 | per process |
| L2 coarse | API process, in memory | IP or /64 | table below | at most × 2 (2 workers) |
| L3 exact | `rate_limits` (UNLOGGED) | account, IP HMAC or global | GCRA classes below | exact; a crash resets bursts |
| L3 durable | `quota_counters` | account and UTC day | Part 10 §10.5 | exact, rebuildable (§8.6) |
| L3 global | `spend_budgets` | — | Part 06 §6.9–6.10, Part 05 §5.11 | exact |

**L2 throttles** (assumed; configuration; token buckets with capacity equal to the rate):

| Throttle | Limit per IP | Counts |
|---|---|---|
| Failed authentication | 30 a minute, then 429 for 60 s | every 401 with a credential |
| Unauthenticated `/v1` | 60 a minute | requests with no credential, EP-16 and EP-17 included |
| Anonymous pages (O2) | 60 a minute | requests without a session for HTML, feeds and static files |
| `/auth/*` | 20 per 10 minutes | all requests |
| Public form POSTs | 5 an hour | `/keys/report-leak`; session forms are bounded by `key_mint` (O1) |
| 4xx responses | 120 a minute | every 4xx except a 429 made by L1b or L2, which would extend itself (O1) |

- L2 refuses with 429 `rate-limited` on `/v1` and with a plain page elsewhere, both with `Retry-After`. It writes
  nothing to Postgres for refused traffic.
- **Failed-auth exemption.** Each process keeps a bounded map from (IP, SHA-256 of the key) to the last successful
  authentication. A key that succeeded from that IP in the last 10 minutes skips the failed-auth throttle, so one bad
  client behind a shared address cannot lock out the rest. The lookup of step 5 still runs, so revocation stays
  immediate.
- Each L2 map holds at most 50,000 entries and drops the least recently seen (assumed; O1).

**GCRA.** One `rate_limits` row per `(subject, limit_class)`; `tat` is the theoretical arrival time.

```sql
INSERT INTO rate_limits AS r (subject, limit_class, tat) VALUES ($s, $c, now() + $T)
ON CONFLICT (subject, limit_class) DO UPDATE SET tat = greatest(r.tat, now()) + $T
  WHERE greatest(r.tat, now()) - now() <= $tau          -- tau = (burst - 1) * T
RETURNING tat;                                           -- no row: refused
```

| `limit_class` | Name | Subject (16 bytes unless noted) | T | Burst |
|---|---|---|---|---|
| 1 | `api_rate` | `HMAC-SHA-256(ip_key, "acct:" ‖ account_id)[:16]` | 60 s ÷ `rate_minute` (1 s on `free`) | `rate_burst` (10 on `free`; Part 10 §10.5) |
| 2 | `key_mint` | as class 1 | 17,280 s | 5 |
| 3 | `signup_ip` | `HMAC-SHA-256(ip_key, "ip:" ‖ address or /64)[:16]` | 8 h | 3 |
| 4 | `signup_global` | the bytes of `global-signup` | 60 s | 60 |

The class numbers and subject prefixes are O1.

- **Refused:** `retry_after = ceil(tat − now() − tau)` seconds, at least 1, from one extra `SELECT`.
- **Admitted:** the returned `tat` feeds the header (§8.7).
- The statement autocommits. No transaction spans it and any later admission statement.
- All of an account's keys share its rows, so more keys never multiply a limit.
- **Purge, hourly:** rows with `tat < now() − interval '23 hours'`. `tat` is at most 24 h past the last charge, so a row
  lives at most 48 h after it, and a purged row equals a full bucket (O1).
- `rate_limits` is UNLOGGED: a crash hands everyone one fresh burst, and the hot row costs no WAL.

Measured (11_C6 F11, loaded laptop, PostgreSQL 18.7): 60 requests in 0.23 s admitted 10. One transaction around the
three admission statements reached 109 admissions a second on a hot account; autocommit reached 265. Absolute rates do
not describe the VM; the ratio is why admission autocommits. This statement was re-run against migration 0001 for this
part: 30 immediate calls admitted 10.

## 8.6 Admission order, settlement, reconciliation, endpoint registry

(C6 19–22.)

**Admission.** Every authenticated `/v1` request runs this order; a refusal charges nothing later in it.

| # | Step | Refusal | Database |
|---|---|---|---|
| 1 | L1a host firewall | dropped, no response | — |
| 2 | size, method, media type; detection of a credential in the URL | 413, 405, 415, 400 (Part 01 §1.7) | none here; see §8.4 |
| 3 | L1b and L2 per-IP | 429 `rate-limited` | — |
| 4 | Bearer present; format and checksum | 401 `unauthenticated` or `invalid-credential` | — |
| 5 | key joined to account: status, grace, expiry | 401 `invalid-credential` | 1 SELECT |
| 6 | account suspended | 403 `account-suspended` | — |
| 7 | scope | 403 `insufficient-scope` | — |
| 8 | validation | 400 `invalid-request` and its siblings | — |
| 9 | `api_rate` | 429 `rate-limited` | 1 upsert, autocommit |
| 10 | idempotency claim or replay (Part 01 §1.8) | a replay is served uncharged; 409 or 422 | Part 01 §1.8 |
| 11 | daily quota | 429 `quota-exceeded` | 1 upsert, autocommit |
| 12 | handler | its own problems | its own |
| 13 | settlement | never fails the response | 1 statement |

- **Stages.** Steps 2 to 9 and 12 exist from M1, steps 10, 11 and 13 from M3, step 1 from M4c.
- **Failure.** A database error in steps 5, 9, 10 or 11 answers 503 `service-unavailable` and the handler does not run.
  Step 13 fails open, because admission has already gated the call.
- **EP-05 and EP-06** choose their quota inside step 12, in the order Part 06 §6.8 and §6.10 state. They use the same
  upsert and the same refund.
- **MCP.** Steps 1 to 6 run as middleware, and the scope step runs per tool. Which methods count against `rate_minute`,
  and how a refusal is shown, is Part 07 §7.9 and §7.13. Only a call with an endpoint behind it reaches step 11, on
  that endpoint's daily quota.

**Daily quota.** The guarded upsert and the refund are Part 03 §3.9.1's statements, run in autocommit. `window_start` is
00:00:00Z of the admission's UTC day, read from the database clock once and kept for the request. The refund names the
`window_start` that was charged, so a request that crosses midnight refunds the right day (O1). Limits come from
`config/quotas.toml` by `accounts.plan`.

**Settlement** is one statement and one round trip:

```sql
WITH u AS (
  INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, api_version, endpoint_class,
                            endpoint_id, status, surface, quota)
  VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) RETURNING key_id)
UPDATE api_keys SET last_used_at = now()
WHERE key_id = (SELECT key_id FROM u)
  AND (last_used_at IS NULL OR last_used_at < now() - interval '60 seconds');
```

| Case | Rule |
|---|---|
| JSON response | settle after the handler, before the body is sent |
| SSE response | settle at stream close; a client disconnect still settles and counts |
| Non-2xx outcome | refund every daily unit taken, write no event; a cached negative summary (409) is refunded too. The next two rows are the exceptions |
| 409 after the request's own paid summary call (Part 06 §6.8; O2) | keep the `summary_daily` unit; an event with status 409 and quota `summary_daily`, which the rebuild counts |
| `rerank_daily`, on any outcome (O2) | given back only when the rerank left no `settled` `spend_calls` row (Part 05 §5.11.1), because the rebuild counts settled rows |
| SSE stream that ends in an `error` event | settled as that problem's status, so it is refunded (O1) |
| Ask refusal (2xx) | counts as Part 06 §6.10 states |
| Idempotent replay | an event of class `unmetered` under the endpoint's own id, `units = 0`, `quota = NULL`; no daily charge (O1) |
| Unmetered authenticated call | an event with class `unmetered`, `units = 0`, `quota = NULL` |
| EP-16, EP-17 | no event |
| Settlement error | log `usage-write-failed`, alert (§8.12), send the response |

- `called_at` is the clock reading that chose `window_start`, so ledger days and counter days agree (O1).
- `call_id` equals `Episteme-Request-Id` (Part 01 §1.4). Events hold no query text and no IP.
- `usage_events` is append-only. The daily `retention` job (Part 03 §3.6, §3.8) folds each closed day into `usage_daily`
  with an upsert that replaces the day's row, so a repeat changes nothing. Retention: Part 02 §2.12.

**Nightly check** (`quota_check`, 03:30 UTC, of the closed day). It joins the day's `quota_counters` with the rebuild
query of Part 03 §3.9.1 in a full outer join on account and quota. `drift` is the counter minus the rebuilt value.

- **Expected drift** per row is 0 to the number of admissions in flight at a crash: a counter was charged and its event
  was lost.
- **Alerts:** any negative drift, or a day's total positive drift above 20 units (assumed, in configuration).
- The check reports; it does not rewrite counters of a closed day.
- **Restore gate.** Today's counters are rebuilt by the gate of Part 03 §3.11 with the same query.
- The check and the rebuild join `accounts`, so a deleted account's remaining events are no drift (§8.11; O1).
- Measured (11_C6 F11): 500,000 events compared in 0.34 s, one planted mismatch found. The statements of this part
  were run once against migration 0001 on PostgreSQL 18.7.

**Endpoint registry.** `es/api/registry.py` is the single source for routes, OpenAPI `x-episteme-*` members, scopes, the
MCP tool map and the ledger's id, class and units. The entries and the catalog's quotas, classes and units are Part 01
§1.2. The ledger adds four rules:

- `endpoint_id` is the number in the EP id. `units` follow the class: `cached_read` 1, `live_read` 2, `list_page` 2,
  `synthesis` 100, `unmetered` 0. No v1 endpoint uses `cached_read`.
- An MCP `tools/call` writes its REST twin's `endpoint_id`, class and units with `surface = 'mcp'`.
- The MCP methods that Part 07 §7.13 lists as unmetered write `endpoint_id` 18, `unmetered`.
- `quota` holds one class: `ask_daily` for an Ask that called Claude, `search_daily` for an Ask that did not.

**Why:** autocommit admission keeps the hot row's lock short, the unlogged check runs before the durable counter, and
one settlement statement cannot leave an event without its key's last use. **Revisit when:** settlement exceeds about 50
rows a second, or a paid tier bills units.

## 8.7 Quota headers and EP-15

(C6 23.) The `Episteme-Quota` syntax and the EP-15 wire shape are Part 01 §1.13's. This section says where the numbers
come from.

| Member | Source |
|---|---|
| `rate_minute` in the header | `limit` = `rate_minute` of the plan; `remaining = max(0, floor((tau − (tat − now())) / T) + 1)`; `reset = ceil(max(0, tat − now()))`, from the `tat` step 9 returned |
| a daily quota in the header | `limit` from `config/quotas.toml`; `remaining = max(0, limit − used)` from step 11's `used` (0 left on a refusal); `reset` = seconds to 00:00Z |
| `rerank_daily` | in the header only when it bites (S-14; Part 05 §5.11) |
| EP-15 `key` | the calling key's row; no GitHub identity |
| EP-15 `quotas[]` | the four daily quotas (`search_daily`, `read_daily`, `summary_daily`, `ask_daily`) from today's `quota_counters` (0 when absent), `resets_at` the next 00:00Z; `monitors_active` from a count of the account's active monitors. `rate_minute` is not listed (S-13) |
| EP-15 `llm_features` | per feature (`ask`, `summary`), Part 06 §6.10's suspension test |

- `rate_minute`'s `remaining` describes the burst, so on `free` it is at most 9 after a call; `limit` is the sustained
  rate.
- EP-15 charges only `api_rate`, reads the same rows the headers report, and shows no dollar figure.
- On a multi-quota call, such as an Ask, the header lists every quota the request touched.
- A refunded call's header shows the counter after its admission, not after its refund; EP-15 shows the refunded value
  (O1).

**`/account/usage`** shows today's quotas, 30 days per key and endpoint class (`usage_daily` plus today's
`usage_events`), and each key's last use. It shows no query text and no IP address.

## 8.8 Notices and terms changes without email

(C6 29, 30.) Four channels replace email (Q-38).

| Channel | Carries |
|---|---|
| Console banners, derived from state at render | a leak revocation in the last 30 days; a key in grace or within 7 days of expiry; a suspended monitor (Part 07 §7.4) with its reason; a pending terms version; an account suspension; suspended LLM features; `console_banner` |
| `/changelog`, `/changelog.atom` | terms, quotas, API versions, incidents, built from `CHANGELOG.md` |
| API notices | the four codes below |
| Status line | on every console page |

**API notice codes** (the notice shape and the open set are Part 01 §1.6's). Each appears on success envelopes, at most
once in a response; MCP passes it through (Part 07 §7.11).

| Code | Sent when | `details` |
|---|---|---|
| `credential-rotating` | the calling key is `rotating` | `grace_until`, `successor_prefix` |
| `credential-expiring` | the calling key has `expires_at` within 7 days | `expires_at` |
| `terms-update` | a `next` version is published and the account has not accepted it | `version`, `effective_at`, `url` |
| `service-notice` | `console_banner` is not null; `message` carries its text | — |

**Terms changes.** The four version members mean: `current`, the text in force; `required`, the newest material version
in force; `next` and `next_effective_at`, a published material version that is not yet in force. Readers treat `next` as
`current` and `required` from `next_effective_at` on, so no job has to run at that moment. `effective` maps each
version ever published to the date `--effective` gave it (Q-112), so a page shows when a version took effect, which
need not be the date in its name.

- `es-admin terms publish <doc> <version> --effective <date>` refuses an effective date less than 30 days away. With
  `--editorial` it changes `current` only and sends no notice.
- **Acceptance.** An account has accepted when its `tos_version` is a date on or after `required`; `pre-launch` never
  is. An account that has not accepted sees the acceptance page as the first page of its session. Sign-out, export and
  deletion stay reachable from it. Accepting writes `tos_version` and `tos_accepted_at`.
- **During the notice** the page offers `next` and can be deferred; after the effective date it cannot (O1).
- **API use is not blocked.** The terms say that continued use after the effective date is acceptance (C-10's working
  default, Q-40).
- The Terms incorporate the Acceptable Use Policy, and `tos_version` records the Terms version alone. A material change
  to the Acceptable Use Policy therefore ships with a new Terms version (O1). A material privacy change gets the same
  30-day notice, with no acceptance record.

## 8.9 Console, docs, coverage, changelog

(C6 25, 26.) The API application renders every page with Jinja2 and one CSS file.

| Path | Access | Purpose |
|---|---|---|
| `/` | public | what the service is, a quickstart, sign-in |
| `/docs/*` | public | Markdown rendered at build time; endpoint reference generated from the OpenAPI document; quotas from configuration; MCP setup (Part 07 §7.9); errors (Part 01 §1.7) |
| `/coverage` | public | below |
| `/changelog`, `/changelog.atom` | public | §8.8 |
| `/legal`, `/legal/{terms,acceptable-use,privacy}`, `/legal/<doc>/<version>` | public | §8.10 |
| `/keys/report-leak` | public, throttled | §8.4 |
| `/signin`, `/auth/github/{start,callback}`, `/signup/accept` | public | §8.1 |
| `/account` | session | keys, today's quotas, banners, monitors (read-only; writes stay in REST) |
| `/account/keys`, `/account/keys/{key_id}/{rotate,revoke}` | session, CSRF | §8.3 |
| `/account/usage`, `/account/export` | session | §8.7, §8.11 |
| `/account/delete`, `/signout`, `/account/sessions/revoke-all` | session, CSRF | §8.11, §8.2 |
| `/internal/github/secret-scanning` | GitHub signature | §8.4 |

These paths are outside the endpoint registry and the OpenAPI document. A console path answers HTML, errors included;
the problem format of Part 01 §1.7 covers `/v1`.

**Docs build.** The build fails on a broken internal link, or on an OpenAPI operation absent from the reference. Nothing
is fetched from a content-delivery network and nothing renders in the client.

**`/coverage`** reads `outlets` and `outlet_window_stats` through the query that backs EP-07, cached for 10 minutes. The
window it names is `window_days`. It says:

1. **What the corpus is.** US English-language news from Common Crawl's CC-NEWS, credited, over the last `window_days`
   days. Articles usually appear about 3 hours after publication (measured median, 01_A1 F2). The page shows
   `ingested_through` (Part 01 §1.6).
2. **In the corpus.** Every in-scope outlet with live documents: name, domain, scope, documents in the window, newest
   document, and whether summaries and Answer use it. Totals sit above the table.
3. **Not in the corpus.** Many national outlets ask Common Crawl not to crawl them. They are absent; the move to
   Episteme's corpus that was to bring them is withdrawn (Q-114). The registry's `ccbot_disallowed` outlets (64 rows, 61 of them in scope) are listed with the
   date the registry was read. The registry has 439 rows, 426 in scope and frozen (Q-51); nothing re-reads robots.txt
   (Q-42). Aggregators (Q-31) and non-English outlets (Q-32) are excluded by policy.
4. **Teaser only.** Wire copy and paywalled pages carry metadata and teaser only and never feed summaries or Answer
   (Q-33).
5. **Removal and opt-out.** A link to `/legal`.

The counts in item 3 are rendered from the registry, not typed into the template.

## 8.10 Legal pages and intake

(C6 27, 28.) Legal texts are versioned Markdown files, `legal/<doc>/<YYYY-MM-DD>.md`, for `terms`, `acceptable-use` and
`privacy`. Each page shows its effective date and links to earlier versions. The clauses are those of Part 02 §2.14,
with C-1 to C-15 at their working defaults (Part 02 §2.15).

**Versions and dates** (Q-112). A version is named by the date its file was written, and its effective date is the one
`es-admin terms publish` gives it (§8.8), so an effective date chosen at launch needs no new file and no change to the
code. An approved file is never edited: a change is a new version, approved again (H14). A draft that was never
published and is older than a newer version of its document is neither listed nor served, and stays in the
repository as a record.

**Placeholders.** Rendering fails at start-up in production while any remains: `{{ENTITY_NAME}}` (Q-39; until the
entity exists, the operator's own name, Q-112), `{{LEGAL_EMAIL}}` (the one contact address for legal, privacy and
abuse mail, Q-112; `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render the same value) and `{{MAIL_PROVIDER}}`. Their
values are supplied at deploy (H13 and Part 11 §11.8) and stay out of the repository. `{{DMCA_AGENT}}`,
`{{DMCA_REGISTRATION_DATE}}` and `{{GOVERNING_LAW}}` have no value until the entity exists, and no text in force uses
them (Q-112). The launch check also fails on a stand-in value: an address at a domain reserved by RFC 2606 or RFC
6761 (`.invalid`, `.example`, `.test`, `.localhost`, `example.com`, `example.net`, `example.org`), or a value that
says it is pending (Q-112).

| Page | Contents beyond Part 02 §2.14's clauses |
|---|---|
| Terms | 30-day notice through the channels of §8.8; continued use after the effective date is acceptance |
| Acceptable use | none |
| Privacy | the table of §8.11 verbatim; the rows below; contact |
| `/legal` | the DMCA agent and its address once one is registered; until then, that no agent is registered yet and the address for notices, with no claim of a registration or a safe harbor (Q-112); what a notice, a publisher request and an AI-output report must contain (Part 02 §2.9), and the address for each; that a publisher request comes from the outlet's own domain (Q-91) and that only a DMCA notice that lacks an element but identifies the work, the material and a contact gets one reply (Q-92); optional transparency counts (Part 02 §2.9) |

| Privacy topic | Text, beside the processors, flows and evaluation vendors of Part 02 §2.10 and §2.14 |
|---|---|
| Certificate authority | Let's Encrypt receives only the hostname; the certificate is public |
| Ask retries | a request sent with an `Idempotency-Key` has its question and answer kept 24 hours (Q-65) |
| Snapshots | whole-disk snapshots can hold those records, and the rows of §8.11, for up to 14 days (Q-72) |
| Network data | request logs with IP and query text 30 days; addresses blocked for abuse at most 30 days; the proxy's error log holds address and status, no URI, 30 days |
| Cookies | `__Host-es_session`, `__Host-es_oauth`, `__Host-es_signup`; no others |

No page mentions a publisher blurb while its switch is off (Q-22), and there is no crawler information page, because
there is no crawler (Q-42). `/legal` and `/coverage` explain CC-NEWS and how a publisher blocks CCBot.

**Intake** is email (Q-81, Q-86). The operator enters each demand with `es-admin legal add`, which writes
`legal_requests` (columns and enumerations: 0001; checklists and workflow: Part 02 §2.9).

| `kind` | What `legal add` asks for |
|---|---|
| `dmca_notice` | the target URLs, and each element of §512(c)(3)(A) for `statements`; a missing one gives `needs_info`, and when (ii) to (iv) are present the command prints that the one reply is due and its date; `legal replied <id>` records in `statements` when it was sent, once (Part 02 §2.9) |
| `publisher_request` | the domain, the scope and effect wanted, and for `verification` the DMARC result of the email, the only proof for every scope (Q-91; Part 02 §2.9) |
| `ai_output_report` | the request id or URL, to `target_urls` or `notes` |
| `privacy_request`, `other` | free text and the target URLs |

- The command prints the request id, which the one template reply of Part 02 §2.9 quotes; the service sends no mail
  (Q-92). Request text is never shown publicly and is escaped wherever the operator reads it.
- A suppression command, and `outlet flag --request`, that cites a `publisher_request` refuses it when its
  `verification` shows no DMARC pass, and refuses a scope outside the domain that `verification` records (Q-91).
- Decisions write suppressions (Part 02 §2.8). Rows are kept 3 years after close and are in the hourly user-state copy
  (Part 03 §3.11).

## 8.11 What is stored about users; deletion; export

(C6 24.) This table is the privacy policy's "what we store" section, verbatim. A schema test fails when a user-linked
column is missing from it.

| Store | Fields | Kept |
|---|---|---|
| `accounts` | account id, GitHub id, GitHub login, created, last sign-in, terms version and time, eligibility time, status, suspension time and reason, plan | while the account exists |
| `api_keys` | key id, SHA-256 of the key, prefix, name, scopes, status, created, last used (minute precision), expiry, grace end, revoked time and reason, successor | while the account exists |
| `console_sessions` | SHA-256 of the token, account id, created, last seen, expiry | at most 8 hours, then until the next 15-minute purge |
| `usage_events` | call id, account and key ids, time, endpoint id and class, units, status, latency, API version, surface, quota class; no query text, no IP | 35 days |
| `usage_daily` | per day, account, key and endpoint class: calls, units | 13 months |
| `quota_counters` | per account, quota and day: units used | 35 days |
| `rate_limits` | HMAC of the account id or the IP prefix (never a raw IP), a timestamp | at most 48 hours after the last use |
| `banned_identities` | HMAC of the GitHub id, reason, time, expiry | abuse: 12 months; cooldown: until the next 00:00 UTC |
| `monitors`, `monitor_matches`, `webhook_deliveries` | query, filters, webhook URL, matches and delivery state (Part 07) | monitors while they exist; matches as Part 02 §2.12 |
| `search_sets`, `inflight_leases` | account id, ranked document ids, a hash of the parameters; a lease and its expiry | 30 minutes; minutes |
| `idempotency_records` | account id, hashes, the saved response, which for Ask holds the question and the answer | 24 hours |
| `spend_calls` | account and key ids, call costs and token counts, document ids; no prompt text | 13 months |
| `legal_requests` | requester contact details and the request | 3 years after close |
| Intake mail, in the operator's mailbox at the mail provider | the sender's address, the message and any template reply | 3 years after the request closes |
| `audit_log` | operator actions naming an account id | 3 years |
| Request logs | ids, endpoint, status, latency, client IP, query text (search and Ask) | 30 days |
| Proxy error log | address and status; no URI | 30 days |
| Blocked addresses | address, reason, expiry | at most 30 days |
| Disk snapshots, safety records, user-state copies | images of the rows above | at most 14 days |

**Never stored:** the GitHub token, email, name, avatar, biography or followers; the GitHub account's creation date; key
secrets; raw IPs in Postgres; query text outside the request log, monitors and idempotency records.

The retention values are Part 02 §2.12's; the table repeats them because the policy publishes it. The window of Part 03
§3.5 does not apply to user data.

**Self-deletion** (`/account/delete`, login retyped), in one transaction:

1. Revoke every live key with `account_deleted`, and save the deletion as a safety record (Part 03 §3.11); a failed
   upload aborts.
2. Delete the account's `usage_daily`, `quota_counters`, `search_sets` and `inflight_leases` rows, and set
   `spend_calls.account_id` and `key_id` to NULL.
3. Delete the `accounts` row. Keys, sessions, monitors with their matches, and idempotency records go with it.
4. Upsert the `deletion_cooldown` ban, for a suspended account too: it gets no 12-month ban (Q-88). Only the operator's
   `account terminate` writes an `abuse` ban.

Afterwards, in the live database, only `usage_events` (35 days) and `audit_log` (3 years) hold the account id, and no
row there links it to a person. The request log holds it beside the client IP and query text for up to 30 days, and
backups hold it for up to 14 days. The nightly check, the roll-up and the rebuild skip it. A request in flight at
deletion may still write one event. Safety records, copies, snapshots and logs age out as tabled, and a restore applies
the deletion again (Part 03 §3.11). The delete order was run against migration 0001 for this part.

**Export** (`/account/export`) returns one JSON file: the account row, key metadata without hashes, monitors, and 13
months of `usage_daily`. Request logs are not exported; they age out in 30 days.

**Dormant accounts** are not deleted at launch.

## 8.12 Operator commands and abuse alerts

(C6 31, 32.) `es-admin` runs inside the API container, over the operator's SSH path (Part 09 §9.13), and connects as
`es_api`, whose rights (Part 03 §3.2.3) cover every command below; no command uses `es_owner` (O2). Each change takes
`--reason` where shown and writes `audit_log` in the same transaction. A command that writes a safety record fails when
the upload fails. A key revocation, a suppression, an AI-output purge, an `outlet flag` or a restricting `policy set`
repeated with `--mirror-later` and a reason commits; the worker uploads the record, and an alert stands until it has
(Part 03 §3.11; O2).

| Command | Effect |
|---|---|
| `account show <login or acc_id>` | prints the account, key prefixes, today's quotas, 7 days of usage |
| `account create` | §8.3; M1 |
| `account suspend --reason`, `account unsuspend --reason` | sets `status` and the suspension fields, deletes the sessions. The API and MCP answer 403 `account-suspended`; monitors follow Part 07 §7.4. A suspension commits even when its safety record cannot be uploaded, and the worker retries the upload (Q-93); lifting one writes none |
| `account plan <login or acc_id> <plan> --reason` | sets `accounts.plan` to a plan of `config/quotas.toml` (Part 10 §10.5): an unknown plan is refused, the plan it already has writes nothing, and the next request reads the new plan's quotas; §10.13's benchmark sets `bench` and returns the account to `free` with it; M4c.10c (Q-111) |
| `account terminate --reason` | revokes the keys, deletes the account (§8.11) and bans its identity for 12 months as `abuse` |
| `key create`, `key revoke <prefix or key_id> [--mirror-later]` | §8.3; `revoke` refuses an ambiguous prefix and lists the matches |
| `signup pause`, `signup resume` | `signup_open` |
| `policy set <key> <value> --reason [--mirror-later]`, `policy show` | the audited command of Part 02 §2.3; the blurb switch-off, a lower blurb cap and a lower `verbatim_guard_k` write a safety record (Q-90) |
| `ai-output purge`, suppression commands `[--mirror-later]` | Part 02 §2.8, §2.9; the pointer erase of Q-73 is part of a suppression command (§2.7); a purge writes a `purge_output` safety record (Part 03 §3.11.1; Q-90) |
| `outlet flag <domain> <crawl_blocked, blurb_off or summary_disabled> <on or off> --reason [--request <id>] [--mirror-later]` | Part 02 §2.4: sets or clears one flag under the rights lock and re-resolves the outlet's documents; M1.3. `--request` cites a `legal_requests` row and is checked like a suppression command's `request_ref` (§8.10); M4b.4 |
| `registry load <n> --reason`, `registry show` | Part 02 §2.4: loads the image's committed version `n` under the rights lock; a refusal exits and names it; `show` prints the stored versions and the image's files; M4c.10b (Q-110) |
| `backfill seed [--file <path>]`, `backfill reset --reason` or `--dry-run`, `ingest-file skip <path> --reason` | Part 04 §4.14; M0.8; `backfill reset` M4c.10b (Q-110) |
| `job cancel <id> --reason` | sets a job `cancelled` (Part 03 §3.8); M0.8 |
| `llm clear-vendor-block` | Part 06 §6.10 |
| `banner set <text>`, `banner clear` | `console_banner` |
| `terms publish <doc> <version> --effective <date> [--editorial]` | §8.8 |
| `legal list`, `show`, `add`, `state <id> <state>`, `replied <id>` | §8.10; the transitions and the one reply of Part 02 §2.9 |
| `es-edge status`, `block`, `unblock`, `shut`, `resume` | host commands (Part 09 §9.6); each change is logged with a reason |

A suspended account can still sign in. Its console is read-only and shows the reason; sign-out, export and deletion
work (O1).

**Alerts**, sent to the channel of Part 09 §9.11:

| Condition | Threshold (assumed) |
|---|---|
| Sign-ups | the global limiter refuses, or more than 50 accounts in an hour |
| Leak revocations | more than 5 in a day |
| `usage-write-failed` | any |
| Counter drift | §8.6's bounds |
| Secret-scanning signature failures | more than 10 in an hour |
| L2 failed-auth refusals | more than 1,000 in an hour |
| Edge | `edge-flood`, `edge-mode`, `client-ip-lost`, `egress-half`, `egress-shut`, `cert-days-left` and A6, as Part 09 §9.11 defines them |

The sign-up-wave runbook is RB-C6-1 (Part 09 §9.13). **Revisit when:** abuse work takes more than one operator a week.

## 8.13 Merge alignment

(C6 33; 34 withdrawn.) Episteme models an API customer as an organization of kind `individual_api`, and its users are
Google-only today (11_C6 F8). The service keeps three things stable so that a merge moves accounts and keys without
re-issue.

**The merge is withdrawn (Q-114).** With §11.12's switch-on withdrawn no merge is planned: E-6 and E-7 below stay
recorded and are scheduled by no ticket or round. The three rules of the "Rule now" column stay in force (REQ-C6-33).

| Item | Rule now | At the merge (Episteme's work, recorded in Part 11 §11.11; withdrawn, Q-114) |
|---|---|---|
| Account to organization | All user state is keyed on `account_id` (UUIDv7), never on the GitHub id or login. `github_user_id` is the durable identity. The Terms allow the move. | **E-6:** Episteme adds GitHub sign-in linked by GitHub id only. Each account becomes a User and `Org(org_<account uuid>, name = login, individual_api)` with that user as owner. Ledger, keys and monitors re-key under the same UUID; terms acceptance carries over; notice 30 days ahead (§8.8). |
| `esk_` keys | The hash input stays byte-identical: prefix included, no normalization (§8.3). | **E-7:** import with `hashed_secret = hex(secret_sha256)` and the organization above. Scopes map one to one. `rotated_from_key_id` is `replaced_by` reversed; a rotating key's `expires_at` is `grace_until`. No user re-issues a key. Fallback: a forced 7-day dual-active rotation with `credential-rotating` notices. |
| Source item | `home_jurisdiction` is `{country: "US", level, subdivision: null}` (Part 01 §1.9; S-11), where the registry's `scope` gives the level: national, government, wire → `federal`; state → `state`; local → `local`. | Episteme's list emits `source_id` beside `logical_id` and adopts or ignores the additions. |

Units in `usage_events` are Episteme's weights (§8.6), so the ledger imports without conversion. The edge needs no
agent policy for MCP clients, because no third party sits in front of the service (REQ-F1-25, Part 09 §9.6).

## 8.14 Requirements

Levels and stages are those of the requirement index (Appendix A).

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-C6-01 | MUST | M4b | GitHub OAuth follows §8.1: no `scope`, `allow_signup=false`, PKCE `S256`, and `state` bound to `__Host-es_oauth` (Lax, 600 s), with no server-side state table. | With the fake GitHub: the authorize URL has no `scope`; a foreign `state`, a missing cookie and a replayed callback each fail with the one generic page. | 11_C6 D1; Q-38 |
| REQ-C6-02 | MUST | M4b | The GitHub token serves exactly one `GET /user` and is then revoked (`DELETE /applications/{client_id}/token`). The token, code and state never reach the database, a log, a session or any cookie but the binding one. | The fake records the revocation; a canary token is absent from every table, the journald output and the response headers. | 11_C6 D1 |
| REQ-C6-03 | MUST | M4b | Accounts are keyed on the numeric GitHub id; `github_login` is refreshed at sign-in; `type` is `User`. | A renamed login keeps its `account_id`; an `Organization` and a `Bot` are refused. | 11_C6 D1 |
| REQ-C6-04 | MUST | M4b | The sign-up gates of §8.1 all pass before any row exists: GitHub age (default 30 days), the ban list, the per-IP and global GCRA budgets charged at submit, and terms plus eligibility. The GitHub date is not stored. | A 29-day-old account is refused with its eligible date; a 4th sign-up from one IP within 8 hours of three is refused; an abandoned acceptance page leaves no row and no charge; the schema has no GitHub-date column. | 11_C6 D2; Q-48; O1 (the 8-hour form of the IP test) |
| REQ-C6-05 | MUST | M4b | A self-deleted identity cannot sign up again before the next 00:00 UTC. | The same day: refused with the reopening time; the next day: allowed, with fresh quotas. | 11_C6 D2 |
| REQ-C6-06 | MUST | M4b | Sessions follow §8.2: a 256-bit token in `__Host-es_session` (Secure, HttpOnly, Lax, Path=/), only its hash stored, idle 30 min, absolute 8 h, minted at each sign-in, deleted on sign-out, "everywhere", suspension and deletion. | Clock fixtures at 29 and 31 minutes idle and at 8 h; a stolen hash cannot authenticate; "everywhere" ends every other session. | 11_C6 D3 |
| REQ-C6-07 | MUST | M4b | Every console POST passes Fetch Metadata, then `Origin` or `Referer`, then the derived synchronizer token (§8.2). | A cross-site, foreign-origin, header-less or wrong-token POST is a 403; a same-origin form succeeds. | 11_C6 D3 |
| REQ-C6-08 | MUST | M4b | Console pages carry no JavaScript and the headers of §8.2; account pages are `no-store`. | A route crawl finds no `<script>` and every header. | 11_C6 D3 |
| REQ-C6-09 | MUST | M1 | Keys use the one format of §8.3. A malformed key or a wrong checksum is a 401 with no database read. | Generated keys match the scanner regex; the vector's checksum, prefix and hash are reproduced; a one-character mutation fails with zero SQL statements (statement counter). | 11_C6 D4; 17_F2 D1 |
| REQ-C6-10 | MUST | M1 | `secret_sha256 = SHA-256(UTF-8(full key))`, and its hex equals Episteme's `ApiKeySecrets.hash`; no secret is stored. | A cross-check vector; no secret column; a canary key is absent from tables and logs. | 11_C6 D4, D14; 17_F2 D1 |
| REQ-C6-11 | MUST | M4b | The key lifecycle follows §8.3: reveal once in the POST response under `no-store`; at most 3 `active`; `key_mint` at most 10 a day; successor-first rotation with a 7-day grace; revocation effective at the next request; no auth cache. | Both keys work at day 6 and the old one fails at day 8; a revoked key fails on its next call with no restart; the secret cannot be fetched again; a 4th active key is refused; an 11th mint within 24 h is refused. | 11_C6 D4; O1 (GCRA form of `key_mint`) |
| REQ-C6-12 | MUST | M1 | Before the console exists, `es-admin key create` mints keys through the console's code path. | A CLI test mints a working key and prints it once; the log holds only its prefix. | 11_C6 D4; S-64 |
| REQ-C6-13 | SHOULD | M4b | The secret-scanning endpoint of §8.4: ECDSA P-256 verification over the raw body, revocation (`leak_github`), audit, 2xx; behind `secret_scanning_enabled`. | Vectors signed with a test key pair; a bad signature is a 401; a match is revoked and its banner shows; flag off is a 404. | 11_C6 D5 |
| REQ-C6-14 | MUST | M4b | `/keys/report-leak` revokes a pasted live key and answers identically in every case; it is L2-throttled. | The responses for live, dead and garbage keys are byte-identical; the live key is revoked. | 11_C6 D5 |
| REQ-C6-15 | MUST | M1 | The request logger redacts credential parameters and `esk_` matches from URLs, and logs the OAuth callback without its query. A live key in a URL is revoked at once (`leak_url`, Q-49). A live key sent over plain HTTP in a header, query or body is revoked at once (`leak_http`, Part 09 §9.6). Proxy logs carry no URI, query or header (Part 09 §9.5). | A canary key and code are absent from journald; a live key in a query gets a 400 and is dead on its next call, with an audit row; the same for a live key over plain HTTP in each position. | 11_C6 D5; 16_F1 D8; 17_F2; Q-49 |
| REQ-C6-16 | MUST | M1 | Client IP is the TCP peer seen by Caddy, delivered as the `X-Forwarded-For` value Caddy writes and trusted only from Caddy's address; IPv6 by /64; IPs reach Postgres only as an HMAC. | v4, v6 and same-/64 tests; client-sent forwarding headers change nothing; a schema scan finds no IP column. | 16_F1 D5 |
| REQ-C6-17 | MUST | M1 | The L2 throttles of §8.5 run in process and write nothing to Postgres for refused traffic. `ip_rate` and `ip_inflight` (Part 09 §9.6) run before them and before any SQL. A key valid from that IP in the last 10 minutes skips the failed-auth throttle. | 1,000 bad-key requests from one IP, by keys not seen before: 429 after 30, and no SQL after the first 30. After 31 bad keys, a key known from that IP gets 200, an unknown key 429, a revoked known key 401. From one IP, the 61st unauthenticated `/v1` request in a minute (EP-16 included), the 61st anonymous page, the 21st `/auth/*` request in 10 minutes and the 121st 4xx each get 429 with `Retry-After`; a 429 from L1b or L2 does not count toward the 4xx throttle. | 11_C6 D6; 16_F1 D7; Q-81 |
| REQ-C6-18 | MUST | M1 | `api_rate` is a GCRA on the UNLOGGED `rate_limits`, keyed by account and shared by its keys, run as an autocommit statement before any quota statement. | 60 requests in under 1 s admit 10; two keys share one bucket; no transaction spans steps 9 to 11. | 11_C6 D6 |
| REQ-C6-19 | MUST | M3 | The admission order of §8.6: step 1 is the L1a host firewall (dropped, no response) and step 3 is L1b and L2 per-IP (429). Nothing is charged after a refusing step; validation precedes quotas; a non-2xx refunds and writes no event, with the two exceptions of §8.6's table. | Per-step refusal tests with zero counter and ledger deltas; a handler 500 leaves `used` unchanged; a refund after midnight changes the charged day; a paid summary 409 and a settled rerank keep their unit, and the rebuild agrees. | 11_C6 D7; 16_F1 D7 |
| REQ-C6-20 | MUST | M3 | Settlement is one statement (event plus throttled `last_used_at`). A failure alerts and does not fail the response. | Fault injection: the response is unchanged and `usage-write-failed` is logged; 100 calls within a minute update `last_used_at` at most twice. | 11_C6 D7 |
| REQ-C6-21 | MUST | M3 | The nightly counter-versus-ledger check of the closed day alerts on negative or excess drift; the restore gate rebuilds today's counters. | The drift fixture of 11_C6 F11 is reported; the restore half is tested by REQ-C1-18. | 11_C6 D7; S-62, S-63 |
| REQ-C6-22 | MUST | M1 | One endpoint registry feeds routes, OpenAPI `x-episteme-*` and the ledger's id, class and units, MCP included. | A three-way consistency test of routes, OpenAPI and registry; from M3 the ledger and from M4a MCP: an MCP call and its REST twin write the same `endpoint_id` with different `surface` (§11.1). | 11_C6 D7; S-21 |
| REQ-C6-23 | MUST | M3 | `Episteme-Quota`'s `rate_minute` comes from the GCRA state (§8.7); EP-15 reads the counters behind the headers. | A header parser across a burst; EP-15 equals the last header. | 11_C6 D6, D8; S-13 |
| REQ-C6-24 | MUST | M4b | The privacy policy's "what we store" section matches the table of §8.11 and the schema, including the processors, the block-list, the 24-hour idempotency store and the snapshot disclosure. Deletion and export behave as §8.11 states. | The test fails on an unlisted user-linked column; after deletion, in the live database only `usage_events` and `audit_log` hold the id; the export has every listed field. | 11_C6 D12; 16_F1 D12; Q-65; Q-72; Q-88; O1 (the wider delete set) |
| REQ-C6-25 | MUST | M4b | `/coverage` follows §8.9 and reads the same query as EP-07. | A fixture render; page totals equal EP-07's sums; the window shown equals `window_days`. | 11_C6 D10; Q-30 |
| REQ-C6-26 | MUST | M4b | Docs and the endpoint reference are built from repository Markdown and the OpenAPI document; the changelog has an Atom feed. | The build fails on a broken link or an operation missing from the reference; the Atom feed validates. | 11_C6 D10 |
| REQ-C6-27 | MUST | M4b | The legal pages are versioned files with the contents of §8.10 and Part 02 §2.14; launch fails while any `{{…}}` placeholder is unset or holds a stand-in value (§8.10; Q-112). | A search for `{{` in rendered pages finds nothing; per-page content checklists, the privacy rows of §8.10 included; a window in the text equals `window_days`; the launch check fails on a reserved-domain address and on a pending value. | 11_C6 D11; 16_F1 D12; Q-39, Q-40, Q-112 |
| REQ-C6-28 | MUST | M4b | The intake of §8.10: email, entered with `es-admin legal add` into `legal_requests` with the checklist of its kind; 3-year retention; in the hourly user-state copy. | A command test per kind, complete and incomplete; a `publisher_request` of each scope entered with only its DMARC result; a suppression or `outlet flag --request` citing a request without a DMARC pass, or outside its recorded domain, is refused; a retention clock test. | 11_C6 D11; Q-81, Q-86, Q-91 |
| REQ-C6-29 | MUST | M4b | Terms changes follow §8.8: at least 30 days' notice for a material version, the notice and banner during it, acceptance at the next sign-in. | 29 days is refused; the notice reaches only non-accepting accounts; acceptance updates `tos_version`. | 11_C6 D9 |
| REQ-C6-30 | SHOULD | M4b | The four API notice codes of §8.8, each at most once in a response. | Envelope contract tests; MCP passes them through. | 11_C6 D9 |
| REQ-C6-31 | MUST | M4b | The operator commands of §8.12, each audited and run as `es_api`, and the `es-edge` commands, each logged with a reason; suspension gives 403 `account-suspended` on REST and MCP. | A test per `es-admin` command, run with `es_api`'s grants; a suspension test on both surfaces. The `es-edge` commands are tested by REQ-F1-19 at M4c.4. | 11_C6 D13; 16_F1 D7; 06_C1 D15; Q-81 |
| REQ-C6-32 | MUST | M4c | The alerts of §8.12, the edge alerts of Part 09 §9.11 included, are wired to the alert channel. | An alert-rule test per condition. | 11_C6 D13; 16_F1 D10 |
| REQ-C6-33 | MUST | M4b | Merge alignment per §8.13: user-linked state keyed by `account_id`; the key hash of §8.3 frozen; E-6 and E-7 in the graduation map of Part 11 §11.11, marked withdrawn with the merge (Q-114). | No foreign key or index on `github_login` outside `accounts`; the map lists E-6 and E-7. | 11_C6 D14; 15_E1 D2; Q-114 |

**Withdrawn**

| Id |
|---|
| REQ-C6-34 — void: no third-party edge zone exists (Q-44, Q-61; 16_F1) → REQ-F1-25 (Part 09) |

**Open items**

| Item | Standing | Resolved at |
|---|---|---|
| L2 throttles, sign-up budgets, `key_mint`, alert thresholds, the drift bound and the L2 map size | assumed | M4c launch, then the first-month fold (Part 11 §11.11) |
| Admission cost on the VM (about 0.27 ms of server time a request) | measured on a loaded laptop only (11_C6 F11) | M4c, VM benchmarks (Part 10 §10.13) |
| Bytes per row (`usage_events` 180, `quota_counters` 149, `rate_limits` 121) | measured on synthetic rows; the worksheet keeps 263 for `usage_events` | M4c, first-month fold |
| GitHub partner enrolment | human prerequisite H17; not self-serve | after the M4c launch; §8.4's form carries leaks until then |
| Farms of aged GitHub accounts defeat the age gate | accepted risk R-C6-1: the LLM budget bounds cost, not unfairness | M4c, RB-C6-1 |
| Fail-open metering can under-record | accepted risk R-C6-4, alerted | M3 |
| Deleting dormant accounts (24 months without sign-in or API use) | not at launch | first annual review |
