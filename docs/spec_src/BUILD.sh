#!/usr/bin/env bash
# Assembles docs/episteme-search-spec.md from the parts beside this file.
#   BUILD.sh          regenerate Appendix A, assemble, check
#   BUILD.sh --check  assemble into a temporary file, compare it with the committed spec, check; writes nothing
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
out="$here/../episteme-search-spec.md"

assemble() {
  printf '%s\n\n' '<!-- Assembled by docs/spec_src/BUILD.sh. Edit the parts in docs/spec_src/, not this file. -->'
  local first=1 f
  for f in "$here"/00_*.md "$here"/0[1-9]_*.md "$here"/1[0-9]_*.md "$here"/90_*.md; do
    if [ "$first" = 1 ]; then first=0; else printf '\n---\n\n'; fi
    # $(…) drops trailing newlines, so every part ends in exactly one.
    printf '%s\n' "$(cat "$f")"
  done
}

case "${1:-}" in
  "")
    python3 "$here/check_spec.py" --write-index
    assemble > "$out"
    python3 "$here/check_spec.py"
    ;;
  --check)
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    assemble > "$tmp"
    if ! cmp -s "$tmp" "$out"; then
      echo "FAILED: docs/episteme-search-spec.md differs from its parts; run BUILD.sh" >&2
      exit 1
    fi
    python3 "$here/check_spec.py" "$out"
    ;;
  *)
    echo "usage: BUILD.sh [--check]" >&2
    exit 2
    ;;
esac
