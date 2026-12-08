# HUMAN-H5 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Marker `docs/tickets/28_HUMAN-H5__opus-reference-labeling.md`, exit criterion: "All five items ticked and both values above filled by the operator. M1.9 is then re-run (pass 2, idempotent)."
- Before the first packet: the account's model-improvement setting is off (or the account is Team or Enterprise), with the date recorded below (REQ-F3-19).
- No Anthropic API key is in the environment of the sessions (REQ-F3-19; M1.9 checks it).
- The operator starts the labeling sessions with one loop command (Part 10 §10.8). About 10 min of attention and some hours unattended; $0 API (assumed, §11.8).
- The retest sitting, at least a day after the first (Part 10 §10.8).
- Session transcripts deleted (Part 02 §2.10).

Scheduled (marker): "trigger: M1.9 pass 1 (packets exported; M1.9 listed under RETURN PASS, §11.2 "Two passes"); the retest sitting at least a day after the first".

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger (M1.9 pass 1, packets exported) — chain: `nextTicket` HUMAN-H5, M1.9 not started (no M1.9 run ledger, branch or PR; open PRs: #26 only) — read 2026-12-08T08:26:30Z — layer: none (trigger not yet met)
- Item 1 (model-improvement setting and its date) — marker § "Recorded by the operator in this marker": both values still the unfilled placeholders; no operator record in GATE DECISIONS or chat; the account setting is not readable by this session — read 2026-12-08T08:26:03Z — layer: none (pending)
- Item 2 (no Anthropic key in the sessions' environment) — this headless build session only: no environment variable named like an Anthropic key (names read, no value); `~/.claude/settings.json` present, no `apiKeyHelper`, no `env` keys; `es_eval.reference.label` builds the sessions' environment (`session_environment`) and refuses a key by name or shape and a settings `apiKeyHelper` or `env` key (`check_environment`, `check_settings`) — read 2026-12-08T08:26:15Z — layer: none (evidence only; the operator confirms, and `es-eval label` checks at run time)
- Items 3–5 (the loop command, the retest a day later, transcripts deleted) — depend on M1.9 pass 1's packets — read 2026-12-08T08:26:30Z — layer: none (not yet due)
- CI at the chain tip — `ci-boundary.sh --ticket M1.8c --stack`: pass #26@8695eab (test 48018254510; images 48018254535; extraction-gate 48018254664) — read 2026-12-08T08:26:00Z — layer: live

<!-- agent-drafted:begin sha256=4e770023c4366446848645d43c74e0a015ea37372badf3bd8b3680de6cfabd3b -->
What the operator does to pass this row (marker HUMAN-H5; spec §11.8 H5, Part 10 §10.8, REQ-F3-19). The row has two halves, because its trigger is M1.9 pass 1 (the exported packets), which comes after this row in the chain:
Now, before any packet (items 1 and 2): (1) In the Claude account that the labeling sessions will use, open the privacy settings and check the setting that lets Anthropic use your chats to improve its models. Turn it off, or note that the account is Team or Enterprise. Then fill the two values in the marker, `docs/tickets/28_HUMAN-H5__opus-reference-labeling.md` § "Recorded by the operator in this marker": the setting (`off`, `Team` or `Enterprise`) and the date (`date -u +%F`). You can edit the marker yourself, or give the words in chat ("H5: model-improvement off, recorded <date>") and the recorder copies them there verbatim with a GATE DECISIONS row. `es-eval label` reads those two lines and refuses to start without them. (2) Keep any Anthropic API key out of the sessions. The labeling tool builds its own environment (home, user, locale and a PATH to `claude` and `node`), so nothing from your shell reaches the sessions. It still refuses if `~/.claude/settings.json` sets a key in `env` or names an `apiKeyHelper`. The sessions use the default Claude Code login under your home, not a `CLAUDE_CONFIG_DIR` profile, so that login must be the account from item 1. Confirm item 2 in chat.
Then give words for the chain to move on to M1.9 pass 1, H5's trigger, with items 3 to 5 kept under RETURN PASS. This follows the H3 pattern: the row is closed for its pre-packet half, and M1.9 records the rest. M1.9 pass 1 builds S1, judges the pools, exports the reference, GS-U and GS-T packets outside the repository, opens its kind-P deferral, and lists itself under RETURN PASS with the exact loop command.
After pass 1 (items 3 to 5): (3) Start the sessions with the one loop command that pass 1 prints (`es-eval label --packets <dir> --results <dir>`). It runs one fresh Opus 5.5 session per packet at effort xhigh and needs about 10 minutes of your attention and some hours unattended, at $0 API. It resumes after a stop and can be stopped at any packet boundary. (4) Hold the retest sitting at least a day after the first, on the retest packets; the import refuses a retest that comes earlier. (5) Confirm that the session transcripts are deleted. The tool runs with `--no-session-persistence`, so normally there is nothing to delete. Then re-run M1.9; its pass 2 is the same line, run idempotently.
Evidence this session read, without changing anything: this headless build session's environment has no variable named like an Anthropic key, and `~/.claude/settings.json` exists with no `apiKeyHelper` and no `env`. That covers only this session, so it does not tick item 2. The account setting is not readable from here. The marker's two values are still unfilled.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
Item 2 (verbatim, received 2026-12-08T08:33:04Z via chat): "Confirm, run M1.9 pass 1 (Recommended)" — the operator confirms no Anthropic API key reaches the default Claude Code login's sessions; the chain moves to M1.9 pass 1. Layer: human-completed (operator-reported).
Item 1: the operator answered "I'm not sure. who cares?" (2026-12-08T08:33:04Z); tentative, not a decision; open.
