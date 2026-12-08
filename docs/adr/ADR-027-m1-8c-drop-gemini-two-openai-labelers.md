# ADR-027: M1.8c: Google leaves evaluation; Astra becomes the second answer labeler and the GA/GA-N reviewer; the cap rises by Δ (Q-104, spec v1.3)

- **Status:** Accepted
- **Date:** 2026-12-08
- **Ticket:** M1.8c
- **Requirement ids:** amended and re-verified: REQ-D3-03, REQ-D3-07, REQ-D3-08, REQ-D3-11, REQ-D3-26, REQ-D3-28,
  REQ-F3-13, REQ-F3-14, REQ-F3-16, REQ-F3-17, REQ-F3-18, REQ-F3-20
- **Spec:** Part 10 §10.7, §10.8, §10.10, §10.14, §10.15, §10.16, §10.17; Part 02 §2.10; Part 11 §11.3, §11.8 (H4),
  §11.14; Appendix B (Q-27, Q-56, Q-70, S-102, Q-104); Appendix C (18_F3); Appendix G (M0.1)

## Context
On 2026-12-08 the operator decided to take Google's Gemini API out of evaluation (ledger GATE DECISIONS
2026-12-08T07:19:09Z, ticket HUMAN-H4: "Drop Gemini now" and "Yes, drop Gemini, two OpenAI labelers"). Gemini
(`gemini-4-carbon`) had been the second answer labeler beside `gpt-6.2-sol` and the reviewer of the GA and GA-N drafts
(Q-56, Q-70; 18_F3 D5). The recorder's reading, which this ADR follows: `gpt-6.2-astra` is the second labeler; Terra
stays the judge and is neither labeler; Gemini's review role moves to a non-Claude OpenAI model that is not the
drafter; the cap may rise by at most $3.50 over $19.50, and a larger figure returns to the operator; REQ-F3-14's
shared-vendor check is withdrawn and reported as a known limitation. 18_F3 had rejected Astra in F5 and D6 because it
broke Q-27's $20; the operator's approval of the rise answers that.

## Decision
1. **Astra's read (2026-12-08, between 07:41:27Z and 07:43:13Z; run ledger `docs/build/runs/M1.8c.md`).** OpenAI's
   pricing page, short context (≤ 272K input tokens): `gpt-6.2-astra` $8 / $40 per million input / output tokens,
   Batch $4 / $20; Luna, Terra and Sol unchanged. The model page: Responses and Batch supported, structured outputs
   supported; effort `none` rejected. The structured-outputs guide: strict `json_schema` in the Responses and Batch
   APIs, with an Astra example. The reasoning guide: `store: false` is stateless mode, with an Astra example. The
   your-data guide matches HUMAN-H4's paraphrase (no training without opt-in, abuse logs up to 30 days, 30-day
   Responses state unless `store` is false, Batch and Files data kept until deleted, deletable). No stop condition of
   the contract held.
2. **Δ.** Carbon's recorded price was $4 / $20 (Batch $2 / $10), so k = 2 for input and output alike. Astra takes
   every Carbon share of §10.14's lines 11 to 15, each doubled to the cent: 2.50 + 0.96 + 1.08 + 0.70 + 0.80 = 6.04
   against Carbon's 1.25 + 0.48 + 0.54 + 0.35 + 0.40 = 3.02, so **Δ = $3.02** (≤ $3.50). Mandatory $15.76 → $18.78;
   with the held reserve $19.01 → $22.03; **the stop figure $19.50 → $22.52**, the smallest rise that keeps the
   $0.49 of headroom it had. `spend.CAP_USD` and `spend.LINES` equal §10.14, which a test reads from the assembled
   spec.
