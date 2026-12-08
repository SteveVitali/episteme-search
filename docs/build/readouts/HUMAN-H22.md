# HUMAN-H22 readout
Status: SIGNED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Marker `docs/tickets/26c_HUMAN-H22__make-repository-public.md`, exit criterion: "Items 1 and 2 ticked with `date -u +%F` and an evidence pointer (the operator's words in GATE DECISIONS and the readout). The orchestrator then reads back, read-only, the repository's visibility (`gh repo view --json visibility`) and runs the public-safety lint on a fresh clone of `main` (`python3 tests/lint/public.py`), recording both in the readout. Item 3 is optional and does not hold the exit."
- The operator changes SteveVitali/episteme-search's visibility to public (GitHub repository settings, Danger Zone), with git history as it is: no rewrite, no force-push.
- The operator enables, in the repository's security settings, secret scanning, push protection and Dependabot alerts.
- (optional) The operator sets the GitHub account's commit email to the noreply address and turns on "Block command line pushes that expose my email".

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger (OSS.1 merged to `main`) — `gh pr list`: PR #24 MERGED 2026-12-07T20:26:18Z; `origin/main` = 8169e5b — read 2026-12-08T01:47:05Z — layer: live
- Item 1 (visibility public) — `gh repo view --json visibility`: PRIVATE; no operator record in GATE DECISIONS or chat — read 2026-12-08T01:47:05Z — layer: none (pending)
- Item 2 (secret scanning, push protection, Dependabot alerts) — `gh api repos/SteveVitali/episteme-search`: `security_and_analysis` null (a private repository on this plan); no operator record — read 2026-12-08T01:48:15Z — layer: none (pending)
- Item 3 (optional: noreply commit email and its push block) — no operator record; account settings are not readable by this session — read 2026-12-08T01:47:05Z — layer: none (optional)
- Private vulnerability reporting (notes; not an exit item) — `gh api …/private-vulnerability-reporting`: 404 Not Found (off or unavailable while private) — read 2026-12-08T01:48:15Z — layer: live
- Pre-flip: public-safety lint on a fresh clone of `main` @ 8169e5bae15d — `python3 tests/lint/public.py`: "public: clean", exit 0 — read 2026-12-08T01:47:23Z — layer: live (evidence only; the exit's post-flip run is still owed)
- Pre-flip: `gitleaks dir --redact -c .gitleaks.toml .` on the same fresh clone — "no leaks found" — read 2026-12-08T01:48Z — layer: live
- Pre-flip: secret-shape scan of `git log -p --all` (157 commits, every local and fetched branch) with the lint's `SECRET` patterns, added lines only; hits by commit and path, never the value — read 2026-12-08T01:47:33Z — layer: live
  - 7e30c79e599e `tests/db/test_eval_tools.py` (2 lines, `sk-ant-` shape): dummy fixtures the reference labeler must refuse; allowlisted in `.gitleaks.toml`
  - f270721054ec `tests/unit/test_cloud_credentials_lint.py` (1 line, private-key header shape): a planted line with no key material; allowlisted in `.gitleaks.toml`
- Pre-flip: `gitleaks git --redact --log-opts=--all -c .gitleaks.toml` (gitleaks 8.30.1) — 3 findings, rule `generic-api-key`, by commit and path — read 2026-12-08T01:47:43Z — layer: live
  - ff04fc2a75d3 `es/ingest/tokenizer.py` lines 33–34: the pinned SHA-256 digests of the committed tokenizer; allowlisted in `.gitleaks.toml` for `gitleaks dir`
  - 632539035891 `docs/design/04_B1_api-contract.md` line 852: an example `Idempotency-Key` header; allowlisted in `.gitleaks.toml` for `gitleaks dir`
- CI at the chain tip — `ci-boundary.sh --ticket M1.11a --stack`: pass #25@4b3e1a2 (test 47964086954; images 47964087324) — read 2026-12-08T01:48:15Z — layer: live

<!-- agent-drafted:begin sha256=f69cfdb72d87ea9ebfdd10cc1e803fe83bba00f18e8ad3cff2b905f260955ac7 -->
What the operator does to pass this row (marker HUMAN-H22; GATE DECISIONS 2026-12-07T17:59:51Z, "OSS"): (1) on GitHub, open SteveVitali/episteme-search, Settings, General, Danger Zone, "Change repository visibility", and make it public. Leave the history as it is: no rewrite and no force-push. Every branch, pull request and commit becomes public, not only `main`. Older branches and history still carry text from before OSS.1, and the operator has accepted that. (2) In Settings, "Code security" (it becomes available once the repository is public), turn on secret scanning, push protection and Dependabot alerts. (3) Optional, and it does not hold the exit: set the account's commit email to the GitHub noreply address and turn on "Block command line pushes that expose my email". Also optional and outside the exit: turn on private vulnerability reporting, the channel OSS.1's `SECURITY.md` points reporters to first. If it is off, `SECURITY.md` falls back to an issue that asks for a private channel without giving details.
Evidence this session read before the flip, without changing anything: the repository is private, and the fresh clone of `main` at 8169e5b (PR #24 merged) passes the public-safety lint and `gitleaks dir`. A scan of all 157 commits on every branch for the lint's secret shapes finds 2 hits. `gitleaks git` on the same history, with the repository's config, finds 3 more. All 5 are the known harmless lines that `.gitleaks.toml` names one by one: fake key-shaped test fixtures, planted credential lines, the tokenizer's SHA-256 digests and an example Idempotency-Key. The history hits do not match `.gitleaks.toml` because its line patterns are anchored to whole lines, and lines in a git diff carry a leading `+`. The file says it serves `gitleaks dir .`, so this is expected and needs no change. Once the repository is public, GitHub's own secret scanning, which does not read `.gitleaks.toml`, may raise alerts on those fixtures. The operator closes them as false positives; an agent never does.
After items 1 and 2: tell this build in chat (for example "H22 done: public, secret scanning, push protection and Dependabot on"). The words are recorded verbatim in GATE DECISIONS. The orchestrator then reads back, read-only, the visibility (`gh repo view --json visibility`) and the security settings, runs `python3 tests/lint/public.py` on a fresh clone of `main`, appends both results here, and ticks items 1 and 2 with those pointers. This session changed no visibility or setting, and nothing in this repository or in a digest says the repository is public until that read-back. The row blocks no ticket. Under the standing "Public safety" rule, every later ticket keeps the lint green.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
Item 1 (verbatim, received via chat before 2026-12-08T07:21:25Z): "continue as you are, but you should update the github repo description to be a bit more inspired. the repo is now public". Operator-performed; read back 2026-12-08T07:21:25Z: visibility PUBLIC. Layer: human-completed.
Item 2 (verbatim, received 2026-12-08T07:22Z via chat): "Yes, all four (Recommended)" — the recorder enabled secret scanning, push protection, Dependabot alerts and private vulnerability reporting with `gh` on these words; read back 2026-12-08T07:22:22Z: all enabled. Layer: human-completed (on the operator's words).
Post-flip check: fresh clone of public `main` 848cc79 — public-safety lint clean (exit 0), `gitleaks dir` no leaks.
Item 3 (optional): left to the operator.
Items 1–2 signed by: the operator, in the words above. Recorded 2026-12-08T07:37:50Z by claude-code/claude-opus-5-5/headless, which does not sign.
