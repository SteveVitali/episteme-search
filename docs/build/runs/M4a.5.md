# Run ledger — M4a.5 (the MCP transport, authentication, catalog, errors and limits)

- **Spec:** `docs/tickets/49_M4a.5__mcp-transport-auth-catalog.md` (+ Part 07 §7.9 whole, §7.10, §7.13 whole, §7.15
  REQ-C5-19 to -24, -27, -29; Part 01 §1.2.1 EP-18, §1.2.3, §1.3, §1.7, §1.14, §1.16 REQ-B1-02, -38, -40, -42; Part 04
  §4.15/§4.16 REQ-A3-22; Part 08 §8.4 "URL keys", §8.5, §8.6; Part 11 §11.1, §11.3, §11.5.1, §11.6)
- **Base:** `build/m4a.4-outbox-signing-retries-suspension` @ 00dda55 (the chain tip). PR #54 was merged to `main` at
  2026-12-22T11:32:36Z (3707832), 33 s after this branch was created, so this PR targets `main` @ 3707832, which
  contains 00dda55.
- **Branch:** `build/m4a.5-mcp-transport-auth-catalog`, created 2026-12-22T11:32:03Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T11:32:03Z
- **Closed:** 2026-12-22T13:05:08Z
- **ci:** pass #55@6505e0e (eval-replay 51061631176; test 51061631235; extraction-gate 51061631409; images 51061631408)

## Boundary read before the start

- `ci: pass #54@00dda55 (test 51043859764; images 51043859643; eval-replay 51043859603)` (`ci-boundary.sh --ticket
  M4a.4 --stack --no-wait`).
- External state: expected (`chain-merged(…, M4a.2, M4a.3)`, pre-authorized). PR #54 open at the read.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`. No external service was called; the
MCP client in every test runs in process against the app (`httpx2.ASGITransport`).

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row is unblocked by this ticket. The late
clauses this contract discharges have no D-row: §11.1 names M4a.5 for REQ-B1-03 (the MCP tools in the scope matrix),
REQ-B1-44 (suspension on `/v1/mcp`), REQ-B2-19 (the MCP tools in the suppression property) and REQ-C6-22 (the MCP
twin); they are discharged here and named in the PR. New rows: D-M4a.5-1 (M4a.6), D-M4a.5-2 (REC.2).

## Requirements

Stamped: REQ-A3-22, REQ-B1-38, REQ-B1-40, REQ-B1-42, REQ-C5-19, REQ-C5-20, REQ-C5-21, REQ-C5-22, REQ-C5-23,
REQ-C5-24, REQ-C5-27, REQ-C5-29. Discharged here (late clauses of §11.1): REQ-B1-03, REQ-B1-44, REQ-B2-19, REQ-C6-22.

1. D1 the transport of §7.9: the `mcp==2.3.0` pins and the low-level `Server`; the stateless manager with SSE, the
   16 KiB limit, the host and origin lists; the exact `POST` route in the app's lifespan; GET and DELETE 405 with
   `Allow: POST`; `Origin`, identity, instructions, capabilities.
2. D2 authentication before the SDK: steps 4 to 6, the URL-key rule with its revocation, the principal on scope state,
   problem bodies with `WWW-Authenticate`; no OAuth metadata.
3. D3 the catalog from the registry: nine tools in §7.10's order with four hints; Draft 2020-12 input schemas,
   closed; `limit`/`first`, `cursor`/`after`; `get_document`'s `oneOf`; descriptions pinned; `outputSchema` from
   OpenAPI; `tools/list` filtered by scope, cache hint, `listChanged: false`.
4. D4 the façade in §7.10's order (lookup, scope, `jsonschema`, mapping, admission and handler, response check,
   `structuredContent` = the `/v1` body); a per-tool renderer dispatch, one deterministic text block until M4a.6.
5. D5 every row of §7.10's error table, with the problem and Ask-refusal text forms.
6. D6 limits and metering: `rate_minute` shared with REST at two counting points; unmetered methods as endpoint 18;
   `tools/call` as its twin with `surface = mcp`.
