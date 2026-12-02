# 18_F3 — Cost and evaluation delta

**Stream:** F
**Ledger rows covered:** F3
**Researched:** 2026-12-02
**Author:** row worker (F3)
**Depends on notes:** 13_D2, 14_D3, 15_E1; 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 10_C5, 12_D1, 03_A3
**Confidence overall:** medium. The worksheet runs and checks, and its prices were read before. Vendor prices and data
terms were read in this session, except one vendor's contract page (INACCESSIBLE). Labelling volumes, token counts,
disagreement rates and the correction's spread are **assumed**; no paid call was made.

Rulings applied: Q-26, Q-27, Q-34, Q-35, Q-37, Q-43, Q-46, Q-50, Q-51, Q-53 to Q-59, Q-61, Q-63, Q-64. Ids not listed in
section 3 are **kept** (their notes stand).

---

## 1. Findings

### F1 — At 3 Asks and 10 summaries a day, $20 a month pays for about 2.4 fully active accounts

**Claim:** One account using its full quota costs **$0.27 a day** ($8.23 a month, 41% of `llm_month`), so an even day
($0.66) covers 2.4 such accounts. Four or more run the pool dry from day 1;
three run it dry from day 15. Paced, the month never empties before day 30.
**Status:** VERIFIED as arithmetic over 09_C4's measured per-call costs; uptake is a sweep, not a forecast.
**Evidence:** `docs/design/capacity/output.md` §10.1 (30-day month, level demand, `llm_day` = floor of 1.5 × remaining ÷
days left). Asks $0.0402, summaries $0.0150 (expected); worst-case reservations $0.76 an account-day (76% of the day-1
pool).

| Fully active accounts | Demand a day | Days until $20 is gone, unpaced | Served, paced | First short day | Pool day 1 / 15 / 27 | Hours of service, day 1 / 15 |
|---|---|---|---|---|---|---|
| 1 | $0.27 | not used up ($11.89 left) | 100% | never | $1.00 / 1.52 / 4.86 | 24 / 24 |
| 2 | $0.54 | not used up ($3.77 left) | 100% | never | $1.00 / 1.16 / 2.22 | 24 / 24 |
| 3 | $0.81 | 24.6 | 82% | day 15 | $1.00 / 0.81 / 0.37 | 24 / 24 |
| 5 | $1.35 | 14.8 | 49% | day 1 | $1.00 / 0.72 / 0.34 | 17.7 / 12.8 |
| 10 | $2.70 | 7.4 | 25% | day 1 | $1.00 / 0.72 / 0.34 | 8.9 / 6.4 |
| 50 | $13.52 | 1.5 | 5% | day 1 | as above | 1.8 / 1.3 |

Demand is level and reservations are ignored. Ten accounts at a tenth of quota count as one; a cached summary costs
nothing. `medium` effort lowers 2.4 accounts a day to 1.7 (§12.4).
**Retrieved:** 2026-12-02T17:56Z (worksheet run)
**Implication for the spec:** Q-55 stands and no quota depends on a share rule. The operator sees saturation as a
shorter LLM day, never as a bill. REQ-F3-01, REQ-F3-02.

### F2 — No planned line breaks $100; the capper's stop case does, and Q-61 makes it more likely

**Claim:** Every software cap reached totals **$94.77** ($5.23 headroom) and $98.60 with GCP at its high. If GCP
reaches the capper's stop ($76.80, 120% of $64, Q-46) with every cap reached, the month is **$108.07**.
**Status:** VERIFIED (arithmetic); the probability of the stop case is unmeasured.
**Evidence:** `output.md` §9, §12.1; 12_D1's REQ-D1-03 (the capper acts at 1.0 and 1.2 of the budget; Q-46 fixes the 1.2).

| Case | Month total | Against $100 |
|---|---|---|
| Design-point demand | $93.81 | $6.19 under |
| Every cap reached, GCP expected | $94.77 | $5.23 under |
| Same, GCP high | $98.60 | $1.40 under |
| Anthropic workspace backstop (our ledger fails) | $96.77 | $3.23 under |
| **Every cap reached, GCP at the capper's stop** | **$108.07** | **$8.07 over** |
| Same, `variable_month` cut to $22.93 when the budget feed first reads 100% | $100.00 | at the cap, if less than $22.93 is already spent |
| Same, budget amount $57 (stop at $68.40) | $99.67 | $0.33 under |

Without Cloudflare a flood's egress is billed directly: the headroom pays for 62 GiB above the 200 GiB free tier, and
the capper stops the VM about 156 GiB above it, late because billing data lags by hours. A $57 budget makes $100 hold,
but its 100% alert fires every normal month (about day 27) and the stop comes $4.90 above expected, not $13.30.
**Retrieved:** 2026-12-02T17:56Z
**Implication for the spec:** REQ-F3-06 is the recommended answer; the residual is an operator question (1).

### F3 — The hot set stays at 90 days through 2.02 M documents; beyond that the window, not the VM, moves

**Claim:** As designed the 8 GB VM holds 1.46 M documents; with C2's three levers, 2.15 M. Q-43's ladder never needs a
larger VM. The window falls below 90 days only past about 2.15 M documents in the window.
**Status:** PARTIALLY VERIFIED (per-document bytes measured in 13_D2 and 06_C1; the 4.0 GB cache is derived).
**Evidence:** `output.md` §12.1:

| Docs a day | 90-day corpus | Hot set as designed / with levers | Step | Window | Served corpus |
|---|---|---|---|---|---|
| 10,500 | 0.94 M | 2.58 / 1.76 GB | fits as designed | 90 | 0.94 M |
| 11,800 | 1.06 M | 2.90 / 1.98 GB | fits as designed | 90 | 1.06 M |
| 16,667 | 1.50 M | 4.10 / 2.80 GB | levers | 90 | 1.50 M |
| 22,500 | 2.02 M | 5.54 / 3.77 GB | levers | 90 | 2.02 M |
| 33,333 | 3.00 M | 8.20 / 5.59 GB | levers, then window | **55** | 1.83 M (3.42 GB) |

A shortened window is the largest multiple of 5 days with the hot set at most 3.5 GB (the REQ-D2-08 ticket line); the
margin under 4.0 GB absorbs most of the up-to-7-day delete tail (13% of a 55-day window). The worksheet rule would also
raise `voyage_month` to $12–15 with volume. At 22,500 docs a day, $13 + $20 with GCP high totals $101.16; holding
`voyage_month` at $11 keeps it at $99.16 and leaves rerank funds for 756 of 920 pages a day (82%).
**Retrieved:** 2026-12-02T17:56Z
**Implication for the spec:** D2 (ladder), D3 (Voyage yields first). REQ-F3-03, -04, -05. The worksheet still derives
"`llm_month` by the rule" for information; Q-54 fixes it at $20. At 33,333 docs a day with the 55-day window the caps
still hold ($99.12 with GCP high), with rerank funds for about half of the pages.

### F4 — Opus 5.5 at xhigh can label search relevance at $0 API cost, if it runs as an agent session

**Claim:** Claude Code sessions on a subscription bill nothing per token, while the API at Batch prices would cost about
$9.6 for the four labelling jobs, $82 for the whole pool. Two conditions: the labelling account must not be one that
trains on sessions, and no API key may be set.
**Status:** VERIFIED from vendor pages; the operator's plan is unknown, and the "ordinary individual use" wording below
is a risk.
**Evidence:**

| Page | Read (UTC) | What it says |
|---|---|---|
| https://platform.claude.com/docs/en/about-claude/pricing | 2026-12-02T17:44Z | Opus 5.5 $4 / $20 per million tokens; Batch $2 / $10; 1M context at the standard price; Claude 4.7+ tokenizers produce about 30% more tokens |
| https://code.claude.com/docs/en/cli-reference, /model-config, /headless | 17:55:19Z, 17:44Z | `--model`, `--effort` with `xhigh` (Opus 5.5 supports it); `-p` with JSON output and `--json-schema` |
| https://code.claude.com/docs/en/authentication | 17:49:28Z | `ANTHROPIC_API_KEY` in the environment takes precedence over the subscription login; a subscription token is used only when no API key is set. Bare mode needs an API key and is to become `-p`'s default in a future release, so the run checks its login |
| https://code.claude.com/docs/en/data-usage | 17:44Z | Consumer plans train on sessions when the model-improvement setting is on, including Claude Code (off: 30-day retention; on: 5 years); Team, Enterprise and API: no training, 30-day retention. Local transcripts stay 30 days by default |
| https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers | 17:45Z | Max $100, Ultra $200, Team up to $500 of monthly API credits; they cover the Claude API, not Claude Code |
| https://code.claude.com/docs/en/legal-and-compliance | 17:45Z | Subscription OAuth is for ordinary individual use of Claude Code; products and services should use API keys |

API-equivalent size of the four jobs (tokens assumed: 15,000 in and 6,000 out a packet of 10 documents), for the fallback only:

| Job | Packets | Batch (standard is twice) |
|---|---|---|
| Reference slice (40 GS-T queries × ~18 pairs = 720) | 72 | $6.48 |
| Retest (80 pairs, fresh session) | 8 | $0.72 |
| GS-U confirmation (24 queries) | 24 | $1.68 |
| Draft review (GS-T) | 10 | $0.70 |
| **Sum** | 114 | **$9.58** |
| Whole pool (9,100 judgments), for scale | 910 | $81.9 |
| Gate-deciding unions, all 120 queries (144 packets before R6) | 180 | $16.2 |
| API-only minimum (200 pairs + 40 retest) | 24 | $2.16 |

The four jobs are about 1.7 M tokens in and 0.6 M out, the quantity to compare with a plan's limits.
**Retrieved:** as listed
**Implication for the spec:** D4. REQ-F3-09, -19; operator question 2. If the plan's API credits qualify, the same packets can run by
Batch under commercial terms at no cash cost.

### F5 — Two vendors pass the training test, one vendor's contract terms were unreadable, and one labeller pair fits

**Claim:** Google (Gemini API, paid, `gemini-4-carbon`) and OpenAI (API) both say API data is not used for training;
xAI says so in its documentation FAQ, but its contract page could not be read, so it is not selected.
**Status:** VERIFIED for Google and OpenAI. xAI PARTIALLY VERIFIED (docs page read; contract INACCESSIBLE).
**Evidence:**

