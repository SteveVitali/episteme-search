# ADR-010: M0.9: the shared guard normalizer and `violates()` API, the golden-file schema and the `GoldenExample` mapping, the spend ledger and estimator, the evaluation lint rows, and the stage exit report's form

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.9
- **Requirement ids:** REQ-D3-02, REQ-D3-04, REQ-D3-05, REQ-D3-08, REQ-D3-20, REQ-D3-26, REQ-F3-08, REQ-F3-17
- **Spec:** Part 02 §2.2; Part 10 §10.6, §10.7, §10.11, §10.12 (tier 1), §10.14, §10.15; Part 11 §11.1, §11.3, §11.4.4, §11.4.6; Appendix G "M0 exit"

## Context
M0.9 starts evaluation and closes M0. The contract gives it four decisions. The first is the `es/guard/` normalizer and
its `violates()` API with a version string, which M3.5's verbatim guard and M3.7's summaries call. The second is the
golden-file schema and its mapping to Episteme's `GoldenExample`. The third is the ledger row format and the estimator.
The fourth is the form of the M0 exit report, which later stage exits reuse. §10.7 lists an item's fields but not its
file form, the labeling time or the scope class its split rules need. §10.14 states the stop rule but not how a run
proves its worst case. §10.6 bounds article text under `eval/` but does not say how a scan recognizes it.

## Decision
1. **The guard** (`es/guard/verbatim.py`, re-exported by `es/guard`).
   - `STEPS` is §10.11's transform as six named steps, in order: NFKC, HTML unescape, the four quote marks to ASCII,
     case-fold, apostrophe removal, then category P to a space. `words()` applies them and splits on whitespace.
   - The API is `normalize`, `words`, `grams`, `PackDocument(title, body, publisher_description)`,
     `violates(text, pack, k)`, `violates_ask_unit(unit, served, pack, k)`, `summary_text` and
     `violates_summary(lines, document, k)`. `K = 10` is the seed of `verbatim_guard_k`; M3.5 reads the live value.
   - The served-text rule takes `served` as the units already served in the turn, in order. The last k − 1 words of
     their space-joined text precede the unit.
   - Apostrophes are U+0027 after the quote mapping, as the spec writes it. U+02BC is a letter and is kept.
   - The order is the spec's, literally. NFKC runs before HTML unescaping, so an entity-encoded fullwidth letter
     (`&#xFF21;`) is unescaped after NFKC and stays fullwidth. Every swap of two steps that does not commute is pinned
     by a fixture or a probe; the two pairs that commute (case-fold with the quote map, and with apostrophe removal)
     are named in the test.
   - `NORMALIZER_VERSION = "1"`. `guard_version_string(k)` gives `k10-norm1`, which M3.5 registers as the `guard`
     component's version.
   - The second implementation (`es_eval.guard_check`) is written from the spec, imports nothing from `es`, and runs
     one character pass with string-keyed windows. A test checks its imports. Hypothesis checks agreement on
     generated text.
2. **Golden files** (`es_eval.golden`).
   - The form is `eval/golden/<name>.jsonl`: a header line (`kind`, `schema` `es-golden/1`, `set`, `version`,
     `snapshot`, `manifest_sha256`, `s1_first_day`, `stage` `draft|frozen`, and `banner` exactly when an item has a
     model label), then one item per line.
   - Items carry §10.7's fields plus three this ticket adds. `anchor_scope` (local, state or national) is the scope
     class the outlet-holdout rule needs. `labelled_at`, a UTC instant, becomes `GoldenExample.provenance.timestamp`.
     `settlement` is required exactly when `labeler` is `operator`, because an operator label settles a disagreement
     and `GoldenExample` requires its rationale.
   - Unknown fields are refused, so a `headline` field cannot slip in, and `labels` may hold no key named for
     article text. `text` is required, forbidden or optional by set: GS-K, GS-M and GSum hold none, which is §10.6's
     "no headline is committed" for GS-K. GS-K also holds no `narrative`: its query is the headline itself, so a
     narrative could only restate it. A GS-K item records its `labels.mode` (`headline` or `rare-keywords`).
   - Anchors are `url_key`s, never `doc_` ids. The first anchor's host lies under `anchor_outlet`.
   - Split rules for tuned sets: dev anchors fall on S1 days 1–14 and test and reserve anchors on days 15–21; the
     reserve is at least 20% (`reserve × 5 ≥ n`).
   - Every set's test and reserve outlets anchor no dev item, GS-K and GS-U included. The rule reads every anchor's
     host as well as `anchor_outlet`, and a subdomain counts as its outlet, so a multi-document GA item cannot reach
     a dev outlet through its second anchor. §10.7 exempts those two from
     tuning, but holding their outlets out makes every item map to a valid `GoldenExample` (its `held_out_eval`
     partition requires `outlet_holdout`).
   - GS-U anchors lie on days 22–28; GS-K anchors lie inside S1 (days 1–21).
   - A `frozen` file must also meet the tag minimums and hold out an outlet in every scope class it uses. A `draft`
     file, still being drawn, is not held to either.
   - `report_banner(labelers)` prints "model-labelled, not human-validated. Labelers and versions: …" with each
     labeler string, which carries its prompt version, and its count. It returns nothing when every label is the
     operator's.
