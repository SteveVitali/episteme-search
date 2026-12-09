# ADR-030: M1.9: GS-T drafts topped up to the 20% reserve after the copy guard

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-03 (GS-T clause)
- **Spec:** Part 10 §10.7 ("Splits", "Shares")

## Context
GS-T's 192 drafts come from `draw_anchors`: 60% dev, 40% test, and 20% of the set drawn from the test anchors as
the reserve. ADR-028 decision 8 drops a draft whose query or narrative copies its anchor's wording before it is
written. On S1 the copy guard dropped 15 of 192 drafts, 4 of them reserve (dev 106, test 36, reserve 35 kept). That
left the draft file at 35 of 177 reserve, just under the golden validator's "at least 20% is held" (`reserve-share`).
M0.9's validator and M1.8b's drafting test apply this rule to a stage-`draft` file, and CI validates golden
files, so the draft file has to meet it. `select_items` names the remedy when kept items are short: "draft more for
it". A rerun of `es-eval draft` never re-drafts a copied anchor (ADR-028 §8).

## Decision
When the kept drafts are under 20% reserve, `es-eval draft gs-t` draws `reserve_short` more anchors with
`top_up_reserve` and drafts them, for at most three rounds. The extra anchors come from `draw_anchors`' own test
pool: the same seeded held-out outlets and S1's days 15 to 21. None is already drawn, the topic cap counts every
anchor drawn so far, the scope and day rules are those of `_pick`, and the draw is seeded by the seed and the round.
Each extra anchor takes the reserve style furthest under §10.7's style proportions (`top_up_styles`). The draw
itself is unchanged, and a rerun tops up the same anchors. The draft report records `drawn` and `top_up_rounds`.

On S1: one round, one anchor, one paid call (kept). The file holds 178 drafts (dev 106, test 36, reserve 36), and
the validator is clean.

## Consequences
- The draft file meets the validator's reserve share whatever the copy guard drops, at the cost of a few more paid
  calls (about $0.0003 each).
- The reserve holds a few anchors drawn after the main draw. They obey the same pool, day, outlet and topic rules,
  so the held-out property and §10.7's composition are unchanged. The frozen set is still picked by `select_items`.

## Alternatives considered
- **Apply `reserve-share` to frozen sets only:** arguably the set's property, but M0.9's fixtures and M1.8b's
  drafting test bind it to drafts. Changing two landed tickets' rules is wider than this fix.
- **Relabel a kept test draft as reserve:** this would change a split after drafting, against the draw's seeded
  choice of the reserve.
- **Re-draft the copied anchors:** a model that copied once is likely to copy again, and ADR-028 §8 keeps them
  dropped.

## Revisit trigger
The validator's stage rules change, so that `reserve-share` binds only a frozen set; or top-ups exceed a handful of
anchors on a run (the copy guard, or the drafting prompt, then needs a look).
