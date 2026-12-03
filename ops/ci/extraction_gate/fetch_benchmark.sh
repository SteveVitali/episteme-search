#!/usr/bin/env bash
# fetch_benchmark.sh DEST — the pinned Zyte article-extraction benchmark (RS3.11; ADR-0523 d3, ADR-0593; F13-FU1 F1),
# fetched by hash at build/CI-setup time, never at test time: one shallow fetch of gate.json's commit (git checks
# every object against it), then the SHA-256 of the files the gate reads (LICENSE, evaluate.py, ground-truth.json,
# html/*.html.gz) against gate.json's files_sha256. Exit 0 only when both match; an existing DEST that matches is kept.
set -euo pipefail
dest=$1 gate="$(dirname "$0")/gate.json"
field() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["benchmark"][sys.argv[2]])' "$gate" "$1"; }
repo=$(field repo) commit=$(field commit) want=$(field files_sha256)
sha() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
digest() { (cd "$dest" && find LICENSE evaluate.py ground-truth.json html -type f | LC_ALL=C sort | while read -r f; do sha "$f"; done |
  sha | cut -d' ' -f1); }
if [ ! -d "$dest/.git" ] || [ "$(git -C "$dest" rev-parse HEAD 2>/dev/null)" != "$commit" ]; then
  [ ! -e "$dest" ] || [ -z "$(ls -A "$dest")" ] || { echo "fetch_benchmark: $dest exists and is not the pinned clone" >&2; exit 1; }
  git init -q "$dest"
  git -C "$dest" -c http.userAgent=episteme-extraction-gate fetch -q --depth 1 "$repo" "$commit"
  git -C "$dest" checkout -q --detach FETCH_HEAD
fi
[ "$(git -C "$dest" rev-parse HEAD)" = "$commit" ] || { echo "fetch_benchmark: HEAD is not $commit" >&2; exit 1; }
got=$(digest)
[ "$got" = "$want" ] || { echo "fetch_benchmark: files sha256 $got, want $want" >&2; exit 1; }
echo "fetch_benchmark: $repo@$commit, $(find "$dest/html" -name '*.html.gz' | wc -l | tr -d ' ') pages, files sha256 $got"
