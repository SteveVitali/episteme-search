#!/usr/bin/env bash
# The headless agent command drive-build.sh runs for each unit (pass it with --agent-cmd).
# Operator ruling 2026-12-03 (docs/build/LEDGER.md GATE DECISIONS): every unit runs on Opus 5.5 with the
# 1M context window; the eight tickets below run at effort xhigh, every other unit at high.
# drive-build.sh runs this from the build worktree and appends the unit prompt as the last argument.
set -euo pipefail
ledger="docs/build/LEDGER.md"
next="$(sed -nE 's/^[[:space:]]*nextTicket:[[:space:]]*([^[:space:]#]+).*/\1/p' "$ledger" | head -1)"
case "$next" in
  M0.2|M1.6a|M1.7b|M3.3|M3.6|M4a.3|M4c.2|M4c.5b) effort=xhigh ;;
  *) effort=high ;;
esac
echo "headless-agent: unit=${next:-?} model=claude-opus-5-5[1m] effort=${effort}" >&2
exec claude -p --model 'claude-opus-5-5[1m]' --effort "$effort" --permission-mode bypassPermissions "$@"
