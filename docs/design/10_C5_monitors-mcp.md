# 10_C5 — Monitors and the MCP server

**Stream:** C
**Ledger rows covered:** C5. Also the wave-1 fold items "MCP footprint" and, for C5's share, "Placeholders" (match
retention, webhook-secret overlap, suspension threshold). C1 open question 7 and C2 open question 8.
**Researched:** 2026-12-01
**Author:** row worker (C5)
**Depends on notes:** 03_A3, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 11_C6, 12_D1
**Confidence overall:** high on the MCP transport, the SDK and the webhook mechanics, each run locally (mcp 2.3.0,
httpx 0.29.0, Python 3.14.8). High on evaluation cost, measured on PostgreSQL 18.7 with pgvector 0.8.7 and real
CC-NEWS text. Medium on match volumes, because title bigrams stand in for real monitor queries. Low on the semantic
threshold θ, which needs real Voyage vectors (Q-41).

## Summary

| Topic | Decision |
|---|---|
| Match rule (D1) | `lexical`: `q` matches the full-body `tsv`. `semantic`: cosine ≥ θ. `hybrid` (default): `q` matches the head vector `tsv_head`, **or** cosine ≥ θ. Filters and `listable` first; window date within 30 days. |
| Evaluation (D2) | **One global sweep**, not a job per monitor. Every 60 s it crosses ingest-clock windows of new documents with all evaluated monitors, one SQL statement per window. `match_seq` = the document's `ingest_seq`. |
| Cost (F13) | 2.2–2.9 µs per (monitor, document) pair. 1,000 monitors × 11,800 documents a day ≈ 30 CPU-s a day (≈ 1 min on the VM); a 1,500-document hour ≈ 4 s. |
| Noise control (D3) | One match per syndication group. At most 200 matches per monitor per UTC day. A creation dry run refuses queries that would have matched more than 200 in the last 24 h. |
| Delivery (D5) | Outbox rows of ≤ 25 matches; one in flight per monitor, in order. The payload is built at send time from listable documents and never carries `q`. |
| Signature and secrets (D6) | Episteme's `t=…,v1=…` HMAC-SHA256. The secret is derived from the master key and never stored. Rotation signs with both secrets for **24 h**. |
| Retries and suspension (D7) | 6 attempts at +0, 1 min, 10 min, 1 h, 4 h and 16 h (±20%, ≈ 21 h), honouring `Retry-After`. Suspended after **72 h** of failure or on a 410; re-activated by a signed ping. |
| SSRF guard (D8) | Static URL rules at create, update and send. Resolve once, refuse unless every address is public unicast (explicit denies beyond `is_global`, F11), connect to the pinned IP with SNI and certificate checks on the hostname. No redirects, no proxies. |
| MCP transport (D11) | Revision 2026-07-28 Streamable HTTP at exactly `POST /v1/mcp`, stateless, plus 2025-11-25 clients. Built on **mcp 2.3.0**, low-level `Server`. |
| MCP auth and tools (D12, D13) | The `esk_` Bearer key through C6's admission order (Q-36). Nine façade tools; monitor writes stay in REST. |
| MCP rendering (D14, fold item) | `content` is **compact text**: 1,236 against 3,715 proxy tokens per 10-hit page (3.0×). `structuredContent` is the unchanged `/v1` body. |

No paid API calls ($0). No Voyage call (Q-41). Downloads: PyPI packages into a scratch environment, and the
`pgvector/pgvector:0.8.7-pg18-trixie` image, whose container was removed afterwards.

## 1. What binds this note

- **Rulings.**
  - Q-23: no email.
  - Q-36: the API key is the MCP Bearer token.
  - Q-28 and REQ-B2-27: only Voyage and Anthropic receive query or document text, so webhooks never carry `q`.
  - Q-33, Q-35 and K4: matches carry B1's `DocumentCard` and no body; teaser-only documents match on headline and
    teaser; every document has a vector; monitors never call Claude.
  - Q-41: no Voyage call, so θ waits behind D1's gate.
- **Notes.**
  - B1: D11, D16, EP-08 to EP-14, WH-1 and §11, with §13's items for C5.
  - C1: D5, D6, D11, D14, F6 and the monitor DDL.
  - C2: D3, D6, D12, section 5 and REQ-C2-03.
  - C3: about 11,800 documents a day in batches of ≤ 128.
  - C4: D8, the `ask_concurrent` lease and its open question 8.
  - C6: D7's admission order and endpoint registry.
  - D1: D5 (egress and the `DOCKER-USER` metadata drop) and D8 (125 s edge, Ask 90 s, 15 s keep-alive).

## 2. Findings

### F1 — MCP's current revision is 2026-07-28, with `server/discover` and cacheable lists

