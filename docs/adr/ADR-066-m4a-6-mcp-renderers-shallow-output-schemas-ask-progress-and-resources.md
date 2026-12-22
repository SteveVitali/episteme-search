# ADR-066: M4a.6: the MCP renderers and sanitizer, shallow listed output schemas, `ask_news` progress, the document resource and the offline o200k proxy

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.6
- **Requirement ids:** REQ-B1-39, REQ-B1-41, REQ-C5-25, REQ-C5-26, REQ-C5-28, REQ-C5-31 (and the late REQ-B2-02,
  REQ-B2-33, REQ-C4-32, REQ-D1-13)
- **Spec:** Part 07 §7.10 (Resources; `outputSchema`), §7.11, §7.12, §7.13; Part 01 §1.10.2 (EP-02), §1.14; Part 02
  §2.1, §2.13; Part 06 §6.6, §6.7, §6.9, §6.10, §6.12; Part 11 §11.1, §11.5.2

## Context

M4a.5 (ADR-065) left the renderer dispatch filled with one compact JSON line per tool, listed each tool's full
`outputSchema`, and measured the resulting `tools/list` at 18,948 o200k tokens against §7.11's budget of 6,500
(D-M4a.5-1). This ticket owns the per-tool renderers and the sanitizer, and the footprint fixture. It also builds
`ask_news`'s progress and cancellation over MCP, the one resource template, and the footprint test. The contract asks
for an ADR on how the o200k encoding reaches CI, because tiktoken downloads it and the test socket guard refuses that.

## Decision

