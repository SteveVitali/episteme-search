# HUMAN-H14 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H14: "approve the rendered Terms, Acceptable Use and Privacy texts and set their effective dates" — HP-14; Q-40; blocks GATE-G3; after M4b.4.
Part 02 §2.14: "Three texts are published before the public tier opens, as versioned files (Part 08 §8.10). The operator approves the rendered texts (H14)."
Appendix B S-32: "The terms ask receivers to drop a match whose document answers 404; no recall event. Approved with the legal texts (H14) (O1)."
Marker `docs/tickets/56_HUMAN-H14__approve-legal-texts.md`, exit criterion: "All four items ticked, each approval in the operator's own words in the readout."
- The rendered Terms approved.
- The rendered Acceptable Use approved.
- The rendered Privacy text approved.
- Their effective dates set (Part 02 §2.14; Part 08 §8.8, §8.10).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("after M4b.4 lands"): PHASE LOG 2026-12-22T20:33:49Z, M4b.4 done, PR #60 merged to `main` at 2026-12-22T20:50:49Z (`gh pr view 60`), next → HUMAN-H14. Read 2026-12-22T21:55:52Z. Layer: live (trigger met).
- Items 1 to 4: GATE DECISIONS and RETURN PASS hold no H14 words, and the marker's four boxes are unticked. DEFERRALS holds D-M4b.4-2 (P, OPEN: the approval and the publish are HUMAN-H14's; it withholds REQ-C6-27's launch-check pass and the texts' "in force" state). Read 2026-12-22T21:55:52Z. Layer: none (pending).
- The drafts: `legal/terms/2026-12-22.md`, `legal/acceptable-use/2026-12-22.md`, `legal/privacy/2026-12-22.md`, `legal/index.md` (M4b.4, PR #60). Their placeholders are H13's values plus the computed tokens. Terms line 57 carries S-32's clause. Read 2026-12-22T21:55:52Z. Layer: fixture-verified (M4b.4's content checklists, `tests/unit/test_legal_texts.py`).
- How an approval takes effect: ADR-070 decision 2 (version = file date = effective date; rename, then `es-admin terms publish <doc> <date> --effective <date>`) and `es/shell/terms.py` `plan_publish` (a first version needs no notice; it is `current` from its date, `next` before it). Read 2026-12-22T21:55:52Z. Layer: n-a.
- The M4b exit report `docs/build/readouts/M4b-EXIT.md` item (6): the launch check fails while H13 or H14 is open, as intended. Read 2026-12-22T21:55:52Z. Layer: fixture-verified.
- CI at the chain tip: `ci-boundary.sh --ticket M4b.4 --stack` read pass #60@22b124a (eval-replay 51163551811; test 51163551647; extraction-gate 51163551563; images 51163551572). Read 2026-12-22T21:55:52Z. Layer: live.

<!-- agent-drafted:begin sha256=79d9c42d68d444dced90f3040dbebb4a83137db75668d3df3e90be604f8f089d -->
What the operator does to pass this row (marker HUMAN-H14; spec §11.8 H14, Part 02 §2.14, Part 08 §8.8, §8.10; HP-14; Q-40; ADR-070 decision 2).
(1) Read the three drafts M4b.4 wrote: `legal/terms/2026-12-22.md` (101 lines), `legal/acceptable-use/2026-12-22.md` (26 lines) and `legal/privacy/2026-12-22.md` (103 lines), with the index `legal/index.md`. The rendered form fills H13's eight values (`{{ENTITY_NAME}}`, `{{GOVERNING_LAW}}`, the three addresses, `{{MAIL_PROVIDER}}` and the DMCA agent and date) and the computed tokens (`{{WINDOW_DAYS}}`, `{{STORE_TABLE}}`, `{{NEVER_STORED}}`, `{{DMCA_ELEMENTS}}`). Until H13's values exist, the pages show `{{NAME}}` where a value goes. The local stack (`make up`, invented `.invalid` values) serves `/legal/<doc>`. The approval covers the text. H13 supplies the values.
(2) The Terms include S-32's clause (Appendix B, "Approved with the legal texts (H14)"), at line 57: "If a document you received in a match later answers 404, drop that match from your copy. No recall event is sent." Approving the Terms approves it.
(3) For each of the three texts, say in your own words whether it is approved as written or which changes you want. A change goes back to code as an amendment of M4b.4's drafts. No agent edits an approved text.
(4) Set each text's effective date (`YYYY-MM-DD`). ADR-070 decision 2: a version's name is its file's date and its effective date. For each document, the approved file is renamed from `2026-12-22.md` to its effective date and published with `es-admin terms publish <doc> <date> --effective <date>`. A document's first version needs no 30-day notice (ADR-069). It is in force from its date, and pending before it. The launch check (REQ-C6-27, M4c.6's checklist) passes only when each document has a version in force whose file exists, so each effective date must fall on or before launch. The publish writes `policy_config` on the production database, which exists only after the first deploy (HUMAN-H18). The rename is a repository commit: you can give words for the chain to make it, or make it yourself. D-M4b.4-2 stays OPEN until the publish is read back ("in force" on `/legal/<doc>`, and no "no published version" problem from the launch check).
The question at this boundary: (a) approve the texts now (items 1 to 3 in your words, with the dates of item 4 if you have them), H14 staying on RETURN PASS for the rename and the publish; or (b) continue to the next chain row (HUMAN-H8, then M4c.1) with H14 open on RETURN PASS, owed before GATE-G3. That is this row's first deferral (marker: "Deferrals so far: 0"), and it needs your explicit words. A second deferral stops the chain for an explicit choice. Or (c) hold the chain here until H14 is done. Whichever you choose, the four boxes are yours to tick.
After the answer, the recorder copies the words to GATE DECISIONS, appends the Signature here (changing only the `Status:` line) and moves `nextTicket`. This draft proposes no approval, change or effective date. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
**Operator decision (verbatim, received 2026-12-22T22:01:15Z via chat):** "I approve all three as written", answering whether to defer H14
and go on to HUMAN-H8, approve all three texts as written, or hold the chain. It approves items 1 to 3 for the three texts
as they stand: terms f09908045d52, acceptable-use 5e6ff537cd72, privacy 586a3db450a5 (sha256 of `legal/<doc>/2026-12-22.md` at the chain tip), including S-32's clause at line 57 of the Terms. Owed still: item 4 (each effective date), the rename,
the publish after HUMAN-H18, and the four boxes, which are the operator's to tick. `Status:` stays PENDING.
GATE DECISIONS row: 2026-12-22T22:01:15Z | HUMAN-H14
Recorded by claude-code/claude-opus-5-5/orchestrator, which does not sign. The decision confirms no agent-drafted block (79d9c42d68d4).
