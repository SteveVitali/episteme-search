# ADR-025: OSS.1: public names in one config file, the public-safety lint, and a wording-only v1.2 amendment

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** OSS.1
- **Requirement ids:** none owned (wording-only amendment and repository hygiene); re-checked: Part 01's problem
  documents and versioning (M1.1a, M1.1b), Part 04 §4.15's A3 row 20 conventions, Part 11's E1 row 09 CI rule, I-7, I-8
- **Spec:** Part 02 §2.15; Part 04 §4.6; Part 11 §11.6; Appendix B (Q-20, Q-40, S-33, Q-103); Appendix D.2;
  Appendix F (OL-9)

## Context
The operator decided on 2026-12-07 (ledger GATE DECISIONS, ticket column "OSS") to make this repository public with
its git history as it is, after one ticket cleans the current files: the legal-review posture out, the private input
and the prior project unnamed, the deployment's domain and brand out of code, the ported modules' provenance comments
neutral, the standard public files added, and a CI check that keeps it so. The license is Apache-2.0. The operator's
insert brief for the ticket adds the README framing (a general knowledge-search project over recent news), the
contribution policy (issues welcome; outside pull requests not accepted at first) and the lint's rule list,
including how append-only build records are treated. Repository visibility and its settings stay the operator's
(HUMAN-H22).

## Decision
1. **Public names live in `config/brand.toml`**, read only by `es/config/brand.py` (registered in the lint harness's
   one-reader table): `public_base_url`, `registrable_domain`, `api_title`, `api_description` and
   `problem_type_base`. The reader refuses a missing or unknown key, a URL that is not `https://`, a base URL with a
   path, and a problem base without its trailing slash. Its docstring says the values are reserved strings of the
   spec (Appendix D.2), so a change is a spec amendment. The module-level names (`SERVER_URL`, `VERSIONS_URL`,
   `PROBLEM_TYPE_PREFIX`) stay importable, bound at import to the committed file; the OpenAPI builder, the problem
   renderer, the deprecation headers, `negotiate` and `create_app` take an optional `brand` argument defaulting to
   that load, which is how tests swap values. The wire output is byte-identical: the generated OpenAPI document
   equals `docs/api/openapi-2026-12-03.json`. Later public names (the MCP allowed hosts, the OAuth callback, the CORS
   origin, the webhook `User-Agent`, §7.6's host rule, the Caddyfile) become keys here, never literals.
2. **What stays project namespace, not brand:** the `Episteme-*` headers, the `x-episteme-*` OpenAPI extensions,
   `episteme_source_id`, the `es.sources.episteme` adapter and its `sources.episteme.*` settings, and every database
   name. Migration 0001 is untouched.
3. **The public-safety lint** (`tests/lint/public.py`) is standalone and standard-library only, so CI runs it with the
   runner's system Python in a step before the docs-only classification (it runs on every change), and `make lint`
   runs it as the harness rule `public` through a lazy import. It holds no literal of what it looks for: patterns are
   joined from pieces, and the private input's name tokens are compared by SHA-256 against the same set as the spec
   checker's (a unit test keeps the two equal). It reads tracked files only. Two rule classes:
   - every tracked file, build records included: key and token shapes, email addresses outside GitHub's and the
     reserved example domains, the macOS user-directory prefix, a home-relative path at a token start (a remote
     `host:`-prefixed argument is not one), a named private repository, private chat and document links;
   - current content only: the hashed name tokens (alone or in compounds, split on punctuation and camel case), the
     words for an earlier design or specification, the legal-review phrase list (the lawyer, a cap signed in place
     of one, pending lawsuits named as such, case captions against AI vendors), and the deployment domain outside
     `config/brand.toml`.
4. **Exclusions.** The current-content rules skip the append-only build records (`docs/build/`, `docs/tickets/`,
   `docs/adr/`), which quote the operator verbatim and are never rewritten (BM-HIST-01); the privacy and secret rules
   still read them. The domain rule also skips the design and research record, where the domain documents the
   configured value that requirement rows name and the spec reserves: the spec and its sources, `docs/design/`,
   `docs/research/`, the research ledger, the brief, the decomposition prompt, the outline trace, `docs/overview/`
   and the generated `docs/api/*.json`. The shipping tree has no exclusion.
5. **Allowlist policy.** Everything else is allowed only per occurrence in `tests/lint/public_allowlist.toml`: one
   exact path, one rule, a line regex that matches a distinctive part of the line (never the flagged text) and a
   one-line reason; no globs. A stale entry is a finding. At landing it holds verbatim operator words in three build
   records, one URL fixture whose host contains a space, one quotation of a third party's terms, and three dummy
   key-shaped test fixtures. `.gitleaks.toml` extends gitleaks' default rules with the same per-file, per-line policy.
6. **The amendment** is wording only (v1.1 → v1.2, Q-103): §2.15's C-7 default, Appendix B's Q-20, Q-40 and S-33 and
   Appendix F's OL-9 lose their framing and keep their substance; §4.6 says the ported gate keeps its logic and
   outputs while its header comment is neutralised and its pin records the edited file; §11.6 says the lint still
   runs on a docs-only change. The frozen inputs (the research ledger's rows, the research and design notes, the
   brief, the decomposition prompt, the outline trace, AGENTS.md) were edited on the same authority, wording only;
   operator words that changed carry the marker "[reworded for publication, OSS.1, 2026-12-07]". The removed text
   is kept nowhere in the tree. No requirement, default, budget, wire name or database name changed.
7. **Ported provenance.** Code, tests and config describe ported rules as ported, values unchanged, citing HUMAN-H21
   (whose readout names the pinned commit), and name no repository path, class or commit. Two pins were converted in
   their own commits: the extraction gate's `PORTED_SHA256` entry for the edited `benchmark_gate.py`, and the golden
   mapping's `[source]` table, which now cites `pin = "HUMAN-H21"` (its test asserts that and that the H21 readout
   names a pinned commit).
