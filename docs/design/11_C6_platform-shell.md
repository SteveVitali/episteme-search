# 11_C6 — Platform shell: sign-in, keys, limits, metering and the console

**Stream:** C
**Ledger rows covered:** C6 (and the wave-1 fold item "Merge alignment (C6)")
**Researched:** 2026-12-01
**Author:** row worker (C6)
**Depends on notes:** 03_A3, 04_B1, 05_B2, 06_C1, 12_D1 (02_A2 and 01_A1 for the coverage page)
**Confidence overall:** high on the identity, key and session design (each rule rests on current GitHub, Cloudflare
or OWASP documentation, or on Episteme-r2 code at `e1a536ed`); medium on limit values (placeholders for D2). The
admission-path costs were measured on PostgreSQL 18.7 on a heavily loaded laptop: server-side times and relative
results carry over to the VM, client-side times do not.

## Summary

The shell is the part of the FastAPI app (C1 D3) that decides who a caller is and how much they may do.

| Part | Decision |
|---|---|
| Sign-in (D1, D2) | GitHub **OAuth app, no scope**, `state` plus PKCE `S256` bound to a `__Host-` cookie (no server state). The token reads `GET /user` once and is then **revoked** via GitHub's API. Stored: GitHub id, login, timestamps (Q-38). A new sign-up needs a GitHub account ≥ 30 days old, an IP within its sign-up budget, and terms plus eligibility accepted before any row exists |
| Sessions (D3) | Server-side: a 256-bit token in `__Host-es_session`, only its SHA-256 stored; idle 30 min, absolute 8 h. CSRF: Fetch Metadata, then `Origin`, then a synchronizer token. **No JavaScript**, so a strict CSP |
| Keys (D4, D5) | B1's `esk_` keys, hashed as SHA-256 of the full string (Episteme's convention); revealed once; 6 scopes; ≤ 3 active; 7-day dual-active rotation; immediate revocation with **no auth cache**. Proposed B1 D9 amendment: base62 body plus a 6-character CRC32 checksum. Leaks: GitHub secret-scanning endpoint, public leak-report form, revoke-on-sight for keys in URLs, console banners |
| Limits (D6) | Edge: D1's one Cloudflare per-IP rule on `/v1/*`. App, coarse: in-process per-IP throttles, so garbage costs no database write. App, exact: Postgres — per-account GCRA buckets in a new **UNLOGGED `rate_limits`** table, B1's daily quotas in `quota_counters`, sign-up budgets keyed by HMAC(IP or IPv6 /64) |
| Metering (D7, D8) | A fixed admission order; one `usage_events` row per served call with Episteme's endpoint class and units; refunds on non-2xx; a nightly counter-versus-ledger check; one endpoint registry; `/v1/usage` from the same counters |
| Console (D9–D13) | Server-rendered pages: docs built from Markdown and the OpenAPI, the Q-30 **coverage page**, keys, usage, export, deletion, changelog with Atom. Legal pages on B2's working defaults (Q-40) with the G1 deltas; intake into `legal_requests`. Notices without email: banners, changelog, four new API notice codes |

**Merge alignment (D14):**
- **Accounts** map 1:1 to an Episteme `Org(individual_api)` under the same UUID.
- **Keys** import into Episteme's store **without re-issue**, because the hash and its input are identical.
- **Sources:** B1's `Source` item is **not** a subset of Episteme's Source projection. `home_jurisdiction` is a
  string here and an object there; B1 should take Episteme's object before launch. The other differences are
  additions.

**Measured** (PostgreSQL 18.7, synthetic rows, $0; F11):
- About **0.27 ms of server time** per admitted request, from five statements of 42–62 µs each.
- **Hot account, 16 concurrent callers.** Holding the rate row's lock inside one transaction made the rate statement
  wait 123 ms on average. With autocommit statements, it took 52 µs and admissions per second rose 2.4×.
- **GCRA:** "60 a minute, burst 10" admitted exactly 10 of 60 requests sent in 0.23 s.
- **Rebuild check:** 500,000 ledger rows were checked in 0.34 s, and the one injected drift was found.

## Inputs and method

- **Notes:**
  - 04_B1: D7–D9, §4, §5, EP-07, EP-15, key management, §9–§12, the requirements;
  - 05_B2: F7, D7–D13, the policy table, the operating defaults, the requirements;
  - 06_C1 in full, Appendix A included;
  - 03_A3: F9, F13, F22;
  - 12_D1: D5–D9, D12, the human prerequisites, the open questions;
  - 02_A2: summary, F2 and rules; 01_A1: summary; the ledger's §Q and fold.
- **Episteme-r2 at `e1a536ed`:**
  - ADRs 0071, 0274, 0277, 0283, 0495, 0516, 0547 and 0561 under `docs/adr/`;
  - `src/main/scala/com/episteme/identity/{ApiKeys,Tenancy,OrgService,Plans}.scala`;
  - `source/SourceRecord.scala` and `domain/canonical/Jurisdiction.scala`;
  - `api/v1/{V1Endpoints,V1Engine,V1ReadService,V1Projection,V1Substrate}.scala`;
  - `docs/research/R2-C2_hosting-inventory.md` F12 and `docs/build/reports/R2-source-pilot.csv`.
- **External documentation** fetched 2026-12-01T19:11Z–19:21Z; public DNS read with `dig` at 19:37Z.
- **Measurement:**
  - `pgvector/pgvector:0.8.7-pg18-trixie` (PostgreSQL 18.7) with `pg_stat_statements`, driven by Python 3.14 and
    psycopg 3.3.9 in a scratch virtual environment, 19:16Z–19:32Z.
  - Schema: C1 Appendix A's `accounts`, `api_keys`, `usage_events` and `quota_counters`, plus the proposed
    `rate_limits`. Data: 1,000 synthetic accounts with 2 keys each.
  - The host's load average was 32–53 on 12 cores. The container was removed afterwards; scripts and outputs stayed
    in scratch.

## Findings

### F1 — GitHub's OAuth web flow: no scope, `state` and PKCE `S256` strongly recommended, 10 tokens an hour

**Claim:** For an OAuth app:
- `scope` "defaults to an empty list".
- `state` and `code_challenge` are "Strongly recommended", and the challenge method "Must be `S256`".
- The code "will expire after 10 minutes".
- There is "a limit of ten tokens that are issued per user/application/scope combination" and "a rate limit of ten
  tokens created per hour".
- `allow_signup` controls whether users may sign up for GitHub mid-flow.
- An app takes "up to 10 callback URLs", and a loopback redirect need not match the port.
- Tokens are "long-lived by default". GitHub suggests considering a GitHub App instead.

**Status:** VERIFIED
**Evidence:** https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps ;
…/creating-an-oauth-app ; …/differences-between-github-apps-and-oauth-apps
**Retrieved:** 2026-12-01T19:11Z–19:13Z
**Implication for the spec:**
- Request no scope, with `allow_signup=false`, PKCE and a bound `state` (D1).
- Keep sessions long enough that nobody signs in ten times in an hour.
- A dev OAuth app with a `127.0.0.1` callback serves local runs.

### F2 — `GET /user` without scopes returns `id`, `login`, `type` and `created_at`; the id is durable

**Claim:**
- "Tokens without these scopes receive the public user response". It requires `id` (int64), `login`, `type`,
  `created_at` and `email` (null unless public).
- The id is "durable", unlike the login, "which can change over time".

**Status:** VERIFIED
**Evidence:** https://docs.github.com/en/rest/users/users?apiVersion=2022-11-28#get-the-authenticated-user
**Retrieved:** 2026-12-01T19:12Z
**Implication for the spec:**
- Key accounts on `id` and refresh `login` at each sign-in.
- `created_at` can gate sign-up without being stored (D2).

### F3 — The app can revoke the token it just used

**Claim:**
- `DELETE /applications/{client_id}/token` "can revoke a single token". It uses Basic auth with the client id and
  secret, a body of `{access_token}`, and answers 204.
- Deleting the grant instead "will also delete all OAuth tokens".

**Status:** VERIFIED
**Evidence:** https://docs.github.com/en/rest/apps/oauth-applications?apiVersion=2022-11-28
**Retrieved:** 2026-12-01T19:13Z
**Implication for the spec:**
- Revoke the token right after `GET /user`, so no live GitHub credential exists anywhere.
- Keep the grant, so a returning user sees no consent screen.

### F4 — GitHub's secret-scanning partner programme

