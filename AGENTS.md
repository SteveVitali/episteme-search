# AGENTS.md: episteme-search

The spec is **ratified**: `docs/episteme-search-spec.md` (assembled from `docs/spec_src/`) is canonical and the research
ledger is frozen. The repository is in its **build phase** (agent-skills `decompose-spec` and `orchestrate-build`,
https://github.com/SteveVitali/agent-skills). There is no source code yet.

## Orient

1. Read the head of `docs/build/LEDGER.md` (`sed -n '1,/^## OPEN FINDINGS/p'`). Its `CURRENT STATE` block names the
   next chain row (`nextTicket`). One chain row per fresh context.
2. Read that row in `docs/tickets/00_MANIFEST.md` (the chain, the invariants I-1 to I-16, the gates) and its contract in
   `docs/tickets/`; read `docs/tickets/DEFERRALS.md` first, every run. Tickets cite the spec's sections and requirement
   ids; they never restate the design.
3. Stop at every GATE row (GATE-G1 to GATE-G3, GATE-ACCEPT) until the operator dispositions its readout. HUMAN rows are
   the operator's work. The spec, `docs/spec_src/`, the research ledger and the design notes change only through the
   manifest's spec amendment protocol.

## Rules

- **One writer.** Only the coordinating session edits `CURRENT STATE`, row statuses, §Q and the change log. Row
  workers write only their own note (see `docs/research/_meta/briefs/_COMMON.md`).
- Notes follow `docs/research/CONVENTIONS.md`. **Nothing cited that was not read.**
- **Unlinked (brief K10).** Never name or link any prior design spec this project drew on, or its repository, in
  anything written here; restate what is needed.
- No personal data, local paths, secrets or API keys in the repository. Every timestamp is `date -u`.
- Freshness check before and after each wave:
  `bash <agent-skills>/skills/build-memory/scripts/check-build-memory.sh . --planning docs/research-ledger.md`

## Build memory

This repo uses committed build memory (agent-skills `build-memory` v2). If you are running a
build ticket, read these first:

- **`docs/tickets/DEFERRALS.md` — read it first, every run.** It is the append-only ledger of
  owed work. If your ticket (or a landed prerequisite) unblocks an `OPEN` row, closing it is
  part of your run. Never delete a row; a deferral not in the file did not happen. *(Critical
  Gotcha: skipping this is how obligations silently vanish between sessions.)*
- **`docs/tickets/00_MANIFEST.md`** — the ticket chain: the authoritative order, the four
  build rules, the requirement-ID index. A human can drive the chain from it alone.
- **`docs/build/LEDGER.md`** — the machine state (`nextTicket`, `chainTip`, gate decisions).
  `orchestrate-build` and `drive-build.sh` parse it.
- **`docs/build/`** — the record of what happened: `runs/<ID>.md` (per-ticket run ledgers),
  `pr/<ID>.md` (PR bodies), `BUILD_INDEX.md` (one row per landed ticket), `readouts/` (gates).
- **`docs/adr/`** — decision records; `README.md` is generated (`build-memory adr-index`) —
  never hand-edit it.

Rules that hold across the build: contracts and history are **append-only** (amend by adding a
dated note or a new ADR, never by rewriting a landed file); PRs **stack** (each ticket forks
from the previous ticket's branch); a **gate is a pause, not a block**; **secrets never** enter
any ledger (record `provided: yes/no`); every date comes from `date -u`. Validate with
`bash <skills>/build-memory/scripts/check-build-memory.sh .`, and before a closeout commit with
`check-build-memory.sh . --staged` (history mode: protected records only gain lines, at their ends).
