# OSS.1 — Public-release readiness of the current tree

Implements ticket `docs/tickets/26a_OSS.1__public-release-readiness.md` (a run-time insert after HUMAN-H3; operator
decisions in LEDGER GATE DECISIONS 2026-12-07T17:59:51Z). Spec sections: the front-matter status block; Part 02 §2.15;
Part 04 §4.6; Part 01 §1.2.1, §1.7; Part 07 §7.6; Part 11 §11.3, §11.6; Appendix B (Q-20, Q-40, S-33, new Q-103);
Appendix D.2; Appendix F (OL-9).

This PR prepares the current files for publication, so that the operator can make the repository public with its
history unchanged (HUMAN-H22). It changes no API behaviour, no requirement and no git history. It makes no vendor,
cloud, network, visibility or settings call. The decisions are recorded in ADR-025.

**Requirement ids:** none owned (the spec amendment changes wording only). Re-checked, not re-owned: Part 01's problem
documents and versioning (M1.1a, M1.1b), Part 04 §4.15's A3 row 20 conventions (M1.1a), Part 11's E1 row 09 CI rule
(M0.1), I-7, I-8.

**Deferrals closed:** none. **Deferrals opened:** none.

Base: `main` (= `build/m1.8b-evaluation-s1-golden-pool-metric-tools` @ c3c2c36; PR #23 merged as 7c4a2bc with the same
tree apart from the later ledger commits). `Live stage: none`; `Production mutations: none`.

## Summary

- **Legal-review posture removed.** The counsel framing is gone from the current files: questions put to counsel, a
  signed cap accepted in its place, case notes, and "accepted risk" in C-7. Every operating default in §2.15 keeps its
  substance; only C-7's framing words change. 05_B2's counsel-items section is now "Operating defaults", a pointer to
  §2.15. Every changed operator quote carries the marker "[reworded for publication, OSS.1, 2026-12-07]".
- **Spec v1.2.** This is a wording-only, non-normative amendment made in `docs/spec_src/`: C-7, Q-20, Q-40, S-33,
  OL-9, `_PLAN.md`, §4.6's gate sentence, §11.6's docs-only bullet, the status block, and Appendix B row Q-103. The
  spec was rebuilt with `BUILD.sh` (0 failures). The manifest gains one `Spec amendments applied` entry listing the
  frozen inputs edited.
- **The private input is no longer named.** No current file names the prior project or implies a prior, larger
  design. K10 remains a rule in AGENTS.md, the brief and the decomposition prompt, now in neutral words.
- **Brand and domain moved into config.**
  - `config/brand.toml` holds the base URL, registrable domain, API title, API description and problem-type base. Its
    one reader is `es/config/brand.py`, which refuses a missing or unknown key, a non-https URL, a base URL with a
    path and a problem base without its trailing slash.
  - The OpenAPI builder, `render_problem`, `deprecation_headers`, `negotiate` and `create_app` take an optional
    `brand` argument.
  - The regenerated OpenAPI document is byte-identical to `docs/api/openapi-2026-12-03.json`.
- **Provenance neutralised.** Comments and docstrings in the ported modules and their tests no longer name the
  source. Two pins changed, each in its own commit:
  - 9d6dc7c: `benchmark_gate.py`'s header and its re-pinned `PORTED_SHA256`.
  - b8712b2: the golden mapping now cites `pin = "HUMAN-H21"` instead of a repository, commit and path.
- **Public files.** `LICENSE` is byte-identical to the tokenizer's Apache-2.0 copy. Also added: `NOTICE`,
  `SECURITY.md` (GitHub private vulnerability reporting), `CONTRIBUTING.md` (issues welcome, outside pull requests not
  accepted for now) and `.gitleaks.toml` (default rules plus one allowlist per fixture file and line).
  `ALLOWED_TOP_LEVEL` admits the new files, and `pyproject.toml` declares `license = "Apache-2.0"`.
- **Public-safety lint.** `tests/lint/public.py` uses only the standard library and Python 3.12 syntax, and CI runs it
  on the runner's system Python before the `scope` step, so it covers docs-only changes too. It is also registered as
  `make lint` rule `public`. It reads the files git would publish (tracked, plus untracked files that are not
  ignored). It has two rule classes:
  - Privacy and secrets, checked on every file, build records included: secret shapes, emails outside allowed
    domains, user-directory and home-relative paths, the private repository and chat links.
  - Current content only: the hashed name tokens (the same set as `check_spec.py`), an earlier design or spec, the
    legal-posture phrases, and the domain outside `config/brand.toml` and the design record.

  The append-only build records skip the current-content rules. A per-occurrence allowlist
  (`tests/lint/public_allowlist.toml`) gives each entry a path, a rule, a line regex and a reason. An entry fails as
  stale when nothing matches it and as too broad when it covers two lines.
- **Docs.** The README is rewritten as the public face of a knowledge-search project. `docs/README.md` lists the new
  files and the lint.

## Tests

