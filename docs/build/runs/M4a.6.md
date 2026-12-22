# Run ledger — M4a.6 (MCP rendering, `ask_news`, resources, footprint)

- **Spec:** `docs/tickets/50_M4a.6__mcp-rendering-ask-news-resources.md` (+ Part 07 §7.10 Resources and
  `outputSchema`, §7.11 whole, §7.12 whole, §7.13, §7.15 REQ-C5-25, -26, -28, -31; Part 01 §1.10.2, §1.14, §1.16
  REQ-B1-39, -41; Part 02 §2.1, §2.13; Part 06 §6.6, §6.7, §6.9, §6.10; Part 09 §9.5 for context; Part 11 §11.1,
  §11.5.2)
- **Base:** `build/m4a.5-mcp-transport-auth-catalog` @ 6377dec (the chain tip). PR #55 was merged to `main` at
  2026-12-22T13:17:23Z (679f05d), which contains 6377dec, so this PR targets `main`.
- **Branch:** `build/m4a.6-mcp-rendering-ask-news-resources`, created 2026-12-22T13:37:42Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T13:16:38Z
- **Closed:** 2026-12-22T14:22:39Z
- **ci:** pass #56@c0a13f3 (test 51077474318; images 51077474120; eval-replay 51077474159; extraction-gate 51077474638)

## Boundary read before the start

- `ci: pass #55@6377dec (images 51065011543; eval-replay 51065011666; test 51065011631; extraction-gate
  51065011697)` (`ci-boundary.sh`, M4a.5).
