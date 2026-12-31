# Run ledger — M4c.7 (launch readiness run)

- **Spec:** `docs/tickets/74_M4c.7__launch-readiness-run.md` (Part 11 §11.9 GATE-G3, §11.11.1, §11.1, §11.4.6; Part 10
  §10.13, §10.10, §10.9, §10.14, §10.6; Part 05 §5.12; Part 04 §4.14; Part 07 §7.1, §7.13; Part 09 §9.2, §9.6, §9.9,
  §9.13; Appendix G)
- **Base:** chain tip `build/m3.9-return-pass-on-model-settled-labels` @ e940ea8 (PR #90 merged to `main` as a4bfc35;
  the chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.7-launch-readiness-run`, created 2026-12-31T03:25:19Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's
  pre-authorization of mutations 1 to 3 and one temporary key as the plan's go-ahead (GATE DECISIONS
  2026-12-31T03:18:21Z, 03:20:06Z); a new fact outside it stops that part of the run for the operator
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-31T03:26:55Z

## Boundary read before the start

- `ci: pass #90@13e98b8 (eval-replay 52746499865; test 52746499967)` (`ci-boundary.sh --ticket M3.9 --stack --no-wait`).
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` BUILD_INDEX rows (OPEN
  FINDINGS 2026-12-30). With row 73 left out of a working copy (restored by `git checkout`): `external: expected —
  chain-merged(M4b.4 … M4c.10d, M3.9)` under `ext:merge-in-order`; origin/main @ a4bfc35. Not a block.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- es-vm at 03:25:08Z: release 59d4adc (`ES_GIT_SHA`), five containers up, load 1.38.

## Gate status

From GATE DECISIONS (copied into the contract's Gate status block in the first commit):
- HUMAN-H6 ticked 2026-12-31T03:18:21Z ("Tick both, (1) as waived (Recommended)").
- HUMAN-H18 ticked 2026-12-28T16:17:01Z ("Tick H8, H12, H15, H18; H11 open (Recommended)").
- HUMAN-H19 ticked 2026-12-31T03:18:21Z ("Tick all three (Recommended)").
- "No open D-row" of M4c.10: answered 2026-12-31T03:18:21Z with D-M4c.10-2, -3, -4 and -6 open ("Yes, run it all
  (Recommended)").
- The operator's availability: mutations 1, 2 (restart and cache drop, once) and 3 pre-authorized for this worker,
  each by its named path with pre-state first; R6 and its confirmations inside the $22.52 stop, the $3.25 reserve
  held until R6 passes; θ (mutation 4) left unset; mutations 5 and 6 stay the operator's. Expires 2027-01-05T00:00Z;
  void on an unhealthy site or a new kind of change. One temporary key for the benchmark (03:20:06Z): created, kept
  in a 0600 file, never printed, revoked and deleted at the run's end.

## Deferrals read

DEFERRALS.md read for rows this ticket unblocks or names: D-M4c.10c-2 (DONE 2026-12-31: `account plan` in
production), D-M4c.10d-3 (PARTIAL), D-M4c.10d-1 (OPEN; GATE-G3 row 12), D-M4b.4-1 (OPEN, H13), D-M4c.10-2/-3/-4/-6/-7
(OPEN; the exit report names them), D-M4c.3b-1 (OPEN, GATE-G3), D-M4c.3b-2 (PARTIAL), D-M4c.3a-2 (PARTIAL),
D-M4c.2a-1 (OPEN), D-M4c.4b-1 and D-M4c.10c-1 (OPEN/PARTIAL, nightly), D-M3.9-2/-4/-5/-6 (GATE-G2), D-M1.9-5/-6/-12.
No D-M4a.2 row exists for θ's calibration report (the manifest's late-closing clause); θ stays unset here.

## Requirements

Deliverables 1 to 9 of the contract (backfill readout; fixture CPU benchmark on the VM; the benchmark job and its
report; R6; ρ on the production corpus; θ; the hosted-client check; the after-backfill Voyage limits; the M4c exit
report). Stamped: REQ-C2-23, REQ-C3-19, REQ-C5-30, REQ-D3-17, REQ-D3-25, REQ-F1-25. Clauses closed here if met:
REQ-C2-09 and REQ-D3-14 (ρ, production), REQ-D1-33 (limits), REQ-E1-14 (the readout), REQ-C5-06 (θ, if set).

## Acceptance criteria

AC-1 backfill done or failed files chosen (live-executed) · AC-2 CPU per file and page in runbook and exit report
(live-executed) · AC-3 `eval/reports/bench-<date>.json` (live-executed) · AC-4 R6 against §10.10 with per-sentence
lines, the operator's readings the operator's own (agentic, live-executed; human-completed) · AC-5 ρ on production for the
shipped C (live-executed) · AC-6 θ set with report, or unset with `semantic` refused (live-executed) · AC-7 hosted
client record and probe check 9 at 200 (human-completed) · AC-8 Voyage limits before and after, lowering dated after
R6, ρ and the bench (human-completed) · AC-9 the exit report: every GATE-G3 row and §11.11.1 trigger, canary with
journald (live-executed) · AC-10 the universal phase-gate AC.

## Plan

1. Read-only first: the backfill state; the trigger values; θ's state and the `semantic` refusal; the budgets; the
   journald scan; the launch checklist; the Voyage limits as recorded.
2. The fixture CPU benchmark on the build machine, then on es-vm with the build machine's rows as `--reference`.
3. The benchmark: `bench queries` here (outside git); pre-state (plan, `spend_budgets`, `/healthz`); mutation 1
   (`account plan … bench`); the temporary key; mutation 2 (restart and cache drop) just before `bench run --cold`;
   mutation 3 is the run itself; then the key revoked and deleted, the plan back to `free` (rollback), post-state.
4. R6 and ρ on the production corpus: confirm the tooling at build time (the contract's code anchors).
5. The exit report in `docs/build/readouts/`, rows 1 to 15 and the §11.11.1 triggers.

## Test matrix

No new CI test is planned (contract: "None new in CI"). Reports are validated against their schemas
(`es_eval.vmbench.validate`; the CPU rows load in `worksheet.py`'s reader). Any script this ticket adds keeps an
offline test under the socket guard.

## Progress

- 2026-12-31T03:26:55Z — branch created, ledger seeded.
- 2026-12-31T03:27:31Z — read-only: `backfill_state` done (1,027 of 1,027: 1,026 done, 1 skipped; 0 failed; 0 await a
  first vector) and the trigger values (`docs/build/reports/live/M4c.7/backfill-and-triggers.txt`).
- 2026-12-31T03:29:55Z — fixture CPU benchmark: build machine (M3 Pro) 0.00184 s/file, 1.12 ms/page; es-vm in the
  release's app image, no network, 0.00443 s/file, 3.10 ms/page, `vm_cpu_factor` 2.69 (`cpu-bench.txt`). Recorded in
  RB-8's new section.
- 2026-12-31T03:30:58Z — pre-state of mutations 1 to 3 (`prestate.txt`): release 59d4adc, `/healthz` 200, plan
  `free`, one active key, `spend_budgets` for December, θ NULL, 791,351 listable documents; `rerank_enabled = false`
  in the release's `config/search.toml`.
- 2026-12-31T03:32:19Z — mutation 1: `es-admin account plan <login> bench --reason …` → "plan free → bench"; the
  temporary key created (scopes `read:documents`, `ask:query`, 30 days), its value only in a 0600 file on es-vm
  (`mutation1.txt`).
- 2026-12-31T03:32:48Z — mutation 2: `systemctl restart es-stack` (exit 0); `/healthz` 200 at 03:33:30Z on the same
  release; `sync; echo 3 > /proc/sys/vm/drop_caches` at 03:33:31Z (buff/cache 2,622 → 561 MB).
- 2026-12-31T03:33:32Z — mutation 3: `bench run --cold --rerank off` started on es-vm (app image 59d4adc, the
  `es_edge` network, `--base-url http://api:8000`, `--public-url` the public name).
- 2026-12-31T03:37:22Z — `make canary` (port 55447, fresh server): 18 passed; coverage 101 surfaces, 0 violations.
- Finding (R6 and ρ): the contract's code anchors name "the R6 harness (M3.8, M3.9)", but no `es-eval` step runs
  R6: `answers` has pass 1's and pass 2's steps (`r1`, `pin2`, `r23`, `ga-x`, `calibrate`, `judge`, `flags`), whose
  item lists leave the reserve out (`passtwo.run_items_of`, `r23_items`), whose spend sessions are held to pass 2's
  go (`answerpass.within_two`), and none pins the shipped prompt over every item or prints the launch gate report's
  per-sentence lines; row 9 at N = 120 needs the reserve's search runs judged. ρ on the production corpus has no
  tool either: `gaterun`'s ρ variants run on S1 over a DSN, and nothing reaches the VM's database or carries S1's
  grades to the production corpus. Building both is far past the ticket's 400 lines and is a new kind of work under
  the pre-authorization (void on "a new kind of change"): stop and ask, an insert proposed (RETURN PASS).
- 2026-12-31T04:31:53Z — the benchmark ended, exit 0: 57 rows, 29 breaches (`mutation2-and-bench.txt`). Calls:
  search 9,623, similar 500, document 500, Ask 30. Spend from the product's ledger: Claude $0.941283 (30 Asks,
  `llm_month`), Voyage `embed_query` 1,020 calls $0.001047. No R6 money was spent; the $3.25 reserve is untouched.
