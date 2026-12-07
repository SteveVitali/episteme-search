# Run ledger — OSS.1 (public-release readiness of the current tree)

- **Spec:** `docs/tickets/26a_OSS.1__public-release-readiness.md` (+ the spec sections it cites)
- **Base:** `build/m1.8b-evaluation-s1-golden-pool-metric-tools` @ c3c2c36 (the chain tip; PR #23 merged into `main`
  at 2026-12-07T14:41:31Z as 7c4a2bc, tree-identical apart from the ledger commits after it, so the PR targets `main`)
- **Branch:** `build/oss.1-public-release-readiness`
- **Config:** implement-spec full (ledger, self-review, gap analysis, tests, live verification n-a: offline ticket,
  evidence report); autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-07T18:25:59Z (orient began 2026-12-07T18:25:42Z)
- **Closed:** 2026-12-07T19:04:53Z

## Deferrals read

`docs/tickets/DEFERRALS.md` was read first. No OPEN row names OSS.1, the public files, the brand config or the public
lint as what unblocks it (OPEN: D-M0.1-1, D-M0.1-2, D-M0.7-2, D-M0.8-2, D-M0.8-4, D-M0.8-5, D-M1.2a-1, D-M1.4-1,
D-M1.5-1, D-M1.11-1, D-M1.7a-1..4, D-M1.7b-1, D-M1.8a-1, D-M1.8b-1). D-M0.1-2 (a docs-only change reports `test`
green, live) is not closed here: OSS.1 changes code, so its own `test` runs in full. None is closed or opened.

## Gate status

The contract's three `Gate status` items are ticked and copied from GATE DECISIONS 2026-12-07T17:59:51Z (kind
decision, chat): "Yes, that's the plan" (route and scope), "Yes, Apache-2.0 (Recommended)" (license, neutral
provenance), "OSS.1 first, then the fix (Recommended)" (order). The operator's insert brief (PHASE LOG `OSS.1
inserted`) carries the README framing, the CONTRIBUTING policy and the lint's rule list. Nothing was widened.
`Live stage: none`; `Production mutations: none`. No visibility or settings call (HUMAN-H22's).
CI read at orient: `ci: pass #23@8b61649 (test 47842644940)` (the HUMAN-H3 entry's read; no open chain PR).

## Requirements

