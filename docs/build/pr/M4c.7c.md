# M4c.7c: R6 on every item with the reserve, rerank on: GATE-G2 rows 1 to 7 pass on the figures, and row 9 passes

Contract: `docs/tickets/74c_M4c.7c__r6-on-every-item-with-the-reserve.md` · run ledger: `docs/build/runs/M4c.7c.md`
(sessions 1 to 4) · ADR-094, ADR-097 · reports: `eval/reports/r6-2027-01-02.{json,md}`,
`eval/reports/r6-rerank-gate-2027-01-02.{json,md}`.

## What is here

- **R6's steps** in `es-eval answers`: `r6-estimate | r6-pin | r6-run [--ga-x] | r6-proxies | r6-judge | r6-flags
  --role | r6-report` (`eval/es_eval/rsix.py`). Only R6's item list admits the reserve; pass 1's and pass 2's still
  refuse it. R6 is held to a $6.00 go cap for the whole run (GATE DECISIONS 2027-01-01T23:28:17Z), and the $3.25
  reserve stays held.
- **A Batch from a lost session is collected, never sent again** (Claude, Terra, Sol and Astra).
- **Degraded-search guards:** the runners stop on a search not served in its mode, and the rerank gate's reader refuses
  run files without their counts. The Claude steps stop at the first `count_tokens` that refuses the key.
- **Rerank ships on** (`config/search.toml`, bd4648c; ADR-097). This follows the operator's rule: GATE DECISIONS
  2027-01-02T03:17:01Z "On if it's fast enough (Recommended)", timed at 1,127.3 ms against 1,200. The window (50) and
  the 1.0 s deadline are unchanged. The tests that held the shipped flag follow it.
- **R6's turns read Voyage back** (75f52ef). Voyage's rerank scores drift by about 0.0005 between calls, so a turn that
  replayed for its Batch reply built a different request. R6's turns now cache Voyage's answers in the run
  directory; the first call is the live one.

## Results (R6 on S1, pin bd4648c, rerank on; `eval/reports/r6-2027-01-02.md`)

- **Row 9, with the reserve (N 265, m 96):** passes on Opus's reading. Δ +0.0716, lower bound +0.0529, worst slice
  `deep-detail` −0.0195.
- **GATE-G2 rows 1 to 7:** every row passes on its figures, and no sentence is counted for the operator. 140 turns;
  checks 1, 2, 4 and 6 fail on none; every Ask reranked. Terra flagged 4 of 359 sentences; both labelers confirmed
  none of the 4 and disagreed on none. The narrow passes, with 95% Wilson intervals computed from the counts: verbatim
  drops 5 of 262 (0.019 against 0.02); false abstains 13 of 315 (0.041, 0.024 to 0.069, against 0.05); true abstains
  35 of 40 (0.875, 0.739 to 0.945, against 0.80).
- **Reported beside the figures (OPEN FINDINGS):** GA alone abstained on 13 of 50. In `ga-be90b84c0d` both labelers
  call a sentence the judge did not flag contradicted, naming a person. It is a judge miss, outside §10.10's counted
  set.
- **Spend:** R6's ledger rows $1.604432 of $6.00 (Claude $1.270758, Terra $0.163397, Sol and Astra $0.170277).
  `eval/ledger.jsonl` stands at $9.462809, with the $3.25 reserve held. Voyage outside Q-27 was cents.

## Requirements

None owned. This PR discharges REQ-D3-17 (M4c.7's) for M4c.7: D-M4c.7-1 is DONE, live-executed. Cited: REQ-D3-11,
REQ-F3-08, REQ-D3-13, REQ-F3-12 (row 9), REQ-C2-28 (the rerank default), REQ-D3-26.

## Deferrals

Closed: D-M4c.7-1, D-M3.9-5 (true abstains 0.875). Opened: D-M4c.7c-1, the bench with rerank on, at one user and at
four, before GATE-G3; `es-eval bench run` refuses a reranking deployment (ADR-081). D-M3.9-2 stays PARTIAL.

## The deploy (the operator's)

The product-side change is `config/search.toml` alone: no migration, no secret, no new vendor. `config/` is copied into
the image, so the deploy is an ordinary release of the merge, and the api loads the flag at start. D-M4c.7-4's
reranker limit (200,000 TPM, about 18 reranks a minute) was set when rerank shipped off (OPEN FINDINGS).

## Deviations

1,932 changed lines outside `docs/` and the reports, against the contract's 1,800. Sessions 3 and 4 fixed live
findings. Rerank's default changed in this ticket on the operator's words, where the contract had kept it out.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
