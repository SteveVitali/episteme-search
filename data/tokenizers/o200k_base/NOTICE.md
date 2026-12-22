# The `o200k_base` encoding (spec Part 07 §7.11, REQ-C5-26; ADR-066)

`o200k_base.tiktoken.gz` is the byte-pair encoding table that the footprint test counts MCP's `content` and
`tools/list` with: §7.11's "o200k proxy tokens", a stand-in for Claude's tokenizer, never Claude's own count. It is a
test artifact pinned by hash and loaded from disk: `tiktoken` would otherwise download it, which the test socket guard
refuses (§11.4.3, I-5).

| Item | Value |
|---|---|
| Source | the file `tiktoken==0.14.0` loads for `o200k_base` (`tiktoken_ext/openai_public.py`), published by the tiktoken project |
| File | `o200k_base.tiktoken`, unchanged, gzip-compressed here (`gzip -9 -n`) |
| `o200k_base.tiktoken` SHA-256 | `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d` (3,613,922 bytes), the `expected_hash` the locked `tiktoken` pins and checks on load |
| `o200k_base.tiktoken.gz` SHA-256 | `d6e1076513d1ebd773d00f4595efb2751aa27573d5e42adf4c9d7b603d2792db` |
| License | MIT, as the tiktoken project distributes it; the text is `LICENSE-MIT.txt` beside this file |
| Loaded by | `tests/support/footprint.py`, which checks both hashes and seeds tiktoken's cache from this file, through `tiktoken` (pinned in `pyproject.toml`, `dev` and `eval` extras) |

The file is a vocabulary and merge table, not article text (I-6 concerns third-party text). Only tests read it; no
image ships it.