7. D7 the conformance suite driven by the SDK client, with the legacy-handshake smoke test, in CI's `test` job.

## Acceptance criteria

- AC1 REQ-C5-19: 405 in both eras, 413 at 16,385 bytes, 403 on a bad `Origin`, a foreign `Host` refused.
  *(fixture-verified)*
- AC2 REQ-C5-20: `server/discover`; `tools/list` with `ttlMs`, `cacheScope: "private"`, stable order; `-32020`;
  `-32022`; 404 `-32601`; the probe outcomes pinned by a committed snapshot. *(fixture-verified)*
- AC3 REQ-C5-21, REQ-B1-40: a 2025-11-25 handshake client initializes, then calls a tool, statelessly.
  *(fixture-verified)*
- AC4 REQ-C5-22, REQ-B1-42: REQ-B1-02's table on `/v1/mcp`; the OAuth metadata path 404; a live key in the URL refused
  and revoked. *(fixture-verified)*
- AC5 REQ-C5-23: the registry consistency test over tool names; the descriptor snapshot; the nine tools; `limit` ≤ 25;
  no `sections`. *(engineered)*
- AC6 REQ-C5-24: undeclared property, wrong type, range breach, unknown tool. *(fixture-verified)*
- AC7 REQ-C5-27: one test per row of §7.10's error table. *(fixture-verified)*
- AC8 REQ-C5-29: ledger parity with REST; a mixed REST and MCP rate test. *(fixture-verified)*
- AC9 REQ-B1-38, REQ-A3-22: each tool's `structuredContent` equals the REST body; one request through each surface
  writes the same usage row apart from `surface`. *(fixture-verified)*
- AC10 late clauses REQ-B1-03, REQ-B1-44, REQ-B2-19, REQ-C6-22. *(fixture-verified)*
- AC11 canary: every MCP tool has a case on `structuredContent`. *(fixture-verified)*
- AC12 the universal phase-gate AC. *(agentic)*

## Plan

1. The registry: EP-18 as an entry with a route and no OpenAPI operation (`OUTSIDE_OPENAPI`); `MCP_TOOLS` as a tuple
   per tool in §7.10's order; each twin route names its tool.
2. `es/mcp/catalog.py`: the descriptions, hints and arguments; input schemas from the twins' request models;
   `outputSchema` from the OpenAPI document, self-contained and bare; the mapping to a REST call.
3. `es/mcp/transport.py`: the ASGI route application — host and origin, steps 4 to 6, `Accept`, the lifespan check,
   step 9 for the listing methods — then the SDK's stateless manager; unmetered settlement.
4. `es/mcp/facade.py`: the twin context and §7.10's order over the shared admission chain (`run_steps`) and handler;
   `es/mcp/errors.py` the text forms; `es/mcp/render.py` the dispatch.
5. `es/api/app.py`: the route, the composed lifespan, `render_body` and `as_problem` shared with the façade.
6. Tests: the SDK-client conformance suite with pinned probes and descriptors; the façade's database tests (parity,
   ledger, errors, rate); the scope matrix's MCP leg; the canary case; the suppression property over MCP; the URL-key
   leak case; the registry-driven suites taught that EP-18 has no operation.
