# ADR-029: M1.9: REQ-D3-01's determinism on one query vector, S1's manifest in parts, and S1 below its derived size

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-01, REQ-D3-02
- **Spec:** Part 10 §10.6, §10.12 ("Search": two passes, identical ranked ids), §10.17 (REQ-D3-01, REQ-D3-02)

## Context
ADR-028 decision 10 ran REQ-D3-01's "two runs give identical ranked ids" as two pipelines that each embed the query,
and required `lexical` and `hybrid` to be identical. On S1 (2026-12-09) `lexical` gave 100 of 100 identical and
`hybrid` 88 of 100, then 83 of 100 on a rerun. In the diagnostics (run ledger, Progress), the lexical leg was
identical in every differing query and only the dense leg differed. The dense SQL run three times on one fixed vector
returned the same 200 ids each time. Voyage's `voyage-4-lite` query vectors for the same normalized text are mostly
bit-identical call to call, but some differ by up to about 8e-4 per dimension (cosine 0.99997), which is enough to
reorder near-ties in the dense leg. Two runs that each embed therefore measure the vendor, not S1 or the pipeline.
§10.12 makes CI's two passes identical by replaying recorded vectors and rerank scores.

S1's manifest is 178,856 rows and 106 MB, over the host's limit of 100 MB a file. The text scan of `eval/`
(REQ-D3-02, M0.9's) refuses compressed files, because it can only clear what it reads.

S1 holds 186,078 documents (178,856 listable), below §10.6's derived size (about 0.24 M, 0.20 to 0.35 M). That is
ADR-028's revisit trigger.

## Decision
1. **REQ-D3-01's runs.** The determinism check makes four runs over the same seeded S1 headlines. Two are
   REQ-D3-01's and must be identical: `lexical`, and `hybrid` with both runs on one query vector, shared through the
   product's own `QueryEmbeddingCache` (the first run embeds, and the second run reads the same float16 vector).
   Two are reported as measured variance: `hybrid` with an embed in each run, and `hybrid` with rerank on the shared
   vector (rerank scores come from Voyage at call time). The report marks each run `required` or not.
2. **The manifest is written in parts.** A manifest of more than 60,000 rows is written as `eval/manifests/s1.jsonl`
   holding the header alone, which names its parts (`s1.part-NNN.jsonl`, plain JSONL, in `url_key` order) with each
   part's row count and sha256. `read_manifest` checks each part and the total against `documents`. A manifest
   that fits stays one file. The manifest digest that golden files pin (the header file's sha256) covers the parts
   through their sha256.
3. **S1's size is reported, not corrected.** The rule of §10.6 is met: 21 consecutive UTC days, and everything the
   product pipeline admits, teaser-only and denied documents included. The derived size was an estimate. S1 stays
   as built. The S1 report states the shortfall, and the operator is asked in the PR.

## Consequences
- REQ-D3-01 tests what it names: the snapshot at its watermark and the pipeline at its pins. Live evaluation runs
  carry Voyage's variance: about 1 in 6 `hybrid` queries reorder somewhere in their 100 results between two live
  runs, and two thirds with rerank. Metrics from one live run are therefore one draw. The recordings for M1.10
  (item 11) are what make CI exact.
- The manifest stays plain text that the scan reads, and stays under the host's limit. Three files replace one.
- With about 22% fewer documents than derived, pools and dense-leg figures differ from the worksheet's assumptions.
  ρ and the other §10.9 checks are measured on S1 as built.

## Alternatives considered
- **Keep two embeds and call `hybrid` failed:** this reports a vendor property as a defect of S1. The figure is kept
  as a reported run instead.
- **Record each query vector to a file and replay it:** equivalent to the shared cache, with more code. The cache is
  the product's own path.
- **Gzip the manifest:** 26.5 MB, but the scan of `eval/` cannot read it. Changing M0.9's lint to decompress is a
  wider change than this ticket's tools.
- **Widen S1 past 21 days to reach the derived size:** §10.6 fixes 21 days, so this would be a spec amendment.

## Revisit trigger
Voyage documents bit-reproducible embeddings (then two embeds become a stronger check), or the operator rules that
REQ-D3-01 means live runs; or the scan of `eval/` learns to read compressed files; or the operator asks for S1 to
be rebuilt to the derived size.

Superseded in part by ADR-031 (2026-12-09): decision 3.