1. **One sanitizer for every string, three forms** (`es/mcp/render.py`):
   - `inline` for what a publisher, a user or a model wrote, and for server prose. Unicode `Cc`, `Cf`, `Zl` and `Zp`
     characters and whitespace runs become one space, so a value never starts a line of its own. Then each character
     Markdown or HTML would read (`` \ ` * _ [ ] < > | ~ & ``) gets a backslash, so a value cannot forge the ` | `
     separator or a link. What Markdown reads at the start of a line (`#`, `=`, `+`, `-`, and the mark of `1.` or
     `1)`) is escaped too, since a title, a name or a model's sentence may open a line of the grammar. Titles are cut
     at 300 characters before escaping, with no mark added. An argument name in an error's `Invalid:` list is a value
     too (`es/mcp/errors.py`).
   - `token` for ids, cursors, codes, enum values and model ids. A value of `[A-Za-z0-9_.~=-]` only is written raw, so
     a model can copy it back exactly. Any other value is `inline`.
   - `link` for URLs. Cleaned, then a character a URL may not hold raw (space, `<`, `>`, `"`, `` ` ``, `|`, `\`, `^`,
     `{`, `}`, `[`, `]`) is percent-encoded. The result names the same resource and cannot open `[text](url)`.
2. **The grammar's open choices.**
   - Times are UTC to the minute (`2026-06-01T14:05Z`). Match times on one day are `HH:MMZ`.
   - A cached summary is one line, `AI-generated summary ({model}): {text}`. The model is named wherever the body
     carries one (§2.13, §6.12).
   - The opt-out label `publisher opted out of AI use: no summary or Ask` follows the id of a card whose effective
     `ai_input` is `deny`.
   - `get_document` lists up to 20 copies, one line each: `{outlet} | {url} | id {id}`.
   - A `list_monitor_matches` match is a heading line (`matched … | score …`) and the first four lines of the hit
     card, id and opt-out label included. The next page is a `Continue:` line with the cursor.
   - Each list says it is empty in its first line ("No monitors.", "No outlets match.", "No new matches.").
   - Every notice is one `Notice [{code}]: {message}` line, after the body.
   - The footer, `Metadata and links only; article text is never returned. Cite by URL.`, ends the document and
     search tools.
3. **The AI label as a line of its own.** `ai_label` gives the turn's label from its `ai` fields (REQ-C4-32):
   - an answer: `AI-generated answer ({model}).`;
   - a refusal after a call: `AI model {m} was called; its reply is withheld.`;
   - a turn with no call: `No AI model was called; nothing here is AI-generated.`
   An `ask_news` refusal's error text is ADR-065's form, then this label, then the notices.
4. **Shallow listed `outputSchema` (a deviation).** `tools/list` carries the shallow form:
   - the root object's members, each with its JSON type only, `required` and `additionalProperties: false`;
   - `get_document`'s `oneOf` keeps one branch per twin.
   The full, self-contained schema of ADR-065 decision 9 stays on `CatalogTool.full_output_schema`. Every tool result
   in the suites is validated against it: `tests/support/mcp.py`'s session wrapper checks success results and Ask
   refusal turns against it, and error results against the Problem schema. `tools/list` is 2,468 o200k tokens; with
   the full schemas it is 18,991 (`tests/contract/test_mcp_footprint.py`). This meets REQ-C5-26's 6,500 and keeps
   REQ-B1-39's "derived from OpenAPI". It deviates from §7.10's sentence, which keeps full schemas unless a host puts
   `outputSchema` into the model's context. It also deviates from §7.11's budget row, which is written for full
   schemas, and from the contract's out-of-scope line. D-M4a.6-1 takes the choice to the operator.
5. **Progress** (§7.12).
   - The engine reports its stages through a hook, `es.llm.ask.Progress`: `retrieving` when the turn starts,
     `generating` inside the Claude slot before the call, and `checking citations` after it. A turn that abstains
     before a call reports `retrieving` only.
   - The façade passes the hook to EP-06's handler in the twin context (`ASK_PROGRESS`) only when the client sent a
     `progressToken`.
   - `es.mcp.facade.AskProgress` sends the stages in order from one task, with a rising count. The hook never waits.
     It repeats `generating` every 10 s until the next stage.
   - On success the reporter drains (at most 1 s), so the result follows the last notification. On a problem the
     drain and the settlement run shielded, so a close in that window cannot skip the settlement. On cancellation the
     reporter is cancelled. A send that fails is dropped.
   - Messages are the three fixed strings, never content.
6. **Keep-alive and cancellation are the SDK's.**
   - The pinned SDK pings every 15 s in both eras (`_SSE_PING_INTERVAL`; `sse_starlette`'s default). A test pins both
     values.
   - A closed response stream cancels the handler, and the engine's own cancellation path cancels the Claude stream
     and settles the spend (M3.5, M3.6; §6.9).
   - `ask_concurrent` is the twin's admission step, so REST and MCP share it.
7. **The document resource.**
   - One template, `episteme://v1/documents/{document_id}` (`application/json`). `resources/templates/list` lists it
     only to a key that may call `get_document`. `resources/list` is empty.
   - `resources/read` runs EP-02's entry on a twin context: scope, then validation to the daily quota, the handler,
     the response render, and settlement with `surface = mcp`. It answers EP-02's body, so it uses one `read_daily`
     unit.
   - A problem is a JSON-RPC error with the problem body in `data`: `-32602` for a 400, 403 or 404, `-32603`
     otherwise.
   - A URI outside the template is `-32602` with `invalid_params` naming `uri`.
   - No tool result carries a `resource_link`.
8. **The o200k proxy is a committed file.** `data/tokenizers/o200k_base/o200k_base.tiktoken.gz` is the tiktoken 0.14.0
   encoding file, compressed, with its MIT licence and a notice (root `NOTICE`). `tests/support/footprint.py` checks
   two hashes before use: the gzip's sha256 and the raw file's, which is tiktoken's own `expected_hash`. It then seeds
   tiktoken's cache in a temporary directory, so no test downloads it. tiktoken is pinned in the `dev` extra only; the
   product does not import it.
9. **The footprint fixture.** `tests/fixtures/mcp/footprint_search.json` holds 40 synthetic 10-hit `search_news`
   bodies from a fixed seed (20261222). About 20% of the cards have summaries, 5% are opted out, and copies and
   authors vary. The test requires the committed file to equal a rebuild, and each page to validate against EP-01's
   full schema. The figures are mean 1,297.1, p95 1,430 and max 1,522, against 1,500 and 1,800.

## Consequences

- A model reading only `content` sees the same facts as `structuredContent`, labelled and inert. The golden files
  (`tests/contract/mcp_golden/`) pin every tool's text. A change to the grammar shows in the golden diff.
- A host that puts `outputSchema` into the model's context sees types one level deep, not the value rules.
  `structuredContent` itself is unchanged.
- The change is 1,662 lines, over the contract's 1,300. That count leaves out the golden files, the footprint
  fixture, the encoding file, `uv.lock` and the records under `docs/`. Most of the overage is the four new suites, the
  fixture generator and the session wrapper.
- The footprint test counts `tools/list` as the SDK's client re-serialises it, not the wire bytes. The margin
  (2,468 against 6,500) leaves room for that difference.
- `Episteme-Quota` stays absent on a streamed `tools/call` (D-M4a.5-2). The resource read adds no new case.

## Alternatives considered

- *Keep the full schemas and fail the budget.* This leaves REQ-C5-26 red and the M4a exit criterion unmet.
- *Strip descriptions, titles, examples, defaults and value keywords from the full schemas.* 12,804 tokens, still about twice the budget.
- *Amend the budget mid-chain.* That needs the operator, through the manifest's amendment protocol. D-M4a.6-1 asks for
  it.
- *Download the encoding in CI with a cache.* This puts a network fetch in `test`, which I-5 and the socket guard
  forbid, and makes the first run depend on a CDN.
- *Escape with HTML entities, or strip markup characters.* Entities are themselves markup. Stripping loses the
  characters. Backslash escaping also changes the text (`AT\&T`, `snake\_case`), so `content` is not byte-equal to
  `structuredContent`. That is the price of "none in a value is interpreted": a Markdown host shows the escaped form as
  the original, and a model that must quote a value exactly has it in `structuredContent`.

## Revisit trigger

- The operator decides D-M4a.6-1: a ratified shallow default, or an amended budget with full schemas listed again.
- M4c.7 records that a target host shows the model `structuredContent` only (§7.11's revisit).
- tiktoken changes its file format or hash.
