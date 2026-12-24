# ADR-080: M4c.6: the runbook and checklist formats, the operations log, the budget rules and the drill VM's install

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.6
- **Requirement ids:** REQ-B2-23, REQ-C4-22, REQ-C4-29, REQ-D1-30, REQ-D1-31, REQ-D1-32, REQ-D1-33, REQ-D2-09,
  REQ-D2-11, REQ-D2-12, REQ-E1-19, REQ-F1-23, REQ-F1-24, REQ-F3-04
- **Spec:** Part 09 §9.2, §9.10, §9.11, §9.12, §9.13, §9.14; Part 10 §10.2, §10.4, §10.5; Part 06 §6.10, §6.13; Part
  11 §11.8, §11.13

## Context

§9.13 fixes the runbooks' ids, triggers, steps and checks and the launch checklist's items; §11.13 fixes the files.
The contract (`docs/tickets/66_M4c.6__runbooks-launch-checklist-reconciliations.md`, Notes) makes the runbook file
format, the checklist layout and the operations log's home this ticket's: the spec names "the operations log" (§6.13,
§9.2, §10.5) and never says where it is. It also asks for configuration tests of two budget rules, a tabletop of the
window ladder, and RB-5's drill setup, whose order §9.10 fixes: the drill VM installs with a temporary external
address and gets its data disk only after the address is gone.

## Decision