3. **The `GoldenExample` mapping** (`eval/golden/golden_example_mapping.toml`; `es_eval.golden_example`).
   - The file names the type read at HUMAN-H21's pin (blob `8ca4b67f`) and, per field, the item and header fields it
     carries.
   - `task_family` is `es_search.<set>`. `input_ref` is the anchors plus `wsn_` + the manifest's SHA-256. `label`
     holds the item's remaining fields. `label_schema_version` is 1. `version` is the file's version.
   - Provenance: judge and reference labels map to `llm_only` (model and prompt version) with adjudication `single`.
     `model_version` carries the prompt version because §10.7's labeler string pins the prompt, not a model build;
     the model's own returned name is in the spend ledger. A consensus maps to `llm_only` with model `<a>+<b>`,
     version `consensus` and adjudication `double_agree`. The operator maps to `human`, not `llm_assisted`: the
     operator's label is their own judgement between two model labels, not a model's draft they edited. Its
     adjudication is `double_disagree_adjudicated` with the settlement as rationale.
   - Split: dev maps to `train_calib` and test and reserve to `held_out_eval`. The reserve stays readable as
     `label.split`. The temporal cutoff is S1 day 14.
   - The mapping inverts exactly. A Python restatement of the type's decoder and `validate` lets the tests check
     exports without Scala.
4. **Spend** (`es_eval.spend`; `eval/ledger.jsonl`; `eval/vendor_passes.toml`).
   - A row is `run_id`, `line` (the §10.14 budget line it charges: 1–15, B or C), `provider`, `model_requested`,
     `model_returned`, `prompt_version`, `input_tokens`, `output_tokens`, `batch`, `usd` (a decimal string), `at`
     (from the clock) and `priced_as`. A paid call is always recorded: it is priced at the returned model's list
     price, or at the requested model's when the vendor answers under a name the record does not price (a dated
     snapshot name).
   - Money is `Decimal` and the cap is compared exactly. A row is rounded to the micro-dollar; an estimate is summed
     exactly and rounded up once, so a worst case never rounds down.
   - A run plans `PlannedCall`s at their maximum tokens. `authorize` refuses when ledger + estimate + held reserve >
     $19.50, and accepts at equality.
   - `hold_reserve=False` is for the runs the reserve pays for: the prompt iteration and the R6 re-run. Wiring when R6
     has passed belongs to the run tickets (M1.8a, M3.8).
   - Prices come only from the vendor record. A model without a pass there cannot be estimated, so it cannot run.
   - The vendor record holds the research's reads (14_D3 F4, 18_F3 F4 and F5) with their dates and paraphrased
     statements. It is re-read before each release.
   - `CUT_ORDER = ("C", "B", "12", "reserve")`.
5. **Keys.** Evaluation's key names are `ES_EVAL_OPENAI_API_KEY`, `ES_EVAL_GEMINI_API_KEY`,
   `ES_EVAL_ANTHROPIC_API_KEY` and `ES_EVAL_VOYAGE_API_KEY`. `eval_key(vendor, mapping)` reads only that name from a
   mapping the caller loads from the operator's file. Nothing under `eval/` names the product's secrets or reads the
   environment itself.