8. **Public files.** `LICENSE` is the Apache-2.0 text, byte-identical to the tokenizer's copy; `NOTICE` names "The
   episteme-search Authors" and the tokenizer's third-party notice; `SECURITY.md` routes reports through GitHub's
   private vulnerability reporting, else an issue asking for a private channel without details; `CONTRIBUTING.md`
   states the operator's policy from the insert brief. `pyproject.toml` declares `license = "Apache-2.0"`.

## Consequences
- The tree a public clone sees carries no legal-review posture, no name of the private input or the prior project, no
  personal path or address, and no secret shape outside allowlisted fixtures; CI fails a change that adds one, docs
  included.
- A deployment's public names change in one file, and a test fails if any builder hard-codes them again.
- Build records keep the operator's verbatim words; the lint allowlists the few that hold a local path, per line.
- Git history keeps the earlier text; the operator accepted that, and this ticket rewrites no history.
- A later ticket that adds a public name, a fixture with a key shape, or a quotation the lint flags must add a config
  key or a reasoned allowlist entry.

## Alternatives considered
- **Rewriting history or a fresh public repository:** rejected by the operator ("history as it is").
- **A regex that names what it looks for:** rejected; the lint and its tests would trip themselves, as the spec
  checker's design already shows.
- **Excluding the build records from every rule:** rejected; secrets and personal data must never sit in them either.
- **Leaving the domain in code with an allowlist entry per literal:** rejected; one config file is the single place a
  deployment changes, and Appendix D.2 already treats these values as reserved strings.
- **Scanning every file on disk rather than tracked files:** rejected; ignored local state (virtual environments,
  build outputs) is not published and would make the lint machine-dependent.

## Revisit trigger
Reopen when the repository's visibility changes again, when a public name must vary per deployment (a second
deployment), when gitleaks or GitHub secret scanning reports a finding the lint missed, or when an allowlist entry
cannot be written as one path and one line.
