# HUMAN-H4 readout
Status: SIGNED

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H4: "evaluation keys in the local environment file only: OpenAI (judge and Sol) and Gemini (Carbon, on a billed project, no Contributor tier). Each vendor's terms re-read and the pass recorded (Part 10 §10.15); `store: false` and batch deletion confirmed" — blocks M1.9; GATE-G1.
Marker exit criterion: "All four items ticked."
- OpenAI evaluation key (the judge and Sol, Part 10 §10.8) in the local environment file only (I-8).
- Gemini evaluation key (Carbon) on a billed project, no Contributor tier, in the local environment file only (§11.8 H4).
- Each vendor's terms re-read and the pass recorded, with its date, in the readout (Part 10 §10.15).
- `store: false` and batch deletion confirmed (Part 10 §10.8, §10.15).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Item 1 (OpenAI key as `ES_EVAL_OPENAI_API_KEY`; provided: yes/no) — no operator record yet — read 2026-12-08T06:40:00Z — layer: none (pending)
- Item 2 (Gemini key as `ES_EVAL_GEMINI_API_KEY`, project `episteme-search-prod` per GATE DECISIONS 2026-12-08T06:37:30Z) — no operator record yet — read 2026-12-08T06:40:00Z — layer: none (pending)
- Item 3 (terms re-read, pass recorded) — the agent-drafted read below, awaiting the operator's confirmation — read 2026-12-08T06:40:00Z — layer: agent-drafted
- Item 4 (`store: false`, Batch deletion) — code read below, awaiting the operator's confirmation — read 2026-12-08T06:40:00Z — layer: engineered

<!-- agent-drafted:begin sha256=d14c17d2770c3dcc1b94b967578615201f94368fb7fceb370414d0f45643aa03 -->
Vendor-terms pass for HUMAN-H4 (spec Part 10 §10.15; §11.8 H4), read 2026-12-08 between 06:38Z and 06:40Z from the vendors' current public pages; paraphrased, not quoted.
OpenAI (developers.openai.com/api/docs/guides/your-data, no date shown; platform.openai.com redirects there): API data is not used for training unless the customer opts in (unchanged since 2023-03-01); abuse-monitoring logs up to 30 days; Responses data is kept as application state for 30 days unless `store` is false; Batch and Files data are kept until deleted, deletable through the API or with `expires_after`. Prices (developers.openai.com/api/docs/pricing, USD per 1M tokens, ≤272K context): gpt-6-luna 0.10/0.50, gpt-6.1-terra 1.00/5.00, gpt-6.2-sol 2.00/10.00, Batch 50% off — all equal to eval/vendor_passes.toml. Verdict proposed: pass, on the conditions `store: false` on every request and Batch input and output files deleted after download.
Google Gemini API (aistudio.google.com/docs/terms, "Effective March 23, 2026"; ai.google.dev redirects there): on a Cloud project with an active billing account (Paid Services) prompts and responses are not used to improve Google products and fall under the Data Processing Addendum; Unpaid Services are used for improvement and human review; the invite-only Contributor Tier and opt-in dataset sharing fall under the Unpaid terms (the Contributor Tier lists Argon and Hydrogen, not Carbon). Correction to the earlier record: the terms give no day count for abuse-monitoring logs ("a limited period of time"); the 55 days in the research read is the default retention of the project's own optional API logs (logs-policy page), not the abuse logs. Price (aistudio.google.com/docs/pricing): gemini-4-carbon 4.00/20.00, Batch 2.00/10.00, paid tier only — equal to eval/vendor_passes.toml. Verdict proposed: pass, on the conditions only gemini-4-carbon, only on the billed project episteme-search-prod, never the Contributor Tier or dataset sharing, and project API logging left off.
Item 4 as found in the code at chain tip 7128009: eval/es_eval/judges.py:186 sends "store": False on every Responses request; eval/es_eval/judges.py:442 deletes each Batch file and raises if a delete fails.
What the operator confirms: that this pass and both proposed verdicts are theirs, and that item 4 is confirmed. The keys themselves (items 1 and 2) are the operator's act.
<!-- agent-drafted:end -->

## Signature
Items 3 and 4 (verbatim, received 2026-12-08T06:39:39Z via chat): "Yes, confirm d14c17d2770c (Recommended)" — confirming the agent-drafted block above (sha256 d14c17d2770c…) as the operator's vendor-terms pass for OpenAI and Gemini (read 2026-12-08) and the code read of `store: false` and Batch deletion. Layer: human-completed.
Items 1 and 2 open: the operator adds `ES_EVAL_OPENAI_API_KEY` and `ES_EVAL_GEMINI_API_KEY` (project episteme-search-prod) to the local environment file. Status stays PENDING until then.
Recorded 2026-12-08T06:39:39Z by claude-code/claude-opus-5-5/headless, which does not sign.
Correction (recorded 2026-12-08T06:39:45Z): the evidence lines above read "2026-12-08T06:40:00Z", a rounded time not taken from the clock; the reads were made between 06:37:30Z and 06:38:40Z, before the operator's confirmation at 06:39:39Z. The agent-drafted block's "06:38Z and 06:40Z" carries the same rounding.
Item 1 evidence: provided: yes (operator words, verbatim, received 2026-12-08T06:57:05Z via chat: "I added the OpenAI api key to ~/.env but I'd prefer to just not use google at all, if possible, for now."). A non-empty `ES_EVAL_OPENAI_API_KEY` line exists in the local environment file; its value was not read. Layer: human-completed. The Gemini clause awaits a confirmed decision (tentative words).
Item 2: waived by the operator's decision (GATE DECISIONS 2026-12-08T07:19:09Z): "Yes, drop Gemini, two OpenAI labelers" — no Gemini key; Google is not used; the second answer labeler becomes gpt-6.2-astra through a run-time insert before M1.9. Layer: human-completed (waiver).
Closed 2026-12-08T07:38:54Z: all four marker items met — item 1 provided: yes (operator words 2026-12-08T06:57:05Z; re-read 2026-12-08T07:38Z: one non-empty `ES_EVAL_OPENAI_API_KEY` line in the local environment file, value not read; no `ES_EVAL_GEMINI_API_KEY` line, as the waiver expects); item 2 waived (GATE DECISIONS 2026-12-08T07:19:09Z); items 3 and 4 confirmed (2026-12-08T06:39:39Z, sha256 d14c17d2770c). The OpenAI half of the pass stands; the Gemini half is moot under the waiver (Google is not used). Astra's price and terms read is M1.8c's, its verdict `pending` until D-M1.8c-1 at HUMAN-H6.
Items 1–4 signed by: the operator, in the words quoted above and in GATE DECISIONS. Recorded 2026-12-08T07:38:54Z by claude-code/claude-opus-5-5/headless, which does not sign.
