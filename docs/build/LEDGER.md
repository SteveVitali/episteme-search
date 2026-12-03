# Build ledger — the machine-state file
<!-- archive pointer slot (fill only when head text is archived): Archived <what> → docs/build/reports/ledger-archive/<file>, sha256 <64 hex> -->

> **OPERATING MODE.** Fresh session: read this ledger, then `docs/tickets/00_MANIFEST.md`,
> then `docs/tickets/DEFERRALS.md`. Run the row named by `nextTicket` via `implement-spec`;
> a gate is a pause, not a block. Resume line:
> `implement-spec spec=docs/tickets/<nextTicket file> worktree=<buildWorktree> base_branch=<chainTip>`
> - **Orient (BM-ORIENT-01):** read `sed -n '1,/^## OPEN FINDINGS/p'` of this file, the RETURN PASS table, its last three PHASE LOG entries, and the next row's manifest line + contract header — never this file, DEFERRALS or BUILD_INDEX whole.
> - **Clock (BM-CLOCK-01):** every date you write is `date -u` at that moment.
> - **CI (BM-CI-01):** read the PR checks at every ticket boundary (`ci-boundary.sh --ledger <this file> --ticket <lastCompleted> --stack`); red, pending or unreadable → `blockedOn`; never stack on red.
> - **Records (BM-HIST-01):** protected regions only gain lines, at their ends; run `check-build-memory.sh . --staged` before every closeout commit.
> - **Harness (BM-HARNESS-01):** record `<harness>/<model-id>/<tier>` in `harness:` and every run-ledger header; a different harness or model is a switch — only at a boundary, on the operator's words.
> - **Digest (BM-DIGEST-01):** `digest.sh --write` at every pause, session end and usage-limit event (+ the project's cadence); stop and ask on red CI, a date not from the clock, tentative words, an unlisted production change, a second human deferral, a harness change or a usage limit — silence is never consent.

## CURRENT STATE

```
projectStatus:   IN_PROGRESS        # NOT_STARTED | IN_PROGRESS | BLOCKED | PAUSED | DONE
nextTicket:      M0.5
lastCompleted:   M0.4
blockedOn:       (nothing)          # REAL blocks only; a pending gate is a RETURN PASS row
pauseRequested:  false
returnPass:      (none)             # comma-separated ticket ids only
manifest:        docs/tickets/00_MANIFEST.md
canonicalSpec:   docs/episteme-search-spec.md
memoryRoot:      docs/build
dispatchTarget:  headless
buildWorktree:   ../episteme-search-build
buildBranchBase: build/episteme-search
pinnedBaseSha:   d67bcafdd0be0571958dd3cc543de4bbc446fa59
chainTip:        build/m0.4-registry-and-rights-resolution
benchmarkSet:    PENDING_CREATE     # S1 and the golden sets are built in-chain (M0.9, M1.9, M3.9; Part 10)
autonomy:        auto
mergePolicy:     OPERATOR           # NONE | OPERATOR | AUTO-BOTTOM-UP
round:           1
harness:         claude-code/claude-opus-5-5/headless   # optional: <harness>/<model-id>/<tier>
updatedAt:       2026-12-03T11:23:09Z
```

## OPEN FINDINGS

(none — carry cross-ticket findings here; not per-ticket blocks)

## GATE DECISIONS

<!-- Append rows at the END, newest last. date = `date -u +%FT%TZ` at receipt; answer = the operator's
     exact words in quotes + channel; consequence = the recorder's labelled reading; kind ∈ decision |
     pre-authorization | confirmation | waiver | correction. A decomposition never writes a decision row. -->
| date | ticket | gate | item | answer (verbatim) | consequence | kind |
|---|---|---|---|---|---|---|
| 2026-12-03T06:24:43Z | HUMAN-H2 | H2 | item 3 (no Actions spending increase) | "Confirmed: no increase" (chat, answering the H2 question) | recorder's reading: item 3 human-completed; with items 1 and 2 read live, H2 is signed (readout HUMAN-H2); M0 may start | confirmation |
| 2026-12-03T06:24:43Z | ALL | landing | who lands chain PRs | "Your merge tool (Recommended)" (chat, answering who lands the PRs) | recorder's reading: mergePolicy stays OPERATOR; the operator's merge tool (pr-chain-merge / the factory poller, its own session) lands green chain PRs oldest first; no ticket and no driver merges; a landing barrier not yet met stops the drive | decision |
| 2026-12-03T06:24:43Z | ALL | dispatch | worker model and effort | "make a note so that those 8 tickets you pointed out have implement-spec sub-agents at xhigh, not high" (chat; the eight: M0.2, M1.6a, M1.7b, M3.3, M3.6, M4a.3, M4c.2, M4c.5b; Opus 5.5 1M, high elsewhere) | recorder's reading: drive-build.sh runs with --agent-cmd docs/build/tools/headless-agent.sh, which picks the effort from nextTicket | decision |
| 2026-12-03T06:24:43Z | ALL | autonomy | drive posture | "please begin the orchestrate-build drive, working fully autonomously and only pausing at the predefined gates, and raising any questions, judgement calls, or other input you need from me interactively as you go, using your best judgement" (chat) | recorder's reading: autonomy auto, headless workers with bypassed permissions; stops at GATE rows, HUMAN rows, landing barriers and real blocks; this never answers a human, rights, counsel, publication or acceptance item | decision |
| 2026-12-03T08:21:14Z | M0.1 | digest | nightly minutes scope (D-M0.1-1 follow-on) | "Accept repo-only (Recommended)" (chat, answering how the 1,800-minute throttle should treat minutes shared across the account's private repos) | recorder's reading: the nightly minutes report and its 1,800-minute throttle count this repository's minutes only; no account-wide token, no follow-up ticket; the throttle may trip late if other private repos spend minutes | decision |

## RETURN PASS

| ticket | gates | what the operator must do | re-run line |
|---|---|---|---|

## PHASE LOG — Round 1

<!-- The LAST region and the only append target: new entries go at EOF; a new round opens
     `## PHASE LOG — Round <n>`. One entry per event, <= 2 KiB, no markup before the kind:
     `<date -u +%F> — <ID> <kind> — branch · PR · base · summary · **Verify:** … · **Deferrals:** … · **Deviations:** … · chainTip → … · next → …`
     with optional `· ci: … · layer: … · harness: …`. kind ∈ done | blocked | inserted | split | gate |
     pause | round | correction | restored | repair | harness-switch | retroactive. A repair names its gap:
     `repair — close: <what> (<worker>, why)` / `repair — ci: #<n> read pass`; a second close repair in a
     round sets blockedOn. -->

- 2026-12-03 — ROUND1 round — Ledger created by decompose-spec from `docs/episteme-search-spec.md`; 86 chain rows: 57 runnable implement-spec tickets, the skeleton M4c.8, 16 HUMAN markers, GATE-G1 to GATE-G3 and 9 tail rows (8 runnable, GATE-ACCEPT); seeded after the Phase-4 adversarial review (d-01 to d-11, recorded in the manifest's Decomposition decisions); tail=full; no pre-authorization given; plan revisable at run time.
- 2026-12-03 — HUMAN-H21 inserted — no branch · no PR · base: none (planning, before SETUP) · the operator's rulings Q-97 to Q-100 applied by the spec amendment protocol (spec v1.1; manifest `## Spec amendments applied`); HUMAN-H21 (Q-99) inserted as `04a_HUMAN-H21__episteme-r2-read-access-and-commit.md` before M0.4, blocking M0.4, M0.6, M0.7 and M0.9 (manifest `## Plan extensions`); the chain is 87 rows with 17 HUMAN markers · **Verify:** `BUILD.sh` and `check_spec.py` 0 failures; `worksheet.py --check` current; `check-build-memory.sh` exit 0 · **Deferrals:** none · **Deviations:** none · chainTip → (set at SETUP) · next → SETUP
- 2026-12-03 — SETUP done — branch build/episteme-search · no PR · base d67bcaf (origin/main) · worktree `../episteme-search-build` (a sibling of the main checkout; a relative path, so no machine path is committed, K13) · baseline green: build-memory check (build and planning), BUILD.sh --check, check_spec.py, worksheet --check, build_svgs --check; no code yet, so no product baseline · benchmark set built in-chain (M0.9, M1.9, M3.9) · autonomy auto, dispatch headless through `docs/build/tools/headless-agent.sh` (Opus 5.5 1M; xhigh for eight named tickets, high otherwise; GATE DECISIONS) · **Deviations:** the branch base is `build/episteme-search`, not `<whoami>/episteme-search`, so the local account name stays out of pushed refs (K13) · chainTip → build/episteme-search · next → HUMAN-H2 · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — HUMAN-H2 gate — no branch · no PR · H2 signed on the operator's words (readout HUMAN-H2; GATE DECISIONS 2026-12-03): items 1 and 2 read live, item 3 operator-reported; protection re-read at SETUP (2026-12-03T06:27:40Z): private, required check `test`, force pushes off · M0 entered · chainTip → build/episteme-search · next → M0.1 · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — M0.1 done — branch build/m0.1-toolchain-clock-socket-guard-ci · PR #1 · base main (= build/episteme-search @ c3931f5) · the hash-locked 3.14 project (virtual; lock = §11.3 baseline), `es/clock.py`, one lint harness (3 import rows, clock lint with kin, layout), socket guard + marker audit (`tests/network/{extraction_gate,eval_replay,nightly}`) + loopback-DSN check, app and db images (db FROM the §3.1 digest, the one pin), both Compose files, Makefile, `ci`/`images`/`nightly` workflows and the 1,800-minute throttle; Appendix G M0.1: google-genai 3.7.0 py3-none-any installs under 3.14.10 · **Verify:** make test green (244 passed); make up green on a clean volume (startup test 19 passed); image tests 23 passed; independent fresh-context review folded in; `test` 33 s on the PR · **Deferrals:** opened D-M0.1-1 (first real nightly on main), D-M0.1-2 (first live docs-only test); closed none · **Deviations:** ≈3,400 changed lines excl. uv.lock vs the 1,200 budget (≈2,360 under tests/), recorded not split; minutes report counts this repository only (ADR-002); `test` on PRs and main pushes only (ADR-002) · chainTip → build/m0.1-toolchain-clock-socket-guard-ci · next → M0.2 · ci: pass #1@ee2a20e (test 47055397637; images 47055397568) · layer: engineered · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — M0.2 done — branch build/m0.2-migration-0001-ids-schema-tests · PR #2 · base main (= build/m0.1-toolchain-clock-socket-guard-ci @ 625c166; PR #1 merged 07:23:09Z as bae9496) · 0001 byte for byte (§3.2's digest), the §3.2.2 runner and `python -m es.ops.migrate_and_gate` (migrate, seed), `es/ids.py` (§3.3 vectors, §1.5.1 prefixes), `es/config` (Settings, policy seed, the one quotas loader; §10.5's block verbatim), the §11.4.2 clone harness, catalog snapshot (REQ-F2-02 counts), schema-rule tests, `migration` and `config-readers` lint rows; `images` migrates the built db and runs tests/db · **Verify:** make test green (414); down -v + make up green; two independent fresh-context reviews folded in (ten fixes, each mutation-checked); CI runner clone median 13 ms, drop 5 ms, Postgres layer 11 s (no xdist) · **Deferrals:** opened none; closed none (the two kind-H handoffs are §11.1 rows, Q-97) · **Deviations:** ≈3,420 changed lines vs the 1,200 budget, not split; `images` path filter left at §11.6's list (ADR-003); the session resumed an unrecorded earlier run · chainTip → build/m0.2-migration-0001-ids-schema-tests · next → M0.3 · ci: pass #2@e52d327 (test 47070307194; images 47070307135) · layer: engineered · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — M0.3 done — branch build/m0.3-queue-and-worker · PR #3 · base main (= build/m0.2-migration-0001-ids-schema-tests @ 5608d1a; PR #2 merged 09:11:16Z as 1b5c5a5; PR #3 retargeted to main) · the §3.8 queue (`es/worker/queue.py`: enqueue + NOTIFY, SKIP LOCKED claim at generation + 1, fenced steps with §3.4's order guard, heartbeat, finish, retry → queued/dead at 8 with jitter under the 1 h cap, fail, cancel, reaper over lockable rows), `last_error` class and code only, the `embed` key counter, schedules (latest missed period, UTC), §3.8.1's slots and the kind registry (empty in production), `python -m es.worker` (LISTEN + poll, claim loop, reaper, scheduler; idle-in-transaction bound); `make up` starts the worker · **Verify:** make test green (462); make up green, live scheduler and reaper drive; real processes killed mid-job and run two at once; independent fresh-context review folded in (no blocker; 12 findings fixed or recorded); 17 mutations killed · **Deferrals:** opened none; closed none (REQ-A3-17's document clause is §11.1's, M0.8) · **Deviations:** reaper selects with SKIP LOCKED; jitter before the cap; ≈2,290 changed lines vs the 900 budget, not split (ADR-004); validator flags drive-build.sh's own LEDGER.md.drive-lock in the working tree (tooling gap) · chainTip → build/m0.3-queue-and-worker · next → HUMAN-H21 · ci: pass #3@3e87ba3 (test 47083911912; images 47083912039) · layer: engineered · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — HUMAN-H21 gate — no branch · no PR · H21 signed on the operator's words before SETUP (readout HUMAN-H21, Status: SIGNED; commit 9332083, in the chain): read access given in chat; the port pinned at 7f69402d120c8fddb40e2c7ac20112b30aee2550 (spec §11.12's commit; the research's e1a536ed is its ancestor, ported files identical); all three marker items ticked with the readout as evidence · re-read at this boundary (2026-12-03T10:24:10Z): the pin resolves on the private remote (committed 2026-12-01T20:19:15Z); PR #3 CI pass #3@5aea3e0 (test 47085020064; images 47085019872); origin/main 1b5c5a5 has the same tree as 5608d1a, the chain's base · **Deferrals:** none cite H21; opened none, closed none · M0.4, M0.6, M0.7, M0.9 and M3.5 port at the pin · chainTip → build/m0.3-queue-and-worker (unchanged) · next → M0.4 · harness: claude-code/claude-opus-5-5/headless
- 2026-12-03 — M0.4 done — branch build/m0.4-registry-and-rights-resolution · PR #4 · base main (= build/m0.3-queue-and-worker @ 0b7fc6b; PR #3 merged 10:38:50Z as 6a1862c; PR #4 retargeted to main) · the registry (v1 = the research CSV, v2 + `marketbeat.com`; whole-file refusals; the one-transaction loader under the exclusive rights lock: flag rule, re-resolution, `sync_search_rows`, summaries deleted, audit rows), the three-step host match on the bundled suffix list, the pure signal parsers and wire/access detectors (ported at the H21 pin), the P3 resolver and its merge, the §3.12 types, the `pipeline_versions`/rights-lock/`audit_log` helpers, the personal-data scanner · **Verify:** make test green (736); app image ships `data/`; two live loader drives on scratch databases (one exposed a merge defect, fixed); independent fresh-context review folded in (no blocker; 6 fixed with tests, 1 deferred); 25 mutations, 24 killed, the survivor's dead code removed · **Deferrals:** opened D-M0.4-1 (H, M1.7b: a registry version newly opting a stored outlet out removes its documents); closed none · **Deviations:** a loosening row refuses the whole load; registry evidence tightens the explicit class; ≈2,210 product + 2,040 test + 890 data lines vs the 1,800 budget, not split (ADR-005) · chainTip → build/m0.4-registry-and-rights-resolution · next → M0.5 · ci: pass #4@0ebc99c (test 47094850672; images 47094850724) · layer: engineered · harness: claude-code/claude-opus-5-5/headless