**Claim:**
- **Scope.** Scanning runs "by default on public repositories and public npm packages".
- **Enrolment.** Email `secret-scanning@github.com` with a type name, a regex, a test account and an endpoint.
- **Alerts.** GitHub POSTs `[{token, type, url, source}]`, signed with `ECDSA-NIST-P256V1-SHA256`:
  - the signature is over the raw body, in the `Github-Public-Key-Signature` header;
  - `Github-Public-Key-Identifier` names the key, published at
    `https://api.github.com/meta/public_keys/secret_scanning`.
- **GitHub's advice:** "A uniquely defined prefix", "High entropy random strings" and "A 32-bit checksum"; treat
  reported secrets "as public and compromised".

**Status:** VERIFIED
**Evidence:**
https://docs.github.com/en/code-security/secret-scanning/secret-scanning-partnership-program/secret-scanning-partner-program
**Retrieved:** 2026-12-01T19:14Z
**Implication for the spec:**
- Build the alert endpoint behind a flag; the operator enrols after launch (D5).
- Fix the key format, checksum included, before the first key exists (D4).

### F5 — Cloudflare Free: one rate rule counted per data centre; five custom rules; the client-IP header

**Claim:**
- **Rate rule.** Free has **1** rate-limiting rule: counting by "IP", fields "Path, Verified Bot", a period of
  "10 s", a mitigation of "10 s".
- **Counters.** "Counters are not shared across data centers".
- **Custom rules.** **5**, with no regex.
- **Client IP.** Cloudflare recommends `CF-Connecting-IP` over `X-Forwarded-For`. `True-Client-IP` is Enterprise
  only, and the pseudo-IPv4 "Overwrite Headers" option replaces IPv6 addresses.

**Status:** VERIFIED
**Evidence:** https://developers.cloudflare.com/waf/rate-limiting-rules/ (and `…/request-rate/`);
https://developers.cloudflare.com/waf/custom-rules/ ; https://developers.cloudflare.com/fundamentals/reference/http-headers/
**Retrieved:** 2026-12-01T19:15Z–19:17Z
**Implication for the spec:**
- The edge rule is a flood guard, not a quota. D1 D7 already spends it on `/v1/*`.
- Every exact limit, including those on `/auth/*` and the forms, lives in the app.
- The app keys on `CF-Connecting-IP`, with pseudo-IPv4 left off.

### F6 — Zone-wide bot controls can block exactly the clients this API serves

**Claim:**
- **Bot Fight Mode** "may challenge API or mobile app traffic" and cannot be skipped by WAF rules (as in D1 F4).
- **AI agent policies (new here).** Cloudflare's AI crawler and agent policies apply **Block** "across the zone".
  The **Agent** behaviour covers "chat fetch bots and browser-use agents". No per-hostname scoping is documented.
- **Turnstile** is free, with "Unlimited challenges", usable without other Cloudflare services.

**Status:** VERIFIED (read)
**Evidence:** https://developers.cloudflare.com/bots/get-started/bot-fight-mode/ ;
https://developers.cloudflare.com/bots/additional-configurations/block-ai-bots/ ;
https://developers.cloudflare.com/turnstile/plans/
**Retrieved:** 2026-12-01T19:18Z–19:20Z
**Implication for the spec:**
- If `episteme.live` moves to Cloudflare (D1 OQ-1), the zone's agent policy must not be Block. Otherwise MCP and
  agent clients are refused at the edge (REQ-C6-34).
- Turnstile is the fallback for sign-up abuse, not a launch feature.

### F7 — OWASP: 15–30 min idle and 4–8 h absolute for low-risk sessions; SameSite is only defence in depth

**Claim:**
- **Ids** need ≥ 64 bits of entropy and must be renewed "after any privilege level change".
- **Timeouts.** "Common idle timeouts ranges are … 15-30 minutes for low risk applications". An absolute timeout
  "could be between 4 and 8 hours".
- **Cookies.** `__Host-` cookies are `Secure`, with no `Domain` and `Path=/`.
- **CSRF.** "Stateful software should use the synchronizer token pattern". Reject `Sec-Fetch-Site: cross-site`
  state changes. SameSite "does not replace a proper CSRF defense" unless the app "shares no registrable domain with
  hosts you don't control".

**Status:** VERIFIED
**Evidence:** https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html ;
https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html
**Retrieved:** 2026-12-01T19:20Z–19:21Z
**Implication for the spec:** `search.episteme.live` shares `episteme.live` with Episteme's hosts, so the console
uses all three CSRF layers and `__Host-` cookies (D3).

### F8 — Episteme's key, metering, limiter and tenancy model, read in code

**Claim:**
- **Keys** (`identity/ApiKeys.scala`):
  - the secret is `"ek_"` plus 32 random bytes in base64url;
  - `hash` is lowercase-hex `SHA-256(secret.getBytes("UTF-8"))` over the **whole** string, prefix included;
  - `displayPrefix = secret.take(10)`.
- **Rotation** inserts the successor first, then turns the old key `rotating` with `expiresAt = now + 7 days`; a
  rotating key authenticates until then. Revocation is a conditional transition from `{active, rotating}`.
- **Metering.** ADR-0277 and ADR-0283 keep usage in an append-only ledger with re-derivable counters; an in-process
  limiter is kept "for coarse … abuse throttling only". The weights are `cached_read` 1, `live_read` and
  `list_page` 2, `synthesis` 100.
- **Client IP.** ADR-0561 keys limits on the proxy-appended IP, never a client-written one.
- **OAuth state.** ADR-0547 binds OAuth `state` to a pre-auth cookie.
- **CSRF.** ADR-0495 checks `Origin`/`Referer` on cookie POSTs.
- **Tenancy.** ADR-0274 and `Tenancy.scala` define `Org{org_id = "org_" + uuid, name, org_type ∈ {individual_api,
  team_institutional, enterprise}, created_by, status}`. An Org exists only for "multi-seat / API-customer
  semantics", `OrgService.create` makes a creating user its owner, and users are Google-OAuth-only today.

**Status:** VERIFIED (code and ADRs read)
**Evidence:** the files in § Inputs; `ApiKeys.scala` lines 168–189 and 280–360.
**Retrieved:** 2026-12-01T19:44Z
**Implication for the spec:**
- Hash keys exactly as Episteme does (D4, D14).
- Exact limits go in Postgres; only coarse limits run in process (D6).
- An account is a future `individual_api` Org.

### F9 — Episteme's public Source profile is the stored record, with an object-typed `home_jurisdiction`

**Claim:** `GET /v1/sources/{source_id}` (`V1Engine` line 745) projects the stored flat `SourceRecord`: the object
envelope, whose id member is `logical_id`, merged with `SourceBody`. Internal-only keys are stripped and rights gate
the result.

**`SourceBody`'s wire members:**
- `domain`;
- `home_jurisdiction`, an **object** `{country, level, subdivision?, scope_note?}`, with `level` ∈ {federal, state,
  local, international, supranational, na};
- `language[]`, `source_type`, `media_format`, `rights_class`, `usage_permissions`;
- `operating_status`, `status`, `aliases[]`, the coverage fields, `feeds` and others.

**Not members:** `name`, `source_key` (an identity function, SD-8), `document_count`, `newest_published_at`, and a
`rights` object.

**Status:** PARTIALLY VERIFIED. The code was read but not run; `V1ReadService.project` adds no members.
**Evidence:** `source/SourceRecord.scala` lines 220–245 and 323–326; `domain/canonical/Jurisdiction.scala`
(`forProduct4("country","level","subdivision","scope_note")`); `api/v1/V1ReadService.scala` lines 54–100;
`api/v1/V1Projection.scala` lines 64–145.
**Retrieved:** 2026-12-01T19:47Z
**Implication for the spec:** D14 item 3: one type conflict, plus additive differences.

### F10 — `episteme.live` has Google mail and Google-hosted nameservers

**Claim:**
- **Mail:** `MX 1 smtp.google.com`, with SPF `include:_spf.google.com ~all`.
- **Nameservers:** `ns-cloud-d{1..4}.googledomains.com`.
- **Hosts:** `search.episteme.live` has no record yet.

Episteme-r2's September inventory recorded "no MX", so mail is new since.

**Status:** VERIFIED (public DNS)
**Evidence:** `dig +short` MX, NS, TXT and A; Episteme-r2 `docs/research/R2-C2_hosting-inventory.md` F12.
**Retrieved:** 2026-12-01T19:37Z
**Implication for the spec:**
- The legal pages can name `@episteme.live` role addresses (HP-C6-2).
- The nameservers confirm D1 OQ-1.

### F11 — Measured: about 0.27 ms of server time per admission; lock scope decides hot-account throughput

**Claim:**

