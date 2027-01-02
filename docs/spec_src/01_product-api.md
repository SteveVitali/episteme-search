# Part 01 — Product and API contract

This part defines what episteme-search is and its whole wire contract. The mechanism behind an endpoint lives in the
part cited. It discharges OL-2 (with Parts 05, 06, 07), OL-8 (with Parts 02, 06) and OL-9 (with Part 09).

Schema notation: `type | null` is always present and may be null; `?` marks a member that may be absent; every other
member is always present. Example hosts, titles, keys and documents are fictional. The API version `2027-01-15` in
examples is illustrative.

---

## 1.1 The product, its users and the zero-verbatim rule

episteme-search is a public, Episteme-branded **document search API** over US news (K1). Its contracts follow
Episteme's `/v1` conventions, so the service can merge into Episteme without breaking a client (K1, §1.15).

| Aspect | Rule | Source |
|---|---|---|
| Users | A public free tier: GitHub sign-in, API keys, per-account quotas (Part 08 §8.1, §8.3) | K2 |
| Surfaces | REST search, document lookup, similar documents, AI summaries, Ask, monitors with signed webhooks, and an MCP server | K1; brief D6 |
| Corpus | US news in English, a searchable window of `window_days` (default 90, range 30 to 90; Part 03 §3.5), seeded from CC-NEWS only (Part 04 §4.1) | K3; Q-32; Q-43 |
| Content | Full text is stored for indexing and Ask. **No output carries article text.** | K4 |
| Models, cost | Voyage AI and Claude Opus 5.5 (K5), under a software-enforced cap of about $100 a month (K6; Part 10 §10.5) | K5; K6 |

**The zero-verbatim rule.** Every response field has exactly one verbatim class (§1.9.3). The contract has no field for
body text, passages, snippets, highlights or quotations, and no field for images or vectors. Publisher text reaches a
caller only as short metadata labels (headline, byline names, section slug, outlet name), as a link, and, behind a flag
that ships off, as the publisher's own declared description (`publisher_blurb`; Q-22, Q-40; Part 02 §2.3). Generated
prose passes the verbatim guard of Part 02 §2.2 before it leaves the server.

**Four rules shape every endpoint:**

- **Reads never spend LLM money.** Only EP-05 and EP-06 call Claude; a crawler or an agent loop would otherwise drain
  the budget.
- **Removals bind at read time.** A removed document leaves later pages, matches and unsent webhooks at once, so data
  responses are `no-store`.
- **Fail loud.** Every degradation, clamp, alias or omission that changes what the caller receives is in `notices[]`.
- **Quotas are per account**, so extra keys do not multiply them.

Out of scope: email (Q-23, Q-38), OAuth for MCP at launch (Q-36), a `sections` filter (Part 05 §5.10), corpus listing,
monitor writes over MCP. The full list is in Part 11 §11.10.

---

## 1.2 Endpoint catalog, names and the single registry

### 1.2.1 Catalog

Base URL: `https://search.episteme.live/v1`.

| Id | Method and path | Scope | Daily quota | Ledger class (units) | Stage |
|---|---|---|---|---|---|
| EP-01 | `GET /v1/search` | `read:documents` | first page `search_daily`; later pages `read_daily` | first page `live_read` (2); later `list_page` (2) | M1 |
| EP-02 | `GET /v1/documents/{document_id}` | `read:documents` | `read_daily` | `live_read` (2) | M2 |
| EP-03 | `GET /v1/documents` (`url` or `ids`) | `read:documents` | `read_daily` | `list_page` (2) | M2 |
| EP-04 | `GET /v1/documents/{document_id}/similar` | `read:documents` | as EP-01 | as EP-01 | M2 |
| EP-05 | `POST /v1/documents/{document_id}/summary` | `summarize:documents` | generated `summary_daily`; cache hit `read_daily` | `synthesis` (100); hit `live_read` (2) | M3 |
| EP-06 | `POST /v1/ask` | `ask:query` | `search_daily`, then `ask_daily`; `ask_concurrent` | `synthesis` (100) | M3 |
| EP-07 | `GET /v1/sources` | `read:documents` | `read_daily` | `list_page` (2) | M1 |
| EP-08 | `POST /v1/monitors` | `write:monitors` | `read_daily`; `monitors_active`, `monitors_per_account`, `monitors_global` | `live_read` (2) | M4a |
| EP-09 | `GET /v1/monitors` | `read:monitors` | `read_daily` | `list_page` (2) | M4a |
| EP-10 | `GET /v1/monitors/{monitor_id}` | `read:monitors` | `read_daily` | `live_read` (2) | M4a |
| EP-11 | `PATCH /v1/monitors/{monitor_id}` | `write:monitors` | `read_daily`; the two caps on active monitors, on activation | `live_read` (2) | M4a |
| EP-12 | `DELETE /v1/monitors/{monitor_id}` | `write:monitors` | `read_daily` | `live_read` (2) | M4a |
| EP-13 | `GET /v1/monitors/{monitor_id}/matches` | `read:monitors` | `read_daily` | `list_page` (2) | M4a |
| EP-14 | `POST /v1/monitors/{monitor_id}/rotate-secret` | `write:monitors` | `read_daily` | `live_read` (2) | M4a |
| EP-15 | `GET /v1/usage` | `read:usage` | none | `unmetered` (0) | M3 |
| EP-16 | `GET /v1/versions` | public | none | `unmetered` (0), no event | M1 |
| EP-17 | `GET /v1/openapi.json` | public | none | `unmetered` (0), no event | M1 |
| EP-18 | `POST /v1/mcp` | per tool | per tool | per tool; the methods of Part 07 §7.13 `unmetered` (0) | M4a |
| WH-1 | outbound `POST <webhook_url>` | — | — | — | M4a |

Units are Episteme's weights, recorded for the merge (withdrawn, Q-114) and never billed. Every authenticated request also counts against
`rate_minute` (§1.13). Routes outside this catalog and outside the OpenAPI document (health, console, documentation,
legal and intake pages) belong to Parts 08 and 09.

### 1.2.2 Naming

- Collections are plural nouns; path parameters are snake_case (`{document_id}`); multi-word segments are kebab-case
  (`rotate-secret`); query and body members are snake_case.
- Creates answer 201 with `Location`; deletes answer 204; every other success answers 200.
- Search is a `GET`: it is safe, repeatable and calls no LLM. Query text therefore appears in URLs; §1.13.4 bounds
  where it is kept.

### 1.2.3 The single registry

`es/api/registry.py` holds one entry per catalog row. Routes, the OpenAPI document, the MCP tool map, the usage ledger's
`endpoint_id`, class and units, the contract tests and the canary suite all read it (Part 08 §8.6, Part 11 §11.5).

| Entry member | Content |
|---|---|
| `endpoint_id` | the number in the EP id (1 to 18); the ledger's `endpoint_id` |
| `operation_id` | the EP id in snake_case (`ep_01`) |
| `method`, `path`, `success_status` | as the catalog |
| `scope` | one scope of §1.3.2, or none for EP-16 and EP-17; EP-18 resolves it per tool |
| `quota`, `endpoint_class`, `units` | by variant: first page or later page; generated or cache hit |
| `mcp_tool` | the tool of Part 07 §7.10, or none |
| `idempotent_post` | true for EP-05, EP-06, EP-08 and EP-14 (§1.8) |
| `request_model`, `response_model` | the schemas of this part |

---

## 1.3 Transport, authentication, scopes, account states

### 1.3.1 Transport and request limits

| Rule | Value | Refusal |
|---|---|---|
| Scheme | HTTPS only; port 80 is refused and nothing redirects (Q-68; Part 09 §9.4) | no connection |
| Plain HTTP reaching the application from a global client address | refused; a live key in its header, query or body is revoked with reason `leak_http` (Part 09 §9.6) | 403 `invalid-request` |
| Request body | `application/json`, UTF-8 | 415 `unsupported-media-type` |
| Body size | 16 KiB | 413 `payload-too-large` |
| URL length | 4 KiB | 400 `invalid-request` |
| A credential-named query parameter: `api_key`, `apikey`, `access_token`, `token`, `key` | refused; a live key there is revoked at once with reason `leak_url` and `detail` says so (Q-49; Part 08 §8.4) | 400 `invalid-request` |
| Method the path does not support | — | 405 `method-not-allowed` with `Allow` |
| Unknown `/v1/...` path | — | 404 `not-found` |
| CORS | `/v1` sends no CORS headers; keys do not belong in browsers | — |

No endpoint defines a query parameter with one of those five names. Responses the proxy
makes itself are outside this contract (Part 09 §9.5). The order in which checks run is Part 08 §8.6.

### 1.3.2 Keys and scopes

- The only credential is `Authorization: Bearer esk_…`. The key format is `esk_`, 43 base62 characters from 256 random
  bits, and a 6-character checksum; its alphabet, checksum, hash input, storage and lifecycle are Part 08 §8.3.
- Keys belong to an account. They are created, listed, rotated and revoked only in the web console, and before M4b by
  the operator command (Part 08 §8.3): managing keys through `/v1` would let a leaked key mint more keys.
- Scopes are a closed list with no wildcard: `read:documents`, `summarize:documents`, `ask:query` (Episteme's own
  name), `read:monitors`, `write:monitors`, `read:usage`. §1.2.1 maps them to endpoints. A key is minted with all six
  unless the user narrows it.

### 1.3.3 Authentication outcomes

| Request | Answer |
|---|---|
| No `Authorization` header, or not `Bearer` | 401 `unauthenticated` |
| Malformed key or wrong checksum (no database read); unknown, revoked or expired key | 401 `invalid-credential` |
| Key rotated, inside its grace | served, with the notice `credential-rotating` |
| Key within its expiry notice period (Part 08 §8.3) | served, with the notice `credential-expiring` |
| Account suspended | 403 `account-suspended` |
| Scope missing | 403 `insufficient-scope` with `required_scope` |

Every 401 carries `WWW-Authenticate: Bearer realm="episteme-search"`.

### 1.3.4 Account states

- **`suspended`:** 403 `account-suspended` on every authenticated endpoint and every MCP request. EP-16 and EP-17 stay
  public. Its `active` monitors become `suspended` (`account_suspended`). Its other monitors keep their state, and none
  is evaluated or delivered while the suspension lasts (Part 07 §7.4).
- **Deleted:** its keys no longer exist (401 `invalid-credential`), and its monitors go with it (Part 08 §8.11).

---

## 1.4 Headers, request ids, dated versions, wire shapes, OpenAPI

### 1.4.1 Request headers

