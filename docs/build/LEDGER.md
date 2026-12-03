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
projectStatus:   NOT_STARTED        # NOT_STARTED | IN_PROGRESS | BLOCKED | PAUSED | DONE
nextTicket:      SETUP
lastCompleted:   (none)
blockedOn:       (nothing)          # REAL blocks only; a pending gate is a RETURN PASS row
pauseRequested:  false
returnPass:      (none)             # comma-separated ticket ids only
manifest:        docs/tickets/00_MANIFEST.md
canonicalSpec:   docs/episteme-search-spec.md
memoryRoot:      docs/build
dispatchTarget:  headless
buildWorktree:   (set at SETUP)
buildBranchBase: (set at SETUP)
pinnedBaseSha:   (set at SETUP)
chainTip:        (set at SETUP; advances per completed chained ticket)
benchmarkSet:    PENDING_CREATE     # S1 and the golden sets are built in-chain (M0.9, M1.9, M3.9; Part 10)
autonomy:        (set by orchestrate-build)
mergePolicy:     OPERATOR           # NONE | OPERATOR | AUTO-BOTTOM-UP
round:           1
harness:         (set by the driving session)   # optional: <harness>/<model-id>/<tier>
updatedAt:       2026-12-03T02:40:25Z
```

## OPEN FINDINGS

(none — carry cross-ticket findings here; not per-ticket blocks)

## GATE DECISIONS

<!-- Append rows at the END, newest last. date = `date -u +%FT%TZ` at receipt; answer = the operator's
     exact words in quotes + channel; consequence = the recorder's labelled reading; kind ∈ decision |
     pre-authorization | confirmation | waiver | correction. A decomposition never writes a decision row. -->
| date | ticket | gate | item | answer (verbatim) | consequence | kind |
|---|---|---|---|---|---|---|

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
