# AGENTS.md: episteme-search

This repository is in its **spec-synthesis phase** (agent-skills `synthesize-spec`,
https://github.com/SteveVitali/agent-skills). There is no source code yet.

## Orient

1. Read `docs/brief.md` and `docs/research-ledger.md` in full.
2. The ledger's `CURRENT STATE` block names the next unit. One ledger row per fresh context.
3. Stop at every gate (G0, G1, G2; ledger "Program shape") and at every `blocked-on-operator` row.

## Rules

- **One writer.** Only the coordinating session edits `CURRENT STATE`, row statuses, §Q and the change log. Row
  workers write only their own note (see `docs/research/_meta/briefs/_COMMON.md`).
- Notes follow `docs/research/CONVENTIONS.md`. **Nothing cited that was not read.**
- **Unlinked (brief K10).** Never name or link the prior exa-scale design spec or its repository in anything written
  here; restate what is needed.
- No personal data, local paths, secrets or API keys in the repository. Every timestamp is `date -u`.
- Freshness check before and after each wave:
  `bash <agent-skills>/skills/build-memory/scripts/check-build-memory.sh . --planning docs/research-ledger.md`
