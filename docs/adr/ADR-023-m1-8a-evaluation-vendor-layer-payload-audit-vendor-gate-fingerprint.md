# ADR-023: M1.8a: the evaluation vendor layer, the payload audit, the vendor-pass gate and the judge fingerprint

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.8a
- **Requirement ids:** REQ-D3-07, REQ-D3-09, REQ-D3-12, REQ-E1-20, REQ-F3-16; REQ-D3-26's mechanism (M0.9's)
- **Spec:** Part 10 §10.8, §10.10, §10.14, §10.15; Part 02 §2.10; Part 11 §11.3, §11.4.5, §11.4.6, §11.5.2, §11.6

## Context
M1.8b's search-evaluation tools and M3.8's answer evaluation call OpenAI (Luna, Terra, Sol) and Gemini (Carbon) on
evaluation inputs. The spec fixes the vendor rules (`store: false`, strict schemas, judge effort `low`, Batch files
deleted, returned model strings recorded, Gemini only `gemini-4-carbon` on a billed project, a recorded pass per
vendor), the input rule (authored items, Claude outputs, `llm_eligible_documents` text at the watermark, teaser
headline and description for relevance only), the change-of-judge rule (no run without a passing calibration of the
judge fingerprint) and the stop rule. M0.9 left the spend ledger, the key names and a vendor record holding the
research's reads with `pass` verdicts. The contract asks for the record to ship with structure and no verdicts: the
operator records each pass under HUMAN-H4. CI must carry no cloud credential before M4c. The ticket owns the client
layer, the payload audit, the gate and the fingerprint record format.

## Decision
1. **One door to a client** (`es_eval.judges.open_session`). Guards run in a fixed order and before `connect` builds
   any transport: the vendor record passes the role's vendor and model; a calibrated role has a passing calibration
   (skipped only for the calibration run itself, `calibrating=True`); `spend.authorize` admits the worst case of the
   plan. The plan is one `PlannedCall`: this role's vendor and model, one budget line, Batch or not, a count and
   the token caps. The session then sends at most that many calls, only in the planned mode (a Batch plan is priced
   at half, so a synchronous call is refused, and the reverse), each with `max_output_tokens` at the planned cap. A
   call whose billed tokens pass either cap stops the session after its row is written. The estimate therefore stays
   a worst case, short of at most one call or one Batch.
2. **Roles** (`ROLES`): `relevance` (Luna, `low`, calibrated), `drafting` (Luna, `low`), `faithfulness` (Terra, `low`,
   or `medium` as §10.8 allows before a model change; calibrated), `label-sol` (Sol, `xhigh`) and `label-carbon`
   (Carbon, thinking level `XHIGH`). The labelers run at the highest level each accepts (§10.10). Every role but the
   drafter is fingerprinted: the judges under §10.8, and the labelers because §10.14's trigger table re-runs
   calibration when a labeler's model string changes. Their passing record is written by M3.8 after §10.10's
   competence check.
3. **Requests.** OpenAI: Responses API body with `store: false`, `reasoning.effort`, `instructions` (the prompt),
   `input` (the audited text), `text.format` a `json_schema` with `strict: true`; Batch over `/v1/responses` with one
   JSONL line per payload. Gemini: `contents` plus a config with the system instruction, `response_mime_type`
   `application/json`, `response_json_schema` and the thinking level. `require_strict` refuses a schema that leaves an
   object open or a property optional.
4. **Batch deletion.** The input file, and the output and error files when present, are deleted in a `finally`,
   whether the Batch completed or not; every file is tried, and any failure raises `BatchDeletionError`, failing the
   run. An expired or cancelled Batch's output file is read and ledgered first, since what it finished is billed.
   If the wait for a Batch fails, the Batch is cancelled and the error names it, because its output files are not
   known yet and must be deleted at the vendor by hand.
5. **Every answered call** appends its ledger row (requested and returned model, prompt version, tokens, Batch or
   not) and is then parsed. An answer that is cut off (`incomplete`, a finish reason other than `STOP`), unparseable,
   refused (no output text) or that names no model is a failed call: its row stands, its id goes to `failed`, and
   the rest of a Batch carries on. Calls that parsed are then checked against the calibrated model string.
   `JudgeSession.report()` carries the role, the requested and returned model strings, the prompt version and digest,
   the effort, calls and failures, and the tokens and USD of the session's own rows.
6. **The fingerprint** is `(role, requested model, returned model string, prompt version, SHA-256 of the prompt text,
   effort)`. The digest makes a prompt whose text changed under an unchanged version a changed prompt; the effort
   makes Terra at `medium` a different judge from Terra at `low`. `eval/calibration.jsonl` is append-only; the latest
   record of a key decides; verdicts are `pass`, `fail` and `invalidated`. A call answered by another model string
   appends `invalidated` and stops the run, so the next run is refused until calibration re-runs.
