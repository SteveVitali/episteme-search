<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. Run-time insert, manifest § Plan extensions (2026-12-07). -->
# HUMAN-H22 — Make the repository public

- **Kind:** human · **Phase:** M1 · **Sequence:** 26c of 86
- **Depends on:** OSS.1 (the cleaned tree, LICENSE and the public-safety lint) landed on `main` with the chain below it
- **Blocks:** none. Standing rule from OSS.1's landing (manifest § Operating rules, "Public safety"): every later ticket keeps `make lint`'s `public` rule green.
- **Owner:** the operator (GATE DECISIONS 2026-12-07T17:59:51Z: "the operator flips the repo public, HUMAN-H22")   **Scheduled:** trigger: after OSS.1's pull request is merged to `main`; placed after M1.11a by the operator's order of the inserts
- **Withheld until done:** any statement in the repository or a digest that the repository is public; public links or badges pointing at the repository
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H22.md` (from `templates/READOUT.md`)
- **Source:** the operator's decisions, ledger GATE DECISIONS 2026-12-07T17:59:51Z (ticket column "OSS": the operator flips visibility and enables secret scanning and push protection); the checklist's Dependabot alerts and optional item 3 come from the operator's insert brief of the same day (PHASE LOG `HUMAN-H22 inserted`); inserted at run time, manifest `## Plan extensions`

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-08 (readout HUMAN-H22 Signature; GATE DECISIONS 2026-12-08T07:37:50Z) The operator changes SteveVitali/episteme-search's visibility to public (GitHub repository settings, Danger Zone), with git history as it is: no rewrite, no force-push.
- [x] 2026-12-08 (readout HUMAN-H22 Signature; GATE DECISIONS 2026-12-08T07:37:50Z; enabled by the recorder on the operator's words) The operator enables, in the repository's security settings, secret scanning, push protection and Dependabot alerts.
- [ ] (optional) The operator sets the GitHub account's commit email to the noreply address and turns on "Block command line pushes that expose my email".

## Exit criterion
Items 1 and 2 ticked with `date -u +%F` and an evidence pointer (the operator's words in GATE DECISIONS and the readout). The orchestrator then reads back, read-only, the repository's visibility (`gh repo view --json visibility`) and runs the public-safety lint on a fresh clone of `main` (`python3 tests/lint/public.py`), recording both in the readout. Item 3 is optional and does not hold the exit.

## Shared decisions and their owners
- What is clean, and the lint that keeps it so, are OSS.1's (its ADR). This row only changes visibility and the scanning settings.
- An agent never changes visibility, repository settings or security settings, and never rewrites history or force-pushes (the operator's decision). A red lint on the fresh clone is reported to the operator; it does not undo the flip.
- Making the repository public exposes every branch, pull request and commit, not only `main`; the operator accepted that history and older branches keep pre-OSS.1 text.

## Notes
- OSS.1's `SECURITY.md` points reporters at GitHub's private vulnerability reporting, with a fallback (an issue asking for a private channel, without details) if it is off. Turning it on is the operator's choice and not part of this row's exit; the readout records whether it is on.
- At the pause, before the operator acts, the orchestrator's readout carries pre-flip evidence gathered read-only: the public-safety lint on the tip of `main`, and a scan of `git log -p --all` for secret shapes (the lint's patterns), each hit listed by commit and path (never its value) for the operator to judge. Evidence only, not an exit condition; nothing is rewritten on its account (the operator accepted the history).
- GitHub's secret scanning does not read `.gitleaks.toml`; its alerts on the known test fixtures (OSS.1 deliverable 5) are closed by the operator as false positives, never by an agent.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H22 pending · withholds: <claim>", unblocked by =
"H22 · owner: the operator · trigger: OSS.1 merged to main", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5). No ticket depends on this row at insertion; later tickets only keep the public lint green.
