# ADR-015: M1.3: the display projection and its checks, the audited policy write path and its ruling register, `outlet flag`, and the canary suite

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.3
- **Requirement ids:** REQ-A3-11, REQ-B1-15, REQ-B1-16, REQ-B2-01, REQ-B2-02, REQ-B2-03, REQ-B2-06, REQ-B2-37, REQ-B2-42, REQ-E1-08, REQ-E1-17
- **Spec:** Part 01 §1.9.1, §1.9.3, §1.9.4; Part 02 §2.1, §2.3, §2.4, §2.5, §2.8; Part 03 §3.2.4; Part 08 §8.12; Part 11 §11.5.2, §11.5.3

## Context
M1.3 makes the zero-verbatim rule structural before any document endpoint exists. Later tickets build on what it
lands:
- the one display projection, which M2.1 serves as EP-02 and EP-03;
- the audited policy write function and its key registry, which M1.7a (`window_days`), M3.7 (REQ-B2-05), M4b.4
  (§8.12's other keys) and M4c.5a (`restrict_policy`) extend;
- `outlet flag`;
- `tests/canary/` and its coverage rule, which every later surface joins.

The contract names one owned choice outright: how a "recorded operator ruling" is presented to `policy set` (§2.3
requires the check and leaves its form open). Others follow from points the spec leaves open:
- the range of `verbatim_guard_k`;
- whether a timestamp may be in the future;
- how "no change without an audit row" is enforced;
- what clearing a flag does to documents;
- the canary report's name and place;
- what counts as a surface for the coverage rule;
- how a schema test recognizes "a member fed from the body";
- where the response check finds the policy the request read.

## Decision
1. **The ruling register** (`config/policy_rulings.toml`, read by `es.config.policy.load_policy_rulings`). Each entry
   names a ruling id (the decision register's form, `Q-22`), the key it rules on, the values it allows and a summary.
   `es-admin policy set <key> <value> --ruling <id>` is refused for a ruled key (`display_publisher_description`,
   `verbatim_guard_k`) unless the id is in the register, rules on that key and allows that value. The committed
   register holds Q-22 (the switch: `false` only) and Q-53 (k = 10 only). Turning the switch on therefore takes a
   committed, reviewed ruling first. Tests pass their own register (`TEST_RULINGS`, never under `config/`).
2. **Ranges.** `verbatim_guard_k` lies in 1 to 50: one word is the smallest window the set form takes, and fifty is
   far past any useful k. `blurb_cap_chars` lies in 0 to 300 (§2.3) and `window_days` in 30 to 90 (§3.5; 0001's
   CHECK). `window_days` is in the registry, but `policy set` refuses it with "set by the `window` command": M1.7a's
   command refreshes the views and calls the same function.
3. **`voyage_training_opt_out_at`** has no seed. The only accepted form is `YYYY-MM-DDTHH:MM:SSZ`: a real time in UTC,
   no later than now. It records when the opt-out took effect, so a future value is a mistake.
4. **One transaction, no trigger.** `set_policy` validates first. Then, in one transaction, it reads the row
   `FOR UPDATE`, refuses an unchanged value, writes the value with `version + 1`, `changed_by` and `changed_at` (or
   inserts an unset key at version 1), and inserts the `audit_log` row (`policy.set`, old and new value and version,
   reason, ruling, restore). A change of k also registers its `guard` pipeline version. If the audit insert fails, the
   value rolls back (tested with a trigger that refuses the insert). A database trigger was not added: the lint
   (`policy-writer`) already confines writers to this function, the seed and `es-restore`, and a trigger would need a
   migration for no further guarantee.
5. **The `policy-writer` lint** scans product code, SQL, scripts and config (`es/`, `eval/`, `ops/`, `docker/`,
   `config/`), each file as one text so a statement split across lines is found. It flags a write verb followed by
   `policy_config` and a composed statement naming the table as an identifier (schema-qualified or not). Tests are not scanned: they set their fixtures directly. `blurb-default` requires the shipped seed to
   hold `display_publisher_description = false`.
6. **`outlet flag`** (`es/registry/flags.py`). One transaction takes the rights lock exclusively before it touches any
   table. It then updates the flag, writes the `outlet.flag` audit row and re-resolves the outlet's documents.
   - **Setting** a flag goes through M0.4's `reresolve_outlet`: the most restrictive of the stored and the fresh
     record, with summaries deleted. That holds for `blurb_off` too, which is not an AI-use restriction: §2.4 has a
     tightened outlet's documents re-resolved and their summaries deleted "as step 3 does", and M0.4's load already
     deletes them for a `blurb_off` tightening, so the operator command does the same.
   - **Clearing** a flag resolves afresh: each document from its stored signals, the outlet row now and the active
     suppressions that cover it (`ACTIVE_SUPPRESSIONS`, made public in `es/ingest/write.py`), with search rows synced.
     §2.5 allows "an audited operator command" to call `resolve` afresh. A page's own denial and an active suppression
     still hold, and a document the fresh record denies loses any summary (§2.5: a tightening deletes the summary; a
     current rule may deny what an older rights version allowed).
   - Documents stay listable either way.
7. **The projection** (`es/api/projection.py`) is the one reader of `listable_documents` for display.
   - Each model member declares one verbatim class. `Provenance` and `SummaryProvenance` are two components because
     their `retrieved_at` clocks differ (crawl time and generation time).
   - The blurb is computed once per request from the policy read at the start of that request (fail closed to off).
   - The response check (`display_check`, registered on every application) reads the policy through a `ContextVar`
     set by `read_display_policy`. A blurb while no policy was read, while the switch is off, or past the cap the
     request read withholds the response as `contract-violation`.
8. **The schema lint** (`display_schema_violations`, part of `document_violations`, so an application that breaks it
   does not start) is name- and class-based:
   - a member named as body text (`body`, `lede`, `passages`, `snippet`, `*_html`, …) is a violation;
   - so is an image member (`image`, `thumbnail`, `og_image`, `photo`, …);
   - so is a float array (integer arrays are allowed);
   - so is a `metadata`, `publisher_blurb` or `link` member outside §1.9.4's catalog;
   - so is a projection member outside §2.1's table.
9. **The canary suite.**
   - `make canary` runs `tests/canary/` and writes `build/canary/report.json` (git-ignored): the coverage (each
     surface and its case) and the result (outcome, each test, failures). A stage's exit report in
     `docs/build/readouts/` quotes it.
   - The report's `runs_in` names the target whose run holds each case's result: the api process's log sinks are
     M1.2b's subprocess test in `tests/unit/`, which `make pytest` runs.
   - The surfaces the coverage rule enumerates are: registry entries; `es.api.registry.MCP_TOOLS`; `es.monitors.WEBHOOK_EVENTS`
     (each when it exists); application routes outside `/v1`; and log sinks, found by an AST scan for logging
     handlers and loggers in `es/` (the redaction module excepted).
   - EP-02 and EP-03 do not exist until M2.1, so the document surfaces are fixture entries
     (`tests/support/canary.py`) serving the one projection. They never enter `REGISTRY`.
   - The extract service and its sandboxed child are run for real in their own case.
   - `make pytest` ignores `tests/canary`; CI runs `make canary` as its own step after `contract`.

## Consequences
- Turning the blurb on needs a new ruling committed to the register, then `policy set … --ruling <id>`. No code change
  can do it silently, and `blurb-default` keeps the shipped seed off.
- M1.7a, M3.7, M4b.4 and M4c.5a add keys or callers to `POLICY_KEYS` and `set_policy`, not a second writer; the lint
  fails a second writer.
- The schema lint is name-based: a body-fed member under an innocuous name would pass it. The canary matrix and the K4
  test are the content checks that catch it, over every surface present.
- `build/` is ignored as a whole; nothing else writes there yet.

## Alternatives considered
- **A `--ruling` free-text note** without a register. Rejected: it cannot be checked, which §2.3 requires.
- **Reading the decision register from the research ledger.** Rejected: the ledger is frozen and is not a runtime
  input; a small TOML file read by the config reader keeps the runtime reading only `config/`.
- **A trigger on `policy_config` that requires an audit row.** Rejected for now (decision 4).
- **Clearing a flag through `reresolve_outlet`.** Rejected: its merge keeps the most restrictive record, so a cleared
  flag would never loosen anything.
- **Detecting body-fed members by data flow.** Rejected: there is no static flow from the body to a response at M1;
  the K4 test checks content directly.

## Revisit trigger
Reopen when:
- the decision register moves out of the research ledger into a runtime store;
- a key needs a ruling that allows a range rather than listed values;
- a second command needs to clear a rights flag;
- M2.1 registers EP-02 and EP-03, and the fixture document entries are removed;
- a response model needs a member the name-based schema lint misreads;
- M4c.5a's restore gate calls `set_policy(restore=True)` with a value equal to the stored one: today that is refused
  as "already", and a restore may want a no-op instead.
