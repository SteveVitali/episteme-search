<!-- GATE marker (BM-TICKET-05, BM-GATE-03), from build-memory templates/GATE.md. Not an implement-spec input: no run line. A decomposition never pre-answers it. -->
# GATE-G3 — Launch after M4c

- **Kind:** gate · **Phase:** M4c · **Sequence:** 75 of 86
- **Depends on:** M4c.7, M4c.10, HUMAN-H3, HUMAN-H13, HUMAN-H14, HUMAN-H15, HUMAN-H18, HUMAN-H19
- **Readout:** `docs/build/readouts/GATE-G3.md` (from `templates/READOUT.md`)
- **Source:** spec §11.9 (Part 11), quoted verbatim below; thresholds approved at ratification (Q-58, Q-94) and fixed before the gated work (REQ-E1-12)

> **Milestone gate — NOT an `implement-spec` input.** The chain STOPS here until the operator
> dispositions the readout. Never guessed past. An operator or authorized human record supplies
> the decision; an agent must not sign or assume silence is approval.

## Criterion (verbatim from the spec)
<!-- verbatim: spec §11.9, opening paragraph — begin -->
(E1 12.) Each gate is a marker file that stops the chain. It quotes its table below verbatim. The thresholds are
approved by the operator at ratification (Q-58, Q-94), as Q-80, Q-87 and Q-88 restate them, and are fixed before the gated
work. The readout, in `docs/build/readouts/`, gives each row's value and its source. Only the operator disposes of it,
in the operator's own words: passed, skipped by the operator, or not passable with what would pass it. If the last run
that the evaluation budget can pay for fails a row, the gate is not passed and the operator decides (Q-80). A gate does
not pass while an open deferral is scoped to its stages: M0 and M1 for GATE-G1, M2 and M3 for GATE-G2, M4a, M4b and
M4c for GATE-G3 (Q-98). The measurement methods are the cited sections'; label figures
are model-labelled, not human-validated.
<!-- verbatim: end -->

## Pre-registered thresholds
<!-- verbatim: spec §11.9, GATE-G3 — begin -->
**GATE-G3, after M4c**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | R6 on S1, every item, reserve included | GATE-G2 rows 1 to 7, by the same estimator (row 9 again at N = 120); if the last funded run fails one, the operator decides (Q-80) | Part 10 §10.9, §10.10 |
| 2 | VM p95, first pages, the two legs in parallel (Q-78) | `lexical` ≤ 450 ms; `hybrid` without rerank ≤ 0.8 s, with rerank ≤ 1.2 s (Q-50) | Part 10 §10.13; step sums in Part 05 §5.12.1 |
| 3 | VM p95, other reads | later pages ≤ 100 ms; similar ≤ 400 ms | Part 10 §10.13 |
| 4 | 30 deployed Asks, latency only | first served sentence p95 ≤ 10 s; turn p99 ≤ 80 s | Part 10 §10.13 |
| 5 | ρ on the production corpus | as GATE-G1 row 1 | Part 10 §10.9 |
| 6 | θ precision | ≥ 0.7, or θ is unset and `semantic` monitors stay refused (opening does not wait for it) | Part 07 §7.1 |
| 7 | Backfill | complete (REQ-C3-18) | Part 04 §4.14 |
| 8 | Restore drill | passed and timed (REQ-C1-18, -19) | Part 09 §9.10 |
| 9 | The operator's probe, capper tests with the live one | pass (REQ-D1-16, D1-03); probe check 9 answered 200 under `probe_api_key` | Part 09 §9.2, §9.9, §9.13 |
| 10 | Budgets equal `output.md` §9 | `llm_month` $20; `voyage_month` $11; `variable_month` $31; workspace limit $22; GCP budget $64, stop $76.80 | Part 10 §10.5 |
| 11 | HUMAN rows ticked | H3, H14, H15, H18, H19 ticked; H13 shown waived by the operator until the entity exists (Q-112), never done, with its remaining values in place (row 12) | §11.8 |
| 12 | Rendered pages | no `{{` left and no stand-in value (Q-112) | Part 08 §8.10 |
| 13 | Graduation triggers | the readout lists each one's current value (REQ-E1-14) | §11.11 |
| 14 | Canary suite at M4c exit, journald included | green, full coverage | §11.5 |
| 15 | Launch checklist | every blocking item done; HP-9 and the DMCA date shown waived by the operator until the entity exists (Q-112), never done | Part 09 §9.13 |

- A latency breach is the operator's to accept (Q-78 disclosed that the `lexical` row may be missed), or opens a ticket
  from §11.11.1. The VM is not resized to pass.
- The turn p99 from 30 Asks is their maximum; it is reported as such (O1).
- **Opening.** After GATE-G3 the operator sets `signup_open = true` (Part 08 §8.12) and posts a changelog entry. The
  30-day clock of §11.11.3 starts there.
<!-- verbatim: end -->

These thresholds are fixed. They are never moved to fit a result; a change is a spec amendment
with the operator's approval (decomposition prompt: "their thresholds were approved at ratification
(Q-94) and do not change during the build").

## Readout inputs (planning note, not a value)
The readout gives each row's value and its source (§11.9). Its inputs come from M4c.10, M4c.7, the HUMAN rows of row 11 (H3, H13, H14, H15, H18, H19), and the M4c exit report with its canary coverage, journald included.
No value is entered here.

## DEFERRALS rule
This gate does not pass while any `OPEN` row in `DEFERRALS.md` is scoped to its stages (M4a, M4b and M4c)
(DEFERRALS rule 4; §11.9: "A gate does not pass while an open deferral is scoped to its stages").

## Disposition
Recorded only from the operator's own words, never ticked or signed by an agent: the readout
(READOUT shape) appends a Signature block with the decision verbatim and flips its `Status:` line to
PASSED | SKIPPED-BY-OPERATOR | NOT-PASSABLE (+ what would pass it); the same words, verbatim, go in
`docs/build/LEDGER.md` GATE DECISIONS (`kind: decision`).

> Amended 2026-12-30: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-112 entry (spec v1.11). Rows 11,
> 12 and 15 of the verbatim block now read as §11.9 does: H13 is shown waived by the operator until Episteme's legal
> entity exists (GATE DECISIONS 2026-12-30T07:54:23Z, "let's launch before legal entity", and 2026-12-30T07:55:48Z),
> never as done; row 12 also refuses a stand-in value; row 15 shows HP-9 and the DMCA date waived. Row 10 is unchanged.
> The disposition of this gate stays the operator's; nothing here is ticked, signed or pre-answered. M4c.7, whose exit
> report feeds this readout, now depends on M4c.10d.

> Amended 2026-12-31: per `00_MANIFEST.md` § Plan extensions, the 2026-12-31 line. Three inserts run before this gate,
> on the operator's decision of GATE DECISIONS 2026-12-31T08:19:09Z:
> - M4c.7a: row 5, ρ on the production corpus;
> - M4c.7b: rows 2 and 3, the search speed; their re-measured values come from its gated live part, D-M4c.7b-1;
> - M4c.7c: row 1, R6.
>
> Each appends an addendum to `docs/build/readouts/M4c-EXIT.md`. The verbatim block and the thresholds are unchanged,
> and the disposition stays the operator's.