- External state: expected, chain-merged under the pre-authorized `ext:merge-in-order`. `origin/main` was at 3707832
  at the read; PR #55 merged later, at 13:17:23Z.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless), so there is no switch.

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`. No external service was called. The
MCP client in every test runs in process against the app, and the o200k encoding is a committed file.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row.
- D-M4a.5-1 (the `tools/list` footprint, kind H, closer M4a.6) is closed here: DONE, with the footprint test's
  evidence.
- The late clauses REQ-C4-32 and REQ-D1-13 are §11.1 clauses since the operator's 2026-12-03 approval of the
  late-closing table (the manifest's note under it). So no `D-M3.5-<n>` or `D-M3.6-<n>` row exists to flip (a grep
  finds none), and both are discharged through this ticket's ACs.
- New row: D-M4a.6-1 (kind D, REC.2), for the shallow listed `outputSchema`.

## Requirements

Stamped: REQ-B1-39, REQ-B1-41, REQ-C5-25, REQ-C5-26, REQ-C5-28, REQ-C5-31. Discharged here (§11.1 clauses):
REQ-B2-02 (MCP tools), REQ-B2-33 (tool descriptions), REQ-C4-32 (the MCP leg), REQ-D1-13 (the MCP leg).

1. D1 a renderer per tool in M4a.5's dispatch, after §7.11's grammar and its rules: every notice printed, AI output
   labelled with the model, strings sanitized and titles cut at 300, no Markdown or HTML emitted or interpreted, the
   opt-out label. Golden files per tool.
2. D2 every tool result in the suites validated against its `outputSchema`.
3. D3 `ask_news`:
   - progress at the three stages when a token is sent, with `generating` every 10 s;
   - the SDK keep-alive every 15 s, and the deadline;
   - one complete turn;
   - a closed stream cancels the handler and the Claude stream, and settles;
   - `ask_concurrent` across REST and MCP.
4. D4 the resource template, read through EP-02 (endpoint 2, `read_daily`, `surface = mcp`):
   - `resources/list` empty;
   - problems as `-32602` or `-32603` with the problem in `data`;
   - no `resource_link`.
5. D5 the footprint CI test on a committed fixture with the o200k proxy.
6. D6 the M4a exit report.

## Acceptance criteria

- AC1 REQ-C5-25: golden files per tool; REST/MCP parity; the body canary covers `content`; a title with control
  characters and Markdown renders inert. *(fixture-verified)*
- AC2 REQ-C5-26: a CI test computes both budgets on the committed fixture, and both hold. *(fixture-verified)*
- AC3 REQ-C5-28, with a fake streaming LLM: progress is seen; a socket closed at 1 s cancels the fake stream; the
  deadline fires. *(fixture-verified)*
- AC4 REQ-C5-31, REQ-B1-41: `resources/templates/list` and `resources/read` tests; list results carry no
  `resource_link`. *(fixture-verified)*
- AC5 REQ-B1-39: schema validation of every tool result in the suites, golden files, error-path tests; problems and
  invalid arguments are `isError: true`; an unknown tool is `-32602`. *(fixture-verified)*
- AC6 late clauses: REQ-B2-02, the body canary in neither `content` nor `structuredContent`; REQ-B2-33, the two LLM
  tools' descriptions carry the short accuracy notice. *(fixture-verified)*
- AC7 M4a exit (§11.1) and the exit report in `docs/build/readouts/`. *(agentic, fixture-verified)*
- AC8 REQ-C4-32's MCP leg: `content` and `structuredContent` carry the AI label and model fields, a turn without a call
  included. *(engineered)*
- AC9 REQ-D1-13's MCP leg: an MCP Ask with a slow fake model ends within the deadline; the startup check rejects 91.
  *(engineered)*
- AC10 the universal phase-gate AC. *(agentic)*

## Plan

1. `es/mcp/render.py`: the sanitizer (`inline`, `token`, `link`) and §7.11's grammar per tool; `ai_label`.
2. `es/mcp/catalog.py`: measure the full-schema `tools/list`, then choose. It was 18,991 tokens, so the listed form
   is shallow, the full form is kept on `CatalogTool`, and ADR-066 decision 4 records the choice.
3. `es/llm/ask.py`: a progress hook at the three stages. `es/api/routes/ask.py` passes it from the context.
   `es/mcp/facade.py`: `AskProgress`, the reporter's drain and cancel, and the resource read.
   `es/mcp/transport.py`: the template and its handlers, and the progress sender.
4. The o200k file committed with its licence, hash-checked; tiktoken in `dev`.
5. Tests:
   - golden and rule tests;
   - the footprint fixture and its test;
   - the Ask progress, keep-alive, cancel, deadline, concurrency and label tests;
   - the resource tests;
   - the session wrapper's schema check;
   - the conformance additions, and the canary's resource reads.
6. ADR-066, the deferral rows, and the exit report.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 golden per tool | `tests/contract/test_mcp_rendering.py::test_every_tool_has_a_golden_case`, `…::test_each_case_renders_its_golden_file` (`tests/contract/mcp_golden/`, 14 cases) |
| AC1 the rules | `…::test_every_rule_of_every_tool_holds` (no empty line, no control character, notices once at the end, opt-out label, summary label, no unescaped markup, nothing Markdown reads at a line's start) |
| AC1 inert values | `…::test_a_hostile_title_renders_inert`, `…::test_values_that_open_a_line_render_inert`, `…::test_titles_are_cut_at_300_characters_and_values_cleaned` |
| AC1 parity | `tests/db/test_mcp_facade.py::test_each_tool_answers_its_rest_twins_body_and_writes_its_ledger_row` (`content` == `render(body)`), `…::test_ask_news_and_summarize_document_are_their_twins` |
| AC1, AC6 canary | `tests/canary/test_canaries.py::test_mcp_tools_carry_no_canary` (`content`, `structuredContent`, resource reads) |
| AC2 | `tests/contract/test_mcp_footprint.py` (4 tests: the fixture equals a rebuild, the proxy's counts, content mean and p95, `tools/list`) |
| AC3 progress | `tests/db/test_mcp_ask.py::test_progress_reports_each_stage_and_repeats_generating` (both eras), `…::test_an_abstained_turn_reports_retrieving_only` |
| AC3 keep-alive | `…::test_without_a_token_no_progress_is_sent_and_the_keep_alive_holds_the_stream`, `…::test_the_sdk_keeps_alive_every_15_s_in_both_eras` |
| AC3 cancel and settlement | `…::test_a_socket_closed_at_1_s_cancels_the_claude_stream_and_settles_it` |
| AC3 deadline, AC9 | `…::test_the_deadline_fires_and_a_slow_model_ends_within_it`; the startup check that rejects 91: `tests/unit/test_limits.py::test_the_ask_deadline_fits_under_the_proxys_write_timeout` |
| AC3 quotas | `…::test_ask_concurrent_spans_rest_and_mcp` |
| AC8 | `…::test_the_ai_label_and_model_are_in_content_and_structured_content`; `tests/db/test_mcp_facade.py::test_an_ask_refusal_is_a_tool_error_unless_it_is_a_partial_answer` |
| AC4 | `tests/db/test_mcp_resources.py` (4 tests: the template and no resource, both eras; the read is EP-02's body with its ledger row; problems as JSON-RPC errors; the lists settle as endpoint 18), `tests/contract/test_mcp_conformance.py::test_the_template_is_listed_to_a_key_that_reads_documents_and_a_hidden_read_is_insufficient_scope`, `…::test_server_discover_names_the_server_its_version_instructions_tools_and_resources_only`, `tests/contract/test_mcp_rendering.py::test_list_results_carry_no_resource_link_and_one_text_block` |
| AC5 | `tests/support/mcp.py` (`result_violations`: every result through `mcp_session` against the full schema or the Problem schema, one text block), `tests/contract/test_mcp_conformance.py::test_the_descriptors_are_pinned_and_their_output_schemas_are_shallow_and_full` (`mcp_output_schemas.json`), M4a.5's error-path tests |
| AC6 REQ-B2-33 | `tests/contract/test_mcp_conformance.py::test_the_llm_tools_descriptions_carry_the_short_accuracy_notice` |
| AC7 | `docs/build/readouts/M4a-EXIT.md` |

## Progress

- 2026-12-22T13:16:38Z: orient, boundary read, deferrals read.
- 2026-12-22T13:37:42Z: implementation and tests written; lint, format and mypy clean; the branch created over the
  working tree.
- 2026-12-22T13:46:58Z: ADR-066; the fresh-context review started while the suites ran.
- 2026-12-22T14:01:53Z: the review's items applied; full verification green; mutation pass.
- 2026-12-22T14:03:02Z: code committed (76e1493, d93dcda, f4ee7b1); exit report and records.

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 renderers and sanitizer | MET | `es/mcp/render.py`; AC1 tests |
| D2 schema validation of every result | MET | `tests/support/mcp.py`; results outside the session wrapper (raw probes, the raw SSE driver) are protocol probes, and resource reads are compared equal to EP-02's validated REST body |
| D3 `ask_news` | MET | AC3 tests; `ask_concurrent` both ways |
| D4 resources | MET | AC4 tests |
| D5 footprint | MET-DIFFERENTLY | both budgets hold, with shallow listed `outputSchema` (§7.10/§7.11 name full schemas): ADR-066 decision 4, D-M4a.6-1 (REC.2) |
| D6 exit report | MET (report written); exit clause partly NOT MET | §11.1's row holds; the contract's added clause does not, because D-M4a.1-4 (M4c.6) and D-M4a.4-1 (M4c.3a) stay OPEN as handoffs (`M4a-EXIT.md`) |
| Out of scope: "Switching to shallow output schemas" | DEVIATED | the budget could not hold otherwise; recorded rather than amended (ADR-066, D-M4a.6-1) |
| AC1–AC6, AC8, AC9 | MET | the test matrix |
| AC7 | MET with a caveat | the exit report states the unmet clause |
| AC10 universal phase-gate | MET | this ledger, ADR-066, DEFERRALS, BUILD_INDEX and LEDGER at close |
| Size budget (≤ 1,300) | EXCEEDED, not split | 1,662 changed lines without the golden files, the snapshots, the fixture, the encoding, `uv.lock` and `docs/` (672 product, 982 tests, 8 other); one context sufficed |
| Clock (BM-CLOCK-01) | MET | every date from `date -u`; `Started` is the session's first record |
| CI (BM-CI-01) | MET at close | the `ci:` line read by `ci-boundary.sh` |
| Status layers (BM-STATUS-01) | MET | AC layers stated; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | N/A | no gate in this row; the exit report is PENDING for the operator |
| Production (BM-PROD-01) | MET | no production mutation; no external call |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; mutation pass below |
| Harness (BM-HARNESS-01) | MET | the header names claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended (DEFERRALS: one status cell flipped, one row added; BUILD_INDEX; LEDGER) |
| Reporting (BM-DIGEST-01) | MET at close | the last row under the M4a banner: the digest is written |

## Evidence log

- Local, on a test server started from the recipe for this run (PostgreSQL 18.7, port 55446), on the final tree:
  - `ruff format --check` and `ruff check` clean; `mypy` clean over 591 files; `make lint-harness` clean (with
    `public`).
  - `make pytest`: 4,721 passed, 1 skipped (349.86 s).
  - `make contract`: 450 passed, `shapes: ok (0 problem(s))`.
  - `make canary`: 12 passed; coverage `violations: []`.
- The first full run on the fresh server had 9 failed and 299 errors, all `server closed the connection
  unexpectedly`, while the host was loaded by other builds. The server's log shows no crash. `--lf` then gave 353
  passed, and both later full runs were green.
- Footprint (`build/footprint/report.json`): content mean 1,297.1, p95 1,430, max 1,522 over 40 pages; `tools/list`
  2,468 tokens, and 18,991 with the full schemas. Stripping descriptions, titles, examples, defaults and value
  keywords from the full schemas leaves 12,804 (a one-off measurement script, not committed).
- Mutation pass. Each mutant was killed by the named suite:
  - no line-start escaping: rendering, 1 failed;
  - `[`/`]` raw in links: rendering, 1 failed;
  - no `generating` repeat: `test_mcp_ask -k repeats`, 2 failed;
  - full schemas listed: footprint, 1 failed;
  - 404 mapped to `-32603`: resources, 1 failed.
- Fresh-context review (Pass 2): no blockers; 4 should-fix and 6 nits. Dispositions:
  1. Markdown at the start of a line was not escaped (a title `# …`, a monitor named `1. …`). Fixed: `inline`
     escapes `#`, `=`, `+`, `-` and the mark of `1.`/`1)` at a value's start. Tests: a new test, and a rule check over
     every golden.
  2. `link` left `[`/`]` raw, so a publisher URL could form `[text](url)`. Fixed: both are percent-encoded, with a
     test.
  3. The exit clause on kind-H rows cannot be met, and no D-M3.5/D-M3.6 rows exist. The exit report states the first;
     this ledger and the PR state the second.
  4. No test of `ask_concurrent` across surfaces. Added, in both directions.
  5. A close during the error path's drain could skip the settlement. Fixed: the drain and the settlement are
     shielded.
  6. The drain can eat the deadline margin when a send is stuck. Accepted: it is bounded at 1 s and only a stuck send
     reaches it. ADR-066 states the bound.
  7. Results outside the session wrapper are not schema-checked. Accepted: those are protocol probes, and resource
     reads equal EP-02's validated REST body.
  8. Argument names reached the error text unsanitized. Fixed in `problem_text`, with a test.
  9. The escaping trade-off. ADR-066 now owns it.
  10. The footprint test counts the client's re-serialisation. Accepted, given the margin; ADR-066 notes it.
  - The shallow schemas were not snapshot-pinned. Fixed: `tests/contract/mcp_output_schemas.json`.

## Evidence report

AC1 to AC6, AC8 and AC9 are met at their stated layers. AC7 is met with a caveat, and AC10 is met.
- MET-DIFFERENTLY: the footprint. It holds with shallow listed output schemas (ADR-066 decision 4, D-M4a.6-1 for
  REC.2), which also departs from the contract's out-of-scope line.
- The M4a exit report finds §11.1's row met. The contract's added clause is not met: D-M4a.1-4 (M4c.6) and D-M4a.4-1
  (M4c.3a) stay OPEN as handoffs.
- Deferrals: closed D-M4a.5-1; opened D-M4a.6-1. Late clauses discharged: REQ-B2-02, REQ-B2-33, REQ-C4-32 and
  REQ-D1-13.
- The size budget was exceeded (1,662 lines against 1,300) and the ticket was not split.
- CI at c0a13f3: all four jobs pass. `test` took 8 min 8 s; its contract step took 1 min 42 s.
- **ci:** pass #56@c0a13f3 (test 51077474318; images 51077474120; eval-replay 51077474159; extraction-gate 51077474638)