- 2026-12-31T04:33:58Z — the temporary key revoked (`es-admin key revoke`, exit 0) and its 0600 file shredded;
  04:34:03Z mutation 1 rolled back (`account plan … free`, "plan bench → free"); 04:34:07Z the after-state
  (`after.txt`): plan `free`, one active key (the operator's), `/healthz` ok on the same release.
- 2026-12-31T04:34:18Z — journald scan on es-vm since 2026-12-24T04:35Z: 978,931 lines, 0 matches for the eight
  secret shapes (counts only; `journald-scan.txt`).
- 2026-12-31T04:36:27Z — table sizes at 791,351 documents (`table-sizes.txt`); 0 monitors. 04:37:08Z the run's
  directory on es-vm removed; the S1 database container on the build machine stopped.
- Finding (loopback leg and the client-ip alert): every request of the benchmark's loopback leg reached the api
  without the proxy's client-address header, so the api logged `ALERT client-ip-lost` (10,413 journald lines,
  03:33Z to 04:32Z) and the alert bridge wrote two `ops.alert` lines (03:33:34Z, 03:57:48Z). The alert is right about
  the request it saw; a benchmark leg that bypasses the proxy will always trip it. Opened D-M4c.7-5 (D).
- 2026-12-31T04:38:55Z — D-M4c.10d-3's step 4 read: no `dmca-designation` alert since the deploy, past the hour
  (`alerts.txt`); the row is DONE.
