# M4a.6: MCP rendering, `ask_news`, resources, footprint

Implements `docs/tickets/50_M4a.6__mcp-rendering-ask-news-resources.md`. Spec: Part 07 §7.10 (Resources,
`outputSchema`), §7.11, §7.12, §7.13, §7.15; Part 01 §1.10.2, §1.14, §1.16; Part 02 §2.1, §2.13; Part 06 §6.6, §6.7,
§6.9, §6.10; Part 11 §11.1, §11.5.2. Decision record: ADR-066. Base: `main` @ 679f05d (PR #55 merged); the branch
forks from the chain tip 6377dec, which is in it. M4a's last row: the stage's exit report is
`docs/build/readouts/M4a-EXIT.md` (PENDING, for the operator).

**Requirement ids:** REQ-B1-39, REQ-B1-41, REQ-C5-25, REQ-C5-26, REQ-C5-28, REQ-C5-31.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B2-02**, MCP tools: the body canary is in neither `content` nor `structuredContent` of any tool, nor in a
  document resource read.
- **REQ-B2-33**, tool descriptions: the two LLM tools' descriptions carry the short accuracy notice, read from the
  descriptor snapshot.
- **REQ-C4-32**, the MCP leg: `content` and `structuredContent` carry the AI label and model fields of the turn, a turn
  without a call included.
- **REQ-D1-13**, the MCP leg: an MCP Ask with a slow fake model ends within the deadline. The startup check rejects
  91.

The last two have no D-row to flip. The operator approved the late-closing table as §11.1 clauses on 2026-12-03, so
M3.5 and M3.6 opened none.

## Summary

- Every tool's `content` now follows §7.11's grammar. Each value is sanitized and escaped before it is printed:
  - control and format characters and whitespace runs become one space;
  - Markdown and HTML characters, and what Markdown reads at a line's start, are escaped;
  - titles are cut at 300 characters;
  - URLs are percent-encoded where a raw character could be read.
- Labels and notices: AI output is labelled with its model, every notice is printed, and opted-out documents carry the
  opt-out label. Golden files pin each tool's text.
- `ask_news` progress: with a progress token the client sees `retrieving`, then `generating` every 10 s, then
  `checking citations`. Without one, the SDK's 15 s keep-alive holds the stream.
- `ask_news` cancellation and limits: a closed stream cancels the Claude stream and settles the spend. The deadline
  gives a tool error in time. `ask_concurrent` is one limit across REST and MCP.
- One resource template, `episteme://v1/documents/{document_id}`, is read through EP-02. It costs one `read_daily`
  unit, with `surface = mcp`. A problem comes back as a JSON-RPC error with the problem in `data`.
- The footprint budgets hold on a committed fixture with an offline o200k proxy:
  - `search_news` content: mean 1,297.1 against a budget of 1,500, and p95 1,430 against 1,800;
  - `tools/list`: 2,468 tokens against 6,500, with shallow listed output schemas (see below).

## What changed

- `es/mcp/render.py`: the sanitizer (`inline`, `token`, `link`), a renderer per tool, `ai_label`.
- `es/mcp/catalog.py`: `shallow_output_schema`. `CatalogTool.full_output_schema` keeps the full form.
- `es/llm/ask.py`: a progress hook at the three stages. `es/api/routes/ask.py` passes it in from the context.
- `es/mcp/facade.py`:
  - `AskProgress`: one sender task, `generating` repeated, a bounded drain before the result, cancel on close;
  - `read_resource`;
  - the error path's drain and settlement are shielded;
  - an Ask refusal's text carries the AI label.
- `es/mcp/transport.py`: the resources capability, the template (listed by scope), the read handler, and the progress
  sender.
- `es/mcp/errors.py`: argument names in the `Invalid:` list are sanitized.
- `data/tokenizers/o200k_base/`: tiktoken 0.14.0's o200k encoding (gzip), with its MIT licence and a notice. It is
  hash-checked before use. `tiktoken==0.14.0` is in the `dev` extra only.
- Tests:
  - `tests/contract/test_mcp_rendering.py`, with `mcp_golden/` (14 cases);
  - `tests/contract/test_mcp_footprint.py`, with `tests/fixtures/mcp/footprint_search.json` and
    `tests/support/footprint.py`;
  - `tests/db/test_mcp_ask.py` and `tests/db/test_mcp_resources.py`;
  - `tests/support/mcp.py`, which validates every result against its full schema or the Problem schema;
  - conformance additions, with `mcp_output_schemas.json` pinning the listed forms;
  - the canary's resource reads.

## Design decisions (ADR-066)

- **Shallow listed `outputSchema` (a deviation).** With §7.10's full schemas, `tools/list` is 18,991 o200k tokens,
  and 12,804 even with descriptions and value keywords stripped. REQ-C5-26's budget is 6,500. So the listed form is
  each top-level member with its JSON type, closed, with `get_document`'s `oneOf` kept. The full form stays on the
  catalog, and every suite result is validated against it. This departs from §7.10's sentence, from §7.11's
  full-schema budget row and from the contract's out-of-scope line. **D-M4a.6-1 (REC.2) takes it to the operator:**
  ratify the shallow form, or amend the budget and list full schemas again.
- **Sanitizer forms.** `inline` escapes with a backslash, so `content` is not byte-equal to `structuredContent`. That
  is the cost of "none in a value is interpreted". `token` leaves ids raw, so a model can copy them back. `link`
  percent-encodes what a URL may not hold raw, including `[` and `]`.
- **Grammar choices:** times are UTC to the minute; up to 20 copies on `get_document`; a match is a heading line plus
  four card lines; each empty list says so in its first line; the footer is on the document and search tools.
- **AI label lines** for an answer, a withheld reply and a turn with no call.
- **Progress** comes from the engine's hook, through one task, and messages are fixed strings. Keep-alive and
  cancellation are the SDK's.
- **The resource** runs EP-02's admission and settlement on a twin context: `-32602` for 400, 403 and 404, else
  `-32603`.
- **The o200k file is committed**, because tiktoken's download is refused by the test socket guard (I-5).
- **Size:** 672 product lines and 982 test lines against a budget of 1,300 (golden files, snapshots, the fixture and
  the encoding excluded). Not split; one context sufficed.

## Findings recorded for later rows

- **D-M4a.5-1 is DONE.** The footprint test passes, with `tools/list` at 2,468 tokens.
- **D-M4a.6-1 (REC.2)** is opened for the shallow listed schemas (above).
- **The M4a exit report** finds §11.1's row met, items 1 to 7, at the fixture-verified layer. The contract's added
  clause, "no OPEN kind-H row of M4a.1 to M4a.5", is **not met**:
  - D-M4a.1-4, the space-switch transaction, is owned by M4c.6;
  - D-M4a.4-1, the production worker's secret mounts, is owned by M4c.3a.
  Both are handoffs that no M4a ticket can close.

## Verification

- Local runs on a test server started from the recipe for this run (PostgreSQL 18.7):
  - ruff, format and mypy clean (591 files); `make lint-harness` clean, with `public`;
  - `make pytest`: 4,721 passed, 1 skipped;
  - `make contract`: 450 passed, `shapes: ok`;
  - `make canary`: 12 passed, coverage `violations: []`.
- An earlier full run lost database connections under host load: 308 failures and errors, all `server closed the
  connection unexpectedly`. They passed on rerun (353 passed), and both later full runs were green.
- Mutation pass: five mutants, all caught:
  - line-start escaping removed;
  - `[`/`]` left raw in links;
  - no `generating` repeat;
  - full schemas listed;
  - 404 mapped to `-32603`.
- An independent fresh-context review found no blockers. It raised 4 should-fix items and 6 nits. The fixes:
  - line-start Markdown is escaped;
  - brackets in links are percent-encoded;
  - an `ask_concurrent` test runs across surfaces;
  - the error-path settlement is shielded;
  - argument names are sanitized;
  - the shallow schemas are pinned in a snapshot.
  The rest are accepted, with reasons in the run ledger.
- CI at c0a13f3: all four jobs pass (`pass #56@c0a13f3 (test 51077474318; images 51077474120; eval-replay 51077474159; extraction-gate 51077474638)`). `test` took 8 min 8 s, and its contract step 1 min 42 s.
- No external service was called. No production mutation.

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C5-25 | fixture-verified | golden files per tool and the rule checks (`tests/contract/test_mcp_rendering.py`); REST/MCP parity with `content == render(body)` (`tests/db/test_mcp_facade.py`); the canary over `content`; hostile titles, names, sentences and URLs render inert |
| REQ-C5-26 | fixture-verified | `tests/contract/test_mcp_footprint.py`: mean 1,297.1 ≤ 1,500, p95 1,430 ≤ 1,800, `tools/list` 2,468 ≤ 6,500 (shallow listed schemas, D-M4a.6-1) |
| REQ-C5-28 | fixture-verified | `tests/db/test_mcp_ask.py`: progress in both eras; keep-alive; a socket closed at 1 s cancels the fake stream and settles it; the deadline fires; `ask_concurrent` both ways |
| REQ-C5-31, REQ-B1-41 | fixture-verified | `tests/db/test_mcp_resources.py`; the scope-filtered template and the capability (conformance); no `resource_link` (rendering, and the session wrapper's one-text-block check) |
| REQ-B1-39 | fixture-verified | every result through the SDK session is validated against its full `outputSchema` or the Problem schema; golden files; M4a.5's error-path tests |
| REQ-B2-02, REQ-B2-33 | fixture-verified | `tests/canary/test_canaries.py::test_mcp_tools_carry_no_canary`; `tests/contract/test_mcp_conformance.py::test_the_llm_tools_descriptions_carry_the_short_accuracy_notice` |
| REQ-C4-32, REQ-D1-13 (MCP legs) | engineered | `tests/db/test_mcp_ask.py::test_the_ai_label_and_model_are_in_content_and_structured_content`, `…::test_the_deadline_fires_and_a_slow_model_ends_within_it`; `tests/unit/test_limits.py::test_the_ask_deadline_fits_under_the_proxys_write_timeout` |
| M4a exit | agentic | `docs/build/readouts/M4a-EXIT.md`: §11.1's row met; the added kind-H clause not met (D-M4a.1-4, D-M4a.4-1) |
| Phase gate | agentic | run ledger, ADR-066, DEFERRALS (D-M4a.5-1 DONE, D-M4a.6-1), BUILD_INDEX, LEDGER |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
