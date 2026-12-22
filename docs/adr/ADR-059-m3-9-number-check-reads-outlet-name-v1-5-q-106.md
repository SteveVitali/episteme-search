# ADR-059: M3.9: the number check reads a cited document's outlet name (spec v1.5, Q-106), and prompt version 2 ships

- **Status:** Accepted
- **Date:** 2026-12-21
- **Ticket:** M3.9
- **Requirement ids:** REQ-C4-08, REQ-C4-27, REQ-D3-18
- **Spec:** Part 06 §6.2, §6.5 ("Number check", "Versioning"), §6.13 ("Launch thresholds"), §6.15; Part 10 §10.10 (check 2),
  §10.12 ("Ask replay"); Appendix B (Q-106)

## Context

ADR-058 decision 4 left `prompt_version` at 1 because neither prompt version met REQ-C4-27's number drops ≤ 1% (version 1
3.41%; version 2 3.85% and 3.08%). Of the 15 number drops, 14 were digits of a broadcaster's name, such as a station's
channel. Claude reads that name in each document's `outlet` attribute (§6.2's fields), and §6.5's number check read
only the headline, description, body and date. The operator approved an amendment: "Amend: check reads Outlet line
(Recommended)" (LEDGER GATE DECISIONS 2026-12-21T19:50:20Z). The recorder's reading: the check also reads each source's
outlet name, through the manifest's amendment protocol; version 2 ships only if it then meets every threshold on the
recorded R2 and R3 answers, with no new spend.

## Decision

1. **Spec v1.4 → v1.5 under Q-106.** §6.5's number rule: a digit token may occur in the headline, description, stored
   body, publication date or outlet name of a **cited** document (for a summary, the document). §10.10's check 2 reads
   the same fields. REQ-C4-08 is amended in place (`amended_by` gains Q-106). No id is added or withdrawn.
2. **Only a cited document's outlet counts**, as for the other fields. The approved option spoke of the Outlet line; the
   rule keeps §6.5's shape, a unit's numbers against the documents it cites. On R1 to R3 this reading and the wider
   one (any pack document's outlet) give the same figures.
3. **The product and the second implementation change together.** `es.llm.gate._document_numbers` and
   `es_eval.answerchecks.supported_numbers` read `DocumentBlock.outlet`, the registry name the request carries. Tests in
   `tests/unit/test_ask_gate.py` and `tests/unit/test_eval_answerchecks.py` fail if either stops reading it.
4. **The gate rules are version 2** (`es.guard.GATE_RULES_VERSION`). §6.5 "Versioning" makes a change to the number rule
   a new `guard` row of `pipeline_versions`, so cached summaries become stale and are generated again (§6.8). The cue
   list is unchanged: `es.llm.cues` maps version 2 to the same file and hash. `eval/fixtures/ci/ask_verdicts.json` is
   rewritten with version 2's rules (still no recordings, D-M3.9-4), because `eval-replay` fails on any rule change.
5. **Prompt version 2 ships** (`es.llm.system_prompt.PROMPT_VERSION = 2`). The recorded replies were re-checked with the
   amended rule, and no vendor was called (`eval/reports/m3.9-counted-measures.json`, GA-X left out per ADR-058 decision 9):

   | run | prompt | units | verbatim drops | number drops | `max_tokens` stops | line protocol |
   |---|---|---|---|---|---|---|
   | R1 | v1 | 176 | 1.14% | 0% | 0% | 100% |
   | R2 | v2 | 130 | 0% | 0.77% | 0% | 100% |
   | R3 | v2 | 130 | 1.54% | 0% | 0% | 100% |

   Version 2 meets every threshold on both of its runs. Version 1 now meets them too on R1. Version 2 ships because §6.13
   plans it, both of its runs meet the thresholds, and the operator's chosen option says so. Version 1 stays the stated
   baseline of §6.15. §6.1's sentence "§6.15, `prompt_version = 1`" now describes the baseline, not the version that
   ships. That gap is left for spec reconciliation (REC), because Q-106 amends §6.5 only.
6. **The approved estimates stay as printed.** `es_eval.answerpass` prices Claude's steps with version 1's S (929), the
   value both passes' estimates were printed with (`PRINTED_PROMPT_VERSION`). `es_eval.answerrun.claude_plan` takes
   the version, and its default is the shipped one.

## Consequences

REQ-C4-27 holds for the shipped prompt on the answer set at the measured configuration. The runs used reranked packs,
and rerank ships off (ADR-058 decision 1), so M4c.7's R6 measures again at the shipped configuration. A station name's
digits can now be served when the unit cites that station's document. A number that only the outlet name supports is
still checked against that one name, so the check stays narrower than "any number in the pack". The rule change is a
new `guard` version, and every stored summary is regenerated lazily, at about one summary call each, under the
existing quotas. The Input cap of §6.9 becomes S + 3,100 = 4,072 for version 2. `es.llm.spend` reads S from the
shipped prompt, so reserves grow by 43 tokens a call.

## Alternatives considered

- *A prompt version 3 that tells Claude not to repeat outlet names* (about $1.10 and a new go): it would ask Claude not
  to attribute to an outlet, which §6.15's "Neutral and attributed" requires.
- *Any pack document's outlet supports a number*: this is wider than §6.5's cited-document rule. It changes nothing
  measured here, but it would let a unit carry a number from a source it does not cite.
- *Keep version 1*: it now meets the thresholds too, but §6.13 plans version 2, and the operator chose it.

## Revisit trigger

Reopen this record if R6 (M4c.7) shows number drops above 1% at the shipped configuration, if a number served only on an
outlet name's strength is found wrong in a judged run, or when REC reconciles §6.1's and §6.15's wording with the shipped
version.