| Vendor, model | Prices (per million tokens) | API data and retention | Verdict (Q-64) |
|---|---|---|---|
| Google, `gemini-4-carbon` (most capable; https://aistudio.google.com/docs/models/gemini-4-carbon, /docs/pricing, /docs/terms, 2026-12-02T17:45:25Z; neon model page 17:45:53Z) | $4 / $20; **Batch $2 / $10**; no free tier ("Not available") | Paid services: prompts and responses are not used to improve products; abuse-monitoring retention **55 days**, "not used to train or fine-tune any AI/ML models besides those used specifically for policy enforcement". Applies only to a project with an active billing account. The Contributor tier ("used to improve our products: Yes") is invite-only and forbidden here. | **Pass**, with a billed project; a free-tier or Contributor call is a failure |
| OpenAI, `gpt-6.2-sol` (https://developers.openai.com/api/docs/models/gpt-6.2-sol, /docs/pricing, /docs/guides/your-data, 17:44Z and 17:45:53Z): "Price-performance balance" | $2 / $10; **Batch $1 / $5**; Astra is listed as "our most capable model" ($8 / $40; Batch $4 / $20) | "data sent to the OpenAI API is not used to train or improve OpenAI models" unless opted in; abuse logs up to 30 days; `store: false` avoids the 30-day Responses store; batch files kept until deleted | **Pass**; the judge `gpt-6.1-terra` ($1 / $5) has the same terms |
| xAI, `grok-4.7` (https://docs.x.ai/developers/pricing → docs.grok.com, 17:46Z; FAQ https://docs.grok.com/developers/faq/security) | $2 / $0.50 cached / $6; Batch 20% off | FAQ: "never trains on your API inputs or outputs without your explicit permission"; 30-day retention. The enterprise terms page returned **HTTP 403 twice** (17:46Z and 17:50Z) | **Not selected** (no contract read) |

The candidate pairs, with the labeller set, at 5,500 in / 3,000 out per answer and 1,500 / 1,500 per summary:

| Pair | Labelling + checks | Mandatory evaluation total | With the $3.25 reserve | Verdict |
|---|---|---|---|---|
| **Carbon + Sol** (selected) | $4.36 | **$15.18** | $18.43 | fits; conditional B also fits ($19.38), C does not |
| Carbon + Astra | $8.37 | $19.19 | $22.44 | breaks Q-27 |

If output tokens run twice the assumption, Carbon + Sol reaches $18.23 mandatory, leaving $1.27 of reserve: the R6 re-run
would not be funded (operator question 3).
**Retrieved:** as listed
**Implication for the spec:** D5 (pair, judge and terms checks), D6 (budget). REQ-F3-16, -17, -18.

### F6 — A judge with specificity 0.90 cannot gate a 3% faithfulness rate on its raw flags

**Claim:** On a perfect product, a judge with specificity 0.90 flags about 10% of 275 served sentences (27), so the raw
Terra rate would fail the 3% gate even at zero real faults.
**Status:** VERIFIED (arithmetic on 14_D3 D6's own pass thresholds; not seen in practice).
**Evidence:** expected false flags = (1 − specificity) × 275: 27.5 at 0.90, 13.8 at 0.95, 5.5 at 0.98.
**Retrieved:** 2026-12-02T17:52Z (scratch calculation)
**Implication for the spec:** D5 gates on flags confirmed by both labellers, plus a miss rate from the calibration
slice. REQ-F3-15.

---

## 2. Decisions

### D1 — One worksheet configuration; phase B survives only as a labelled rejected alternative

**Decision:** The worksheet has one configuration: VM on demand (Q-26, Q-54), no Cloudflare (Q-61, `edge_usd_month` $0),
quotas 3 and 10 (Q-55), all documents reranked (Q-63), registry frozen at 426 rows (Q-51, no cost effect except
CC-NEWS volume). `--check` passes. The rejected VM options (CUDs; the e2-highmem-2 at $65.99) remain in §12.5 only,
marked rejected.

| Inputs changed | Values |
|---|---|
| Removed | `cloudflare_usd_month`, `usable_cache_16gb_gb`, `vm_e2hm2_res1y_usd_month`, `fairness_share` (renamed) |
| Added | `ask_daily` 3, `summary_daily` 10 (Q-55); `rerank_account_share` 0.25 (the old fairness number, now only `rerank_daily`, soft); `window_step_days` 5, `window_floor_days` 30, `hot_target_gb` 3.5; `capper_stop_ratio` 1.2; `edge_usd_month` 0 |
| Result | `output.md` regenerated; the "Phase B" columns are gone; §10.1 (uptake and pacing), the stop-case table in §9 and the egress-flood table are new; §12.1 sweeps the window |

**Alternatives rejected:** *phase B as a switch:* Q-54. *The 25% share in the quota formula:* Q-55.
**Why:** Q-43, Q-54, Q-55, Q-61, Q-63.
**Revisit when:** the operator re-rules Q-54 or Q-55, or 30-day usage replaces the design traffic (REQ-D2-07).

### D2 — The window ladder (Q-43)

**Decision:** Confirm the hot set on the VM; then C2's three levers; then shorten `window_days` in steps of 5 days
until the hot set is at most 3.5 GB; below 30 days ask the operator. 90 days holds until the 4.0 GB trigger. The VM
never changes.
**Alternatives rejected:** *a 16 GB VM* (Q-43; $0 of LLM line on demand, output.md §12.5); *shorten before the levers*
(wastes window that the 1,864 B levers recover; Q-43's question names the levers first).
**Why:** F3, Q-43. `window_days` is configuration. Migration 0001 (F2) owns the columns; 06_C1's stored
`window_expires_at` is window date + 90 days, so a shorter window must be a read-time predicate, not that stored value.
**Revisit when:** 22,500 docs a day or a post-lever hot set above 4.0 GB.

### D3 — Voyage, not the LLM line, yields to volume

**Decision:** `llm_month` stays $20 (Q-54) and `voyage_month` stays $11 at any volume. If Voyage demand exceeds its
cap, rerank stops for the day before anything else (REQ-D2-03 order), and `rerank-skipped` is served.
**Alternatives rejected:** *let the worksheet rule lower `llm_month`* (it would, to $15, at 16,667 docs a day): Q-54
rules the line. *Raise `voyage_month`* (it uses headroom that the 120% capper case needs).
**Why:** F3. Rerank is the degradable part of search (Q-50's `rerank-skipped` path already exists).
**Revisit when:** rerank share served drops below 90% for a week.

### D4 — Search relevance: Opus 5.5 at xhigh is the reference labeller; Luna stays the bulk judge

**Decision:**

| Aspect | Rule |
|---|---|
| Where it runs | Claude Code sessions on the build machine, in the operator's account (F4). `es-eval export` writes packet files (10 documents, randomised order, the judge view of 14_D3 D4, no run, rank, score or judge label); `es-eval import` reads schema-valid JSON. One fresh session per packet; model and effort recorded from the session output; transcripts deleted afterwards; stored text under the 97-day rule (Q-57). |
| What it labels | (1) review of drafted GS-T queries (accept, edit, reject); (2) 720 pairs = 40 GS-T queries (a seeded random sample of the 96 non-reserve queries, stratified by style) × about 18 documents: the union of the top 10 of the fused and reranked runs plus pool tail; (3) 80 pairs retested in a fresh session at least a day later; (4) 24 GS-U queries confirmed jointly with Luna (an item stands only when both find no grade-2+ document; a disagreeing item is replaced, with no operator time). |
| Not labelled | The bulk pool (9,100 judgments stay Luna). The answer sets GA, GA-U, GA-N, GA-X and GSum: their drafts are reviewed by Gemini Carbon, not Opus, because Opus is the product's own Answer model (14_D3 D2's reason, applied to review). GA-U needs both Answer labellers to agree. |
| Denied documents | `ai_input = deny` is unjudged and removed by condensed lists (share 0.8% (08_C3), so about 0.08 documents a top 10; `judged@10` ≥ 0.95 still holds). No Opus session sees their text (Q-34). |

**Reporting (required wording: "model-labelled, not human-validated"):**

| Number | Meaning | Must hold before Luna's labels count |
|---|---|---|
| Luna against Opus: binary κ (grade ≥ 2) | inter-model agreement, **not** accuracy | κ ≥ 0.60; 90% query-cluster bootstrap lower bound ≥ 0.45 |
| Luna against Opus: quadratic-weighted κ; mean grade bias | same | ≥ 0.65; within ±0.25 |
| Opus retest κ | stability of the reference | ≥ 0.70; Luna's κ no more than 0.10 below it |
| Luna repeat agreement | judge stability | ≥ 0.90 |
| Effect of reference size | the CI half-width is reported, with the cluster design effect (assumed ICC 0.10: design effect 2.7; effective n 267 of 720; standard error of κ ≈ 0.05, against 0.08 for 14_D3's 200 pairs under the same assumptions) | stated |

If Luna fails: Opus labels the gate-deciding unions in sessions (144 packets for the 96 non-reserve queries, 180 with
R6's reserve; $0), and Luna keeps only the tuning pools. If the Opus reference is unstable (retest κ < 0.70), the gate
is void and the operator is asked. 14_D3's fallback A ($3.6 of Terra) is no longer used.

**Promotion gate (rerank), amended:** Δ̂ = mean Δ over the N gate queries (Luna labels; N = 96 at M3, 120 at R6 with the
reserve) + mean over the m = 40 reference queries of (Opus Δ − Luna Δ), both computed on the same documents; variance = var(Luna Δ)/N + var(diff)/m. Ships on
at Δ̂ ≥ +0.03 with a one-sided 95% lower bound > 0. If sd(diff), read from the first 40 queries **before Δ̂ is
computed**, exceeds 0.06, the slice grows to m = 96 (a spread rule, so there is no optional stopping).

| sd(Opus Δ − Luna Δ), assumed | SE at m = 40 / 96 (N = 96, σ 0.12) | Power, true Δ = 0.03, bound > 0 | Passes both rules at true Δ = 0.05 |
|---|---|---|---|
| 0.05 | 0.0146 / 0.0133 | 0.66 / 0.73 | 0.91 / 0.93 |
| 0.08 | 0.0176 / 0.0147 | 0.52 / 0.65 | 0.87 / 0.91 |
| 0.12 | 0.0226 / 0.0173 | 0.38 / 0.53 | 0.72 / 0.88 |

The uncorrected Luna-only test on 96 queries has power 0.79 at 0.03: the correction costs power, and the report prints
both. 14_D3 D7's +0.03 and slice rules stay.
**Alternatives rejected:** *Opus on all 910 packets:* $82 by API, or a multi-day run for labels no gate reads. *A human
sanity slice:* Q-56. *Luna uncalibrated:* nothing measured.
**Why:** Q-56, F4, A3 F11 (wording alone moved judge κ 0.20 to 0.64, so agreement alone is not trust).
**Revisit when:** a Luna or Opus version change, or a calibration failure.

### D5 — Answer labels: Gemini 4 Carbon and GPT-6.2 Sol, independently; Terra is the judge

**Decision:**

| Aspect | Rule |
|---|---|
| Labellers | `gemini-4-carbon` and `gpt-6.2-sol` (Batch, highest reasoning level that each accepts), each with its own prompt, randomised order and no access to the other's labels, the judge's labels, the answering model or the run. Reference = the 24 answers (about 130 sentences), 15 summaries (about 45) and 40 perturbations whose truth is known; competence check: each labeller catches ≥ 36 of 40 perturbations or the run stops for the operator. |
| Agreement | Same 4-way sentence label (supported, partial, unsupported, contradicted) and same citation verdict. Otherwise the **operator settles it** (a one-key screen showing both labels and the passage). A sentence still unsettled counts as unsupported in gates and is excluded from judge calibration. Report: raw agreement, κ and AC1 (the 95% supported prevalence makes κ unstable), per label and per citation. |
| Disagreement estimate | About 332 judgeable units (175 sentences, about 96 citation verdicts that can disagree separately, 45 gate-confirmation sentences, 16 GA-U items). At an assumed 12% disagreement: **40 units × 60 s ≈ 40 minutes** (17 at 5%, 83 at 25%), against 295 minutes before. |
| Judge | `gpt-6.1-terra` (Q-37). It is a different model from both labellers but the same vendor as Sol, so **report Terra's agreement with Carbon separately from its agreement with Sol**; a Terra–Sol agreement more than 0.05 above Terra–Carbon is reported as shared-vendor bias. Perturbation sensitivity does not depend on either labeller. |
| Judge calibration | Sensitivity ≥ 0.80 on consensus-unsupported plus perturbations; specificity ≥ 0.90 on consensus-supported sentences; citation agreement ≥ 0.85; per-label results. One-sided 95% half-widths at n ≈ 207 negatives and 168 positives: 0.046 and 0.038, reported; the gate uses the point estimates (pre-registered) and the bounds are shown. |
| Gate estimator | Terra screens all served sentences; both labellers label every flag; the gate rate = confirmed flags ÷ served sentences + miss rate (calibration slice) × unflagged share (F6). 3% / 0.5% / 1% thresholds of 14_D3 D8 unchanged; intervals reported. |

**Alternatives rejected:** *One labeller with the operator re-reading all:* 295 minutes (Q-56). *Two labellers from the
same vendor:* not two vendors (Q-56). *Astra:* breaks the budget (F5). *xAI:* contract unread (F5). *A Claude
labeller:* it writes the answers. *Raw Terra rate:* F6.
**Why:** Q-56, Q-64, Q-37, F5, F6.
**Revisit when:** either vendor's terms change (checked at each evaluation release), or a labeller fails the competence
check.

### D6 — The evaluation budget: $15.2 mandatory, $18.4 with the held reserve

**Decision:** D13's table is re-derived (D13's lines in italics are unchanged):

| # | Line | USD |
|---|---|---|
| *1, 2, 4–9* | 14_D3's mandatory lines: drafting 0.09, pools 0.68, Terra calibration 2.49, Terra runs 1.52, Claude pilot 0.51, R1 1.86, R2 + R3 1.39, R6 2.05 | *10.59* |
| 3 | Luna calibration: 1,520 judgments (was 800) | 0.23 |
| 10 | Opus 5.5: reference, retest, GS-U, draft review, in agent sessions (F4) | **0** |
| 11 | Answer calibration labels, Batch: Carbon 1.25; Sol 0.63 | 1.88 |
| 12 | Perturbation competence check, Batch: Carbon 0.48, Sol 0.24 | 0.72 |
| 13 | Confirmation of judge flags at GATE-G2 and R6 (about 45 sentences): Carbon 0.54, Sol 0.27 | 0.81 |
| 14 | Draft review of GA sets: Carbon 0.35 | 0.35 |
| 15 | GA-U confirmation (both labellers): Carbon 0.40, Sol 0.20 | 0.60 |
| | **Mandatory subtotal** | **15.18** |
| | Held reserve (one prompt iteration and one R6 re-run) | 3.25 |
| | **Planned** | **18.43** (stop rule: ledger + estimate + reserve ≤ $19.50) |
| B | Conditional: effort `medium` on 30 dev Asks | 0.95 (fits: 19.38) |
| C | Conditional: 8,000-token pack | 0.90 (does not fit with B: 20.28) |

- Cut order if estimates run high: C, then B, then a smaller perturbation check (line 12), then the held reserve. At
  twice the assumed output tokens mandatory is $18.23, and the reserve falls to $1.27 (F5).
- Lines 6–9 (the Claude calls, $5.81) count inside $20, as 14_D3 reads Q-27.
- The Opus labelling is not billed to Q-27. If the operator's plan cannot run it, D4's API-only minimum ($2.16 by Batch,
  200 pairs) replaces line 10: mandatory becomes $17.34 and the reserve falls to $2.16 (operator question 2).

**Alternatives rejected:** *Astra for "most capable":* breaks the budget (operator question 4). *Skip the perturbation
check:* the only evidence that a labeller can see a fault.
**Why:** F4, F5, Q-27, Q-56.
**Revisit when:** actual tokens in the pilot exceed the assumption by 50%.

### D7 — E1 gates, HUMAN rows and cadence, amended

**Decision:**

| E1 item | Change |
|---|---|
| M1 exit (4) | "…the relevance judge is calibrated **against the Opus reference**, or Opus labels the gate unions (REQ-F3-11)…" |
| GATE-G1 | κ ≥ 0.60 **against the Opus reference** with a 90% bound ≥ 0.45; Opus retest κ ≥ 0.70 (else the reference is void and the operator is asked); Luna fails → Opus labels the gate unions (D4). Everything else unchanged. |
| GATE-G2 | Judge sensitivity ≥ 0.80 and specificity ≥ 0.90 **against the two-labeller consensus and the perturbations**; faithfulness 3% / 0.5% and named persons 1% **by the confirmed-flag estimator** (D5); rerank rule **corrected Δ̂** (D4). |
| GATE-G3 | R6 by the same estimator; "Budgets equal phase A" → "budgets equal `output.md` §9: `llm_month` $20, `voyage_month` $11, `variable_month` $31, workspace limit $22, GCP budget $64 and stop $76.80". |
| H4 | *Answer-labelling and judge keys:* OpenAI (judge, Sol) and Gemini (Carbon, billed project), both in the local environment file only; each vendor's terms re-read, and the pass recorded, before M1.9. Ticket also records `store: false`, the batch-delete rule and no Contributor tier (REQ-F3-16). Blocks M1.9; GATE-G1. |
| H5 | *Opus reference labelling (agent sessions):* the account's model-improvement setting is off (or the account is Team/Enterprise) and no API key is in the environment; the sessions run in M1.9 ($0 API, operator present to start them). Replaces "labelling sitting 1". Operator time about 10 min (was 2.75 h). |
| H6 | Unchanged: evaluation Anthropic key (Claude pilot and R1–R6). |
| H7 | *Answer labels:* operator settles about 40 disagreements (17–83) in M3.9, about 40 minutes (was 2.2 h). |
| H11, H16 | H11: "(workspace limit $22, REQ-F3-07)", no phase wording. H16: **void** (Q-54: never commit). |
| M1.9, M3.9 | Replace "sitting 1/2" with the H5 and H7 steps above. M4b.5 (outlet candidate report) is void (Q-51). |
| D15 "Hot set" row | "Levers (to about 2.15 M), then shorten the window (D2)" replaces the e2-highmem-2 text. |
| D17 "Phase B quotas" row; §5 items 8, 10 | **Void** (row). Item 8 reads H4–H7 as here; item 10 is settled by Q-55 (3 and 10). Item 7 is unchanged. |

**Alternatives rejected:** *keep the 2 h sittings as a fallback:* Q-56.
**Why:** Q-56, F6. **Revisit when:** Q-58's thresholds change at ratification (none changes a threshold without the operator).

---

## 3. Affected requirements (keep / amend / void)

Every id not named here is keep. Text in quotes is the amended requirement where the change is more than a number.

| Id | Disposition | Note |
|---|---|---|
| REQ-D2-01, -03, -07, -08, -10, -11, -12, -14 | keep | |
| REQ-D2-02 | amend | "`llm_month` $20, `voyage_month` $11, `variable_month` $31; one configuration, no phase key." Test: config equals `output.md` §9. |
| REQ-D2-04 | keep | 250 soft `rerank_daily` (now `rerank_account_share`), M3 (15_E1 D2). Not a fairness share. |
| REQ-D2-05 | amend | "Ask 3 and summary 10 a day (Q-55); other values unchanged." The "changing `llm_month` re-runs the worksheet rule" test is void. |
| REQ-D2-06 | amend | "$64 budget, capper at $76.80, workspace limit $22"; "phase B" text void. |
| REQ-D2-09 | amend | "Confirm on the VM, then C2's levers, then shorten the window (REQ-F3-04); never a larger VM or a CUD." |
| REQ-D2-13 | **void** | Q-54. |
| 13_D2 D7 (phase B), D8 (25% rule), D10 text, open questions 1–3 | void / closed | Q-54, Q-55. |
| REQ-C4-19 | amend | 3 and 10 are the ruling (Q-55), not working values; REQ-C4-20 to -22 keep. |
| REQ-B1-34, 04_B1 §9 and examples | amend | `ask_daily` 5 → 3, `summary_daily` 20 → 10, in the table and every example. |
| REQ-B2-30, REQ-C1-12, -13, REQ-C1-08 | amend | "The window is configuration (`window_days`, default 90); tests run at 90 and at 60; a document at window + 1 day is unreadable on every path; physical deletion follows within 7 days." F2 must not store a fixed 90-day expiry. |
| REQ-C1-28, -29 | amend (-28), keep (-29) | "Uses `worksheet.py` with the ladder; rule hot set ≤ 4.0 GB." |
| 06_C1 `window_expires_at`, 04_B1 `freshness`/`window-clamped` (04_B1 l.395), 07_C2 window predicates, 11_C6 legal-page "90-day window" text | amend | Render the configured `window_days`; no literal 90 in SQL or text. |
| REQ-D1-34, REQ-D1-02, REQ-D1-03 | keep | $64 and 120% unchanged (Q-46); capper's 1.0 file feeds REQ-F3-06. |
| REQ-C2-28 | keep | Gate statistic: REQ-D3-13 as amended. |
| REQ-C5-06 | amend | θ's 100 judged matches are Luna labels under D4's calibration, reported "model-labelled, not human-validated"; the threshold stays. |
| REQ-C3-06, REQ-A2-08 | **void** (Q-51) | Seam M4b.5 leaves the build; no cost line changes. |
| REQ-B2-11 | **void** (Q-63) | |
| REQ-A3-26 | amend | "…only after the calibration of D4/D5 against a model-labelled reference (Q-56)"; the human-equivalence test is void. |
| REQ-D3-02 | amend | "97 days per copy **from fetch**" (Q-57); transcripts and labelling text included. |
| REQ-D3-03 | amend | GS-T drafts reviewed by Opus, GA drafts by Gemini Carbon; GA-N (4) drafted by Luna and reviewed by Carbon. Operator review void. |
| REQ-D3-04 | amend | "`labeler` ∈ {`judge:<model>@<prompt>`, `reference:claude-opus-5.5-xhigh@<prompt>`, `consensus:<a>+<b>`, `operator` (settlement only)}; files with model labels carry the banner." |
| REQ-D3-06 | amend | "Denied documents are unjudged and removed by condensed lists." Operator grading of denied documents void. |
| REQ-D3-07 | amend | "Luna for relevance and drafting, Terra for faithfulness, Carbon and Sol for Answer reference labels; OpenAI with `store: false`, Gemini on a billed project; strict schemas; Batch files deleted; returned model strings recorded." |
| REQ-D3-08 | amend | "The `openai` and `google-genai` SDKs…" (REQ-F3-17). |
| REQ-D3-09 | amend | "Judges, labellers **and Opus sessions** receive only authored items, Claude outputs, `llm_eligible_documents` text at the watermark, and headline plus teaser of teaser-only documents; never user data (Q-64)." |
| REQ-D3-26 | amend | "…with D6's lines and cut order; keys for OpenAI, Gemini and Anthropic separate from the product's" (REQ-F3-18). |
| REQ-D3-10 | amend | "Luna passes D4's calibration **against the Opus reference**; failure → Opus labels the gate unions (REQ-F3-11), not fallback A." |
| REQ-D3-11 | amend | "Consensus labels (about 175 sentences, two vendors) plus ~200 perturbations; operator settles only disagreements." |
| REQ-D3-12 | amend | "A judge change re-runs calibration against the stored reference labels"; no operator time. |
| REQ-D3-13 | amend | Rerank on only at corrected Δ̂ (D4). |
| REQ-D3-17, -18, -23, -24 | keep | D8's faithfulness rows read through REQ-F3-15. |
| REQ-D3-30 | amend | Reports add the banner, the labeller agreement figures and the uncorrected next to the corrected Δ. |
| REQ-D3-27 | amend | Operator spot check of 30 → Opus session spot check of 30 (about 3 packets), post-launch. |
| REQ-D3-28 | amend | B2 D9/D11 amendments include Google and the Anthropic session path (REQ-F3-20). |
| REQ-D3-29, -05, -14, -15, -16, -19, -20, -21, -22, -25, -01 | keep | |
| 14_D3 D6 table, D13 table | superseded by D4–D6 here | |
| REQ-E1-01, -20, -22 | keep | |
| REQ-E1-11 | amend | H16 void; H4, H5, H7 as in D7 (F1 settles H9, H10, H15). |
| REQ-E1-12 | amend | The gates carry D12 **as amended by D7**. |
| 12_D1 D4 (Q-26 CUD numbers), HP-12 | void as build inputs | Historical; worksheet keeps them as labelled rejected alternatives. |
| RK-D2-1, -2 | amend | -1: levers, then window; -2: "at 3 Asks and 10 summaries, ~2.4 full accounts a day". |

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-F3-01 | MUST | M3 | Budgets use one configuration: `llm_month` $20, `voyage_month` $11, `variable_month` $31, `llm_day` and `voyage_day` paced at 1.5 × remaining ÷ days left; no phase key exists. | Config test equals `output.md` §9; a grep finds no `phase` key in `config/`. |
| REQ-F3-02 | MUST | M3 | `config/quotas.toml` holds Ask 3 and summaries 10 a day per account, and the other §11 quotas unchanged. | Config test equals `output.md` §11; 04_B1's examples show 3 and 10. |
| REQ-F3-03 | MUST | M1 | The window is one configuration value `window_days` (default 90, 30–90), read once per request by a single function; every read path, the similar list, monitors and the summaries cache use it; deletion runs within 7 days after expiry; 0001 stores no fixed 90-day expiry. | Fixture at `window_days` 60: documents at 59 readable, at 61 unreadable on EP-01 to EP-06 and monitors, deleted by day 67; a grep of migrations for a literal 90-day expiry is empty. |
| REQ-F3-04 | SHOULD | M4c | Runbook RB-8 carries D2's ladder (confirm, levers, 5-day steps to ≤ 3.5 GB, ask below 30 days) with the REQ-D2-08 metric as the trigger. | A tabletop run on a synthetic hot-set reading 4.1 GB lowers `window_days` from 90 to the output.md value. |
| REQ-F3-05 | MUST | M3 | When Voyage demand exceeds `voyage_month`, rerank degrades first and `llm_month` is never lowered by volume (D3). | Budget-clock fixture at 2× rerank traffic: rerank-skipped, LLM budget unchanged. |
| REQ-F3-06 | MUST | M4c | If operator question 1 is answered as recommended: when the control file reads ≥ 1.0 of the GCP budget, `variable_month` becomes min($31, $100 − $0.27 − 1.2 × budget) for the rest of the month ($22.93 at $64), never below what is already spent. | Unit test with a fake control file at 0.9, 1.0 and 1.2; a spent value above the cut is not clawed back. |
| REQ-F3-07 | MUST | M4c | GCP budget amount $64, capper stop $76.80, Anthropic workspace limit $22 (Q-46, Q-54). | IaC test; deploy checklist row. |
| REQ-F3-08 | MUST | M0 | Labeller vocabulary as in REQ-D3-04 (amended); every report using model labels prints "model-labelled, not human-validated" and names labellers and versions. | Schema test; banner test. |
| REQ-F3-09 | MUST | M1 | Opus 5.5 reference labelling runs per D4: packets without rank, run or judge data; one fresh session per packet; `--effort xhigh`; the model string and effort recorded; transcripts deleted; results imported by schema. | A packet-leak test (no run or rank fields); a run record holds model, effort and packet hash for every packet. |
| REQ-F3-10 | MUST | M1 | Luna passes D4's calibration before its labels count; agreement figures (κ, QWK, bias, retest, per tag, bootstrap bounds) are in the report as inter-model agreement. | Committed calibration report with each threshold. |
| REQ-F3-11 | MUST | M1 | If Luna fails, the gate-deciding unions (144 packets, 180 with the reserve) are labelled by Opus in sessions, and Luna labels no gate input. | A failed calibration fixture switches the path. |
| REQ-F3-12 | MUST | M3 | REQ-D3-13's rerank gate uses the corrected Δ̂ and its variance formula (D4); the slice grows to 96 queries only by D4's spread rule, decided before Δ̂ is computed. | Formula unit test against a recorded fixture; the report prints uncorrected and corrected Δ. |
| REQ-F3-13 | MUST | M3 | Answer labels are produced by two vendors independently (D5), blind to each other, the judge and the source model; only disagreements go to the operator; the settlement screen shows both labels and records the time per item. | Payload test: a request to one labeller never contains the other's output; the settlement file shows both. |
| REQ-F3-14 | MUST | M3 | The judge (Terra) is neither labeller; Terra–Carbon and Terra–Sol agreement are reported separately, and a Terra–Sol lead above 0.05 is flagged. | Report-schema test. |
| REQ-F3-15 | MUST | M3 | Faithfulness gates use confirmed flags: every judge flag is labelled by both labellers (disagreements settled by the operator), and the miss rate from calibration is added; the raw Terra rate is reported but never gates. | Estimator unit test; GATE-G2 readout prints both. |
| REQ-F3-16 | MUST | M1 | Vendor rules: Gemini calls only `gemini-4-carbon` on a billed project (no free-tier or Contributor call can succeed), OpenAI with `store: false`, only AI-eligible text, no user data; each vendor's training statement and prices are re-read and recorded before each evaluation release; a vendor without a recorded pass is not called. | Payload audit with a deny canary and a user-data canary; a test refuses an unrecorded vendor. |
| REQ-F3-17 | MUST | M0 | `openai` and `google-genai` are importable only under `eval/`; the product image, CI, Secret Manager and the VM hold neither SDK nor key (amends REQ-D3-08). | Import lint; image test. |
| REQ-F3-18 | MUST | M3 | The evaluation ledger carries the lines of D6, and the stop rule and cut order of D6 hold (amends REQ-D3-26). | Boundary test at $19.50 with the new lines; a projected-cost refusal test. |
| REQ-F3-19 | MUST | M1 | Opus sessions run on an account whose terms do not train (commercial, or the model-improvement setting off), with no API key in the environment; the marker file records date and setting (H5). | Marker present before the first packet; a check that the environment has no Anthropic key. |
| REQ-F3-20 | MUST | spec | The synthesis amends B2 D9 and D11: OpenAI (Sol and judge), Google Gemini API and the Anthropic session path as evaluation-only recipients of AI-eligible text, with retention (Gemini 55 days, OpenAI up to 30 days, Claude 30 days), no training, Batch files deleted, and session transcripts deleted. | The B2 Part shows the table. |
| REQ-F3-21 | MUST | spec | The synthesis applies D7's E1 amendments: H4–H7 text, H16 void, gates G1–G3. | The E1 Part shows them. |

## Open questions

1. **(operator)** The capper's 120% stop (Q-46) plus every software cap and the fixed lines totals **$108.07**, over
   $100; without Cloudflare the trigger (egress) is more likely. Options: **(a) recommended**: keep $64 / $76.80 and cut
   `variable_month` to $22.93 when the budget feed reads 100% (REQ-F3-06), leaving a residual only if more than $22.93 was
   already spent; (b) strict: budget $57, stop $68.40, month ≤ $99.67 (alert on day ~27 every normal month; $4.90 of GCP
   slack); (c) accept the tail. Only (b) makes $100 literal.
2. **(operator)** Opus labelling runs as agent sessions at $0 API cost. Which account plan is it on, and is its
   model-improvement setting off (or the account Team/Enterprise)? Recommendation: run it in the sessions with the
   setting off; if the plan cannot, use API Batch with subscriber credits if available, or the $2.16 API-only minimum.
   The "ordinary individual use" wording (F4) applies: the operator starts the packet runs, in small sessions.
3. **(operator)** The reserve and the two labellers' estimate leave no slack for a 2× token overrun (reserve would be
   $1.27). Recommendation: accept, with the cut order of D6.
4. **(operator)** "Two frontier models" (Q-56): Sol is OpenAI's price-performance model, not its most capable (Astra);
   Astra does not fit under $20. Recommendation: Sol; the alternative is Astra with B and C dropped and the
   reserve cut to $0.31, which funds no R6 re-run.
5. **(operator, only if triggered)** If the ladder would take the window below 30 days, the operator chooses what gives
   way (Q-43 is not reopened here).
6. **(coordinator, F2)** Migration 0001 must store no fixed 90-day expiry (REQ-F3-03), or add the read-time predicate
   from `window_days`.
7. **(coordinator)** The "Claude calls inside Q-27" reading (14_D3 open question 3) is unchanged: $5.81 of the $15.2
   mandatory. If Q-27 covers judging only, $5.81 becomes free room and Astra fits.

## Register deltas

- **Glossary:** *reference labeller* (Opus 5.5 at xhigh, in an agent session); *consensus label* (both Answer labellers
  agree); *settlement* (operator decides only a disagreement); *confirmed flag* (a judge flag both labellers uphold);
  *effective window* (`window_days` in force); *rerank share* (`rerank_account_share`).
- **Risks:** RK-F3-1 the Opus reference is a model's judgment (reported as such; no human check of relevance); RK-F3-2
  Terra and Sol share a vendor (REQ-F3-14); RK-F3-3 the capper stop exceeds $100 (REQ-F3-06, question 1); RK-F3-4
  subscription terms for batch labelling (question 2); RK-F3-5 2× output tokens leave the reserve at $1.27.
- **Sources:** the vendor pages of F4 and F5; xAI's enterprise terms are INACCESSIBLE (HTTP 403).
