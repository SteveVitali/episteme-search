# HUMAN-H7 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H7: "settle about 40 answer-label disagreements (17 to 83), about 40 min (assumed, Part 10 §10.10)" — Q-56; blocks M3.9's second pass; GATE-G2.
Marker `docs/tickets/42_HUMAN-H7__answer-label-disagreements.md`, exit criterion: "Both items ticked. M3.9 is then re-run (pass 2, idempotent)."
- About 40 answer-label disagreements (17 to 83) settled; about 40 min (assumed, Part 10 §10.10).
- The count settled and the date recorded in the readout.

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("M3.9 pass 1") — PHASE LOG 2026-12-16T04:43:48Z: pass 1 done, 4 disagreements exported — read 2026-12-16T04:53:47Z — layer: live-executed (trigger met)
- Item 1 (the settlement) — the packets' directory, outside git: `disagreements.jsonl` with 4 packets (sha256 38e37a693f06), each with both labels; no `settlements.jsonl` beside it; no operator words in GATE DECISIONS — read 2026-12-16T04:54:58Z — layer: none (pending)
- Item 2 (the count and the date) — 0 of 4 settled — read 2026-12-16T04:54:58Z — layer: none (pending)
- The settlement command — run on a temporary copy of the packets, since deleted: stopped after one item, resumed at the second, ended at "4 of 4 settled"; the keys were `x` and `q`, the packets' text was not printed, and the real directory was not written — read 2026-12-16T04:54:58Z — layer: engineered
- CI at the chain tip — `ci-boundary.sh --ticket M3.9 --stack`: pass #49@506e24a (test 49720790724; eval-replay 49720790666) — read 2026-12-16T04:54:06Z — layer: live

<!-- agent-drafted:begin sha256=4a009b57a4528aad134093a94e78278b689bfd5c68ecc0a556d95ca1fd7e1e58 -->
What the operator does to pass this row (marker HUMAN-H7; spec §11.8 H7, §10.10; DEFERRALS D-M3.9-2).
(1) Settle. M3.9 pass 1 exported 4 disagreements between the two answer labelers, Sol and Astra: three sentences from answers (GA) and one from a summary (GSum). From the repository root run `make es-eval ARGS="settle --dir <h7 directory>"`. The directory is `episteme-search/m3.9-pass1/h7` inside the user cache directory, outside git, because it holds article text. Each screen shows the cited passages, the sentence and both labels. One key answers it, without Enter: `1` takes Sol's label, `2` takes Astra's, `s` supported, `p` partial, `u` unsupported, `c` contradicted, `x` leaves it unsettled, `q` stops. A stopped sitting goes on where it ended. There is no undo key: after a wrong key, say so before M3.9 runs again. An item left with `x` has a row, but takes no part in the judge's calibration and counts as an unsupported sentence elsewhere.
The passages hold about 3,100 words in all, so reading everything takes perhaps 10 to 15 minutes (assumed from the word count; the ledger's earlier "a few minutes" is low). The last line should read "4 of 4 settled".
(2) Say that it is done, with the count and the date, and tick the marker's two boxes. The marker expects about 40 items (17 to 83); pass 1 found 4 of 177 sentences, 2.3% against the 12% assumed. All 4 is the whole of the work that exists now; pass 2 may add a few when flags are confirmed.
(3) Optional in the same message, for M3.9 pass 2: do R2 and R3 run all six GA-X items (§10.10), or leave out the two held in the 20% reserve (§10.7)? The two rules conflict. The go on pass 2's spend is asked for separately, on the estimate the next M3.9 session prints before any paid call.
After the answer, the recorder copies the words to GATE DECISIONS, appends the Signature here and moves `nextTicket` to M3.9. This draft gives no view on any of the 4 labels. Nothing in this block was confirmed by anyone when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->

## Addendum 2026-12-30T12:02:53Z — the four items settled by the model, and M3.9's return pass (M3.9 return pass, claude-code/claude-opus-5-5/headless)

<!-- agent-drafted:begin sha256=f310bc4e613bf01d1ad6573ccf19fb793a76d0b9f7f47e95e09ed501d93aac93 -->
Facts, from `model-settlements.jsonl` beside the packets (outside git; `episteme-search/m3.9-pass1/h7` in the user cache directory) and from M3.9's return pass of 2026-12-30T12:02:53Z.
- The operator chose to have the model settle these items for now (GATE DECISIONS 2026-12-30T07:35:59Z). The command was `es-eval settle-model run`: 12 blind reads, 2026-12-30T11:25:48Z to 11:26:41Z. Then the change was put to the operator (GATE DECISIONS 2026-12-30T11:51:11Z, "Record the new verdicts (Recommended)"), and `settle-model import` wrote 4 rows, each holding three reads. Three are `supported`; `ga-c0c87d80eb` unit 5 is `partial`. The labeler is `model-settlement:claude-opus-5.5-xhigh@settle-model-1`, never `operator`. `settlements.jsonl` (the operator's file) does not exist.
- M3.9's return pass re-read the judge's calibration and the R1 to R3 reports on them with no vendor call (`docs/build/readouts/M3-EXIT.md`, addendum 2026-12-30T12:02:53Z).
- This row stays open (Q-113). Both marker boxes are unticked. The settlement screen of the readout block above still applies: an operator settlement of any of the 4 replaces the model's, and M3.9's reports are then re-read once more with no new spend.
This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->
