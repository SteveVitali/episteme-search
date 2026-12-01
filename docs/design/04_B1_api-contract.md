# 04_B1 — The public `/v1` API contract

**Stream:** B
**Ledger rows covered:** B1
**Researched:** 2026-12-01
**Author:** row worker (B1)
**Depends on notes:** none (wave 1 runs in parallel; this note names what it needs from A1, A2, A3, B2, C1–C6, D1, D2)
**Confidence overall:** medium. The conventions are read directly from Episteme-r2's `/v1` code and ADRs and the MCP
revision from its published specification, so the wire shapes are well grounded. Quota numbers, the verbatim-run
threshold and the availability of some metadata fields are assumptions that A1, B2, C4 and D2 must confirm.

---

## Summary

episteme-search exposes 18 HTTP endpoints under `https://search.episteme.live/v1`, one outbound webhook and one MCP
server, all following Episteme-r2's `/v1` conventions: plural resource collections, `{snake_case}` path ids, typed
`<prefix>_<UUIDv7>` ids, RFC 9457 problem documents under `https://episteme.live/problems/`, Relay cursor
pagination in snake_case, dated versions in an `Episteme-Api-Version` header, scoped-only bearer keys,
`Idempotency-Key` on every POST, a per-object `provenance` member, and an MCP endpoint at `/v1/mcp`. The resources
are disjoint from Episteme's story-centred catalog, so episteme-search can later sit beside it without a path or
scope collision. The one shared collection is `sources`, which takes Episteme's own Source vocabulary. Ask
(`POST /v1/ask`) is the corpus-wide sibling of Episteme's `POST /v1/stories/{story_id}/ask` and reuses its turn
shape.

Under brief K4 the contract has **no field that can carry article body text**: there are no snippets, highlights,
passages or quotations. Every response field has a declared verbatim class: never, link, metadata, publisher blurb,
generated or user. Generated prose (summaries and Ask sentences) must pass a verbatim-run guard before it leaves the
server. The publisher blurb stays switched off until Q-22 is answered. Reads never spend LLM money: a summary is
generated only by an explicit `POST`, Ask streams one gated sentence at a time, and a global LLM budget can shut off
both features while search keeps working. The note ends with the MCP tool list, a field catalog, a problem
registry, a quota table, a merge-alignment table against Episteme's `/v1`, 45 requirements with acceptance checks,
and 11 open questions, 3 of them for the operator.

---

## 1. Inputs read

| Input | What was read | Cited as |
|---|---|---|
| Episteme-r2 `/v1` code | `src/main/scala/com/episteme/api/v1/` — `V1Endpoints.scala`, `V1WireShapes.scala`, `Problems.scala`, `V1Paging.scala`, `ApiVersioning.scala`, `V1Mcp.scala`, `V1OpenApi.scala`, `V1Pricing.scala`, `V1AskService.scala`, `V1Rights.scala`, parts of `V1Engine.scala`, `V1ProductServices.scala`, `model/Operational.scala`; `src/main/scala/com/episteme/server/routes/v1/V1HttpApi.scala`; `src/main/scala/com/episteme/identity/ApiKeys.scala`, `Metering.scala`, `Plans.scala` (grep); `src/main/scala/com/episteme/source/RightsUsage.scala`, `SourceRecord.scala`; `src/main/scala/com/episteme/ask/RefusalReason.scala`, `AskContract.scala`; `src/main/scala/com/episteme/domain/canonical/Traceability.scala`; `src/main/scala/com/episteme/domain/readmodel/CacheDirective.scala` | repository-relative paths |
| Episteme-r2 ADRs | ADR-0008 (store aggressively, display conservatively), ADR-0030 (id scheme), ADR-0127 (SSE), ADR-0190 (institutional API boundary), ADR-0235 (Ask refusal taxonomy), ADR-0249 (Ask sentence-granular streaming), ADR-0277 (API keys and metering), ADR-0279 (API projection duality), ADR-0280 (provenance envelope), ADR-0281 (versioning, errors, pagination, idempotency), ADR-0282 (MCP surface), ADR-0283 (scopes and metering unit), ADR-0284 (rights disclosure gate), ADR-0459 (I17 build realization) | `docs/adr/ADR-nnnn-*.md` |
| Episteme-r2 policy and data | `docs/research/R2-F10_legal-posture.md` (lines on the display ceiling), `docs/tickets/175_RS3.2__corpus-document-rights-block.md`, `docs/build/reports/R2-source-pilot.csv` (header and first rows) | repository-relative paths |
| Prior private design input | its specification digest (orientation and Part I) and Part I's cross-surface conventions (admission, idempotency, determinism, freshness and clocks, lists, warnings and notices, streaming) | "prior private design input"; only general principles are restated (§F18), never its external wire contract (K10) |
| Web | MCP versioning page, MCP 2026-07-28 authorization, Streamable HTTP and tools pages; IETF draft-ietf-httpapi-ratelimit-headers-12 (datatracker page, HTML and plain text) | URLs in the findings |

No paid API calls were made. Cost: $0.

---

## 2. Findings

### F1 — Episteme's `/v1` path and method conventions

**Claim:** Episteme's `/v1` is one catalog of 44 endpoints, all under `/v1/`. It uses plural collections with `{snake_case_id}` path parameters, kebab-case multi-word path segments and snake_case query parameters. GET is for reads; POST is for creation and for generation (`POST /v1/stories/{story_id}/ask`). Creates return 201, asynchronous jobs 202 and deletes 204. One catalog drives the routes, the OpenAPI document, the MCP tools and the conformance suite.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/V1Endpoints.scala`: the `all` list holds 44 `V1Endpoint`s; examples are `/v1/sources/{source_id}/coverage-profile`, `/v1/watchlists/{watchlist_id}/alerts/{alert_id}` (DELETE, `successStatus = 204`), `/v1/exports` (POST, 202) and `materiality_min`/`as_of_valid` query names. The class comment says the catalog "is the single source the routes, the OpenAPI document, the MCP tool map, the conformance suite, and the guard all read". `violations()` enforces unique ids and routes, the `/v1/` prefix, and that only the MCP transport and the two meta documents have no scope.
**Retrieved:** 2026-12-01T17:27Z
**Implication for the spec:** episteme-search keeps one endpoint catalog (§5) and generates routes, OpenAPI, MCP tools and contract tests from it (REQ-B1-01). Its paths follow the same style.

### F2 — Ids are typed surrogate keys; `doc` and `src` are Episteme's prefixes for documents and sources

**Claim:** A canonical id is `<type_prefix>_<uuidv7>`, with `doc` reserved for Document and `src` for Source. Content hashes are never ids. Operational objects use short prefixes (`wl_`, `al_`, `exp_`, `key_`). The external API never re-mints or aliases a canonical id.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `docs/adr/ADR-0030-id-scheme.md` (format, prefix list including `src` and `doc`, ids never reused, merges mint a new id and record predecessors). `V1ProductServices.scala` mints `s"wl_$id"`, `s"al_$id"` and `s"exp_$id"`; `identity/ApiKeys.scala` mints `key_<uuid>`. `docs/adr/ADR-0279-api-projection-duality.md`: ids are keyed "off the canonical P2.2 `logical_id` unmodified — no external re-minting, aliasing, or slug-as-primary-key".
**Retrieved:** 2026-12-01T17:30Z
**Implication for the spec:** documents are `doc_<uuidv7>` and sources `src_<uuidv7>`. A document that arrives later through the Episteme adapter keeps Episteme's own `doc_` id (REQ-B1-11). New operational prefixes must not collide with Episteme's (§12).

### F3 — Envelope and pagination

