# ADR-051: M3.5: Ask in JSON: the turn, its gate and its refusals: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.5
- **Requirement ids:** REQ-A3-12, REQ-A3-13, REQ-B1-17, REQ-B1-18, REQ-B1-26, REQ-B2-04, REQ-B2-33, REQ-B2-34,
  REQ-C2-22, REQ-C4-03, REQ-C4-05, REQ-C4-07, REQ-C4-08, REQ-C4-10, REQ-C4-11, REQ-C4-23, REQ-C4-24, REQ-C4-31,
  REQ-C4-32
- **Spec:** Part 01 §1.11.2; Part 02 §2.2, §2.8; Part 05 §5.9; Part 06 §6.2 to §6.6, §6.11 to §6.13; Part 08 §8.6

## Context

EP-06 is the first endpoint that shows a caller what Claude wrote. M3.6 adds the stream, leases and deadlines around
its turn, M3.7 uses the gate in summary mode, M3.9 calibrates the floors and M4a.6 serves the turn over MCP. The spec
fixes the steps, the checks, their order and the refusals. The points below were left open.

## Decision

**Modules.** `es/search/ask.py` is the walk, `es/llm/pack.py` the pack, the abstain test and the trim, `es/llm/gate.py`
the line protocol and both gate modes, `es/llm/cues.py` the cue list, `es/llm/refusals.py` the mapping, `es/llm/ask.py`
the turn, `es/api/routes/ask.py` the wire. The pack, the gate and the mapping do no input or output.

1. **The re-run fires on a short first walk, whatever made it short.** §5.9 step 2 states the condition as fewer than
   `max_documents` eligible members, so a narrow question with three matches and nothing excluded also runs steps 4 to
   9 twice. It costs a second rerank and no second embedding. The counts of §6.2 stay the first walk's.
2. **An exclusion is counted up to the last document the pack took.** When the token budget ends the fill before
   `max_documents`, what the walk met after the last packed document is not counted. The trim of §6.3 and the input cap
   of §6.2 come later and do not change the counts.
3. **A document with no room for any of its body ends the fill**, as one with under 150 tokens of room does (§6.2). A
   headline alone is no evidence. So does a headline and description over 4,000 bytes. The estimate counts words, and a
   body of very long "words" passes it and not the 9,000-token cap. When the first document alone is over the cap, its
   body is cut once more, to the size the byte bound holds, and is not counted again: "a single document always fits".
4. **A pack member keeps two forms of its document**: as sent, cut to its share, and as stored. The guard and the number
   check read the stored one.
5. **The guard's windows are computed once a turn.** `forbidden_grams` is the set that §2.2's `violates` tests against; a
   property test holds the two equal. Each unit then costs one set lookup a window.
6. **Markers resolve only as issued.** `[D1]` resolves and `[D01]` does not. Two ids in one bracket (`[D1, D2]`) are no
   marker of §6.4's protocol: they leave the text, are counted as a removed marker and cite nothing. A unit that repeats
   a sentinel beside other lines, with or without markers, is dropped as `uncited`.
7. **Link removal repeats until none is left**, since a removal, or closing the gap it leaves, can join the halves of
   another link. Brackets and parentheses nest in both parts of a Markdown link; where they do not balance, the widest
   reading goes. It runs before the guard, so a link cannot break up a copied run.
8. **Numbers are compared by digit value**: after NFKC, a digit of any script reads as its ASCII digit on both sides. A
   digit inside a word is a token too, as §6.5's pattern reads it.
9. **The cue list has two tiers.** §6.5's starting list drops a unit whoever is speaking, and so do two ported openings
   in the writer's own voice. §6.5 says attributed reporting is not a cue, so every other ported phrase ("is unfair",
   "the better choice") drops a unit only when it holds no word of attribution. That test reads words, not grammar: a
   judgment beside an unrelated "said" passes it. Two ported patterns that suit questions and not declarative sentences
   were left out; the list file says which. The file's SHA-256 is pinned to `GATE_RULES_VERSION`.
10. **`guard` version strings gain `-gate<n>`**: `k10-norm1-gate1`. §6.5 asks for a new row when the cue list, the URL rule,
    the number rule or the summary cap changes, and k and the normalizer alone could not show that. ADR-010's
    `k10-norm1` is therefore no longer written; no summary exists that cites it. The `api` writes the row in force
    before it serves, and `es-admin policy set` still writes one for a changed k.
11. **A document that leaves during the turn takes its units with it.** Citations are checked just before a unit is
    served (§6.5). In JSON a document can still leave between that check and the cards, which are read last, so a unit
    that cites a card no longer there, no longer `allow` or no longer full text is then withdrawn as `unresolvable`. The
    guard then reads the remaining units again, because two that now meet can hold a copied run between them (§2.2 tests
    the served text). A document merged into another during the turn counts as removed: the survivor's text was not what
    Claude read.
12. **The stream's end is read in this order**: a refusal stop, a broken stream, a sentinel, the units. A refusal's partial
    output leaves no trace in the response, so `citation_health` is zero there. `model_context_window_exceeded` is
    treated as `max_tokens`. A stream that breaks exactly at a line's end with a unit served is `low_confidence_partial`
    with nothing flagged: the answer may be incomplete.
13. **`summary_refusal` exposes the summary outcomes** (`not_summarizable`, `quality_gate_failed`) for M3.7, which owns the
    route, the regeneration and the cache. M3.7 also wires `summary_versions` (ADR-043 §2).
14. **Metering variants are `called` and `no_call`**, both `synthesis`. The handler names `called` only when the response
    holds a model id.
15. **A turn without a call** has provenance `derivation: generated`, `method_kind: deterministic` and an empty
    `derived_from`. Part 01 §1.9.1's members take no null there, and §6.12 fixes only `model: null`.
16. **`sources: []` is refused.** EP-01 cannot express it, and reading it as "no filter" or "nothing" would each surprise
    somebody. `Accept` without JSON is 406 before anything is charged; M3.6 adds the stream's media type.
17. **`answer_gate_drops{reason}` is one counter a reason** (`answer_gate_drops_verbatim`, …), because the metrics registry
    (`es/obs/metrics.py`) has no labels.

## Consequences

- M3.6 wraps `es.llm.ask.answer`: it adds the lease, the slot, the deadlines and the retry, and turns `serve` into an
  event. Until then the only limit on a call is the client's 60 s read timeout, and nothing bounds an account to one
  turn at a time but its three a day.
- A change to a gate rule needs a new `GATE_RULES_VERSION` in review. For the cue list a hash enforces it; for the URL
  rule, the number rule and the summary cap only the comment beside the constant does.
- An ordinary question with few matches reranks twice. If that shows in the Voyage line, the condition of decision 1
  is the place to look, through the spec's amendment protocol.

## Alternatives considered

- **Filtering for eligibility from the start.** Refused by §5.9: the notice could not count what was left out.
- **One cue list, always enforced.** It drops fair reports of somebody's opinion, which §6.5 names as no cue.
- **Testing units with `violates` directly.** It re-reads every stored body for every unit.

## Revisit trigger

- M3.9's answer set: a served sentence that takes a side, or a fair report that was dropped, reopens decision 9. Its
  calibrated floors replace the disabled ones.
- Ask's second rerank shows in the Voyage line: decision 1, through the spec's amendment protocol.
- M3.6 lands: the limits named under Consequences are then its own.