7. ADR-065 for the owned decisions.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 REQ-C5-19 transport probes | `tests/contract/test_mcp_conformance.py::test_get_and_delete_are_405_with_allow_post_in_both_eras`, `…::test_a_body_over_16_kib_is_413_and_one_at_the_limit_reaches_json_rpc`, `…::test_a_foreign_origin_or_host_is_refused_and_no_origin_is_allowed`, `…::test_a_client_that_accepts_no_event_stream_is_406` |
| AC2 REQ-C5-20 discover, list, codes, snapshot | `…::test_server_discover_names_the_server_its_version_instructions_and_tools_only`, `…::test_tools_list_is_the_catalog_in_order_with_its_cache_hint_in_both_eras`, `…::test_the_probe_outcomes_are_pinned` (`tests/contract/mcp_probes.json`) |
| AC3 REQ-C5-21, REQ-B1-40 handshake | `…::test_a_handshake_client_initializes_then_calls_a_tool` |
| AC4 REQ-C5-22, REQ-B1-42 keys, OAuth 404, URL key | `…::test_the_key_table_of_req_b1_02_and_suspension_run_on_v1_mcp_before_json_rpc`, `…::test_no_oauth_metadata_is_published`, `tests/db/test_leaks.py::test_a_live_key_in_the_mcp_url_gets_400_before_json_rpc_and_is_dead_on_its_next_call` |
| AC5 REQ-C5-23 catalog | `…::test_the_descriptors_are_pinned_and_their_output_schemas_are_self_contained` (`tests/contract/mcp_tools.json`), `…::test_every_scope_lists_exactly_its_tools`, `tests/unit/test_api_registry.py::test_the_tool_map_is_section_7_10s_and_a_partial_registry_checks_its_part`, `…::test_ep_18_is_routed_but_outside_the_document`, `tests/contract/test_names.py`, `tests/unit/test_mcp_catalog.py::test_the_input_schemas_are_closed_and_take_the_twins_value_rules` |
| AC6 REQ-C5-24 arguments | `…conformance::test_an_unknown_tool_is_invalid_params_and_bad_arguments_are_a_tool_error_naming_each`, `tests/unit/test_mcp_catalog.py::test_the_schema_checks_reasons_name_the_argument_never_its_value` |
| AC7 REQ-C5-27 error table, row 1 | the key table (401, 403 suspended), the origin test (403), the 413 test, `…::test_a_per_address_throttle_is_http_429_before_json_rpc` |
| AC7 row 2 (SDK codes) | the pinned probes (`-32020`, `-32022`, `-32601`) |
| AC7 row 3 (unknown tool) | `…::test_an_unknown_tool_is_invalid_params_and_bad_arguments_are_a_tool_error_naming_each` |
| AC7 row 4 (`inputSchema` failure) | the same test (undeclared, type, range, `oneOf`, item rename) |
| AC7 row 5 (any `/v1` problem) | `tests/db/test_mcp_facade.py::test_the_errors_of_the_engine_are_tool_errors_with_the_problem` (404, `invalid-cursor`, `quota-exceeded` with `Retry after`), `…::test_rate_minute_is_one_budget_across_rest_and_mcp` (`rate-limited`), `…conformance::test_tools_list_is_filtered_by_the_keys_scopes_and_a_hidden_tool_still_answers_insufficient_scope`, `tests/unit/test_mcp_catalog.py::test_the_error_text_forms` |
| AC7 row 6 (Ask refusal) | `tests/db/test_mcp_facade.py::test_an_ask_refusal_is_a_tool_error_unless_it_is_a_partial_answer` |
| AC7 row 7 (`contract-violation`) | `…facade::test_the_errors_of_the_engine_are_tool_errors_with_the_problem` (a planted response check) |
| AC8 REQ-C5-29 | `…facade::test_each_tool_answers_its_rest_twins_body_and_writes_its_ledger_row`, `…::test_discovery_and_the_handshake_settle_as_endpoint_18_unmetered`, `…::test_rate_minute_is_one_budget_across_rest_and_mcp` (both orders), `…conformance::test_a_rate_refusal_on_tools_list_is_http_429` |
| AC9 REQ-B1-38, REQ-A3-22 parity | `…facade::test_each_tool_answers_its_rest_twins_body_and_writes_its_ledger_row`, `…::test_ask_news_and_summarize_document_are_their_twins` (the SDK client validates every result against its `outputSchema`) |
| AC10 REQ-B1-03 | `tests/contract/test_auth_matrix.py::test_the_scope_matrix_over_every_mcp_tool` |
| AC10 REQ-B1-44 | `…conformance::test_the_key_table_of_req_b1_02_and_suspension_run_on_v1_mcp_before_json_rpc` |
| AC10 REQ-B2-19 | `tests/db/test_suppression_reads.py::test_no_suppressed_document_is_served_on_any_page` (surface `rest` and `mcp`) |
| AC10 REQ-C6-22 | `…facade::test_each_tool_answers_its_rest_twins_body_and_writes_its_ledger_row` (same `endpoint_id`, `surface` differs) |
| AC11 canary | `tests/canary/test_canaries.py::test_mcp_tools_carry_no_canary`; coverage cases `endpoint:EP-18` and `mcp:<tool>` ×9 |
| I-8 no tracing span of arguments | `tests/unit/test_mcp_catalog.py::test_the_server_carries_no_tracing_middleware` |

