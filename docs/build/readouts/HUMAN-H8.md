# HUMAN-H8 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H8: "the GCP project on Episteme's billing account with budget rights" — HP-4; Q-25; blocks M4c.1; "before M4c.1; creating the project early costs nothing".
Spec §9.13, launch checklist row HP-4: "create the project, hold budget rights" — H8 — blocks M4c.1.
Spec §9.1, Project: "a new GCP project on Episteme's billing account (Q-25)"; Who runs it: "the operator, with the operator's own credentials (a budget needs a billing role); CI runs mock tests only".
Spec §9.2: "project budget **$64**, stop at **$76.80**"; "The GCP budget covers this project only, with `INCLUDE_ALL_CREDITS`; thresholds 0.5, 0.8 and 1.0 of actual spend and 1.0 of forecast."
Marker `docs/tickets/57_HUMAN-H8__gcp-project-and-budget-rights.md`, exit criterion: "Both items ticked."
- The project is on Episteme's billing account (§11.8 H8).
- The operator holds budget rights on it (Part 09 §9.2, §9.13 HP-4).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("before M4c.1"): PHASE LOG 2026-12-22T22:01:37Z, next → HUMAN-H8; M4c.1's landing barrier is met: PR #60 (M4b.4, the M4b exit) MERGED to `main` at 2026-12-22T20:50:49Z (`gh pr view 60`). Read 2026-12-22T22:03:06Z. Layer: live (trigger met).
- Item 1 (Episteme's billing account): GATE DECISIONS 2026-12-07T08:10:34Z (HUMAN-H20, operator-performed): `episteme-search-prod` created and linked to "<their open account>", read back ACTIVE, billingEnabled true; the billing account id deliberately not recorded; readout HUMAN-H20 Signature: "This project is H8's too." No record says the linked account is Episteme's. Read 2026-12-22T22:03:06Z. Layer: live for "billing-linked" (2026-12-07), none for "Episteme's" (pending).
- Item 2 (budget rights): GATE DECISIONS, RETURN PASS and DEFERRALS hold no H8 words or row; the marker's two boxes are unticked. Read 2026-12-22T22:03:06Z. Layer: none (pending).
- No cloud probe: this session made no `gcloud` call (no ticket before HUMAN-H18 uses the operator's login; M4c.1 contract "Production mutations: none"). Read 2026-12-22T22:03:06Z. Layer: n-a.
- CI at the chain tip: `ci-boundary.sh --ticket M4b.4 --stack` read pass #60@22b124a (eval-replay 51163551811; test 51163551647; extraction-gate 51163551563; images 51163551572). Read 2026-12-22T22:02:41Z. Layer: live.

<!-- agent-drafted:begin sha256=0a53fe6ea8183dcb49e0e6f2c544054f2ca8f0117e6e4df90327c75d62e94e15 -->
What the operator does to pass this row (marker HUMAN-H8; spec §11.8 H8, §9.1 "Project" and "Who runs it", §9.2 "The GCP budget", §9.13 HP-4; Q-25).
(1) Item 1, the billing account. HUMAN-H20 created the project `episteme-search-prod` under your login on 2026-12-07 and linked it to "<their open account>" (GATE DECISIONS 2026-12-07T08:10:34Z; read back ACTIVE, billingEnabled true). H8 creates no other project (marker: "this row adds the billing account and budget rights and creates nothing new"). The record does not say whether that billing account is Episteme's (Q-25: "a new project on Episteme's billing account, with its own budget"). Say in your own words that the linked account is Episteme's, or relink it with `gcloud billing projects link episteme-search-prod --billing-account=<Episteme's account>` under your own login. Report it as done, provided: yes/no. The billing account id is never written to the repository; M4c.1's program reads it as configuration at HUMAN-H18.
(2) Item 2, budget rights. Part 09 §9.2's budget covers this project only: $64, with thresholds 0.5, 0.8 and 1.0 of actual spend and 1.0 of forecast, and the capper stopping `es-vm` at $76.80 (1.2). M4c.1's program declares it, and you create it with `pulumi up` at HUMAN-H18 under your own credentials (§9.1: "a budget needs a billing role"). So your login needs a role on that billing account that may create budgets (for example Billing Account Administrator or Billing Account Costs Manager), plus the project rights `pulumi up` needs. Say in your own words that you hold them.
To check without writing anything, you can run these yourself: `gcloud billing projects describe episteme-search-prod` (the linked account and billingEnabled) and `gcloud billing accounts get-iam-policy <that account>` (your role). Report only yes/no, never the id. This session ran no `gcloud` call and probed no cloud account. H20's leave covered M1.11's VMs only, and no ticket before HUMAN-H18 uses your login (M4c.1 contract: "Production mutations: none").
The question at this boundary: (a) confirm items 1 and 2 now, in your words, and tick the marker's two boxes; or (b) go on to M4c.1 with H8 open. M4c.1 then runs on mocks and opens a kind-P D-row withholding "the program targets the real project" (its Gate status). That is this row's first deferral (marker: "Deferrals so far: 0"), and it needs your explicit words. A second deferral stops the chain for an explicit choice. Or (c) hold the chain here until H8 is done. H11 and H12 come after H8 in M4c (spec §11.1, M4c entry).
After the answer, the recorder copies your words to GATE DECISIONS, appends the Signature here (changing only the `Status:` line) and moves `nextTicket`. This draft proposes no answer and ticks no box. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
**Operator decision (verbatim, received 2026-12-22T22:13:24Z via chat):** "Both yes: Episteme's account, I hold the roles", answering
whether to defer H8 and go on to M4c.1, confirm both items, or hold. Item 1: the billing account linked to
`episteme-search-prod` is Episteme's (provided: yes; no id recorded). Item 2: the operator's login holds a billing role
that may create budgets and the project rights `pulumi up` needs (provided: yes). The marker's two boxes are the
operator's to tick; `Status:` stays PENDING until then.
GATE DECISIONS row: 2026-12-22T22:13:24Z | HUMAN-H8
Recorded by claude-code/claude-opus-5-5/orchestrator, which does not sign. The decision confirms no agent-drafted block (0a53fe6ea818).
