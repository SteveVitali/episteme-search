# M0 exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9 owns it; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of
its stage from the READOUT template. The `Criterion` section quotes §11.1's exit row and any Appendix G item. The
`Evidence` section gives one line per numbered criterion, with its ticket, tests, CI run, the `date -u` of the read and
the layer reached. The agent-drafted block holds the verdict per criterion, the open deferrals scoped to the stage and
the landing state read. Nothing here claims a merge: the landing barrier is the operator's act (§11.1).

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M0: "(1) `make up` migrates on a clean machine and passes the startup test
(REQ-C1-02). (2) The synthetic fixtures ingest end to end through S1–S4 and P1–P6 (Part 04 §4.2) with the fake Voyage;
ids match across two databases (REQ-C1-04); kill-and-resume equals an uninterrupted run (REQ-C3-16). (3) The adapter
contract suite passes (REQ-C1-20). (4) The extraction gate passes (REQ-C3-07). (5) `test` is green with a median of at
most 8 min, and the worksheet check passes. (6) No test touches the network or can build a real vendor client
(REQ-E1-03, -06). (7) 0001 applies on the pinned image and the schema tests pass (REQ-F2-01, -02)."

Appendix G, row "M0 exit": "a median `test` run of at most 8 minutes" (§11.14).

## Evidence (per item: source, `date -u` of the read, layer reached)
- (1) M0.1 (`make up`), M0.2 (migrate, startup test), M0.3 (worker), M0.6 (extract). Read 2026-12-03T15:39:51Z to
  15:40:04Z on the build machine, as a fresh Compose project with a new volume (`COMPOSE_PROJECT_NAME=es-m09-exit`,
  `ES_DB_PORT=55442`; images from the local build cache, not a clean Docker host). `migrate` logged "applied 0001;
  schema at 0001", then db, extract and worker were healthy. `tests/images/test_db_image.py` and
  `tests/images/test_migrated_db.py` gave 22 passed. The project was removed with its volume afterwards. This is a
  clean database, not a clean machine: the images came from the build machine's cache. The clean-machine half is CI's
  `images` job, which builds both images on a fresh runner, migrates and runs the same tests: run 47135430010 (PR #8
  head 72765be), success. Layer: live-executed (local stack; fresh runner in CI).
- (2) M0.5, M0.6, M0.7 and M0.8. Three tests in `tests/pipeline/test_ingest_pipeline.py`:
  `test_p1_to_p6_on_the_handoff_file_index_only_the_listed_english_page`,
  `test_the_pipeline_file_stores_texts_pointers_and_rights_and_embeds_every_admitted_document` and
  `test_a_killed_and_resumed_run_equals_an_uninterrupted_one_in_two_empty_databases`. Also
  `tests/pipeline/test_adapter_contract.py::test_equal_observations_give_identical_rows` (two databases) and
  `tests/unit/test_ids.py`. CI: `test` run 47137524772 on `main` @ 3fb7245, success, read 2026-12-03T15:40:22Z. Layer:
  fixture-verified.
- (3) M0.8: `tests/pipeline/test_adapter_contract.py`, five tests on the fake change feed. CI: the same run. Layer:
  fixture-verified.
