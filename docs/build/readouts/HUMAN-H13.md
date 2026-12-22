# HUMAN-H13 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H13: "Episteme's entity and DMCA agent registered with alternate names, the registration date in configuration; legal, privacy and abuse addresses (mail to the legal one is the notice intake, Q-81) and the provider that receives their mail, which the privacy page names (Q-93); governing law. Values stay outside the repository (Part 08 §8.10)" — HP-9, HP-C6-2; Q-39, Q-93; blocks GATE-G3 (REQ-C6-27, B2-23); during M4b.
Marker `docs/tickets/51_HUMAN-H13__legal-entity-dmca-agent-addresses.md`, exit criterion: "All seven items ticked; the values exist outside the repository, ready for the deploy (HUMAN-H18)."
- Episteme's legal entity details settled for the legal pages (Part 08 §8.10).
- The DMCA designated agent registered with the Copyright Office, with the alternate names (Part 02 §2.9; Q-39).
- The registration date set in configuration (Part 08 §8.10; REQ-B2-23's 60-day expiry alert reads it).
- Legal, privacy and abuse addresses; mail to the legal one is the notice intake (Q-81).
- The provider that receives their mail, which the privacy page names (Q-93).
- Governing law chosen.
- Every value kept outside the repository and supplied at deploy (Part 08 §8.10; K13; I-8).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("M4b entry, before M4b.1") — PHASE LOG 2026-12-22T14:22:39Z: M4a.6 done, next → HUMAN-H13 — read 2026-12-22T14:37:17Z — layer: live (trigger met)
- Items 1 to 7 — GATE DECISIONS and RETURN PASS hold no H13 words, DEFERRALS holds no row citing H13, and the marker's seven boxes are unticked — read 2026-12-22T14:38:51Z — layer: none (pending)
- The consumer — `docs/tickets/55_M4b.4__legal-pages-notices-operator-commands.md` owns the placeholders and the launch check. It expects the check to fail while H13 or H14 is open, and it never claims them — read 2026-12-22T14:38:51Z — layer: n-a
- CI at the chain tip — `ci-boundary.sh --ticket M4a.6 --stack`: pass #56@c668b0a (test 51081592598; eval-replay 51081592724; images 51081592628; extraction-gate 51081592604) — read between 2026-12-22T14:37:17Z and 14:38:51Z — layer: live

<!-- agent-drafted:begin sha256=b81733e1f17c1ee52034b8ba11ca98ac5ac59e40754fc43419228d9433b93108 -->
What the operator does to pass this row (marker HUMAN-H13; spec §11.8 H13, Part 02 §2.9, Part 08 §8.10; Q-39, Q-81, Q-93).
(1) Settle Episteme's legal entity: the name the legal pages carry (`{{ENTITY_NAME}}`; Q-39: the operating entity is Episteme's).
(2) Register the DMCA designated agent with the Copyright Office under that entity, with the alternate names `episteme-search`, `search.episteme.live` and `episteme.live` (Part 02 §2.9). The spec records the fee as $6 a designation, lasting three years. Keep the agent's name and street address (`{{DMCA_AGENT}}`) outside the repository.
(3) Note the registration date (`{{DMCA_REGISTRATION_DATE}}`). It becomes configuration, and an ops check alerts 60 days before the three-year expiry (REQ-B2-23; Part 09 §9.11).
(4) Choose the legal, privacy and abuse addresses (`{{LEGAL_EMAIL}}`, `{{PRIVACY_EMAIL}}`, `{{ABUSE_EMAIL}}`). Mail to the legal one is the notice intake (Q-81), and legal-intake mail is kept 3 years after a request closes (Q-93).
(5) Name the provider that receives their mail (`{{MAIL_PROVIDER}}`). The privacy page names it (Q-93).
(6) Choose the governing law (`{{GOVERNING_LAW}}`).
(7) Keep every value outside the repository: in your own records, ready for the first deploy (HUMAN-H18). M4b.4 defines the placeholders and the launch check that fails while any of them is unset. It does not define where the values live. Report each item as done, or provided: yes/no. Never paste a value into the repository, the ledger or a PR.
Schedule: the spec says H13 is started during M4b, because registration takes lead time, and is done before GATE-G3 (§11.1 M4c entry; GATE-G3 rows 11, 12 and 15). M4b's exit expects REQ-C6-27's launch check to fail while H13 or H14 is open.
The question at this boundary: (a) start H13 now, keep it on RETURN PASS, and let the chain go on to M4b.1, where M4b.4 opens a D-row that withholds the placeholder values (the marker's DEFERRALS rule) and H13 is owed before GATE-G3; or (b) hold the chain here until H13's seven items are done. Either way, the boxes are yours to tick.
After the answer, the recorder copies the words to GATE DECISIONS, appends the Signature here (changing only the `Status:` line) and moves `nextTicket`. This draft proposes no entity, address, provider or law. Nothing in this block was confirmed by anyone when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
**Operator decision on the schedule (verbatim, received 2026-12-22T14:56:03Z via chat):** "Continue to M4b, H13 later (Recommended)",
answering (a) continue to M4b.1 with H13 open or (b) hold the chain until its seven items are done. The items are not
done and no box is ticked; `Status:` stays PENDING. H13 stays on `returnPass`, owed before GATE-G3.
GATE DECISIONS row: 2026-12-22T14:56:03Z | HUMAN-H13
Recorded by claude-code/claude-opus-5-5/orchestrator, which does not sign. The decision confirms no agent-drafted block (b81733e1f17c).
