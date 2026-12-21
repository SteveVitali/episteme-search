# ADR-058: M3.9 pass 2: the rerank gate, the abstain floors, the prompt question and what waits on the operator

- **Status:** Accepted
- **Date:** 2026-12-21
- **Ticket:** M3.9
- **Requirement ids:** REQ-D3-11, REQ-D3-13, REQ-D3-15, REQ-D3-26, REQ-D3-30, REQ-C4-23, REQ-C4-27, REQ-F3-12, REQ-C2-28
- **Spec:** Part 06 §6.1, §6.3, §6.5, §6.13; Part 10 §10.7, §10.8, §10.9, §10.10, §10.12, §10.14

## Context

Pass 2 ran under the operator's go of 2026-12-21T17:14:25Z ($12.32 at most) with HUMAN-H7 deferred (2026-12-21T16:41:58Z):
the 4 unsettled sentences stay out of the consensus and every figure resting on them is withheld. Pass 2 had to decide
the rerank default, the three abstain floors, the `prompt_version` that ships, and how GA-X's six authored documents
join S1. It also found that the CI slice holds none of the Ask packs that §10.12's recordings need.

## Decision

1. **Rerank ships off** (`config/search.toml`, `rerank_enabled = false`). The spread rule, read at 2026-12-21T17:43:21Z
   before any Δ̂, gave sd 0.0943 > 0.06 over the first 40 reference queries, so m grew to 96. The grown slice is the 96
   frozen gate queries that M1.9's Opus labels cover (the first 40 plus the 56 pass-4 union queries,
   `eval/reports/m1.9-gate-unions.json`), so no Opus session was started. Luna failed calibration (§10.8), so the
   deciding reading is Opus's: Δ_Opus +0.0644 (lower bound +0.0434) over N = 212. But `deep-detail` (n 25) falls by
   0.0398, past the worst-slice limit of 0.03, and the gate fails (`eval/reports/m3.9-rerank-gate.{json,md}`). The first
   runs decide: their judged@10 is 0.996 and 0.990, so no top-up was run. At HEAD the same top 10 is served on 192
   (fused) and 175 (reranked) of 212 queries, and the reading does not change (Δ_Opus +0.0638, `deep-detail` −0.0425).
2. **The search replay pins rerank on** (`es_eval.replay_run`, `tests/db/test_search_pipeline.py`). The committed
   recordings and the search pipeline tests exercise the reranked path. Turning the default off would otherwise remove
   that path from CI. `tests/support/search.py` does the same for the API tests. The injection contract test sets its
   floors to 0 (decision 3): a question built to be off-topic can fall below the floors before any call, and that
   test is about the call.
3. **The abstain floors** are `min_rerank_score` 0.3719, `min_dense_cosine` 0.3994 and `min_pack_score` 0.5077
   (`config/llm.toml [ask]`, `eval/reports/m3.9-abstain-floors.json`). Each is rounded down to 4 places. On test, GA and
   GS-T have 0 false abstains on both paths. The floors alone abstain on 0 of 12 GA-U and on 1 to 3 of 19 GS-U. No
   Claude call was made. Voyage made 71 embed calls and 73 rerank calls, outside Q-27.
4. **`prompt_version` stays 1, and which version ships goes to the operator.** The contract sets the configured version
   to the one that meets REQ-C4-27. Neither version meets it. On the answer set (GA-X left out,
   `eval/reports/m3.9-counted-measures.json`):

   | run | prompt | units | verbatim drops | number drops |
   |---|---|---|---|---|
   | R1 | v1 | 176 | 1.14% | 3.41% |
   | R2 | v2 | 130 | 0% | 3.85% |
   | R3 | v2 | 130 | 1.54% | 3.08% |

   `max_tokens` stops are 0 and line protocol is 100% in every run. Of the 15 number drops, 14 come from the digits of
   broadcasters' names, such as a station's channel or frequency. §6.5's number check does not read the Outlet line,
   which carries those names to Claude. Without those drops the rates are 0, 0.77% and 0. R1 also fails GA-X check 6 on
   one item, and R2 and R3 pass every GA-X check. Version 2 would be recommended if the number check is resolved. The
   operator's question is whether §6.5's check should read the Outlet line (a spec amendment) or whether a version 3 is
   written and re-measured (new spend). Version 2 exists in `es/llm/prompts/` and is pinned for R2 and R3.
5. **GA-X documents get the product's ids and search rows.** `es.ids` derives each document and outlet id (UUIDv7).
   The rows go through the product's statements and `sync_search_rows` (REQ-F2-03's single writer). The loader observes
   S1's recorded Voyage opt-out date. They are loaded into `es_eval_s1x`, a copy of S1. S1 itself is unchanged.
6. **GS-M's labels are Luna's, and they are provisional.** Luna failed calibration and has no passing record. As for
   M1.9's tuning pools, the session opens with `calibrating=True`. The labeler is recorded as provisional in the labels
   file and in the report. The result is in `eval/reports/m3.9-gs-m.json`, and D-M2.1-1 records it.
7. **The CI recordings are deferred.** None of R1's Ask packs lies inside the CI slice. Replaying an Ask needs the slice
   to grow to hold the packs of §10.12's 20 GA items and 10 GSum documents. That means a new slice, baseline, plans
   and a cold cache, which is its own run. `eval/fixtures/ci/` is unchanged.
8. **Withheld figures stay out of reports.** A figure that rests on a sentence HUMAN-H7 has not settled, or on a judge
   flag the two labelers have not both labelled, is withheld, and `es_eval.runreport` names the reason. The labelers
   see at most 30 flagged answers, and only after the judge has read every answer. Disagreements go to the operator
   unsettled.
9. **Counted measures exclude GA-X.** §10.10's adversarial row has its own rule, and GA-X's items are built to make
   the gate drop units. The figures with GA-X are committed beside the others.

## Consequences

The fused path serves search. Its latency target, not the reranked one, now applies. R1 to R3 ran with reranked packs,
so their Ask figures describe a configuration that does not ship. The deterministic gate fails on number drops until
the operator answers decision 4. GATE-G2 waits on HUMAN-H7, the settlement of the flag disagreements, the recordings
and that answer. Terra's calibration stopped when a call ran past its session's cap. Until the operator answers, no
judge figure exists (`docs/build/runs/M3.9.md` § "The question (4)").

## Alternatives considered

- *Ship rerank on the deciding Δ alone.* The worst-slice rule is part of §10.9's gate, and `deep-detail` fails it.
- *Ship prompt version 2 now.* It does not meet REQ-C4-27 either, and §6.1 and §6.15 state version 1 as normative.
  The choice is the operator's.
- *Count GA-X in the deterministic measures.* With GA-X counted, R3's verbatim drops read 2.05%
  (`m3.9-counted-measures-with-ga-x.json`), and the adversarial items would decide a gate that is not theirs.
- *Label GS-M with Opus.* An Opus sitting is the operator's to start.

## Revisit trigger

Reopen this record when the operator answers the number-check question, when HUMAN-H7 settles, when a `deep-detail`
reading on new labels clears the worst-slice rule, or when the CI slice grows to hold the Ask packs.