| Header | Where | Rule |
|---|---|---|
| `Authorization` | every endpoint except EP-16, EP-17 | §1.3 |
| `Episteme-Api-Version: YYYY-MM-DD` | optional, any | §1.4.4 |
| `Idempotency-Key` | optional, every POST except EP-18 | 1–255 visible ASCII characters; §1.8 |
| `Accept` | EP-06 | `application/json` (default) or `text/event-stream`; neither acceptable → 406 `not-acceptable` |
| `Content-Type: application/json` | POST and PATCH with a body | otherwise 415 |

### 1.4.2 Response headers

| Header | When | Content |
|---|---|---|
| `Episteme-Request-Id` | always, before any SSE event | §1.4.3 |
| `Episteme-Api-Version` | always | the dated version served |
| `Deprecation`, `Sunset`, `Link: <…>; rel="deprecation"` | the served version is deprecated | RFC 9745, RFC 8594 |
| `Episteme-Quota` | every metered response, 429s included | §1.13.3 |
| `Retry-After` | 429, 503, and 409 `idempotency-in-flight` | integer seconds |
| `Idempotent-Replayed: true` | a replayed POST | §1.8 |
| `Cache-Control` | always | data and problem responses `no-store`; SSE `no-store, no-transform`; EP-16 and EP-17 `public, max-age=300` |
| `Vary: Authorization` | data responses | — |
| `X-Accel-Buffering: no` | SSE | a generic hint that an intermediary should not buffer |

### 1.4.3 Request ids

`Episteme-Request-Id` is 32 lowercase hexadecimal characters, minted by the server for every response and never derived
from a client header. The same 128 bits are the problem's `request_id` and the ledger's `call_id`, so one id joins a
response, its log line and its usage event.

### 1.4.4 Dated versions

| Request header | Version state | Answer |
|---|---|---|
| absent | — | the current version |
| well-formed | current, or N-1 | served |
| well-formed | deprecated | served with the deprecation headers |
| well-formed | past its sunset | 410 `api-version-retired` with `supported_versions[]` |
| malformed or unknown | — | 400 `unsupported-api-version` with `supported_versions[]` |

- Versions are additive-only. The current version and N-1 are served. At least 180 days separate deprecation and sunset.
- A request that fails before its version resolves is answered under the current version.
- The first version is dated on the public launch day.

**Additive changes** ship without a new version: new optional request parameters, response members, endpoints, and new
values of an **open set**. The open sets are notice codes, problem slugs, `reason` values (problem, notice, refusal,
`status_reason`, `last_failure_reason`), `published_at_basis` and `ref_type`. Every other enum is closed.

**Breaking changes** (REQ-B1-07) need a new dated version and a new snapshot in `docs/api/` (Part 11 §11.5).

### 1.4.5 EP-16 `GET /v1/versions`

Public. Response 200:

```jsonc
{ "data": { "current": string,
            "versions": [ { "version": string, "released_on": string, "deprecated_on": string | null,
                            "sunset_on": string | null, "notes": string } ] } }
```

Dates are `YYYY-MM-DD`.

### 1.4.6 EP-17 `GET /v1/openapi.json`

Public. The OpenAPI 3.1 document is generated from the registry. It is public because documentation and agent discovery
have to work before sign-up, and it holds nothing specific to a caller.

| Extension | On | Content |
|---|---|---|
| `x-episteme-scope`, `x-episteme-quota`, `x-episteme-endpoint-class` | every operation | from the registry |
| `x-episteme-verbatim` | every response schema field | one class of §1.9.3 |
| `x-episteme-clock` | every timestamp field | one clock of §1.5.2 |
| `x-episteme-open-set: true` | every open-set enum | §1.4.4 |

Errors reference one shared `Problem` schema as `application/problem+json`; the security scheme is HTTP bearer.

EP-16 and EP-17 take no key and no quota; the per-IP limits L1b of Part 09 §9.6 and the L2 throttles of Part 08 §8.5
apply.

---

## 1.5 Ids, timestamps, strict input

### 1.5.1 Ids