- `tests/unit/test_public_lint.py` (94 tests). The planted strings are built from joined pieces, so the test file
  passes its own lint. The tests cover:
  - one violation per rule, compounds and non-hits;
  - allowed email domains and remote `host:~/file` arguments;
  - build-record exclusions;
  - the domain allowed in config and refused under `es/`;
  - allowlist cases: passing, stale, line changed, too broad, match-anything, scoped and malformed;
  - binary and `.gz` files skipped, and which files git would publish;
  - phrases split by a hard wrap, plural forms, and a key glued by `_`;
  - hash equality with `check_spec.py`, stdlib-only imports, running as a script with `-I`, and both CI scripts
    parsing as Python 3.12;
  - the harness rule, and the CI step sitting before `scope` with no condition.
- `tests/unit/test_brand.py` (27 tests). The committed file loads and the module names are bound to it. The host and
  the problem base are checked against the spec's Appendix D.2 row. Each refusal is tested. A brand with other values
  is followed end to end: OpenAPI `servers` and `info`, problem `type` (including a routing refusal outside `/v1`),
  and the deprecation `Link` header.
- Converted: `tests/unit/test_extraction_vid.py` (the re-pin) and `tests/unit/test_eval_golden.py` (the H21 pin and
  the readout's pinned commit). No existing problem, versioning, OpenAPI or contract test changed.

## Verification

- **`make test`** (after the review fixes):
  - The lock check, ruff, format, mypy strict, the lint harness (including `public`) and the migration lint are clean.
  - pytest: 2,760 passed, 2 skipped, 1 failed. The failure, `tests/unit/test_compose.py::
    test_the_db_digest_lives_in_one_file`, comes from this machine's environment: it reads a gitignored M1.11 VM log
    under `build/`, which CI does not have.
  - `make contract`: 220 passed, 1 failed (the pre-existing case below). `shapes check --base c3c2c36`: ok.
  - `make canary`: 7 passed.
- **`python3 tests/lint/public.py`:** clean.
- **`BUILD.sh --check`:** passed (483 ids, Q 103 rows, 0 failures).
- **`gitleaks dir . --config .gitleaks.toml`** (gitleaks 8.30.1): no leaks found.
- **§2.15 third column, v1.1 → v1.2:** 14 of 15 cells unchanged; C-7 lost its framing words only.
- **`requirements.csv` and every `REQ-` row under `docs/spec_src/`:** unchanged. 03_A3's word diff shows wording
  changes only (run ledger).
- **Protected paths:** no change to `es/db/migrations/`, `docs/design/schema/`, `docs/research/data/`, 12_D1, 16_F1
  or `data/registry/`.
- **Fresh-context review.** It found one blocker: ruff's py314 target had rewritten an `except` clause into the
  3.14-only form, which would crash the CI step on Python 3.12. That is fixed, and a per-file ruff target and a 3.12
  parse test now guard it. It also found lint gaps (untracked files, hard-wrapped phrases, plurals, `_`-glued keys,
  broad allowlist entries), the D.2 wording in the brand files, and wording nits. All of these are fixed and tested
  where testable.
- **Pre-existing, not this PR's:** `tests/contract/test_endpoints.py::test_fuzzed_parameters_per_registered_endpoint`
  `[EP-01]` fails locally on the Hypothesis example `params=[('q','harbor ferry'),('KEY','')]`: the problem for an
  unknown empty parameter does not name it in `invalid_params`. It shrinks to `params=[('KEY','')]`, reproduces at
  c3c2c36 in a clean worktree, and is recorded in OPEN FINDINGS. Hypothesis uses its default profile (a random seed),
  so CI may or may not draw this case.

**Deviations:**
- The contract calls one rule the "counsel rule". The lint names it `legal-posture`, and another `earlier-design`,
  because a rule id or message containing the flagged word would flag itself.
- Some marked operator quotes are now neutral paraphrases rather than edits of the original wording. The brief's
  preamble says so.
- Size: 1,881 changed lines against the 1,900 budget (excluding generated files, `LICENSE` and the README's deleted
  lines).

| AC | Layer | Evidence |
|---|---|---|
| AC-1 | engineered | lint `legal-posture` clean (one allowlisted third-party quote); §2.15 cell diff; markers (run ledger) |
| AC-2 | engineered | `BUILD.sh --check`; status block v1.2; Q-103; `requirements.csv` and `REQ-` rows unchanged; one manifest entry; `check-build-memory.sh --staged` |
| AC-3 | engineered | lint `name-token`, `earlier-design` clean; K10 present; check_spec hashes unchanged; 03_A3 word diff |
| AC-4 | engineered | `test_brand.py`; OpenAPI byte-identical; the domain only in `config/brand.toml` |
| AC-5 | engineered | provenance grep empty; comment-only diffs plus 9d6dc7c and b8712b2; `make test` |
| AC-6 | engineered | SHA-256 equal; layout rule; gitleaks no leaks |
| AC-7 | engineered | `test_public_lint.py`; `make lint`; `test_workflows.py` |
| AC-8 | engineered | README against deliverable 7; `docs/README.md` rows |
| AC-9 | engineered | `make test`; protected-path diff empty |
| universal phase-gate AC | engineered | run ledger, ADR-025, the BUILD_INDEX row, the LEDGER entry; CI read at the boundary |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
