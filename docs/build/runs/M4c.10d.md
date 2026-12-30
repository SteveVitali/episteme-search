# Run ledger — M4c.10d (launch before the legal entity, and answer labels settled by the model)

- **Spec:** `docs/tickets/72d_M4c.10d__launch-before-the-legal-entity-and-model-settled-labels.md` (Part 02 §2.9,
  §2.10, §2.14, REQ-B2-23; Part 08 §8.8, §8.10, REQ-C6-27; Part 09 §9.11, §9.13, REQ-D1-32; Part 10 §10.7, §10.10,
  §10.15, REQ-D3-04, REQ-D3-11, REQ-F3-08, REQ-F3-13, REQ-F3-15; Part 11 §11.8, §11.9; Appendix B Q-39, Q-56, Q-112,
  Q-113; spec v1.11)
- **Base:** chain tip `build/m4c.10c-the-nightly-jobs-the-plan-command-and-the-drill-timers` @ 10a2158 (PR #88 merged
  to `main` at 2026-12-30T09:31:34Z as 9e16c83; the tip carries three later commits: the insert of this ticket, the
  deploy-under-load test repair, the nightly read). The PR targets `main`.
- **Branch:** `build/m4c.10d-launch-before-the-legal-entity-and-model-settled-labels`
- **Config:** implement-spec full; the Gate status block's five answers were copied by the planner (all ticked); no
  production mutation, no `claude` session, no paid call (the contract's Live stage and Production clauses)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-30T10:13:41Z

## Boundary read before the start

- `ci: pass #88@ebca18b (images 52719946667; test 52719946654)` (`ci-boundary.sh --ticket M4c.10c --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4…M4c.10c)` under `ext:merge-in-order`; origin/main @
  9e16c83.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- `check-build-memory.sh .`: one violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory, untracked);
  103 warnings (reqindex notes on the cited, not stamped, ids among them).

## Gate status

All five items of the contract's Gate status are ticked by the planner from GATE DECISIONS 2026-12-30T07:35:59Z,
07:46:22Z, 07:46:53Z, 07:54:23Z and 07:55:48Z. Nothing in this run is gated; the live parts are D-M4c.10d-1 to -4.

## Deferrals read

`docs/tickets/DEFERRALS.md` read first. This run closes none (the contract). It notes D-M4b.4-1, D-M4b.4-2, D-M4c.3b-2,
D-M3.9-2 and D-M4c.10c-2, and opens D-M4c.10d-1 to -4.

## Requirements

Part A (Q-112): 1 the `es-legal` key set and the stand-in rules; 2 the new texts `<D>` = 2026-12-30; 3 "no agent
registered" as one representation, the quiet `dmca-designation` row; 4 `effective` in the versions value, the pages'
dates, the unpublished-draft rule, the launch-day commands; 5 the one reply's last line and RB-12; 6 the launch
checklist's waived rows; 7 the separation sweep; 8 the approval diff block at the end of the H14 readout; 9 the pins
converted in their own commit. Part B (Q-113): 10 the labeler value; 11 the model settlement record and its
precedence; 12 `es-eval settle-model run|import`; 13 the reports and their packets. Records: 14 ADR-090, five notes,
four rows.

## Acceptance criteria

AC-1 to AC-11 and the universal AC, as the contract states them.

## Plan

1. Part A pins converted first (BM-TEST-01), one commit: 2f9701d.
2. Part A feature (deliverables 1 to 7): 7015e39.
   - `es/console/legal.py`: the key set, aliases, retired keys, stand-in rules and listing.
   - `es/shell/terms.py`: `effective` and `published`. The template.
   - `es/ops/ops_check.py`: quiet on unset.
   - `es/shell/legal.py` and RB-12: the reply's line.
   - The three 2026-12-30 texts and `legal/index.md`; the checklist.
   - The sweep: privacy, `vendor_passes.toml`, `keys.py`, `eval/README.md`, RB-07.
   - 77b924e follows it: the sweep's note named the product secret under `eval/`, which `test_eval_isolation` forbids.
3. Part B pin (the labeler vocabulary): cc60528. Part B feature (deliverables 10 to 13): f44ad24.
   - `golden.py`, `golden_example.py` and the mapping file.
   - `labels.py`: record, rule, precedence, disclosure.
   - `audit.py`: `PacketPassage`, `settlement_payload`.
   - The new `settlemodel.py` and prompt `settle-model-1`.
   - `passtwo.py`, `runreport.py`, `cli.py`.
4. Records (deliverables 8 and 14): 3f7d25d.
   - The H14 block, ADR-090 with its addendum, and the index.
   - Five notes and four rows.
5. The review's fixes: 88dc776.

## Test matrix

| Deliverable | Tests |
|---|---|
| 1 key set, stand-in rules | `tests/unit/test_legal_texts.py`: parse cases; aliases; retired keys never rendered; reserved and malformed addresses (parametrised); pending words, whole-word only; the retired-key line; the stand-in passes start-up with exactly three lines; the DMCA date; invented values fail only the reserved rule |
| 2 texts | `test_legal_texts.py`: the approved sha prefixes of the 2026-12-22 files; no company, agent, registration, safe harbor or governing law; the not-registered sentences; the operator as an individual; LEGAL_EMAIL as the only address token; the shared-key privacy text; the AUP changes only its address lines. The public lint |
| 3 one representation | `tests/db/test_ops_check.py`: quiet with no DMCA date; alerts before a set date's end; domain unchanged. `test_legal_texts.py`: a set date fails the launch check |
| 4 `effective` | `tests/unit/test_terms.py`: with and without the map; a malformed map; `published`; `at` keeps it; a replaced `next` leaves it; the launch-day commands. `tests/db/test_legal_pages.py`: publish writes it; the page shows the date; an old draft is 404 and unlisted, per document; a value without it is served undated. `test_legal_texts.py` listing cases |
| 5 the reply, RB-12 | `tests/unit/test_legal_rules.py`, `tests/unit/test_runbook_rb12.py` |
| 6 checklist | `tests/unit/test_launch_checklist.py`: only HP-9 and L-8 waived, citing GATE DECISIONS, never `[x]`, tied to `load_ops().dmca_registered`; HP-C6-2; HP-14's commands; the workspace rows open |
| 7 sweep | `tests/unit/test_runbooks.py`: RB-7's subtraction. `test_eval_isolation.py`: no product secret named under `eval/` |
| 10 labeler value | `tests/unit/test_eval_golden.py`: parsed; another model or effort refused; a model label; the banner; the provenance and adjudication mapping, never operator; the validator accepts it |
| 11 rule, precedence | `tests/unit/test_eval_settlemodel.py`: two of three, three of three, three labels, two reads only; the citation rule shared with `settle`; an operator row (an `x` included) replaces the model's in either order; a changed sentence matches none |
| 12 command | `test_eval_settlemodel.py`, with a fake runner and `subprocess` refused: three fresh sessions per packet with `label`'s command; the blind prompt; each of 14 forbidden strings refused in the sentence and in a passage; the work directory's run id; resume; the non-zero stop; a read outside the schema kept aside; `label`'s refusals (marker, key, `apiKeyHelper`); settled packets skipped; `import` from results and from a reads file; 11 refusals; outside git; the CLI |
| 13 reports | `test_eval_settlemodel.py`: the run report's labelers and banner with the counts and the disclosure; operator settlements alone print neither; an `x` counts as none; the calibration report's banner and `left_out_why`; pass 2 reads both files; packets for unsettled flags only, added and never dropped; a later report keeps import and the operator's screen working |

## Progress

- 2026-12-30T10:13:41Z: the branch was created at 10a2158 and the anchors were read.
- Commits, in order:
  - pins 2f9701d, Part A 7015e39, sweep note 77b924e;
  - Part B pin cc60528, Part B f44ad24;
  - records 3f7d25d (DEFERRALS notes stamped 2026-12-30T10:48:11Z, rows 2026-12-30T10:48:38Z);
  - review fixes 88dc776.
- 2026-12-30T10:45:40Z: the full verification started. It was read at 2026-12-30T10:54:48Z (below).
- The review's ADR addendum was first committed after ADR-090 had landed in an earlier local commit, so
  `check-build-memory --range` failed BM-ADR-01. Neither commit was pushed. They were re-made with
  `git reset --soft f44ad24`: the records commit now carries ADR-090's final text, and the code fix follows it.
  `--range 10a2158..HEAD` is clean.

## The stand-in rules' cases (deliverable 1; `tests/unit/test_legal_texts.py`)

- **Start-up** parses:
  - the three keys alone;
  - the three plus any of the five retired keys;
  - production's eight-key stand-in (`Pending (HUMAN-H13)`, with addresses built as `pending` + `@` + `invalid`).
- An unknown key is refused, naming a count of keys, never a value. The aliases render `LEGAL_EMAIL`'s value. A
  retired key's value never appears in a page.
- **The launch check** gives one line a rule, and no line holds a value:
  - a retired key present;
  - `LEGAL_EMAIL` at a reserved domain: `.invalid`, a bare `invalid`, `example.org` subdomains, `example.com`,
    `example.net`, `.example`, `.test`, `localhost` and its subdomains;
  - a malformed address: `legal`, `legal@`, no dot, two `@`, an empty label, a space;
  - pending words, as whole words only: `Pending`, `TBD`, `todo`, `placeholder`, `HUMAN-H13`;
  - a set `dmca_registered`.
- Production's stand-in gives exactly three lines: retired, reserved and pending. `INVENTED_VALUES` fail the reserved
  rule only. A page with `{{DMCA_AGENT}}` fails. The passing case's address is built at run time from pieces.

## The texts' sentence check (each `{{ENTITY_NAME}}` sentence, quoted)

- `legal/privacy/2026-12-30.md:3`: "<the operator's name>, an individual, operates Episteme search."
- `legal/terms/2026-12-30.md:4`: "The service is operated by <the operator's name>, an individual ("we", "us")."
- `legal/terms/2026-12-30.md:84`: "To the extent the law allows, <the operator's name> is not liable for indirect,
  incidental, special, consequential or …" (the liability clause; only the name changed).
- `legal/index.md:3`: "Episteme search is operated by <the operator's name>, an individual."

Each reads correctly for a person. The 2026-12-22 files are byte-identical to 10a2158's (`git diff --stat` is empty).

## The sweep (deliverable 7)

There were five findings, all corrected:
- the privacy text;
- `eval/vendor_passes.toml` `[anthropic] conditions`;
- the `eval/es_eval/keys.py` docstring;
- `eval/README.md`;
- RB-07 step 2 (the subtraction).

Left alone, with the reason:
- the spec, the research ledger, HUMAN markers, ADRs and executed contracts: they change only by the amendment
  protocol or by addition;
- HP-7, L-4, the budget limit, Recorded values and GATE-G3 row 10: a GATE-G3 finding for the operator.

The PR body has the table.

## Mutation checks (each restored with `cp`, `__pycache__` deleted; the failing test named)

| Mutation | Killed by |
|---|---|
| the reserved-domain rule removed | `test_legal_texts.py::test_the_launch_check_refuses_a_reserved_or_malformed_address_naming_the_key_never_the_value[legal@example.invalid-reserved]` |
| the pending rule removed | `test_legal_texts.py::test_the_launch_check_refuses_a_value_that_says_it_is_pending[Pending]` |
| the retired-key launch problem removed | `test_legal_texts.py::test_a_retired_key_fails_the_launch_check_with_one_line_naming_the_keys` |
| the quiet-on-unset change reverted (a breach on no date) | `tests/db/test_ops_check.py::test_renewal_dates` (the `dmca-designation` breach) |
| `effective` not written by publish | `tests/db/test_legal_pages.py::test_a_document_before_any_publish_shows_its_draft_and_once_published_is_in_force` |
| the unpublished-draft rule removed | `test_legal_texts.py::test_before_any_publish_only_the_newest_draft_is_listed` |
| the majority rule changed to "first read wins" | `test_eval_settlemodel.py::test_the_label_two_of_three_reads_give_settles_and_three_labels_leave_it_open` |
| the precedence reversed (model over operator) | `test_eval_settlemodel.py::test_an_operator_row_replaces_the_models_and_the_model_beats_nothing` |
| one forbidden string left out (the judge's model) | `test_eval_settlemodel.py::test_each_forbidden_string_is_refused_by_the_audit[gpt-6.1-terra]` |
| the disclosure line removed | `test_eval_settlemodel.py::test_a_report_over_a_model_settled_unit_prints_the_banner_the_value_the_counts_and_the_disclosure` |
| (review fix) packets rewritten instead of added | `test_eval_settlemodel.py::test_a_later_run_report_keeps_the_packets_import_and_the_operator_need` and `…writes_the_unsettled_flags_as_packets…` |

After each pass, `git status` showed only the intended changes.

## Self-review (fresh context)

A general-purpose subagent was given the contract and `git diff 10a2158..HEAD` and none of this run's conclusions.
It found:
1. **A second run report rewrote `disagreements.jsonl`.** Fixed in 88dc776: packets are added, never dropped.
   - The earlier reads lost their packet, so `settle-model import` refused them.
   - A model-settled unit dropped off the operator's `settle` screen.
2. **The counts included an operator `x`**, and the unsettled model references were counted. Fixed: the counts are of
   settled units only.
3. **The run id was forbidden only via `--forbid`.** Fixed: the work directory's `run.json` run id is forbidden by
   default.
4. **A pending first version cannot be re-dated without a new name.** This is ADR-069's rule and is left as is.
5. **Cosmetic** (`es/ops/policy.py`'s message names four members; the unknown-key error gives a count, which is
   deliberate: it names no key the operator did not type) and left.

The review confirmed that every "Tests to write" item has a test, and found no secret, personal data or local path.

## Gap table

| Clause / AC | Verdict | Evidence |
|---|---|---|
| AC-1 key set, stand-in | MET (engineered) | `test_legal_texts.py`; three mutations |
| AC-2 texts | MET (engineered) | content checks; sentence check above; 2026-12-22 byte-identical; public lint clean |
| AC-3 quiet alert | MET (engineered; live in D-M4c.10d-3) | `test_ops_check.py`; mutation |
| AC-4 `effective` | MET (engineered) | `test_terms.py`, `test_legal_pages.py`; two mutations |
| AC-5 reply, RB-12, checklist | MET (engineered) | `test_legal_rules.py`, `test_runbook_rb12.py`, `test_launch_checklist.py` |
| AC-6 sweep | MET (agentic) | PR body table |
| AC-7 H14 block | MET (engineered; human-completed in D-M4c.10d-2) | `HUMAN-H14.md` block 161c63ee03fd, appended after the Signature section, nothing ticked |
| AC-8 model settlement | MET (engineered) | `test_eval_settlemodel.py`, `test_eval_golden.py`; four mutations |
| AC-9 disclosure | MET (engineered) | report tests; mutation |
| AC-10 pins, ADR, suites, lint, checks | MET locally; PR checks read at the PR | 2f9701d, cc60528; ADR-090 indexed; verification below |
| AC-11 live, deferred | MET (rows opened) | D-M4c.10d-1..4 opened; five notes |
| Universal AC | MET | dates from `date -u`; harness header; protected records appended only (`--range` clean) |
| BM-CLOCK-01 | MET | every stamp from `date -u` |
| BM-CI-01 | at the PR | `ci-boundary.sh --pr` |
| BM-STATUS-01 | MET | AC layers stated |
| BM-GATE-05…09 | MET | the H14 block is agent-drafted with its sha256 and proposes no answer |
| BM-PROD-01 | MET | no production act; D-M4c.10d-3 holds the rollback |
| BM-TEST-01 | MET | two pin commits before their features; no assertion loosened |
| BM-HARNESS-01 | MET | header line |
| BM-HIST-01 | MET | `check-build-memory --range 10a2158..HEAD` clean |
| BM-DIGEST-01 | at close | `digest.sh --write` |
| No merge, deploy, `workflow_dispatch` or paid call; no `claude` started | MET | a fake runner; `subprocess` refused in the test module |
| Network, privacy, public safety | MET | socket guard; addresses built at run time; public lint |
| Size budget ≤ 1,600 | NOT MET | about 2,200 changed lines outside `docs/`: code ≈ 900, tests ≈ 1,060, texts ≈ 240 (copies of the approved texts). The tests are the bulk; reported in the PR |

## Evidence log

The local verification, at host load 8 to 13:
- **`make pytest ES_TEST_DB_PORT=55447`** (2026-12-30T10:45:40Z to 10:54:48Z): 6527 passed, 4 skipped, 1 failed in
  357.69 s.
  - The failure was `tests/unit/test_compose.py::test_the_db_digest_lives_in_one_file`. It lists `scratch/nd.txt` and
    `scratch/nightly.txt` beside `docker/db/Dockerfile`.
  - Both are gitignored files from an earlier session's nightly read, written before this run started. CI has no
    `scratch/`, and this diff holds no digest, so the failure is local. The files are not this run's and were left in
    place.
- **The serial leg**, which `make` skipped after that failure, run by hand: `tests/pipeline/test_poller.py` 22 passed.
- **`make contract`**: 455 passed. **`make canary`**: 18 passed. **`make lint`**: clean (ruff, format, mypy, and the
  lint harness with `public`).
- **After the review's fixes:** `tests/unit/test_eval_*.py`, `tests/db/test_eval_*.py` and the CLI tests gave 952
  passed, 1 skipped (bm25s). ruff, mypy and the lint harness were clean.
- **Not run:** `make eval-replay-measure`. No ingest, search, registry or product write path on the replay's path
  changed; `terms publish` and the ops check are not on it.
- **Python:** the local `.venv` (3.14.10). CI's interpreter is read at the PR's checks.

## Evidence report

- **PR:** #89 (https://github.com/SteveVitali/episteme-search/pull/89), base `main`, head 3a14050 at the checks' read.
- **CI:** `ci: pass #89@3a14050` (test 52736102448; images 52736102485; eval-replay 52736102383), read with
  `ci-boundary.sh --pr 89` at 2026-12-30T11:11:14Z.
- **ACs:** AC-1 to AC-10 met at the engineered layer. AC-6 is agentic. AC-7 is completed by the operator in
  D-M4c.10d-2. AC-11 is met by opening D-M4c.10d-1 to -4; their live layers are deferred. The size budget was exceeded
  (gap table).
- **Deferrals:** opened D-M4c.10d-1 (P), D-M4c.10d-2 (P), D-M4c.10d-3 (V), D-M4c.10d-4 (H). Notes were added to
  D-M4b.4-1, D-M4b.4-2, D-M4c.3b-2, D-M3.9-2 and D-M4c.10c-2. None closed.
- **Approval block:** HUMAN-H14 readout, sha256 prefix 161c63ee03fd. It is not ticked or answered.
- **Production:** none. No `claude` session was started and no paid call was made.
- **Testdb container:** `es-testdb-55447`, started by this run, removed at close.

**Closed:** 2026-12-30T11:11:31Z (`date -u`).