- 2026-12-31T04:40Z — `make lint` failed on the new report: `tests.lint`'s eval-text rule read vmbench's
  `query_embedding.method` string (29 words) as prose (REQ-D3-02). The string is shortened in `vmbench.py` to 16
  words, a test checks that no string in a built report (cold and first) is prose, and the committed report's one
  `method` string is replaced by the new text. That is a text-only edit of a tool label: no figure changed, and
  `vmbench.validate` is clean on the edited file. The precedent is M3.9's `LEFT_OUT_MODEL`.
- 2026-12-31T04:44:11Z — `make lint` clean; `test_vmbench.py`, `test_runbooks.py`, `test_launch_checklist.py` 97
  passed; the tests that read `eval/reports/` (eval isolation, public lint, eval replay, LLM config) 290 passed.

## Self-review

- **Scope.** No VM resize, no threshold or budget moved, no `assumptions.csv` edit, θ not set, no Voyage limit
  touched, no hosted client run, no GATE-G3 disposition, no box of the launch checklist or of a HUMAN row ticked.
  The only production writes are mutations 1 to 3, each with its pre-state, and the two rollbacks (key, plan).
- **Privacy.** The captures were scanned for address shapes, account and key ids with a value, `esk_` values, the
  operator's login and mail addresses: none. The key id written is a row id, not the key; the operator's login is
  `<login>` throughout. The benchmark report holds no query text (`bench queries` kept them outside git).
- **The exit report** says plainly that GATE-G3's readout is not complete (rows 1 and 5 not measured; rows 11, 12
  and 15 open), so §11.1's M4c exit criterion is not met by this run. It proposes no answer.
- **The code change** is one string and one test; the test fails on the old string (`is_prose` reads it True).

## Gap table