**Uncontended.** Mean server time per statement (`pg_stat_statements`), over 3,000 sequential requests:

| Statement | Mean |
|---|---|
| key lookup (`api_keys ⨝ accounts` by `secret_sha256`) | 51.8 µs |
| GCRA upsert, UNLOGGED `rate_limits` | 56.3 µs |
| guarded daily-quota upsert | 62.3 µs |
| `usage_events` insert | 60.4 µs |
| conditional `last_used_at` update | 42.1 µs |

Client-side time was round-trip bound. `SELECT 1` took 757 µs at p50 through Docker Desktop's port forward on the
loaded host, and the whole path took 6.8 ms. This does not represent the VM.

**Hot account.** 16 concurrent callers for 8 s each, in back-to-back runs:

| Admission shape | Admissions/s | p50 | Where the time went |
|---|---|---|---|
| auth, GCRA and quota in **one transaction** | 109 | 90 ms | the GCRA statement averaged **123 ms** of lock wait: the rate row stays locked through the later round trips and the commit |
| the same three as **autocommit statements** | 265 | 37 ms | GCRA 52 µs; the logged quota row averaged 9.7 ms, queued behind its own commit flushes |

An earlier run of the full path, settlement included, reached 469 a second on one account and 808 a second spread
over accounts. Absolute rates moved about 4× with host load; where the time went did not.

**GCRA** (60 a minute, burst 10):
- 60 requests in 0.23 s admitted **10**;
- after a 5 s pause, 60 requests in 1.07 s admitted **6** (5 refilled plus 1).

**Rebuild check.** 500,000 served events in one closed UTC day, across 1,000 accounts with a Pareto skew; the
counters were derived from them, then one was drifted by 1. A `FULL JOIN` comparison took **0.34 s** and found
exactly **1** mismatch.

**Bytes per row:**

| Table | Here | C1 |
|---|---|---|
| `usage_events` | 180 | 263 |
| `quota_counters` | 149 | 130 |
| `rate_limits` | 121 | — |

**Status:** VERIFIED (measured, synthetic rows)
**Evidence:** scratch scripts `bench.py`, `bench2.py` and `bench3.py` and their JSON outputs (not committed);
PostgreSQL `18.7 (Debian 18.7-1.pgdg13+2)`. Cost $0.
**Retrieved:** 2026-12-01T19:22Z–19:32Z
**Implication for the spec:**
- **No auth cache:** one would save about 50 µs and delay revocation.
- **Admission order.** Admission statements autocommit, and the unlogged rate check runs first, so the durable quota
  row sees at most about one write a second per account (D7).
- **Capacity.** D2 keeps C1's 263 B per `usage_events` row.

## Decisions

### D1 — Identity: a GitHub OAuth app, no scope, a stateless bound `state`, the token revoked after one read

**Decision:**

**Registration (HP-C6-1).**
- OAuth app `episteme-search` (owner per D1 OQ-5), with callback `https://search.episteme.live/auth/github/callback`
  and device flow off.
- `episteme-search-dev`, with callback `http://127.0.0.1/auth/github/callback`, for local runs only. CI uses a fake
  GitHub.

**`GET /auth/github/start`** (a link, not a form):
1. Draw `state` as 32 random bytes in base64url.
2. Set `__Host-es_oauth=<state>; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=600`. Lax rides GitHub's top-level
   redirect back.
3. Derive `code_verifier = base64url(HMAC-SHA-256(cookie_key, "pkce|" ‖ state))`.
4. Redirect 303 to `github.com/login/oauth/authorize` with `client_id`, `redirect_uri`, `state`, the `S256`
   challenge and `allow_signup=false`, and **no `scope`**.

**`GET /auth/github/callback`:**
1. Require `state` to equal the cookie (constant time), then clear the cookie.
2. Exchange the code with `client_secret` and the re-derived verifier: `Accept: application/json`, 10 s timeout.
3. `GET api.github.com/user` (`X-GitHub-Api-Version: 2022-11-28`). Keep `id`, `login`, `type` and `created_at` in
   memory only.
4. Revoke the token with `DELETE /applications/{client_id}/token`, fire-and-forget. A failure is logged without the
   token.
5. Decide:
   - refuse unless `type == "User"`;
   - refuse a live ban (D2);
   - for an existing account, update `login` and `last_sign_in_at` and open a session (D3);
   - for a new identity, go to D2.
6. Every failure renders one generic page; the detail is logged without the code, state or token.

**Data handling.**
- The token, code and state never reach the database, a log, or any cookie except the binding cookie.
- The callback is logged without its query string.

**Alternatives rejected:**
- *A GitHub App:* its expiring tokens and fine-grained permissions buy nothing when the token is revoked after one
  call, and "no scope" is the OAuth-app vocabulary Q-38 ruled on.
- *A server-side `oauth_states` table* (ADR-0547): the cookie binding blocks login CSRF without a table, because a
  forged callback's `state` never matches the victim's cookie.
- *Keeping the token:* a long-lived credential kept for nothing (F1, B2 D10).
- *Deleting the grant:* a consent screen at every sign-in.

**Why:** Q-38, B2 D10, REQ-B2-28, F1–F3, F7.
**Revisit when:** MCP's OAuth 2.1 graduation (Q-36) needs an authorization server. It would reuse this identity.

### D2 — Sign-up gates: type, age, bans, budgets, and terms before any row

**Decision:** A first sign-in creates nothing until all of these pass. Each refusal is a plain page that says when
to try again. The values are config and assumed.

| Gate | Rule | Stored |
|---|---|---|
| Type | `type == "User"` | nothing |
| GitHub account age | `now − created_at ≥ 30 days` (`signup_min_github_age_days`) | nothing; the page names the eligible date |
| Ban list | no live `banned_identities` row for `HMAC-SHA-256(identity_key, "gh:" ‖ id)` | the hash, for bans and cooldowns only |
| Per-IP budget | GCRA on `HMAC(ip_key, IP or /64)`: T = 8 h, burst 3 | a `rate_limits` row, purged after 48 h idle |
| Global budget | GCRA on `global-signup`: T = 1 min, burst 60. A refusal pauses sign-ups and alerts | a `rate_limits` row |
| Terms and eligibility | two unticked boxes: "I am at least 18" and "I accept the Terms and AUP and have read the Privacy Policy" (REQ-B2-44) | the account row is inserted only on submit, with `tos_version`, `tos_accepted_at` and `eligibility_affirmed_at` |

**The pending identity** lives in a 15-minute signed cookie, `__Host-es_signup` = `{github id, login, issued_at,
nonce}`, signed with HMAC under `cookie_key`. Budgets are charged **at submit**, so an abandoned page spends
nothing.

**After a self-deletion (D12),** a `deletion_cooldown` ban expires at the next 00:00 UTC. Deleting and re-creating an
account cannot reset the day's quotas (B1 D7).

**Alternatives rejected:**
- *Turnstile:* a third-party script against D3's CSP, on a flow GitHub already gates. It is the RB-C6-1 fallback.
- *Admitting young accounts with reduced LLM quotas:* needs a stored GitHub date and a new problem slug.
- *Collecting an email:* refused by Q-38.

**Why:** B1 D7 (quotas multiply with accounts), K6, B2 D10, F1, F2.
**Revisit when:** more than about 2% of first sign-ins are refused for age, or one /24 holds more than 20 accounts
in a week.

### D3 — Console sessions: server-side, short, `__Host-`, three CSRF layers, no JavaScript

**Decision:**

**The session.**
- **Cookie.** `__Host-es_session=<32 random bytes>; Secure; HttpOnly; SameSite=Lax; Path=/`, a browser-session
  cookie.
- **Storage.** `console_sessions` keeps `SHA-256(token)`, `account_id`, `created_at`, `last_seen_at` (new; bumped at
  most once a minute) and `expires_at = created_at + 8 h`.
- **Validity.** A session is valid while `now < expires_at` and `now < last_seen_at + 30 min`.
- **Lifecycle.**
  - A fresh session is minted at every sign-in.
  - Sign-out deletes the row; "sign out everywhere", suspension and account deletion delete all of the account's
    rows.
  - Expired rows are purged every 15 minutes.

**CSRF on every POST:**
1. `Sec-Fetch-Site`, when present, must be `same-origin`.
2. Otherwise `Origin`, or `Referer` when `Origin` is absent, must be `https://search.episteme.live`. With neither
   header the request is refused (ADR-0495).
3. A hidden token must equal `base64url(HMAC-SHA-256(cookie_key, "csrf|" ‖ session_hash))[:32]`: derived, never
   stored. Pre-session forms bind it to the sign-up nonce, or rely on checks 1 and 2.