6. **Lint rows** (`tests/lint/evaluation.py`, rows of the one harness).
   - `eval-text` refuses HTML files and article markup under `eval/`, and any file it cannot read: a suffix outside
     Python, the data suffixes and Markdown, or a file that is not UTF-8. Markup means a closing tag, a tag with an
     attribute, or a structural tag; a bare `<a>` or `<p>` is a placeholder. It also refuses fields named for article
     text in data files, and prose runs (25 or more tokens, at least 80% plain words) in JSON, JSON Lines, CSV and
     TSV values.
   - In authored-query files (`eval/golden/*.jsonl`) an item's `text`, `narrative` and `settlement` are exempt;
     the rest, `labels` included, is scanned, and the validator guards them too. Markdown reports are checked for
     markup only.
   - `eval-keys` greps the workflows, the Compose files and `ops/infra/` for judge and labeler key names, including
     the SDKs' default variables, and for OpenAI and Google key shapes.
   - The `images` workflow's path filter gains `tests/images/test_app_image.py`. That test now also looks for the
     SDKs' package and metadata directories.
7. **The stage exit report.** It lives at `docs/build/readouts/<stage>-EXIT.md`, in the READOUT shape.
   - `Criterion` quotes §11.1 and Appendix G. `Evidence` gives one line per criterion: ticket, tests, CI run, read
     time and layer. The agent-drafted block holds the verdict, the open deferrals scoped to the stage (with GATE
     hazards marked) and the landing state.
   - `Status` stays `PENDING` for the operator.
   - `ops/ci/ci_median.py` reads, from the Actions API, the median of the newest N `test` jobs that ran pytest to
     its end, green or red. A cancelled job counts when it ran at least the bound (a timeout), so the sample never
     drops a slow job.

8. **The entry.** The project is virtual (ADR-002), so no console script is installed: `make es-eval ARGS=...` runs
   `python -m es_eval` with `eval/` on the path.

## Consequences
- M3.5 and M3.7 call `es.guard` and never re-implement the transform. A change to a step fails a G-fixture, and any
  deliberate change bumps `NORMALIZER_VERSION` and with it the `guard` row.
- M1.8b drafts golden files into this schema. Its GS-K and GS-U draws must also keep test outlets out of their own dev
  items.
- The scan is a heuristic. It catches markup, text-named fields and long prose in data files. It cannot tell a
  paraphrase in a Markdown report from article text, so reports keep to numbers and labels (§10.14).
- The vendor record is not a fresh read. Before the first paid call, M1.9's HUMAN rows (H3, H4) and the release
  re-read must refresh it.
- Size: about 1,670 product and tool lines (`es/guard`, `eval/es_eval`, the lint rows, `ops/ci/ci_median.py`, the
  harness and workflow edits; docstrings included) and 1,100 test lines, about 2,770 against the contract's budget of
  1,300. Fixtures, the two TOML data files and the exit report are excluded. The overrun is a deviation, recorded in the
  run ledger: the eight deliverables share one schema and one guard, and splitting them would have left M0's exit
  report without its evidence. It is not split.

## Alternatives considered
- Golden files as one JSON document per set: refused. JSON Lines diff by item and append cleanly.
- Exempting GS-K and GS-U from the outlet holdout: refused. Their held-out items would then fail `GoldenExample`'s own
  validation.
- Taking the scope class from the outlet registry at validation time instead of `anchor_scope`: refused. It would tie
  the tier-1 validator to the registry version, and fixtures on reserved names have no registry row.
- A scan that also refuses prose in Markdown reports: refused. Every report is prose, so it would flag every report.
- Floats for USD: refused. The boundary test compares at the micro-dollar.

## Revisit trigger
- A `guard` normalizer or k change (a new `NORMALIZER_VERSION`).
- An Episteme `GoldenExample` change at a later pin, or the Episteme switch-on (§11.12), which needs S2 and a new
  golden set.
- A §10.14 budget change.
- A report format that needs prose checks.
- The evaluation bucket (M4c.1), which adds the lifecycle half of REQ-D3-02.

Superseded in part by ADR-027 (2026-12-08)