- (4) M0.6: `extraction-gate` run 47114232650 (PR #6 head bcaff42), success. The committed result
  `eval/results/extraction-gate/trafilatura-2.0.0/default-v1.json` reads verdict PASS, value 0.9575. No file in the
  workflow's path filter has changed since bcaff42 (`git diff --stat bcaff42 HEAD` over the filter is empty, read
  2026-12-03T15:41Z). Layer: live-executed (the gate's network step, in CI).
- (5) The median of the 10 newest successful `test` jobs that ran pytest is 2.09 min (121 to 140 s each). Read
  2026-12-03T15:40:22Z with `python3 ops/ci/ci_median.py --repo <repo> --token-from-gh`. The runs are 47137524772,
  47135429695, 47134703317, 47133921321, 47125527311, 47123321893, 47122721770, 47122028171, 47116256436 and
  47114232652. The worksheet check is a step of every one of those `test` runs (`make worksheet-check`), and it passed
  locally 2026-12-03T15:22Z (baseline `make test`). Layer: live-executed (CI history).
- (6) M0.1: the session socket guard (`tests/support/netguard.py`, `tests/unit/test_netguard.py`) and the `network`
  marker audit. M0.8: the real-client factory guard (`tests/unit/test_fakes_and_guard.py`). Both are in every `test`
  run above. Layer: engineered.
- (7) M0.2: `tests/unit/test_migration_files.py` (0001 equals `docs/design/schema/0001_init.sql` by SHA-256) and
  `tests/db/test_migrate.py`, `tests/db/test_catalog.py` (schema snapshot) on the pinned db image in `test`. `images`
  migrates and runs the schema tests on the built `db` image: run 47135430010, success. Layer: engineered (CI).

<!-- agent-drafted:begin sha256=eca4805051d4cc0d900767ded8719fea37446762928adf79d81b772ec25665bd -->
**Reading (agent-drafted, M0.9, 2026-12-03T15:41Z): all seven M0 exit criteria hold at the layers above, and Appendix
G's "M0 exit" item holds (median 2.09 min against 8).**

**Open DEFERRALS rows from M0 tickets** (`docs/tickets/DEFERRALS.md`, read 2026-12-03T15:22Z). §11.9: a gate does not
pass while an OPEN row is scoped to its stages, and GATE-G1 closes M0 and M1.

| row | kind | owed by | before GATE-G1? |
|---|---|---|---|
| D-M0.1-1 | V | the first scheduled `nightly` on `main` (none yet: cron 04:23 UTC, M0.1 landed 07:23Z) | yes, if `nightly` runs |
| D-M0.1-2 | V | the first docs-only pull request or push to `main` (none yet: every `ci` run held code) | yes, if one reaches CI |
| D-M0.4-1 | H | M1.7b | yes |
| D-M0.7-2 | H | the rung-3 switch-on decision (outside the chain's order) | not scheduled: a GATE-G1 hazard |
| D-M0.8-1 | H | M1.7b | yes |
| D-M0.8-2 | D | enabling the Episteme adapter (outside the chain) | no: a GATE-G1 hazard |
| D-M0.8-3 | H | M1.5 | yes |
| D-M0.8-4 | D | enabling the Episteme adapter, or a spec amendment | no: a GATE-G1 hazard |
| D-M0.8-5 | X | M4c.9, or the first operator rerun of a failed file | no: a GATE-G1 hazard |

Four rows (D-M0.7-2, D-M0.8-2, D-M0.8-4, D-M0.8-5) close after GATE-G1 or outside the chain. Under §11.9 they hold
GATE-G1 shut unless the operator disposes of them: WONTFIX with a reason, a re-scope, or a waiver by ADR. That is a
question for the operator before GATE-G1, not a block on M1.

**Landing state read 2026-12-03T15:40Z.** `origin/main` is 3fb7245, the merge of PR #8. M0.1 to M0.8 are on `main`;
M0.9 is this report's own pull request. M1.1a's entry needs the M0 chain on `main`, so it waits for M0.9's PR to land.
This report claims no merge.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->

<!-- agent-drafted:begin sha256=ce0ca58cecc9e9c28af71b22f815982c7481b80823ecea7f895f6c58ce9be308 -->
**Addendum (agent-drafted, M0.9, 2026-12-03T16:01Z), after this report's own pull request ran in CI.** It supersedes
the figures above where they differ; nothing above is edited (the readout is append-only).

- (5) re-read 2026-12-03T16:01:04Z with `ops/ci/ci_median.py` after a fresh-context review changed its sample: the 10
  newest `test` jobs that ran pytest to its end, green or red, plus any cancelled job that ran at least 8 minutes (a
  timeout). None of the ten was red or cancelled. Median 2.14 min (116 to 140 s). The runs are 47144889954 (PR #9 head
  eb120db, M0.9), 47137524772, 47135429695, 47134703317, 47133921321, 47125527311, 47123321893, 47122721770,
  47122028171 and 47116256436. `test` is green at M0.9's head (run 47144889954). Layer: live-executed (CI history).
- (1) "clean machine" is read in two halves: a clean database on the build machine, from cached images (the evidence
  above), and a fresh CI runner that builds both images, migrates and runs the same tests (`images` run 47144889708 at
  eb120db, success).
- Landing state read 2026-12-03T16:01Z: `origin/main` is still 3fb7245. M0.9 is PR #9, CI green at eb120db (`test`
  47144889954, `images` 47144889708). M1.1a waits for PR #9 to land.

The reading is unchanged: all seven M0 exit criteria hold, and Appendix G's "M0 exit" item holds (2.14 min against 8).
<!-- agent-drafted:end -->