## Progress

- 2026-12-22T11:32:03Z — orient, boundary read, branch created.
- 2026-12-22T12:22:53Z — implementation and tests written and green (`make lint`, `make contract`, `make canary`,
  `make pytest` but for the known poller race); mutation pass; fresh-context review applied; deferral rows opened.
- 2026-12-22T12:46:21Z — the review's test items and three further tests added; mutation pass on the review fixes;
  full verification green again (below, with one local statistics flake).

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 transport of §7.9 | MET | `es/mcp/transport.py`; `es/api/app.py` route and composed lifespan; pins in `pyproject.toml`; AC1–AC3 tests |
| D2 authentication before the SDK | MET | `McpTransport.__call__` runs steps 4–6 before the SDK; `ApiMiddleware` the URL-key rule; AC4 tests |
| D3 catalog from the registry | MET | `es/mcp/catalog.py`; `MCP_TOOLS`; descriptor snapshot; scope listing tests |
| D4 the façade | MET | `es/mcp/facade.py`; parity, ask, summarize tests; render dispatch `es/mcp/render.py` |
| D5 error table | MET | one test per row (test matrix AC7) |
| D6 limits and metering | MET | the rate test both orders, the unmetered rows, the ledger parity |
| D7 conformance suite in `test` | MET | `tests/contract/test_mcp_conformance.py` runs in `make contract`, which CI's `test` job runs (§11.6 "Contract" row); `make mcp-conformance` runs it alone; about 2 s |
| `outputSchema` vs REQ-C5-26's budget | DEFERRED | 18,948 o200k tokens with full schemas; D-M4a.5-1 (M4a.6, which owns the footprint test) |
| `Episteme-Quota` on a streamed `tools/call` | MET-DIFFERENTLY | absent on SSE answers (the twin runs after the response starts); ADR-065 consequences; D-M4a.5-2 (REC.2) |
| Host refusal status | MET-DIFFERENTLY | 403 problem rather than the SDK's 421 (§1.7: every refusal before JSON-RPC is a problem); ADR-065 |
| AC1–AC11 | MET | the test matrix above |
| AC12 universal phase-gate | MET | this ledger, ADR-065, DEFERRALS rows, BUILD_INDEX and LEDGER at close |
| Size budget (≤ 1,600) | EXCEEDED, not split | about 2,300 changed lines excl. snapshots and records (1,160 product, 1,140 tests); one context sufficed (ADR-065) |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` |
| CI (BM-CI-01) | MET at close | `ci:` line read by `ci-boundary.sh`, recorded above |
| Status layers (BM-STATUS-01) | MET | AC layers stated: fixture-verified, engineered, agentic; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | N/A | no gate in this row |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; mutation pass below |
| Harness (BM-HARNESS-01) | MET | header names claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended (DEFERRALS, BUILD_INDEX, LEDGER) |
| Reporting (BM-DIGEST-01) | N/A | no block, gate or banner end at this row (M4a.6 follows under the same banner) |

## Evidence log

- Local, on the test server (PostgreSQL 18.7, port 55441), after the review fixes:
  - `make lint` clean (ruff, format, mypy 586 files, the harness lint with `public` and `host-binding`);
  - `make contract` 411 passed, `shapes: ok` (the conformance suite runs in it, about 2 s on its own);
  - `make canary` 12 passed;
  - `make pytest` 4,705 passed, 1 skipped, 1 failed, then 22 passed. The failure is
    `tests/db/test_limits_db.py::test_after_31_bad_keys_a_known_key_is_served_an_unknown_one_refused_and_a_revoked_known_one_401`:
    `api_statement_calls` went down (39 against 52 + 1), so statistics entries were evicted. The long-lived local
    server held about 96,000 `pg_stat_statements` entries of its 100,000 with 187 deallocations since its start. The
    file passed alone three times (11 passed each). CI starts a fresh server.
  - The run before the last test additions: `make pytest` 4,704 passed, 1 skipped, then 22 passed.
- An earlier full run failed `tests/pipeline/test_poller.py::test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler`
  once (the race ADR-050 records); it passed three times alone and in both later full runs.
- First attempt at CI wiring: a separate `mcp-conformance` step in `.github/workflows/ci.yml` with the suite ignored
  in `make contract` broke `tests/unit/test_workflows.py` and the job-selection tests. Reverted: §11.6's "Contract" row
  already runs in `test`, so the suite stays in `make contract`; `make mcp-conformance` runs it alone.
- `tools/list` footprint, measured with tiktoken o200k (`uv run --extra eval`): 18,948 tokens with full
  `outputSchema` (68,258 characters), 1,775 without. Above REQ-C5-26's 6,500: D-M4a.5-1 for M4a.6.
- Mutation pass, before the review (each against the conformance and façade suites): all six caught — the origin
  check, the surface marking, the unmetered settlement, the `limit` default, the rate step on the listing methods, the
  scope step.
- Fresh-context review (Pass 2), eight items, dispositions:
  1. An `invalid_params` item path was renamed as a whole (`tool_name_of("after.2")`): fixed by renaming the first
     segment; the mutant is equivalent for today's catalog (no list member is renamed), so a unit test drives
     `_renamed` directly and catches it.
  2. A notification (no `id`) was rated and settled: fixed (`_method` reads only requests); the mutant is caught by
     the conformance and façade tests (202 under a refusing rate; no row).
  3. `Episteme-Quota` absent on a streamed `tools/call`: recorded, ADR-065 consequence and D-M4a.5-2 (REC.2).
  4. Step 13 ran before the rendering, so a renderer failure could leave a 200 row behind an error: fixed; the
     renderer-failure test shows a 500 tool error and no row (§8.6 refunds a non-2xx).
  5. `limit: 5.0` (an integer to Draft 2020-12) was sent as `first=5.0`: fixed; the mutant is caught by the unit test.
  6. Any tool's body with a `refusal` member would have been read as an Ask refusal: restricted to `ask_news`; the
     mutant survives as equivalent (no other twin's body has the member).
  7. `get_document`'s `oneOf` was inferred from its having two endpoints: now declared on its `ToolSpec`.
  8. Test weaknesses: the tautological `outputSchema` equality is replaced by a `$ref` closure check (the SDK client
     validates real bodies in the parity tests); the bad-cursor case asserts the exact `invalid-cursor` text; the scope
     matrix's admitted leg asserts `service-unavailable` (no engine in the fixture app); the rate test asserts that
     a `tools/call` writes no endpoint-18 row; `server/discover`'s version is read from `VERSIONS`.
- Added after the review: a per-address 429 on `/v1/mcp` before JSON-RPC (§7.10's first error row); a direct pin of
  `mcp-types==2.3.0` (§7.9's pin row; it was locked at 2.3.0 only as a dependency of `mcp`).
- PR #54 was merged to `main` 33 s after this branch was created; this PR targets `main` (3707832).
- CI at 6505e0e: all four jobs pass. `test` took 9 min 29 s (at the base 00dda55, 9 min 22 s); its contract step took
  1 min 55 s (1 min 51 s at the base), and the MCP conformance suite runs inside it in about 2 s. The job was over
  §11.6's 8 minutes before this ticket; that median is D-M3.4c-1's.

## Evidence report

All twelve ACs met at their stated layers. Two MET-DIFFERENTLY (the streamed `Episteme-Quota`, D-M4a.5-2; the Host
refusal as a 403 problem, ADR-065); one DEFERRED (the `tools/list` footprint, D-M4a.5-1, M4a.6). Late clauses
discharged: REQ-B1-03, REQ-B1-44, REQ-B2-19, REQ-C6-22. The size budget was exceeded (about 2,300 against 1,600) and
not split.
- **ci:** pass #55@6505e0e (eval-replay 51061631176; test 51061631235; extraction-gate 51061631409; images 51061631408)
