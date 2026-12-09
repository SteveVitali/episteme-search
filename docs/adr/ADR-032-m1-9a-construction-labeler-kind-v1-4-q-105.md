# ADR-032: M1.9a: the `construction:<rule>` labeler kind (spec v1.4, Q-105) and S1's size accepted as built

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9a
- **Requirement ids:** REQ-D3-04 (amended), REQ-F3-08
- **Spec:** Part 10 §10.7 (the set table's GS-K row, the item paragraph), §10.6 (unchanged), §10.17 (REQ-D3-04);
  Appendix B Q-105; front matter v1.4

## Context
§10.7's `labeler` vocabulary had four kinds: `judge:<model>@<prompt>`, `reference:claude-opus-5.5-xhigh@<prompt>`,
`consensus:<a>+<b>` and `operator` (settlement only). GS-K's labels are not anyone's judgment: the known item is the
anchor and its syndication group, by how the set is built. ADR-028 decision 7 held GS-K back rather than record an
agent-made label under the operator's name (D-M1.9-2). The operator ruled "Add a construction kind (Recommended)"
(GATE DECISIONS 2026-12-09T06:10:18Z), and on S1's size (186,078 documents, below §10.6's derived 0.20 to 0.35 M;
ADR-029 decision 3, D-M1.9-4 (b)) "Accept as built (Recommended)".

## Decision
1. **The kind.** `construction:<rule>`, `<rule>` lower-case kebab-case and one of a **closed registry** in code
   (`es_eval.golden.CONSTRUCTION_RULES`). One rule today: `anchor-syndication-group` (GS-K). An unknown rule is
   refused by `parse_labeler`, so by the validator.
2. **Not a model, not the operator.** `is_model_label` is false for it: construction labels alone bring no banner
   and are not counted among model labelers (REQ-F3-08 unchanged: "The labeler vocabulary is REQ-D3-04's"). It
   carries no `settlement` (the existing rule: only an operator label carries one).
3. **GS-K's labeler is exactly `construction:anchor-syndication-group`** (amended §10.7's GS-K row). A GS-K item
   labelled `operator` or with a model kind is refused, and the message lists the five kinds. A construction rule
   labels only its own set (the registry maps rule to set).
4. **`GoldenExample` mapping.** The type's `synthetic` method fits: its rule attributes a synthetic label to
   `annotator_id = SYNTHETIC_SEED` and names no model. So a construction label maps to `labeling_method
   synthetic`, annotator `SYNTHETIC_SEED`, no `model_id` or `model_version`, adjudication `single`; the rule stays
   in `label.labeler`, and `from_golden_example` inverts it exactly. It is never `human` and never `llm_*`. The
   mapping file says so.
5. **The amendment** (v1.3 → v1.4, Q-105), under the manifest's protocol: §10.7's item paragraph and GS-K row,
   REQ-D3-04 amended in place (`amended_by` gains Q-105), the decisions-summary row "Who labels evaluation data?",
   the v1.4 status line and delta paragraph, every Q range to Q-105, Appendix B row Q-105 quoting both answers, the
   Q pin of `check_spec.py` at 105. Q-56 is not superseded: the kind adds a labeler and does not change who labels.
6. **S1's size** is accepted as built. Q-105 records the ruling; §10.6's rule and derived range are unchanged, and no
   extension is made.

## Consequences
- M1.9 pass 2 can commit GS-K (400 items, `construction:anchor-syndication-group`); ρ and the known-item MRR@10 read
  it. A 400-item GS-K-shaped fixture validates under the kind (`tests/unit/test_eval_golden.py`).
- A future constructed set needs a registry entry and, if its rule is new, an amendment naming it.
- **Superseded in part:** ADR-028 decision 7 (GS-K is no longer held for a ruling). ADR-029 decision 3 is answered by
  the size ruling (its line names ADR-031, which carries the repair).

## Alternatives considered
- **`operator` with a settlement:** records an agent-made label under a human's name; refused by the ruling.
- **A model kind (`judge:…`):** no model labels GS-K; the banner would claim model labels that do not exist.
- **An open `construction:<anything>`:** a typo or a new rule would validate silently; the registry is closed.

## Revisit trigger
A second constructed set (a new rule), a change to `GoldenExample`'s `synthetic` rule at the pinned source, or the
operator asking for S1 to reach §10.6's derived size.
