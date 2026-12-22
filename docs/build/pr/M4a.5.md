# M4a.5: the MCP transport, authentication, catalog, errors and limits

Implements `docs/tickets/49_M4a.5__mcp-transport-auth-catalog.md`. Spec: Part 07 §7.9, §7.10, §7.13, §7.15; Part 01
§1.2.1 (EP-18), §1.2.3, §1.3, §1.7, §1.14, §1.16; Part 04 §4.16; Part 08 §8.4, §8.5, §8.6; Part 11 §11.1, §11.3,
§11.5.1, §11.6. Decision record: ADR-065. Base: `main` @ 3707832 (PR #54 merged); the branch forks from the chain tip
00dda55, which is in it.

**Requirement ids:** REQ-A3-22, REQ-B1-38, REQ-B1-40, REQ-B1-42, REQ-C5-19, REQ-C5-20, REQ-C5-21, REQ-C5-22,
REQ-C5-23, REQ-C5-24, REQ-C5-27, REQ-C5-29.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B1-03**: the scope matrix covers every MCP tool. A listed tool is admitted, and a hidden one answers
  `insufficient-scope` when called.
- **REQ-B1-44**: a suspended account gets 403 `account-suspended` on `/v1/mcp` before JSON-RPC.
- **REQ-B2-19**: the suppression property test runs over the MCP tools as well as REST.
- **REQ-C6-22**, the MCP twin: an MCP call and its REST twin write the same `endpoint_id`, with `surface` `mcp` and
  `rest`.

## Summary

`POST /v1/mcp` (EP-18) now serves MCP 2026-07-28 over Streamable HTTP, statelessly, through the pinned SDK
(`mcp==2.3.0`, `mcp-types==2.3.0`). It also serves the 2025-11-25 handshake for older clients.
- Before JSON-RPC, the route checks:
  - `Host` and `Origin`;
  - the key and the account (admission steps 4 to 6, problem bodies with `WWW-Authenticate`);
  - `Accept`;
  - for the listing methods, the shared `rate_minute`.
- The nine tools come from the endpoint registry in §7.10's order, with §7.10's descriptions and hints. Their input
  schemas are generated from the REST request models and are closed. Their output schemas come from the OpenAPI
  responses. `tools/list` is filtered by the key's scopes.
- A `tools/call` runs the REST twin's admission steps and handler on a context of its own. Its `structuredContent` is
  the `/v1` body, and its ledger row is the twin's with `surface = mcp`. Errors follow §7.10's table.
- `content` is one deterministic JSON text block until M4a.6 adds §7.11's grammars.

## What changed

- `es/api/registry.py`: EP-18 is an entry with a route and no OpenAPI operation (`OUTSIDE_OPENAPI`). `MCP_TOOLS` maps
  each tool to its endpoints, and `tools_in` keeps the tools a partial registry can serve. The twin routes name their
  tools.
- `es/api/app.py`: the EP-18 route and the MCP lifespan. `render_body` and `as_problem` are shared with the façade.
- `es/mcp/catalog.py`: descriptions, hints, arguments, input and output schemas, and the mapping to a REST call.
- `es/mcp/transport.py`: the route's ASGI application, the low-level `Server` (no tracing middleware), the stateless
  session manager, and unmetered settlement as endpoint 18.
- `es/mcp/facade.py`: the twin context and §7.10's order, with value-free argument reasons. `es/mcp/errors.py` holds
  the text forms and `es/mcp/render.py` the renderer dispatch.
- `es/shell/admission.py`: `run_steps(ctx, first, last)`.
- `es/config/brand.py`: `public_host` and `public_origin`, which feed the allow-lists.
- `pyproject.toml`: `mcp-types==2.3.0` pinned beside `mcp`.
- `Makefile`: `make mcp-conformance` runs the conformance suite alone (for an SDK bump). The suite runs in
  `make contract`, which CI's `test` job runs.
- Tests:
  - `tests/contract/test_mcp_conformance.py`, with the pinned `mcp_probes.json` and `mcp_tools.json`;
  - `tests/db/test_mcp_facade.py`;
  - `tests/unit/test_mcp_catalog.py`;
  - the scope matrix's MCP leg, the canary case, the URL-key leak case and the suppression property over MCP;
  - the registry-driven suites skip EP-18's absent operation (`rest_registered()`).

## Design decisions (ADR-065)

- **EP-18 has no OpenAPI operation.** It is a JSON-RPC endpoint. The registry checks that it has a route and no
  operation.
- **The transport's order before JSON-RPC:** host and origin (403 problem), steps 4 to 6, `Accept` (406), the lifespan
  check (503), then step 9 for the listing methods (429). Only a request with an `id` is rated or settled; a
  notification is answered 202 and counts nothing.
- **The twin context:** a copy of the key's outcome, without `Idempotency-Key` or `Episteme-Api-Version`, with
  `Accept: application/json`. Step 13 runs after the rendering.
- **`outputSchema`:** the OpenAPI response schema, self-contained under `$defs`, without `x-episteme-*` members or
  descriptions. `get_document`'s is `oneOf` EP-02's and EP-03's (the O1).
- **Error text:** `Error {status} {slug}: {detail}[ Retry after N s.][ Invalid: name (reason); ….]`, and
  `Refused ({reason}).[ {redirect}]` for an Ask refusal.
- **Host refusal:** 403 rather than the SDK's 421, so every refusal before JSON-RPC is a problem.
- **Size:** about 1,160 product lines and 1,140 test lines against a budget of 1,600 (snapshots excluded). Not split;
  one context sufficed.

## Findings recorded for later rows

- **D-M4a.5-1 (M4a.6).** `tools/list` measures 18,948 o200k tokens with the full output schemas, and 1,775 without.
  REQ-C5-26's budget is 6,500. M4a.6 owns the footprint test.
- **D-M4a.5-2 (REC.2).** `Episteme-Quota` is absent on a `tools/call` answered as a stream. The response starts before
  the twin reaches step 9, and the handshake era always streams. A `tools/call` answered as JSON carries the twin's
  reading.

## Verification

- Local runs on the test server (PostgreSQL 18.7):
  - `make lint` clean (with `public` and `host-binding`);
  - `make contract` 411 passed, `shapes: ok`. The conformance suite runs inside it, in about 2 s locally;
  - `make canary` 12 passed;
  - `make pytest` 4,705 passed, 1 skipped, then 22 passed, with one local failure. In
    `tests/db/test_limits_db.py`, statement statistics were evicted on the long-lived local server. That file passed
    three times alone. Details are in `docs/build/runs/M4a.5.md`.
- CI at 6505e0e: all four jobs pass. `test` took 9 min 29 s against 9 min 22 s at the base. Its contract step took
  1 min 55 s against 1 min 51 s. The job's 8-minute median was already exceeded before this ticket (D-M3.4c-1).
- `tools/list` measures 18,948 o200k tokens; see D-M4a.5-1.
- Mutation pass: the six mutants run before the review were all caught. After the review's fixes, four more were
  tried and two were caught. The two survivors are equivalent for today's catalog, and a unit test now catches one of
  them.
- An independent fresh-context review raised eight items, and all are addressed:
  - item paths in `invalid_params`;
  - notifications were rated and settled;
  - `Episteme-Quota` on a stream (recorded as D-M4a.5-2);
  - step 13 ran before the rendering;
  - an integral `limit` such as `5.0`;
  - the refusal check is now `ask_news` only;
  - an explicit `oneOf`;
  - five weak test assertions.
- The MCP client runs in process against the app. No external service was called. No production mutation.

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C5-19 transport probes | fixture-verified | `tests/contract/test_mcp_conformance.py`: 405 with `Allow: POST` in both eras; 413 at 16,385 bytes, with 16,384 admitted; 403 on a foreign `Origin` or `Host`; 406 |
| REQ-C5-20 conformance | fixture-verified | `server/discover`; `tools/list` with `ttlMs`, `cacheScope: "private"` and a stable order in both eras; `-32020`, `-32022`, 404 `-32601`; outcomes pinned in `mcp_probes.json` |
| REQ-C5-21, REQ-B1-40 handshake | fixture-verified | a 2025-11-25 client initializes, then calls a tool |
| REQ-C5-22, REQ-B1-42 auth | fixture-verified | REQ-B1-02's key table and suspension on `/v1/mcp`; OAuth metadata 404; a live key in the URL gets 400 and is revoked (`tests/db/test_leaks.py`) |
| REQ-C5-23 catalog | engineered | registry consistency over tool names; `mcp_tools.json`; nine tools; `limit` ≤ 25; no `sections`; per-scope listing |
| REQ-C5-24 arguments | fixture-verified | an undeclared property, a wrong type, a range breach, `get_document` with both or neither, an unknown tool |
| REQ-C5-27 error table | fixture-verified | one test per row: 401, 403, 403, 413 and the per-address 429; the SDK's codes; the unknown tool; schema failures; `/v1` problems (404, `invalid-cursor`, `quota-exceeded` with `Retry after`, `rate-limited`, `insufficient-scope`); Ask refusal and partial; `contract-violation` |
| REQ-C5-29 limits | fixture-verified | ledger parity for every tool; endpoint 18 `unmetered` rows; `rate_minute` shared, REST first and MCP first; a notification writes nothing |
| REQ-B1-38, REQ-A3-22 parity | fixture-verified | `tests/db/test_mcp_facade.py`: every tool's `structuredContent` equals the REST body, and the SDK client validates each against its `outputSchema`; the same usage row apart from `surface` |
| Late clauses | fixture-verified | REQ-B1-03 `tests/contract/test_auth_matrix.py`; REQ-B1-44 key-table test; REQ-B2-19 `tests/db/test_suppression_reads.py`; REQ-C6-22 parity test |
| Canary | fixture-verified | `tests/canary/test_canaries.py::test_mcp_tools_carry_no_canary`; coverage cases `endpoint:EP-18` and `mcp:<tool>` ×9 |
| Phase gate | agentic | run ledger, ADR-065, DEFERRALS D-M4a.5-1 and D-M4a.5-2, BUILD_INDEX, LEDGER |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