1. **Runbook format.** `ops/runbook/RB-<nn>.md` (and `RB-C6-1.md`): `# RB-<id> <title>`, a line naming its spec rows,
   then `## Trigger`, `## Steps` (numbered), `## Verify`, in that order; `## Record` where a step writes the operations
   log; further sections after those. `ops/runbook/README.md` holds the shared conventions (on es-vm, `compose …`,
   `es-admin …`, maintenance) so each runbook names commands once. RB-12 (M4b.4's) already had this shape and is kept
   unchanged.
2. **Every command named is real.** The documentation test parses each `es-admin …` and `es-edge …` span of the
   runbooks against the two parsers, and each `python -m es.ops.<module>` against the modules, so a renamed command
   fails CI rather than an incident.
3. **The monthly LLM reconciliation and the monthly cost review are sections of RB-7** (the money runbook): §9.13 has
   no row of its own for them and §11.13 lists the files, so no further file is added. They read the ledger through a
   new read-only report, `python -m es.ops.ledger_month [YYYY-MM]` (per provider and route, the month's settled calls;
   the month rows of `spend_budgets`), which RB-4's spend check reuses. It runs as `es_api` in the `api` container,
   like `python -m es.ops.triggers` (ADR-075 decision 6: §8.12's command table is closed).
4. **The operations log is `docs/ops-log/<YYYY-MM>.md` in this repository**, one file a UTC month, records only
   appended, one list item each (`- <date -u> · <kind> · key=value …`). `docs/ops-log/README.md` lists the kinds and
   their keys. A record never holds an address, an account id, a key, a login, an email address or a billing id (I-8,
   K13). The first records are M4c.8's (reconciliation, cost review) and M4c.10's and M4c.7's (limits, drill).
5. **Launch checklist layout.** `ops/launch-checklist.md`: the HP table (item, what, row, status, blocks, done) with
   every HP item of §9.13 and §11.8, closed, removed and void ones included; the launch rows `L-1` to `L-8` for §9.13's
   rows that no HP item carries (the ids are this layout's); the budget row (REQ-D2-06, REQ-F3-07); and a
   recorded-values table whose "Recorded" cell is `—` until the operator sets the value at the vendor. The HP-C6 and
   HP-F1 descriptions are derived from §11.8's rows that carry them (S-106).
6. **The budget rules are a function over the loaded file, applied by a test**
   (`es.config.quotas.budget_rule_problems`, `tests/unit/test_budget_rules.py`), not by `load_quotas`: a test that
   needs another cap builds its own file, and a startup refusal would only move the failure from CI to a deploy.
   REQ-D2-12 is measured against §10.5's ruled values ($100, $20, $11, $31): a `voyage_month` above $11 must be matched
   by at least as large a cut of `llm_month` below $20; `cap`, `variable_month` and `llm_month` never exceed theirs
   (§10.4: "any other rebalancing is an operator ruling", which changes §10.5 and these values). REQ-D1-33:
   `llm_month` is at most the workspace limit the checklist records, or the configured $22 until one is recorded.
   The tests check the rules and §10.5's values, never that the committed file equals them, so a lowering or a
   cold-path month passes them.
7. **The window ladder's step 3 is code** (`es.ops.window_ladder`, integer bytes and days) with a read-only entry,
   `python -m es.ops.window_ladder [--hot-set-gb <GB>]`, that prints the value for `es-admin window set` and changes
   nothing; the tabletop test runs it at 4.1 GB.
8. **The DMCA row alerts on the 60th day before the end.** REQ-B2-23 says the alert "fires 60 days before the
   three-year expiry" and the contract's AC says "and not a day earlier"; §9.11's row says "< 60 days". With the
   check's whole-day arithmetic, `days_left < 60` first alerts at 59 days, a day after REQ-B2-23's day, so the DMCA
   row also alerts at exactly 60. The domain row keeps §9.11's `< 14`: no requirement asks it to move. The one-day
   difference between §9.11's wording and REQ-B2-23 goes to the operator as an OPEN FINDING (an amendment of §9.11's
   cell, or this reading reversed). The clock-fixture test pins 61 quiet, 60 alerting; the domain test 14 quiet, 13
   alerting.
9. **The drill VM installs without its data disk.** `ops/vm/install.sh` on a host with `/etc/es/drill` and no
   `es-data` skips `mount_data` (and says so); `install.sh --mount-data <release dir>` mounts it, formatting an empty
   disk (the cold path), and does nothing else. RB-5 writes the marker first, installs with the temporary address,
   removes the address, attaches `es-drill-data` as `es-data`, then runs `--mount-data` (D-M4c.5b-1's RB-5 half).
   `mount_data` replaces a `/srv` line of another UUID instead of adding a second one, so RB-4's restored disk and a
   cold path's empty one mount through the same option.
10. **The heap-rebuild time is a local figure in RB-8**, measured once on a synthetic corpus and not asserted (Part 03
    §3.14's open item stays open for the VM).

## Consequences

- The operations log is public with the repository: it holds amounts and times the spec already publishes in kind,
  never a value the repository may not hold. An incident note names blocks by count and bans by audit row.
- A runbook edit that names a command which does not exist fails `tests/unit/test_runbooks.py`.
- A cold-path month needs a deploy to move the budget and another to move it back; the test refuses a config that
  raises `voyage_month` alone. M3.4's `tests/unit/test_quotas.py::test_the_budgets_equal_output_md_section_9`
  (REQ-F3-01) refuses any change of the committed budgets, so REQ-D2-12's move cannot deploy today: D-M4c.6-1 asks
  the operator to rule how a month's move passes REQ-F3-01.
- RB-4 swaps `es-data` for a disk of another name, which the IaC does not declare: D-M4c.6-2 owes the stack's
  reconciliation; until then RB-4 says to run no `pulumi up`.
- §9.13's quarterly "one-day CC-NEWS re-ingest" cannot run in drill mode (no worker, no vendor; §9.10): D-M4c.6-3.
- RB-5 depends on `install.sh --mount-data`; the first run is M4c.10's drill.

## Alternatives considered

- **The operations log in Cloud Logging** (an `ops.record` line): refused, `_Default` keeps 30 days and the DMCA date
  and the monthly records outlive it. **Outside the repository** (the operator's own notes): refused, no later ticket
  (M4c.8's first-month fold) could cite it.
- **A runbook file of its own for the reconciliations** (`RB-14`): refused, §9.13 and §11.13 fix the ids and files.
- **`es-admin window ladder`**, **`es-admin ledger`**: refused, ADR-075 decision 6 keeps §8.12's command table closed.
- **The budget rules in `load_quotas`**: refused, decision 6.
- **Keeping `days_left < 60`**: refused, it alerts a day after REQ-B2-23's day.
- **Installing the drill VM with its data disk attached**: refused, §9.10 (O1) keeps the data off a VM with an
  external address. **A manual `mount` in RB-5**: refused, the cold path's empty disk needs `mount_data`'s format and
  `pgdata` directory, which the script already holds.

## Revisit trigger

M4c.10's first drill and first deploy (RB-1, RB-5 and the checklist's rows run for real), M4c.8's first month of
records, or a §9.13 amendment that adds a runbook or a checklist item.