7. **The payload audit.** Documents are read only by `read_documents`, through `llm_eligible_documents` and, for
   relevance only, listable teaser-only documents with `ai_input = allow`, both at `ingest_seq <= watermark`. Each view
   is sealed with the digest of its fields. `audit` admits per purpose (teaser text for relevance only; Claude outputs
   for faithfulness and Answer labels), refuses an unsealed or altered view, documents read at more than one
   watermark, and any string a caller names as forbidden (every builder takes `forbidden`). It returns the only
   payload type a session sends; a session opened with the run's watermark refuses a payload read at another. The judge view is §10.8's: outlet, date, headline, description
   and the first 600 words (2,000 for deep detail); teaser-only shows headline and teaser.
8. **The vendor record gate** (`es_eval.vendors`, the one reader of `vendor_passes.toml`; `spend.read_prices` reads
   through it). A call needs `verdict = "pass"` at the vendor and at the model, with `statement_read` and
   `prices_read`. Gemini needs `gemini-4-carbon` and `billing = "billed"` with `billing_read` (a state and a date; no
   project or billing id is committed). xAI is refused whatever the record says. The record's verdicts are reset to
   `pending`; the statements and prices stay as the research's reads.
9. **Real transports** wrap the SDKs through `importlib`, only after the product's real-client rule
   (`es.vendors.factory.require_real_client`) admits the mode, so nothing under `eval/` reads the environment and no
   test builds one. OpenAI is pinned to its API base URL, and the organization and project the SDK would take from
   `OPENAI_ORG_ID` and `OPENAI_PROJECT_ID` are cleared after construction, so neither header is sent. Gemini is built
   with `vertexai=False` and its base URL given, overriding `GOOGLE_GEMINI_BASE_URL`; `PARTIALLY_SUCCEEDED` Batches
   are read, and paused, updating or cancelling ones are waited on. Keys come from `es_eval.keys.eval_key`, from the
   operator's file. Both adapters were checked against openai 3.61.0 and google-genai 3.7.0 in a scratch environment
   outside the repository; none of their calls is made by a test.
10. **The workflow lint** `cloud-credentials` (`tests/lint/workflows.py`, a row of the one harness) refuses cloud login
    actions, `id-token: write` (quoted or not), `permissions: write-all`, cloud credential variables and secrets,
    `gcloud auth` and pasted keys. It reads every workflow not named in `CLOUD_CREDENTIAL_WORKFLOWS` (empty until
    M4c) and every composite action under `.github/actions/`. `ci.yml`, the `test` job, is never exempt.

## Consequences
- No paid call is possible until the operator records passes under H4 (and Gemini's billing state); until then the
  gate refuses and `read_prices` prices nothing, so no estimate can be made either. M1.9's H4 tick is the switch.
- M0.9's spend tests read a passing copy of the record (`tests/support/eval_record.py`), converted in their own commit
  (BM-TEST-01), instead of the committed verdicts.
- M1.8b writes calibration records with `CalibrationBook.append` and runs calibration sessions with
  `calibrating=True`; its run reports embed each session's `report()`.
- Fakes live under `eval/` (`es_eval.fakes`), since tests may not import the SDKs and no request may be built outside
  `eval/`.
- A changed effort or prompt text needs its own calibration record, which is stricter than "model string and prompt
  version" alone.
- The audit's guarantee for documents is by provenance and seal. Authored items and Claude outputs are typed, not
  read here; their callers (M1.8b's golden-set loader, M3.8's product run) must build them only from golden files and
  stored outputs. The `forbidden` scan is the canary hook, not a denylist of every denied text, and the seal stops
  mistakes, not code that imports the private token on purpose.
- A judge whose returned model string changed is detected only on answers, so one Batch's calls are billed before the
  run stops. That costs at most one Batch at §10.14's prices (Luna's whole relevance line is $0.68). A synchronous
  probe before every Batch would cost the Batch discount on that call and was not added.
- Tokens are bounded after the fact. Input tokens cannot be counted before the call without the vendor's tokenizer,
  which CI does not install, so the first call that passes a cap is billed, then the session stops.

## Alternatives considered
- **Keep the research verdicts as passes.** Rejected: the contract gives the verdicts to the operator, and a pass that
  no one re-read would let a paid run start without H4's re-read.
- **Fingerprint = model string and prompt version only.** Rejected: a prompt edited without a version bump, or Terra
  moved to `medium`, would reuse a calibration that does not describe it.
- **A runtime denylist scan of every denied document's text.** Rejected: it reads denied text into the evaluation
  process for no gain over reading only from the eligible views; canaries test the property instead.
- **Real clients built on the product's pinned httpx client.** Rejected: §10.15 puts the vendors' SDKs in the `eval`
  extra; the host-binding lint governs `es/`, and evaluation pins the base URL instead.

## Revisit trigger
A vendor changes its API shape (Responses, Batch files, Gemini batches) or a returned-model convention; M4c names
a workflow that needs a cloud credential (add it to `CLOUD_CREDENTIAL_WORKFLOWS`, never `ci.yml`); §10.8 or §10.10
changes which roles need calibration; or evaluation needs an input kind outside §10.15's list.

Superseded in part by ADR-027 (2026-12-08)
