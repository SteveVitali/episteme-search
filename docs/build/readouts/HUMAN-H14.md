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

<!-- agent-drafted:begin sha256=161c63ee03fd949606c303ad71798894b68871db3b5809a3a775bb5470f8e4b7 -->
What M4c.10d (Q-112, spec v1.11) asks the operator to read before any `terms publish` (HUMAN-H14's added item; D-M4c.10d-2). The texts approved on 2026-12-22 (terms f09908045d52, acceptable-use 5e6ff537cd72, privacy 586a3db450a5) are unchanged and stay on disk. New versions, named by the day they were written, hold the changes; the effective date is now given at publish and stored (`effective`), so no file is renamed.

The files as M4c.10d's branch holds them (sha256 prefixes): `legal/terms/2026-12-30.md` 874c30c33dc8, `legal/acceptable-use/2026-12-30.md` a856a5e656cf, `legal/privacy/2026-12-30.md` f6dad027d896, `legal/index.md` ed48bd32be45. The exact diffs follow.

`git diff --no-index legal/terms/2026-12-22.md legal/terms/2026-12-30.md`:

```diff
diff --git a/legal/terms/2026-12-22.md b/legal/terms/2026-12-30.md
index bd992c8..c928bf5 100644
--- a/legal/terms/2026-12-22.md
+++ b/legal/terms/2026-12-30.md
@@ -1,7 +1,7 @@
 # Terms of Service
 
 These terms govern your use of Episteme search: its API, its MCP server and its console.
-The service is operated by {{ENTITY_NAME}} ("we", "us"). By creating an account or using the service, you accept
+The service is operated by {{ENTITY_NAME}}, an individual ("we", "us"). By creating an account or using the service, you accept
 these terms. The [Acceptable Use Policy](/legal/acceptable-use) is part of these terms. The
 [Privacy Policy](/legal/privacy) says what we store and where text goes.
 
@@ -58,8 +58,8 @@ MCP tool results carry the same label. The [docs](/docs) describe the fields.
 
 ## Copyright and repeat infringers
 
-- We respond to notices under 17 U.S.C. §512. Our designated agent, and what a notice must contain, are on the
-  [legal page](/legal).
+- We act on copyright notices sent by email. No designated agent is registered with the US Copyright Office yet.
+  Send notices to {{LEGAL_EMAIL}}. What a notice must contain is on the [legal page](/legal).
 - We terminate the accounts of users who repeatedly infringe copyright.
 
 ## Suspension and termination
@@ -71,7 +71,7 @@ MCP tool results carry the same label. The [docs](/docs) describe the fields.
 
 ## Episteme accounts
 
-Accounts may move to Episteme's identity system, under the same legal entity. We will give notice before a move.
+Accounts may move to Episteme's identity system. We will give notice before a move.
 
 ## Disclaimers
 
@@ -95,7 +95,3 @@ amount you paid us for the service, if any.
 - API use is not blocked. Continued use of the service after the effective date is acceptance of the new version.
 - Editorial corrections that change no obligation are published without notice.
 - Every version stays available, with its effective date, from this page.
-
-## Governing law
-
-These terms are governed by {{GOVERNING_LAW}}.
```

`git diff --no-index legal/privacy/2026-12-22.md legal/privacy/2026-12-30.md`:

```diff
diff --git a/legal/privacy/2026-12-22.md b/legal/privacy/2026-12-30.md
index 672d740..d51d543 100644
--- a/legal/privacy/2026-12-22.md
+++ b/legal/privacy/2026-12-30.md
@@ -1,6 +1,6 @@
 # Privacy Policy
 
-{{ENTITY_NAME}} operates Episteme search. This policy says what we collect about users, why, where text goes, and how
+{{ENTITY_NAME}}, an individual, operates Episteme search. This policy says what we collect about users, why, where text goes, and how
 long we keep it. Everyone has the same rights under it, wherever they live. The service is not for anyone under 18.
 
 ## What we collect and why
@@ -39,7 +39,7 @@ in no usage, spend or audit record and no metric.
 | Voyage AI (MongoDB) | query text and document text, as above | we turn on Voyage's training opt-out before the first call, and no text is sent until it is on; content sent after the opt-out is deleted on receipt |
 | Anthropic | the Ask question and document text, as above | no training on API content; inputs and outputs deleted within 30 days, or up to 2 years if flagged for a usage-policy violation |
 | GitHub | the sign-in exchange | we keep no GitHub token; GitHub's own policy covers your GitHub account |
-| {{MAIL_PROVIDER}} | the mail sent to our legal, privacy and abuse addresses, and our replies | 3 years after the request closes |
+| {{MAIL_PROVIDER}} | the mail sent to our contact address, and our replies | 3 years after the request closes |
 | Let's Encrypt | the hostname only; the certificate is public | not applicable |
 
 No logging, tracing, analytics or error-reporting vendor is used. Common Crawl serves the corpus; it receives only
@@ -54,8 +54,10 @@ and Claude's outputs.
 | Evaluation vendor | Use | Its retention |
 |---|---|---|
 | OpenAI API | judging outputs, labels, relevance | no training unless opted in; abuse logs up to 30 days; we send `store: false` and delete batch files after download |
-| Anthropic, operator sessions with Claude Opus 5.5 | reference relevance labels | model-improvement setting off: no training, 30 days; transcripts deleted |
-| Anthropic API, separate evaluation key | the service's own Claude calls in evaluation runs | as in the processors table |
+| Anthropic, operator sessions with Claude Opus 5.5 | reference relevance labels; settling disagreements between the answer labelers, until we settle them ourselves | model-improvement setting off: no training, 30 days; transcripts deleted |
+| Anthropic API | the service's own Claude models, called in evaluation runs | as in the processors table |
+
+Evaluation calls the service's own Claude models with the same Anthropic API key as the service.
 
 Our own evaluation copies of article text are kept at most 97 days per copy and are never backed up.
 
@@ -94,7 +96,7 @@ service behaves the same whether or not your browser sends a Do Not Track signal
   days and backups for up to 14. A keyed hash of your GitHub id stays until 00:00 UTC, so quotas cannot be reset by
   deleting and re-creating an account.
 - Both are on your [account](/account) page.
-- **Contact.** Write to {{PRIVACY_EMAIL}}. A person named in an article can ask there too; see the
+- **Contact.** Write to {{LEGAL_EMAIL}}. A person named in an article can ask there too; see the
   [legal page](/legal).
 
 ## Changes to this policy
```

`git diff --no-index legal/acceptable-use/2026-12-22.md legal/acceptable-use/2026-12-30.md`:

```diff
diff --git a/legal/acceptable-use/2026-12-22.md b/legal/acceptable-use/2026-12-30.md
index bbe7ee9..34aa2df 100644
--- a/legal/acceptable-use/2026-12-22.md
+++ b/legal/acceptable-use/2026-12-30.md
@@ -20,7 +20,7 @@ policy. An account terminated for abuse cannot be opened again with the same Git
 
 ## Reporting abuse
 
-- Report abuse of the service to {{ABUSE_EMAIL}}.
+- Report abuse of the service to {{LEGAL_EMAIL}}.
 - Report a leaked API key at [/keys/report-leak](/keys/report-leak). Pasting a live key revokes it at once.
-- Copyright notices, publisher requests, privacy requests and reports about AI output go to the addresses on the
-  [legal page](/legal).
+- Copyright notices, publisher requests, privacy requests and reports about AI output go to the same address, as the
+  [legal page](/legal) says.
```

`git diff 10a2158 -- legal/index.md` (10a2158: the chain tip M4c.10d forked from):

```diff
diff --git a/legal/index.md b/legal/index.md
index 401e09d..7ee4e6d 100644
--- a/legal/index.md
+++ b/legal/index.md
@@ -1,6 +1,7 @@
 # Legal
 
-Episteme search is operated by {{ENTITY_NAME}}.
+Episteme search is operated by {{ENTITY_NAME}}, an individual. One address, {{LEGAL_EMAIL}}, takes every kind of
+request below.
 
 ## Documents
 
@@ -23,8 +24,7 @@ Each document shows its effective date and links to its earlier versions.
 
 ## Copyright notices (DMCA)
 
-Our designated agent under 17 U.S.C. §512(c)(2) is {{DMCA_AGENT}}, registered with the US Copyright Office on
-{{DMCA_REGISTRATION_DATE}}. Send notices to {{LEGAL_EMAIL}}.
+No designated agent is registered with the US Copyright Office yet. Send copyright notices to {{LEGAL_EMAIL}}.
 
 A notice must contain the six elements of 17 U.S.C. §512(c)(3)(A):
 
@@ -59,13 +59,13 @@ Anyone may report a summary or an Answer that is wrong or harmful. Send the repo
 
 ## Privacy requests
 
-- Users can export and delete their own data from the [account](/account) page. Questions go to {{PRIVACY_EMAIL}}.
-- A person named in an article, or their representative, may ask for removal at {{PRIVACY_EMAIL}}. Give the URLs and
+- Users can export and delete their own data from the [account](/account) page. Questions go to {{LEGAL_EMAIL}}.
+- A person named in an article, or their representative, may ask for removal at {{LEGAL_EMAIL}}. Give the URLs and
   the concern, for example personal contact data, a minor, or a sealed record. Each request is decided case by case.
 
 ## Abuse and leaked keys
 
-- Report abuse of the service to {{ABUSE_EMAIL}}.
+- Report abuse of the service to {{LEGAL_EMAIL}}.
 - Report a leaked API key at [/keys/report-leak](/keys/report-leak). A live key pasted there is revoked at once. The
   page answers the same way whatever you paste.
```

What each token renders (no value is written here; the values are `es-legal`'s, entered by the operator, D-M4c.10d-1):
- `{{ENTITY_NAME}}`: the operator's name (the operator is an individual until the entity exists).
- `{{LEGAL_EMAIL}}`: the one contact address; `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render the same address in any text that still uses them.
- `{{MAIL_PROVIDER}}`: the mail provider that carries that address.
- `{{DMCA_ELEMENTS}}`: the elements a copyright notice must contain (the list the one reply quotes, RB-12).
- `{{WINDOW_DAYS}}`: the search window in days; `{{STORE_TABLE}}` and `{{NEVER_STORED}}`: §8.11's table of what is kept and what is never stored.
- `{{DMCA_AGENT}}`, `{{DMCA_REGISTRATION_DATE}}`, `{{GOVERNING_LAW}}`: no new text uses them; they have no value until the entity exists, and a page that used one would fail the launch check.

The questions for the operator (this block proposes no answer and gives no view on the risk):
(1) Terms 2026-12-30: approved as written, or which changes you want?
(2) Privacy 2026-12-30: approved as written, or which changes you want?
(3) Acceptable Use 2026-12-30 (only its two address sentences change): approved as written, or which changes you want?
(4) `/legal` (`legal/index.md`) as written: approved, or which changes you want?
(5) The Terms say "we" ("operated by {{ENTITY_NAME}}, an individual ("we", "us")"). Keep "we", or write "I"?
(6) `/legal` is not versioned: the deploy of this merge (D-M4c.10d-3) publishes it as written. May `/legal` go live with that deploy before your approval of (4), or does the deploy wait for it?
The launch-day publish stays D-M4b.4-2: `es-admin terms publish terms 2026-12-30 --effective <launch day>`, then the same for `acceptable-use` and `privacy` (HP-14). Nothing in this block is ticked, signed or answered; the H14 marker's boxes are the operator's.
<!-- agent-drafted:end -->

## Signature: the changed texts (D-M4c.10d-2)
**Operator confirmation (verbatim, received 2026-12-30T11:51:11Z via chat, AskUserQuestion):** "Approve all four, keep "we" (Recommended)", answering whether to approve
the revised Terms, Privacy, Acceptable Use and `/legal` pages, approval block 161c63ee03fd. It approves the four files as written: terms 874c30c33dc8,
acceptable-use a856a5e656cf, privacy f6dad027d896, `legal/index.md` ed48bd32be45. "we" stays, and `/legal` goes live with the next deploy.
Owed still: the launch-day publish (D-M4b.4-2) and the boxes, which are the operator's to tick. `Status:` stays PENDING.
GATE DECISIONS row: 2026-12-30T11:51:11Z | HUMAN-H14
Recorded by claude-code/claude-opus-5-6/orchestrator, which does not sign.
