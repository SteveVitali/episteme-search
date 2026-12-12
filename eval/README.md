# eval/ — the evaluation package (`es_eval`)

Evaluation of search and answers (spec Part 10). It is not part of the product: the product image holds neither
`eval/` nor the `openai` SDK, which sits in the `eval` extra and is importable only here (Part 10 §10.15; Part 11
§11.3). Google is not called, and its SDK is in no dependency set (Q-104).

## Where evaluation runs

**S1 and every evaluation run on the build machine, with keys from the operator's local environment file**
(Part 11 §11.4.6; REQ-E1-20). The OpenAI, Anthropic and Voyage evaluation keys (`ES_EVAL_OPENAI_API_KEY`,
`ES_EVAL_ANTHROPIC_API_KEY`, `ES_EVAL_VOYAGE_API_KEY`; `es_eval.keys`) live in that file
only, apart from the product's keys. None reaches CI, Secret Manager, the VM or the repository (I-8). No workflow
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

Run the commands with `make es-eval ARGS="…"`.