**Claim:** A single object comes back as `{data, as_of, read_model_watermark}`. A list is a Relay connection in snake_case: `{edges:[{node,cursor}], page_info:{has_next_page,has_previous_page,start_cursor,end_cursor}}`. Paging uses `first` (default 25, maximum 100) and `after`. A cursor is an opaque base64url keyset token over a stable sort key, never an offset. A bad page size or cursor is a 400.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `V1OpenApi.scala` (`single()` and `connection()` schemas, `PageInfo` required members); `V1Paging.scala` (`DefaultFirst = 25`, `MaxFirst = 100`, `V1Cursor` prefix `v1k:`, its comment "NEVER a numeric offset"); `docs/adr/ADR-0459-...md` item 6 (the snake_case `page_info` wins over the spec's camelCase).
**Retrieved:** 2026-12-01T17:28Z
**Implication for the spec:** episteme-search adopts the envelope and the connection shape unchanged. It adds `notices` and `freshness` (D4) and drops `as_of` until it offers pinned reads.

### F4 — Errors are RFC 9457 problem documents with a stable slug registry

**Claim:** Every `/v1` error is `application/problem+json` with `{type, title, status, detail, instance, request_id, api_version}`; a 429 adds `retry_after` (seconds) and `quota_reset` (RFC 3339). `type` is `https://episteme.live/problems/<slug>`, and a slug is never renamed. The registry has 20 slugs.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/Problems.scala` (`ProblemTypes.Base`, the 20 `ProblemType`s, `Problem.RequiredMembers`); `docs/adr/ADR-0281-api-versioning-errors-pagination.md` (the decision and its RFC 9457 citation).
**Retrieved:** 2026-12-01T17:28Z
**Implication for the spec:** episteme-search reuses 14 of Episteme's slugs with the same meaning and adds 10 new ones under the same base (§10).

### F5 — Dated, additive-only versioning with a wire-shape diff in CI

**Claim:** A client selects a version with `Episteme-Api-Version: YYYY-MM-DD`; without the header it gets the latest. At least the current version and the one before it (N-1) are served, and a deprecated version keeps working for at least 180 days. A deprecated version answers with `Deprecation` (RFC 9745), `Sunset` (RFC 8594) and `Link rel="deprecation"`; a retired one answers 410. An unknown or malformed version is a 400. CI diffs each endpoint's response shape against a committed snapshot per dated version, and fails a breaking change unless a new version was minted.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `ApiVersioning.scala` (`ApiVersions.Header`, `MinDeprecationWindowDays = 180`, `VersionResolution.headers`, `VersionPolicy.resolve`, `violations`); `V1WireShapes.scala` (`isBreaking`: removed, retyped and nullability-changed fields break; added fields do not); `ADR-0459` item 8.
**Retrieved:** 2026-12-01T17:29Z
**Implication for the spec:** adopted as is (REQ-B1-06, REQ-B1-07).

### F6 — Authentication, keys and scopes

**Claim:** REST credentials travel only as `Authorization: Bearer <secret>`. A URL query parameter named `api_key`, `apikey`, `access_token`, `token` or `key` is refused with a 400. A key secret is `ek_` plus 256 random bits in base64url; it is stored as a SHA-256 hash and a 10-character display prefix, and shown exactly once. Rotation keeps both keys working for a 7-day grace window. Keys are scoped-only, drawn from a closed vocabulary with no wildcard; Ask is scope `ask:query`.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/server/routes/v1/V1HttpApi.scala` (`ForbiddenQueryCredentials`, Bearer parsing); `src/main/scala/com/episteme/identity/ApiKeys.scala` (`ApiScope` closed list of 18 scopes, `"ek_" + Base64...`, `displayPrefix = secret.take(10)`, SHA-256 `hash`); `docs/adr/ADR-0277-identity-apikey-metering.md`; `docs/adr/ADR-0283-api-scopes-metering.md`.
**Retrieved:** 2026-12-01T17:31Z
**Implication for the spec:** episteme-search uses the same mechanism with its own `esk_` prefix and six scopes, one of them Episteme's `ask:query` (D9).

### F7 — Metering, quota and response headers

**Claim:** Episteme meters a weighted billable request by `endpoint_class` (`cached_read` = 1, `live_read` = 2, `list_page` = 2, `snapshot_mint` = 25, `synthesis` = 100, `bulk_export` by rows). Usage goes into an append-only ledger with counters that can be rebuilt from it; the in-process rate limiter is only a coarse abuse throttle. The free API rung is 2,000 units a month with `deny` on exhaustion. Responses carry `Episteme-Request-Id` (minted by the server, never taken from the client's `traceparent`), `Episteme-Api-Version`, `Vary: Authorization`, `Idempotent-Replayed: true` on a replay and `Episteme-Overage-Billed` when it applies. A problem response carries `Cache-Control: no-store` and, on a 429, `Retry-After`. Successful responses carry **no** rate-limit headers.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `identity/Metering.scala` (`EndpointClass` weights); `identity/Plans.scala` line 244 (`ApiDev`: `UsageQuota(QuotaMetric.ApiUnits, 2000L, QuotaExhaustionPolicy.Deny)`); `V1Engine.scala` lines 92–113 (headers, problem responses) and 551–571 (success headers, `Vary: Authorization`); `V1HttpApi.scala` (server-minted request id); `ADR-0283`.
**Retrieved:** 2026-12-01T17:31Z
**Implication for the spec:** episteme-search records Episteme's `endpoint_class` and units in its ledger so usage can be re-derived after a merge. It enforces per-feature daily quotas, not a weighted monthly allowance (D7), and adds one quota header that Episteme does not have (D8).

### F8 — Idempotency semantics

**Claim:** Every POST accepts `Idempotency-Key`, scoped to (org, endpoint, path parameters, key) and checked against a request fingerprint. A retry with the same request replays the stored result, sets `Idempotent-Replayed: true`, and is neither re-run nor re-billed. A different request under the same key is 422 `idempotency-key-reuse`; a retry racing the first is 409 `idempotency-in-flight`. Only deterministic outcomes (2xx, 400, 404, 422) are stored. A 401, 403, 409, 410, 429 or 5xx releases the key. An in-flight claim lapses after 2 minutes, and a stored result replays for 24 hours.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `docs/adr/ADR-0459-i17-intelligence-api-build-realization.md` items 10 and 17; `Problems.scala` (`IdempotencyReuse` 422, `IdempotencyInFlight` 409); `V1OpenApi.scala` (adds the `Idempotency-Key` header parameter to every POST).
**Retrieved:** 2026-12-01T17:30Z
**Implication for the spec:** adopted unchanged (REQ-B1-36). It matters most on Ask and summary generation, where a retry would otherwise spend LLM money twice.

### F9 — Every fact-asserting object carries a `provenance` member

**Claim:** Each fact object in a `/v1` response, and each MCP `structuredContent`, carries `provenance{source_id, source_version, retrieved_at, derivation ∈ {observed, extracted, resolved, inferred, generated}, method_kind ∈ {llm, deterministic, classical_ml, human, statistical}, derived_from[], citation_verdict}`. Raw model, prompt, run and tool versions never appear outside an authorized audit tier. `citation_verdict` is null for an entailed sentence (the silent default) and is set only on generated text.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `docs/adr/ADR-0280-api-provenance-envelope-closure.md`; `V1OpenApi.scala` (the `Provenance` schema with its enums); `V1Mcp.scala` (`ProvenanceSchema` in every tool `outputSchema`).
**Retrieved:** 2026-12-01T17:29Z
**Implication for the spec:** documents, sources, summaries and Ask turns carry the same seven-member `provenance` (D4), so Episteme's conformance rule holds after a merge. The model id stays off the wire.

### F10 — Rights shape the projection, and the display posture is zero verbatim

**Claim:** Episteme's usage axes are `crawl`, `index`, `aiInput`, `aiTrain` and `redistributeVerbatim`, each `allow | deny | unspecified`. An object whose `index` is denied is never returned, not even as a bare id, and a direct lookup is a 404. When `redistributeVerbatim` is denied, the object is returned as metadata, a rights-safe snippet and a link-out. The display ceiling is zero verbatim until counsel and the operator set one; wire copy defaults to "link, headline and teaser".
**Status:** VERIFIED
**Evidence:** Episteme-r2 `source/RightsUsage.scala` (`UsagePermissionSet`, `PermissionAxis` wire names); `api/v1/V1Rights.scala` (`RightsDecision{listable, redistribute, attributeSource}`, fail-closed); `docs/adr/ADR-0284-api-rights-disclosure-gate.md`; `docs/adr/ADR-0008-...md`; `docs/research/R2-F10_legal-posture.md` line 140 ("The display ceiling stays at zero verbatim until counsel and the operator set it") and line 27 (wire copy: "link, headline and teaser").
**Retrieved:** 2026-12-01T17:33Z
**Implication for the spec:** brief K4 is stricter than Episteme's snippet path: episteme-search has **no** snippet field at all. The headline (title) is shown as metadata, consistent with Episteme's "headline" allowance. The teaser, which is the publisher blurb, waits on Q-22. A document removed from the index is a 404 everywhere (REQ-B1-15, REQ-B1-19).

### F11 — Ask: turn shape, refusal taxonomy and sentence-granular streaming

**Claim:** Episteme's Ask returns `{turn_id, answer{sentences[{text, sentence_epistemic_tag, citations[{ref_type, ref_id, ref_version}], citation_verdict}], follow_up_suggestions}, refusal, citation_health{sentences_checked, sentences_flagged, unsupported_sentence_rate}}` with `Cache-Control: no-store`. Its refusal `{reason, branch, pending_sections, redirect}` has three independent branches: epistemic (`ungrounded_no_context`, `not_yet_computed`, `citation_gate_failed`), policy (`out_of_scope_normative_arbitration`) and business (`rate_limited`). It also has `low_confidence_partial`, which discloses that some sentences were withheld rather than refusing. On `/v1`, quota refusals are RFC 9457 429s that happen before the turn runs. A question is at most 2,000 characters. A stream reveals whole sentences only, after each passes the gate; "no token-level stream from the raw generation call may reach the client". `ref_type` is open on read.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `api/v1/V1AskService.scala` (`MaxQuestionChars = 2000`, `project()` shape, no-store); `ask/RefusalReason.scala`; `ask/AskContract.scala` lines 180–215; `domain/canonical/Traceability.scala` (`{ref_type, ref_id, ref_version}`, open on read); `docs/adr/ADR-0235-ask-refusal-taxonomy.md`; `docs/adr/ADR-0249-ask-stream-gating.md`; `ADR-0459` item 18(f).
**Retrieved:** 2026-12-01T17:31Z
**Implication for the spec:** `POST /v1/ask` reuses the turn shape, a subset of the refusal reasons, and sentence-granular SSE, with a new `ref_type` value `document` (EP-06).

### F12 — Watchlists, alerts and signed webhooks

**Claim:** A watchlist is `{watchlist_id, subject, name, scope_refs[{kind, ref}], as_of_pin, created_at, updated_at}`, and `kind` includes `saved_search`, whose `ref` is query text. An alert is `{alert_id, watchlist_id, channel ∈ {email, push, webhook}, materiality_min, active, recipient_user_id, webhook_url, created_at}`, and its signing secret is shown once at creation. The webhook signature is `t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`. A webhook URL must be https without credentials, and loopback, private, link-local and metadata hosts are refused, including alternate address spellings.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `api/v1/model/Operational.scala` (`WatchScopeKind.SavedSearch`, `Watchlist`, `AlertSubscription`); `V1ProductServices.scala` lines 234–310 (per-alert secret, https validation) and 371–381 (`V1Hmac.sign(secret, s"$ts.$text")`, header value `s"t=$ts,v1=$sig"`); `ADR-0459` items 12, 17 and 19(a).
**Retrieved:** 2026-12-01T17:32Z
**Implication for the spec:** a Monitor is a watchlist with one `saved_search` scope plus one alert, with the same `channel`/`webhook_url` names and the same signature scheme. It gets its own `/v1/monitors` collection (D11), and brief Q-23 drops email.

### F13 — Episteme's MCP server

**Claim:** Episteme serves MCP at `POST /v1/mcp` (JSON-RPC 2.0 over Streamable HTTP, written to MCP 2025-06-18). Each tool is a facade over exactly one `/v1` endpoint, with the same scope, metering, envelope and `as_of`. Tools are snake_case (`search_stories`, `get_story`, `ask`, …). Each has an `inputSchema` with `additionalProperties: false`, an `outputSchema` that requires `provenance`, and annotations `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`. Resource templates are `episteme://v1/<collection>/{id}`. A disallowed `Origin` is refused, a token in the URL is refused, and the client's token is never passed through.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `api/v1/V1Mcp.scala` (`McpTools.all`, `descriptor`, `ResourceCollections`, `McpServer.dispatch`, `ProtocolVersion = "2025-06-18"`); `server/routes/v1/V1McpRoutes.scala` (Bearer only); `docs/adr/ADR-0282-api-mcp-surface.md`.
**Retrieved:** 2026-12-01T17:29Z
**Implication for the spec:** same path, same facade rule, and tool names that do not collide (§11). The protocol revision moves on (F14).

### F14 — The current MCP revision is 2026-07-28: stateless, with authorization optional

**Claim:** The current MCP protocol version is 2026-07-28. Its Streamable HTTP transport has one POST endpoint. Protocol sessions and the GET stream are removed, and so is `Last-Event-ID` resumption. Every request carries `MCP-Protocol-Version`, `Mcp-Method` and, for `tools/call`, `Mcp-Name` headers that must match the body. Servers MUST validate `Origin` and answer 403 to an invalid one, and closing the response stream cancels the request. A server that supports only this revision answers GET and DELETE with 405. Authorization is OPTIONAL. When it is supported over HTTP, the server SHOULD conform to the OAuth 2.1 resource-server profile (RFC 9728 metadata, RFC 8707 audience binding, Bearer tokens only in the `Authorization` header, never in the query string). `tools/list` MAY vary with the authorization on the request and SHOULD come back in a deterministic order. Input validation errors are tool execution errors (`isError: true`), not protocol errors.
**Status:** VERIFIED (each page read through a summarizing fetch; the normative sentences quoted above appeared verbatim in the fetched text)
**Evidence:** https://modelcontextprotocol.io/specification/versioning ("The **current** protocol version is 2026-07-28"); https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http; https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization ("Authorization is **OPTIONAL** for MCP implementations"); https://modelcontextprotocol.io/specification/2026-07-28/server/tools.
**Retrieved:** 2026-12-01T17:33Z–17:35Z
**Implication for the spec:** a stateless MCP server fits one VM well (no session store). Authentication at launch uses an API key as the Bearer token; OAuth is an operator question (Q-3) because some MCP clients only speak OAuth. The annotation hint names used here are the ones Episteme-r2 uses; that they are unchanged in 2026-07-28 is UNVERIFIED (the tools page does not list them), so C5 checks them against the schema.

### F15 — The IETF RateLimit header draft is not stable enough to adopt

**Claim:** draft-ietf-httpapi-ratelimit-headers-12 (20 November 2026, an Internet-Draft that expires 24 May 2027) defines `RateLimit-Policy` (`q`, `qu`, `w`, `pk`) and `RateLimit` (`a` for available quota, `w`, `pk`, `c`) as RFC 9651 Structured Fields, for example `RateLimit: default;a=50;w=30`. Its FAQ still speaks of "the limit, remaining and reset parameters", which this revision no longer defines.
**Status:** VERIFIED
**Evidence:** plain text downloaded from https://www.ietf.org/archive/id/draft-ietf-httpapi-ratelimit-headers-12.txt (2,184 lines; line 317 `RateLimit-Policy: burst;q=100;w=60,"daily";q=1000;w=86400`, line 418 `RateLimit: default;a=50;w=30`, line 455 defines `"a"`, lines 1924 and 1970 refer to the "remaining" and "reset" parameters); https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/ (not an RFC).
**Retrieved:** 2026-12-01T17:35:52Z
**Implication for the spec:** episteme-search emits its own namespaced `Episteme-Quota` field in the same Structured Field style (D8). It adds the IETF fields only when the draft becomes an RFC.

### F16 — Episteme's meta endpoints require a key, and its data responses vary by credential

**Claim:** `/v1/openapi.json` and `/v1/versions` require a key that authenticates but carry no scope and are not metered. Unpinned reads are `public, max-age, stale-while-revalidate` with `Vary: Authorization`.
**Status:** VERIFIED
**Evidence:** Episteme-r2 `ADR-0459` item 9 ("require an authenticating key (§8.15: no unauthenticated `/v1` endpoint) but no scope and are unmetered"); `domain/readmodel/CacheDirective.scala` lines 9–42; `V1Engine.scala` line 569.
**Retrieved:** 2026-12-01T17:38Z
**Implication for the spec:** episteme-search deliberately departs from both rules. Its meta documents are public, because it is a public developer product whose documentation renders the OpenAPI (D12). Its data responses are `no-store`, because removals are enforced at read time (D13).

### F17 — Episteme names a Source by `source_key = domain:<host>`

**Claim:** Episteme's Source wire body uses `domain`, `home_jurisdiction`, `language[]`, `source_type`, `rights_class` and `usage_permissions`, and the pilot list keys each outlet as `source_key` = `domain:<registrable domain>` (for example `domain:nbcnews.com`).
**Status:** VERIFIED
**Evidence:** Episteme-r2 `source/SourceRecord.scala` lines 219–245 (`SourceBody` encoder); `docs/build/reports/R2-source-pilot.csv` (header and rows P001, P002; 249 data rows); `source/SourceSchema.scala` line 336 (one active Source per `source_key`).
**Retrieved:** 2026-12-01T17:39Z
**Implication for the spec:** the `Source` card exposes `source_key` and borrows Episteme's field names, so an Episteme-adapter source can be joined without re-minting (EP-07; A2 assigns the `src_` ids).

### F18 — General principles carried over from the prior private design input

**Claim:** The prior private design input states these cross-surface principles, restated here in Episteme's terms without its wire text:
1. One request id names one admitted or rejected request across logs, metering and support.
2. Every date field names its clock.
3. Fail loud: every degradation, relaxation, alias or omission that changes what the caller receives is disclosed in a notice that never changes the status code.
4. There is one typed error registry.
5. Idempotency keys on creates replay the first result, conflict on a different body and report "in progress", and are kept 24 hours.
6. A request shed or rejected before any work is not billed.
7. A removal is enforced at read time and never served from a cache.
8. Keyset pagination never repeats or skips an item that survived.
9. Results are ordered deterministically for identical requests, with ties broken on a stable document key.
10. Every SSE stream is bounded by the server, with keep-alives and a deadline, and the request id is sent before the first event.
11. A client that disconnects from a synchronous stream cancels the remaining work.
12. Admission headers report the caller's limits.

**Status:** VERIFIED (read in its Part I, §I.3.2–§I.3.10)
**Evidence:** prior private design input, Part I cross-surface conventions.
**Retrieved:** 2026-12-01T17:30Z
**Implication for the spec:** each principle becomes a requirement below. Episteme-r2 already holds 1, 4, 5, 7 and 8 (F3, F4, F7, F8, F10). Principles 2, 3, 6, 9, 10, 11 and 12 are additions (REQ-B1-09, -10, -21, -22, -27, -34, -35).

---

## 3. Design decisions

### D1 — Resource nouns and paths sit beside Episteme's catalog without colliding

**Decision:** The collections are `/v1/search`, `/v1/documents`, `/v1/sources` (list only), `/v1/ask`, `/v1/monitors` and `/v1/usage`, plus Episteme's meta paths `/v1/versions`, `/v1/openapi.json` and `/v1/mcp`. Path ids use Episteme's style (`{document_id}`, `{monitor_id}`), and multi-word segments are kebab-case (`rotate-secret`).
**Alternatives rejected:** Copying another vendor's verbs, such as a `contents` or `findSimilar` endpoint or an `answer` path, breaks K1/K10 and the Episteme style. Folding search under Episteme's `/v1/feed?q=` would be wrong because the feed is a story list, not ranked document retrieval. Reusing `/v1/watchlists` for monitors would put watchlists of a different shape on the same path (D11).
**Why:** K1 asks for contracts that follow Episteme's `/v1` conventions so the two can merge. F1 gives the style. Section 12 shows that every path, scope, tool name and id prefix is either disjoint from Episteme's or shared with the same meaning.
**Revisit when:** the merge with Episteme is planned, and the two catalogs are diffed again then.

### D2 — Search is a `GET` with query parameters

**Decision:** `GET /v1/search?q=…&…`.
**Alternatives rejected:** A `POST` with a JSON body would keep query text out of URLs, but Episteme reserves POST for creation and generation (with `Idempotency-Key` semantics, F1 and F8), and a plain read should be safe to retry and bookmark.
**Why:** A search is a safe, idempotent read, and it is cheap: it calls no LLM. Episteme's text filter is also a GET (`/v1/feed?q=`). The cost is that query text appears in URLs, so access logs that hold URLs are kept no longer than 30 days and query text never enters long-term analytics (brief Q-28; REQ-B1-45).
**Revisit when:** B2 rules that query text in access logs is not acceptable even for 30 days.

### D3 — Ids: Episteme's typed UUIDv7 keys, never reused

**Decision:** Documents are `doc_<uuidv7>` and sources `src_<uuidv7>`. Operational objects get new prefixes that do not collide with Episteme's: monitor `mon_`, monitor match `mtc_`, webhook delivery `dlv_`, Ask turn `turn_`, account `acc_`, API key `key_`, syndication group `syn_`. An issued id is never reassigned. A document that arrives through the Episteme adapter keeps Episteme's `doc_` id. If a later dedup merges two documents, the merged-away id resolves to the survivor and the response carries the notice `document-merged`.
**Alternatives rejected:** A URL or content hash as the id would change whenever the URL is re-canonicalized and cannot survive a merge (ADR-0030). A fresh id for Episteme documents would break ADR-0279's no-re-minting rule.
**Why:** F2, and K3's requirement that the corpus can be swapped without changing the API.
**Revisit when:** C1 or C3 find that documents need versions. A version would be added as `ref_version`, never as a new id.

### D4 — Envelope: Episteme's shape plus `notices`, `freshness` and `provenance`

**Decision:** A single object is returned as `{data, read_model_watermark, freshness?, notices}`, and a list as `{edges, page_info, read_model_watermark, freshness?, notices, …}`.
- `read_model_watermark` keeps Episteme's name and meaning: the integer ingest sequence the read saw.
- `freshness` appears on responses that carry documents.
- `notices[]` is always present, even when empty.
- Documents, sources, summaries and Ask turns each carry Episteme's seven-member `provenance`.
- `as_of` is left out until pinned reads exist.
**Alternatives rejected:** A bespoke envelope such as `{results, …}` would diverge from Episteme. Putting notices in headers would hide them from MCP models, which need to see them.
**Why:** F3 and F9, plus the fail-loud and clock principles of F18.
**Revisit when:** pinned (`as_of`) reads are introduced.

### D5 — Reads never spend LLM money

**Decision:** Search, document and similar responses include an AI summary only when one is already cached. A new summary is generated only by `POST /v1/documents/{document_id}/summary`, and Ask only by `POST /v1/ask`.
**Alternatives rejected:** Generating summaries during a GET would let a crawler or an agent loop drain the K6 budget. A `summary=true` flag on search would spend money on every result.
**Why:** brief K6 and D19 call for tight LLM quotas under a hard cap, and the spend has to be predictable.
**Revisit when:** D2 shows the LLM budget has headroom for pre-generating summaries of popular documents (that would be an ingest-side job, not a read-side one).

### D6 — Ask streams whole sentences over SSE, chosen with `Accept: text/event-stream`

**Decision:** Without that header, Ask returns one JSON document. With it, Ask returns SSE events `turn`, `documents`, `sentence`…, an optional `refusal`, and then `done` or `error`. A sentence is emitted only after it passes the gates (citations resolve to the context pack, and the verbatim-run guard). The server sends a keep-alive comment at least every 15 s and closes the stream at its deadline. Streams are not resumable. When the client disconnects, the server cancels the LLM call.
**Alternatives rejected:** Raw token streaming would let ungated text reach the client (ADR-0249). A `stream: true` body flag would be a second switch that duplicates content negotiation.
**Why:** F11 and F18, and K4: a streamed token could show verbatim text before the guard has run.
**Revisit when:** C4 measures that sentence gating adds more than about 1 s to the time to first sentence.

### D7 — Quotas: per-feature daily quotas per account, plus a global LLM budget

**Decision:** Enforcement uses quota classes per account (§9): a per-minute request rate, daily `search`, `read`, `summary` and `ask` quotas, concurrency for Ask, and counts for monitors and keys. Windows are UTC calendar days, and counters are durable in Postgres. A global monthly LLM budget, with daily pacing, shuts off summary generation and Ask (503 `llm-budget-exhausted`) without touching search. Each served call also writes an Episteme-compatible ledger row (`endpoint_class` and units, F7). Unserved calls (4xx or 5xx) do not count, and an Ask counts only once the LLM is actually called.
**Alternatives rejected:** Episteme's single weighted monthly allowance would let one user spend the whole allowance on Ask, which breaks K6's tight per-user LLM quotas. Per-key quotas would let a user multiply them by minting more keys.
**Why:** brief K6, D7 and D19; F7.
**Revisit when:** a paid tier appears. A weighted unit allowance could then sit beside the daily caps.

### D8 — Quota headers: `Episteme-Quota` as an RFC 9651 List

**Decision:** Every metered response carries `Episteme-Quota`, one list member per quota the request touched, for example `Episteme-Quota: rate_minute;limit=60;remaining=57;reset=42, search_daily;limit=500;remaining=473;reset=36120`, where `reset` is the number of seconds until the window resets. A 429 also carries `Retry-After` and the problem members `retry_after`, `quota` and `quota_reset`.
**Alternatives rejected:** The IETF `RateLimit`/`RateLimit-Policy` fields are unstable: the parameter names change between revisions, and -12 contradicts itself (F15). Unprefixed `X-RateLimit-*` headers have no specification, and Episteme does not namespace headers with `X-`.
**Why:** F7 (Episteme sends nothing on success) and F18 principle 12 (callers need to see their limits).
**Revisit when:** the draft is published as an RFC. The standard fields are then added alongside, which is an additive change.

### D9 — Authentication: scoped Bearer keys, managed only in the console

**Decision:** The key goes in `Authorization: Bearer esk_<43 base64url characters>` and carries 256 bits of entropy. Keys are stored as SHA-256 hashes, the secret is shown once, and the display prefix is the first 12 characters. Keys belong to the account; there are at most 3 active keys per account (assumed). The closed scope vocabulary is `read:documents`, `summarize:documents`, `ask:query` (Episteme's own name for Ask), `read:monitors`, `write:monitors` and `read:usage`. A key is minted with all six unless the user narrows it. Creating, listing, rotating (7-day dual-active window, as ADR-0277) and revoking keys happens in the web console behind GitHub sign-in (C6), never through `/v1`. A key in a URL is a 400. CORS is not enabled on `/v1`.
**Alternatives rejected:** Managing keys through `/v1` would let a leaked key mint more keys. Episteme's `ek_` prefix would make keys from the two identity stores indistinguishable to secret scanners.
**Why:** F6, and brief K2.
**Revisit when:** the merge with Episteme, which requires mapping accounts to Episteme orgs (Q-8).

### D10 — MCP: the 2026-07-28 revision, stateless, at `/v1/mcp`, authenticated by API key at launch

**Decision:** `POST /v1/mcp` implements Streamable HTTP revision 2026-07-28: stateless, no sessions, GET and DELETE answered 405, `Origin` validated, and the per-request metadata headers checked against the body. Each `tools/call` goes through the same engine as one `/v1` call. The Bearer credential is the same API key, so scopes, quotas and metering are identical across REST and MCP. OAuth 2.1 resource-server mode is deferred (Q-3). Support for 2025-11-25, the last revision with an initialize handshake, is a SHOULD, kept only if the chosen SDK provides it without custom transport code.
**Alternatives rejected:** OAuth 2.1 at launch would need an authorization server backed by GitHub (client registration, PKCE, audience-bound tokens), which is a sizeable build. MCP over stdio only would leave no hosted MCP server.
**Why:** F13 and F14, the K1 requirement for an MCP server, and the simplicity goal (OL-4).
**Revisit when:** the operator answers Q-3, or a target client turns out to need OAuth.

### D11 — Monitors are their own collection, aligned with watchlists and alerts

**Decision:** `/v1/monitors`. A monitor is a saved query (`q`, retrieval mode and filters) plus a delivery `channel` of `webhook` or `poll` and a `webhook_url`. A match list can be tailed, and signed webhooks carry the matches. The field names `name`, `channel`, `webhook_url`, `created_at` and `updated_at`, and the `t=…,v1=…` HMAC-SHA256 signature, match Episteme. A monitor maps onto Episteme as `Watchlist{scope_refs:[{kind:"saved_search", ref:q}]}` plus one `AlertSubscription{channel:"webhook"}`.
**Alternatives rejected:** Reusing `/v1/watchlists` is wrong because Episteme's watchlists watch story change feeds with materiality, while monitors watch new documents, so the same path would carry two meanings. Email delivery is excluded by brief Q-23.
**Why:** F12, the brief's D6 ("Monitors") and Q-23.
**Revisit when:** the merge. Episteme may then expose a monitor as a `saved_search` scope ref.

### D12 — The OpenAPI document and the version list are public

**Decision:** `GET /v1/openapi.json` and `GET /v1/versions` need no key and are cached publicly for 5 minutes. Every other `/v1` path requires a key.
**Alternatives rejected:** Episteme's rule (F16) requires a key for both. A public free tier, though, needs its documentation and agent discovery to work before sign-up, and neither document carries facts or anything specific to the caller.
**Why:** brief D1 (public free tier), and the documentation page in C6.
**Revisit when:** the merge, when Episteme decides whether both services publish their meta documents publicly.

### D13 — Data responses are `no-store` and removal is enforced on every read

**Decision:** Every `/v1` data response carries `Cache-Control: no-store` and `Vary: Authorization`. Removals and AI-use opt-outs are applied when the response is built, including to later pages of a frozen search set and to monitor matches.
**Alternatives rejected:** Episteme's `public, max-age` with stale-while-revalidate (F16) would let a cache keep serving a removed document after its takedown.
**Why:** F10 and F18 principle 7; and caching gains little at free-tier traffic.
**Revisit when:** D2 shows read load that a cache would relieve. A cache would then use short TTLs and purge on removal.

### D14 — Search pages through a frozen result set of at most 100 documents

**Decision:** A search computes and ranks up to 100 candidates once, and stores the ranked ids for at least 10 minutes (assumed). The cursor encodes the frozen set's id, the rank of the last item and a hash of the request parameters. A later page re-applies removals but never re-ranks. Page size is `first` (default 10, maximum 25). Similar-document results work the same way.
**Alternatives rejected:** Offset pagination over a live query is ruled out (Episteme forbids offsets, F3, and pages would drift as documents arrive). Having no pagination at all would leave agents unable to ask for "more" without paying for another ranking.
**Why:** F3 and F18 principle 8. The rank within an immutable set is a stable sort key, not an offset into a live query.
**Revisit when:** C2's latency budget shows that reranking 100 candidates is too slow, in which case the depth falls to 50.

### D15 — Every field has a declared verbatim class, and the contract has no slot for body text

**Decision:** Each response field has exactly one class (§7): `never`, `link`, `metadata`, `publisher_blurb`, `generated` or `user`. No field exists for body text, snippets, highlights or quotations. Generated text must pass a verbatim-run guard: no run of at least N consecutive normalized tokens may be shared with the body of any source document. N is a B2 value; 12 is assumed until then. Metadata fields are copied from stored metadata and never come from the body. The OpenAPI document annotates each field with `x-episteme-verbatim`, and a conformance test checks every surface: REST, SSE, MCP and webhooks.
**Alternatives rejected:** A short snippet behind a flag invites the slow creep K4 forbids. Relying on prompt instructions alone leaves nothing that can be checked.
**Why:** brief K4, D9 and D13; F10.
**Revisit when:** counsel and the operator set a display ceiling above zero (B2).

### D16 — Monitor writes stay in REST; MCP gets reads, summaries and Ask

**Decision:** The MCP tools are search, get document, similar, summarize, ask, list sources and get usage. Polling monitor matches is optional. Agents cannot create, change or delete monitors through MCP.
**Alternatives rejected:** Monitor-writing tools would let an agent create persistent state with outbound webhooks (and so SSRF exposure) inside a tool loop, with no human in the loop.
**Why:** the MCP tools page says a human SHOULD be able to deny tool invocations (F14), and C5's scope is search, get document, similar and answer.
**Revisit when:** users ask to manage monitors from an agent. A `poll`-only `create_monitor` tool is the safe first step.

---

## 4. Cross-cutting conventions (normative)

### 4.1 Base URL, transport and limits

- Base URL `https://search.episteme.live/v1`, HTTPS only (TLS at the front end, brief K7 and Q-24). Plain HTTP on the
  API host is refused; the edge redirects only for the documentation pages.
- Request bodies are `application/json` UTF-8 (otherwise `415 unsupported-media-type`). The body is at most 16 KiB
  (`413 payload-too-large`) and the URL at most 4 KiB.
- Strict input: an unknown query parameter or body field, a wrong type, or a value out of range is
  `400 invalid-request` with `invalid_params[{name, reason}]`. Strict parsing catches misspelt parameters
  (fail loud, F18).
- A method a path does not support is `405 method-not-allowed` with `Allow`. An unknown `/v1/...` path is
  `404 not-found` as a problem document.

### 4.2 Request headers

| Header | Where | Rule |
|---|---|---|
| `Authorization: Bearer esk_…` | every endpoint except EP-16 and EP-17 | missing → 401 `unauthenticated` with `WWW-Authenticate: Bearer realm="episteme-search"`; unknown, revoked or expired → 401 `invalid-credential` |
| `Episteme-Api-Version: YYYY-MM-DD` | optional, any | absent → the latest version; malformed or unknown → 400 `unsupported-api-version` with `supported_versions[]`; retired → 410 `api-version-retired` |
| `Idempotency-Key` | optional on every POST | 1–255 visible ASCII characters; semantics in §4.9 |
| `Accept` | EP-06 | `application/json` (default) or `text/event-stream`; neither acceptable → 406 `not-acceptable` |
| `Content-Type: application/json` | POST and PATCH with a body | otherwise 415 |

### 4.3 Response headers

| Header | When | Content |
|---|---|---|
| `Episteme-Request-Id` | always, before any SSE event | 32 lowercase hex characters minted by the server, never taken from the client; the same value as the problem's `request_id` and the ledger's call id |
| `Episteme-Api-Version` | always | the dated version served |
| `Deprecation`, `Sunset`, `Link: <…>; rel="deprecation"` | the served version is deprecated | as Episteme (F5) |
| `Episteme-Quota` | every metered response, 429s included | RFC 9651 List; member = quota name; parameters `limit`, `remaining`, `reset` (integer seconds) (D8) |
| `Retry-After` | 429 and 503 | integer seconds |
| `Idempotent-Replayed: true` | a replayed POST | — |
| `Cache-Control` | always | `no-store` on data and problem responses; `public, max-age=300` on EP-16 and EP-17 |
| `Vary: Authorization` | data responses | — |
| `X-Accel-Buffering: no` | SSE responses | so the edge does not buffer the stream |

### 4.4 Versioning

Versions are dated (`YYYY-MM-DD`) and additive-only. The current version and N-1 are served, and a deprecation
window lasts at least 180 days, with `Deprecation` and `Sunset` headers and a 410 after sunset (Episteme F5,
unchanged). The first version is dated on the public launch day; examples here use `2027-01-15`, which is
illustrative. Each dated version commits a wire-shape snapshot of every response, and CI fails a breaking diff
(removed, renamed, retyped or nullability-changed field) unless a new dated version has been minted. Additive
changes ship without a new version: new optional request parameters, new response fields, new endpoints, and new
values of an open set. The open sets are notice codes, problem slugs, `published_at_basis`, refusal reasons and
`ref_type`. All other enums are closed.

### 4.5 Ids and timestamps

- Ids are as D3. Formats: `doc_`, `src_`, `mon_`, `mtc_`, `dlv_`, `turn_`, `acc_`, `key_` and `syn_` followed by a
  lowercase RFC 9562 UUIDv7. Clients treat ids as opaque strings.
- Timestamps are RFC 3339 in UTC with a `Z` suffix and second precision, in fields named `*_at`. Each timestamp
  field declares its clock in OpenAPI (`x-episteme-clock`, REQ-B1-10):

| Field | Clock |
|---|---|
| `published_at` | the publisher's stated publication time; `published_at_basis` says where it came from (`metadata` → `url` → `crawl`) |
| `modified_at` | the publisher's stated modification time |
| `crawled_at` | Common Crawl's fetch time (the WARC record date); for an Episteme-adapter document, Episteme's fetch time |
| `indexed_at` | the time this service committed the document to the index |
| `window_expires_at` | when the document leaves the 90-day window (C1 fixes the rule; working assumption `published_at` + 90 days) |
| `generated_at` | when the LLM output was generated |
| `matched_at`, `created_at`, `updated_at`, `last_*_at`, `resets_at` | this service's transaction clock |

### 4.6 Envelopes, freshness and notices

```jsonc
// single object
{ "data": { /* object */ }, "read_model_watermark": 81234, "freshness": { /* when documents are present */ }, "notices": [] }
// list (Relay connection, snake_case)
{ "edges": [ { "node": { /* object */ }, "cursor": "djFrOm…" } ],
  "page_info": { "has_next_page": true, "has_previous_page": false, "start_cursor": "…", "end_cursor": "…" },
  "read_model_watermark": 81234, "freshness": { /* … */ }, "notices": [] }
```

- `read_model_watermark` (integer): the highest ingest sequence visible to this read. It never decreases, and
  monitors evaluate against it.
- `freshness`: `{ "ingested_through": <RFC 3339: the newest crawled_at for which ingest is complete>,
  "window_start": <RFC 3339: the oldest published_at still searchable> }`.
- `notices[]` holds `{code, message, path?, details?}`, with at most one entry per code and a count in `details`
  where useful. Notices never change the status code. MCP results always pass them through to the model. The code
  set is open:

| Code | When |
|---|---|
| `retrieval-degraded` | The semantic leg was unavailable (Voyage down or over its budget), so lexical results were served; `details.served` names the mode actually used |
| `rerank-skipped` | The reranker was unavailable or over its budget, so results are in fused order |
| `unknown-source` | A `sources` or `exclude_sources` value matched no source; `details.values[]` lists them |
| `window-clamped` | A date bound fell before `window_start` and was clamped to it |
| `ids-not-found` | A lookup by ids found some ids missing; `details.ids[]` lists them |
| `document-merged` | The requested document id resolved to a surviving document (D3) |
| `ai-input-excluded` | Ask left relevant documents out of LLM input because of AI-use opt-outs; `details.count` |

### 4.7 Pagination

Lists take `first` (default 25, maximum 100) and `after`. Search and similar take `first` (default 10, maximum 25)
over a frozen set of at most 100 items (D14). Cursors are opaque base64url strings bound to the request parameters.
A cursor that is malformed, sent with different parameters, or points at an expired frozen set is
`400 invalid-cursor`. Only forward paging (`after`) is offered. `has_previous_page` is true when `after` was given.
In lists over mutable collections, traversal never repeats an item and never skips one that existed throughout.

### 4.8 Errors

Every error is RFC 9457 `application/problem+json` with `type`, `title`, `status`, `detail`, `instance`,
`request_id` and `api_version`, plus the extensions of the §10 registry. The `type` base is
`https://episteme.live/problems/` (Episteme's registry, extended additively). `detail` never echoes a secret.

### 4.9 Idempotency

Every POST takes an optional `Idempotency-Key`, with Episteme's semantics (F8):
- The key is scoped to (account, endpoint, path parameters, key) and fingerprinted on the request body (canonical
  JSON) and the relevant headers (`Accept`, `Episteme-Api-Version`).
- A replay returns the stored status and body with `Idempotent-Replayed: true`, and is neither re-run nor counted
  against a quota.
- Only 2xx, 400, 404 and 422 outcomes are stored.
- A different request under the same key is 422 `idempotency-key-reuse`, and a concurrent duplicate is 409
  `idempotency-in-flight` with `Retry-After: 1`.
- An in-flight claim lapses after 2 minutes, and results are kept 24 hours.
- A replayed streamed Ask re-emits the stored events in order, then closes.

---

## 5. The endpoint catalog at a glance

| Id | Method and path | Purpose | Scope | Quota class (§9) | Episteme `endpoint_class` (ledger) | Stage |
|---|---|---|---|---|---|---|
| EP-01 | `GET /v1/search` | Rank documents for a query | `read:documents` | page 1 `search_daily`; later pages `read_daily` | `live_read`; later pages `list_page` | M1 |
| EP-02 | `GET /v1/documents/{document_id}` | One document's metadata | `read:documents` | `read_daily` | `live_read` | M2 |
| EP-03 | `GET /v1/documents?url=…` or `?ids=…` | Look up by canonical URL or up to 25 ids | `read:documents` | `read_daily` | `list_page` | M2 |
| EP-04 | `GET /v1/documents/{document_id}/similar` | Documents similar to one document | `read:documents` | page 1 `search_daily`; later pages `read_daily` | `live_read`; later pages `list_page` | M2 |
| EP-05 | `POST /v1/documents/{document_id}/summary` | Get or generate the AI summary | `summarize:documents` | generated `summary_daily`; cache hit `read_daily` | `synthesis`; cache hit `live_read` | M3 |
| EP-06 | `POST /v1/ask` | Answer a question with citations (JSON or SSE) | `ask:query` | `ask_daily`, `ask_concurrent` | `synthesis` | M3 |
| EP-07 | `GET /v1/sources` | The source (outlet) catalog | `read:documents` | `read_daily` | `list_page` | M1 |
| EP-08 | `POST /v1/monitors` | Create a monitor | `write:monitors` | `read_daily`, `monitors_active` | `live_read` | M4 |
| EP-09 | `GET /v1/monitors` | List monitors | `read:monitors` | `read_daily` | `list_page` | M4 |
| EP-10 | `GET /v1/monitors/{monitor_id}` | One monitor | `read:monitors` | `read_daily` | `live_read` | M4 |
| EP-11 | `PATCH /v1/monitors/{monitor_id}` | Update or pause a monitor | `write:monitors` | `read_daily` | `live_read` | M4 |
| EP-12 | `DELETE /v1/monitors/{monitor_id}` | Delete a monitor | `write:monitors` | `read_daily` | `live_read` | M4 |
| EP-13 | `GET /v1/monitors/{monitor_id}/matches` | Poll matches (tailable) | `read:monitors` | `read_daily` | `list_page` | M4 |
| EP-14 | `POST /v1/monitors/{monitor_id}/rotate-secret` | New webhook signing secret | `write:monitors` | `read_daily` | `live_read` | M4 |
| EP-15 | `GET /v1/usage` | The caller's key, quotas and LLM feature state | `read:usage` | `rate_minute` only | unmetered | M3 |
| EP-16 | `GET /v1/versions` | Dated versions | none (public) | none (edge per-IP limit) | unmetered | M1 |
| EP-17 | `GET /v1/openapi.json` | OpenAPI 3.1 | none (public) | none (edge per-IP limit) | unmetered | M1 |
| EP-18 | `POST /v1/mcp` | MCP server | per tool | per tool | per tool | M4 |
| WH-1 | outbound `POST <webhook_url>` | Monitor match delivery | — | — | — | M4 |

The errors every authenticated endpoint can return, in addition to its own: 400 `invalid-request`, 400
`unsupported-api-version`, 401 `unauthenticated`, 401 `invalid-credential`, 403 `insufficient-scope`, 403
`account-suspended`, 405, 410 `api-version-retired`, 413, 415, 429 `rate-limited`, 500 `internal`, 500
`contract-violation`, 503 `service-unavailable`.

---

## 6. Shared object schemas

Notation: `type | null` means the field is always present and may be null; `?` means it may be absent. Every field
listed here is always present unless marked `?`.

```jsonc
SourceRef {
  source_id: string,            // "src_<uuidv7>"
  name: string,                 // outlet name (A2 registry)
  domain: string                // registrable domain, lowercase, e.g. "gazette.example"
}

Provenance {                    // Episteme's /v1 projection, unchanged (F9)
  source_id: string | null,     // the outlet for a document; null for an Ask turn
  source_version: integer | null,   // null (sources are unversioned here)
  retrieved_at: string | null,  // crawled_at for a document; generated_at for generated text
  derivation: "observed" | "extracted" | "resolved" | "inferred" | "generated",
  method_kind: "llm" | "deterministic" | "classical_ml" | "human" | "statistical",
  derived_from: [ { logical_id: string } ],   // documents a generated text was made from
  citation_verdict: string | null             // generated text only; null = not flagged
}

Summary {
  text: string,                 // ≤ 90 words (assumed; C4), English, class: generated
  generated_at: string,
  provenance: Provenance        // derivation "generated", method_kind "llm", derived_from [this document]
}

DocumentCard {
  document_id: string,
  url: string,                  // canonical article URL, class: link
  title: string,                // headline, class: metadata
  source: SourceRef,
  published_at: string,
  published_at_basis: "metadata" | "url" | "crawl",   // open set
  crawled_at: string,
  authors: string[],            // bylines as published; may be empty; class: metadata
  section: string | null,       // normalized lowercase slug, e.g. "politics"; class: metadata
  language: string,             // BCP 47; "en" in this corpus
  publisher_blurb: string | null,   // class: publisher_blurb; null while the Q-22 flag is off
  summary: Summary | null,      // only if already cached (D5)
  summary_status: "available" | "not_generated" | "ai_input_denied" | "text_unavailable",
  syndication: { group_id: string, copy_count: integer } | null,   // copy_count counts this document
  rights: { ai_input: "allow" | "deny" },   // the effective value after B2's resolution rule
  provenance: Provenance        // derivation "extracted", method_kind "deterministic"
}

Document = DocumentCard & {
  modified_at: string | null,
  indexed_at: string,
  window_expires_at: string,
  word_count: integer,          // from extracted text; a number, never text
  syndication: { group_id: string, copy_count: integer,
                 copies: [ { document_id: string, url: string, source: SourceRef } ] } | null   // ≤ 20 copies
}

SearchHit = DocumentCard & { rank: integer, score: number }   // rank 1-based within the frozen set; score is
                                                              // comparable only within one set, higher = better

Source {
  source_id: string, source_key: string,       // source_key = "domain:<registrable domain>" (F17)
  name: string, domain: string,
  home_jurisdiction: "US", language: string[],
  document_count: integer,                     // documents currently in the window
  newest_published_at: string | null,
  rights: { ai_input: "allow" | "deny" },      // the outlet default (A2, B2)
  provenance: Provenance                       // derivation "resolved", method_kind "human" or "deterministic"
}

Monitor {
  monitor_id: string, name: string,            // name: class user, 1–100 characters
  status: "active" | "paused" | "suspended",
  status_reason: string | null,                // e.g. "webhook_failing", "account_suspended"
  query: { q: string, retrieval: "hybrid" | "lexical" | "semantic",
           sources: string[], exclude_sources: string[], sections: string[] },
  channel: "webhook" | "poll",
  webhook_url: string | null,
  webhook_secret_prefix: string | null,        // first 8 characters of the current secret
  created_at: string, updated_at: string,
  last_evaluated_at: string | null, evaluated_through: integer,   // the read_model_watermark evaluated
  last_match_at: string | null,
  delivery: { last_success_at: string | null, consecutive_failures: integer,
              last_failure_reason: string | null } | null        // null for poll monitors
}

MonitorMatch { match_id: string, monitor_id: string, matched_at: string, score: number, document: DocumentCard }

Notice { code: string, message: string, path?: string, details?: object }
```

---

## 7. Field catalog: source and verbatim class (K4)

The verbatim classes:
- `never`: the field can never contain publisher text.
- `link`: a URL that is shown as a link, not as content.
- `metadata`: a short publisher-supplied label shown verbatim, which K4 allows as metadata.
- `publisher_blurb`: the publisher's own description, gated by Q-22.
- `generated`: LLM output that must pass the verbatim-run guard.
- `user`: text the caller supplied, echoed back.

**No field in any response carries article body text.** That holds for REST, SSE, MCP and webhooks alike.

| Field | Class | Source today (CC-NEWS adapter) | Source later (Episteme adapter) | Needs confirming |
|---|---|---|---|---|
| `document_id` | never | minted at ingest (C3) | Episteme's Document `logical_id` (no re-minting) | — |
| `url` | link | `<link rel=canonical>` or `og:url` on the same registrable domain, else the canonicalized WARC target URI | Episteme's canonical URL | A3 (canonicalizer), C3 |
| `title` | metadata | `og:title`, then JSON-LD `headline`, then `<title>` with the site suffix stripped | Episteme's Document headline | A1 (availability) |
| `source.*`, `Source.*` | never (`name`: metadata) | the A2 seed registry, matched on registrable domain | Episteme's Source | A2 |
| `published_at`, `published_at_basis` | never | JSON-LD `datePublished` or `article:published_time` (`metadata`), then a date in the URL path (`url`), then the WARC date (`crawl`) | Episteme's published time | A1 (share per basis) |
| `modified_at` | never | JSON-LD `dateModified` or `article:modified_time` | Episteme | A1 |
| `crawled_at` | never | the WARC-Date of the response record | Episteme's fetch time | — |
| `indexed_at`, `window_expires_at`, `read_model_watermark`, `freshness.*` | never | the ingest pipeline and the retention rule (C1) | same | C1 |
| `authors[]` | metadata | JSON-LD `author.name`, then `meta[name=author]`; names only, never a byline sentence | Episteme | A1 |
| `section` | metadata | `article:section` or JSON-LD `articleSection`, normalized; else null | Episteme | A1. If the field is rarely present, the `sections` filter is dropped before launch (Q-7) |
| `language` | never | the HTML `lang` attribute or a detector; only English is in scope | Episteme | — |
| `publisher_blurb` | publisher_blurb | `og:description`, then `meta[name=description]`, then JSON-LD `description`; ≤ 300 characters, cut at a word boundary | Episteme's dek or teaser | **Q-22** (operator), B2 |
| `summary.text` | generated | Claude Opus 5.5 over the stored extracted text (C4), cached per document | same | B2 (guard threshold), C4 |
| `summary_status` | never | the summary cache and the rights resolver | same | — |
| `word_count` | never | a count over the extracted text | Episteme | — |
| `syndication.*` | never | the dedup and syndication cascade (C3) and grouping (C2) | Episteme's syndication lineage | C2, C3 |
| `rights.ai_input` | never | the opt-out signals (A1, A2) resolved by B2's rule | Episteme's `aiInput` axis | B2 (resolution of `unspecified`) |
| `rank`, `score`, `total_results` | never | retrieval and ranking (C2) | same | C2 |
| `provenance.*` | never | composed by the server | same | — |
| `answer.sentences[].text`, `answer.text` | generated | Claude Opus 5.5 over the context pack (C4) | same | B2, C4 |
| `citations[]`, `citation_health`, `refusal.*` | never | the Ask pipeline (C4) | same | — |
| `q`, `question`, `Monitor.name`, `Monitor.query.*` | user | the caller | same | — |
| `notices[].message`, problem `detail` | never | server templates; they may name parameters and ids, never document text | same | — |

**What "can never contain verbatim article text" means for each endpoint.** In each endpoint below, every field
not listed under "verbatim-capable fields" is class `never`, `link` or `user`.

---

## 8. Endpoints

### EP-01 `GET /v1/search`

**Scope and quota:** `read:documents`. The first page counts against `search_daily`; later pages (with `after`)
count against `read_daily`. Ledger class `live_read` or `list_page`.

**Query parameters**

| Name | Type | Default | Rule |
|---|---|---|---|
| `q` | string | required | 1–500 characters after trimming, no control characters. In `lexical` and `hybrid` mode the lexical leg honours `"quoted phrases"` and `-exclusions` (C2 confirms with Postgres full-text search) |
| `retrieval` | `hybrid` \| `lexical` \| `semantic` | `hybrid` | `lexical` makes no embedding call |
| `published_after` | RFC 3339 date-time or `YYYY-MM-DD` | — | inclusive (`published_at ≥`); a bare date means `T00:00:00Z`; clamped to `window_start` with the `window-clamped` notice |
| `published_before` | same | — | exclusive (`published_at <`); must be later than `published_after` |
| `sources` | comma-separated, ≤ 25 values | — | each value is a `src_` id or a registrable domain; unknown values give the `unknown-source` notice |
| `exclude_sources` | same | — | same |
| `sections` | comma-separated, ≤ 10 values | — | normalized section slugs; matches only documents that have a section |
| `sort` | `relevance` \| `newest` | `relevance` | `newest` orders the frozen relevance set (≤ 100) by `published_at` descending; it is **not** a date-ordered scan of every match |
| `collapse_syndicated` | boolean | `true` | `true` shows one representative per syndication group, carrying `copy_count` |
| `first` | integer 1–25 | 10 | — |
| `after` | cursor | — | valid while the frozen set lives (≥ 10 minutes, assumed); every other parameter must match the original request |

**Response 200**

```jsonc
{
  "edges": [ { "node": SearchHit, "cursor": string } ],
  "page_info": PageInfo,
  "search": {
    "retrieval": "hybrid" | "lexical" | "semantic",   // the mode actually served
    "sort": "relevance" | "newest",
    "total_results": integer,      // size of the frozen set, ≤ 100
    "expires_at": string           // when later-page cursors stop working
  },
  "read_model_watermark": integer, "freshness": Freshness, "notices": [Notice]
}
```

**Behaviour.**
- The rights filters, removals and date, source and section filters apply **before** the top-k cut (C2).
- Ordering is deterministic for the same request at the same `read_model_watermark`, with ties broken on
  `document_id` (SHOULD).
- A degraded leg is always disclosed (`retrieval-degraded`, `rerank-skipped`).
- No LLM is called.
- Zero results is a 200 with empty `edges`.

**Verbatim-capable fields:** `title`, `authors[]`, `source.name`, `section` (metadata); `publisher_blurb` (gated);
`summary.text` (generated, from the cache only).

**Errors:** the common set; 400 `invalid-request` (for example an empty `q`, or `published_before` ≤
`published_after`); 400 `invalid-cursor`; 429 `quota-exceeded` (`quota: "search_daily"`).

**Example**

```http
GET /v1/search?q=farm%20bill%20senate%20vote&published_after=2026-11-24&first=2 HTTP/1.1
Host: search.episteme.live
Authorization: Bearer $EPISTEME_SEARCH_KEY
```

```jsonc
HTTP/1.1 200 OK
Content-Type: application/json
Episteme-Request-Id: 4f1c2b7a9d0e4c6b8a1f3e5d7c9b0a2e
Episteme-Api-Version: 2027-01-15
Episteme-Quota: rate_minute;limit=60;remaining=59;reset=41, search_daily;limit=500;remaining=499;reset=24300
Cache-Control: no-store
Vary: Authorization

{
  "edges": [
    { "cursor": "djFzOnNyY2hfMDFhMjM…",
      "node": {
        "document_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb",
        "url": "https://gazette.example/politics/2026/11/30/senate-farm-bill-vote",
        "title": "Senate advances farm bill after late deal on crop insurance",
        "source": { "source_id": "src_01a0a482-5500-7adc-9c5b-d98a0674b46e", "name": "Example Gazette", "domain": "gazette.example" },
        "published_at": "2026-11-30T20:15:00Z", "published_at_basis": "metadata",
        "crawled_at": "2026-11-30T21:40:12Z",
        "authors": ["Dana Ortiz"], "section": "politics", "language": "en",
        "publisher_blurb": null,
        "summary": null, "summary_status": "not_generated",
        "syndication": { "group_id": "syn_01a22e66-8380-7a10-8c3e-2b9f61d0a4c5", "copy_count": 3 },
        "rights": { "ai_input": "allow" },
        "provenance": { "source_id": "src_01a0a482-5500-7adc-9c5b-d98a0674b46e", "source_version": null,
                        "retrieved_at": "2026-11-30T21:40:12Z", "derivation": "extracted",
                        "method_kind": "deterministic", "derived_from": [], "citation_verdict": null },
        "rank": 1, "score": 0.8731 } },
    { "cursor": "djFzOnNyY2hfMDFhMjM…", "node": { "document_id": "doc_01a230e0-0f00-701f-b940-2ec077e56792", "rank": 2, "score": 0.8102, "…": "…" } }
  ],
  "page_info": { "has_next_page": true, "has_previous_page": false, "start_cursor": "djFz…", "end_cursor": "djFz…" },
  "search": { "retrieval": "hybrid", "sort": "relevance", "total_results": 64, "expires_at": "2026-12-01T17:55:00Z" },
  "read_model_watermark": 81234,
  "freshness": { "ingested_through": "2026-12-01T15:00:00Z", "window_start": "2026-09-02T00:00:00Z" },
  "notices": []
}
```

### EP-02 `GET /v1/documents/{document_id}`

**Scope and quota:** `read:documents`; `read_daily`; ledger `live_read`.

**Request:** a path id only. No query parameters.

**Response 200:** `{ "data": Document, "read_model_watermark", "freshness", "notices" }`. `summary` is filled only
from the cache (D5).

**Verbatim-capable fields:** as EP-01.

**Errors:** the common set; 404 `not-found` for an unknown, removed, de-indexed or expired document. One status
covers all of these so that no response reveals whether a document existed (F10). A merged id returns the survivor
with the `document-merged` notice.

**Example**

```http
GET /v1/documents/doc_01a22e66-8380-792f-958d-a59bc7d71feb HTTP/1.1
Authorization: Bearer $EPISTEME_SEARCH_KEY
```

```jsonc
{
  "data": {
    "document_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb",
    "url": "https://gazette.example/politics/2026/11/30/senate-farm-bill-vote",
    "title": "Senate advances farm bill after late deal on crop insurance",
    "source": { "source_id": "src_01a0a482-5500-7adc-9c5b-d98a0674b46e", "name": "Example Gazette", "domain": "gazette.example" },
    "published_at": "2026-11-30T20:15:00Z", "published_at_basis": "metadata",
    "modified_at": "2026-11-30T23:02:00Z",
    "crawled_at": "2026-11-30T21:40:12Z", "indexed_at": "2026-12-01T01:12:44Z",
    "window_expires_at": "2027-02-28T20:15:00Z",
    "authors": ["Dana Ortiz"], "section": "politics", "language": "en", "word_count": 1184,
    "publisher_blurb": null,
    "summary": {
      "text": "The Senate voted to move the farm bill forward after negotiators settled a dispute over crop-insurance subsidies. The measure now heads to a final vote expected next week; several farm-state senators said they still want changes to conservation funding.",
      "generated_at": "2026-12-01T09:12:03Z",
      "provenance": { "source_id": "src_01a0a482-5500-7adc-9c5b-d98a0674b46e", "source_version": null,
                      "retrieved_at": "2026-12-01T09:12:03Z", "derivation": "generated", "method_kind": "llm",
                      "derived_from": [ { "logical_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb" } ], "citation_verdict": null } },
    "summary_status": "available",
    "syndication": { "group_id": "syn_01a22e66-8380-7a10-8c3e-2b9f61d0a4c5", "copy_count": 3,
                     "copies": [ { "document_id": "doc_01a22cc5-f2e0-7c94-9b65-5da0c10ad844",
                                   "url": "https://plainsledger.example/news/senate-farm-bill",
                                   "source": { "source_id": "src_01a0fc7c-4e00-7568-8fa9-c98e364e0a2f", "name": "Plains Ledger", "domain": "plainsledger.example" } } ] },
    "rights": { "ai_input": "allow" },
    "provenance": { "source_id": "src_01a0a482-5500-7adc-9c5b-d98a0674b46e", "source_version": null, "retrieved_at": "2026-11-30T21:40:12Z",
                    "derivation": "extracted", "method_kind": "deterministic", "derived_from": [], "citation_verdict": null }
  },
  "read_model_watermark": 81234,
  "freshness": { "ingested_through": "2026-12-01T15:00:00Z", "window_start": "2026-09-02T00:00:00Z" },
  "notices": []
}
```

### EP-03 `GET /v1/documents` (lookup)

**Scope and quota:** `read:documents`; `read_daily`; ledger `list_page`.

**Query parameters:** exactly one of the following; anything else is a 400. The endpoint never lists the corpus.
- `url`: an absolute http(s) URL of at most 2,048 characters. It is canonicalized with the same function ingest uses
  (A3, C3) and matched exactly.
- `ids`: at most 25 comma-separated `doc_` ids.

**Response 200:** a connection of `DocumentCard` nodes with `has_next_page: false`. With `url` there are 0 or 1
nodes. With `ids`, nodes come in request order, and missing ids are listed in the `ids-not-found` notice.
`first` and `after` are rejected.

**Verbatim-capable fields:** as EP-01.

**Errors:** the common set; 400 for both or neither parameter, or a malformed URL.

**Example:** `GET /v1/documents?url=https%3A%2F%2Fgazette.example%2Fpolitics%2F2026%2F11%2F30%2Fsenate-farm-bill-vote%3Futm_source%3Dx`
returns one edge whose node is `doc_01a22e66-…`: canonicalization drops `utm_source`.

### EP-04 `GET /v1/documents/{document_id}/similar`

**Scope and quota:** `read:documents`. Page 1 counts against `search_daily`, later pages against `read_daily`.
Ledger `live_read` or `list_page`.

**Query parameters:** `published_after`, `published_before`, `sources`, `exclude_sources`, `sections`,
`collapse_syndicated`, `first` (1–25, default 10) and `after`, all with EP-01's rules.

**Behaviour.** Similarity uses the stored dense vector of the document, so no embedding call is made (C2). The
document itself and its syndication group are excluded. `score` is cosine similarity rounded to 4 decimal places.
Results come from a frozen set as in EP-01.

**Response 200:** the same shape as EP-01, with `SearchHit` nodes and a `similar` object
`{ "document_id", "total_results", "expires_at" }` in place of `search`.

**Verbatim-capable fields:** as EP-01.

**Errors:** the common set; 404 `not-found`; 409 `similar-not-available` (`reason: "no_embedding"`, for a
document that has no dense vector, for example when B2 rules that an AI opt-out also excludes embedding, Q-4);
400 `invalid-cursor`; 429 `quota-exceeded`.

**Example:** `GET /v1/documents/doc_01a22e66-8380-792f-958d-a59bc7d71feb/similar?first=5&exclude_sources=gazette.example`
returns 5 `SearchHit` nodes from other outlets, each with `score` 0–1.

### EP-05 `POST /v1/documents/{document_id}/summary`

**Scope and quota:** `summarize:documents`. When the call generates a summary it counts against `summary_daily`
(ledger `synthesis`). A cache hit counts against `read_daily` (ledger `live_read`) and is served even while LLM
features are suspended. Takes `Idempotency-Key`.

**Request:** empty body or `{}`. There are no options in this version.

**Behaviour.**
- Requests for the same uncached document are single-flight: concurrent callers share one generation, and the
  caller that triggered it is the one charged.
- Generated text must pass the verbatim-run guard (D15). If it fails, the summary is generated once more with a
  stricter instruction; if that also fails, the response is 409 `summary-not-available` with
  `reason: "quality_gate_failed"` and nothing is cached.
- A document whose `ai_input` is `deny` never reaches the LLM.

**Response 200:** `{ "data": { "document_id", "summary": Summary, "cache": "hit" | "generated" }, "read_model_watermark", "notices" }`.

**Verbatim-capable fields:** `summary.text` (generated, guarded).

**Errors:** the common set; 404 `not-found`; 409 `summary-not-available` (`reason`: `ai_input_denied`,
`text_unavailable` or `quality_gate_failed`); 429 `quota-exceeded` (`summary_daily`); 503 `llm-budget-exhausted`
(`retry_after` and `quota_reset` give the next budget reset); 503 `service-unavailable` (the LLM provider is
failing); 409 `idempotency-in-flight` and 422 `idempotency-key-reuse`.

**Example**

```http
POST /v1/documents/doc_01a22e66-8380-792f-958d-a59bc7d71feb/summary HTTP/1.1
Authorization: Bearer $EPISTEME_SEARCH_KEY
Idempotency-Key: 9b6f0e1c-sum-1
Content-Type: application/json

{}
```

```jsonc
HTTP/1.1 200 OK
Episteme-Quota: rate_minute;limit=60;remaining=58;reset=33, summary_daily;limit=20;remaining=19;reset=24250
{ "data": { "document_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb",
            "summary": { "text": "The Senate voted to move the farm bill forward …", "generated_at": "2026-12-01T17:51:09Z", "provenance": { "…": "…" } },
            "cache": "generated" },
  "read_model_watermark": 81234, "notices": [] }
```

### EP-06 `POST /v1/ask`

**Scope and quota:** `ask:query`. Counts against `ask_daily` once the LLM is called; a refusal of type
`ungrounded_no_context`, which happens before generation, counts only against `search_daily`. At most one Ask may
be in flight per account (`ask_concurrent`). Ledger `synthesis`. Takes `Idempotency-Key`.

**Request body**

```jsonc
{
  "question": string,                  // required, 1–1,000 characters (Episteme allows 2,000; lower for cost, C4)
  "published_after": string?, "published_before": string?,   // EP-01's rules
  "sources": string[]?, "exclude_sources": string[]?, "sections": string[]?,   // EP-01's limits
  "max_documents": integer?            // 1–10, default 8: the size of the context pack (C4 may lower the maximum)
}
```

**Behaviour (the contract; C4 owns the mechanism).**
1. The service retrieves documents as in EP-01, keeping only documents with `ai_input: allow`, and reports any it
   left out with the `ai-input-excluded` notice.
2. It builds a context pack from at most `max_documents` documents' stored text. Article text is treated as data,
   never as instructions.
3. It generates an answer with Claude Opus 5.5, every sentence citing documents in the pack.
4. It gates each sentence: every citation must resolve to the pack, and the sentence must pass the verbatim-run
   guard. A sentence that fails is dropped, which gives `low_confidence_partial`. If no sentence survives, the
   result is `citation_gate_failed`.
5. Normative arbitration ("which side is right") is refused with `out_of_scope_normative_arbitration` if C4 enables
   the policy check at launch.

The caller type never changes the outcome: REST and MCP refuse identically (ADR-0459 item 13).

**Response 200 (JSON)**

```jsonc
{
  "data": {
    "turn_id": string,                         // "turn_<uuidv7>"
    "question": string,                        // class: user
    "answer": {
      "text": string,                          // the sentences joined; class: generated
      "sentences": [ { "text": string,         // class: generated
                       "citations": [ { "ref_type": "document", "ref_id": string, "ref_version": 1 } ],
                       "citation_verdict": string | null } ]
    } | null,                                  // null when refused (except low_confidence_partial)
    "refusal": { "reason": "ungrounded_no_context" | "citation_gate_failed" | "out_of_scope_normative_arbitration" | "low_confidence_partial",
                 "branch": "epistemic" | "policy" | "disclosure",
                 "redirect": string | null } | null,
    "citation_health": { "sentences_checked": integer, "sentences_flagged": integer, "unsupported_sentence_rate": number },
    "documents": [ DocumentCard & { "cited": boolean } ],   // the context pack, cited documents first
    "generated_at": string,
    "provenance": Provenance                   // derivation "generated", method_kind "llm", derived_from = cited documents
  },
  "read_model_watermark": integer, "freshness": Freshness, "notices": [Notice]
}
```

Differences from Episteme's turn: `sentence_epistemic_tag`, `follow_up_suggestions` and `pending_sections` are left
out (their shape can be added later without breaking anything); `answer.text`, `documents` and `generated_at` are
added; `ref_type: "document"` is a new value of Episteme's open set; `rate_limited` is never a refusal here, because
quotas are 429s before the turn runs (F11).

**SSE (`Accept: text/event-stream`).** The status is 200 once the stream opens. Errors detected before the stream
opens (401, 403, 429, 503, …) are ordinary problem responses. Event ids are integers that increase by one.

| Event | Data | When |
|---|---|---|
| `turn` | `{ "turn_id", "question" }` | first, immediately |
| `documents` | `{ "documents": [DocumentCard] }` | after retrieval |
| `sentence` | `{ "index", "text", "citations", "citation_verdict" }` | each sentence that passes the gate, in order |
| `refusal` | `{ "reason", "branch", "redirect" }` | if refused or partial |
| `done` | exactly the JSON response body above | last on success |
| `error` | a problem document | last on failure; then the stream closes |
| `: keep-alive` | comment | at least every 15 s |

The server closes the stream at its overall deadline (assumed 90 s; C4 and D1 confirm it fits under the edge proxy's
limits). `Last-Event-ID` is ignored. A client disconnect cancels the LLM call; the turn still counts if the LLM was
already called.

**Verbatim-capable fields:** `answer.text` and `answer.sentences[].text` (generated, guarded); the metadata fields
of `documents[]` as EP-01.

**Errors:** the common set; 400 `invalid-request`; 406 `not-acceptable`; 429 `quota-exceeded` (`ask_daily`) or
`rate-limited` (`ask_concurrent`); 503 `llm-budget-exhausted`; 503 `service-unavailable`; 409 and 422 for
idempotency.

**Example (JSON)**

```http
POST /v1/ask HTTP/1.1
Authorization: Bearer $EPISTEME_SEARCH_KEY
Content-Type: application/json

{ "question": "What changed in the Senate farm bill this week?", "published_after": "2026-11-24", "max_documents": 6 }
```

```jsonc
{ "data": {
    "turn_id": "turn_01a2326a-a6a0-7b1c-8e2f-3d4c5b6a7980",
    "question": "What changed in the Senate farm bill this week?",
    "answer": {
      "text": "Senate negotiators settled a dispute over crop-insurance subsidies, which let the bill advance. A final vote is expected next week, though some farm-state senators want changes to conservation funding.",
      "sentences": [
        { "text": "Senate negotiators settled a dispute over crop-insurance subsidies, which let the bill advance.",
          "citations": [ { "ref_type": "document", "ref_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb", "ref_version": 1 } ], "citation_verdict": null },
        { "text": "A final vote is expected next week, though some farm-state senators want changes to conservation funding.",
          "citations": [ { "ref_type": "document", "ref_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb", "ref_version": 1 },
                         { "ref_type": "document", "ref_id": "doc_01a230e0-0f00-701f-b940-2ec077e56792", "ref_version": 1 } ], "citation_verdict": null } ] },
    "refusal": null,
    "citation_health": { "sentences_checked": 2, "sentences_flagged": 0, "unsupported_sentence_rate": 0.0 },
    "documents": [ { "document_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb", "cited": true, "…": "…" },
                   { "document_id": "doc_01a230e0-0f00-701f-b940-2ec077e56792", "cited": true, "…": "…" },
                   { "document_id": "doc_01a2315e-66c0-7e49-adff-d169f537b1b9", "cited": false, "…": "…" } ],
    "generated_at": "2026-12-01T17:52:30Z",
    "provenance": { "source_id": null, "source_version": null, "retrieved_at": "2026-12-01T17:52:30Z", "derivation": "generated",
                    "method_kind": "llm", "derived_from": [ { "logical_id": "doc_01a22e66-8380-792f-958d-a59bc7d71feb" },
                                                            { "logical_id": "doc_01a230e0-0f00-701f-b940-2ec077e56792" } ], "citation_verdict": null } },
  "read_model_watermark": 81234, "freshness": { "…": "…" }, "notices": [] }
```

**Example (SSE, abridged)**

```text
event: turn
id: 1
data: {"turn_id":"turn_01a2326a-a6a0-7b1c-8e2f-3d4c5b6a7980","question":"What changed in the Senate farm bill this week?"}

event: documents
id: 2
data: {"documents":[{"document_id":"doc_01a22e66-8380-792f-958d-a59bc7d71feb", …}]}

: keep-alive

event: sentence
id: 3
data: {"index":0,"text":"Senate negotiators settled a dispute over crop-insurance subsidies, which let the bill advance.","citations":[…],"citation_verdict":null}

event: done
id: 5
data: {"data":{…the full JSON body…},"read_model_watermark":81234,"freshness":{…},"notices":[]}
```

### EP-07 `GET /v1/sources`

**Scope and quota:** `read:documents`; `read_daily`; ledger `list_page`.

**Query parameters**
- `q`: a case-insensitive substring of the name, at most 100 characters.
- `domain`: an exact registrable domain.
- `first` (1–100, default 25) and `after`.

Results are ordered by `name` ascending, then `source_id`.

**Response 200:** a connection of `Source` nodes. There is no single-source endpoint: `/v1/sources/{source_id}` is
left to Episteme's Source profile (§12).

**Verbatim-capable fields:** `name` (metadata).

**Errors:** the common set; 400 `invalid-cursor`.

**Example:** `GET /v1/sources?domain=gazette.example` returns one node: `{ "source_id": "src_01a0a482-…",
"source_key": "domain:gazette.example", "name": "Example Gazette", "domain": "gazette.example",
"home_jurisdiction": "US", "language": ["en"], "document_count": 2311, "newest_published_at": "2026-12-01T14:58:00Z",
"rights": { "ai_input": "allow" }, "provenance": { "derivation": "resolved", "method_kind": "human", … } }`.

### EP-08 `POST /v1/monitors`

**Scope and quota:** `write:monitors`; `read_daily`; also `monitors_active`, where going over the cap is 403
`resource-limit-reached`. Takes `Idempotency-Key`.

**Request body**

```jsonc
{
  "name": string,                       // 1–100 characters
  "query": { "q": string, "retrieval": "hybrid" | "lexical" | "semantic"?,   // EP-01's rules; default hybrid
             "sources": string[]?, "exclude_sources": string[]?, "sections": string[]? },
  "channel": "webhook" | "poll",
  "webhook_url": string?                // required if and only if channel = webhook
}
```

**Webhook URL guard (at creation and again at every delivery).** The URL must use `https`, carry no user
information, and use port 443 or a port from 1024 to 65535; it is at most 2,048 characters. The host must be a DNS
name, not an IP literal. At delivery time the server resolves it and refuses any address that is not public unicast:
loopback, private, link-local, CGNAT, ULA, multicast, IPv4-mapped IPv6, NAT64 or a metadata address. It refuses
non-canonical numeric spellings and never follows redirects. This restates Episteme's SSRF checks (F12); a refused
URL is 400 with `invalid_params[{name: "webhook_url", reason}]`.

**Behaviour.**
- The query embedding is computed once here, which is one Voyage call.
- Evaluation starts from the current `read_model_watermark`, so documents ingested before the monitor existed never
  match.
- C5 owns the match rule. The working assumption: the document passes the filters and either the lexical query
  matches or dense similarity reaches C5's threshold.

**Response 201:** `{ "data": Monitor & { "webhook_secret": string | null }, "read_model_watermark", "notices" }`, with
a `Location` header. `webhook_secret` is `whs_` plus 43 base64url characters, appears **only** in this response and
in EP-14, and is null for poll monitors.

**Verbatim-capable fields:** none from articles; `name` and `query.*` are class `user`.

**Errors:** the common set; 400; 403 `resource-limit-reached` (`limit: "monitors_active"`); 409 and 422 for
idempotency.

**Example**

```http
POST /v1/monitors HTTP/1.1
Authorization: Bearer $EPISTEME_SEARCH_KEY
Idempotency-Key: mon-create-farm-bill
Content-Type: application/json

{ "name": "Farm bill coverage", "query": { "q": "farm bill", "sections": ["politics"] },
  "channel": "webhook", "webhook_url": "https://hooks.acme.example/episteme" }
```

```jsonc
HTTP/1.1 201 Created
Location: /v1/monitors/mon_01a23267-e780-7a59-a3ff-0238e38acf3f
{ "data": { "monitor_id": "mon_01a23267-e780-7a59-a3ff-0238e38acf3f", "name": "Farm bill coverage", "status": "active", "status_reason": null,
            "query": { "q": "farm bill", "retrieval": "hybrid", "sources": [], "exclude_sources": [], "sections": ["politics"] },
            "channel": "webhook", "webhook_url": "https://hooks.acme.example/episteme", "webhook_secret_prefix": "whs_Qm9v",
            "webhook_secret": "whs_<43 characters, shown once>",
            "created_at": "2026-12-01T16:20:00Z", "updated_at": "2026-12-01T16:20:00Z",
            "last_evaluated_at": null, "evaluated_through": 81234, "last_match_at": null,
            "delivery": { "last_success_at": null, "consecutive_failures": 0, "last_failure_reason": null } },
  "read_model_watermark": 81234, "notices": [] }
```

### EP-09 `GET /v1/monitors`, EP-10 `GET /v1/monitors/{monitor_id}`

**Scope and quota:** `read:monitors`; `read_daily`.

**Behaviour.** EP-09 is a connection of `Monitor` nodes (without `webhook_secret`) ordered by `created_at` and then
`monitor_id`, with `first` and `after`. EP-10 returns `{ "data": Monitor, … }`. Another account's monitor is
404 `not-found`, so the response does not reveal whether it exists.

**Verbatim-capable fields:** none.

**Errors:** the common set; 404; 400 `invalid-cursor`.

### EP-11 `PATCH /v1/monitors/{monitor_id}`

**Scope and quota:** `write:monitors`; `read_daily`. Uses JSON merge semantics.

**Request.** Any of `name`, `query` (replaced as a whole), `channel`, `webhook_url` and `status`. Only
`active ↔ paused` may be set by the client. A `suspended` monitor can be set to `active` only after its cause is
fixed: the webhook URL is changed, or a delivery test succeeds.

**Behaviour.** Changing `query` recomputes the embedding, and evaluation continues from the current watermark.
Changing `channel` to `webhook` mints a secret, returned once as in EP-08.

**Response 200:** `{ "data": Monitor & { "webhook_secret"? }, … }`.

**Errors:** the common set; 400 `invalid-request` (including state errors, such as setting a `suspended` monitor
to `active` before its cause is fixed); 404.

### EP-12 `DELETE /v1/monitors/{monitor_id}`

**Scope and quota:** `write:monitors`; `read_daily`.

**Behaviour.** Returns 204. The monitor's matches are deleted with it, and pending deliveries are cancelled.
Deleting it again is 404.

### EP-13 `GET /v1/monitors/{monitor_id}/matches`

**Scope and quota:** `read:monitors`; `read_daily`; ledger `list_page`.

**Query parameters:** `first` (1–100, default 25) and `after`.

**Behaviour.**
- Matches come oldest first, in matching order. Matches are kept for 30 days (assumed; B2 retention).
- The list can be tailed: the response always carries `resume_after`, a cursor to pass on the next poll. It equals
  `end_cursor` when the page has items, and otherwise the cursor given or the current head. This is the same idea
  as Episteme's `next_since` beside a Relay page (ADR-0459 item 7).
- Removals are applied when the response is built: a removed document's match is dropped.

**Response 200:** `{ "edges": [ { "node": MonitorMatch, "cursor" } ], "page_info", "resume_after": string, "read_model_watermark", "freshness", "notices" }`.

**Verbatim-capable fields:** the metadata fields of `document`, as in EP-01.

**Errors:** the common set; 404; 400 `invalid-cursor` (including a cursor older than the retention period).

**Example:** `GET /v1/monitors/mon_01a23267-…/matches?after=djFt…` returns
`{ "edges": [ { "node": { "match_id": "mtc_01a23268-d1e0-7a60-afe9-bb74962390dc", "monitor_id": "mon_01a23267-…", "matched_at": "2026-12-01T16:21:00Z", "score": 0.7911, "document": { "document_id": "doc_01a2315e-…", … } }, "cursor": "djFt…" } ], "page_info": { … }, "resume_after": "djFt…", … }`.

### EP-14 `POST /v1/monitors/{monitor_id}/rotate-secret`

**Scope and quota:** `write:monitors`; `read_daily`. Takes `Idempotency-Key`.

**Behaviour.** Mints a new signing secret. For 24 hours (assumed) each delivery carries two `v1=` signatures, one for
the new secret and one for the old, after which the old secret stops working.

**Response 200:** `{ "data": { "monitor_id", "webhook_secret": "whs_…", "webhook_secret_prefix", "previous_secret_valid_until" }, … }`.

**Errors:** the common set; 404; 400 `invalid-request` for a poll monitor, which has no secret.

### WH-1 Webhook delivery (outbound)

```http
POST /episteme HTTP/1.1
Host: hooks.acme.example
Content-Type: application/json
User-Agent: episteme-search-webhooks/1
Episteme-Event: monitor.matches
Episteme-Delivery-Id: dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87
Episteme-Signature: t=1796142120,v1=5f0c…e91a

{ "type": "monitor.matches", "delivery_id": "dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87",
  "monitor_id": "mon_01a23267-e780-7a59-a3ff-0238e38acf3f", "created_at": "2026-12-01T16:22:00Z",
  "matches": [ MonitorMatch ],          // 1–25 per delivery
  "resume_after": "djFt…" }             // the same cursor EP-13 would return after these matches
```

- **Signature.** `v1` is the lowercase hex of HMAC-SHA256(secret, `"<t>.<raw body>"`), as Episteme (F12). Receivers
  SHOULD reject a timestamp more than 300 s old (assumed) and compare in constant time.
- **Delivery.** At least once. Receivers deduplicate on `Episteme-Delivery-Id` and `match_id`. Any 2xx within 10 s
  is success; redirects are failures and are not followed; the response body is ignored.
- **Retries.** At most 6 attempts over about 24 h with exponential backoff and jitter (C5 sets the schedule).
  A delivery that is finally dropped stays pollable through EP-13, which is the system of record; webhooks only
  carry the same data sooner.
- **Suspension.** If deliveries keep failing for 72 h (assumed; C5), the monitor becomes `suspended` with
  `status_reason: "webhook_failing"`. Matches keep accruing for polling.
- **Verbatim-capable fields:** the metadata fields of `matches[].document`, as EP-01.

### EP-15 `GET /v1/usage`

**Scope and quota:** `read:usage`. It counts only against `rate_minute`, so checking usage never uses up a daily
quota.

**Response 200**

```jsonc
{ "data": {
    "account_id": "acc_01a1f866-0d00-78b5-8819-40f3dff86162",   // no GitHub login or e-mail here (B2, C6)
    "plan": "free",
    "key": { "key_id": "key_01a22651-6c00-769f-bcfc-fce6c8478b24", "display_prefix": "esk_7Hq2LmXw", "name": "laptop",
             "scopes": ["read:documents","summarize:documents","ask:query","read:monitors","write:monitors","read:usage"],
             "status": "active", "created_at": "2026-11-29T08:00:00Z", "last_used_at": "2026-12-01T17:52:30Z", "expires_at": null },
    "quotas": [ { "quota": "search_daily", "limit": 500, "used": 27, "remaining": 473, "window": "day", "resets_at": "2026-12-02T00:00:00Z" },
                { "quota": "ask_daily", "limit": 5, "used": 1, "remaining": 4, "window": "day", "resets_at": "2026-12-02T00:00:00Z" },
                { "quota": "monitors_active", "limit": 3, "used": 1, "remaining": 2, "window": "none", "resets_at": null } ],
    "llm_features": { "status": "available", "resumes_at": null } },
  "read_model_watermark": 81234, "notices": [] }
```

`llm_features.status` is `suspended` while the global budget is spent, and `resumes_at` then gives the next reset.
Dollar figures are never exposed.

**Errors:** the common set.

### EP-16 `GET /v1/versions` and EP-17 `GET /v1/openapi.json` (public)

EP-16 returns `{ "data": { "current": "2027-01-15", "versions": [ { "version", "released_on", "deprecated_on", "sunset_on", "notes" } ] } }`.
It omits Episteme's per-version `weights` table, because units are recorded but not billed here (D7).

EP-17 returns the OpenAPI 3.1 document, generated from the endpoint catalog. Every operation carries
`operationId` (the EP id in snake_case), `x-episteme-scope`, `x-episteme-quota` and `x-episteme-endpoint-class`.
Every response schema field carries `x-episteme-verbatim`, and every timestamp `x-episteme-clock`. Errors are
`application/problem+json` against a shared `Problem` schema, and the security scheme is HTTP bearer.

Both responses are `Cache-Control: public, max-age=300`. The edge applies a per-IP limit (C6 and D1).

### EP-18 `POST /v1/mcp`: see §11.

### Key management (console, not `/v1`)

Keys are managed at `https://search.episteme.live/account`, behind a GitHub OAuth session cookie with CSRF
protection (C6). The console can:
- create a key (name and scopes), showing the secret once;
- list keys with their display prefixes;
- rotate a key, keeping the old one working for 7 days unless it is revoked;
- revoke a key.

The key object has the shape of `usage.key`. The console's own JSON routes are internal to C6 and outside the
public contract.

---

## 9. Quotas, limits and the LLM budget

Every number below is **assumed**: a placeholder chosen to keep the K6 cap safe. D2 and C4 set the values in the
capacity worksheet, and they live in configuration, not code. Daily windows reset at 00:00:00Z.

| Quota | Counts | Free tier (assumed) | On exhaustion |
|---|---|---|---|
| `rate_minute` | every authenticated `/v1` request, MCP `tools/call` and `tools/list` included | 60 per minute per account (burst 10) | 429 `rate-limited` |
| `search_daily` | first pages of EP-01 and EP-04; Ask turns refused before generation | 500 per day | 429 `quota-exceeded` |
| `read_daily` | EP-02, -03, -07 to -14, later pages, summary cache hits | 5,000 per day | 429 `quota-exceeded` |
| `summary_daily` | summary generations (cache misses) | 20 per day | 429 `quota-exceeded` |
| `ask_daily` | Ask turns that called the LLM | 5 per day | 429 `quota-exceeded` |
| `ask_concurrent` | Ask turns in flight | 1 | 429 `rate-limited` |
| `monitors_active` | monitors with status `active` | 3 | 403 `resource-limit-reached` |
| `keys_active` | active keys (console) | 3 | console error |
| global `llm_budget` | dollars spent on Claude (summaries and Ask), from response usage (C4) | monthly cap (assumed $30; D2), paced daily | 503 `llm-budget-exhausted` for generation only |

Further rules:
- Quotas belong to the **account**, not the key, so minting more keys does not multiply them.
- The edge adds per-IP limits in front (Cloudflare, brief Q-24).
- Counting is durable (Postgres) and rebuildable from the usage ledger: each served call writes one append-only
  event `{call_id = request_id, account_id, key_id, endpoint_id, endpoint_class, units, quota_class, api_version,
  surface: rest | mcp, status, latency_ms, called_at}`. This has the shape of Episteme's ledger, and Episteme's
  weights give `units` (F7).
- The ledger stores no query text (Q-28).

---

## 10. Problem type registry

The base is `https://episteme.live/problems/`. "Reused" means the same slug, status and meaning as Episteme-r2's
`Problems.scala`.

| Slug | Status | When | Extensions | Retry? | Origin |
|---|---|---|---|---|---|
| `invalid-request` | 400 | malformed parameter or body, unknown field, credential in the URL | `invalid_params[{name, reason}]` | no | reused |
| `invalid-cursor` | 400 | malformed cursor, mismatched parameters, or an expired frozen set | — | no; repeat the search | reused |
| `unsupported-api-version` | 400 | malformed or unknown `Episteme-Api-Version` | `supported_versions[]` | no | reused |
| `unauthenticated` | 401 | no credential | — | no | reused |
| `invalid-credential` | 401 | unknown, revoked or expired key | — | no | reused |
| `insufficient-scope` | 403 | the key lacks the endpoint's scope | `required_scope` | no | reused |
| `account-suspended` | 403 | the account is suspended for abuse | — | no | new |
| `resource-limit-reached` | 403 | a count cap such as `monitors_active` | `limit`, `max` | no | new |
| `not-found` | 404 | unknown path or id, a removed document, another account's monitor | — | no | reused |
| `method-not-allowed` | 405 | wrong method (with `Allow`) | — | no | new |
| `not-acceptable` | 406 | `Accept` cannot be met | — | no | new |
| `idempotency-in-flight` | 409 | the same key is in progress | `retry_after` | yes, after `Retry-After` | reused |
| `summary-not-available` | 409 | EP-05 cannot summarize | `reason` | no | new |
| `similar-not-available` | 409 | the document has no dense vector | `reason` | no | new |
| `api-version-retired` | 410 | the version is past its sunset | `supported_versions[]` | no | reused |
| `payload-too-large` | 413 | body over 16 KiB | — | no | new |
| `unsupported-media-type` | 415 | body is not JSON | — | no | new |
| `idempotency-key-reuse` | 422 | the same key with a different request | — | no | reused |
| `rate-limited` | 429 | `rate_minute` or `ask_concurrent` | `retry_after`, `quota` | yes | reused |
| `quota-exceeded` | 429 | a daily quota | `retry_after`, `quota`, `quota_reset` | yes, after reset | reused |
| `internal` | 500 | unexpected | — | reads yes; POST only with an `Idempotency-Key` | reused |
| `contract-violation` | 500 | a response failed its own schema or verbatim-class check and was withheld (fail closed) | — | no | reused |
| `llm-budget-exhausted` | 503 | the global LLM budget is spent (summary generation and Ask only) | `retry_after`, `quota_reset` | yes, after reset | new |
| `service-unavailable` | 503 | overload shed before any work, maintenance, or the LLM or embedding provider failing where no degraded mode exists | `retry_after` | yes | new |

Episteme slugs not used here: `not-entitled`, `org-inactive`, `invalid-as-of`, `duplicate-call`,
`export-format-unavailable`, `provenance-missing`. A rejected or shed request is never counted against any quota.

**Example (429)**

```jsonc
HTTP/1.1 429 Too Many Requests
Content-Type: application/problem+json
Retry-After: 22710
Episteme-Quota: ask_daily;limit=5;remaining=0;reset=22710
{ "type": "https://episteme.live/problems/quota-exceeded", "title": "Usage quota exceeded", "status": 429,
  "detail": "The daily Ask quota for this account is used up.", "instance": "/v1/ask",
  "request_id": "a3e0c9d18b7f4e2a9c6d5b4a3f2e1d0c", "api_version": "2027-01-15",
  "retry_after": 22710, "quota": "ask_daily", "quota_reset": "2026-12-02T00:00:00Z" }
```

---

## 11. The MCP server (EP-18)

**Transport and protocol.**
- The endpoint is `POST https://search.episteme.live/v1/mcp`, speaking Streamable HTTP at MCP **2026-07-28**.
  It is stateless: no `Mcp-Session-Id`, and GET and DELETE answer 405.
- It validates `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` against the body; a mismatch is 400 with
  JSON-RPC error `-32020`.
- An `Origin` that is present and not on the allowlist (only `https://search.episteme.live`) is 403.
- Closing the response stream cancels the call.
- It declares `capabilities.tools` (with `listChanged: false`) and `capabilities.resources`.
- `serverInfo` is `{ "name": "episteme-search", "version": <dated API version> }`, with these instructions: "Search
  recent US news and cite documents by URL. Results carry metadata, links and AI summaries, never article text.
  Pass notices to the user."

**Authentication.**
- `Authorization: Bearer esk_…` uses the same keys as REST. A token in the URL is refused. A missing or bad key is
  HTTP 401 with `WWW-Authenticate: Bearer realm="episteme-search"`.
- `tools/list` returns only the tools the key's scopes permit, in a fixed order. This is allowed because tool lists
  may vary with the authorization presented (F14).
- OAuth 2.1 resource-server mode is deferred (D10, Q-3).

**Execution.**
- Each `tools/call` becomes exactly one `/v1` call through the same engine, with the same scope check, quota,
  ledger event (`surface: mcp`), notices and K4 classes. A tool call is never cheaper or more permissive than the
  REST call behind it.
- `structuredContent` is the `/v1` response body and conforms to the tool's `outputSchema`, which is the OpenAPI
  response schema of the endpoint behind the tool.
- `content` holds a `text` block with the serialized JSON, as the specification recommends for backward
  compatibility. C5 may add a compact rendering if token size becomes a problem (Q-10).
- A `/v1` problem becomes `isError: true`, with the problem document as `structuredContent` and as text.
- An argument that fails validation is a tool execution error carrying `invalid_params`, so the model can correct
  itself (F14). An unknown tool is JSON-RPC `-32602`.

| Tool | Maps to | Scope | Annotations (`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`) | Input (JSON Schema, `additionalProperties: false`) | Level |
|---|---|---|---|---|---|
| `search_news` | EP-01 | `read:documents` | true / false / true / false | `query` (required), `published_after`, `published_before`, `sources[]`, `exclude_sources[]`, `sections[]`, `sort`, `retrieval`, `limit` (1–25 → `first`), `cursor` (→ `after`) | MUST |
| `get_document` | EP-02, or EP-03 with `url` | `read:documents` | true / false / true / false | exactly one of `document_id`, `url` | MUST |
| `find_similar_documents` | EP-04 | `read:documents` | true / false / true / false | `document_id` (required), the EP-01 filters, `limit`, `cursor` | MUST |
| `summarize_document` | EP-05 | `summarize:documents` | true / false / true / false (it creates no state the user can see; it spends quota) | `document_id` (required) | MUST |
| `ask_news` | EP-06 (JSON form) | `ask:query` | true / false / false / false | `question` (required), `published_after`, `published_before`, `sources[]`, `exclude_sources[]`, `sections[]`, `max_documents` | MUST |
| `list_sources` | EP-07 | `read:documents` | true / false / true / false | `query` (→ `q`), `domain`, `limit`, `cursor` | MUST |
| `get_usage` | EP-15 | `read:usage` | true / false / true / false | none (`{ "type": "object", "additionalProperties": false }`) | SHOULD |
| `list_monitors` | EP-09 | `read:monitors` | true / false / true / false | `limit`, `cursor` | MAY |
| `list_monitor_matches` | EP-13 | `read:monitors` | true / false / true / false | `monitor_id` (required), `cursor`, `limit` | MAY |

Notes:
- `ask_news` may stream `notifications/progress` on the SSE form of the response so that long turns stay alive
  (C5). The final result is the complete turn and never partial text.
- Resources: a template `episteme://v1/documents/{document_id}` (`application/json`, EP-02's body) uses Episteme's
  URI scheme (F13). Search results MAY add `resource_link` items in that scheme.
- Supporting the older initialize-based revision 2025-11-25 is a SHOULD (D10).

---

## 12. Merge alignment with Episteme's `/v1`

| episteme-search element | Episteme-r2 `/v1` element (F1–F13) | Relation at merge |
|---|---|---|
| `GET /v1/search` | none (`/v1/feed?q=` lists stories) | new, disjoint |
| `/v1/documents/...` | none publicly; Document is a canonical type with the `doc_` prefix | new collection over Episteme's object type and id space |
| `POST /v1/ask` | `POST /v1/stories/{story_id}/ask` | sibling. Same scope `ask:query`, same turn members (`turn_id`, `answer.sentences[].citations[{ref_type, ref_id, ref_version}]`, `refusal{reason, branch, redirect}`, `citation_health`), plus a new `ref_type` value `document` |
| `GET /v1/sources` (list) | `GET /v1/sources/{source_id}` (profile) | same collection. The list item uses Episteme Source field names (`domain`, `home_jurisdiction`, `language`, `source_key`); the detail path is left to Episteme; the item shape is checked against Episteme's projection at merge (Q-9) |
| `/v1/monitors` (+ WH-1) | `/v1/watchlists` + `/alerts` | parallel concept with shared names (`channel`, `webhook_url`) and the same `t=,v1=` HMAC-SHA256 signature; a monitor equals a watchlist with one `saved_search` scope ref plus one webhook alert |
| `/v1/usage` | none (console) | new |
| `/v1/versions`, `/v1/openapi.json`, `/v1/mcp` | the same paths | same semantics. Ours are public (D12); the MCP revision is newer (F14); tool names are disjoint (`search_news`/`ask_news`/… versus `search_stories`/`ask`/…) |
| scopes `read:documents`, `summarize:documents`, `read:monitors`, `write:monitors`, `read:usage` | the closed list of 18 | new names, none already used; `ask:query` reused |
| id prefixes `doc_`, `src_` | the same, reserved by ADR-0030 | shared object types |
| id prefixes `mon_`, `mtc_`, `dlv_`, `turn_`, `acc_`, `syn_`, `key_` | `wl_`, `al_`, `exp_`, `key_` | disjoint apart from `key_`; keys live in separate stores until identity merges (Q-8) |
| headers `Episteme-Api-Version`, `Episteme-Request-Id`, `Idempotent-Replayed`, `Idempotency-Key` | the same | same |
| headers `Episteme-Quota`, `Episteme-Signature`, `Episteme-Delivery-Id`, `Episteme-Event` | none | new |
| problem slugs | 20 slugs | 14 reused with the same meaning, 10 new (§10), none conflicting |
| response members `notices`, `freshness`; `provenance` on documents | Episteme has `provenance`, not the other two | additive |
| `read_model_watermark` | the same name | the same meaning (a monotonic read sequence) |
| host `search.episteme.live` | `episteme.live` | separate hosts. A merge can keep both hosts or route by path, since the paths do not collide |
| account (GitHub user) and `esk_` keys | org-scoped `ek_` keys | identity mapping needed at merge (Q-8) |

---

## 13. What this contract leaves to other rows

- **A1:** availability rates of `published_at` per basis, `authors`, `section` and `publisher_blurb`; ingest lag
  (which feeds `freshness`).
- **A2:** `src_` ids, names, domains and the outlet-level `ai_input` default.
- **A3:** the canonicalizer used by EP-03.
- **B2:**
  - Q-22's handling;
  - the verbatim-run threshold N;
  - how `unspecified` resolves for `ai_input`;
  - whether embedding counts as AI input (Q-4);
  - match and query-log retention;
  - Ask quotations.
- **C1:** the frozen-set store, the merge map, `window_expires_at`, and the durable counters.
- **C2:**
  - the match semantics of `q`;
  - the fusion, rerank and collapse mechanisms;
  - what `score` means;
  - the determinism tie-break.
- **C4:**
  - the guard implementation;
  - the context pack;
  - the deadlines;
  - per-call cost;
  - `max_documents` and the length of `question`;
  - the normative-arbitration check.
- **C5:** the monitor match rule, the evaluation cadence, the retry schedule, the suspension threshold and the MCP
  SDK choice.
- **C6:** the console, the sign-up flow, abuse controls and edge limits.
- **D1:** edge proxy timeouts against the SSE and Ask deadlines.
- **D2:** every number marked "assumed".

---

## Open questions

1. **(operator) Q-22: may results show the publisher blurb (og or meta description)?** The contract reserves
   `publisher_blurb` behind a configuration flag that is off by default, so either answer needs no change to the
   contract. This row recommends keeping it off until counsel rules. Episteme's own display ceiling is zero
   verbatim until counsel signs off (F10).
2. **(operator) Does an AI-use opt-out also exclude a document from Voyage embedding, or only from Claude input?**
   K4 says "LLM input". If embedding counts as AI input, opted-out documents are found only lexically and EP-04
   returns `similar-not-available` for them. This interprets a fixed constraint (K4), so it needs the operator,
   with B2's analysis.
3. **(operator) MCP authentication at launch: an API key in the `Authorization` header only (recommended; cheap),
   or OAuth 2.1 as well?** OAuth is needed by MCP clients that cannot send custom headers. It requires an
   authorization server backed by GitHub, which is roughly two or three extra tickets in C5 and C6.
4. Quota values (§9), the 10-minute lifetime of a frozen set, the 30-day match retention, the 24-hour secret
   overlap and the 72-hour suspension threshold are assumptions for D2, C4 and C5 to set.
5. Is 12 tokens the right threshold for the verbatim-run guard on summaries and Ask sentences? It is too loose for
   headline-length runs and too strict for names and titles of laws. B2 decides; C4 tunes it on fixtures.
6. Should Ask allow short quotations, for example an official's words in quotation marks? Under "match Episteme"
   the answer is no until counsel rules. B2 owns this.
7. If A1 finds `section` on fewer than about 50% of documents, drop the `sections` filter from v1 (an additive
   re-addition later is cheap), or keep it with a documented partial coverage?
8. At merge, how does a GitHub-user account map to an Episteme org, and do `esk_` keys become Episteme `ek_` keys?
   Not needed for launch, but recorded so that C6 keeps keys and quotas on an `account_id` that could join an org.
9. Episteme's public Source profile shape is not fully read here, beyond `SourceBody`'s wire names. A merge check
   must confirm that the `Source` list item is a subset of it.
10. MCP token footprint: full `/v1` JSON with `provenance` on every hit may be heavy in a model's context. C5 should
    measure it on a 10-result search and decide whether `content` gets a compact rendering, with
    `structuredContent` unchanged.
11. Can non-streaming Ask, at an assumed 90-second deadline, complete behind the edge proxy's response timeouts? D1
    verifies; if not, MCP and JSON Ask return a progress stream or lower the deadline.

## Spec requirements emitted

Stages follow the ledger's E1 example ladder: M0 skeleton and sample ingest; M1 search; M2 documents and similar;
M3 Answer, summaries and quotas; M4 Monitors, MCP, the public shell and deploy.

- **REQ-B1-01 (MUST, M1)** One endpoint catalog (§5) is the single source for routes, the OpenAPI document, MCP
  tools and contract tests. *Acceptance:* a test fails if any catalog entry lacks a route or an OpenAPI operation;
  if any route exists outside the catalog; or if an MCP tool maps to an id not in the catalog.
- **REQ-B1-02 (MUST, M1)** Authentication uses only `Authorization: Bearer esk_…`.
  - A credential-named query parameter is 400.
  - A missing key is 401 `unauthenticated` with `WWW-Authenticate`.
  - A bad, revoked or expired key is 401 `invalid-credential`.
  - Secrets carry 256 random bits, are stored as SHA-256 hashes and are shown once.

  *Acceptance:* a table-driven auth test per case, plus a store test that no plaintext secret is persisted.
- **REQ-B1-03 (MUST, M1)** Keys are scoped-only, from the closed six-scope vocabulary of D9, with no wildcard. An
  endpoint called without its scope is 403 `insufficient-scope`. *Acceptance:* a scope-by-endpoint matrix test over
  all 18 endpoints and the MCP tools.
- **REQ-B1-04 (MUST, M1)** Every response, problems and SSE included, carries `Episteme-Request-Id` (32 hex
  characters minted by the server, never copied from the client), and the same id appears as the problem's
  `request_id` and the ledger's `call_id`. *Acceptance:* a test sends a `traceparent` and asserts the id is not
  derived from it, and joins one request across the response, the log and the ledger.
- **REQ-B1-05 (MUST, M1)** Every non-2xx response is RFC 9457 `application/problem+json` carrying `type`, `title`,
  `status`, `detail`, `instance`, `request_id` and `api_version`, plus the §10 extensions. `type` is drawn from the
  §10 registry, and a slug is never renamed. *Acceptance:* every error response in the conformance suite validates
  against the Problem schema, and a registry snapshot test fails on a rename or removal.
- **REQ-B1-06 (MUST, M1)** Dated versioning works as §4.4:
  - an absent header serves the latest version;
  - an unknown or malformed version is 400 with `supported_versions`;
  - a retired version is 410;
  - a deprecated version sends `Deprecation`, `Sunset` and `Link`;
  - current and N-1 are served, with at least 180 days between deprecation and sunset;
  - EP-16 lists every version.

  *Acceptance:* a policy-violation unit test and header tests for each state, using a fixture with two versions.
- **REQ-B1-07 (MUST, M1)** Each dated version commits a wire-shape snapshot of every response. CI fails a
  removed, renamed, retyped or nullability-changed field unless a new dated version and snapshot exist.
  *Acceptance:* a CI test that fails on an injected breaking change and passes on an injected additive field.
- **REQ-B1-08 (MUST, M1)** Lists use Relay connections in snake_case:
  - lists take `first` 1–100 (default 25); search and similar take `first` 1–25 (default 10);
  - cursors are opaque and bound to the request parameters;
  - a malformed or mismatched cursor is 400 `invalid-cursor`;
  - traversal of mutable lists never repeats an item or skips a survivor.

  *Acceptance:* a traversal test over monitors and matches with concurrent inserts and deletes, plus cursor-misuse
  tests.
- **REQ-B1-09 (MUST, M1)** Every data response carries `read_model_watermark` (an integer that never decreases)
  and `notices[]`, and every response that carries documents also carries `freshness`. Notices never change the
  status code, and each code appears at most once. *Acceptance:* a schema test per endpoint, plus a test where two
  causes of the same notice yield one entry with a count.
- **REQ-B1-10 (MUST, M1)** Every timestamp is RFC 3339 UTC with `Z`, in a field named `*_at`, and declares its
  clock in OpenAPI (`x-episteme-clock`) as in the §4.5 table. *Acceptance:* an OpenAPI lint fails if any date-time
  field lacks a clock or breaks the naming rule.
- **REQ-B1-11 (MUST, M1)** Ids follow D3:
  - the prefixes are `doc_`, `src_`, `mon_`, `mtc_`, `dlv_`, `turn_`, `acc_`, `key_` and `syn_`, each followed by a
    lowercase UUIDv7;
  - an issued id is never reassigned;
  - an Episteme-adapter document keeps Episteme's `doc_` id;
  - a merged-away id resolves to the survivor with the `document-merged` notice.

  *Acceptance:* a format regex test, an adapter fixture test showing the id unchanged, and a merge-map test.
- **REQ-B1-12 (MUST, M1)** Input is strict: an unknown parameter or field, a wrong type, or an out-of-range value
  is 400 with `invalid_params`. The §4.1 and §8 size limits are enforced (413 and 415 where applicable).
  *Acceptance:* a fuzzed parameter test per endpoint and a boundary test for each limit.
- **REQ-B1-13 (MUST, M1)** Data responses carry `Cache-Control: no-store` and `Vary: Authorization`. `/v1` sends no
  CORS headers. EP-16 and EP-17 are public with `public, max-age=300`. *Acceptance:* a header test per endpoint,
  plus a preflight request that receives no `Access-Control-Allow-Origin`.
- **REQ-B1-14 (MUST, M1)** `/v1/openapi.json` is a valid OpenAPI 3.1 document generated from the catalog:
  - every operation carries `x-episteme-scope`, `x-episteme-quota` and `x-episteme-endpoint-class`;
  - every response field carries `x-episteme-verbatim`;
  - every error is a Problem.

  *Acceptance:* a structural validator, plus a lint for the extensions and for coverage of all 18 endpoints.
- **REQ-B1-15 (MUST, M1)** No response on any surface (REST, SSE, MCP, webhook) carries article body text. Every
  field has exactly one class from §7. *Acceptance:* a K4 conformance test over a fixture corpus with known body
  texts calls every endpoint, MCP tool, SSE stream and webhook. It asserts that no string value outside the
  `metadata`, `publisher_blurb` and `user` classes shares a run of N or more normalized tokens with any fixture
  body (N from B2; 12 until then). It also asserts that `metadata`-class values equal the stored metadata
  byte-for-byte.
- **REQ-B1-16 (MUST, M1)** `publisher_blurb` is emitted only while the `display.publisher_blurb` flag is on.
  The flag is off by default until Q-22 is answered; while it is off the field is null, never absent. *Acceptance:*
  the conformance suite runs with the flag on and off, and a lint checks the default.
- **REQ-B1-17 (MUST, M3)** Generated text (`summary.text`, `answer.sentences[].text`, `answer.text`) passes the
  verbatim-run guard before it leaves the server or enters the summary cache. A failing Ask sentence is dropped
  (`low_confidence_partial`, or `citation_gate_failed` if none survive). A failing summary is regenerated once and
  then refused with 409 `quality_gate_failed`, and is not cached. *Acceptance:* tests with a fake LLM that copies
  fixture body text, covering both outcomes and the cache.
- **REQ-B1-18 (MUST, M2)** A document whose `rights.ai_input` is `deny` never reaches an LLM:
  - EP-05 answers 409 `ai_input_denied`;
  - Ask excludes it and reports the `ai-input-excluded` notice with a count;
  - search and documents still list it.

  *Acceptance:* a test asserts that the fake LLM client receives no text from denied fixtures.
- **REQ-B1-19 (MUST, M2)** Removals and de-indexing are enforced at read time on every surface: later pages of a
  frozen set, monitor matches, webhooks not yet sent, Ask context, and summary-cache reads. A direct lookup is 404.
  *Acceptance:* a test removes a document after page 1 of a search and asserts it is absent from page 2, from
  EP-13, from a pending webhook and from Ask, and that EP-02 returns 404.
- **REQ-B1-20 (MUST, M1)** EP-01 implements §8 EP-01:
  - the parameters, defaults and bounds;
  - the semantics of `sort=newest` over the frozen set;
  - a set of at most 100 items, held at least 10 minutes;
  - filters applied before the top-k cut;
  - zero results answered 200.

  *Acceptance:* contract tests for each parameter, plus a test that a filtered-out document never appears even
  when it would rank first.
- **REQ-B1-21 (SHOULD, M1)** The same EP-01 or EP-04 request at the same `read_model_watermark` returns the same
  ordered ids, with ties broken on `document_id`. *Acceptance:* a replay of 200 fixture queries on a fixed index
  yields identical top-10 ids, with fake embedding and rerank clients that are deterministic.
- **REQ-B1-22 (MUST, M1)** When the embedding or rerank provider is unavailable or over its budget, EP-01 and Ask
  serve the degraded mode with `retrieval-degraded` or `rerank-skipped`, never silently. When no mode is possible
  the response is 503 `service-unavailable`. *Acceptance:* fault-injection tests for each provider.
- **REQ-B1-23 (MUST, M2)** EP-02 and EP-03 implement §8. Summaries come only from the cache, and `summary_status`
  is set. EP-03 accepts exactly one of `url` (canonicalized with the ingest function) or `ids` (at most 25), and
  reports missing ids with the `ids-not-found` notice. *Acceptance:* contract tests, plus a test that a URL with
  tracking parameters resolves to the canonical document.
- **REQ-B1-24 (MUST, M2)** EP-04 uses stored vectors only, makes no embedding or LLM call, excludes the document
  itself and its syndication group, and answers 409 `similar-not-available` when no vector exists. *Acceptance:* a
  test asserts zero calls on the fake Voyage client, plus a contract test.
- **REQ-B1-25 (MUST, M3)** EP-05 implements §8 EP-05:
  - a cache hit makes no LLM call and counts only against `read_daily`;
  - a generation counts against `summary_daily`;
  - concurrent requests for the same document generate once;
  - a cache hit is served while LLM features are suspended.

  *Acceptance:* a concurrency test with 10 parallel callers sees one fake-LLM call; a quota test; and a test with
  the budget exhausted.
- **REQ-B1-26 (MUST, M3)** EP-06 JSON implements §8 EP-06:
  - the turn shape;
  - refusal reasons drawn from the four-value set;
  - every citation resolves to a member of `data.documents`, all with `ai_input` `allow`;
  - `ref_type` is `"document"`;
  - `provenance.derived_from` equals the set of cited documents.

  *Acceptance:* contract tests with a fake LLM covering an answer, a partial answer and each refusal.
- **REQ-B1-27 (MUST, M3)** EP-06 SSE emits `turn`, `documents`, `sentence`…, an optional `refusal`, then `done` or
  `error`:
  - sentences only, never sub-sentence text;
  - `done` equals the JSON body;
  - a keep-alive at least every 15 s and a close at the deadline;
  - `Episteme-Request-Id` before the first event;
  - a client disconnect cancels the LLM stream within 2 s.

  *Acceptance:* a test with a fake streaming LLM asserts no event carries a partial sentence; a silent-stream test
  sees a keep-alive; a test with a client that never reads asserts the server frees resources by the deadline; and
  a disconnect test asserts the fake stream is cancelled.
- **REQ-B1-28 (MUST, M3)** When the global LLM budget (or its daily pacing) is spent, EP-05 generations and EP-06
  answer 503 `llm-budget-exhausted` with `retry_after` and `quota_reset`, EP-15 shows `suspended`, and every other
  endpoint is unaffected. *Acceptance:* a test sets the budget to zero and runs the full endpoint suite.
- **REQ-B1-29 (MUST, M1)** EP-07 implements §8 EP-07: Source items carry `source_key` = `domain:<domain>` and
  Episteme's field names, and there is no `/v1/sources/{source_id}` route. *Acceptance:* contract tests and a route
  absence test.
- **REQ-B1-30 (MUST, M4)** EP-08 to EP-12 and EP-14 implement §8:
  - the `monitors_active` cap;
  - `Idempotency-Key` on create;
  - the secret is shown only on create, rotate and channel change;
  - rotation signs with both secrets for the overlap window;
  - another account's monitor is 404.

  *Acceptance:* contract tests, a cross-account test, and a signature test during the overlap.
- **REQ-B1-31 (MUST, M4)** EP-13 can be tailed:
  - `resume_after` is always present;
  - polling from `resume_after` returns exactly the matches created since, with no repeats and no gaps;
  - matches are kept for 30 days (assumed);
  - documents ingested before the monitor was created never match.

  *Acceptance:* an ingest-and-poll fixture test across three evaluation cycles.
- **REQ-B1-32 (MUST, M4)** WH-1 delivers:
  - with `Episteme-Signature: t=…,v1=HMAC-SHA256(secret, "t.body")`, `Episteme-Delivery-Id` and `Episteme-Event`;
  - at least once, with at most 6 retries and no redirect following;
  - with the SSRF guard applied at creation and after DNS resolution at every delivery;
  - with suspension after sustained failure.

  *Acceptance:* a signature test vector; an SSRF table test covering loopback, RFC 1918, link-local, metadata,
  IPv4-mapped IPv6, decimal and hex IPv4, a trailing-dot name, and a DNS name that rebinds to a private address; a
  redirect-not-followed test; and a retry schedule test with a fake clock.
- **REQ-B1-33 (MUST, M3)** EP-15 reports the key, every quota with `used` and `remaining` consistent with
  enforcement, and the LLM feature state. It never reports dollar figures or GitHub identity. *Acceptance:* a test
  spends quotas and compares EP-15 with the 429 thresholds.
- **REQ-B1-34 (MUST, M3)** The §9 quotas are enforced per account:
  - daily windows are UTC days, counters are durable (Postgres) and are not process memory alone;
  - a 429 carries `Retry-After`, `retry_after`, `quota` and (for daily quotas) `quota_reset`;
  - 4xx and 5xx outcomes are not counted;
  - an Ask counts only once the LLM is called;
  - quotas cannot be multiplied with extra keys.

  *Acceptance:* quota tests per class, a restart test showing counters survive, and a two-keys-one-account test.
- **REQ-B1-35 (MUST, M3)** Every metered response carries `Episteme-Quota` as a valid RFC 9651 List naming each
  quota the request touched, with `limit`, `remaining` and `reset`. *Acceptance:* a Structured Field parser test,
  plus a consistency test against EP-15.
- **REQ-B1-36 (MUST, M3)** Every POST honours `Idempotency-Key` per §4.9:
  - the key is scoped and fingerprinted;
  - deterministic outcomes are replayed with `Idempotent-Replayed: true` and without counting quota or making
    another LLM call;
  - a different request is 422, an in-flight duplicate 409;
  - a claim lapses after 2 minutes and results are kept 24 hours;
  - a streamed Ask replays its stored events.

  *Acceptance:* a chaos test retries EP-05, EP-06 and EP-08 through injected timeouts and asserts one LLM call or
  one monitor, and one quota charge.
- **REQ-B1-37 (MUST, M3)** Every served call writes one append-only usage event with the §9 fields, including
  Episteme's `endpoint_class` and units, and with no query text. The quota counters can be rebuilt exactly from the
  events. *Acceptance:* a test rebuilds the counters from the ledger after a mixed workload and compares them;
  another greps ledger rows for fixture query strings.
- **REQ-B1-38 (MUST, M4)** EP-18 implements MCP 2026-07-28 Streamable HTTP, statelessly:
  - GET and DELETE answer 405;
  - header and body mismatches answer 400 with `-32020`;
  - a disallowed `Origin` is 403;
  - `tools/list` is filtered by scope and comes back in a stable order;
  - each `tools/call` is one `/v1` call through the shared engine, with the same scope, quota, ledger (`surface:
    mcp`), notices and K4 classes.

  *Acceptance:* protocol conformance tests with an MCP client, a parity test comparing each tool's
  `structuredContent` with the REST response for the same input, and a ledger parity test.
- **REQ-B1-39 (MUST, M4)** MCP results:
  - `structuredContent` conforms to `outputSchema`, which is derived from the OpenAPI response schema;
  - a `text` content block carries the serialized JSON;
  - notices are included;
  - `/v1` problems become `isError: true`;
  - invalid arguments are tool execution errors with `invalid_params`;
  - an unknown tool is `-32602`.

  *Acceptance:* schema validation of every tool result in the suite, plus error-path tests.
- **REQ-B1-40 (SHOULD, M4)** The MCP server also serves clients on the initialize-based revision 2025-11-25, if the
  chosen SDK provides that without custom transport code. *Acceptance:* a legacy-client smoke test, or a recorded
  DEFERRALS row naming the SDK gap.
- **REQ-B1-41 (SHOULD, M4)** MCP exposes the resource template `episteme://v1/documents/{document_id}` and reads it
  through EP-02. *Acceptance:* `resources/templates/list` and `resources/read` tests.
- **REQ-B1-42 (MUST, M4)** MCP authenticates with the same `esk_` keys in `Authorization: Bearer`, and never
  accepts a token in the URL. OAuth 2.1 waits on Q-3. *Acceptance:* auth tests mirroring REQ-B1-02 on `/v1/mcp`.
- **REQ-B1-43 (MUST, spec)** No path, scope, problem slug, header, id prefix or MCP tool name in episteme-search's
  catalog reuses an Episteme-r2 `/v1` name with a different meaning (§12 table). *Acceptance:* a unit test checks
  the catalog against the Episteme name lists transcribed in §12 and F1–F13, and fails on an overlap not marked
  "same meaning".
- **REQ-B1-44 (MUST, M1)** A suspended account gets 403 `account-suspended` on every authenticated endpoint and MCP
  tool. Its monitors stop delivering and are set to `suspended`. *Acceptance:* a suspension fixture test across all
  endpoints.
- **REQ-B1-45 (MUST, M4)** Query text (`q`, `question`, `query.q`) never enters long-term analytics or the usage
  ledger. Logs that hold request URLs or bodies are kept no longer than 30 days (brief Q-28). *Acceptance:* a log
  pipeline test with a sentinel query string asserts it is absent from analytics outputs, plus a retention
  configuration lint.

## Register deltas

- **Glossary:**
  - **verbatim class**: one of `never`, `link`, `metadata`, `publisher_blurb`, `generated` or `user`, declared on
    every response field.
  - **verbatim-run guard**: the check that generated text shares no run of N or more tokens with a source body.
  - **frozen result set**: the at most 100 ranked ids a search or similar request pages through.
  - **quota class**: one of the §9 enforcement buckets.
  - **notice**: a disclosure in `notices[]` that never changes the status.
  - **read model watermark**: the ingest sequence a read saw.
  - **monitor**: a saved query with webhook or poll delivery, equivalent to an Episteme watchlist with one
    `saved_search` scope ref plus one webhook alert.
- **Sources:**
  - https://modelcontextprotocol.io/specification/versioning (2026-12-01T17:33Z)
  - https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization (17:34Z)
  - https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http (17:34Z)
  - https://modelcontextprotocol.io/specification/2026-07-28/server/tools (17:35Z)
  - https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/ (17:34Z)
  - https://www.ietf.org/archive/id/draft-ietf-httpapi-ratelimit-headers-12.txt (17:35:52Z)
- **Risks:**
  - **R-B1-1:** MCP revisions churn. 2026-07-28 removed sessions, so clients may lag and a second revision may need
    serving (D10).
  - **R-B1-2:** MCP clients that only speak OAuth cannot connect while authentication is API-key only (Q-3).
  - **R-B1-3:** the publisher blurb carries legal risk if Q-22 is answered "yes" without counsel.
  - **R-B1-4:** the IETF RateLimit draft is unstable, so the namespaced header must be kept until an RFC exists.
  - **R-B1-5:** the edge proxy may time out a long non-streaming Ask (Q-11).
  - **R-B1-6:** query text in GET URLs reaches edge and access logs (D2, REQ-B1-45).
