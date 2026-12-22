# M4a exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row, and the contract's added clause. The
`Evidence` section gives one line per criterion, with its ticket, tests, the `date -u` of the read and the layer
reached. The agent-drafted block holds the verdict per criterion, the open deferrals scoped to the stage and the
landing state read. Nothing here claims a merge: the landing barrier is the operator's act (§11.1). M4a.6 writes it
as M4a's last row (contract deliverable 6).

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M4a: "Part 07's suites pass: the state machine, the sweep kill test, the SSRF table,
the signature vector, MCP conformance through the SDK client, and the footprint budgets. The canary covers webhooks and
MCP `content` and `structuredContent`."

The M4a.6 contract adds: "no `OPEN` kind-H row of M4a.1 to M4a.5 remains."

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-22T13:52Z to 2026-12-22T14:02Z on the build machine, from the tree at
`build/m4a.6-mcp-rendering-ask-news-resources` (76e1493 and d93dcda over 6377dec). The test database was started from
the recipe (`make testdb`, port 55446) for this run. Results: `make pytest` 4,721 passed and 1 skipped; `make contract`
450 passed, with `shapes check` ok and 0 problems; `make canary` 12 passed. CI on this PR is in the run ledger
(`docs/build/runs/M4a.6.md`, `ci:` line).

- (1) The state machine (M4a.1, REQ-C5-08): `tests/unit/test_monitor_rules.py::test_the_status_table_is_section_7_4s`
  and `::test_ep11_plans_follow_the_event_table`, and `tests/db/test_monitor_lifecycle.py`, including
  `::test_account_suspension_and_unsuspension_keep_three_and_three`. Passed in `make pytest` (2026-12-22T14:01Z).
  Layer: fixture-verified.
- (2) The sweep kill test (M4a.2, REQ-C5-02):
  `tests/db/test_monitor_sweep.py::test_a_worker_killed_mid_window_leaves_no_duplicate_and_no_gap`. Passed in
  `make pytest` (2026-12-22T14:01Z). Layer: fixture-verified.
- (3) The SSRF table (M4a.3): `tests/unit/test_ssrf.py::test_the_static_table` and `::test_the_address_table`, and
  `tests/db/test_monitor_url_guard.py`. Passed in `make pytest` (2026-12-22T14:01Z). Layer: fixture-verified.
- (4) The signature vector (M4a.1, M4a.4; REQ-C5-10):
  `tests/unit/test_monitor_rules.py::test_the_secret_and_signature_test_vector_byte_for_byte` and
  `tests/unit/test_webhook_wire.py::test_the_test_vector_holds_byte_for_byte_through_the_body_and_the_header`. Passed
  in `make pytest` (2026-12-22T14:01Z). Layer: fixture-verified.
- (5) MCP conformance through the SDK client (M4a.5, M4a.6): `tests/contract/test_mcp_conformance.py`, 19 tests. They
  drive the SDK's own client in both eras, with pinned probes, descriptors and listed output schemas. Every result is
  also validated against its full `outputSchema` or the Problem schema (`tests/support/mcp.py`). They ran in
  `make contract` (2026-12-22T14:01Z), and in CI's `test` job. Layer: fixture-verified.
- (6) The footprint budgets (M4a.6, REQ-C5-26): `tests/contract/test_mcp_footprint.py`, on the committed fixture
  `tests/fixtures/mcp/footprint_search.json` (40 pages of 10 hits) with the offline o200k proxy. The 10-hit
  `search_news` `content` has mean 1,297.1 (budget 1,500), p95 1,430 (budget 1,800) and max 1,522. `tools/list` is
  2,468 tokens (budget 6,500) with the shallow listed `outputSchema` of ADR-066, and 18,991 with the full schemas
  (`build/footprint/report.json`, git-ignored, 2026-12-22T13:52Z). Layer: fixture-verified.
- (7) The canary (M1.3's coverage file, `build/canary/report.json`, written by `make canary`, git-ignored, outcome
  `pass`, `failed: []`, `violations: []`, 2026-12-22T14:01Z):
  - webhooks: `webhook:monitor.matches` and `webhook:monitor.ping` map to
    `tests/canary/test_canaries.py::test_webhook_deliveries_and_the_ping_carry_no_canary` (M4a.4);
  - MCP: `endpoint:EP-18` and all nine `mcp:<tool>` surfaces map to `::test_mcp_tools_carry_no_canary`. It scans each
    tool's `content` and `structuredContent`, and since M4a.6 each document resource read.
  Layer: fixture-verified.
- (8) The contract's clause, read from `docs/tickets/DEFERRALS.md` at 2026-12-22T14:03Z. The rows of M4a.1 to M4a.5
  with kind H:
  - D-M4a.1-1, D-M4a.1-2 and D-M4a.1-3 are DONE (M4a.2).
  - D-M4a.5-1 is DONE (this ticket).
  - D-M4a.1-4 is OPEN. Its closer is M4c.6: the monitor steps joined to §5.3.6's space-switch transaction.
  - D-M4a.4-1 is OPEN. Its closer is M4c.3a: the production worker mounts the webhook master and cursor key.
  The kind-D rows D-M4a.4-2, D-M4a.5-2 and the new D-M4a.6-1 are REC.2's.

<!-- agent-drafted:begin sha256=df74f3fd9a7075ffc8526ce9afeba2a4f01607745b9f9a332830b81dafc83244 -->
**Reading (agent-drafted, M4a.6, 2026-12-22T14:03Z): §11.1's M4a row holds. Its items (1) to (7) hold at the
fixture-verified layer. The contract's added clause does not: two kind-H rows of the stage stay OPEN, D-M4a.1-4
(M4c.6) and D-M4a.4-1 (M4c.3a). Both are handoffs to M4c tickets that own the missing half, so no M4a ticket could
close them. This ticket's landing on `main` is the operator's act.**

- Footprint: the budget holds only with shallow listed output schemas. That deviates from §7.10's sentence and
  §7.11's full-schema row. ADR-066 decision 4 records it, and D-M4a.6-1 asks REC.2 (the operator) to either ratify the
  shallow form or amend the budget. Results are still validated against the full schemas in every suite.
- `Episteme-Quota` is absent on a streamed `tools/call` (D-M4a.5-2, REC.2). This is unchanged.
- No gate row follows M4a, and the next chain row is HUMAN-H13, the operator's. GATE-G3 reads this report with the
  M4b and M4c reports.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->
