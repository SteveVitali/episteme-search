# eval/ — the evaluation package (`es_eval`)

Evaluation of search and answers (spec Part 10). It is not part of the product: the product image holds neither
`eval/` nor the `openai` SDK, which sits in the `eval` extra and is importable only here (Part 10 §10.15; Part 11
§11.3). Google is not called, and its SDK is in no dependency set (Q-104).

## Where evaluation runs

**S1 and every evaluation run on the build machine, with keys from the operator's local environment file**
(Part 11 §11.4.6; REQ-E1-20). The OpenAI, Anthropic and Voyage evaluation keys (`ES_EVAL_OPENAI_API_KEY`,
`ES_EVAL_ANTHROPIC_API_KEY`, `ES_EVAL_VOYAGE_API_KEY`; `es_eval.keys`) live in that file
only, apart from the product's keys, with one waiver: the operator gave production the Anthropic and Voyage keys
evaluation already used, so the Anthropic key is shared (GATE DECISIONS 2026-12-24T04:17:36Z and 2026-12-30T07:46:22Z;
§10.15 as amended by Q-112), and that key is also in Secret Manager and on the VM as the product's Anthropic secret.
Evaluation still reads it only from the local file, never from the product's secret. No workflow
uses a cloud credential before M4c, and the `test` job never does: the lint row `cloud-credentials`
(`tests/lint/workflows.py`) fails a workflow that does. CI runs evaluation's tier 1 only, offline, on fakes.

## Before any paid call

A judge, labeler or drafter is reached only through `es_eval.judges.open_session`, which refuses, in this order and
before any client is built:

1. a vendor or model without a recorded `pass` in `vendor_passes.toml` (`es_eval.vendors`; Part 10 §10.15). The
   operator records each verdict after re-reading the vendor's terms and prices (OpenAI's at HUMAN-H4; Astra's,
   recorded `pending`, at HUMAN-H6; again before each evaluation release); a verdict nobody gave reads `pending`.
   Google and xAI are never called, whatever the record says;
2. a judge or labeler whose fingerprint (role, requested and returned model strings, prompt version and text digest,
   effort) has no passing calibration in `calibration.jsonl` (`es_eval.fingerprint`; §10.8 "Change of judge", §10.14
   "Re-run triggers"). A call answered by another model string invalidates the record and stops the run;
3. a run whose worst-case estimate takes the ledger past the stop rule: ledger + estimate + held reserve > the stop
   figure, `spend.CAP_USD` (`es_eval.spend`; §10.14).

Requests carry strict JSON schemas, judge effort `low`, `store: false`; Batch files are deleted after
download, and a run that cannot delete them fails. Every answered call appends its row to `ledger.jsonl` with the
requested and returned model strings. A session sends only the calls it planned, in the mode it planned (Batch or
not), and stops after a call that passes its planned tokens.

## What a vendor may receive

Only authored items, Claude outputs, `llm_eligible_documents` text at the evaluation watermark, and, for relevance
judging only, the headline and teaser of teaser-only documents with `ai_input = allow`. Never text of a denied
document, query logs, account data, keys or any user data (Part 02 §2.10; §10.15 "Inputs"). `es_eval.audit` reads
documents only through those views and seals what it read; clients send only audited payloads.

## No article text in git

Nothing here holds article text, headlines or HTML (lint row `eval-text`; I-6). Text that evaluation re-materializes
lives outside the repository in the 97-day store (`es_eval.store`; §10.6).

## `eval-replay` in CI (M1.10)

