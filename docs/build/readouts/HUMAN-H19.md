# HUMAN-H19 readout
Status: SIGNED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Marker `docs/tickets/73_HUMAN-H19__production-voyage-and-backfill.md`, exit criterion: "All three items ticked. M4c.7 then reads the result (§11.2 "M4c.1 to M4c.6 and M4c.9 are offline")."
- "The opt-out date written to `voyage_training_opt_out_at` of the **production** database through the audited `es-admin policy set`".
- "`es-admin backfill seed` started; about 20.5 h unattended (§11.8 H19)."
- "The backfill finished, with its end recorded in the readout."

## Evidence (per item: source, `date -u` of the read, layer reached)
- Item 1: `docs/build/reports/live/HUMAN-H19/policy-set.txt`. Read 2026-12-29T08:12:26Z. Layer: live-executed.
- Item 2: `backfill-seed.txt`, `registry-load.txt`, `reset.txt` in the same directory. Read 2026-12-29T10:36:22Z. Layer: live-executed.
- Item 3: `end.txt` and `progress.txt` in the same directory. Read 2026-12-31T02:45:24Z. Layer: live-executed.

<!-- agent-drafted:begin sha256=3a82341a983e9717728c3db17fbdb5dc7e3569629578f6b1b02a5f67ce0638e1 -->
What the evidence shows for HUMAN-H19's three items. The orchestrator did the work under GATE DECISIONS 2026-12-28T20:59:51Z, 2026-12-29T08:08:43Z, 08:16:14Z, 08:28:15Z and 09:01:56Z.
(1) The opt-out date: `voyage_training_opt_out_at` is `2026-12-07T16:16:28Z`, version 1, in the production database, set 2026-12-29T08:12:26Z through `es-admin policy set` (`docs/build/reports/live/HUMAN-H19/policy-set.txt`).
(2) The seed: `es-admin backfill seed` first ran 2026-12-29T08:16:45Z. The files were queued again after the outlet registry was loaded, and the seed ran again at 10:31Z (`backfill-seed.txt`, `registry-load.txt`, `reset.txt`).
(3) The end: the last file finished 2026-12-31T02:29:22Z. `python -m es.ops.backfill_state` read `backfill: done` at 02:45:24Z: 1,027 of 1,027 files finished (1,026 done, 1 skipped as older than the 90-day window), 773,060 documents embedded, 0 awaiting a vector. Production holds 789,213 live documents, with the files polled since. Voyage for December: $5.47, against the $11 limit of the pre-authorization (`end.txt`, `progress.txt`).
Two facts beside the result. One `ingest_file` job reads `failed` (`registry_missing`, 2026-12-29T10:30:06Z): it is the failure accepted at 09:01:56Z, from before the reset, and its file is the skipped one. And the state command stops at `es_api`'s 5 s statement timeout at this corpus size; the reading above is the same command with a 120 s limit on that one read-only run (OPEN FINDINGS 2026-12-31T02:46:20Z).
The run took about 40 h, not the 20.5 h of §11.8.
The question: do you tick all three items? This block ticks no box and is not a signature. Nobody had confirmed anything in it when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
Operator decision (verbatim, received 2026-12-31T03:18:21Z via chat), items 1 to 3, on the agent-drafted block 3a82341a983e: "Tick all three (Recommended)"
GATE DECISIONS row: 2026-12-31T03:18:21Z | HUMAN-H19.
Signed by: the operator, in the words above. Recorded 2026-12-31T03:20:06Z by claude-code/claude-opus-5-6/orchestrator, which does not sign.
