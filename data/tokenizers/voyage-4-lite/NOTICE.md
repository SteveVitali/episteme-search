# The `voyage-4-lite` tokenizer (spec Part 05 §5.3.2; open item 4; ADR-009)

`tokenizer.json.gz` is the model tokenizer that cuts the embedding input at 512 tokens and the rerank text at 256
(Part 05 §5.3.2, §5.6.3). It is an image artifact pinned by hash and loaded from disk: no process downloads it.

| Item | Value |
|---|---|
| Source | the Hugging Face repository `voyageai/voyage-4-lite` (served as `MongoDB/voyage-4-lite`), the repository the locked `voyageai==0.6.0` client loads its tokenizer from |
| Revision | `0335ddf7698395712e3220733b4079006951cfef` |
| File | `tokenizer.json`, unchanged, gzip-compressed here (`gzip -9 -n`) |
| `tokenizer.json` SHA-256 | `c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539` (7,031,645 bytes) |
| `tokenizer.json.gz` SHA-256 | `89ecb65287a14b57d7550a86939a4996abbfb2be6298dc1b9e92b77b62a2a588` |
| License | Apache License 2.0 (the repository's model card); the text is `LICENSE-2.0.txt` beside this file |
| Loaded by | `es.ingest.tokenizer`, through `tokenizers` (already in `uv.lock` as `voyageai`'s dependency); both hashes are checked on load and by `tests/unit/test_tokenizer.py` |

The file is a vocabulary and merge table, not article text (I-6 concerns third-party text). Replacing it is a new
embedding space (§5.3.1: a change of template or cap is a new space), never an edit in place.