**Claim:** The current revision is 2026-07-28. Every request carries `io.modelcontextprotocol/protocolVersion` in
`_meta` and the `MCP-Protocol-Version` header, and the server judges each request on its own. `server/discover` is
mandatory. `tools/list` results must carry `ttlMs` and `cacheScope`.
**Status:** VERIFIED
**Evidence:**
- **Versioning page** (https://modelcontextprotocol.io/specification/versioning): "The **current** protocol version is
  **2026-07-28**"; `server/discover` is "a mandatory RPC"; handshake revisions are "2025-11-25 and earlier".
- **Streamable HTTP page** (…/2026-07-28/basic/transports/streamable-http):
  - one POST endpoint, answering with JSON or a request-scoped SSE stream;
  - 400 `-32020` on a header mismatch; 400 on an unsupported version; 404 `-32601` on an unknown method;
  - 403 on an invalid `Origin`;
  - "Closing the SSE response stream MUST be treated by the server as cancellation";
  - `X-Accel-Buffering: no` is a SHOULD; `Last-Event-ID` is not supported;
  - GET and DELETE SHOULD get 405, and `Mcp-Session-Id` is ignored.
- **Schema page** (…/2026-07-28/schema):
  - −32020, −32021 and −32022 are all HTTP 400;
  - `resultType` is required;
  - `ListToolsResult` and `DiscoverResult` require `ttlMs` and `cacheScope`; for `"private"`, "Caches MUST NOT be
    shared across authorization contexts".

**Retrieved:** 2026-12-01T19:59Z–20:01Z
**Implication for the spec:** B1 F14 stands. Two additions: answer `server/discover`, and mark `tools/list` with
`cacheScope: "private"`, because the list depends on the key's scopes.

### F2 — Tool annotations verified; the JSON text block is a SHOULD

**Claim:**
- **Annotations.** `ToolAnnotations` has `title`, `readOnlyHint` (default false), `destructiveHint` (default true),
  `idempotentHint` (default false) and `openWorldHint` (default true).
- **Text block.** A tool returning structured content "SHOULD also return the serialized JSON in a TextContent block"
  for backwards compatibility. The specification's own array example (`list_users`) puts "Found 2 users: …" there
  instead.
- **Other rules on the tools page:**
  - input validation errors are tool execution errors (`isError`);
  - the tool set "MAY vary by the authorization presented";
  - servers "SHOULD return tools in a deterministic order";
  - servers MUST "Rate limit tool invocations" and "Sanitize tool outputs".

**Status:** VERIFIED (closes B1 F14's UNVERIFIED item)
**Evidence:** …/2026-07-28/schema (`ToolAnnotations`); …/2026-07-28/server/tools.
**Retrieved:** 2026-12-01T20:00Z
**Implication for the spec:** Set all four hints explicitly, since the defaults are the unsafe values. A compact text
block departs from a SHOULD, with precedent in the specification itself (D14).

### F3 — mcp 2.3.0 serves both protocol eras and fits C1's stack

**Claim:**
- **Versions.** mcp 2.3.0 (PyPI, 2026-10-02, Python ≥ 3.10) has `MODERN_PROTOCOL_VERSIONS = ("2026-07-28",)` plus the
  handshake revisions 2024-11-05 to 2025-11-25.
- **Routing.** `StreamableHTTPSessionManager` routes on the `MCP-Protocol-Version` header: a modern request goes to a
  single-exchange handler, and a handshake request is served statelessly when `stateless=True`.
- **Stack.** It installs cleanly beside FastAPI 0.165.0 (C1 D3).

**Status:** VERIFIED (installed and read)
**Evidence:**
- **PyPI (mcp):** six releases from 2.0.0 (2026-07-28) to 2.3.0 (2026-10-02). Dependencies include `starlette>=0.48.0`
  on 3.14, `pydantic>=2.12.0`, `jsonschema`, `sse-starlette`, `uvicorn` and `httpx2`.
- **PyPI (FastAPI 0.165.0):** requires `starlette>=1.6.0`. The resolved Starlette is 1.10.0, and `pip check` is clean.
- **Source read:** `mcp_types/version.py`; `mcp/server/streamable_http_manager.py` (`_handle_request`);
  `mcp/server/_streamable_http_modern.py`.

**Retrieved:** 2026-12-01T19:59Z (mcp); 20:25Z (FastAPI)
**Implication for the spec:** Pin `mcp==2.3.0` and `mcp-types==2.3.0`. Serving 2025-11-25 clients (REQ-B1-40) needs no
custom transport code. The 2.x line moves fast, so every upgrade goes through the conformance suite.

### F4 — A local smoke test confirms B1's transport rules

**Claim:** A low-level `Server` behind an API-key ASGI middleware, mounted statelessly, behaved as follows.

| Probe | Result |
|---|---|
| `server/discover` | 200, `supportedVersions ["2026-07-28"]`, with `instructions` and `serverInfo` |
| `tools/list` with `CacheHint(ttl_ms=300000, scope="private")` | 200, `"ttlMs":300000,"cacheScope":"private"`, tools in insertion order |
| `tools/call` | 200, `content` plus `structuredContent`; the handler read the principal from `ctx.request.state` |
| `Mcp-Name` ≠ the body's name; `Mcp-Method` missing | 400 `-32020` (both) |
| `MCP-Protocol-Version: 2099-01-01` | 400 `-32022`, `data.supported ["2026-07-28"]` |
| `Origin: https://evil.example` | 403 |
| No key; a key in the query string | 401 with `WWW-Authenticate: Bearer realm="episteme-search"` (middleware); 400 |
| GET or DELETE with the 2026-07-28 header | 405 |
| Legacy `initialize` (2025-11-25), then `tools/call` | 200 (SSE); the handler saw 2025-11-25; no session id |
| In FastAPI, `Route("/v1/mcp", methods=["POST"])` | POST 200; GET and DELETE 405 in both eras; a 20 KB body 413 (`max_request_body_size=16384`) |
| `subscriptions/listen` with no handler | 404 `-32601` in 0.05 s |

**Status:** VERIFIED (measured)
**Evidence:** scratch scripts running uvicorn on loopback, probed with urllib.
**Retrieved:** 2026-12-01T20:02Z–20:27Z
**Implication for the spec:** D11's mounting recipe.

### F5 — What the SDK leaves to the application

**Claim:** The low-level API leaves five things to the application:
1. It does not validate arguments: an undeclared property reached the handler.
2. An unknown tool must be raised as `MCPError(INVALID_PARAMS)`, or it becomes `-32603`.
3. `get_tool_input_schema` drives only the `Mcp-Param-*` header checks.
4. In stateless mode a GET **without** a version header takes the legacy path and holds an SSE stream open (timed out
   at 4 s).
5. The default body limit is 4 MiB, and DNS-rebinding protection is off unless configured for a non-loopback host.

**Status:** VERIFIED (measured; source read: `_streamable_http_modern.py`, `transport_security.py`,
`lowlevel/server.py`)
**Evidence:** smoke-test outputs as listed.
**Retrieved:** 2026-12-01T20:02Z–20:05Z
**Implication for the spec:**
- The façade validates arguments with `jsonschema` (Draft 2020-12, already an SDK dependency) and raises `-32602`.
- The route accepts POST only.
- Body size and the host and origin allow-lists are configured explicitly.

### F6 — Progress, keep-alive and cancellation work in the stateless path

**Claim:**
- **Progress.** `ctx.session.report_progress` with a client `progressToken` commits the response to SSE and emits
  `notifications/progress`: three events plus the result in 0.66 s.
- **Keep-alive.** A handler silent for more than 15 s also commits to SSE, for keep-alive pings
  (`_SSE_PING_INTERVAL = 15.0`).
- **Cancellation.** Closing the client socket at 0.8 s into a 5 s handler raised `CancelledError` in the handler.

**Status:** VERIFIED (measured)
**Evidence:** scratch scripts.
**Retrieved:** 2026-12-01T20:04Z–20:06Z
**Implication for the spec:** `ask_news` gets cancellation and edge keep-alive with no custom code. The 15 s ping
matches D1 D8, and a disconnect aborts the Claude call as REST Ask does (B1 D6).

### F7 — Token footprint: serialized `/v1` JSON costs three times the compact text

**Claim:** A 10-hit `search_news` page built to B1's `SearchHit`, from real US-article metadata, costs the following
(mean, with p95 in brackets, over 40 pages):

| What the model sees | Bytes (no summaries) | Proxy tokens (no summaries) | Proxy tokens (30% cached summaries) |
|---|---|---|---|
| A. B1 §11 as written: serialized JSON in `content` only | 10,469 | **3,715** (3,836) | 4,361 (4,929) |
| B. A, plus `structuredContent` forwarded | 21,705 | 7,762 (8,001) | 9,055 (10,191) |
| C. Episteme-r2's rendering: JSON with top-level provenance, twice, plus `resource_link`s | 24,253 | 8,817 (9,056) | 10,116 (11,253) |
| **D. Compact text in `content` only** | **3,447** | **1,236** (1,308) | **1,518** (1,729) |
| E. D, plus `structuredContent` forwarded | 14,683 | 5,282 (5,461) | 6,211 (6,991) |

**Status:** VERIFIED (measured; tokens by proxy)
**Evidence:**
- **Metadata.** Title, site name, authors, section and publication time were re-extracted at A1's WARC offsets for 300
  US articles (A1's files of 24 and 29 November). Median title 76 characters, median URL 102; authors on 91%.
- **Synthetic parts.** Ids and cursors are synthetic in B1's formats. 11% of hits carry syndication (A1 F10) and 7%
  `ai_input = deny`. Cached summaries are 85 synthetic words.
- **Tokens.** tiktoken `o200k_base`; `cl100k_base` agreed within 1%. Claude's tokenizer is not available offline, so
  the ratios are the robust result.
- **Per hit.** One hit is 842 bytes and 301 tokens, of which `provenance` is 79 (26%).

**Retrieved:** 2026-12-01T20:06Z
**Implication for the spec:** The fold item is settled by D14. A host that passes only `content` sees 3.0× fewer
tokens; one that also passes `structuredContent` sees 32% fewer.

### F8 — `tools/list` is dominated by output schemas

**Claim:** D13's nine tools, with B1's input schemas and output schemas derived from the response schemas
(descriptions and `x-episteme-*` stripped), cost:

| Variant | Bytes | Proxy tokens |
|---|---|---|
| With full output schemas | 24,563 | 5,891 |
| With shallow output schemas (top-level properties only) | 7,253 | 1,732 |
| Without output schemas | 5,004 | 1,166 |

`search_news` alone costs 1,118 tokens, of which its output schema is 873.
**Status:** VERIFIED (measured; tokens by proxy)
**Evidence:** a scratch script building the descriptors.
**Retrieved:** 2026-12-01T20:07Z
**Implication for the spec:** Whether hosts put `outputSchema` into model context could not be observed here
(UNVERIFIED). D13 keeps the full schemas, as REQ-B1-39 requires, and names a trigger for shallow ones.

### F9 — Episteme-r2's watchlist and alert conventions

**Claim:**
- **Secret.** `secretFor(alertId) = V1Hmac.sign(webhookMasterKey, "webhook:" + alertId)`: lowercase hex, revealed
  once, never stored.
- **Signature.** The header is `t=<unix>,v1=<hex HMAC-SHA256(secret bytes, "<t>.<body>")>`, verified in constant time.
- **URL check.** At subscription time a URL must be https with no user info. `blockedHost` refuses `localhost`,
  `*.localhost`, `*.local`, `*.internal` and non-canonical numeric IPv4 (a numeric or `0x` last label), plus private,
  CGNAT, multicast, ULA, IPv4-mapped or -compatible and NAT64 literals.
- **Listable gate.** An alert fires only if its subject is listable for the org ("an alert is never a side channel").
- **Dedup key.** `I17:<alert_id>:<change_seq>`.
- **Transport not built.** Transport and retry belong to P4 and do not exist yet: DEF-I17-3 is OPEN, including the DNS
  re-check at send time.
- **Default retry policy.** `RetryPolicy.Default` is 5 attempts, exponential from 60 s up to a 30 min cap, honouring
  `Retry-After`.

**Status:** VERIFIED (read at `e1a536ed`)
**Evidence:**
- `src/main/scala/com/episteme/api/v1/V1ProductServices.scala` (`V1Hmac`, `V1AlertService`, `blockedHost`);
- `…/api/v1/model/Operational.scala` (`WatchScopeKind.SavedSearch`);
- `src/main/scala/com/episteme/workflow/WorkflowTaskModel.scala`;
- `docs/tickets/DEFERRALS.md`.

**Retrieved:** 2026-12-01T19:50Z
**Implication for the spec:**
- **Copied:** the signature, the derived never-stored secret, the listable gate and the host denylist.
- **Changed:** the secret takes B1's `whs_` form and binds a version, so rotation works (D6).
- **The retry ladder is new.** Episteme's generic default gives up within an hour (D7).

### F10 — Episteme-r2's MCP rendering puts the full JSON in the text block

**Claim:** Episteme-r2 speaks protocol 2025-06-18 (and 2025-03-26). Its `callTool`:
- puts the serialized structured JSON in `content`, plus one `resource_link` per listed node;
- adds a top-level `provenance` to `structuredContent`;
- marks a refusal `isError` unless it is `low_confidence_partial`.

**Status:** VERIFIED (read at `e1a536ed`)
**Evidence:** `src/main/scala/com/episteme/api/v1/V1Mcp.scala` (`ProtocolVersion`, `McpTool.descriptor`, `structured`,
`callTool`).
**Retrieved:** 2026-12-01T19:52Z
**Implication for the spec:** This is F7's variant C, the heaviest. D14 departs from it on purpose; tool names stay
disjoint (REQ-B1-43).

### F11 — `ipaddress.is_global` is not a sufficient SSRF test

**Claim:** On Python 3.14.8, `is_global` is True for addresses that must be refused:

| Address | Why it must be refused |
|---|---|
| `224.0.0.1`, `ff02::1` | multicast |
| `::ffff:8.8.8.8` | IPv4-mapped |
| `::127.0.0.1` | IPv4-compatible; reaches loopback |
| `64:ff9b::7f00:1` | NAT64 to 127.0.0.1 |

It is correctly False for loopback, RFC 1918, `169.254.169.254`, CGNAT, `0.0.0.0`, `198.18/15`, `::1`, link-local,
ULA, `::ffff:127.0.0.1`, 6to4 (`2002::/16`), Teredo (`2001::/32`) and documentation ranges. `is_reserved` is True for
`::127.0.0.1` and `64:ff9b::7f00:1`.
**Status:** VERIFIED (measured; 33 addresses)
**Evidence:** a scratch script printing `is_global`, `is_private`, `is_reserved`, `is_multicast` and `ipv4_mapped`.
**Retrieved:** 2026-12-01T20:08Z
**Implication for the spec:** D8's `allowed(ip)` denies multicast, reserved, mapped, NAT64, 6to4 and Teredo addresses
explicitly. REQ-C5-14 pins the table.

### F12 — Pinning the resolved IP keeps TLS checked on the hostname; GCE metadata needs a header

**Claim:**
- **Pinning.** httpx posting to `https://<IP>:<port>/` with `Host: <hostname>` and the request extension
  `sni_hostname=<hostname>` verifies the certificate against the hostname:
  - a certificate for `hooks.test` passed;
  - SNI `evil.test` failed with "Hostname mismatch";
  - a 302 to `http://169.254.169.254/` came back unfollowed (`follow_redirects=False`).
- **GCE metadata.** The metadata server "denies your request" without `Metadata-Flavor: Google`, and rejects any
  request carrying `X-Forwarded-For`.

**Status:** VERIFIED (measured; read)
**Evidence:**
- **Pinning:** a local TLS server with a trustme CA; httpx 0.29.0, httpcore 1.0.9.
- **Metadata:** https://docs.cloud.google.com/compute/docs/metadata/querying-metadata (addresses
  `metadata.google.internal`, `169.254.169.254`, and `fd20:ce::254` on IPv6-only instances).

**Retrieved:** 2026-12-01T20:10Z–20:11Z
**Implication for the spec:** D8 resolves once, validates, and connects to the validated IP, so DNS rebinding has no
second lookup to exploit. Defence in depth comes from D1's `DOCKER-USER` drop and a client that never sends
caller-controlled headers.

### F13 — Evaluating all monitors against new documents costs about 2.5 µs a pair

**Claim:** One statement crossing all monitors with a window of new documents costs per pair a `tsvector @@ tsquery`
test plus a `halfvec(1024)` cosine, and scales linearly:

| Mode | Monitors | New documents: 128 / 1,000 / 1,923 (seconds) | µs per pair |
|---|---|---|---|
| hybrid | 1,000 | 0.368 / 2.221 / 4.522 | 2.22–2.88 |
| hybrid | 3,000 | 1.024 / 6.967 / 15.061 | 2.32–2.67 |
| lexical | 1,000 | 0.216 / 1.734 / 3.803 | 1.69–1.98 |
| lexical | 3,000 | 0.629 / 5.607 / 11.169 | 1.64–1.94 |

- **Writes.** Evaluation plus writing 3,897 matches and the cursor (1,000 × 1,000) took 2.516 s, so the writes cost
  about 0.3 s.
- **Dry run.** One monitor over 11,538 documents (a day) took 0.049 s.

**Status:** VERIFIED (measured)
**Evidence:**
- **Setup:** a local `pgvector/pgvector:0.8.7-pg18-trixie` container (PostgreSQL 18.7) capped at 2 CPUs and 6 GB, with
  `work_mem=64MB`, `jit=off` and one parallel worker; best of three runs.
- **Documents:** 1,923 real US articles (A1's files of 29 and 30 November, trafilatura 2.0.0), with `tsv` and
  `tsv_head` built per C2 section 5, replicated six times for the day-scale dry run.
- **Vectors:** random unit `halfvec(1024)`s, with no Voyage call. The cosine runs for every pair, so its cost is real.
  No random pair reached θ = 0.6, so the hybrid match counts are the head test's alone.

**Retrieved:** 2026-12-01T20:19Z–20:23Z
**Implication for the spec:** 1,000 monitors × 11,800 documents a day is 26–34 CPU-s measured, ≤ 70 s with C2's ×2 VM
derate. No index or job per monitor is needed (C1 open question 7). D2 caps a transaction at 250,000 pairs (≈ 0.6 s).

### F14 — Full-body lexical monitors are noisy; head matching is about five times quieter

**Claim:** Over 1,195 distinct queries (30 hand-written plus 1,165 title bigrams from A1's 24 November file), matched
against the 1,923 articles of F13:

| Predicate | Any match | Mean per 1,000 documents | p50 | p90 | p99 | Max | Mean per day (× 11.8) |
|---|---|---|---|---|---|---|---|
| Full body: `tsv @@ q` | 77.3% | 19.3 | 3.1 | 51.2 | 266 | 513 | ≈ 227 |
| Head: `tsv_head @@ q` | 46.8% | 3.9 | 0 | 8.3 | 64.5 | 213 | ≈ 46 |

Hand-written queries, full body against head: "Black Friday" 78 / 34; "school board" 43 / 0; "government shutdown"
15 / 15; "farm bill" 11 / 0; "wildfire" 16 / 11.
**Status:** VERIFIED (measured; the queries are a stand-in)
**Evidence:** the F13 container, `websearch_to_tsquery('english', q)`; the day factor is C3 F2's 11,800 documents.
**Retrieved:** 2026-12-01T20:22Z
**Implication for the spec:** The hybrid lexical leg uses the head vector (D1). Body-only mentions rely on the
semantic leg, which D3 measures. `lexical` mode keeps full-body semantics under D3's caps.

## 3. Monitor decisions

### D1 — The match rule

**Decision:** Document *d* matches monitor *m* when all of these hold:
1. *d* is listable (C1 `listable_documents`; C2's flag), with a window date within 30 days (C1 D14);
2. `d.ingest_seq > m.watch_from`, the clock at create, resume or query change;
3. *d* passes `sources` and `exclude_sources` (C2 D5; no `sections`, C2 D12);
4. the mode's predicate holds:

| `retrieval` | Predicate | `score` | `match_basis` |
|---|---|---|---|
| `lexical` | `search_text.tsv @@ m.query_tsq` | cosine if both vectors exist, else null | `lexical` |
| `semantic` | `cos(doc_embeddings.emb, m.query_embedding) ≥ θ_space` | cosine | `semantic` |
| `hybrid` (default) | `search_text.tsv_head @@ m.query_tsq` **or** cosine ≥ θ_space | cosine, else null | `lexical`, `semantic` or `both` |

- **`query_tsq`** = `websearch_to_tsquery('english', q)`, stored at write time (REQ-C2-03).
- **An empty `tsquery`** is refused for `lexical`; for `hybrid` it is allowed only while the semantic leg is on.
- **`query_embedding`** is `voyage-4-lite` with `input_type=query`, in the active space, computed once per create or
  query change.
- **A document without a vector** (C1 D7's lexical-only sweep) matches lexically only. Its vector's later
  `ingest_seq` bump re-evaluates it, and the seen-set stops a second match.
- **θ_space** is configuration on `embedding_spaces`:
  - **Calibration:** on D3's golden queries over one day of window documents, take each query's cosine at which it would
    make 5 semantic-only matches a day; θ is the median.
  - **Check:** D3 judges 100 semantic-only matches at θ; below 0.7 precision, raise θ in 0.02 steps.
  - **Gate:** while θ is unset (Voyage needs Q-41's prerequisite), the semantic leg is off. `semantic` monitors are
    refused (400), and `hybrid` matches on the head alone with the `retrieval-degraded` notice.
  - **A new space** needs a new θ.

**Alternatives rejected:** full-body lexical in `hybrid` (about 5× the matches, mostly passing mentions, F14); the
ranked search pipeline per monitor (it ranks rather than deciding membership, and calls Voyage per evaluation); a
guessed θ (Voyage cosines are unmeasured, C2 open question 6).

**Why:** F13, F14, C2 D3 and D12, REQ-A3-18.
**Revisit when:** D3 measures hybrid recall below 0.7 on body-only topics. Then add `tsv @@ q AND cos ≥ θ_low`.

### D2 — Evaluation: one global sweep over ingest-clock windows

**Decision:**
- **Schedule.** The job `monitors_eval:<minute>` runs every 60 s (C1 D11) in the `monitors` slot (C1 D3) and loops
  until it catches up.
- **Monitors evaluated:** `active`, and `suspended` with reason `webhook_failing` (B1 WH-1: matches keep accruing). Not
  `paused`, and not suspended with reason `account_suspended`.
- **One transaction per window**, `REPEATABLE READ` read-write, after the job fence:
  1. `hi` = `ingest_clock.seq`, capped at `lo + max(32, ⌊250,000 ÷ evaluated monitors⌋)`, where `lo` is
     `instance_state.monitor_eval_through`;
  2. cross the new documents in `(lo, hi]` with the evaluated monitors (D1), then collapse and cap (D3);
  3. insert matches: `match_id` per C1 D5, **`match_seq` = the document's `ingest_seq`**, `score`, `match_basis`,
     `syn_group_id`; `ON CONFLICT (monitor_id, document_id) DO NOTHING`;
  4. update the counters of matching monitors;
  5. set `monitor_eval_through = hi` and `monitor_eval_at`;
  6. commit.
- **After the loop,** D5's outbox step runs in one fenced transaction.
- **Why `match_seq` = `ingest_seq` is safe.** It is monotonic per monitor and in commit order: C1 D6 guarantees no
  later commit takes a value ≤ `hi`, and the evaluator is single and fenced. A poller never sees a gap fill in later,
  and no per-monitor counter is needed.

```sql
-- core of one window (C2 retrieval tables joined to C1 documents; names reconcile in O1)
SELECT m.monitor_id, n.document_id, n.ingest_seq, n.syn_group_id,
       CASE WHEN n.emb IS NULL OR m.query_embedding IS NULL THEN NULL
            ELSE (1 - (n.emb <=> m.query_embedding))::real END AS cos,
       (CASE m.retrieval WHEN 'lexical' THEN n.tsv WHEN 'hybrid' THEN n.tsv_head END) @@ m.query_tsq AS lex
FROM evaluated_monitors m CROSS JOIN new_window n             -- new_window: MATERIALIZED, ≤ window rows
WHERE n.ingest_seq > m.watch_from
  AND (cardinality(m.sources) = 0 OR n.outlet_id = ANY (m.sources))
  AND NOT (n.outlet_id = ANY (m.exclude_sources));
-- keep rows where lex, or (retrieval <> 'lexical' AND θ is set AND cos >= θ)
```

**Alternatives rejected:** a job per monitor per batch (`jobs` scales with monitors × batches); a trigger in the
publish transaction (monitor cost on ingest); a per-monitor cursor written every window (about 1,000 updates a window);
reverse-indexing saved queries (Postgres cannot index "which `tsquery` matches this document", and the cross join costs
2.5 µs a pair).

**Why:** C1 D6, D11 and open question 7; REQ-A3-18; F13.
**Revisit when:** evaluated pairs exceed about 250 M a day (about 21,000 monitors). Then prefilter on C2's binary codes.

### D3 — Noise control: collapse, a daily cap and a dry run

**Decision:**
- **Collapse.** `query.collapse_syndicated` (default true; additive, as on EP-01) keeps one match per (monitor,
  `syn_group_id`) within retention: the first member by `ingest_seq`, then `document_id`. A group already matched is
  skipped. The card's `copy_count` reports the copies at send time.
- **Daily cap.** At most **200 matches per monitor per UTC day** (configurable), in arrival order. The rest are counted
  in `day_matches_dropped` and reported by the notice `monitor-match-cap-reached` (`{day, dropped}`) on EP-13 and the
  next delivery.
- **Dry run.** EP-08, and EP-11 with a new `query`, run D1 over the last 24 h of listable documents (0.05 s, F13).
  - Above 200: 400 `invalid-request` with `invalid_params[{name: "query.q", reason: "too broad: N matches in the last
    24 hours; the limit is 200 a day"}]`.
  - Otherwise: the notice `monitor-preview` with `{matched_last_24h}`.

**Alternatives rejected:** no cap (a "the" monitor stores 11,800 rows a day); a silent cap (missed matches look like
quiet news); collapse off by default (11% of US documents are copies, A1 F10, so one AP story fills 20 matches).

**Why:** F14 (200 a day is 16.9 per 1,000 documents, above the head p90 of 8.3); C2 D6; §6.
**Revisit when:** more than 10% of creates are refused as too broad, or match storage passes 2 GB.

### D4 — Lifecycle and states

| Event | Effect |
|---|---|
| Create (EP-08) | URL guard (D8), embed `q`, dry run, `watch_from` = clock, `active` |
| Query change (EP-11) | re-embed, dry run, `watch_from` = clock; existing matches kept |
| Pause, then resume | not evaluated while paused; on resume `watch_from` = clock (no backfill) |
| 72 h of webhook failure, or a 410 (D7) | `suspended`, reason `webhook_failing`; still evaluated; pending deliveries `cancelled`; console banner (C6 D8) |
| Re-activate (EP-11 `status: active`, or a new `webhook_url`) | a synchronous signed `monitor.ping` (10 s). On 2xx: `active`, `outbox_through` = the newest `match_seq`, and the ping carries the last delivered `resume_after` for a backfill through EP-13. Otherwise 400 with the reason. |
| Account suspended, then unsuspended (C6 D13) | `suspended`, reason `account_suspended`: not evaluated, no deliveries. Unsuspension restores `active` with `watch_from` = clock. |
| Delete, or account deletion | matches and deliveries cascade (REQ-B2-29) |
| Embedding-space switch | the migration job re-embeds every `q` first (≈ 25 tokens each) |

**Why:** B1 EP-11, WH-1 and REQ-B1-44; C6 D13; C1 D10.
**Revisit when:** users ask for a backfill on resume (an optional `backfill_hours` of 24 or less).

### D5 — Delivery: outbox, one in flight per monitor, payload at send time

**Decision:**
- **Outbox step.** After each sweep, for each `active` webhook monitor with matches above `monitors.outbox_through`,
  insert `webhook_deliveries` rows of ≤ 25 consecutive `match_seq` values, then advance `outbox_through`. This gives at
  most one delivery per sweep per monitor, except bursts.
- **Claim:** C1 D11's pattern on its own table. The `deliveries` slots claim only the oldest open row of each monitor:

```sql
UPDATE webhook_deliveries SET state='delivering', attempts=attempts+1, last_attempt_at=now(),
       next_attempt_at=now()+interval '60 seconds'               -- the lease while delivering
WHERE delivery_id = (
  SELECT d.delivery_id FROM webhook_deliveries d JOIN monitors m USING (monitor_id)
  WHERE d.state='pending' AND d.next_attempt_at <= now() AND m.status='active'
    AND NOT EXISTS (SELECT 1 FROM webhook_deliveries e WHERE e.monitor_id=d.monitor_id
                    AND e.state IN ('pending','delivering') AND e.first_match_seq < d.first_match_seq)
  ORDER BY d.next_attempt_at FOR UPDATE OF d SKIP LOCKED LIMIT 1)
RETURNING delivery_id, monitor_id, first_match_seq, last_match_seq, attempts;
```

  A reaper returns expired `delivering` rows to `pending`. Each outcome commits with the monitor's counters.
- **Payload.** `{type: "monitor.matches", delivery_id, monitor_id, created_at, matches: [MonitorMatch], resume_after,
  notices}`.
  - It is built at each attempt from `monitor_matches` ⨝ listable documents, through B2's single projection
    (REQ-B2-01).
  - Removed documents drop out (REQ-B2-19); if none remain, the row becomes `cancelled`.
  - `delivery_id` is stable across attempts.
  - It never contains `query.q` or `name` (REQ-B2-27).
- **Headers:** `Content-Type: application/json`, `User-Agent: episteme-search-webhooks/1
  (+https://search.episteme.live/docs/webhooks)`, `Episteme-Event` (`monitor.matches` or `monitor.ping`),
  `Episteme-Delivery-Id` and `Episteme-Signature`. Nothing else: no cookies, nothing caller-controlled.
- **Size.** About 0.85 KB per match (F7) plus 0.6 KB of envelope; at most about 22 KB.

**Alternatives rejected:** parallel deliveries (they reorder matches and hammer a failing receiver); payload snapshots
at match time (they would deliver removed documents); deliveries as `jobs` rows (a second queue for one outbox).

**Why:** B1 WH-1, C1 D11, B2 D7, F9's listable gate.
**Revisit when:** deliveries exceed about 100,000 a day.

### D6 — Signature and secrets

**Decision:**
- **Secret.** `secret = "whs_" ‖ base64url_nopad(HMAC-SHA256(master, "whs:" ‖ monitor_id ‖ ":" ‖ secret_version))`:
  47 characters, never stored (C1). The master key lives in `es-app-keys` (D1).
- **Signature.** `Episteme-Signature: t=<unix>,v1=<lowercase hex HMAC-SHA256(key, "<t>.<raw body>")>`, where the key is
  the UTF-8 bytes of the whole secret string (Episteme, F9).
- **Rotation.** EP-14 bumps `secret_version` and sets `prev_secret_valid_until = now() + 24 h`. Until then the header
  carries two `v1=` entries, new first.
- **Receivers** SHOULD reject a `t` more than 300 s off their clock and compare in constant time.
- **Master leak** (D1 RB-6):
  1. Install a new master; the old one is not kept, so every secret changes.
  2. Every webhook monitor becomes `suspended` with reason `secret_reset_required`.
  3. The owner calls EP-14, which returns the new secret and re-activates the monitor.
- **Test vector:**
  - Inputs: master = 32 zero bytes; `monitor_id = mon_01a23267-e780-7a59-a3ff-0238e38acf3f`.
  - Secrets: version 1 → `whs_qev50AUqFPvb9yZPZn90wvwS-NCIk2ye6_EKsp06J14`; version 2 →
    `whs_yj88R5IGh5CeF44OmZxujStM3Tum2LOl6rP1wZ8Rkdo`.
  - Message: `t = 1796142120` (2026-12-01T16:22:00Z) with the 192-byte body
    `{"type":"monitor.ping","delivery_id":"dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87","monitor_id":"mon_01a23267-e780-7a59-a3ff-0238e38acf3f","created_at":"2026-12-01T16:22:00Z","resume_after":null}`.
  - `v1`: version 1 → `4f19ad0a5b136ae170491274db6e9dba1f919a2449d1bb521e311fdd12f516b3`; version 2 →
    `91064a00bf18668eeee8ec1e19524c0d631134244519dde8f423ddabcaf25fa8`.

**Alternatives rejected:** Episteme's unversioned hex secret (it cannot rotate per monitor); stored random secrets
(exposed by a database leak); a key id per monitor (the master changes only after a leak, when every secret resets
anyway).

**Why:** B1 EP-14 and WH-1, C1, D1, F9.
**Revisit when:** scheduled master rotation becomes policy. Then add a `secret_kid` column.

### D7 — Retry schedule and suspension

**Decision:**

| Attempt | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| Delay before it | 0 | 1 min | 10 min | 1 h | 4 h | 16 h |

- **Jitter and `Retry-After`.** Each delay gets ±20% jitter, for about 21 h in total. On a 429 or 503, the delay is
  max(the ladder, `Retry-After`), capped at 24 h.
- **What fails.** Anything but a 2xx within the timeouts (connect 5 s, total 10 s): TLS and connection errors, 3xx
  (never followed), 4xx, 5xx and `ssrf_refused`.
- **Dropped.** After attempt 6 the delivery is `dropped`; its matches stay pollable for 30 days.
- **Failure state.** `failing_since` is set at the first failure after a success and cleared by any 2xx.
  `last_failure_reason` holds a fixed code (`timeout`, `connect`, `tls`, `redirect`, `http_<status>`, `ssrf_refused`),
  never a body.
- **Suspension:** after `now − failing_since ≥ 72 h` with at least 6 failed attempts, or at once on a 410. A dead
  receiver gets at most about 20 attempts before suspension.

**Alternatives rejected:** Episteme's generic retry default (it gives up within an hour, F9); never retrying a 4xx (it
loses a receiver fixed the same day); a threshold under 72 h (receivers down over a weekend come back suspended).

**Why:** B1 WH-1 (at most 6 attempts over about 24 h; 72 h assumed, confirmed here).
**Revisit when:** dropped deliveries exceed 5% in a month.

### D8 — The SSRF guard

**Decision:**
- **Static rules**, at EP-08, at EP-11 and before every attempt:

| Rule | Reason code |
|---|---|
| `https`; no user info; no fragment; ≤ 2,048 characters | `scheme`, `userinfo`, `length` |
| Port absent, 443, or 1024–65535 | `port` |
| DNS name: IDNA A-labels, lowercase, trailing dot removed, at least two labels | `host_syntax` |
| Not an IP literal; no all-numeric or `0x` last label (WHATWG would parse it as IPv4, F9) | `ip_literal` |
| Not `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.home.arpa`, `episteme.live` or `*.episteme.live` | `host_not_allowed` |

- **At send:**
  1. Resolve A and AAAA with a 2 s timeout. Refuse if there is no address, or if **any** address fails `allowed(ip)`:
     `is_global`, not `is_multicast`, not `is_reserved`, and for IPv6 `ipv4_mapped is None` and outside `::/96`,
     `64:ff9b::/96`, `64:ff9b:1::/48`, `2002::/16` and `2001::/32` (F11).
  2. Connect to the first allowed IPv4 address (the VM has no IPv6, D1 D5), with `sni_hostname` and `Host` set to the
     host and the system CA bundle (F12).
  3. Use httpx with `trust_env=False`, `follow_redirects=False`, HTTP/1.1, no connection reuse across deliveries, and
     the body read up to 64 KiB, then discarded.
  4. A refusal at send sends nothing and counts as `ssrf_refused` (D7).
- **At creation** resolution also runs, so the caller learns early. The 400 names the reason code, never the address.
- **Defence in depth:** D1 drops container traffic to `169.254.169.254`, and the client never sends `Metadata-Flavor`
  (F12).

**Alternatives rejected:** checking only at creation (Episteme's deferred gap, DEF-I17-3); validating, then letting
the library resolve again (DNS rebinding exploits the second lookup); an egress proxy (D1 D5 enforces the allow-list in
the clients).

**Why:** B1 EP-08 and WH-1, REQ-A3-19, D1 D5, F9, F11, F12.
**Revisit when:** a second arbitrary-host client appears. Then move the guard into a shared client.

### D9 — Polling

**Decision:**
- **Cursor.** Opaque: base64url of `{v, monitor_id, match_seq, issued_at}` with an HMAC tag under a server key.
  Anything else is `invalid-cursor`.
- **A page** holds matches with `match_seq` above the cursor, in ascending order, with removed documents hidden
  (REQ-B1-20). `first` is ≤ 100 in REST and ≤ 25 in MCP.
- **`resume_after`** is `end_cursor` when the page has items. Otherwise it is the cursor at
  `max(given, monitor_eval_through)`. Every future match has a larger `match_seq` (D2), so neither rule skips one.
- **Retention.** A cursor whose `issued_at` is over 30 days old is `invalid-cursor`. Matches purge at 30 days (C1 D14),
  so a younger cursor never points past purged rows.
- **Cadence.** The docs recommend polling at most once every 60 s (the sweep period). Polls count against `read_daily`.

**Why:** B1 EP-13, REQ-B1-31, C1 D14.
**Revisit when:** polling exceeds 50% of `read_daily` across accounts. Then add a `poll_after_seconds` hint.

### D10 — Monitor limits and the placeholders

| Limit | Value | Where | Refusal | Evidence |
|---|---|---|---|---|
| `monitors_active` per account | 3 (B1, kept) | EP-08, activation | 403 `resource-limit-reached` | assumed; D2 confirms |
| `monitors_global` (active, all accounts) | 5,000 | EP-08, activation | 403 `resource-limit-reached` (`limit: "monitors_global"`) | derived: ≤ 6 VM-min a day (F13) |
| Matches per monitor per UTC day | 200 | sweep | dropped, with a notice | derived (F14) |
| Dry run over the last 24 h | ≤ 200 | EP-08, EP-11 | 400 `invalid-request` | measured: 0.05 s |
| **Match retention** | **30 days** (B1 placeholder confirmed) | C1 D14 purge | `invalid-cursor` | derived (§6) |
| Matches per delivery; in flight | ≤ 25; 1 per monitor, 4 worker slots | outbox, sender | — | B1; C1 D3 |
| **Secret overlap** | **24 h** (confirmed) | EP-14 | — | B1 |
| **Suspension** | **72 h** of failure, or a 410 (confirmed) | D7 | `suspended` | B1 |
| Delivery timeouts | connect 5 s, total 10 s, body ≤ 64 KiB | sender | failure | B1 |
| Writes, polls | `read_daily`, `rate_minute` (C6) | admission | 429 | B1 §9 |

## 4. MCP decisions

### D11 — Revision, transport, routing and the SDK

**Decision:**
- **Pins.** `mcp==2.3.0` and `mcp-types==2.3.0`, using the **low-level `Server`**. Its tools are generated from C6's
  endpoint registry (REQ-B1-01).
- **Session manager:**
  - `StreamableHTTPSessionManager(app, stateless=True, json_response=False, max_request_body_size=16384,
    security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=True,
    allowed_hosts=["search.episteme.live"], allowed_origins=["https://search.episteme.live"]))`;
  - registered as `Route("/v1/mcp", endpoint=StreamableHTTPASGIApp(sm), methods=["POST"])` in the FastAPI app;
  - with `sm.run()` in the app's lifespan.
- **Behaviour** (F4):
  - exactly `POST /v1/mcp`;
  - GET and DELETE answer 405 in both eras, as a Problem with `Allow: POST`;
  - an absent `Origin` (non-browser clients) is allowed.
- **Revisions.** 2026-07-28 is native. 2025-11-25 and the earlier handshake revisions are served statelessly by the SDK
  (REQ-B1-40).
- **Server identity.**
  - `Server(name="episteme-search", version=<dated API version>, instructions=<B1 §11 text>)`;
  - `tools/list` has `CacheHint(ttl_ms=300000, scope="private")`;
  - `listChanged = false`;
  - no `subscriptions/listen` handler (F4).

**Alternatives rejected:** the SDK's decorator server (a second source of tool definitions); hand-written JSON-RPC
(the SDK already does header validation, version negotiation, SSE and cancellation, F4–F6); stateful sessions (removed
in 2026-07-28, and they need a store); porting Episteme's Scala server (two revisions old, F10).

**Why:** F1, F3–F6, B1 D10, C1 D3.
**Revisit when:** a new revision becomes current, or the SDK drops the handshake era.

### D12 — Authentication

**Decision:**
- **Order.** C6 D7 steps 1–7 run as ASGI middleware before the SDK: size and method; no credential in the URL (a live
  key there is revoked, C6 D5); per-IP throttles; `Authorization: Bearer esk_…`; the key and account lookup; account
  suspension; then scope, checked per tool.
- **Principal.** It goes on `scope["state"]` (F4).
- **Failures.** A bad or missing key is HTTP 401 with `WWW-Authenticate: Bearer realm="episteme-search"` and a Problem
  body. A suspended account is 403 `account-suspended`.
- **No OAuth.** No `/.well-known/oauth-protected-resource` is published, so clients are not invited into flows that do
  not exist. OAuth 2.1 stays a graduation item; C6's GitHub identity is its planned backing.

**Why:** Q-36, B1 D10 and REQ-B1-42, C6 D5 and D7.
**Revisit when:** a target host can only connect with OAuth (the Q-36 graduation).

### D13 — The tool catalog

Each tool is a façade over one `/v1` call through the shared engine: same scope, quota, ledger row (`surface = mcp`),
notices and K4 classes (REQ-B1-38). This amends B1 §11: `sections[]` is removed (C2 D12), `limit` is 1–25 with default
10 on every list tool, and the two monitor tools move from MAY to SHOULD.

| Tool | Endpoint | Scope | readOnly / destructive / idempotent / openWorld | Level |
|---|---|---|---|---|
| `search_news` | EP-01 | `read:documents` | true / false / true / false | MUST |
| `get_document` | EP-02, or EP-03 by `url` (`oneOf` with `required`, F2's composition rule) | `read:documents` | true / false / true / false | MUST |
| `find_similar_documents` | EP-04 | `read:documents` | true / false / true / false | MUST |
| `summarize_document` | EP-05 | `summarize:documents` | true / false / true / false | MUST |
| `ask_news` | EP-06 (JSON) | `ask:query` | true / false / false / false | MUST |
| `list_sources` | EP-07 | `read:documents` | true / false / true / false | MUST |
| `get_usage` | EP-15 | `read:usage` | true / false / true / false | SHOULD |
| `list_monitors` | EP-09 | `read:monitors` | true / false / true / false | SHOULD |
| `list_monitor_matches` | EP-13 | `read:monitors` | true / false / true / false | SHOULD |

- **Monitor writes** stay in REST (B1 D16, confirmed).
- **Descriptions** are at most 300 characters. They state the coverage caveat ("US outlets in Common Crawl's news crawl;
  see list_sources") and the quota spent. The two LLM tools carry B2 D13's accuracy notice (REQ-B2-33).
- **`outputSchema`** is the OpenAPI response schema, stripped of `x-episteme-*` and descriptions (F8).
- **Resources.** B1's template `episteme://v1/documents/{document_id}` stays. List results carry no `resource_link`,
  because the ids are already in the text.

**Why:** B1 D10, D16 and §11; C2 D12; F2; F8.
**Revisit when:** a target host is found to put `outputSchema` into model context (switch to shallow schemas, 1,732
tokens), or users ask for monitor writes (a `poll`-only `create_monitor` first).

### D14 — Rendering: compact text in `content`, the `/v1` body in `structuredContent` (fold item)

**Decision:**
- **`structuredContent`** is exactly the `/v1` body, so REQ-B1-38's parity test holds.
- **`content`** is one deterministic text block rendered from the same projected objects:

```
{n} of {total_results} results (ranks {a}–{b}), {served retrieval}, index fresh to {ingested_through, minute}Z.
{rank}. {title}
   {source.name} ({source.domain}) | {published_at, minute}Z[ | {authors ≤ 2}[ et al.]][ | {section}][ | {copy_count} copies]
   {url}
   id {document_id}[ | publisher opted out of AI use: no summary or Ask]
   [AI-generated summary: {summary.text}]
…
[More: call {tool} again with the same arguments and cursor="{end_cursor}" (valid until {expires_at, HH:MM}Z).]
[Notice [{code}]: {message}]          (every notice, always)
Metadata and links only; article text is never returned. Cite by URL.
```

- **Per tool:**
  - `get_document`: one block, plus `modified_at`, `word_count` and up to 20 `outlet | url | id` copy lines.
  - `list_monitor_matches`: blocks headed `matched {matched_at} | score {score|n/a}`, and the `resume_after` line.
  - `ask_news`: the sentences with `[k]` markers, a numbered source list (`[k] title | outlet | date | url | id`),
    `citation_health`, the notices, and the AI-generated label with the model (REQ-B2-33).
  - `get_usage`: one `quota: used/limit (resets …)` line each.
- **Sanitising.** Every string is publisher- or user-controlled. Control characters and whitespace runs collapse to one
  space; titles are cut at 300 characters; no Markdown or HTML is emitted. The server instructions say results are
  data.

**Alternatives rejected:** serialized JSON in `content` (B1 §11 as written; Episteme, F10), at 3.0× the tokens for
fields a model does not use (`provenance` alone is 26% of a hit); a `format` argument on every tool (inputs grow, for
clients that can read `structuredContent` anyway); dropping `structuredContent` (it breaks typed clients and the parity
test).

**Why:** F2, F7, the fold item, B1 open question 10.
**Revisit when:** a target host shows the model `structuredContent` only.

### D15 — Errors

| Situation | Response |
|---|---|
| A bad key, suspended account, invalid `Origin`, body over 16 KiB or per-IP throttle | HTTP 401, 403, 403, 413 or 429 with a Problem body, before JSON-RPC |
| A header mismatch, unsupported revision or unknown method | 400 `-32020`; 400 `-32022`; 404 `-32601` (the SDK, F4) |
| An unknown tool | `-32602` (the façade, F5) |
| Arguments that fail `inputSchema` | `isError: true`; `structuredContent` = Problem `invalid-request` with `invalid_params`; the text names each parameter |
| Any `/v1` Problem (scope, `rate_minute`, a daily quota, `llm-budget-exhausted`, 404, 409) | `isError: true`, `structuredContent` = the Problem. Text: `Error {status} {slug}: {detail}[ Retry after {retry_after} s.]` |
| An Ask refusal | `isError: true` unless `low_confidence_partial` (Episteme, F10) |
| A response failing its own schema or verbatim check | `isError: true`, `contract-violation` (B1 §10) |

### D16 — `ask_news` over MCP

**Decision:**
- **Engine.** `ask_news` runs EP-06's JSON form (C4's JSON mode) with D1 D8's 90 s deadline. Its description says a
  call can take up to 90 s, so client timeouts must be longer (C4 open question 8).
- **Progress.** With a client `progressToken`, it emits `notifications/progress` at fixed stages: `retrieving`,
  `generating` (then every 10 s) and `checking citations`. Messages are fixed strings, never content.
- **Keep-alive.** Without a token, the SDK's 15 s ping keeps the edge open (F6).
- **Cancellation.** A closed stream cancels the handler and the Claude stream (F6); spend settles per C1 D12 and C4.
- **Quotas.** `ask_daily` counts only once the LLM is called (REQ-B1-34). `ask_concurrent` (1) spans REST and MCP.
- **No idempotency key.** MCP has no `Idempotency-Key`, so a client retry is a new turn; hence
  `idempotentHint: false`.

**Why:** B1 §11, D1 D8, F6.

### D17 — Limits

| Limit | Value |
|---|---|
| Request body | 16 KiB (B1 §4.1): the middleware and `max_request_body_size=16384` |
| Messages per POST | one JSON-RPC request (the transport has no batches) |
| `limit` on list tools | 1–25, default 10. Stricter than REST's 100 is allowed; looser never is. |
| Rate | `rate_minute` (60 a minute per account) shared with REST, counting `tools/call`, `tools/list` and `server/discover`. The last two and `initialize` are unmetered (C6 endpoint 18). |
| Daily quotas | those of the endpoint behind each tool (C6 D7) |
| Deadlines | `ask_news` 90 s; others as their REST endpoints |
| `tools/list` caching | `ttlMs` 300,000; `cacheScope: "private"` |
| Sessions | none; `Mcp-Session-Id` and `Last-Event-ID` are ignored |

## 5. Contract and schema deltas (for O1)

**B1** (all pre-launch, so no new dated version):

| Element | Change |
|---|---|
| `Monitor.query` | remove `sections`; add `collapse_syndicated` (default true) |
| `Monitor.evaluated_through`, `last_evaluated_at` | derived from the global cursor while the monitor is evaluated |
| `MonitorMatch` | `score: number \| null`; add `match_basis: "lexical" \| "semantic" \| "both"` |
| EP-08 and EP-11 | the dry run (D3); `semantic` refused while θ is unset (D1); `monitors_global`; re-activation by ping (D4) |
| WH-1 | D7's schedule; the `monitor.ping` event; `notices` in the payload; D5's header set |
| Notice codes | `monitor-preview`, `monitor-match-cap-reached` |
| §11 | D13's table, D14's rendering, no `resource_link` in lists, `ttlMs` and `cacheScope`, `server/discover` |

**C1's DDL:**

| Table | Change |
|---|---|
| `monitors` | Drop `sections`. Rename `evaluated_through` → `watch_from`. Add `query_tsq tsquery NOT NULL`, `collapse_syndicated boolean NOT NULL DEFAULT true`, `outbox_through bigint NOT NULL DEFAULT 0`, `day_match_date date`, and `day_match_count` and `day_matches_dropped` (`integer NOT NULL DEFAULT 0`). Index `(status)` replaces `monitors_active`. |
| `monitor_matches` | `score` nullable. Add `syn_group_id bigint` and `match_basis` (a new enum). Add an index on `(monitor_id, syn_group_id) WHERE syn_group_id IS NOT NULL`. |
| `webhook_deliveries` | Add an index on `(monitor_id, first_match_seq) WHERE state IN ('pending','delivering')`. `next_attempt_at` is the lease while delivering. |
| `instance_state` | Add `monitor_eval_through bigint` and `monitor_eval_at timestamptz`. |

## 6. Cost and size, for D2

| Line | Basis | Value | Evidence |
|---|---|---|---|
| Voyage query embeddings | ≈ 25 tokens per create or query change; ≈ 125 k tokens per space migration at 5,000 monitors | < $0.01 a month | derived |
| Claude | monitors never call the LLM; cards carry cached summaries only (B1 D5) | $0 | — |
| Evaluation CPU | 11.8 M pairs a day per 1,000 monitors × 2.2–2.9 µs | 26–34 s a day measured; ≤ 70 s on the VM; ≤ 6 min at 5,000 monitors | measured, derated |
| `jobs` rows | 1,440 sweeps a day × 329 B, kept 7 days (C1 F6) | ≈ 3.3 MB | derived |
| `monitor_matches` | ≈ 250 B a row (C1 F6's 243 B plus the group id), kept 30 days | Typical (46 a monitor a day): 1.4 M rows ≈ 0.35 GB per 1,000 monitors. At the 200 cap: 6 M rows ≈ 1.5 GB. Cold rows, so disk only. | measured rate, derived |
| Webhook egress | 0.85 KB a match plus 0.6 KB a delivery | ≈ 1.5 GB a month per 1,000 webhook monitors, ≈ 6 GB at the cap; inside D1's 200 GiB free tier | derived |
| MCP | the same engine and quotas as REST | no new line | — |

C1's assumed operational state of 0.35 GB counted 10 matches a monitor a day. Use the typical row above, and carry the
cap row as sensitivity.

## Fold items settled

| Fold item | Settlement |
|---|---|
| MCP footprint (C5) | Measured (F7, F8). `content` is compact text and `structuredContent` the `/v1` body (D14); a budget in REQ-C5-26. |
| Placeholders, C5's part | Match retention **30 days**, secret overlap **24 h**, suspension **72 h**, confirmed with mechanisms (D6, D7, D9). Added `monitors_global` 5,000 and a 200-a-day cap (D10). |
| C1 open question 7 | One global sweep; `jobs` does not grow with monitors (D2). |
| C2 open question 8 | `sections` dropped; the `tsquery` and the cosine against a stored vector are reused (D1). |
| B1 F14's UNVERIFIED annotation names | Verified, with defaults (F2). |
| REQ-B1-40 (2025-11-25 clients) | Served by mcp 2.3.0 without custom transport code (F4). |
| B1 §13 for C5 | Match rule D1, cadence D2, retry schedule D7, SDK D11. |

## Open questions

1. θ calibration (D1) needs real Voyage vectors, after Q-41's human prerequisite, and D3's golden queries. E1 schedules
   it before public launch; until then semantic monitors are refused.
2. Whether the target hosts show `outputSchema` or `structuredContent` to the model is unverified (F7, F8). The
   post-deploy probe (REQ-C5-30) records it; D13 and D14 name the switches.
3. A document removed after its webhook was delivered cannot be recalled. B2 and O1 should decide whether the terms ask
   receivers to drop matches whose document later answers 404. No recall event is planned for v1.
4. C1 and C2 differ on the document key (`uuid` or `bigint`) and on where `listable` lives (a view or a flag). D2's SQL
   joins C2's retrieval tables to C1's `documents.ingest_seq`; O1 reconciles.
5. Hybrid head matching misses body-only mentions ("school board": 43 → 0, F14). D3 measures recall with real vectors;
   D1 names the fallback predicate.
6. D2 carries §6's storage and egress lines; C6 adds `monitors_global` to its quota configuration.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-C5-01 | MUST | M4 | Monitors match per D1: listable, a window date within 30 days, `ingest_seq > watch_from`, outlet filters, then the mode's predicate. `query_tsq` = `websearch_to_tsquery('english', q)`. | Fixtures per mode: a head match; a body-only mention (lexical only); fake vectors at θ ± 0.01; outlet include and exclude; removed or expired documents never match; teaser-only documents match on headline and teaser. |
| REQ-C5-02 | MUST | M4 | Evaluation is one fenced global sweep every 60 s (D2): windows of at most ⌊250,000 ÷ monitors⌋ documents (at least 32), one `REPEATABLE READ` transaction each, `match_seq` = `ingest_seq`, and the cursor advanced in the same transaction. No per-monitor jobs. | A worker killed mid-window leaves no duplicate and no gap; concurrent publishers give matches in commit order; `jobs` rows a day are the same at 10 and 1,000 monitors. |
| REQ-C5-03 | MUST | M4 | Matches are unique on (monitor, document). With `collapse_syndicated` on (the default), one match per syndication group within retention. | A 20-outlet fixture gives 1 match, or 20 with `false`; a re-embedded document adds nothing. |
| REQ-C5-04 | MUST | M4 | At most 200 matches per monitor per UTC day (configurable), in arrival order. The excess is counted and reported with `monitor-match-cap-reached`. | A broad fixture stops at the cap; the notice carries the dropped count. |
| REQ-C5-05 | MUST | M4 | EP-08, and EP-11 with a new `query`, dry-run over the last 24 h: above the cap, 400 with `invalid_params` on `query.q`; otherwise the notice `monitor-preview`. | Fixture tests; the dry run takes ≤ 0.25 s on a 12,000-document CI fixture. |
| REQ-C5-06 | MUST | M4 | θ is set per embedding space by D1's procedure and checked by D3 (precision ≥ 0.7 on 100 judged matches). While it is unset, `semantic` is refused and `hybrid` is lexical with `retrieval-degraded`. | A configuration test with θ unset; a calibration report committed before public launch. |
| REQ-C5-07 | MUST | M4 | The query embedding is made once per create or query change and stored with its `space_id`. A space migration re-embeds every monitor before the switch. A Voyage failure at create leaves the semantic leg pending, with a notice. | Fake-Voyage tests; zero Voyage calls during evaluation. |
| REQ-C5-08 | MUST | M4 | D4's state transitions. | A state-machine test over every row of D4. |
| REQ-C5-09 | MUST | M4 | Deliveries per D5: outbox rows of ≤ 25; one in flight per monitor, oldest first; a lease; the payload built at each attempt from listable documents; `cancelled` when empty; the fixed header set; never `q` or `name`. | Ordering under 4 slots; a removal between attempts drops that match; a canary `q` never appears (REQ-B2-02). |
| REQ-C5-10 | MUST | M4 | Secrets and signatures per D6, including the 24 h dual signature and the master-leak procedure. | D6's test vector byte for byte; an overlap test verifies both entries; a leak drill gives `secret_reset_required`. |
| REQ-C5-11 | MUST | M4 | D7's retry ladder: 6 attempts with ±20% jitter, `Retry-After` honoured up to 24 h, redirects as failures, then `dropped`. | A fake-clock schedule test; a 302 to the metadata address is not followed. |
| REQ-C5-12 | MUST | M4 | Suspension after 72 h of failure with at least 6 failed attempts, or at once on a 410. Re-activation needs a 2xx to a signed `monitor.ping` carrying `resume_after`. | Fake-clock and fake-receiver tests; a failed ping gives 400 with the reason. |
| REQ-C5-13 | MUST | M4 | D8's static URL rules at EP-08, EP-11 and every attempt. | A table test: user info, port 22, IP literals (decimal, hex, octal, IPv6), `localhost`, `*.internal`, a trailing dot, `episteme.live`, a 2,049-character URL. |
| REQ-C5-14 | MUST | M4 | At send, D8 resolves once, refuses if any address fails `allowed(ip)`, connects to the pinned address with SNI and certificate checks on the hostname, ignores proxy variables and never follows redirects. | F11's address table (NAT64, IPv4-compatible, mapped, multicast, 6to4, Teredo); a rebinding fake resolver; a trustme pinning test; `HTTPS_PROXY` has no effect. |
| REQ-C5-15 | MUST | M4 | EP-13 per D9: a signed `match_seq` cursor, `resume_after` rules that never skip, the 30-day `issued_at` check, removed documents hidden. | An ingest-and-poll test over three sweeps; an empty page, then new matches; a cursor 31 days old gives `invalid-cursor`. |
| REQ-C5-16 | MUST | M4 | D10's limits live in configuration. | A configuration snapshot; one refusal test per limit. |
| REQ-C5-17 | SHOULD | M4 | Metrics: evaluation lag (`ingest_clock.seq − monitor_eval_through`), sweep duration, pairs checked, matches, deliveries by outcome, suspended monitors. Alert when the lag lasts over 15 min or a window takes over 30 s. | D1's alert policy names them; a soak test reports them. |
| REQ-C5-18 | MUST | spec | O1 applies §5's B1 and C1 deltas. | The spec and DDL carry them; B1's contract tests are updated. |
| REQ-C5-19 | MUST | M4 | The MCP server per D11: exact pins, the low-level `Server`, a stateless session manager with SSE, a 16,384-byte body limit, host and origin allow-lists, an exact `POST /v1/mcp` route. | F4's probes as tests: GET and DELETE 405 in both eras, 413, a bad `Origin` 403. |
| REQ-C5-20 | MUST | M4 | A conformance suite driven by the SDK client: `server/discover`; `tools/list` with `ttlMs`, `cacheScope: "private"` and a stable order; `-32020`; `-32022`; 404 `-32601`. It runs on every SDK upgrade. | A CI job; an SDK bump fails if any probe changes. |
| REQ-C5-21 | SHOULD | M4 | Handshake-revision clients (2025-11-25) are served statelessly: `initialize`, then `tools/call`. | A legacy-client smoke test (discharges REQ-B1-40). |
| REQ-C5-22 | MUST | M4 | Authentication per D12: C6's steps 1–7 as middleware before the SDK; the principal on request state; Problem bodies with `WWW-Authenticate`; no OAuth metadata endpoint. | REQ-B1-42's tests on `/v1/mcp`; `/.well-known/oauth-protected-resource` gives 404. |
| REQ-C5-23 | MUST | M4 | D13's catalog, generated from the endpoint registry: explicit hints, descriptions of at most 300 characters (with the accuracy notice on the two LLM tools), `limit` ≤ 25, no `sections`. | REQ-C6-22's consistency test extended to tool names; a descriptor snapshot. |
| REQ-C5-24 | MUST | M4 | The façade validates arguments with Draft 2020-12 `jsonschema` and answers failures with `isError` and `invalid_params`. Unknown tools get `-32602`. | Tests: an undeclared property, a wrong type, a range breach, an unknown tool. |
| REQ-C5-25 | MUST | M4 | Results per D14: `structuredContent` equals the REST body; `content` follows the compact grammar with sanitising, notices, the cursor line and the AI and opt-out labels. | Golden files per tool; a REST/MCP parity test; REQ-B2-02's canary covers `content`; a title with control characters and Markdown renders inert. |
| REQ-C5-26 | MUST | M4 | Footprint budgets on a committed fixture (o200k proxy): 10-hit `search_news` `content` mean ≤ 1,500 and p95 ≤ 1,800 tokens; `tools/list` ≤ 6,500. | A CI test computes both. |
| REQ-C5-27 | MUST | M4 | D15's error mapping. | One test per row. |
| REQ-C5-28 | MUST | M4 | `ask_news` per D16: progress stages with a token, keep-alive without, a 90 s deadline, and a disconnect that cancels the Claude call. | A fake streaming LLM: progress seen; a socket closed at 1 s cancels the fake stream (F6's method); the deadline fires. |
| REQ-C5-29 | MUST | M4 | D17's limits. Ledger rows carry `surface = mcp`; `tools/list` and `server/discover` count against `rate_minute`, unmetered. | Ledger parity with REST; a mixed REST and MCP rate test. |
| REQ-C5-30 | SHOULD | M4 | After deploy, a hosted MCP client connects through Cloudflare, lists the tools and calls `search_news`, and the run records whether the host shows `outputSchema` and `structuredContent` to the model. | D1's probe record (with REQ-C6-34). |
| REQ-C5-31 | SHOULD | M4 | The resource template `episteme://v1/documents/{document_id}` is read through EP-02; list results carry no `resource_link`. | REQ-B1-41's tests; a rendering test. |

## Register deltas

- **Glossary:** *monitor sweep* (D2); *watch_from*; *evaluation cursor* (`monitor_eval_through`); *head match*
  (`tsv_head @@ q`); *θ_space*; *dry run*; *outbox*; *pinned delivery*; *compact rendering* (MCP `content`).
- **Sources:**
  - modelcontextprotocol.io: `specification/versioning`, and in `specification/2026-07-28/` the pages
    `basic/transports/streamable-http`, `server/tools` and `schema`;
  - PyPI JSON for `mcp` and for `fastapi` 0.165.0;
  - docs.cloud.google.com `compute/docs/metadata/querying-metadata`;
  - Episteme-r2 at `e1a536ed`: `api/v1/V1ProductServices.scala`, `api/v1/V1Mcp.scala`, `api/v1/model/Operational.scala`
    and `workflow/WorkflowTaskModel.scala` (all under `src/main/scala/com/episteme/`), and `docs/tickets/DEFERRALS.md`.
- **Risks:**

| Id | Risk | Mitigation |
|---|---|---|
| R-C5-1 | θ is uncalibrated until Voyage is on | the D1 gate; REQ-C5-06 |
| R-C5-2 | Head-only lexical matching misses body-only topics | the semantic leg; D3; the fallback predicate |
| R-C5-3 | Hosts that forward `outputSchema` or `structuredContent` erode D14's saving | REQ-C5-30; shallow schemas |
| R-C5-4 | The mcp 2.x line had six releases in two months | exact pins; REQ-C5-20 |
| R-C5-5 | A delivered webhook cannot be recalled after a takedown | open question 3 |
| R-C5-6 | MCP clients that speak only OAuth cannot connect | the Q-36 graduation |

## Appendix — method

- **Read:** the brief, the ledger (C5, §Q and the fold), CONVENTIONS, and the sections of the notes cited in the text.
- **Samples,** all kept in scratch outside the repository:
  - 300 US records re-read at A1's WARC offsets for head metadata;
  - 1,923 US articles from A1's files of 29 and 30 November, re-extracted with trafilatura 2.0.0;
  - 1,195 monitor queries.
  - No article text appears in this note; the examples use B1's fictional outlet.
- **Tools:**
  - Python 3.14.8 with mcp 2.3.0, mcp-types 2.3.0, Starlette 1.10.0, FastAPI 0.165.0, uvicorn 0.55.0, httpx 0.29.0,
    trustme 1.2.1, tiktoken, warcio, lxml, psycopg 3, numpy and trafilatura 2.0.0;
  - Docker `pgvector/pgvector:0.8.7-pg18-trixie` limited to 2 CPUs and 6 GB, then removed.
- **Untrusted input.** Downloads were treated as untrusted: scripts lived outside the download folders and ran with
  `python -I`.
- **Cost:** $0. No Claude or Voyage call; no API key was read.