**Headers.**
- `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`.
- `Referrer-Policy: same-origin`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy: same-origin`.
- `Cache-Control: no-store` on every account page.
- The console ships **no JavaScript**. A secret is copied from a read-only input.

**Alternatives rejected:**
- *Signed stateless cookies:* not revocable server-side (F7).
- *`SameSite=Strict`:* the first request after GitHub's cross-site redirect arrives without the cookie.
- *Longer sessions:* re-authorising is one click, since GitHub skips consent for an existing grant.
- *A JavaScript console:* more surface for no need.

**Why:** F7, ADR-0071, ADR-0495, the shared registrable domain.
**Revisit when:** a console feature needs client code. Use a nonce-based `script-src`, never `'unsafe-inline'`.

### D4 — API keys: format, hash and lifecycle

**Decision:**

**Format** (amends B1 D9 in format only; open question 4):
- `esk_`, then **43 base62 characters** (62⁴³ ≈ 2^256.03), then **6 base62 characters** holding a zero-padded
  CRC32 of the 43. The key is 53 characters, and its scanner pattern is `\besk_[0-9A-Za-z]{49}\b`.
- A malformed key or a bad checksum is a 401 `invalid-credential` **before any database read**, and it counts
  against the IP's failed-auth throttle.
- The display prefix is the first 12 characters (B1).

**Storage.**
- `secret_sha256 = SHA-256(UTF-8 of the full key string)` as 32 raw bytes, unique.
- This is Episteme's input convention: `encode(secret_sha256,'hex')` equals its stored hash (F8, D14).
- No pepper or slow KDF: the secret has full entropy (ADR-0277). The secret itself never touches the database, a log
  or the journal.

| Operation | Rule |
|---|---|
| Create | Name 1–40 characters. Scopes are a non-empty subset of B1's six, all six by default. Optional expiry of 30, 90 or 365 days. Refused at 3 `active` keys. `key_mint` allows 10 creates or rotations a day. The secret is shown once, in the POST response itself (no redirect, so never in a URL), under `no-store` |
| Rotate | `active` keys only. In one transaction, insert the successor (same name, scopes and expiry), then move the old key from `active` to `rotating` with `grace_until = now + 7 d` and `replaced_by`; a 0-row update rolls back (Episteme's order, F8). The new secret is shown once |
| Grace | Both keys work. The old key's responses carry `credential-rotating` (D9). The keys page shows each key's last use and calls per day, so the taper is visible (ADR-0277) |
| Revoke | `active` or `rotating` → `revoked`, with `revoked_at` and `revoked_reason` (new column). Mirrored synchronously (REQ-C1-17). Effective on the next request: nothing caches keys |
| Expire | Authentication refuses `expires_at ≤ now`, and `rotating` past `grace_until`. A daily job sets `expired` for display. Within 7 days of expiry, responses carry `credential-expiring` |
| Last use | Updated at most once a minute, inside settlement (D7). The journal ignores it (C1) |
| Scopes | Immutable. Checked per endpoint (REQ-B1-03) before any quota is charged |

**Alternatives rejected:**
- *B1's base64url body with no checksum:* GitHub recommends a checksum (F4), `-` and `_` blur scanner word
  boundaries, and no key exists yet to migrate.
- *An auth cache:* saves about 50 µs (F11) and delays revocation.
- *bcrypt or Argon2:* pointless on 256-bit secrets (ADR-0277).

**Why:** B1 D9, ADR-0277, A3 F22, REQ-A3-23, F4, F8, F11.
**Revisit when:** the merge needs org-level key management (D14).

### D5 — Key-leak handling without email

**Decision:**

| Path | Mechanism | Result |
|---|---|---|
| GitHub secret scanning (after HP-C6-3) | `POST /internal/github/secret-scanning`. It verifies the ECDSA P-256 signature over the raw body against GitHub's published key (cached 24 h, refetched on an unknown id), and answers 401 if invalid. Each matching `active` or `rotating` key is revoked (`leak_github`), and `audit_log` records `url` and `source`. Answers 2xx | the key dies within seconds; the account sees a banner with the prefix and URL |
| Anyone who finds a key | `POST /keys/report-leak` revokes a pasted live key (`leak_reported`). The response is identical whether or not it matched | possession of the secret is authority enough to kill it |
| A key in a URL query (B1 §4.1 already answers 400) | a live key is revoked (`leak_url`) and the problem `detail` says so. The request logger redacts `api_key`, `apikey`, `access_token`, `token`, `key`, `code` and `state`, and any `esk_` match, from URLs | the key has crossed the edge and any proxy |
| Operator | `es-admin key revoke <prefix or id>` (D1 RB-6 points here) | audited |
| User | revoke in the console | — |

**Blast radius.** An unnoticed leaked key reaches one account's daily quotas, nothing more. LLM spend is capped per
account by `summary_daily` and `ask_daily`, and globally by `llm_month` (C1 D12).

**Alternatives rejected:**
- *Email:* Q-38.
- *Anomaly detection by IP spread:* IPs live only in the request log (Q-28). Revisit if leak revocations exceed one a
  week.

**Why:** F4, B1 §4.1, Q-38, K6.
**Revisit when:** enrolment is refused; the public form then carries the load.

### D6 — Rate limits: three layers, and where each is enforced

**Decision:**

**Client IP.**
- `CF-Connecting-IP`, taken only from Cloudflare-admitted connections (C1 D4, D1 D5 and D7); never
  `X-Forwarded-For`.
- IPv6 is keyed on its /64; IPv4 on the full address.
- In Postgres an IP appears only as `HMAC-SHA-256(ip_key, prefix)[:16]`.

| Layer | Where | Key | Limits (assumed; D2 sets) | Exactness |
|---|---|---|---|---|
| L1 edge | Cloudflare, D1 D7's single rule | IP, per data centre | `/v1/*`: > 50 per 10 s → block 10 s | approximate (F5) |
| L1 incident | D1's reserved custom rules 3–5 | path or IP | RB-C6-1: Managed Challenge on `/auth/github/start`; block an abusive IP | — |
| L2 coarse | in-process token buckets in each API process | IP or /64 | failed auth 30/min, then 429 for 60 s; unauthenticated `/v1` 60/min; `/auth/*` 20 per 10 min; form POSTs 5/h; 4xx 120/min | ≤ × processes (2 workers × 2 colours, D1) |
| L3 exact | `rate_limits` (UNLOGGED, GCRA) | `account_id` | `api_rate`: T = 1 s, burst 10 (B1's "60 a minute, burst 10"); `key_mint` 10 a day | exact |
| L3 exact | `rate_limits` | HMAC(IP), `global` | sign-ups (D2) | exact |
| L3 durable | `quota_counters` | `account_id`, UTC day | B1 §9 daily quotas | exact, rebuildable |
| L3 global | `spend_budgets` | — | C1 D12, C4 | exact |

**Per account, not per key:** an account's keys share every L3 limit (B1 D7).

**L2** costs garbage traffic no database write, which is Episteme's "coarse only" rule (F8).

**GCRA** (one row per `(subject, limit_class)`; `tat` is the theoretical arrival time):

```sql
INSERT INTO rate_limits AS r (subject, limit_class, tat) VALUES ($s, $c, now() + $T)
ON CONFLICT (subject, limit_class) DO UPDATE SET tat = greatest(r.tat, now()) + $T
  WHERE greatest(r.tat, now()) - now() <= $tau          -- tau = (burst - 1) * T
RETURNING tat;                                            -- no row: refused
```

- **On refusal,** `retry_after = ceil(tat − now − tau)` s, from one extra `SELECT`.
- **On admission,** `Episteme-Quota` reports `rate_minute;limit=60;remaining=max(0, floor((tau − (tat − now))/T) + 1);reset=ceil(max(0, tat − now))`.
- **UNLOGGED:** a crash truncates the table and hands everyone a fresh burst; in exchange there is no WAL or flush on
  the hot row (F11).
- **Housekeeping:** rows idle for 48 h are purged hourly.
- **Schema:** `rate_minute` stays in C1's enum for headers and problems, but `quota_counters` gets no minute rows.

**Alternatives rejected:**
- *Fixed minute windows in `quota_counters`* (C1 D12 as written): logged writes, and up to 2× the limit across a
  window boundary.
- *Redis:* a sixth service for bytes of state.
- *Exact limits in process:* wrong across processes (ADR-0277, ADR-0516).
- *Cloudflare alone:* one rule, per data centre (F5).

**Why:** B1 D7 and §9, F5, F8, F11, D1 D7.
**Revisit when:** a second VM appears (move L2 into the database), or Cloudflare's Free limits change.

### D7 — Admission order, metering and the endpoint registry

**Decision:** Every authenticated `/v1` request, and every MCP `tools/call` and `tools/list`, runs in this order. A
refusal charges nothing later in the order.

| # | Step | Refusal | Database |
|---|---|---|---|
| 1 | L1 edge | Cloudflare | — |
| 2 | size, method, media type (B1 §4.1); a credential in the query (D5) | 413/405/415/400 | revoke if a live key is in the URL |
| 3 | L2 per-IP throttles | 429 `rate-limited` | — |
| 4 | Bearer present; format and checksum (D4) | 401 | — |
| 5 | key ⨝ account lookup: status, grace, expiry | 401 `invalid-credential` | 1 SELECT |
| 6 | account suspended | 403 `account-suspended` | — |
| 7 | scope | 403 `insufficient-scope` | — |
| 8 | validation | 400 | — |
| 9 | `api_rate` GCRA, autocommit | 429 `rate-limited` | 1 UPSERT (UNLOGGED) |
| 10 | idempotency replay (B1 §4.9) | replayed, uncharged | C1 |
| 11 | daily-quota guarded upsert, autocommit (C1 D12) | 429 `quota-exceeded` | 1 UPSERT |
| 12 | handler (LLM reservations per C1 D12 and C4) | its own | — |
| 13 | settlement | never fails the response | 1 statement |

**Settlement** is one statement and one round trip:

```sql
WITH u AS (INSERT INTO usage_events (...) VALUES (...) RETURNING key_id)
UPDATE api_keys SET last_used_at = now()
WHERE key_id = (SELECT key_id FROM u) AND (last_used_at IS NULL OR last_used_at < now() - interval '60 seconds');
```

- **When.** For JSON, it runs after the handler and before the body is sent; for SSE, at stream close.
- **Non-2xx.** It refunds the daily unit (`used = used − 1 WHERE used > 0`) and writes no event (B1 §9).
- **Failure.** It logs `usage-write-failed` and alerts, and the response still goes out: metering fails open after
  admission has already gated the call.
- **What gets an event.** Every served authenticated call, unmetered ones included (`units = 0`, `quota = NULL`).
  Public EP-16 and EP-17 get none. No query text (Q-28).

**Nightly check** (03:30 UTC) of the closed day: counters against the ledger, per F11's query (sub-second).
- **Expected drift** is `counter − ledger ∈ [0, admissions in flight at a crash]`.
- **Alerts:** a negative drift, or more than a bound (config, default 20 units a day).
- **Restore.** The restore gate rebuilds today's counters from the ledger, extending C1 D15 after step 6.

**Endpoint registry.** `es/metering/endpoints.py` is the single source for routes, OpenAPI `x-episteme-*` and the
ledger; a test asserts they agree. Units are Episteme's weights, recorded for the merge and not billed (B1 EP-16).

| `endpoint_id` | Endpoint | Class (units) | Daily quota | MCP tool (`surface = mcp`) |
|---|---|---|---|---|
| 1 | EP-01 search: page 1 / later pages | `live_read` / `list_page` (2) | `search_daily` / `read_daily` | `search_news` |
| 2 / 3 | EP-02 document / EP-03 lookup | `live_read` / `list_page` (2) | `read_daily` | `get_document` |
| 4 | EP-04 similar: page 1 / later pages | `live_read` / `list_page` (2) | `search_daily` / `read_daily` | `find_similar_documents` |
| 5 | EP-05 summary: generated / cache hit | `synthesis` (100) / `live_read` (2) | `summary_daily` / `read_daily` | `summarize_document` |
| 6 | EP-06 Ask | `synthesis` (100) | `ask_daily` (and `ask_concurrent`, C4) | `ask_news` |
| 7 | EP-07 sources | `list_page` (2) | `read_daily` | `list_sources` |
| 8–14 | EP-08 to EP-14 monitors | per B1 §5 (2) | `read_daily` (and `monitors_active`) | `list_monitors`, `list_monitor_matches` |
| 15 | EP-15 usage | `unmetered` (0) | none | `get_usage` |
| 16–17 | EP-16, EP-17 (public) | `unmetered` (0) | none | — |
| 18 | MCP `initialize`, `tools/list` | `unmetered` (0) | none | — |

**Alternatives rejected:**
- *One admission transaction:* 2.4× worse on a hot account (F11).
- *An in-memory settlement queue:* lost on a restart.
- *A ledger row at admission plus an update:* two writes per call.

**Why:** B1 §5, D7 and §9, REQ-B1-34 to -37, C1 D12, A3 F9, ADR-0277 and ADR-0283, F11.
**Revisit when:** settlement exceeds about 50 rows a second (batch it), or a paid tier bills units.

### D8 — `/v1/usage` and the usage page

**Decision:** EP-15 keeps B1's shape.

| Member | Source |
|---|---|
| `key` | the calling key's row |
| `quotas[]` | today's `quota_counters` rows (0 when absent). Limits come from `config/quotas.toml` by `accounts.plan`, and `resets_at` is the next 00:00Z. `monitors_active` counts the account's active monitors. `rate_minute` appears only in `Episteme-Quota` (D6) |
| `llm_features` | `suspended` while an `llm_*` budget cannot admit a minimum call (C4's test); `resumes_at` is that budget's next period |

**Behaviour.**
- EP-15 charges only `api_rate`.
- It reads the same rows as the headers, so the two agree (REQ-B1-33).
- No dollar figures.

**`/account/usage`** shows:
- today's quotas;
- 30 days per key and per endpoint class, from `usage_daily` plus today's `usage_events`;
- each key's last use.

It shows no query text and no IP addresses, which live only in the request log (D1 D12).

**Why:** B1 EP-15, Q-28. **Revisit when:** B1 adds usage history to `/v1`.

### D9 — Notices without email

**Decision:** Q-38 rules out email. Four channels carry notices.

1. **Console banners**, derived from state:
   - a key revoked for a leak in the last 30 days;
   - a key in rotation grace or near expiry;
   - a suspended monitor (C5's `status_reason`);
   - a pending terms version;
   - an account suspension;
   - LLM features suspended;
   - `policy_config.console_banner`.
2. **`/changelog` and `/changelog.atom`**, built from `CHANGELOG.md`: terms, quotas, API versions, incidents.
3. **API notices**, additive codes in B1 §4.6's open set, on success envelopes, each at most once per response, and
   passed through by MCP:
   - `credential-rotating`: `grace_until` and the successor's prefix;
   - `credential-expiring`: `expires_at`;
   - `terms-update`: `version`, `effective_at` and `url`, sent to accounts that have not accepted, during the notice
     period;
   - `service-notice`: the operator's broadcast.
4. **The status line** on every console page.

**Terms changes:**
- A material version takes effect no sooner than 30 days after publication (B2 D12). The `terms-update` notice and
  banner run until then.
- An account accepts at its next sign-in, on D2's page.
- The terms say that continued API use after the effective date is acceptance (C-10 default, Q-40).

**Why:** Q-38, B2 D12, B1 §4.6. **Revisit when:** the operator wants direct contact (consent to email, B2 D10).

### D10 — The console: page map, docs and the coverage page

**Decision:** Pages are rendered by the API app (C1 D3) with Jinja2 and one CSS file.

| Path | Auth | Purpose |
|---|---|---|
| `/` | public | what the service is, a quickstart, sign-in |
| `/docs/*` | public | Markdown rendered at build time; the endpoint reference generated from `/v1/openapi.json` at build time (no CDN, no client renderer); quotas from config; MCP setup (C5); errors (B1 §10) |
| `/coverage` | public | Q-30, below |
| `/changelog`, `/changelog.atom` | public | D9 |
| `/legal`, `/legal/{terms,acceptable-use,privacy}`, `/legal/<doc>/<version>` | public | D11 |
| `/legal/{notice,publisher-request,report-ai-output}`, `/keys/report-leak` | public, L2-throttled | D11, D5 |
| `/signin`, `/auth/github/{start,callback}`, `/signup/accept` | public | D1, D2 |
| `/account` | session | keys, today's quotas, banners, monitors (read-only list with status; writes stay in REST, B1 D16) |
| `/account/keys` (create), `/account/keys/{key_id}/{rotate,revoke}` | session plus CSRF | D4 |
| `/account/usage`, `/account/export` | session | D8, D12 |
| `/account/delete`, `/signout`, `/account/sessions/revoke-all` | session plus CSRF | D12, D3 |
| `/internal/github/secret-scanning` | GitHub signature | D5, behind a flag |

**The coverage page.** It is built from `outlets` and C1's `outlet_window_stats`, cached for 10 minutes, and the same
rows back EP-07. It says plainly:
1. **What the corpus is.** US English-language news from Common Crawl's CC-NEWS, credited (REQ-B2-43), over a 90-day
   window. Articles usually appear about 3 hours after publication (A1 F2); the page shows `ingested_through`.
2. **In the corpus.** A table of every in-scope outlet with live documents: name, domain, scope, documents in the
   window, newest document, and whether summaries and Answer may use it. Totals sit above it.
3. **Not in the corpus.**
   - Many national outlets ask Common Crawl not to crawl them. They are absent today and **arrive with Episteme's
     corpus**.
   - The registry's `ccbot_disallowed` outlets are listed with the date the registry was read (A2 F2). Under Q-42
     nothing re-reads robots.txt.
   - Aggregators (Q-31) and non-English outlets (Q-32) are excluded by policy.
4. **Teaser only.** Wire copy and paywalled pages carry metadata and teaser only, and never feed summaries or Answer
   (Q-33).
5. **Removal and opt-out:** a link to `/legal`.

**Alternatives rejected:**
- *A single-page app or a CDN docs renderer:* JavaScript and a third party (D3).
- *A separate docs host:* a second deploy path.

**Why:** the C6 row, Q-30, B1 D12, REQ-B2-43. **Revisit when:** the docs need search or interactive examples.

### D11 — Legal pages and intake under Q-40

**Decision:** Legal texts are versioned Markdown files (`legal/<doc>/<YYYY-MM-DD>.md`). Current versions are named in
`policy_config` (audited, REQ-B2-05). Each page shows its effective date and links to earlier versions.

**Clauses** follow B2 D12 and D13, with defaults C-1 to C-15 at their working values (Q-40).

**Placeholders** block launch while unset (REQ-C6-27):
- `{{ENTITY_NAME}}` (Q-39);
- `{{DMCA_AGENT}}` and `{{DMCA_REGISTRATION_DATE}}` (HP-9);
- `{{GOVERNING_LAW}}`;
- `{{LEGAL_EMAIL}}`, `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` (HP-C6-2).

**Deltas from B2 required by later rulings:**

| Ruling | Change to B2's text |
|---|---|
| Q-35 | Voyage receives the text of **every** indexed document, plus query text. B2 D9's "`ai_input = allow` only" is superseded for Voyage, not for Claude |
| Q-34 | Only `ai-input=no`, an RSL prohibition or a page `noai` keeps a document from Claude |
| Q-42 | B2 D12's **bot information page is void**: no crawler, no publisher fetching. The coverage page and `/legal` explain CC-NEWS and how to block CCBot |
| Q-22 | No mention of a publisher blurb while the flag is off |
| Q-38 | Notices "on the dashboard, in the changelog and in API notices" (D9) |
| C1, D1 retention | User state in backups and the restore journal: **at most 14 days** (D1 D11) |

| Page | Contents |
|---|---|
| Terms | B2 D12's list: as-is, no SLA; quotas may change; key secrecy, one account per person; at least 18; 30-day change notice; DMCA and repeat infringers; the AI-output notice; keep the source link; suspension; disclaimers and liability cap; governing law |
| Acceptable use | B2 D12's list, plus no circumvention of limits and no sharing or resale of keys |
| Privacy | D12's table verbatim; processors (GCP, Cloudflare, Anthropic, Voyage, GitHub); flows: query text to Voyage and Anthropic, document text to Voyage (all) and Anthropic (AI-eligible only); retention; no sale, ads or tracking; cookies (`__Host-es_session`, `__Host-es_oauth`, `__Host-es_signup`, plus Cloudflare's); deletion and export; contact; do-not-track |
| `/legal` | the DMCA agent and notice form; publisher requests; AI-output reports; contacts; transparency counts (REQ-B2-40, optional) |

**Intake** goes to a new table, `legal_requests`:
- **Columns:**
  - `request_id`;
  - `kind` ∈ {`dmca_notice`, `publisher_request`, `ai_output_report`, `privacy_request`, `other`};
  - `state` ∈ {`received`, `needs_info`, `accepted`, `rejected`, `closed`};
  - `received_at` and `closed_at`;
  - `requester_name`, `requester_email` and `requester_org`;
  - `target_urls[]`, `statements jsonb` (the §512(c)(3)(A) elements), `verification jsonb`, `suppression_ids[]` and
    `notes`.
- **Forms** are L2-throttled at 5 an hour per IP, carry a honeypot, and cap bodies at 16 KiB.
- **Publisher requests** prove domain control with a DNS TXT token at `_episteme-search.<domain>` (REQ-B2-22),
  checked by `es-admin legal verify`. That is a lookup made at the publisher's request, not publisher fetching
  (Q-42).
- **Handling.** The operator works requests with `es-admin legal …`, which writes suppressions (C1 D13).
- **Retention:** 3 years after close (C-12). The table joins C1's journal.

**Why:** Q-39, Q-40, B2 D7, D8, D12 and D13, REQ-B2-21 to -25 and -36, D1 HP-14.
**Revisit when:** the operator rules again, or requests exceed about 20 a month (B2 D7).

### D12 — What is stored about users

**Decision:** This table is the privacy policy's "what we store" section, verbatim, and a schema test keeps the two
in step (REQ-C6-24).

| Store | Fields | Kept |
|---|---|---|
| `accounts` | account id, GitHub id, GitHub login, created, last sign-in, terms version and time, eligibility time, status, suspension time and reason, plan | while the account exists |
| `api_keys` | key id, SHA-256 of the key, prefix, name, scopes, status, created, last used (minute precision), expiry, grace end, revoked time and reason, successor | while the account exists |
| `console_sessions` | SHA-256 of the token, account id, created, last seen, expiry | ≤ 8 h |
| `usage_events` | call id, account and key ids, time, endpoint id and class, units, status, latency, API version, surface, quota class; **no query text, no IP** | 35 days |
| `usage_daily`, `quota_counters` | per day, account and key: calls, units, quota used | 13 months; 35 days |
| `rate_limits` | HMAC of the account id or the IP prefix (never a raw IP), a timestamp | ≤ 48 h idle |
| `banned_identities` | HMAC of the GitHub id, reason, expiry | abuse: 12 months; cooldown: until 00:00 UTC |
| Monitors | per C5 (query, filters, webhook URL); matches 30 days | while they exist |
| `idempotency_records`, `spend_calls` | per C1 | 24 h; 13 months |
| `legal_requests` | requester contact details and the request | 3 years after close |
| `audit_log` | operator actions naming an account id | 3 years |
| Request logs (D1 D12) | ids, endpoint, status, latency, client IP, query text (search and Ask) | 30 days (Q-28) |
| Backups, journal, dumps (D1 D11) | images of the rows above | ≤ 14 days |

**Never stored:**
- the GitHub token, email, name, avatar, bio or followers;
- the GitHub account's creation date;
- key secrets;
- raw IPs in Postgres;
- query text outside the request log, monitors and idempotency payloads (REQ-C1-27).

**Self-deletion** (retype the login), in one transaction:
1. revoke every key, mirrored synchronously (REQ-C1-17);
2. delete the monitors, sessions and account row;
3. insert the cooldown hash.

`usage_events` keep the now-unlinkable account id until they age out.

**Export.** `/account/export` returns the account row, key metadata, monitors and 13 months of daily usage, as JSON.

**Dormant accounts** are not deleted at launch (open question 5).

**Why:** Q-38, Q-28, B2 D10 and D11, REQ-B2-28 and -29, C1 D14 and D15, D1 D11 and D12.
**Revisit when:** a jurisdiction's right (B2 C-11) requires more.

### D13 — Abuse operations

**Decision:** Operator commands run in the API container over D1's IAP SSH, and each writes `audit_log`.

| Command | Effect |
|---|---|
| `account show <login or acc_id>` | the account, key prefixes, today's quotas, 7 days of usage |
| `account suspend` / `unsuspend --reason` | status and sessions. The API answers 403 `account-suspended` (REQ-B1-44); C5 suspends monitors; the console turns read-only with the reason |
| `account terminate --reason` | revoke keys, delete the account (D12), ban the id hash for 12 months (B2 D10) |
| `key revoke` | D5 |
| `signup pause` / `resume` | `policy_config.signup_open` |
| `banner set` / `clear` | D9 |
| `terms publish <doc> <version> --effective <date>` | refuses fewer than 30 days for a material change (`--editorial` skips the notice) |
| `legal …` | D11 |

**Alerts** go to D1 D13's channel:
- the global sign-up limiter refuses, or more than 50 sign-ups arrive in an hour;
- more than 5 leak revocations in a day;
- any `usage-write-failed`;
- nightly drift out of bounds;
- more than 10 secret-scanning signature failures in an hour;
- more than 1,000 L2 failed-auth refusals in an hour.

**RB-C6-1 (a sign-up wave):**
1. Pause sign-ups.
2. Enable D1's reserved rule as a Managed Challenge on `/auth/github/start`.
3. If the farm persists, raise the age gate.
4. Terminate the farm accounts, which bans their ids.

**Why:** REQ-B1-44, B2 D7 and D10, K11. **Revisit when:** abuse takes more than one operator a week.

### D14 — Merge alignment with Episteme (the three fold items)

**Decision:**

| Item | Finding | Rule now | At the merge (Episteme-owned; for E1) |
|---|---|---|---|
| **1. Account → org** | Episteme models an API customer as `Org(individual_api)`, created by a user who becomes owner; its users are Google-only (F8) | All user-linked state is keyed on `account_id` (UUIDv7), never on the GitHub id or login. The GitHub id is the durable identity (F2). The terms allow moving accounts to Episteme's identity system under the same entity (Q-39) | **E-6:** Episteme adds GitHub sign-in, linked by GitHub id only (ADR-0547's sub-only rule). For each account, it creates a User (id, login, no email) and `Org(org_<account uuid>, name = login, individual_api)` with that user as owner. Ledger, keys and monitors re-key under the same UUID. Terms acceptance carries over. Notice 30 days ahead (D9) |
| **2. `esk_` keys → Episteme keys** | Episteme hashes the UTF-8 of the full key as hex; this service stores the same digest as bytes. Statuses and grace match (F8, D4) | Keep the hash input byte-identical: prefix included, no normalisation | **E-7:** import with `hashed_secret = hex(secret_sha256)` and `org_id` from item 1. Scopes map 1:1 (Episteme adds 5 names; `ask:query` is shared). `rotated_from_key_id` is `replaced_by` reversed; a rotating key's `expires_at` is `grace_until`. Episteme accepts the `esk_` format, so **no user re-issues a key**. Fallback: forced 7-day dual-active rotation with `credential-rotating` notices |
| **3. Is the Source item a subset of Episteme's projection?** | **No** (F9). The conflict: `home_jurisdiction` is the string `"US"` in B1 and a `Jurisdiction` object in Episteme. The id member is `source_id` in B1 and `logical_id` in Episteme's record; both are in Episteme's primary-id key set. Additions: `name`, `source_key`, `document_count`, `newest_published_at`, `rights{ai_input}`. The same in both: `domain`, `language[]`, `provenance` | **Amend B1 before launch** (open question 3): `home_jurisdiction` becomes `{country: "US", level, subdivision: null}`, with `level` from A2's `scope`: national, government and wire → `federal`; state → `state`; local → `local` | Episteme's list emits `source_id` beside `logical_id`, and adopts or ignores the additions. Nothing breaks |

**Why:** the fold item, B1 §12 and open questions 8–9, ADR-0274, ADR-0277, F8, F9.
**Revisit when:** Episteme schedules its identity merge.

## Schema and secret deltas (for the synthesis to fold into C1 Appendix A and D1 D9)

| Item | Change | Why |
|---|---|---|
| `rate_limits` (new, UNLOGGED) | `(tat timestamptz NOT NULL, subject bytea NOT NULL, limit_class smallint NOT NULL, PRIMARY KEY (subject, limit_class))`, as measured | D6 |
| `quota_counters` | no `rate_minute` rows; drop C1 D14's "minute windows 2 h" | D6 |
| `console_sessions` | `+ last_seen_at timestamptz NOT NULL DEFAULT now()` | D3 |
| `api_keys` | `+ revoked_reason text`, with a CHECK on `user`, `operator`, `leak_github`, `leak_reported`, `leak_url`, `account_deleted` and `rotation_end` | D5 |
| `banned_identities` | `+ reason text NOT NULL`, with a CHECK on `abuse` and `deletion_cooldown`; the hash is an HMAC under `identity_key` | D2 |
| `legal_requests` (new) | per D11; joins C1 D15's journal | D11 |
| `policy_config` keys | `signup_open`, `console_banner`, `terms_version`, `aup_version`, `privacy_version`, `secret_scanning_enabled`, `signup_min_github_age_days` | D2, D9, D11 |
| Restore gate | after C1 D15 step 6, rebuild today's `quota_counters` from `usage_events` | D7 |
| `es-app-keys` (D1 D9) | **`cookie_key`**: the OAuth binding, PKCE, sign-up cookie and CSRF; rotate every 90 days (breaks only in-flight sign-ins). **`ip_key`**: the IP HMAC; rotatable (resets throttles). **`identity_key`**: ban hashes; **never** rotated while a ban is live. There is no session-signing key, since sessions are server-side: D1 RB-6's "rotate the session key" becomes `DELETE FROM console_sessions` | D1–D3 |

## Fold items settled

| Fold item | Resolution |
|---|---|
| Merge alignment (C6): account → org, `esk_` → Episteme keys, the Source subset | D14. Accounts become `individual_api` Orgs under the same UUID. Keys import without re-issue, because the hash convention is identical. The Source item is **not** a subset; amend `home_jurisdiction` now (open question 3). The rest is additive |
| Quota placeholders | Not set here: D2 sets them in `config/quotas.toml`. C6's own assumed limits (D2, D6) join that file for D2's review |
| B1 §13's left-overs for C6: the console, the sign-up flow, abuse controls, edge limits | D1–D13. The edge rule is D1 D7's. C6 adds the app layers and F6's agent-policy setting |

## Open questions

1. **(operator)** Refuse GitHub accounts younger than **30 days** at sign-up (working default; the page names the
   date they become eligible), or admit them? The trade is a few genuine new developers against farms that drain
   the shared LLM budget.
2. **(operator)** Treat a live key sent in a URL query as leaked and **revoke it at once** (working default, D5), or
   only refuse the request as B1 does?
3. **For the synthesis (B1 amendment):** `Source.home_jurisdiction` takes Episteme's `Jurisdiction` object, with
   `level` mapped from A2's `scope` (D14). Otherwise the merge breaks the field's type.
4. **For the synthesis (B1 D9 amendment):** the key format becomes `esk_` + 43 base62 + a 6-character base62 CRC32
   (D4). It must be decided before the first key is minted.
5. Delete dormant accounts (no sign-in and no API use for 24 months) as data minimisation? Not at launch; revisit at
   the first annual review.
6. For D1: add F6's row to D7's settings table. If the zone moves to Cloudflare, the AI agent policy must not be
   Block. Probe with an MCP call from a hosted client.
7. For E1: record E-6 (GitHub identity in Episteme) and E-7 (`esk_` import) beside C1's E-1 to E-4.
8. For C4: `ask_concurrent` needs a lease row, or an advisory lock not held by a pooled connection across the 90 s
   call. C6 orders it after step 11.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-C6-01 | MUST | M4 | GitHub OAuth per D1: no `scope`, `allow_signup=false`, PKCE `S256`, and `state` bound to `__Host-es_oauth` (Lax, 600 s), with no server-side state table. | With a fake GitHub: the authorize URL has no `scope`; a foreign `state`, a missing cookie and a replayed callback each fail generically. |
| REQ-C6-02 | MUST | M4 | The GitHub token serves exactly one `GET /user` and is then revoked (`DELETE /applications/{client_id}/token`). The token, code and state never reach the database, a log, a session or any cookie but the binding one. | The fake records the revoke; a canary token is absent from every table, the journald output and the response headers. |
| REQ-C6-03 | MUST | M4 | Accounts are keyed on the GitHub id; `login` is refreshed at sign-in; `type` must be `User`. | A renamed login keeps its `account_id`; an `Organization` or `Bot` is refused. |
| REQ-C6-04 | MUST | M4 | D2's gates: GitHub age (default 30 d), the ban list, the per-IP and global GCRA budgets charged at submit, and terms plus eligibility before any row. The GitHub date is not stored. | A 29-day-old account is refused with its date; a 4th sign-up from one IP in a day is refused; an abandoned acceptance page leaves no row and no charge; the schema has no GitHub-date column. |
| REQ-C6-05 | MUST | M4 | A self-deleted identity cannot sign up again before the next 00:00 UTC. | The same day: refused with the reopening time; the next day: allowed, with fresh quotas. |
| REQ-C6-06 | MUST | M4 | Sessions per D3: 256-bit token, `__Host-es_session` (Secure, HttpOnly, Lax, Path=/), only its hash stored, idle 30 min, absolute 8 h, renewed at sign-in, deleted on sign-out, "everywhere", suspension and deletion. | Clock fixtures at 29 and 31 minutes idle and at 8 h; a stolen hash cannot authenticate; "everywhere" ends every other session. |
| REQ-C6-07 | MUST | M4 | Every console POST passes Fetch Metadata, then `Origin`/`Referer`, then the derived synchronizer token. | A cross-site, foreign-origin, header-less or wrong-token POST is a 403; a same-origin form succeeds. |
| REQ-C6-08 | MUST | M4 | Console pages carry no JavaScript and D3's headers; account pages are `no-store`. | A route crawl finds no `<script>` and every header. |
| REQ-C6-09 | MUST | M1 | Keys use D4's format (or B1 D9's, per open question 4). A malformed key or bad checksum is a 401 with no database read. | Generated keys match the scanner regex; a one-character mutation fails with zero SQL statements (statement counter). |
| REQ-C6-10 | MUST | M1 | `secret_sha256 = SHA-256(UTF-8(full key))`, and its hex equals Episteme's `ApiKeySecrets.hash`; no secret is stored. | A cross-check vector; no secret column; a canary key is absent from tables and logs. |
| REQ-C6-11 | MUST | M4 | Key lifecycle per D4: reveal once in the POST response under `no-store`; ≤ 3 active; `key_mint` ≤ 10 a day; successor-first rotation with 7-day grace; revocation effective at the next request; no auth cache. | Both keys work at day 6 and the old one fails at day 8; a revoked key fails on its next call with no restart; the secret cannot be fetched again; a 4th active key is refused. |
| REQ-C6-12 | MUST | M1 | Before M4, `es-admin key create` mints keys through the console's code path. | A CLI test mints a working key and prints it once. |
| REQ-C6-13 | SHOULD | M4 | The secret-scanning endpoint per D5: ECDSA P-256 verification over the raw body, revocation (`leak_github`), audit, 2xx; behind a flag. | Vectors signed with a test key pair; a bad signature is a 401; a match is revoked and its banner shows. |
| REQ-C6-14 | MUST | M4 | `/keys/report-leak` revokes a pasted live key and answers identically in every case; L2-throttled. | The responses for live, dead and garbage keys are byte-identical; the live key is revoked. |
| REQ-C6-15 | MUST | M1 | The request logger redacts credential parameters and `esk_` matches from URLs, and logs the callback without its query. Per open question 2, a live key in a URL is revoked. | Canary key and code: absent from journald. |
| REQ-C6-16 | MUST | M1 | Client IP from `CF-Connecting-IP` on Cloudflare-admitted connections only; IPv6 by /64; IPs reach Postgres only as an HMAC. | v4, v6 and same-/64 tests; `X-Forwarded-For` ignored; a schema scan finds no IP column. |
| REQ-C6-17 | MUST | M1 | D6's L2 throttles run in process and write nothing to Postgres for refused traffic. | 1,000 bad-key requests from one IP: 429 after 30, and no SQL after the first 30. |
| REQ-C6-18 | MUST | M1 | `api_rate` is a GCRA on the UNLOGGED `rate_limits`, keyed by account and shared by its keys, run as an autocommit statement before any quota statement. | 60 requests in < 1 s admit 10; two keys share one bucket; no transaction spans steps 9–11. |
| REQ-C6-19 | MUST | M3 | D7's admission order: no charge after a refusing step; validation precedes quotas; a non-2xx refunds and writes no event. | Per-step refusal tests with zero counter and ledger deltas; a handler 500 leaves `used` unchanged. |
| REQ-C6-20 | MUST | M3 | Settlement is one statement (event plus throttled `last_used_at`). A failure alerts and does not fail the response. | Fault injection; 100 calls update `last_used_at` at most twice. |
| REQ-C6-21 | MUST | M3 | The nightly counter-versus-ledger check of the closed day alerts on negative or excess drift; the restore gate rebuilds today's counters. | F11's drift fixture is reported; after a restore drill, counters equal the ledger. |
| REQ-C6-22 | MUST | M1 | One endpoint registry feeds routes, OpenAPI `x-episteme-*` and the ledger's id, class and units, MCP included. | A three-way consistency test; an MCP call and its REST twin write the same `endpoint_id` with different `surface`. |
| REQ-C6-23 | MUST | M3 | `Episteme-Quota`'s `rate_minute` comes from the GCRA state (D6); EP-15 reads the counters behind the headers. | A header parser across a burst; EP-15 equals the last header. |
| REQ-C6-24 | MUST | M4 | The privacy policy's "what we store" section matches D12 and the schema; deletion and export behave per D12. | The test fails on an unlisted user-linked column; after deletion only `usage_events` and `audit_log` hold the id; the export has every listed field. |
| REQ-C6-25 | MUST | M4 | `/coverage` per D10, from the same query as EP-07. | A fixture render; page totals equal EP-07's sums. |
| REQ-C6-26 | MUST | M4 | Docs and the endpoint reference are built from repository Markdown and the OpenAPI; the changelog has an Atom feed. | The build fails on a broken link or an operation missing from the reference; the Atom feed validates. |
| REQ-C6-27 | MUST | M4 | The legal pages are versioned files with D11's contents and deltas; launch fails while any `{{…}}` placeholder is unset. | A grep for `{{` in rendered pages; per-page content checklists. |
| REQ-C6-28 | MUST | M4 | D11's intake: forms into `legal_requests`, throttled, with a honeypot and a 16 KiB cap; DNS-TXT verification; 3-year retention; journaled. | A fixture per kind; a TXT fixture; a retention clock test. |
| REQ-C6-29 | MUST | M4 | Terms changes: at least 30 days' notice for a material version, the notice and banner during it, acceptance at the next sign-in. | 29 days is refused; the notice reaches only non-accepting accounts; acceptance updates `tos_version`. |
| REQ-C6-30 | SHOULD | M4 | D9's four API notice codes, each at most once per response. | Envelope contract tests; MCP passes them through. |
| REQ-C6-31 | MUST | M4 | D13's operator commands, each audited; suspension gives 403 `account-suspended` on REST and MCP. | A test per command; a suspension test on both surfaces. |
| REQ-C6-32 | MUST | M4 | D13's alerts are wired to D1's channel. | An alert-rule test per condition. |
| REQ-C6-33 | MUST | spec | Merge alignment per D14: user-linked state keyed by `account_id`; REQ-C6-10's hash frozen; E-6 and E-7 in E1's graduation map. | No foreign key or index on `github_login` outside `accounts`; E1 lists E-6 and E-7. |
| REQ-C6-34 | MUST | spec | With `episteme.live` on Cloudflare, Bot Fight Mode stays off (D1) and no AI crawler or agent policy is set to Block. | D1's post-deploy probe gets 200 on an MCP `tools/list` call with an agent-style user agent. |

## Register deltas

- **Glossary:**
  - *GCRA*: a token bucket kept as one timestamp;
  - *admission order* and *settlement*;
  - *coarse throttle* and *exact limit*;
  - *deletion cooldown*;
  - *binding cookie*;
  - *endpoint registry*.
- **Sources:**
  - GitHub's OAuth-app pages (authorizing, creating, differences), its REST users and OAuth-applications pages, and
    its secret-scanning partner programme;
  - Cloudflare's rate-limiting rules (and request rate), custom rules, HTTP headers, Bot Fight Mode, AI crawler and
    agent policies, and Turnstile plans;
  - OWASP's session-management and CSRF cheat sheets.
- **Risks:**
  - *R-C6-1:* farms of aged GitHub accounts defeat the age gate. The LLM budget still bounds cost, not unfairness
    (RB-C6-1).
  - *R-C6-2:* GitHub's partner enrolment is not self-serve; until it lands, leaks rely on users and the public form.
  - *R-C6-3:* after a zone move, one Episteme-side Cloudflare toggle can block every API client (REQ-C6-34).
  - *R-C6-4:* metering fails open; the ledger under-records only when settlement fails, and that alerts.
- **Human prerequisites** (extending D1's):
  - **HP-C6-1:** register both GitHub OAuth apps (D1).
  - **HP-C6-2:** create the `legal@`, `privacy@` and `abuse@` role addresses (Google mail exists, F10) and fill D11's
    placeholders.
  - **HP-C6-3:** after launch, enrol in GitHub's secret-scanning programme with the regex `\besk_[0-9A-Za-z]{49}\b`, a
    test account and the endpoint, then set `secret_scanning_enabled`.