`doc_` document and `src_` source (Episteme's prefixes), `mon_` monitor, `mtc_` monitor match, `dlv_` webhook delivery,
`turn_` Ask turn, `acc_` account, `key_` API key, `syn_` syndication group.

- An id is its prefix followed by a lowercase RFC 9562 UUIDv7, matching
  `^(doc|src|mon|mtc|dlv|turn|acc|key|syn)_[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`.
  Clients treat it as an opaque string.
- An issued id is never reassigned. How ids survive a restore is Part 03 §3.3.
- A document that arrives through the Episteme adapter keeps Episteme's `doc_` id.
- A merged-away id resolves to its survivor through `document_aliases`, and the response carries `document-merged`.

### 1.5.2 Timestamps and clocks

Timestamps are RFC 3339 in UTC with a `Z` suffix and second precision, and each declares its clock.

| Field | Clock (`x-episteme-clock`) | Meaning |
|---|---|---|
| `published_at` | `publisher` | the publisher's stated publication time; also the window date. `published_at_basis` names its origin: `metadata`, `url` or `crawl` (ladder: Part 04 §4.7) |
| `modified_at`, `newest_published_at` | `publisher` | the publisher's stated modification time; the newest `published_at` of a source |
| `crawled_at`, `retrieved_at` of a document | `crawl` | Common Crawl's fetch time (the WARC record date), or Episteme's for an adapter document |
| `freshness.ingested_through` | `crawl` | Part 04 §4.3 |
| `indexed_at` | `index` | when this service published the document to the index |
| `generated_at`, `retrieved_at` of generated text | `generation` | when the LLM output was generated |
| `window_expires_at`, `freshness.window_start` | `window` | computed from `search_window()` at read time; never stored (Part 03 §3.5) |
| `matched_at`, `created_at`, `updated_at`, `last_*_at`, `expires_at`, `resets_at`, `resumes_at`, `effective_at` | `service` | this service's transaction clock |

`window_expires_at` = `published_at` + `window_days` × 24 h, with `window_days` as read in the request. A later change
of `window_days` moves it.

Timestamp members are named `*_at`. Five names are fixed exceptions and carry a clock like the rest: `ingested_through`,
`window_start`, `quota_reset` (Episteme's problem member), `previous_secret_valid_until` and `grace_until`. Date-only
members are named `*_on`.

### 1.5.3 Strict input

- An unknown query parameter or body member, a wrong type, a repeated scalar parameter or a value out of range is 400
  `invalid-request` with `invalid_params[{name, reason}]`. Strict parsing catches a misspelt filter that would otherwise
  silently widen a result.
- `name` is the parameter name or a dotted body path (`query.q`). All failing parameters are listed, not only the first.
- Strings are trimmed before their length is checked; control characters are refused; lengths count Unicode code points.
- Comma-separated lists drop surrounding spaces; an empty element is refused.
- A path id that is malformed, unknown, removed, outside the window, or another account's is 404 `not-found`: one
  answer, so no response reveals whether an object existed. A malformed id in a query or body member is 400.

---

## 1.6 Envelopes, freshness, notices, pagination

### 1.6.1 Envelopes

```jsonc
// single object
{ "data": { }, "read_model_watermark": 81234, "freshness": { }?, "notices": [] }
// list: a Relay connection in snake_case
{ "edges": [ { "node": { }, "cursor": "…" } ],
  "page_info": { "has_next_page": true, "has_previous_page": false, "start_cursor": "…", "end_cursor": "…" },
  "read_model_watermark": 81234, "freshness": { }?, "notices": [] }
```

- `read_model_watermark` is an integer: the ingest clock read in the request's snapshot (Part 03 §3.4). It never
  decreases.
- `freshness` is present on every response that carries documents (EP-01 to EP-04, EP-06, EP-13).
- `notices[]` is always present and may be empty. EP-12 answers 204 without a body.
- `start_cursor` and `end_cursor` are null on an empty page.

### 1.6.2 Freshness

`{ "ingested_through": string, "window_start": string }`

- `ingested_through`: how far ingest is complete (Part 04 §4.3).
- `window_start` = `now() − search_window()`, read once per request with the ingest clock, in the same snapshot
  (REQ-F2-16). The same value bounds retrieval and decides `window-clamped`.

### 1.6.3 Notices

A notice is `{code, message, path?, details?}`. It never changes the status code. Each code appears at most once per
response; several causes merge into one entry. `path` names the request parameter concerned. `message` is a server
template that may name parameters and ids, never document text. The code set is
open.

| Code | When | `details` | Owner |
|---|---|---|---|
| `retrieval-degraded` | The {semantic or lexical} leg was unavailable, so {lexical or semantic} results were served | `served` (`"lexical"`, or `"semantic"` when the lexical leg of a `hybrid` request timed out, Q-119) | Part 05 §5.11; Part 07 §7.1 |
| `rerank-skipped` | Results are in fused order | `reason` (open set; `quota` included) | Part 05 §5.11 |
| `unknown-source` | A `sources` or `exclude_sources` value matched no source | `values[]` | §1.10.1 |
| `window-clamped` | A date bound fell before `window_start` and was clamped to it | — | §1.10.1 |
| `ids-not-found` | A lookup by ids missed some | `ids[]` | §1.10.3 |
| `document-merged` | A requested id resolved to a surviving document | `ids[]`, the ids as requested | §1.5.1 |
| `ai-input-excluded` | Ask left relevant documents out because of AI-use opt-outs | `count` | Part 06 §6.2 |
| `teaser-only-excluded` | Ask left relevant documents out because only a teaser is stored | `count` | Part 06 §6.2 |
| `monitor-preview` | A dry run succeeded | `matched_last_24h` | Part 07 §7.3 |
| `monitor-match-cap-reached` | A monitor hit its daily match cap | `day`, `dropped` | Part 07 §7.3 |
| `credential-rotating` | The calling key is in its rotation grace | `grace_until`, `successor_prefix` | Part 08 §8.8 |
| `credential-expiring` | The calling key expires soon | `expires_at` | Part 08 §8.8 |
| `terms-update` | A new terms version is announced and not yet accepted | `version`, `effective_at`, `url` | Part 08 §8.8 |
| `service-notice` | An operator broadcast | — | Part 08 §8.8 |

### 1.6.4 Pagination

| Rule | Keyset lists (EP-07, EP-09, EP-13) | Frozen sets (EP-01, EP-04) |
|---|---|---|
| `first` | 1–100, default 25 | 1–25, default 10 |
| Order | a stable sort key with the id as tie-break | the rank frozen when the set was made |
| Cursor binds | the endpoint, the sort key of its item and a hash of the other parameters | `set_id`, rank and the parameter hash; the set also belongs to one account |
| Lifetime | unlimited, except EP-13 (Part 07 §7.7) | 30 minutes from the first page (`search_set_lifetime_s`, Part 10 §10.5); paging does not extend it |
| Refused as `invalid-cursor` | malformed, or sent with different parameters | malformed, different parameters, another account's, or an expired or vanished set |

- Cursors are opaque base64url strings. Keyset cursors start with `v1k:` before encoding and frozen-set cursors with
  `v1s:`. The EP-13 cursor is signed (Part 07 §7.7).
- `first` is not part of the parameter hash, so a client may change its page size while paging.
- Paging is forward only (`after`). `has_previous_page` is true exactly when `after` was given.
- A page of a frozen set may be shorter than `first` only at the end of the set: a removed document is skipped and the
  page fills from later ranks (Part 05 §5.4).

---

## 1.7 Problem registry

Every non-2xx response made by the application is RFC 9457 `application/problem+json` with `type`, `title`, `status`,
`detail`, `instance` (the request path), `request_id` and `api_version`, plus the extensions below. `type` is
`https://episteme.live/problems/<slug>`. A slug is never renamed. `detail` never echoes a secret, document text or query
text.

| Slug | Status | When | Extensions |
|---|---|---|---|
| `invalid-request` | 400 | malformed parameter or body, unknown member, credential in the URL, URL too long; also 403 for plain HTTP reaching the application and for a disallowed MCP `Origin` | `invalid_params[{name, reason}]` (may be empty) |
| `invalid-cursor` | 400 | §1.6.4 | — |
| `unsupported-api-version` | 400 | malformed or unknown version | `supported_versions[]` |
| `unauthenticated` | 401 | no credential | — |
| `invalid-credential` | 401 | malformed, unknown, revoked or expired key | — |
| `insufficient-scope` | 403 | the key lacks the endpoint's scope | `required_scope` |
| `account-suspended` | 403 | the account is suspended | — |
| `resource-limit-reached` | 403 | a count cap (Part 07 §7.3) | `limit`, `max` |
| `not-found` | 404 | unknown path; §1.5.3's path ids | — |
| `method-not-allowed` | 405 | wrong method | — |
| `not-acceptable` | 406 | `Accept` cannot be met | — |
| `idempotency-in-flight` | 409 | the same key is in progress | `retry_after` |
| `summary-not-available` | 409 | EP-05 cannot summarize | `reason` (open set, Part 06 §6.8) |
| `similar-not-available` | 409 | the document has no vector yet | `reason`: `no_embedding` |
| `api-version-retired` | 410 | past its sunset | `supported_versions[]` |
| `payload-too-large` | 413 | body over 16 KiB | — |
| `unsupported-media-type` | 415 | body is not JSON | — |
| `idempotency-key-reuse` | 422 | the same key with a different request | — |
| `rate-limited` | 429 | `rate_minute`, `ask_concurrent`, `summary_concurrent`, or a per-IP throttle (Part 08 §8.5) | `retry_after`; `quota` (absent for a per-IP throttle) |
| `quota-exceeded` | 429 | a daily quota | `retry_after`, `quota`, `quota_reset` |
| `internal` | 500 | unexpected | — |
| `contract-violation` | 500 | a response failed its own schema, verbatim-class or rights check and was withheld, never trimmed and sent | — |
| `llm-budget-exhausted` | 503 | the LLM budget is spent; EP-05 generation and EP-06 only | `retry_after`, `quota_reset` |
| `service-unavailable` | 503 | load shed before any work, maintenance, the database unavailable, or a model provider failing where no degraded mode exists | `retry_after` |

- `retry_after` equals the `Retry-After` header. A client retries the slugs that carry it, `similar-not-available`
  later, and `internal` only on a read or with an `Idempotency-Key`.
- Fourteen slugs are Episteme's, with the same status and meaning; ten are new (§1.15). The set is open.
- **MCP exception.** Inside EP-18, a JSON-RPC protocol error keeps its JSON-RPC body, with the statuses of §1.14.
  Everything refused before JSON-RPC is a problem.

```jsonc
{ "type": "https://episteme.live/problems/quota-exceeded", "title": "Usage quota exceeded", "status": 429,
  "detail": "The daily Ask quota for this account is used up.", "instance": "/v1/ask",
  "request_id": "a3e0c9d18b7f4e2a9c6d5b4a3f2e1d0c", "api_version": "2027-01-15",
  "retry_after": 22710, "quota": "ask_daily", "quota_reset": "2026-12-02T00:00:00Z" }
```

---

## 1.8 Idempotency

`Idempotency-Key` is optional on EP-05, EP-06, EP-08 and EP-14. Without it, a retry after a
lost response would spend LLM money twice or create a second monitor. MCP has no such header (Part 07 §7.12).

| Element | Definition |
|---|---|
| Scope | (account, endpoint, path parameters, key). `scope_hash` = SHA-256 of the canonical JSON `[endpoint_id, path parameters in template order, key]`; the account is a separate column |
| Fingerprint | SHA-256 of the canonical JSON of the body (an empty body equals `{}`) and the raw `Accept` and `Episteme-Api-Version` values (null when absent). Canonical JSON: sorted members, no insignificant whitespace, UTF-8 |
| Stored outcomes | 2xx, 400, 404, 422 |
| Released outcomes | every other status, an Ask stream that ends in `error`, and an Ask stream the client closed before `done`: the claim is deleted and a retry runs anew |
| Stored response | status, `Content-Type`, `Location`, and the body or the list of SSE events. Never a webhook secret |
| Life | a claim 2 minutes; a record 24 h from the claim, then purged (Part 03 §3.9). Disclosed in the privacy policy (Q-65), as are copies inside disk snapshots for up to 14 days (Q-72) |

**State machine** (table `idempotency_records`; storage rules in Part 03 §3.9):

| State found | Same fingerprint | Other fingerprint |
|---|---|---|
| none, or a claim past its 2 minutes | claim it and run the request | claim it and run the request |
| claimed, under 2 minutes | 409 `idempotency-in-flight`, `Retry-After: 1` | 422 `idempotency-key-reuse` |
| completed, under 24 h | replay | 422 `idempotency-key-reuse` |

- **Claim** writes `created_at`, `expires_at = created_at + 2 min` and no status. **Completion** writes the status, the
  response and `expires_at = created_at + 24 h`, and only while the row still carries the claim's own `created_at`: the
  completion of a holder whose claim was taken over is discarded. For EP-08 and EP-14 the completion is the last
  statement of the transaction that creates or rotates, which rolls back when the claim is gone (Part 03 §3.9.5), so a
  retry never makes a second monitor.
- **Position.** The check runs after authentication, scope, validation and `rate_minute`, and before any daily quota
  (Part 08 §8.6).
- **Removal.** Before a replay the document ids in the stored response are re-checked. If one is no longer listable, the
  record is deleted and the request runs as a first use (Part 02 §2.8).
- **Replay** answers the stored status and body with `Idempotent-Replayed: true`, a new `Episteme-Request-Id` and the
  current `rate_minute` state. It runs nothing, calls no model and charges no daily quota.
- **A streamed Ask** replays its stored events in order, then closes.
- **Webhook secrets.** The record keeps the secret's version number. A replay of EP-08 or EP-14 re-derives that version
  (Part 07 §7.5) into `webhook_secret`.
- **Disconnects.** A closed SSE stream cancels its turn (§1.11.3). A JSON Ask and EP-05 run to completion inside their
  deadline when the client disconnects, so the retry sees 409 and then the replay. The 90 s Ask deadline is inside the
  2-minute claim.

---

## 1.9 Shared objects and the field catalog

### 1.9.1 Objects

```jsonc
SourceRef { source_id: string, name: string, domain: string }   // domain: registrable, lowercase

Provenance {                    // Episteme's seven members, unchanged
  source_id: string | null,     // the outlet for a document or Source; null for an Ask turn
  source_version: integer | null,   // always null here
  retrieved_at: string | null,  // crawled_at for a document; generated_at for generated text; null for a Source
  derivation: "observed" | "extracted" | "resolved" | "inferred" | "generated",
  method_kind: "llm" | "deterministic" | "classical_ml" | "human" | "statistical",
  derived_from: [ { logical_id: string } ],   // the documents behind a generated text
  citation_verdict: string | null             // generated text only; null = not flagged
}

Summary {
  text: string,                 // English, at most 90 words
  generated_at: string,
  ai_generated: true,
  model: string,                // the model that served it
  provenance: Provenance        // derivation "generated", method_kind "llm", derived_from [this document]
}

DocumentCard {
  document_id: string,
  url: string,                  // canonical article URL
  title: string,                // headline, at most 300 characters
  source: SourceRef,
  published_at: string,
  published_at_basis: "metadata" | "url" | "crawl",   // open set
  crawled_at: string,
  authors: string[],            // names only; may be empty
  section: string | null,       // the publisher's section as a lowercase slug
  language: string,             // BCP 47; "en"
  publisher_blurb: string | null,   // null while display_publisher_description is off
  summary: Summary | null,      // only from a valid cache row
  summary_status: "available" | "not_generated" | "ai_input_denied" | "text_unavailable",
  syndication: { group_id: string, copy_count: integer } | null,
  rights: { ai_input: "allow" | "deny" },   // the effective value (Part 02 §2.5)
  provenance: Provenance        // derivation "extracted", method_kind "deterministic"
}

Document = DocumentCard & {
  modified_at: string | null,
  indexed_at: string,
  window_expires_at: string,
  word_count: integer,          // a count over the extracted text
  syndication: { group_id: string, copy_count: integer,
                 copies: [ { document_id: string, url: string, source: SourceRef } ] } | null   // at most 20
}

SearchHit = DocumentCard & { rank: integer, score: number }   // rank: 1-based in the frozen set, with gaps;
                                                              // score compares only within one set

Source {
  source_id: string,
  source_key: string,           // "domain:<registrable domain>", Episteme's form
  name: string, domain: string,
  home_jurisdiction: { country: "US", level: "federal" | "state" | "local", subdivision: null },
  language: string[],
  document_count: integer,      // listable documents now
  newest_published_at: string | null,
  rights: { ai_input: "allow" | "deny" },      // the outlet default
  provenance: Provenance        // derivation "resolved", method_kind "human" or "deterministic"
}

Monitor {
  monitor_id: string, name: string,            // 1–100 characters
  status: "active" | "paused" | "suspended",
  status_reason: string | null,                // open set; values and transitions: Part 07 §7.4
  query: { q: string, retrieval: "hybrid" | "lexical" | "semantic",
           sources: string[], exclude_sources: string[], collapse_syndicated: boolean },
  channel: "webhook" | "poll",
  webhook_url: string | null,
  webhook_secret_prefix: string | null,        // first 8 characters of the current secret
  created_at: string, updated_at: string,
  last_evaluated_at: string | null,
  evaluated_through: integer,                  // the watermark evaluated; derived (Part 07 §7.2)
  last_match_at: string | null,
  delivery: { last_success_at: string | null, consecutive_failures: integer,
              last_failure_reason: string | null } | null        // null for poll; codes: Part 07 §7.5
}

MonitorMatch {
  match_id: string, monitor_id: string, matched_at: string,
  score: number | null,         // cosine, or null when no vector took part
  match_basis: "lexical" | "semantic" | "both",
  document: DocumentCard
}

Citation { ref_type: "document", ref_id: string, ref_version: 1 }   // ref_type is an open set
PageInfo { has_next_page: boolean, has_previous_page: boolean, start_cursor: string | null, end_cursor: string | null }
Freshness { ingested_through: string, window_start: string }
Notice { code: string, message: string, path?: string, details?: object }
```

### 1.9.2 Derived members

| Member | Rule |
|---|---|
| `summary_status` | first that holds: `ai_input_denied` if `rights.ai_input` is `deny`; `text_unavailable` if the document is teaser-only (Part 02 §2.6); `available` if a valid cache row exists (Part 06 §6.8); else `not_generated`, which also covers a cached negative result. `summary` is non-null exactly when it is `available` |
| `syndication.copy_count` | the group's listable members, this document included; it ignores the request's filters (Part 05 §5.5). `syndication` is null outside a group |
| `syndication.copies` | the other listable members, earliest `published_at` first, then `document_id`; at most 20 |
| `Source.home_jurisdiction.level` | from the registry scope: national, government and wire → `federal`; state → `state`; local → `local` |
| `Source.document_count`, `newest_published_at` | `outlet_window_stats` (Part 03 §3.5) |
| `ai_generated`, `model` | on every `Summary` and Ask turn (Part 06 §6.12), beside `provenance`, whose seven members stay Episteme's |

### 1.9.3 Verbatim classes

| Class | Meaning |
|---|---|
| `never` | can never contain publisher text |
| `link` | a URL shown as a link, not as content |
| `metadata` | a short publisher-supplied label shown verbatim |
| `publisher_blurb` | the publisher's declared description, behind the flag of Part 02 §2.3 |
| `generated` | LLM output that has passed the guard of Part 02 §2.2 |
| `user` | text the caller supplied, echoed back |

### 1.9.4 Field catalog

| Field | Class | Filled from |
|---|---|---|
| `document_id` | never | Part 03 §3.3; an adapter document keeps Episteme's id |
| `url`, `copies[].url` | link | Part 04 §4.8 |
| `title`, `authors[]`, `section` | metadata | declared metadata (Part 04 §4.7); authors are names only (Part 02 §2.7) |
| `source.name`, `Source.name` | metadata | outlet registry (Part 02 §2.4) |
| other `source.*` and `Source.*` | never | outlet registry; window statistics |
| `published_at`, `published_at_basis`, `modified_at`, `crawled_at`, `indexed_at`, `window_expires_at` | never | Part 04 §4.7; §1.5.2 |
| `language`, `word_count` | never | extraction; a number, never text |
| `publisher_blurb` | publisher_blurb | the declared description, at most 300 characters (Part 02 §2.3); null while off |
| `summary.text`, `answer.text`, `answer.sentences[].text` | generated | Claude (Part 06) |
| `q`, `question`, `Monitor.name`, `Monitor.query.q`, `Monitor.webhook_url` | user | the caller |
| every other member: ids, counts, scores, enums, flags, clocks, watermarks, `provenance`, citations, `citation_health`, `refusal`, notices, problem text | never | the server; messages come from templates |

Every document-bearing surface (REST, SSE, MCP `structuredContent` and `content`, webhook payloads) passes through the
one display projection of Part 02 §2.1. The Episteme adapter fills the same fields from Episteme's records; no field
changes class.

---

## 1.10 Search, documents, similar, sources

Errors listed per endpoint add to the **common set** of every authenticated endpoint: 400 `invalid-request`, 400
`unsupported-api-version`, 401 `unauthenticated`, 401 `invalid-credential`, 403 `account-suspended`, 403
`insufficient-scope`, 405, 410, 413, 415, 429 `rate-limited`, 429 `quota-exceeded`, 500 `internal`, 500
`contract-violation`, 503 `service-unavailable`.

### 1.10.1 EP-01 `GET /v1/search`

| Parameter | Type | Default | Rule |
|---|---|---|---|
| `q` | string | required | 1–500 characters. `"quoted phrases"` and `-exclusions` bind the lexical leg (Part 05 §5.2) |
| `retrieval` | `hybrid` \| `lexical` \| `semantic` | `hybrid` | `lexical` makes no Voyage call |
| `published_after` | RFC 3339 date-time or `YYYY-MM-DD` | — | inclusive; a bare date means `T00:00:00Z`; before `window_start` it is clamped, with `window-clamped` |
| `published_before` | same | — | exclusive; later than `published_after`. At or before `window_start` it is clamped and the result is empty |
| `sources` | comma-separated, at most 25 | — | a `src_` id or a registrable domain each. An unknown value matches nothing and is reported; if none is known the result is empty, never unfiltered |
| `exclude_sources` | same | — | same form; an unknown value excludes nothing and is reported |
| `sort` | `relevance` \| `newest` | `relevance` | `newest` re-orders the frozen relevance set by `published_at` descending, then `document_id`; it is not a date scan of every match |
| `collapse_syndicated` | boolean | `true` | one representative per syndication group |
| `first`, `after` | — | 10 | §1.6.4 |

Response 200:

```jsonc
{ "edges": [ { "node": SearchHit, "cursor": string } ],
  "page_info": PageInfo,
  "search": { "retrieval": "hybrid" | "lexical" | "semantic",   // the mode actually served
              "sort": "relevance" | "newest",
              "total_results": integer,                         // size of the frozen set, at most 100
              "expires_at": string },                           // when its cursors stop working
  "read_model_watermark": integer, "freshness": Freshness, "notices": [Notice] }
```

- A first page ranks once and freezes at most 100 results for 30 minutes. Later pages re-apply removals and never
  re-rank, embed or call a model (Part 05 §5.7).
- Every filter, the window and removals apply **before** the top-k cut (Part 05 §5.4).
- Latency target for a reranked first page: 1.2 s p95 (Q-50; Part 05 §5.12).

Errors: 400 `invalid-cursor`.

### 1.10.2 EP-02 `GET /v1/documents/{document_id}`

No query parameters. Response 200: `{ "data": Document, "read_model_watermark", "freshness", "notices" }`.

- The document is read through `listable_documents` (Part 03 §3.5), its summary from the cache only.
- A merged id returns the survivor, whose `document_id` differs from the path, with `document-merged`.

Errors: 404 `not-found` for an unknown, removed or expired document.

### 1.10.3 EP-03 `GET /v1/documents`

Exactly one of these parameters; neither or both is 400. `first` and `after` are refused. It never lists the
corpus.

| Parameter | Rule | Result |
|---|---|---|
| `url` | an absolute http(s) URL of at most 2,048 characters, canonicalized with the function ingest uses (Part 04 §4.8) and matched exactly on `url_key_hash` | 0 or 1 nodes |
| `ids` | at most 25 comma-separated `doc_` ids, without repeats | nodes in request order; missing ids in `ids-not-found`; merged ids resolved, with `document-merged` |

Response 200: a connection of `DocumentCard` nodes with `has_next_page: false` and `freshness`. No match is 200 with
empty `edges`.

### 1.10.4 EP-04 `GET /v1/documents/{document_id}/similar`

Parameters: `published_after`, `published_before`, `sources`, `exclude_sources`, `first` and `after`, with EP-01's
rules. Collapse is always on (Part 05 §5.5), so there is no `collapse_syndicated` parameter.

- It uses the document's stored vector, so it makes no embedding, rerank or LLM call (Part 05 §5.8).
- The document and its syndication group are excluded. `score` is cosine similarity rounded to 4 decimal places.
- Results come from a frozen set, with EP-01's lifetime and paging.

Response 200: EP-01's shape with `"similar": { "document_id", "total_results", "expires_at" }` in place of `search`.

Errors: 404 `not-found`; 409 `similar-not-available` with `reason: "no_embedding"`, a transient state while the
embedding is pending, since every admitted document is embedded (Q-35); 400 `invalid-cursor`.

### 1.10.5 EP-07 `GET /v1/sources`

| Parameter | Rule |
|---|---|
| `q` | case-insensitive substring of the name, at most 100 characters |
| `domain` | an exact registrable domain |
| `first`, `after` | §1.6.4 |

Both filters combine with AND. Results are the in-scope outlets of the current registry version (Part 02 §2.4),
ordered by `name`, then `source_id`. Response 200: a connection of `Source` nodes.

There is no `/v1/sources/{source_id}` route: that path is left to Episteme's Source profile (§1.15).

Errors: 400 `invalid-cursor`.

---

## 1.11 Generation

### 1.11.1 EP-05 `POST /v1/documents/{document_id}/summary`

Request: an empty body or `{}`.

Response 200:

```jsonc
{ "data": { "document_id": string, "summary": Summary, "cache": "hit" | "generated" },
  "read_model_watermark": integer, "notices": [Notice] }
```

| Situation | Answer | Charged |
|---|---|---|
| A valid cached summary | 200 `cache: "hit"`, also while LLM features are suspended | `read_daily` |
| No cached summary, the call generates it | 200 `cache: "generated"` | `summary_daily` |
| Another caller is generating it | waits (single-flight, Part 06 §6.8), then 200 `cache: "hit"` or a problem | as a cache hit; a problem charges nothing |
| The account already has a generation in flight | 429 `rate-limited` with `quota: "summary_concurrent"` | nothing |
| `rights.ai_input` is `deny` | 409 `summary-not-available`, `ai_input_denied`; no call | nothing |
| Teaser-only document (Q-33) | 409, `text_unavailable`; no call | nothing |
| Claude declines to summarize the text, or a cached negative says so | 409, `not_summarizable` | `summary_daily` when this request called Claude; nothing for a cached negative |
| The guard fails twice, or a cached negative says so | 409, `quality_gate_failed` | the same |
| LLM budget spent; model provider failing | 503 `llm-budget-exhausted`; 503 `service-unavailable` | nothing |

A negative result is cached without text, so a document that always fails does not cost two calls per request (Part 06
§6.8). A non-2xx answer refunds any unit already taken, except a 409 that this request's
own paid call produced: it keeps its `summary_daily` unit and its usage event, so no account can spend the day's budget
outside its quota.

Errors: 404 `not-found`; 409 `summary-not-available`; 409 `idempotency-in-flight`; 422 `idempotency-key-reuse`; 503
`llm-budget-exhausted`.

### 1.11.2 EP-06 `POST /v1/ask` (JSON)

Request body:

```jsonc
{ "question": string,                                        // required, 1–1,000 characters
  "published_after": string?, "published_before": string?,   // EP-01's rules
  "sources": string[]?, "exclude_sources": string[]?,        // EP-01's rules
  "max_documents": integer? }                                // 1–8, default 6: the size of the context pack
```

Ask takes a question and filters only: no system prompt, instructions or model parameters (REQ-B2-34). The turn's
mechanism, its gate and its deadlines are Part 06.

Response 200:

```jsonc
{ "data": {
    "turn_id": string,
    "question": string,
    "answer": { "text": string,                              // the served sentences joined with one space
                "sentences": [ { "text": string, "citations": [Citation],      // at least one citation
                                 "citation_verdict": string | null } ] } | null,
    "refusal": { "reason": string,                           // open set: Part 06 §6.6
                 "branch": "epistemic" | "policy",
                 "redirect": string | null } | null,         // a server template
    "citation_health": { "sentences_checked": integer, "sentences_flagged": integer,
                         "unsupported_sentence_rate": number },
    "documents": [ DocumentCard & { "cited": boolean } ],    // the context pack, cited documents first
    "ai_generated": boolean,                                 // true when Claude was called
    "model": string | null,                                  // null exactly when ai_generated is false
    "generated_at": string,
    "provenance": Provenance },                              // derived_from = the cited documents
  "read_model_watermark": integer, "freshness": Freshness, "notices": [Notice] }
```

| Rule | Detail |
|---|---|
| `answer` is null | on every refusal except `low_confidence_partial`, which discloses that sentences were withheld from an answer that is served |
| Citations | every `ref_id` is a member of `data.documents`, whose members all have `rights.ai_input: "allow"` and stored full text; `citation_verdict` is null on a served sentence, and dropped sentences are never returned |
| `citation_health` | `sentences_checked` = served + dropped; `sentences_flagged` = dropped; the rate is flagged ÷ checked, and 0 when nothing was checked |
| A refusal | is a 200, because it is an answer about the evidence; quota and budget refusals are 429 and 503 problems |

Charging: one `search_daily` unit for every admitted turn, and one `ask_daily` unit only when Claude is about to be
called (Part 06 §6.10). A turn that ends in a problem, or in an SSE `error`, refunds both and writes no usage event.

Errors: 406 `not-acceptable`; 429 `quota-exceeded` (`search_daily` or `ask_daily`); 429 `rate-limited` with `quota:
"ask_concurrent"` when another Ask of the account is in flight; 503 `llm-budget-exhausted`; 503 `service-unavailable`;
409 and 422 for idempotency.

### 1.11.3 EP-06 (SSE)

`Accept: text/event-stream` selects the stream. Content negotiation is the only switch. An error detected before the
stream opens is an ordinary problem response; once the stream opens the status is 200. Event `id`s are integers rising
by one from 1.

| Event | Data | When |
|---|---|---|
| `turn` | `{ "turn_id", "question" }` | first, at once |
| `documents` | `{ "documents": [DocumentCard] }` | after retrieval, when a pack exists |
| `sentence` | `{ "index", "text", "citations", "citation_verdict" }` | each sentence that passes the gate, in order; `index` from 0 |
| `refusal` | `{ "reason", "branch", "redirect" }` | on a refusal or a partial answer |
| `done` | exactly the JSON response body | last, on success |
| `error` | a problem document | last, on failure; the stream then closes |
| comment `: keep-alive` | — | whenever 15 s would otherwise pass in silence |

- Only whole sentences leave the server, each after the gate (Part 06 §6.5).
- **Retraction.** A `refusal` event with reason `model_declined` after `sentence` events retracts them: the client
  discards them, and `done` carries `answer: null`. `low_confidence_partial` keeps them.
- **Order.** `done` or `error` is the last event and exactly one of them is sent. A refusal before any Claude call sends
  `turn`, `refusal`, `done`.
- **Deadline.** The server ends the turn by `ask_deadline_s` (90 s; Part 09 §9.5), with `error` when no outcome exists.
- **Disconnect.** Closing the stream cancels the Claude call within 2 s. The turn still counts if Claude was called.
- **Resumption.** None: `Last-Event-ID` is ignored. An `Idempotency-Key` replays a finished stream (§1.8).

---

## 1.12 Monitors and webhooks on the wire

A monitor is a saved query plus a delivery channel. Matching, sweeping, caps, delivery and the URL guard are Part 07;
this section is the wire.

### 1.12.1 EP-08 `POST /v1/monitors`

```jsonc
{ "name": string,                              // 1–100 characters
  "query": { "q": string,                      // EP-01's rules
             "retrieval": "hybrid" | "lexical" | "semantic"?,      // default hybrid
             "sources": string[]?, "exclude_sources": string[]?,   // EP-01's rules; default []
             "collapse_syndicated": boolean? },                    // default true
  "channel": "webhook" | "poll",
  "webhook_url": string? }                     // required exactly when channel is "webhook"
```

Response 201 with `Location`:
`{ "data": Monitor & { "webhook_secret": string | null }, "read_model_watermark", "notices" }`.

- `webhook_secret` is `whs_` and 43 base64url characters, null for a poll monitor. It appears only here, in EP-14, and
  in an EP-11 response that changes `channel` to `webhook`.
- Evaluation starts at the current watermark: documents ingested earlier never match.
- The query is embedded once, here (Part 07 §7.1).

| Refusal | Answer |
|---|---|
| The URL guard (Part 07 §7.6), run here, at EP-11 and before every delivery | 400 `invalid-request`, `invalid_params[{name: "webhook_url", reason: <code>}]` |
| Too broad in the dry run (Part 07 §7.3) | 400, `invalid_params[{name: "query.q", reason}]` |
| `semantic` while the threshold is unset, or a lexical query that parses to nothing (Part 07 §7.1) | 400, `invalid_params` on `query.retrieval` or `query.q` |
| `monitors_active`, `monitors_per_account` or `monitors_global` | 403 `resource-limit-reached` with `limit` and `max` |

A dry run that passes adds `monitor-preview`. A `hybrid` monitor whose semantic leg is off or pending adds
`retrieval-degraded`.

### 1.12.2 EP-09, EP-10, EP-12

- **EP-09** is a connection of `Monitor` nodes ordered by `created_at`, then `monitor_id`.
- **EP-10** answers `{ "data": Monitor, "read_model_watermark", "notices" }`.
- **EP-12** answers 204; the monitor's matches go with it and pending deliveries are cancelled. Deleting again is 404.

### 1.12.3 EP-11 `PATCH /v1/monitors/{monitor_id}`

JSON merge semantics over `name`, `query` (replaced as a whole), `channel`, `webhook_url` and `status`.

| Change | Wire effect (transitions: Part 07 §7.4) |
|---|---|
| `query` | dry run as EP-08; evaluated from the current watermark; existing matches stay |
| `status` | the client sets only `active` or `paused`; `suspended` is 400. Activation is subject to both caps |
| `status: "active"` or a new `webhook_url` on a monitor suspended as `webhook_failing` | a synchronous signed `monitor.ping`; a 2xx re-activates, anything else is 400 with the reason |
| `status: "active"` on any other suspension | 400: account unsuspension, or EP-14, restores it |
| `channel: "webhook"` | needs `webhook_url`; mints a secret, returned once |

Response 200: `{ "data": Monitor & { "webhook_secret"?: string }, "read_model_watermark", "notices" }`.

### 1.12.4 EP-13 and EP-14

**EP-13 `GET /v1/monitors/{monitor_id}/matches`** takes `first` and `after`.

- Matches come in ascending `match_seq`, which is matching order. They are kept 30 days (Part 07 §7.3).
- `resume_after` is always present: the cursor for the next poll. Its rule, the cursor's signature and its 30-day age
  limit are Part 07 §7.7. A poll from `resume_after` returns exactly the matches made since, with no repeat and no
  gap.
- A removed document's match is hidden.
- `monitor-match-cap-reached` reports dropped matches.

Response 200: `{ "edges": [ { "node": MonitorMatch, "cursor" } ], "page_info", "resume_after": string,
"read_model_watermark", "freshness", "notices" }`. Errors: 404; 400 `invalid-cursor`.

**EP-14 `POST /v1/monitors/{monitor_id}/rotate-secret`** takes no body.

Response 200: `{ "data": { "monitor_id", "webhook_secret", "webhook_secret_prefix", "previous_secret_valid_until" },
"read_model_watermark", "notices" }`.

- For 24 h each delivery carries two signatures, the new secret's first; then the old secret stops working.
- On a monitor suspended as `secret_reset_required`, EP-14 re-activates it, the old secret is already dead, and
  `previous_secret_valid_until` is null.
- A poll monitor has no secret: 400.

### 1.12.5 WH-1: outbound deliveries

```http
POST /episteme HTTP/1.1
Host: hooks.acme.example
Content-Type: application/json
User-Agent: episteme-search-webhooks/1 (+https://search.episteme.live/docs/webhooks)
Episteme-Event: monitor.matches
Episteme-Delivery-Id: dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87
Episteme-Signature: t=1796142120,v1=<64 lowercase hex characters>
```

| `Episteme-Event` | Body |
|---|---|
| `monitor.matches` | `{ "type", "delivery_id", "monitor_id", "created_at", "matches": [MonitorMatch], "resume_after", "notices" }`, with 1–25 matches; `resume_after` is the cursor EP-13 gives after them |
| `monitor.ping` | `{ "type", "delivery_id", "monitor_id", "created_at", "resume_after" }`; `resume_after` is the last delivered cursor, or null |

| Rule | Value |
|---|---|
| Headers | exactly those above plus transport headers; nothing caller-controlled, no cookies |
| Never in a body | the monitor's `q` or `name`, and any field outside §1.9 |
| Signature | `v1` = lowercase hex HMAC-SHA256(key, `"<t>.<raw body>"`), key = the UTF-8 bytes of the whole secret; two `v1=` entries during overlap. Test vector: Part 07 §7.5 |
| Receiver duties (documented) | compare in constant time; reject `t` more than 300 s off (assumed); deduplicate on `Episteme-Delivery-Id` and `match_id`; drop a match whose document answers 404 (terms, Part 02 §2.14) |
| Success | any 2xx within 10 s; a redirect is a failure and is never followed; the response body is ignored |
| Attempts | at least once; at most 6 attempts (ladder, jitter, `Retry-After`, suspension: Part 07 §7.5, §7.4) |
| Payload time | built at each attempt, so a removed document drops out |
| System of record | EP-13; a dropped delivery stays pollable |

---

## 1.13 Usage, quotas, metering

### 1.13.1 What each quota counts

Values are in Part 10 §10.5 and live in `config/quotas.toml`. Daily windows are UTC calendar days.

| Quota | Counts | On exhaustion |
|---|---|---|
| `rate_minute` | every authenticated `/v1` request, EP-15 and idempotent replays included; the MCP methods of Part 07 §7.9 | 429 `rate-limited` |
| `search_daily` | first pages of EP-01 and EP-04; every admitted Ask turn | 429 `quota-exceeded` |
| `read_daily` | EP-02, EP-03, EP-07 to EP-14; later pages of EP-01 and EP-04; summary cache hits | 429 `quota-exceeded` |
| `summary_daily` | summaries generated, and 409s after a paid call (§1.11.1) | 429 `quota-exceeded` |
| `ask_daily` | Ask turns that call Claude | 429 `quota-exceeded` |
| `ask_concurrent`; `summary_concurrent` | Ask turns in flight; summary generations in flight; REST and MCP together | 429 `rate-limited` |
| `rerank_daily` | reranked first pages of EP-01 and reranks of Ask turns (soft) | 200 in fused order with `rerank-skipped`; never a 429 |
| `monitors_active`, `monitors_global` | active monitors | 403 `resource-limit-reached` |
| `monitors_per_account` | stored monitors in every state (20, Q-74) | 403 `resource-limit-reached` |
| the LLM budget | dollars spent on Claude by the whole service | 503 `llm-budget-exhausted` |

- A refused or shed request, and any request answered non-2xx, charges no daily quota: a unit already taken is refunded.
  Two exceptions: the paid 409 of §1.11.1, and a `rerank_daily` unit whose rerank settled (Part 05 §5.11.1). Such a
  request still counts against `rate_minute` once past that check.
- Admission, refunds and settlement are Part 08 §8.6.

### 1.13.2 EP-15 `GET /v1/usage`

Charges only `rate_minute`, so checking usage never uses up a daily quota. Response 200:

```jsonc
{ "data": {
    "account_id": string, "plan": string,                        // "free"
    "key": { "key_id": string, "display_prefix": string,         // first 12 characters, e.g. "esk_7Hq2LmXw"
             "name": string, "scopes": string[], "status": "active" | "rotating",
             "created_at": string, "last_used_at": string | null, "expires_at": string | null },
    "quotas": [ { "quota": string, "limit": integer, "used": integer, "remaining": integer,
                  "window": "day" | "none", "resets_at": string | null } ],
                // e.g. { "quota": "ask_daily", "limit": 3, "used": 1, "remaining": 2, "window": "day",
                //        "resets_at": "2026-12-02T00:00:00Z" }; summary_daily has limit 10
    "llm_features": { "ask":     { "status": "available" | "suspended", "resumes_at": string | null },
                      "summary": { "status": "available" | "suspended", "resumes_at": string | null } } },
  "read_model_watermark": integer, "notices": [Notice] }
```

- `quotas[]` lists `search_daily`, `read_daily`, `summary_daily`, `ask_daily` and `monitors_active`. `rate_minute` and
  `rerank_daily`, which never refuses, appear only in `Episteme-Quota`.
- `llm_features` is per feature, because Ask suspends before summaries (Part 06 §6.10). `resumes_at` is the next reset
  of the budget that suspends that feature.
- It never shows dollar figures, a GitHub login or an email address.

### 1.13.3 `Episteme-Quota`

An RFC 9651 List. Each member is a quota name with integer parameters `limit`, `remaining` and `reset` (seconds).

- It names `rate_minute` and each daily quota the request touched. `rerank_daily` appears only on a response it
  degraded.
- `rate_minute` is computed from the limiter's state, the rest from the counters EP-15 reads (Part 08 §8.7).
- On an SSE response it reflects the state when the stream opened.

### 1.13.4 The usage ledger and query text

- Every served authenticated call writes one append-only `usage_events` row: `call_id` (the request id), `account_id`,
  `key_id`, `endpoint_id`, `endpoint_class`, `units`, `quota`, `api_version`, `surface` (`rest` or `mcp`), `status`,
  `latency_ms`, `called_at`. EP-16, EP-17, a non-2xx answer other than §1.11.1's paid 409, and an SSE turn ending in
  `error` write none. An idempotent replay writes an `unmetered` one (0 units, no quota).
- **Rebuild.** Daily counters are the sums of events by `quota`, with two rules, because an event holds one quota class:

| Counter | Rebuilt as |
|---|---|
| `search_daily` | events with `quota = search_daily`, plus one for each event with `quota = ask_daily` |
| `ask_daily` | events with `quota = ask_daily` (an Ask that called Claude). An Ask that refused before a call carries `search_daily` |
| `rerank_daily` | settled `spend_calls` rows of feature `rerank`, by account and day |
| the rest | events with that `quota` |

- The rebuild is exact up to the drift a crash between admission and settlement can leave (Part 08 §8.6).
- **Query text** (`q`, `question`, `query.q`) is held only in the request log (at most 30 days, Q-28), in
  `monitors.q`, and in idempotency records (24 h, Q-65, with the disclosed snapshot copies of Q-72). It never enters
  the usage tables, `spend_calls`, metrics or any analytics output. Log redaction: Part 08 §8.4, Part 09 §9.5.

---

## 1.14 MCP on the wire

EP-18 is one stateless Streamable HTTP endpoint at protocol revision 2026-07-28. Its SDK, middleware, tool catalog,
rendering and limits are Part 07 §7.9 to §7.13.

| Aspect | Contract |
|---|---|
| Transport | `POST` only; GET and DELETE are 405 problems with `Allow: POST`; no sessions; `Mcp-Session-Id` and `Last-Event-ID` are ignored; one JSON-RPC request per POST |
| Discovery | `server/discover`; `tools/list` filtered by the key's scopes, in a stable order, with `ttlMs` 300,000 and `cacheScope: "private"`; `listChanged: false`; `capabilities.resources` with one template |
| Server identity | name `episteme-search`, version = the dated API version; instructions: "Search recent US news and cite documents by URL. Results carry metadata, links and AI summaries, never article text. Pass notices to the user." (Part 07 §7.9 adds a sentence) |
| Authentication | the same `esk_` key in `Authorization: Bearer`; never in the URL. No OAuth metadata is published; OAuth 2.1 is a graduation item (Q-36; Part 11 §11.11) |
| `Origin` | absent is allowed; present and not `https://search.episteme.live` is 403 `invalid-request` |
| Execution | one `tools/call` is one `/v1` call through the same engine: same scope, quotas, notices, verbatim classes and ledger row, with `surface: mcp`. A tool call is never cheaper or more permissive than its REST twin |
| Result | `structuredContent` is exactly the `/v1` response body and conforms to the tool's `outputSchema`, derived from the OpenAPI response schema; `content` is one text block in the compact form of Part 07 §7.11, with every notice |
| Resource | template `episteme://v1/documents/{document_id}`, `application/json`, read through EP-02; list results carry no `resource_link` |
| Cancellation | closing the response stream cancels the call |

Failures before JSON-RPC (401, 403, 413, 429) are problems. JSON-RPC errors keep their own body: 400 `-32020` when
`MCP-Protocol-Version`, `Mcp-Method` or `Mcp-Name` disagrees with the body, 400 `-32022` for an unsupported revision,
404 `-32601` for an unknown method, `-32602` for an unknown tool. Invalid arguments and every `/v1` problem are tool
results with `isError: true` whose `structuredContent` is the problem. The full mapping is Part 07 §7.10.

Monitors are read-only through MCP: an agent loop would otherwise create outbound webhooks with no person in between.

---

## 1.15 Merge alignment with Episteme's `/v1`

Every path, scope, slug, header, id prefix and tool name is either disjoint from Episteme's or shared with the same
meaning. Episteme-r2 sources: `src/main/scala/com/episteme/api/v1/` (`V1Endpoints.scala`, `Problems.scala`,
`V1Mcp.scala`) and `docs/adr/`.

The merge this section prepares is withdrawn with §11.12's switch-on (Q-114). The name lists stay, because REQ-B1-43's
lint still keeps this service's names apart from Episteme's; the E-6 and E-7 rows below are withdrawn with the merge
(Part 08 §8.13).

| Element here | Episteme element | Relation |
|---|---|---|
| `GET /v1/search` | none (`/v1/feed?q=` lists stories) | new |
| `/v1/documents…` | none public; Document is a canonical type with prefix `doc_` | new collection over Episteme's object and id space |
| `POST /v1/ask` | `POST /v1/stories/{story_id}/ask` | sibling: same scope, same turn members (`turn_id`, `answer.sentences[].citations[]`, `refusal`, `citation_health`); adds `ref_type` `document`, `answer.text`, `documents`, `generated_at`, `ai_generated`, `model`; omits `sentence_epistemic_tag`, `follow_up_suggestions`, `pending_sections` |
| `GET /v1/sources` (list) | `GET /v1/sources/{source_id}` (profile) | same collection; the detail path stays Episteme's |
| `Source` item | Episteme's Source record | not a subset. Shared: `domain`, `language[]`, `provenance`, `home_jurisdiction` (same object type). Added here: `name`, `source_key`, `document_count`, `newest_published_at`, `rights`. `source_id` here is `logical_id` there |
| `/v1/monitors`, WH-1 | `/v1/watchlists`, `/v1/watchlists/{watchlist_id}/alerts` | parallel: a monitor equals a watchlist with one `saved_search` scope plus one webhook alert; same names (`channel`, `webhook_url`), same `t=,v1=` HMAC-SHA256 signature |
| `/v1/versions`, `/v1/openapi.json`, `/v1/mcp` | same paths | same meaning; the first two are public here, keyed there; MCP revision newer here |
| Keys `esk_` | keys `ek_` | same hash convention, so E-7 imports keys without re-issue (Part 08 §8.13) |
| `/v1/usage`, `notices`, `freshness` | none | new |
| `read_model_watermark`, resource URIs | same | same meaning |
| Data responses `no-store` | `public, max-age` with revalidation | deliberate: a cache would outlive a takedown |
| LLM budget blocks (503) | a budget that never blocks (ADR-0058) | deliberate divergence (K6) |
| Accounts | Orgs | E-6: an account becomes an `individual_api` Org under the same UUID (Part 08 §8.13) |

**Name lists for the lint of REQ-B1-43**, transcribed from 04_B1 §2 and §12. They are complete for problem slugs and
partial for paths, scopes and tools, whose full lists stay in Episteme-r2; the catalogs were to be diffed in full when
the merge was planned (Part 11 §11.12), a diff withdrawn with the merge (Q-114).

| Kind | Shared, same meaning | Episteme only: not to be used here |
|---|---|---|
| Problem slugs | `invalid-request`, `invalid-cursor`, `unsupported-api-version`, `unauthenticated`, `invalid-credential`, `insufficient-scope`, `not-found`, `idempotency-in-flight`, `api-version-retired`, `idempotency-key-reuse`, `rate-limited`, `quota-exceeded`, `internal`, `contract-violation` | `not-entitled`, `org-inactive`, `invalid-as-of`, `duplicate-call`, `export-format-unavailable`, `provenance-missing` |
| Scopes | `ask:query` (Episteme's closed list has 18; the other five here are new names) | — |
| Paths | `/v1/sources`, `/v1/versions`, `/v1/openapi.json`, `/v1/mcp` | `/v1/feed`, `/v1/stories…`, `/v1/sources/{source_id}…`, `/v1/watchlists…`, `/v1/exports`, `/v1/changes` |
| Headers | `Episteme-Api-Version`, `Episteme-Request-Id`, `Idempotency-Key`, `Idempotent-Replayed` | `Episteme-Overage-Billed` |
| Id prefixes | `doc_`, `src_`, `key_` | `wl_`, `al_`, `exp_` |
| Key prefix | — | `ek_` |
| MCP tools | — | `search_stories`, `get_story`, `ask` |

---

## 1.16 Requirements

All 45 ids are live or amended; Part 01 has no withdrawn id. Cross-surface tests (REQ-B1-03, -08, -14, -15, -19, -44)
keep their stage and gain cases as surfaces land (Part 11 §11.5).

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-B1-01 | MUST | M1 | One endpoint registry (§1.2.3) is the single source for routes, the OpenAPI document, MCP tools, ledger ids and contract tests. | A test fails if a catalog entry lacks a route or an OpenAPI operation, if a `/v1` route exists outside the catalog, or if an MCP tool maps to an id not in the catalog. | 04_B1 |
| REQ-B1-02 | MUST | M1 | Authentication uses only `Authorization: Bearer esk_…`, with the key format of §1.3.2, stored as a SHA-256 hash and shown once. A credential-named query parameter is 400, and a live key there is revoked. A missing key is 401 `unauthenticated` with `WWW-Authenticate`; a malformed, unknown, revoked or expired key is 401 `invalid-credential`. | A table-driven test per case; a malformed key causes zero database reads; a store test finds no plaintext secret. | 04_B1; 17_F2 D1; Q-49 |
| REQ-B1-03 | MUST | M1 | Keys are scoped-only, from the closed six-scope list of §1.3.2, with no wildcard. An endpoint called without its scope is 403 `insufficient-scope` with `required_scope`. | A scope-by-endpoint matrix over every registry entry and MCP tool. | 04_B1; S-20 |
| REQ-B1-04 | MUST | M1 | Every application response, problems and SSE included, carries `Episteme-Request-Id`: 32 hex characters minted by the server, never copied from the client. It equals the problem's `request_id` and the ledger's `call_id`. | A request with a `traceparent` gets an underived id; one request is joined across response, log and ledger (the ledger case from M3). | 04_B1 |
| REQ-B1-05 | MUST | M1 | Every non-2xx response made by the application is an RFC 9457 problem with §1.7's members and extensions. `type` comes from §1.7's registry; a slug is never renamed. JSON-RPC errors inside EP-18 keep their own body. | Every error response in the conformance suite validates against the Problem schema; a registry snapshot test fails on a rename or removal. | 04_B1; 16_F1 D6 |
| REQ-B1-06 | MUST | M1 | Dated versioning works as §1.4.4 (absent, current, N-1, deprecated, retired, unknown). At least 180 days separate deprecation and sunset, and EP-16 lists every version. | A policy-violation unit test, and header tests: absent, current and unknown on the one real version; N-1, deprecated and retired on one fixture-only older version. | 04_B1 |
| REQ-B1-07 | MUST | M1 | Each dated version commits a wire-shape snapshot of every response. CI fails a removed, renamed, retyped or nullability-changed field unless a new dated version and snapshot exist. | CI fails on an injected breaking change and passes on an injected additive field. | 04_B1 |
| REQ-B1-08 | MUST | M1 | Lists and cursors follow §1.6.4: bounds and defaults of `first`, opaque cursors bound to the request parameters, 400 `invalid-cursor` for a malformed, mismatched or expired one. Traversal of a mutable list never repeats an item or skips a survivor. | Cursor-misuse tests on EP-01 and EP-07; from M4a, traversal of monitors and matches under concurrent inserts and deletes. | 04_B1 |
| REQ-B1-09 | MUST | M1 | Every data response with a body carries `read_model_watermark` (an integer that never decreases) and `notices[]`; every response that carries documents also carries `freshness`. Notices never change the status code, and each code appears at most once. | A schema test per endpoint; two causes of one notice yield one entry carrying both. | 04_B1 |
| REQ-B1-10 | MUST | M1 | Every timestamp is RFC 3339 UTC with `Z`, is named `*_at` (five named exceptions, §1.5.2), and declares its clock in OpenAPI (`x-episteme-clock`) as in §1.5.2. | An OpenAPI lint fails on a date-time field without a clock, or on a name outside `*_at` and the five exceptions. | 04_B1 |
| REQ-B1-11 | MUST | M1 | Ids follow §1.5.1: format, no reassignment, Episteme's `doc_` id kept for adapter documents, merged-away ids resolved with `document-merged`. | A format regex test, an adapter fixture whose id is unchanged, and a merge-map test. | 04_B1 |
| REQ-B1-12 | MUST | M1 | Input is strict per §1.5.3: an unknown parameter or member, a wrong type or an out-of-range value is 400 with `invalid_params`. The limits of §1.3.1 and of each endpoint are enforced (413 and 415 where they apply). | A fuzzed parameter test per endpoint and a boundary test for each limit. | 04_B1 |
| REQ-B1-13 | MUST | M1 | Data responses carry `Cache-Control: no-store` and `Vary: Authorization`; SSE carries `no-store, no-transform`. `/v1` sends no CORS headers. EP-16 and EP-17 are public with `public, max-age=300`. | A header test per endpoint; a preflight request receives no `Access-Control-Allow-Origin`. | 04_B1; 16_F1 D6 |
| REQ-B1-14 | MUST | M1 | `/v1/openapi.json` is a valid OpenAPI 3.1 document generated from the registry: every operation carries `x-episteme-scope`, `x-episteme-quota` and `x-episteme-endpoint-class`; every response field carries `x-episteme-verbatim`; every error is a Problem. | A structural validator, and a lint for the extensions and for coverage of every registry entry. | 04_B1 |
| REQ-B1-15 | MUST | M1 | No response on any surface (REST, SSE, MCP, webhook) carries article body text. Every field has exactly one class of §1.9.3. | A K4 conformance test over fixtures with known bodies calls every surface. No string outside the classes `metadata`, `publisher_blurb` and `user` shares a run of k = 10 or more normalized words (Part 02 §2.2) with a fixture body; `metadata` values equal the stored metadata byte for byte. | 04_B1; 05_B2 D2; 09_C4 D6; Q-53 |
| REQ-B1-16 | MUST | M1 | `publisher_blurb` is emitted only while `policy_config.display_publisher_description` is on. It is off, and stays off until a later operator ruling (Q-22, Q-40). While off, the field is null, never absent. | The conformance suite runs with the flag on and off; a lint checks the default. | 04_B1; 05_B2; Q-22; Q-40; S-27 |
| REQ-B1-17 | MUST | M3 | Generated text (`summary.text`, `answer.sentences[].text`, `answer.text`) passes the verbatim guard (k = 10 against the body and description of every pack document, headline runs excepted; Part 02 §2.2) before it leaves the server or enters the summary cache. A failing Ask sentence is dropped (`low_confidence_partial`, or `citation_gate_failed` if none survives). A failing summary is regenerated once, then refused with 409 `quality_gate_failed`; only a negative result without text is cached. | A fake LLM that copies fixture bodies and descriptions, covering both outcomes and the cache. | 04_B1; 05_B2 D2; 09_C4 D6, D11 |
| REQ-B1-18 | MUST | M3 | A document whose `rights.ai_input` is `deny` never reaches an LLM: EP-05 answers 409 `ai_input_denied`; Ask excludes it and reports `ai-input-excluded` with a count; search and documents still list it. | The fake LLM client receives no text from denied fixtures. | 04_B1; Q-34; S-19 |
| REQ-B1-19 | MUST | M2 | Removals and de-indexing are enforced at read time on every surface: later pages of a frozen set, monitor matches, webhooks not yet sent, Ask context and summary-cache reads. A direct lookup is 404. | A document removed after page 1 is absent from page 2 and EP-02 answers 404; the EP-13, pending-webhook and Ask cases join at M3 and M4a. | 04_B1; S-20 |
| REQ-B1-20 | MUST | M1 | EP-01 implements §1.10.1, with no `sections` filter; the frozen set holds at most 100 items for 30 minutes; filters apply before the top-k cut; zero results is 200. | Contract tests per parameter; a filtered-out document never appears even when it would rank first; a cursor works at 29 minutes and is `invalid-cursor` at 31. | 04_B1; 07_C2 D12; 13_D2 D9 |
| REQ-B1-21 | SHOULD | M1 | The same EP-01 or EP-04 request at the same `read_model_watermark` returns the same ordered ids, with ties broken on `document_id`. | A replay of 200 fixture queries on a fixed index gives identical top-10 ids with deterministic fake embedding and rerank clients; EP-04 joins at M2. | 04_B1 |
| REQ-B1-22 | MUST | M1 | When the embedding or rerank provider is unavailable or over its budget, EP-01 and Ask serve the degraded mode with `retrieval-degraded` or `rerank-skipped`, never silently. When no mode is possible the answer is 503 `service-unavailable`. | Fault injection per provider; the Ask cases join at M3. | 04_B1 |
| REQ-B1-23 | MUST | M2 | EP-02 and EP-03 implement §1.10.2 and §1.10.3. Summaries come only from the cache and `summary_status` is set. EP-03 accepts exactly one of `url` (canonicalized with the ingest function) or `ids` (at most 25) and reports missing ids with `ids-not-found`. | Contract tests; a URL with tracking parameters resolves to the canonical document. | 04_B1 |
| REQ-B1-24 | MUST | M2 | EP-04 uses stored vectors only, makes no embedding or LLM call, excludes the document and its syndication group, always collapses, and answers 409 `similar-not-available` when no vector exists. | Zero calls on the fake Voyage client; a contract test. | 04_B1 |
| REQ-B1-25 | MUST | M3 | EP-05 implements §1.11.1: a cache hit makes no LLM call, counts only against `read_daily`, and is served while LLM features are suspended; a generation counts against `summary_daily`; concurrent requests for one document generate once and charge the caller that triggered it; an account has one generation in flight; a 409 after the request's own paid call keeps the unit; 409 reasons include `not_summarizable`; a negative result is cached without text. | 10 parallel callers see one fake-LLM call and one `summary_daily` unit; a quota test; a spent-budget test; a second request after a negative makes no call and is not charged, while the first was; a second concurrent generation of one account is 429 `summary_concurrent`. | 04_B1; 09_C4 D9, D11, OQ3 |
| REQ-B1-26 | MUST | M3 | EP-06 JSON implements §1.11.2: the turn shape; `max_documents` default 6, maximum 8; refusal reasons from Part 06 §6.6, `model_declined` included; every citation (`ref_type` `document`) resolves to a member of `data.documents`, all with `ai_input` `allow` and full text; excluded documents are counted in notices; `provenance.derived_from` equals the set of cited documents. | Contract tests with a fake LLM covering an answer, a partial answer and each refusal. | 04_B1; 09_C4 D2, D9, OQ3; Q-33 |
| REQ-B1-27 | MUST | M3 | EP-06 SSE implements §1.11.3: the event order; whole sentences only; `done` equals the JSON body; `model_declined` retracts sentences; a keep-alive at least every 15 s; a close at the 90 s deadline; `Episteme-Request-Id` before the first event; a disconnect cancels the Claude stream within 2 s. | With a fake streaming LLM: no event carries a partial sentence; a mid-stream decline retracts; a silent stream shows a keep-alive; a client that never reads frees its resources by the deadline; a disconnect cancels the fake stream. | 04_B1; 09_C4 D6, D9, OQ3; 16_F1 D6 |
| REQ-B1-28 | MUST | M3 | When the LLM budget or its daily pacing is spent, EP-05 generations and EP-06 answer 503 `llm-budget-exhausted` with `retry_after` and `quota_reset`, EP-15 shows `suspended`, and every other endpoint is unaffected. | With the budget at zero the full endpoint suite runs. | 04_B1 |
| REQ-B1-29 | MUST | M1 | EP-07 implements §1.10.5 with the `Source` object of §1.9.1, `home_jurisdiction` as an object included. There is no `/v1/sources/{source_id}` route. | Contract tests, including one outlet per level; a route-absence test. | 04_B1; 11_C6 D14 |
| REQ-B1-30 | MUST | M4a | EP-08 to EP-12 and EP-14 implement §1.12: the three monitor caps; the dry run; `Idempotency-Key` on create and rotate; no `sections`; the secret shown only where §1.12.1 says; a 24 h overlap signed with both secrets; re-activation by a signed ping; another account's monitor is 404. | Contract tests, a cross-account test, a cap test per cap, a too-broad dry run, a failed ping, and a signature test during the overlap. | 04_B1; 10_C5 D3, D4, D6, D10; Q-74 |
| REQ-B1-31 | MUST | M4a | EP-13 can be tailed: `match_seq` order with a signed cursor; `resume_after` always present; polling from it returns exactly the matches made since, with no repeats and no gaps; `score` may be null and `match_basis` is set; matches are kept 30 days; documents ingested before the monitor never match. | An ingest-and-poll fixture across three sweeps, with an empty page; a cursor over 30 days old is `invalid-cursor`. | 04_B1; 10_C5 D2, D9 |
| REQ-B1-32 | MUST | M4a | WH-1 delivers `monitor.matches` and `monitor.ping` as §1.12.5 (headers, signature, payloads; never `q` or `name`); at least once, with at most 6 attempts on Part 07 §7.5's ladder; no redirect followed; the URL guard at creation and after DNS resolution at every attempt; suspension after sustained failure. | The signature test vector; a guard table (loopback, RFC 1918, link-local, metadata, IPv4-mapped IPv6, decimal and hex IPv4, a trailing dot, a rebinding name); a redirect not followed; the ladder on a fake clock. | 04_B1; 10_C5 D5 to D8 |
| REQ-B1-33 | MUST | M3 | EP-15 implements §1.13.2: `used` and `remaining` are consistent with enforcement; it never reports dollars or GitHub identity. | A test spends quotas and compares EP-15 with the 429 thresholds and the headers. | 04_B1; 11_C6 D8; 13_D2 D5 |
| REQ-B1-34 | MUST | M3 | The quotas of §1.13.1 are enforced per account, at the values of Part 10 §10.5 (`ask_daily` 3 and `summary_daily` 10, Q-55). Daily windows are UTC days; counters are durable in Postgres. A 429 carries §1.7's extensions. Non-2xx outcomes are not counted, apart from §1.13.1's two exceptions. Every admitted Ask turn takes one `search_daily` unit, and `ask_daily` counts only when Claude is about to be called. Extra keys do not multiply quotas. | Quota tests per class; a restart test; a two-keys-one-account test; an Ask that refuses before a call leaves `ask_daily` unchanged; a 409 after a paid summary call uses one unit, a cached negative none. | 04_B1; 09_C4 D13; 18_F3; Q-55 |
| REQ-B1-35 | MUST | M3 | Every metered response carries `Episteme-Quota` as a valid RFC 9651 List per §1.13.3. | A Structured Field parser test; a consistency test against EP-15. | 04_B1; 11_C6 D6; 13_D2 D5 |
| REQ-B1-36 | MUST | M3 | Every POST except EP-18 honours `Idempotency-Key` per §1.8: stored outcomes replay with `Idempotent-Replayed: true`, no quota charge and no LLM call, unless a document in them was removed; a different request is 422, an in-flight duplicate 409; a claim lapses after 2 minutes; the stored response lives 24 h, is then purged, and is disclosed in the privacy policy (Q-65, Q-72); a streamed Ask replays its events; a webhook secret is never stored and is re-derived. | A chaos test retries EP-05, EP-06 (JSON, and SSE lost after `done`) and EP-08 through injected timeouts: one LLM call or one monitor, and one charge. A canary secret is absent from the store. A stored Ask whose document was removed is not replayed. EP-08 and EP-14 join at M4a, with a kill between the resource's commit and the record's completion. | 04_B1; 17_F2; Q-65; Q-72 |
| REQ-B1-37 | MUST | M3 | Every served authenticated call writes one append-only usage event with the fields of §1.13.4 and no query text. The daily counters can be rebuilt by §1.13.4's rules, within the drift bound of Part 08 §8.6. | Counters rebuilt after a mixed workload, Ask with and without a Claude call, rerank and a paid summary 409 included, equal the live ones; a search of ledger rows for fixture query strings finds none. | 04_B1; 11_C6 D7; S-62; S-63; S-84 |
| REQ-B1-38 | MUST | M4a | EP-18 implements §1.14 over MCP 2026-07-28 Streamable HTTP, statelessly: 405 on GET and DELETE; 400 `-32020` on header and body mismatch; 403 on a disallowed `Origin`; `tools/list` filtered by scope and stable in order; each `tools/call` is one `/v1` call through the shared engine, with the same scope, quota, ledger row, notices and verbatim classes. | Conformance tests with an MCP client; a parity test of each tool's `structuredContent` against the REST response; a ledger parity test. | 04_B1 |
| REQ-B1-39 | MUST | M4a | MCP results: `structuredContent` conforms to an `outputSchema` derived from the OpenAPI response schema; one text block carries Part 07 §7.11's rendering with every notice; no `resource_link` in list results; `/v1` problems and invalid arguments are `isError: true`; an unknown tool is `-32602`. | Schema validation of every tool result in the suite; golden files; error-path tests. | 04_B1; 10_C5 D13 to D15 |
| REQ-B1-40 | SHOULD | M4a | The MCP server also serves clients on handshake revisions (2025-11-25 and earlier), statelessly, through the pinned SDK without custom transport code. | A legacy-client smoke test. | 04_B1; 10_C5 D11 |
| REQ-B1-41 | SHOULD | M4a | MCP exposes the resource template `episteme://v1/documents/{document_id}` and reads it through EP-02. | `resources/templates/list` and `resources/read` tests. | 04_B1 |
| REQ-B1-42 | MUST | M4a | MCP authenticates with the same `esk_` keys in `Authorization: Bearer` and never accepts a token in the URL. OAuth 2.1 is a graduation item (Q-36). | REQ-B1-02's tests on `/v1/mcp`. | 04_B1; Q-36 |
| REQ-B1-43 | MUST | M1 | No path, scope, problem slug, header, id prefix or MCP tool name in the registry reuses an Episteme-r2 `/v1` name with a different meaning (§1.15). | A unit test checks the registry against §1.15's name lists and fails on an overlap outside the "shared" column; tool names join at M4a. | 04_B1; 15_E1 D2 |
| REQ-B1-44 | MUST | M1 | A suspended account gets 403 `account-suspended` on every authenticated endpoint and MCP request. Its monitors are neither evaluated nor delivered, and its `active` ones become `suspended`. | A suspension fixture across all endpoints; the MCP and monitor cases join at M4a. | 04_B1; S-20 |
| REQ-B1-45 | MUST | M4c | Query text (`q`, `question`, `query.q`) never enters long-term analytics or the usage ledger. Logs that hold request URLs or bodies are kept at most 30 days (Q-28). | A sentinel query string is absent from analytics outputs; a retention-configuration lint. | 04_B1; Q-28 |

### Open measurements and assumed values

| Item | State | Resolved at |
|---|---|---|
| First-page latency of 1.2 s p95 with rerank | derived, not measured on the VM (07_C2 §7; Q-50) | M4c, Part 05 §5.12 |
| Verbatim-guard drop rate at k = 10 | 6.6% of sentences on a small sample (measured, 09_C4); target at most 2% | M3, Part 06 §6.13; Q-53 if it fails |
| The semantic-match threshold that `retrieval: "semantic"` monitors need | unset until calibrated on real vectors | M4c or after opening, Part 07 §7.1 |
| Whether hosted MCP clients show `outputSchema` or `structuredContent` to the model | UNVERIFIED (10_C5 OQ2) | M4c, Part 07 §7.13 |
| `rate_minute`, `search_daily`, `read_daily`, `monitors_active` values | assumed (Part 10 §10.5) | 30 days after launch, Part 10 §10.1 |
