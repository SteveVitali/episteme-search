# HUMAN-H2 readout
Status: SIGNED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
All three items ticked with `date -u +%F` and an evidence pointer in the readout. M0 may then start (§11.1).
- The repository `episteme-search` exists, private (K9), under the operator's own account, which alone may write to it (§11.8 H2; Part 09 §9.9).
- Branch protection on `main` requires the `test` check (§11.6).
- No GitHub Actions spending increase is set (Q-59).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Item 1: GitHub API `repos/<owner>/episteme-search` gives private true and visibility private; the collaborators list holds only the owner. Read 2026-12-03T04:48:11Z. Layer: live.
- Item 2: GitHub API `branches/main/protection` gives required_status_checks.contexts ["test"], strict false, allow_force_pushes false, allow_deletions false, enforce_admins false. Set and read 2026-12-03T04:48:11Z. Layer: live. GitHub accepts a required check by name before that check has first run (Q-98).
- Item 3: not read; the billing endpoint needs the `user` token scope. Layer: not reached.

<!-- agent-drafted:begin sha256=38dff9cc0f9db4d05582935e7d93fbda1683ec361561d01f005c63d11b46ba85 -->
The operator asked on 2026-12-03 for the repository and branch protection to be set up. The repository already existed, private, under the operator's account. Branch protection was added to `main` through the GitHub API: the `test` status check is required, force pushes and deletion are refused, and administrators are not enforced, so the operator's own direct pushes of documentation still land. Item 3, no GitHub Actions spending increase, could not be read: the CLI token lacks the `user` scope that the billing endpoint needs. The operator checks it under Settings, Billing.
<!-- agent-drafted:end -->

## Signature
Item 3 evidence: operator-reported, received 2026-12-03T06:24:43Z via chat. Layer: human-completed.
Operator confirmation (verbatim, received 2026-12-03T06:24:43Z via chat), answering whether there is no increase to the GitHub Actions spending limit on the account: "Confirmed: no increase"
Items 1 and 2 stand on the live reads above (2026-12-03T04:48:11Z), re-read at SETUP.
Signed by: the operator. Recorded by Claude Opus 5.5, which does not sign.
