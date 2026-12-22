# ADR-065: M4a.5: the MCP transport and façade layout, the outputSchema derivation, the renderer dispatch and the error text forms

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.5
- **Requirement ids:** REQ-A3-22, REQ-B1-38, REQ-B1-40, REQ-B1-42, REQ-C5-19 to REQ-C5-24, REQ-C5-27, REQ-C5-29 (and
  the late REQ-B1-03, REQ-B1-44, REQ-B2-19, REQ-C6-22)
- **Spec:** Part 07 §7.9, §7.10, §7.13; Part 01 §1.2.1 (EP-18), §1.2.3, §1.7, §1.14; Part 08 §8.4, §8.5, §8.6;
  Part 11 §11.5.1, §11.5.2, §11.6

## Context

§7.9 fixes the transport (the pins, the stateless session manager, the route, the 405s, the `Origin` rule, the
identity) and says that authentication runs "as ASGI middleware before the SDK up to and including the account check".
§7.10 fixes the catalog, the façade's order and the error table. The ticket owns four decisions: the module layout of
the middleware and the façade, the renderer dispatch M4a.6 fills, the `outputSchema` derivation (§7.10 leaves
`get_document`'s `oneOf` as O1), and the text forms of error results. Building them raised points the spec leaves
open: how EP-18 sits in the registry and the OpenAPI document, how the transport's pre-JSON-RPC answers stay problems,
how a tool call is metered, and what the size of `tools/list` is with full output schemas.

## Decision

1. **EP-18 is a registry entry with a route and no OpenAPI operation.** `es/api/routes/mcp.py` holds the entry
   (`POST /v1/mcp`, scope per tool, `unmetered`). `create_app` mounts it as a Starlette `Route` to the transport's
   ASGI application, not through `_endpoint`. The OpenAPI document leaves it out (`OUTSIDE_OPENAPI`): its JSON-RPC
   errors (400 `-32020`, 404 `-32601`) are not problems, which the document's error rule would require of an
   operation, and MCP describes itself (`server/discover`, `tools/list`). `check_registry` asks EP-18 for its route and
   for no operation; the test client's contract hook skips it; the REST-shaped registry tests iterate
   `rest_registered()`.
2. **The tool map is a tuple per tool.** `MCP_TOOLS` maps each tool, in §7.10's order, to the endpoints behind it,
   its twin first: `get_document` is `(2, 3)`, as EP-03 serves it when called with `url`. Each of those entries names
   the tool (`mcp_tool`), and `check_registry` checks both directions. An application without EP-18 (tests build them
   on part of the registry) checks only the part its entries name (`tools_in`).
3. **Module layout.** `es/mcp/transport.py` is the route's ASGI application, the low-level `Server` and its lifespan
   part. `es/mcp/catalog.py` is the catalog. `es/mcp/facade.py` is `tools/call`. `es/mcp/errors.py` holds the text
   forms and `es/mcp/render.py` the renderer dispatch. The engine halves the façade shares with REST are exported from
   `es.api.app` (`render_body`, `as_problem`), and the admission chain gains `run_steps(ctx, first, last)`.
4. **The transport, before JSON-RPC, in order**, after `ApiMiddleware`'s steps 2 and 3:
   1. the `Host` and `Origin` checks, 403 `invalid-request` (the SDK's own answers are plain text: 421, 403);
   2. steps 4 to 6 (401 with `WWW-Authenticate`; 403 `account-suspended`);
   3. the `Accept` check, 406 `not-acceptable` (the SDK's has no body);
   4. 503 `service-unavailable` outside the lifespan;
   5. step 9 for `tools/list`, `server/discover` and the resource lists, from the parsed body (a refusal is HTTP 429).
      Only a request (a message with an `id`) is a method here: a notification is answered 202 by the SDK and is
      neither rated nor settled.

   The SDK's `TransportSecuritySettings` hold the same host and origin lists behind them. After the SDK answers,
   `initialize`, `server/discover`, `tools/list` and the resource lists settle as endpoint 18 `unmetered`
   (`surface = mcp`); a `tools/call` is settled by its twin; anything else writes nothing. The principal reaches the
   handlers on `scope["state"]["es_ctx"]`.
5. **The server.** `Server("episteme-search", version=<current dated API version>, instructions=…)` with §1.14's text
   and §7.9's added sentence, the `tools/list` cache hint, and `get_tool_input_schema` from the catalog (so the SDK's
   `Mcp-Param` check does not list the tools again). `server.middleware` is empty: the SDK's default tracing middleware
   would put a call's arguments in a span (I-8). Capabilities are `tools` only until M4a.6 adds the resource template.
6. **The twin context.** A `tools/call` runs on a context of its own: the HTTP request's id, path (a problem's
   `instance` is `/v1/mcp`), client, clock and a copy of the key's outcome. `Idempotency-Key` and
   `Episteme-Api-Version` are dropped (MCP has no idempotency, §7.12; the server's version is the current one) and
   `Accept` is `application/json` (EP-06's JSON form). Its meter's `surface` is `mcp`. So the ledger row is the
   twin's, and step 9 counts the call once against the shared `rate_minute`.
7. **The façade's order** is §7.10's: the lookup (an unknown tool raises `MCPError(INVALID_PARAMS)`); step 7; the
   `jsonschema` check (Draft 2020-12, formats checked); the mapping to the REST request (a list joined with commas, a
   JSON body); steps 8 to 11; the handler; the response check (`render_body`: schema, envelope, verbatim classes, so a
   failure is `contract-violation`); the rendering; step 13, after the rendering, so a renderer's failure settles as the
   500 the client sees. Any failure after the lookup is a tool error, with the problem's `invalid_params` renamed to the
   tool's argument names by the first path segment (`q` → `query`, `first` → `limit`, `after` → `cursor`, an item keeps
   its path, `after.2` → `cursor.2`). A cancelled call settles as 503 under a shielded scope. Only `ask_news` reads a
   `refusal` member: a refusal other than `low_confidence_partial` is a tool error with the refusal text.
8. **Input schemas** are generated from the twins' request models: each argument is one member, its value rules the
   member's own (titles and the `null` branch dropped). `limit` is 1 to 25, default 10, and is sent as `first=10` when
   absent, so REST's larger default never applies; an integral number (`5.0`) is sent as an integer.
   `get_document` is `oneOf` with a `required` per branch, declared on its `ToolSpec` (`one_of`) rather than inferred
   from its having two endpoints.
   `get_usage` is exactly `{"type": "object", "additionalProperties": false}`.
9. **`outputSchema`** is the twin's OpenAPI response schema, self-contained: the components it reaches go under
   `$defs`, refs are rewritten, and the `x-episteme-*` members and `description` keywords are dropped by a schema-aware
   walk (a property named `description` stays). The root carries `type: object`, which the handshake revisions require.
   `get_document`'s is `{"type": "object", "oneOf": [EP-02's, EP-03's]}` (the O1).
10. **Renderer dispatch.** `es.mcp.render.RENDERERS` maps a tool to a function of the body. A tool without one gets
    the body as deterministic compact JSON (sorted members) until M4a.6 adds §7.11's grammars.
11. **Error text forms** (M4a.6 reuses them): `Error {status} {slug}: {detail}[ Retry after {retry_after} s.]`, then
    for `invalid-request` ` Invalid: {name} ({reason}); ….`; an Ask refusal is
    `Refused ({reason}).[ {redirect}]`. The schema check's reasons are value-free templates ("required", "unknown
    parameter", "at most 25", "one of relevance, newest", "exactly one of document_id or url").

## Consequences

- One source of tool definitions: a new endpoint joins MCP by naming a tool in its entry and in `MCP_TOOLS`, and §7.10's
  spec row. The descriptions are pinned by `tests/contract/mcp_tools.json`; the probe outcomes by
  `tests/contract/mcp_probes.json`, which the contract suite checks in CI's `test` job (§11.6's "Contract" row; `make
  mcp-conformance` runs it alone for an SDK bump).
- **`tools/list` measures 18,948 o200k tokens with full output schemas** (1,775 without), against §7.10's measured
  5,891 and REQ-C5-26's budget of 6,500. The output schemas are larger than the stand-in the spec measured: every tool
  carries the whole document card, provenance and notices. M4a.6 owns the footprint test; §7.10 names shallow
  schemas only as a fallback for a host that puts `outputSchema` in the model's context, so the choice between them
  and an amended budget is M4a.6's. The measurement is recorded in `DEFERRALS.md` (`D-M4a.5-1`).
- `Episteme-Quota` on a `tools/call` answered as JSON carries the twin's reading (the façade copies it to the outer
  request before the SDK writes the response). A call answered as a stream (SSE; the handshake era always streams,
  since §7.9 fixes `json_response=False`) starts its response before the twin runs, so the header is absent there
  (REQ-B1-35 says "every metered response"). Recorded as `D-M4a.5-2` for spec reconciliation.