3. **s and the doubled-output figure.** 18_F3 F5 assumes 5,500 input and 3,000 output tokens an answer. At Carbon's
   Batch price an answer label costs $0.011 + $0.030 = $0.041, so line 11's output share is s = 30/41 ≈ 0.732.
   Doubling output multiplies each labeler share by (1 + s), so Astra's extra over Carbon becomes Δ × (1 + s) ≈ $5.23,
   and the mandatory lines at twice the output reach $18.81 + $5.23 ≈ **$24.04**, $1.52 above the new stop figure: the
   reserve and the R6 re-run go unfunded and the last run goes to the operator (Q-80). §10.14 states this as a risk;
   it is not a stop and does not raise the cap further (the contract's notes).
4. **The reviewer is Astra**, like for like with Carbon, which was both a labeler and the GA/GA-N reviewer: an OpenAI
   model, not Claude (Claude writes the answers), not the drafter (Luna), not the judge (Terra). `REVIEWERS` maps GA and
   GA-N to `astra`; `review_packets` hands Astra's session the same Answer-label payloads it handed Carbon's.
5. **Roles.** `label-astra` replaces `label-carbon`: OpenAI, `gpt-6.2-astra`, purpose `ANSWER_LABEL`, calibrated,
   effort `xhigh`. §10.10 asks for "the highest reasoning level each accepts", and no page read lists Astra's levels
   (nor Sol's) beyond rejecting `none`; the reasoning guide names `max` as a value some models accept but ties it to
   no gpt-6.2 model. Astra therefore runs where Sol runs, at `xhigh`; the first live Astra call (M3.9, after
   D-M1.8c-1) shows whether it is accepted, and D-M1.8a-1's read-back of a real request covers it.
6. **Google is refused, not merely unrecorded.** `vendors.NEVER_CALLED` holds `google` beside `xai`, so a forged
   `pass` changes nothing; `GEMINI_MODELS` and the billing checks are gone. Every session refuses a role whose
   provider is not `openai` before any transport is built. The Gemini transport, its SDK adapter, `FakeGemini` and the
   `ES_EVAL_GEMINI_API_KEY` name are removed, so `eval_key("google", …)` raises. `google-genai` leaves the `eval` extra;
   `uv lock` drops it with `google-auth`, `pyasn1` and `pyasn1-modules`, which only it needed.
7. **Lints keep their refusals.** `import-eval-vendors` keeps its id and becomes two composed checks: `openai` only
   under `eval/`, and `google.genai` / `google.generativeai` nowhere, `eval/` included. The key-name lint keeps
   refusing the Google key names and the `AIza…` shape, as it keeps `XAI_API_KEY`: removing a refusal would weaken
   I-8. The product image test keeps probing for `google.genai`.
8. **The vendor record.** `[openai]` and Luna, Terra and Sol read `pass`, as the operator confirmed at HUMAN-H4
   (readout sha256 d14c17d2770c, 2026-12-08T06:39:39Z), on the conditions `store: false` and Batch files deleted.
   Astra is recorded with its read and **`pending`**: the operator chose the model but gave no verdict on its price
   read, and verdicts are the operator's (§10.15). D-M1.8c-1 owes that confirmation at HUMAN-H6, before M3.9's first
   labeler call; until then the gate refuses every Astra call, and M1.9 makes none. `[google]` reads `not-called`,
   with its model table and billing fields removed; its statement stays as history.
9. **The committed-record test is written as invariants** (BM-TEST-01): it does not pin a verdict, which is a living
   value; it asserts what a recorded read says, that Astra is `pass` only once D-M1.8c-1 is DONE, that Anthropic is
   not `pass` before HUMAN-H6's readout is signed, and that Google and xAI are refused.
10. **Spec v1.3 (Q-104)** amends twelve requirements in place (ids kept, `amended_by` gains Q-104; six move from `live`
    to `amended`); none is added or withdrawn. Q-56's "two non-Claude vendors", Q-70's labeler pair, Q-27's cap figure
    and S-102 carry scoped supersession notes and keep their rows.

## Consequences
- **Known limitation.** The judge and both labelers now share one vendor, so shared-vendor bias between Terra and a
  labeler cannot be measured. Terra–Sol and Terra–Astra agreement are reported apart, and every answer-evaluation report
  states the limitation (§10.10, §10.14 "Reports"; M3.8's AC6 as amended). No check replaces the withdrawn flag.
- Evaluation spends up to $3.02 more on lines 11 to 15; the doubled-output case passes the cap (decision 3).
- M1.9 can make its first judge and drafting calls (the OpenAI pass is recorded). Astra's first call waits for HUMAN-H6.
- One evaluation key fewer for the operator; Google's terms need no re-read before a release.
- **Superseded in part:** ADR-023 §9's Gemini half (and its `label-carbon` role and Gemini rules), ADR-024's GA/GA-N
  reviewer (Carbon), ADR-010's $19.50 boundary and `ES_EVAL_GEMINI_API_KEY` name, and ADR-002's M0.1 `google-genai`
  pin and wheel item. Each carries one appended line naming this ADR.

## Alternatives considered
- **Keep Gemini on a billed project:** the operator declined ("Drop Gemini now").
- **Another OpenAI model as the second labeler or reviewer (Terra, Luna):** Terra is the judge and must be neither
  labeler; Luna drafts and is the weakest model; the operator named Astra. Choosing another returns to the operator.
- **Opus as the GA/GA-N reviewer:** Claude writes the answers being evaluated; the decision says never Opus.
- **A cap rise other than Δ:** a smaller rise would leave less than today's headroom; a larger one needs the
  operator.
- **Effort `max` for Astra:** no page ties `max` to a gpt-6.2 model, and a rejected level would fail the first paid
  call; `xhigh` keeps Astra level with Sol.
- **Recording Astra `pass` now:** a verdict is the operator's; the decision gave none on the price read.

## Revisit trigger
OpenAI changes Astra's price (k no longer 2), its Batch or `store` support, or publishes per-model effort levels
(`max` accepted, or `xhigh` refused); the operator gives Astra's verdict at HUMAN-H6 (D-M1.8c-1) or declines it; the
pilot's output tokens run 50% above F5's assumption (the doubled-output risk becomes real); or a second vendor is
wanted back for the shared-vendor check.
