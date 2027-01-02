# ADR-097: M4c.7c: rerank ships on, and R6 is pinned with it

- **Status:** Accepted
- **Date:** 2027-01-02
- **Ticket:** M4c.7c
- **Requirement ids:** REQ-C2-28 (the rerank default), REQ-D3-13 and REQ-F3-12 (the rerank gate), cited
- **Spec:** Part 05 §5.6.2, §5.6.3; Part 10 §10.7 (the reserve is read once), §10.9 (the rerank gate); Part 11 §11.9
  (GATE-G2 row 9, GATE-G3 row 1)

## Context

ADR-058 (item 1) shipped rerank off, because M3.9's rerank gate on GS-T's dev and test (212 queries) failed the
worst-slice rule (`deep-detail` −0.0398, n 25). M4c.7c read row 9 again with the reserve, at N 265 and M3.9's m 96,
before R6's answers ran. It passes on the deciding (Opus) reading: Δ +0.0716, lower bound +0.0529, worst slice
`deep-detail` −0.0195 (n 31), inside −0.03 (`eval/reports/r6-rerank-gate-2027-01-02.md`). Luna's corrected reading
fails its slice rule, and Luna's calibration is `fail`, so it does not decide (§10.8).

The contract kept rerank's default out of this ticket ("turning it on is a configuration change for the operator at
GATE-G3"). The reserve is read once, so R6's answers must run on the configuration that ships. The worker stopped and
asked before any answer ran. The operator chose "On if it's fast enough (Recommended)" (GATE DECISIONS
2027-01-02T03:17:01Z, kind pre-authorization). The rule was fixed before the timing: the p95 of `hybrid` with rerank
at one user, plus any gap to the 794 ms of `bench-2027-01-01.json`, at most 1,200 ms. It read 1,127.3 ms (p95 1,025.8
ms, 100 of 100 reranked; `docs/build/reports/live/M4c.7c/rerank-timing-2027-01-02.json`).

## Decision

1. **`config/search.toml`: `rerank_enabled = true`.** The window stays 50. The 256-token cut and the 1.0 s deadline
   stay code constants. Nothing else changes: no floor, prompt, k, pack budget or recency value.
2. **R6's unused pin is superseded, not edited.** `run.json` is write-once. The pin of 2027-01-02T01:02:34Z
   (`rerank_enabled` false, commit cd92b18) served no turn. It is kept in the run's directory under a name that says it
   was superseded, and `r6-pin` writes a new one at the commit that carries this change, before any answer runs.
3. **GS-T's retrieval proxies are reused.** `r6-proxies` fills them through `floors._retrieve_all`, which runs rerank
   on whatever the shipped default is. So the members' order and rerank scores are the reranked path's. The report
   reads §6.3's test with `reranked` equal to the shipped flag, which is now true. This is the path that ships, read
   exactly, where the rerank-off reading had been the approximation.
4. **Tests that held the shipped flag** follow it: `test_lexical_parse.py` and `test_search_ranking.py` (the shipped
   values), `test_eval_rerankgate.py` (the default is the last gate's outcome, R6's, with M3.9's kept as it was read),
   and `test_vmbench_stack.py`, which now gives the bench job a deployment with rerank off explicitly. The job still
   refuses a reranking deployment (ADR-081).

ADR-058 is left as written. Its item 1 is superseded by this ADR; its items 2 to 5 stand.

## Consequences

- Search serves the reranked path by default: a Voyage rerank call on every `hybrid` and `semantic` page that reaches
  it, metered by the product's ledger. The operator's estimate was up to about $7.50 a month.
- R6's Ask turns rerank too (Voyage on the evaluation key, outside Q-27).
- The deploy is a configuration change in the release that carries this commit. The deploy is the operator's. It is
  not part of this ticket (`Production mutations: none`).
- `es-eval bench run` refuses a deployment that reranks (ADR-081; `RERANK_ON`). §10.13's benchmark cannot run against
  the new default until its plan for a reranking deployment is settled. This is recorded as an open finding.
- Four users at once were not timed with rerank.

## Alternatives considered

- **Run R6 as pinned, with rerank off.** The operator's option (a). The reserve would then have judged a
  configuration that does not ship if rerank were turned on later, with no reserve left to judge it again.
- **Edit the old pin in place.** `run.json` is write-once by design (ADR-094, item 2). A new pin with the old one kept
  leaves the record readable.

## Revisit trigger

A rerank failure or deadline rate in production or in R6's turns that leaves searches unreranked; a p95 past the
1,200 ms rule at one user or a breach under load; a row 9 reading on a new reserve that fails; or a change of the
rerank model or window.

> Amended 2027-01-02 (session 4, after R6's first chunk): **R6's turns read Voyage back.** With rerank on, Voyage's
> score for the same pair moves by about 0.0005 from one call to the next (three calls for `ga-cd55d71036`, read
> live), which reorders near ties. A turn that ran again to read its Batch reply then built another request: 4 of the
> first 49 Asks paid a second call, and `ga-cd55d71036` a third, after which it was left `held_for_batch`. R6's `Work`
> now names `voyage-cache.jsonl` in `--work`, and `passone.voyage_client` wraps the evaluation client in
> `variants.CachingVoyage` (as the floors and the variants already do), so each score is asked once and read back.
> The first call is the live one, so no turn is served differently. Pass 1's and pass 2's searches are unchanged.
> `CachingVoyage` calls rerank with no deadline, as the rerank gate's runs did, so an R6 turn is never unreranked by a
> slow call. The pin (bd4648c) is kept: this changes only how a replay reads Voyage, as 9ec1e25 changed only a stop.

> Corrected 2027-01-02 (session 4, before the closeout): the note above says "`CachingVoyage` calls rerank with no
> deadline … so an R6 turn is never unreranked by a slow call" (75f52ef). That is wrong. `CachingVoyage` passes no
> timeout to the vendor's client, but the product's `Reranker.call` wraps the call in `asyncio.timeout(DEADLINE_S)`
> (`es/search/rerank.py`), so a first call keeps the 1.0 s deadline, as in production. R6's turns recorded every Ask
> reranked (100 of 100, GA-X's included).