| Clause / AC | Verdict | Evidence |
|---|---|---|
| AC-1 backfill | MET (live-executed) | `backfill_state` 03:27:25Z: done, 0 failed |
| AC-2 CPU benchmark | MET (live-executed) | `cpu-bench.txt`; RB-8's new section; exit report Appendix G |
| AC-3 benchmark report | MET (live-executed) | `eval/reports/bench-2026-12-31.json`, `validate` clean; 29 breaches reported, none hidden |
| AC-4 R6 | NOT MET | no `es-eval` step runs R6 on every item with the reserve; D-M4c.7-1 (H); RETURN PASS proposes insert M4c.7a |
| AC-5 ρ, production | NOT MET | no tool reaches the production corpus; D-M4c.7-2 (H); the same insert |
| AC-6 θ | MET (live-executed read; refusal fixture-verified) | θ NULL, the operator's choice; `semantic` refused while θ is off |
| AC-7 hosted client | MET (engineered); human-completed in D-M4c.7-3 | probe check 9 at 200 (2026-12-30); the hosted-client run is mutation 6, the operator's |
| AC-8 Voyage limits | MET (engineered); human-completed in D-M4c.7-4 | the lowering waits on R6 and ρ (L-6); mutation 5, the operator's |
| AC-9 exit report | MET (live-executed) | `docs/build/readouts/M4c-EXIT.md`, rows 1 to 15, the triggers, Appendix G, canary and journald |
| AC-10 universal | MET | dates from `date -u`; harness header; protected records gained lines only at their ends |
| BM-PROD-01 | MET | mutations 1 to 3 inside the pre-authorization, pre-state first, rolled back |
| BM-GATE-05…09 | MET | the exit report's agent-drafted block has its sha256 and proposes no answer; GATE-G3 is next |
| BM-STATUS-01 | MET | layers stated per row |
| BM-CI-01 | at the PR | `ci-boundary.sh --pr` |
| BM-DIGEST-01 | at close | `digest.sh --write` |
| Size budget ≤ 400 | MET | code and tests about 25 lines; the rest is records and the report |

## Evidence log

The local verification, at host load 6 to 9:
- **`make lint`** (2026-12-31T04:44Z): clean (ruff, format, mypy, and the lint harness with `eval-text` and
  `public`).
- **`make pytest`**, twice, gave the known connect-time drops ("server closed the connection unexpectedly", the
  local pitfall seen at M4b.2 and M4c.2a). The first run, on `es-testdb-55447`: 5,675 passed, 18 failed, 843 errors.
  The second, on a fresh `es-testdb-55448` (04:48Z to 04:51:36Z): 5,353 passed, 25 failed, 1,155 errors. The server
  did not restart in either run. Its only `FATAL` lines are the tests' own `pg_terminate_backend(pg_backend_pid())`.
  - The 89 files with a failure or an error were re-run on the same server with two workers: **1,358 passed**.
  - `tests/unit/test_compose.py::test_the_db_digest_lives_in_one_file` fails locally on the worktree's gitignored
    `scratch/nd.txt` and `scratch/nightly.txt`. Those are an earlier session's files, CI has no `scratch/`, and this
    diff holds no digest. The files were left in place.
- **The serial leg** that `make` skipped, run by hand: `tests/pipeline/test_poller.py` 22 passed.
- **`make canary`** (03:37:22Z, e940ea8): 18 passed, 101 surfaces, 0 violations. Nothing under a route changed since.
- **Not run:** `make contract` (no response changed) and `make eval-replay-measure` (no write path, ingest, search or
  registry code changed; the code diff is one label in `es_eval.vmbench` and one test).
- The bench report was validated after the label edit: `vmbench.validate` returned `[]`.
- **Python:** the local `.venv`. CI's interpreter is read at the PR's checks.

## Evidence report

- **PR:** #91 (https://github.com/SteveVitali/episteme-search/pull/91), base `main`, head 9cae906 at the checks' read.
- **CI:** `ci: pass #91@9cae906 (test 52904831298; images 52904831276; eval-replay 52904831346)`, read with
  `ci-boundary.sh --pr 91` at 2026-12-31T05:12:24Z.
- **ACs:** AC-1, AC-2, AC-3, AC-6, AC-9 and AC-10 met, live-executed (AC-6's refusal fixture-verified). AC-7 and AC-8
  met at the engineered layer, human-completed in D-M4c.7-3 and D-M4c.7-4. AC-4 (R6) and AC-5 (ρ on the production
  corpus) missed: no tool (D-M4c.7-1, D-M4c.7-2). The RETURN PASS proposes insert M4c.7a.
- **Deferrals:** opened D-M4c.7-1 (H), D-M4c.7-2 (H), D-M4c.7-3 (P), D-M4c.7-4 (P), D-M4c.7-5 (D). Closed
  D-M4c.10d-3.
- **Readout:** `docs/build/readouts/M4c-EXIT.md`, Status PENDING, agent-drafted sha256 prefix 21926612b97e. GATE-G3
  is next and is the operator's.
- **Production:** mutations 1 to 3 under the pre-authorization, each with its pre-state, both rollbacks done (the
  key revoked, the plan back to `free`). Spend: Claude $0.94, Voyage $0.001 (the product's ledger).
- **Testdb containers:** `es-testdb-55447` and `es-testdb-55448`, started by this run, stopped (`--rm`).

**Closed:** 2026-12-31T05:12:24Z (`date -u`).