The `eval-replay` workflow (spec Part 10 §10.12) replays the CI slice of `eval/fixtures/ci/` with no key and no paid
call. `make eval-replay-materialize` reads the slice's records from Common Crawl into the copy cache outside the
repository (`ES_CCNEWS_CONTACT_URL` set; the job's one network step). `make eval-replay-measure` then ingests them
with FakeVoyage in strict replay, runs two passes and compares them with `baseline.json` and `plans.json`, with egress
blocked. A deliberate ranking change rewrites both in its own pull request:
`make eval-replay-measure ARGS="--write-baseline --reason '<why>, see eval/reports/<snapshot report>'"`.

The same step replays the recorded Asks (`es_eval.askreplay`; M3.8, ADR-054). Each reply in `eval/fixtures/ci/asks.jsonl`
goes through the current gate, and the verdicts must equal `ask_verdicts.json`. That file also holds k, the gate rules
version and the cue list's hash, so a change of any of them fails until the file is rewritten in the same pull request:
`make eval-replay-measure ARGS="--write-verdicts --reason '<why>'"`. M3.9 records the replies, at most 30. Until then only
the rules are compared. A reply that copies a passage is never recorded.

## The answer side (M3.8)

| module | what it does |
|---|---|
| `answerrun` | `run.json`; the estimate and the cut order; the one way to Claude; product turns, streamed or by Batch; ledger rows |
| `answerchecks` | checks 1, 2, 4 and 6 on every unit, each beside a second implementation; the name check; the counted measures |
| `labels` | blind requests to Sol and Astra; competence; agreement; the settlement screen; the consensus |
| `judgecal` | the perturbations; the judge's calibration |
| `flags` | the confirmed-flag estimator, the gates that read it, the table the operator signs from |
| `answerreport` | the report's schema and its scan for article text; the one writer of a report |
| `answerpass` | what M3.9's pass 1 may cost, step by step, against the stop rule (ADR-055); `within` holds the pass to its go |
| `answerset` | GA, GA-N, GA-U, GA-X and GSum: the draws, the review groups, GA-U's rule, the freeze (ADR-056) |
| `adversarial` | GA-X's six authored items and their synthetic documents |
| `passone` | M3.9's pass 1 as resumable steps (`answers plan` to `answers report`) |

Claude is reached only through `es.llm.evaluation`, which no module outside `eval/` may import (lint row
`evaluation-entry`). `answerrun.connect` checks, in this order, that the database is an evaluation database, that the run
fits the stop rule, and that the evaluation key is there. Every call is reserved in that database's budget rows.

Answers, label packets and settlements hold article text or stand beside it. They stay outside git, and the tools refuse a
directory inside a working tree. The operator settles disagreements with `make es-eval ARGS="settle --dir <directory>"`: one
key an item, and a stopped sitting goes on where it ended.

Before pass 1 of M3.9 spends anything, `make es-eval ARGS="answers estimate"` prints its steps, what each is expected to
cost and what it can cost at most, and the stop rule's answer. It needs no key. The operator's go is given on that print.

The pass itself is `answers plan`, `draft`, `review`, `confirm`, `freeze`, `pin`, `pilot`, `rest`, `label`, `competence`,
`packets` and `report`, in that order. Each step keeps its files under `--work`, outside git, and asks only for what is
missing, so a stopped step is started again. `--limit` sends the first items of a paid step, to see their usage first.
Each paid step is refused once the pass could cost more than the operator's go.

Run the commands with `make es-eval ARGS="…"`.

## On the VM, and the re-run triggers (M4c.9)

Part 10 §10.14's **re-run triggers** table says what runs again after a change: a Claude model or `prompt_version`
change re-runs GA and GSum; a Voyage model or `space_id` change re-embeds S1 and re-runs the search sets and θ; a judge
or labeler model string change re-runs calibration; a k or `extraction_vid` change re-runs the replay and the affected
sets; a Postgres major (RB-9) re-runs the search replay on the drill VM; the Episteme switch-on needs S2 and a new
golden set. §10.13's benchmark runs before opening and again after RB-9, a VM shape change or a pgvector upgrade, and
quarterly (REQ-D3-25). The commands M4c.9 adds for them (ADR-081):

| command | where | what it writes |
|---|---|---|
| `es-eval bench queries` | the build machine (reads S1) | the query file, **outside git** (GS-K's queries come from S1's headlines) |
| `es-eval bench run --rerank off` | es-vm, an API client with `ES_EVAL_BENCH_KEY` only | `eval/reports/bench-<date>.json` (`es-bench/1`): rows per mode, cache state and concurrency, the legs, Voyage, the 30 Asks, the graduation flags |
| `es-eval cpu-bench` | a checkout on the build machine, then one on es-vm with the first output as `--reference` | worksheet rows (`fixture_cpu_per_file_s`, `fixture_cpu_per_allowlisted_ms`, and `vm_cpu_factor` on the VM) for `docs/design/capacity/assumptions.csv` |
| `es-eval replay compare-major` | the drill VM (RB-9 step 2) | `eval/reports/pg-major-replay-<date>.json`: ≥ 99% identical ranked ids, nDCG@10 within 0.005 |
| `es-eval rho-prod prepare` | the build machine (reads S1 and M1.9's query-vector cache; no Voyage call) | the query vectors and the relevant documents' `url_key_hash` values, **outside git** (0600) |
| `es-eval rho-prod run` | the build machine, reading es-vm by R-1 (ADR-092: `es_api`, read only, one core, bounded) | the two legs' ranked `url_key` lists and R-1's record, **outside git** |
| `es-eval rho-prod rescore` | the build machine | `eval/reports/rho-prod-<date>.json` (+ `.md`): rho at the shipped C on production's corpus (§10.9; GATE-G3 row 5) |

`bench run` refuses an environment file that holds a vendor key under any name, and a deployment that reranks:
EP-01 has no per-request rerank switch, so §10.13's reranked pass is not run while `rerank_enabled` is off and its rows
read `not_run`. Since M4c.7c the shipped setting is on (REQ-C2-28; ADR-097), so `bench run` refuses the deployment that
ships it until §10.13's plan for a reranking deployment is settled (ADR-081). The plan change for the benchmark account (`free` to `bench` and
back) is `es-admin account plan` (Part 08 §8.12; M4c.10c).

**`client-ip-lost` pages during the loopback leg, and that is expected.** `bench run`'s loopback leg calls the api
directly on `es_edge` (server time without the proxy), so no request of that leg carries a global client address and
the api logs `ALERT client-ip-lost` for each one (Part 09 §9.6 item 3; about 10,400 lines an hour in 2026-12-31's run).
The bridge turns them into `ops.alert` lines and A2 sends its email. The operator accepts that page for the length of a
§10.13 run and reads it against the run's window; the alert is not quieted for it (D-M4c.7-5, the operator's choice
recorded in M4c.7a). Any `client-ip-lost` outside the run's window is a real page (a broken trust setting). None of these runs in CI; their
tests run on fixtures (`tests/unit/test_vmbench.py`, `tests/db/test_vmbench_stack.py`, `tests/pipeline/test_cpubench.py`).