Deliverables 1–8 of the contract; no requirement id owned (wording-only amendment). Re-checked, not re-owned: Part 01's
problem documents and versioning (M1.1a, M1.1b), Part 04 §4.15's A3 row 20 conventions (M1.1a), Part 11's E1 row 09
CI rule (M0.1), I-7, I-8.
1. Legal-review posture out of the current files; §2.15's defaults keep their substance; changed operator words
   marked; the v1.2 wording amendment (C-7, Q-40, S-33, Q-20, Appendix F's OL-9, `_PLAN.md`, §4.6, §11.6, status
   block, one Appendix B row; `OUTLINE_TRACE.md`'s OL-1 and OL-9 follow as generated), BUILD.sh, one manifest amendment entry listing the frozen inputs edited.
2. The private input and the prior project unnamed and not implied; K10 kept as a rule in neutral words.
3. `config/brand.toml` + `es/config/brand.py` (one reader); module names bound to it; builders take a `brand`
   argument; wire output byte-identical.
4. Ported provenance neutral in code, tests and config; logic, values and emitted output unchanged; two converted pins,
   each in its own commit.
5. LICENSE, NOTICE, SECURITY.md, CONTRIBUTING.md, `.gitleaks.toml`; `ALLOWED_TOP_LEVEL`; optional pyproject license.
6. `tests/lint/public.py` (standalone, stdlib, hashed tokens, two rule classes, exclusions, per-occurrence allowlist,
   stale entries fail), harness rule `public`, CI step before `scope`, `docs_only.py` docstring.
7. README rewritten as the public face; `docs/README.md` rows; the overview row's README-mirror clause dropped.
8. ADR (next number) + regenerated ADR index.

## Acceptance criteria

AC-1 to AC-9 and the universal phase-gate AC, as the contract states them (all deterministic, layer engineered; AC-8
agentic, engineered).

## Plan

1. Write the lint first, in report mode, so it drives the cleaning (152 findings on the base tree).
2. Brand config and reader; thread `brand` through the OpenAPI builder, `render_problem`, `deprecation_headers`,
   `negotiate`, `create_app`; prove the OpenAPI snapshot byte-identical; unit tests with another brand.
3. Provenance: neutral comments; the two pins (benchmark gate re-pin; golden mapping `pin = "HUMAN-H21"`) in their
   own commits.
4. Allowlist, lint tests, harness registration, CI step.
5. Spec amendment in `docs/spec_src/`, BUILD.sh; then the frozen inputs (brief, research ledger, notes, AGENTS.md,
   decomposition prompt, outline trace) until the lint is clean.
6. README, public files, `.gitleaks.toml`, `docs/README.md`, pyproject license, ADR-025, the manifest entry.
7. `make test`; independent fresh-context review and gap walk; fixes; PR; CI; close.

## Test matrix

| AC | tests |
|---|---|
| AC-1, AC-3 | the lint on the final tree (`python3 tests/lint/public.py`, `make lint` rule `public`); `BUILD.sh --check`; the §2.15 cell diff and the 03_A3 word diff below |
| AC-2 | `BUILD.sh --check`; `git diff` of `requirements.csv` and every `| REQ-` row under `docs/spec_src/` (below); `check-build-memory.sh . --staged` |
| AC-4 | `tests/unit/test_brand.py` (valid file, each missing key, unknown key, non-https URLs, the trailing slash, origin-only base, domain shape, the builders and the app following another brand end to end); the existing OpenAPI snapshot test, contract suite and problem tests unchanged |
| AC-5 | the provenance `git grep`; `tests/unit/test_extraction_vid.py` (re-pinned); `tests/unit/test_eval_golden.py` (converted); `make test` |
| AC-6 | SHA-256 of LICENSE vs the tokenizer's copy; `gitleaks dir .`; `tests/unit/test_layout*` via `make lint` (layout rule) |
| AC-7 | `tests/unit/test_public_lint.py`: one violation per secret shape, privacy rule and current-content rule; each legal phrase; name token alone and in compounds; words that merely contain it pass; remote and mid-token tilde paths pass; GitHub and reserved example addresses pass; build records skip current-content rules but not privacy or secrets; the domain allowed in the config and design record, refused in the shipping tree; allowlisted line passes, stale entry fails, entries scoped to path and rule, malformed entries refused; binary and `.gz` skipped; files git would publish (tracked and untracked, never ignored); phrases split by a hard wrap; plural forms; a key glued by `_`; a too-broad and a match-anything allowlist entry; an entry stale once its line changes; both CI scripts parse as Python 3.12; hashes equal check_spec's; stdlib imports only; runs as a script with `-I`; the harness rule; the CI step before `scope` with no condition; `tests/unit/test_workflows.py` |
| AC-8 | README read against deliverable 7; the lint's domain rule on `README.md` |
| AC-9 | `make test`; `git diff --stat` of the protected paths (below) |

## Progress

- 2026-12-07T18:25:59Z — branch created at c3c2c36; baseline `make test` started (2,637 passed; the two worker
  failures were this session's half-edited `es/api/problems.py` at that moment; `tests/unit/test_compose.py::
  test_the_db_digest_lives_in_one_file` fails locally only, because gitignored `build/early-vm*` artifacts of M1.11's
  VM run in this worktree hold the image digest — environment, not code; CI has no such files).
- Lint written in report mode: 152 findings on the base tree (legal-posture 59, earlier-design 68, name-token 10,
  secret 3, home-path 4, domain 4, email 2 (both reserved example subdomains: fixed in the rule), private-link 2).
- Brand config, reader and threading; the OpenAPI document regenerated byte-identical (`python -m tests.contract.shapes
  write` leaves `docs/api/` unchanged).
- Commit 9d6dc7c: `benchmark_gate.py` header neutral, `PORTED_SHA256` re-pinned (converted pin a).
- Commit b8712b2: the golden mapping cites `pin = "HUMAN-H21"`; its test converted (converted pin b).
- Spec amendment v1.2 (Q-103); BUILD.sh passed (0 failures, Q: 103 rows); frozen inputs cleaned; lint clean.
- Public files, `.gitleaks.toml` (gitleaks 8.30.1 `dir .`: no leaks), README, `docs/README.md`, pyproject license
  (`make lock-check` clean), ADR-025, the manifest entry.
- `make test` run 2: 2,742 passed, 1 failed (`test_the_db_digest_lives_in_one_file`, the environment failure above).
  The contract suite and canary, run by hand against the test database: 220 contract tests pass, `shapes check` ok,
  canary 7 passed; one Hypothesis case fails, `tests/contract/test_endpoints.py::
  test_fuzzed_parameters_per_registered_endpoint[EP-01]` with `params=[('q','harbor ferry'),('KEY','')]` (an unknown,
  empty parameter whose problem does not name it in `invalid_params`). It reproduces at c3c2c36 in a clean worktree:
  pre-existing, not this ticket's; raised as an OPEN FINDING at close.
- Independent review (fresh context, given the diff and the contract, not this ledger), then fixes:
  - BLOCKER: ruff's py314 target had rewritten the lint's `except` as the unparenthesised 3.14-only form, which the
    CI step's system Python 3.12 cannot parse. Fixed (parenthesised; ruff `per-file-target-version` py312 for
    `tests/lint/public.py` and `ops/ci/docs_only.py`), with a test that parses both as 3.12.
  - The lint read tracked files only, so a new untracked file was invisible to it locally; it now reads what git
    would publish (`git ls-files --cached --others --exclude-standard`). A phrase split by a hard wrap is now caught
    (each line joined to the next, reported once); the earlier-design rule takes plural and long forms; the `sk-`
    key shape is caught when glued by `_`; an allowlist entry that matches any line is refused and one that covers
    two lines is a `broad-allowlist` finding. Tests for each.
  - `config/brand.toml` and `es/config/brand.py` said every value is reserved by Appendix D.2; D.2 reserves the
    host and the problem-type base, and the title and description are recorded by the OpenAPI snapshot. Reworded;
    a test now reads D.2's "Product and hosts" row from the spec and checks both values against it.
  - Wording: 04_B1's R-B1-3 and 05_B2's open question 7 no longer imply a pending outside review; the brief's D9
    marker and the research ledger's gate-line marker moved to the exact token and place; `es/ingest/detect.py`'s
    "not in that file"; `.gitleaks.toml`'s comment (GitHub's own scanning does not read it) and its path anchors
    `(^|/)`.
  - Not changed, recorded: 03_A3 and the brief's reworded request keep their scale words ("micro-scale", "a
    large-scale system"), which describe this project, not another; some marked quotes are now paraphrases, which
    the brief's preamble states.
- `make test` run 3 stopped at mypy (a variable reused with another type in the lint); fixed.
- `make test` run 4 (after the review fixes): lock check, ruff, format, mypy strict, the lint harness (rule `public`
  clean) and the migration lint clean; pytest 2,760 passed, 2 skipped, 1 failed (`test_the_db_digest_lives_in_one_file`:
  the gitignored `build/early-vm/2026-12-07/run.log`, environment). `make contract` 220 passed, 1 failed (the EP-01
  fuzz case, shrunk to `params=[('KEY','')]`; pre-existing); `shapes check --base c3c2c36` ok (0 problems); `make
  canary` 7 passed. Hypothesis runs with its default profile (random seed, failing examples kept in the local
  `.hypothesis/` directory), so the local runs replay the example while CI draws afresh.
- `check-build-memory.sh . --staged`: one R2 finding on the research ledger's edited 2026-12-01 gate line, answered
  with a `retro:` note on that line; then no violations. The plain check reports `docs/build/LEDGER.md.drive-lock`, an
  empty lock directory the external drive loop created (not this ticket's; left in place).

## Gap table

| Item | Status | Evidence |
|---|---|---|
| D1 legal-review posture out; §2.15 substance kept; markers; v1.2 amendment; manifest entry | done | lint `legal-posture` clean (one allowlisted third-party quote); §2.15 cell diff and markers below; BUILD.sh 0 failures; manifest `## Spec amendments applied` + 1 entry |
| D2 private input and prior project unnamed; K10 neutral | done | lint `name-token`, `earlier-design`, `private-repo`, `private-link` clean; K10 in AGENTS.md, the brief, the decomposition prompt |
| D3 brand config, one reader, builders take `brand`, wire output identical | done | `tests/unit/test_brand.py` (27); `shapes write` leaves `docs/api/` unchanged; harness `reads` rule (`CONFIG_READERS`) |
| D4 provenance neutral; two pins in their own commits | done | the provenance grep is empty; 9d6dc7c, b8712b2; other diffs comments and docstrings only |
| D5 LICENSE, NOTICE, SECURITY.md, CONTRIBUTING.md, `.gitleaks.toml`; layout; pyproject license | done | SHA-256 equal; layout rule passes; gitleaks no leaks; `license = "Apache-2.0"`, lock-check clean |
| D6 the lint, harness rule `public`, CI step before `scope`, `docs_only.py` docstring | done | `python3 tests/lint/public.py` clean; `tests/unit/test_public_lint.py` (94); `test_workflows.py` |
| D7 README; `docs/README.md` | done | README read against D7 (none of the barred phrases, no commit, no domain); new rows in `docs/README.md` |
| D8 ADR-025; ADR index | done | `docs/adr/ADR-025-oss-1-public-release-readiness.md`; `adr-index` regenerated |
| AC-1 | met | evidence log; the contract's "counsel rule" is the lint's `legal-posture` rule (renamed so the lint does not flag its own rule ids) |
| AC-2 | met | evidence log; `check-build-memory.sh . --staged` at close |
| AC-3 | met | evidence log (03_A3 word diff); check_spec hashes unchanged (`test_the_name_hashes_equal_check_spec_s`) |
| AC-4 | met | `test_brand.py`; the literal only in `config/brand.toml` (lint `domain`); existing problem and versioning tests unchanged |
| AC-5 | met | grep empty; diff scope above; `make test` (below) |
| AC-6 | met | evidence log |
| AC-7 | met | `test_public_lint.py`; `make lint`; `test_workflows.py` |
| AC-8 | met | README and `docs/README.md` as above |
| AC-9 | met, one pre-existing failure recorded | `make test` (below); protected-path diff empty; the EP-01 fuzz case fails at the base too |
| Universal phase-gate AC | met | CI on the PR (close) |

## Evidence log

**AC-1 — §2.15's third column, v1.1 → v1.2, cell by cell.** 14 of 15 cells unchanged. C-7: "accepted risk; denied
text never goes to Claude; Voyage receives every admitted document (Q-35)" → "denied text never goes to Claude;
Voyage receives every admitted document (Q-35)" (the framing words removed only).

**AC-1 — verbatim operator words changed, each marked "[reworded for publication, OSS.1, 2026-12-07]":** the brief's
opening request (a neutral paraphrase; the brief's preamble says marked quotes are paraphrases), D9's editorial
bracket, D20's question, K10; the research ledger's Q-22 chosen option, Q-40's question and chosen option, and the
2026-12-01T18:19:26Z mid-design gate line.

**AC-2.** `docs/spec_src/requirements.csv`: no diff against c3c2c36. Every `| REQ-` row of every `docs/spec_src/*.md`:
identical to c3c2c36 (0 files differ). The research note 03_A3's harvested REQ-A3-11 row changed wording only (below).
`BUILD.sh`: 483 ids, Q 103 rows, S 329 rows, 0 failures.

**AC-3 — 03_A3 word diff against c3c2c36, every pair** (count | removed => added): 19 | design => ; 16 | prior design
=> private input; 16 | prior => the; 2 | prior design, => private input,; 2 | prior design's => private input's; the
input's heading line (its description dropped); "an operator and counsel sign-off" => "its required sign-offs" (F23 and
the REQ-A3-11 row); "counsel signs" => "a signed ceiling" (the drop table and F23's title); "0 until counsel signs" =>
"0 until a signed ceiling record raises it" (the glossary). No claim, status or REQ id changed.

**AC-5.** `git grep -nE 'Episteme-r2|episteme-r2|com\.episteme|\.scala\b|7f69402d|e1a536ed' -- es eval ops tests
config`: empty.

**AC-6.** `LICENSE` and `data/tokenizers/voyage-4-lite/LICENSE-2.0.txt`: SHA-256 cfc7749b…3d30, identical. gitleaks
8.30.1 `gitleaks dir . --config .gitleaks.toml`: "no leaks found" (default rules alone found the tokenizer digests and
one example header, now allowlisted per file and line).

**AC-9.** `git diff --stat c3c2c36 -- es/db/migrations docs/design/schema docs/research/data 'docs/design/12_D1*'
'docs/design/16_F1*' data/registry`: empty.

## Evidence report

All nine ACs and the universal phase-gate AC are met at the engineered layer (gap table above). Live verification:
n-a (offline ticket; no vendor, cloud, network, visibility or settings call). The final local `make test` is green
apart from one environment-only failure (gitignored M1.11 VM artifacts) and one pre-existing contract fuzz case that
reproduces at c3c2c36 (raised in OPEN FINDINGS); CI at the boundary: `ci: pass #24@e38eae4 (test 47896385666; extraction-gate 47896385801; images 47896385862)`; the `Public-safety lint` step ran on the runner's system Python and passed. 1,881 changed lines against the
1,900 budget (generated files, `LICENSE` and the README's deleted lines excluded). Deferrals: none opened or closed.
Decisions: ADR-025.