- The transport refuses a foreign `Host` with 403 rather than the SDK's 421, so every refusal before JSON-RPC is a
  problem (§1.7).
- Size: about 2,260 changed lines excluding the two snapshots and the build records, against the contract's 1,600. About
  1,100 of them are tests (the conformance suite, the façade's database tests, the canary case, the scope matrix's MCP
  leg), and the registry-driven suites needed edits for an entry without an OpenAPI operation. One context sufficed, so
  the ticket was not split (`decompose-spec mode=extend`).

## Alternatives considered

- **An OpenAPI operation for EP-18** (a request body of JSON-RPC, a 200 of anything): it would break the document's
  "every 4XX is a problem" rule for 400 `-32020` and 404 `-32601`, and describe nothing a client can use.
- **Running the façade through HTTP** (an internal request to the REST route): two request ids, two per-IP counts and
  two settlements for one call; the twin context runs the same hooks in process.
- **The SDK's decorator server** (`MCPServer`): §7.9 rules it out as a second source of tool definitions.
- **Leaving the host and origin answers to the SDK**: they are plain text, against §1.7.
- **Shallow output schemas now**: §7.10 keeps full ones until a target host is found to put `outputSchema` into the
  model's context; the switch is M4a.6's and the spec's.

## Revisit trigger

M4a.6's footprint test, if `tools/list` must fit REQ-C5-26's 6,500 tokens (the shallow-schema switch of §7.10); an
SDK release that changes a pinned probe or lets the host and origin answers carry a problem body; a new current MCP
revision; an endpoint whose tool needs arguments in more than one REST part per call.
