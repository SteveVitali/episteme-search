# Run ledger — M4c.9d (the probe tells staging from production by the certificate's whole issuer)

- **Spec:** `docs/tickets/67d_M4c.9d__the-probe-reads-the-whole-issuer.md` (Part 09 §9.3 "Issuer" and "Staging CA"
  rows, §9.9 "The probe" check 2 and its note; REQ-D1-16 and REQ-F1-04 cited)
- **Base:** chain tip `build/m4c.9c-the-deployer-can-reach-the-vm` @ 60f6d46 (PR #83 merged to `main` as 597ee3b; the
  chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.9d-the-probe-reads-the-whole-issuer`, created 2026-12-26T17:35:00Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-26T17:35:00Z
- **Closed:** 2026-12-26T18:32:29Z
- **ci:** `ci: pass #84@5ee9482 (images 51986645880; test 51986645983)`

## Boundary read before the start

- `ci: pass #83@6adf440 (test 51849310787; images 51849310831)` (`ci-boundary.sh --ticket M4c.9c --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.9c)` (the pre-authorized in-order operator
  merge, GATE DECISIONS `ext:merge-in-order`). origin/main @ 597ee3b.
- `pauseRequested: false`; `blockedOn` empty. The ledger's `harness:` names this session
  (claude-code/claude-opus-5-5/headless): no switch.

## Gate status

The contract's gate block is the operator's pre-authorization of GATE DECISIONS 2026-12-24T04:17:36Z, already copied
into the contract. Here it covers only this fix's placement before HUMAN-H18 item 4's next probe. This run made no
live act:
- no SSH login to `es-vm`, no `es-probe` or `install.sh` run there, no edit of `/etc/es/host.env`;
- no `gcloud` or `pulumi` call against the project, reads included;
- no `workflow_dispatch` and no re-run;
- no connection to the public name or to an ACME endpoint;
- no merge, no H18 or checklist tick.

Run steps the gate allows, taken: Let's Encrypt's two pages and Docker's env-file syntax page read (§ Evidence log,
E1–E3); the test certificates made with the OpenSSL of the local `es-app:local` image (Debian 13.8, OpenSSL 3.5.9, the
VM's 3.5 line) under `--network none`, no pull. One more local step, outside the network: `docker compose config` on a
scratch two-line Compose file and env file (no container started), to read Compose's handling of points the page does
not state (E4).

## Deferrals read

`docs/tickets/DEFERRALS.md` read first. No `OPEN` row is closed by this ticket. Related: D-M4c.4b-2 (the live release
path; unchanged) and D-M4c.9c-1 (verified at H18, per the PHASE LOG of 2026-12-25). This run opens D-M4c.9d-1 (AC-7).

## Requirements

- R1 (d1) `parse_x509` reads the whole issuer block, in order, as `(name, value)` pairs; multi-valued RDN kept as one
  attribute under its first name; indented lines outside the block never read as the issuer's.
- R2 (d1) `CertInfo.issuer: tuple[tuple[str, str], ...]`, read-only first `organizationName` and first `commonName`
  properties (empty when absent); other fields unchanged.
- R3 (d1) No `issuer=` line, or an empty block → `ValueError` naming the issuer; missing `notAfter` → its own.
- R4 (d2) A function answers `staging` / `production` / neither: marker `(STAGING)` case-insensitive in any attribute;
  staging needs the organisation, leading marker and its space removed, exactly `Let's Encrypt`; production needs
  `Let's Encrypt` and no marker anywhere; else neither. `ISSUER` removed; `check_2` compares the answer with the
  expectation.
- R5 (d2) Production keeps `verify=True`; staging `verify=False`; a test pins both; no served-chain parsing.
- R6 (d3) Check 2's fail detail names O, CN, the answer and the expectation; its pass detail names O, CN and the CA;
  every other check's pass detail stays `ok`; line shape unchanged; no secret in a detail.
- R7 (d4) The expectation: a function reading a given path; five cases (no file, no line, empty, staging URL,
  production URL) unchanged; read as Compose's `--env-file` (duplicates, both quotes, trailing unquoted comment), a
  test per point; `_env_value`'s other caller unchanged.
- R8 (d5) The audit table, one row per place, in the PR body, this ledger and the ADR.
- R9 (d6) Tests: the conversion commit first and green; three recorded outputs; the rule by table; the pass line; the
  expectation; six mutation checks; `test_deploy_compose.py`'s probe test unchanged.
- R10 (d7) ADR-085 amending ADR-077 decision 13 by addition; `adr-index.sh docs/adr`.
- Out of scope: a spec change; `ES_ACME_DIR`'s default, Compose, Caddyfile, `caddy_lint.py`, `images.yml`,
  `es_host/deploy.py`, `install.sh`, RB-10, RB-11, the checklist, the H18 readout; `ops_check`'s certificate reading;
  a served-chain check; any live act.

## Acceptance criteria

AC-1 … AC-7 and the universal phase-gate AC, as the contract states them (layers: AC-1 to AC-5 engineered; AC-6
engineered + CI; AC-7 live-executed, deferred).

## Plan

1. Commit A (conversion, green on the old rule): `CertInfo(issuer, san, not_after)` with `organization` and
   `common_name` properties; `parse_x509` returns the pairs; `check_2` compares `cert.organization` with the old
   `ISSUER`; every test building a `CertInfo` converted (a helper `_cert(org, cn, san, end)`), the old fixture
   `O=(STAGING) Let's Encrypt` kept, the seeds' meaning kept, `test_check_2_expects_…`'s four assertions kept.
2. Commit B (the rule): `issuer_ca(cert) -> "staging" | "production" | None`; `ISSUER` removed; check 2's details;
   `parse_x509`'s errors; `expects_staging(path)` and a Compose-style env-file reader for `/etc/es/host.env`; `main`
   uses it; docstring row 2; `FakeNet.cert`'s good reading moves to the current staging chain; the recorded outputs;
   the rule's table; the pass line; the expectation's cases.
3. ADR-085, the audit, the PR body, D-M4c.9d-1, an OPEN FINDINGS line for audit row 8 through the recorder (this run is
   the chain's one writer at its close).

## Test matrix

| AC | test (tests/unit/test_es_probe.py) |
|---|---|
| AC-1 | `test_parse_x509_reads_every_issuer_attribute_in_order` (three recorded outputs + SANs + end); `test_parse_x509_refuses_an_output_without_an_issuer` (no line; empty block); `test_parse_x509_refuses_an_output_without_an_end`; `test_parse_x509_reads_only_the_issuer_block` (subject block before the issuer, recorded); multi-valued RDN row |
| AC-2 | `test_check_2_passes_each_ca_under_its_own_expectation` (current staging, older staging, unmarked-CN older staging; production) |
| AC-3 | `test_check_2_fails_a_certificate_of_the_other_ca_or_another_issuer` (table) + detail parts; `test_check_2_s_pass_line_names_the_issuer_and_the_ca` (others `ok`) |
| AC-4 | the conversion commit; `test_check_2_verifies_the_handshake_only_on_production`; `test_the_expectation_follows_es_acme_dir` (five cases); `test_host_env_is_read_as_compose_reads_it` (per point) |
| AC-5 | the six mutations, run in a copy, each failing test named in § Evidence log |
| AC-6 | `make lint`, `make pytest` (+ contract, canary as the memory notes require only for response changes: none here), the PR's `test` and `images` |
| AC-7 | D-M4c.9d-1 (live read after the merge) |

## Progress

- 2026-12-26T17:35:00Z — branch created; orient, boundary read, Load read; Let's Encrypt's and Docker's pages read;
  test certificates made and recorded.
- f3669e6 — the conversion commit (deliverable 6's first step): `CertInfo.issuer`, `parse_x509` reads the block,
  `check_2` on the old `ISSUER`; every `CertInfo` in the tests converted; 35 passed (the same 35 as at the base).
- The rule (commit B, working tree first): `issuer_ca`, check 2's details, `parse_x509`'s errors, `read_env_file` and
  `acme_staging`; 87 passed; six mutations caught (E6).
- Self-review Pass 1: `make lint` clean (ruff, ruff format, mypy over 769 files, the lint harness incl. `public`);
  `make pytest` on a fresh server (port 55447): 6279 passed, 4 skipped in 362.88 s, then the serial leg 22 passed
  (host load 17). Pass 2 in a fresh context (spec, diff and files only): no blocker; 1 should-fix, 9 nits (E7).
- Review applied: the issuer block's end pinned with a recorded `-issuer -subject` output; an inline comment needs a
  space (not a tab) before `#`; a leading byte-order mark skipped (`utf-8-sig`); `Probe.passed` out of the constructor;
  a `has_issuer` flag instead of a rescan, and the one-line issuer form pinned; the docstring's "empty"; provenance
  comments on the recorded outputs; `_env_value`'s comment; the unfollowed env-file points listed in the ADR and
  § Audit. 89 passed; ten mutations caught (E6); `make lint` clean; `pytest -n 4 tests/unit` 4409 passed, 2 skipped.
- Size: 357 insertions and 36 deletions under `ops/` and `tests/` (393 changed lines against the 350 budget; the
  tests are 263 of them). Not a split signal: one seam, no compaction, the working set well inside the window.

## Audit (deliverable 5)

`git grep -n -i "staging\|issuer\|letsencrypt\|let's encrypt"` over `ops/`, `es/`, `tests/`, `compose*.yaml`,
`.github/`, and `docs/` outside the frozen research and design notes and the eval manifests (run 2026-12-26). Hits that
are not about the CA (the monitor "staging calls", `ES_MODE=staging`, the GitHub OIDC issuer, the privacy and legal
texts naming Let's Encrypt as a processor, the overview's "Caddy, Let's Encrypt") are left out. Row form: (file:line,
what it reads, verdict, source or routing).

| # | file:line | what it reads | verdict | source or routing |
|---|---|---|---|---|
| 1 | `ops/vm/lib/es_host/probe.py:11` (docstring row 2), `:52–54` (`LETS_ENCRYPT`, `MARKER`, `CA_NAMES`; was `ISSUER`), `:157` `check_2`, `:379` `parse_x509`, `:411` `issuer_ca` | the issuer's names | **fixed** | ADR-085 decisions 1–5; `test_check_2_passes_only_the_expected_ca_s_issuer_and_names_it`, `test_parse_x509_*`; mutations M1–M4, M6 |
| 2 | `tests/unit/test_es_probe.py` (`FakeNet.cert`, the check-2 seeds, `test_check_2_expects_…`, `OPENSSL_OUTPUT`) | the old organisation `(STAGING) Let's Encrypt` as the only staging name | **fixed** | the conversion commit f3669e6 (green on the old rule), then the good reading moved to the current staging chain and the rule's table added |
| 3 | `probe.py:499` `main` → `:471` `acme_staging`; `:158`, `:502` `verify=not staging` | `ES_ACME_DIR` in `/etc/es/host.env`; unset or empty means staging | default **sound** (= `compose.prod.yaml:140`; `test_the_expectation_s_default_is_compose_prod_s`); the file reading **fixed** (`read_env_file`: last line wins, both quotes, inline comments (a space before `#`, not a tab), `export`, `:`, a leading byte-order mark; `test_the_expectation_follows_es_acme_dir_as_compose_reads_the_host_env`, `test_the_host_env_values_are_compose_s`); interpolation (`$`; Compose reads `${UNSET}` as empty, so staging), multi-line single-quoted values, an unterminated quote (Compose refuses the file) and `\` before a closing `'` **listed**: not followed, the file holds none of them, and each differs only towards the production expectation, whose verified handshake then fails a staging certificate (ADR-085 decision 6) | Docker's ".env file syntax" page (E3); Compose v2.40.3 for the two points the page does not state (E4) |
| 3a | `ops/vm/bin/es-stack:15–16`, `ops/vm/lib/es_host/deploy.py:441–443` | `--env-file release.env` then `--env-file /etc/es/host.env` | **sound** | Docker: "Later files can override variables from earlier files" (E3); `release.env` holds only `ES_REGISTRY`, `ES_APP_DIGEST`, `ES_DB_DIGEST` (`deploy.py:285`), so `ES_ACME_DIR` comes from `host.env` alone; the shell's environment would take precedence in Compose, and both callers run as root under `sudo`/systemd |
| 4 | `ops/vm/lib/es_host/deploy.py:78` `STAGING` (`:428–429`), `.github/workflows/images.yml:128–130`, `tests/images/test_caddy_adapt.py:22` | the staging directory URL handed to `caddy validate`/`adapt` | **sound** | no issuer text; a URL, not a name |
| 5 | `ops/ci/caddy_lint.py:35` `ACME_HOSTS`, `tests/unit/test_caddy_lint.py`, `tests/unit/test_client_inventory.py:180`, `tests/unit/test_compose.py:272`, `tests/fixtures/caddy/adapt-acme.json` | Let's Encrypt's directory hosts in the adapted config | **sound** | no issuer text |
| 6 | `ops/runbook/RB-11.md:14–16` (step 3), `:22–24` (§ Verify) | staging by removing the `ES_ACME_DIR` line; then checks 1–5 | **sound** after this change | check 2 then expects staging (row 3); "put the production line back" may leave two lines, which the probe now reads as Compose does |
| 7 | `ops/launch-checklist.md:46–47` (L-2, L-3), `tests/unit/test_launch_checklist.py:129–130`, `ops/runbook/README.md:35` | "on the staging CA" / "production CA", by `ES_ACME_DIR` | **sound** | no issuer text |
| 8 | `ops/vm/lib/es_host/ops_check.py:374` `VmSources.cert_not_after` (`CERT_STORE` `:286`), used by `OpsCheck.cert` `:218` | the soonest `notAfter` over `CERT_STORE/*/<host>/<host>.crt`, every issuer directory | **listed** | after H18 item 5 switches to production, the staging certificate (directory `acme-staging-v02.api.letsencrypt.org-directory`, issued 2026-12-26, about 90 days on the classic profile) stays in the store unrenewed, so `cert-days-left` (< 10 days, §9.11) would alert falsely about ten days before it ends. OPEN FINDINGS line (2026-12-26, this run's close); owner M4c.10 (reads the ops check live after the switch) or a later insert; the fix (read the directory of the issuer `ES_ACME_DIR` names, or remove the staging copy at the switch, which RB-11 and H18 item 5 would then say) is a §9.11 reading for the operator |
| 9 | Part 09 §9.11 A6 (`docs/spec_src/09_edge-deployment-ops.md:666`, open item `:856`) | Cloud Monitoring's own certificate validation | **listed** | already routed to M4c.10 ("16_F1 F8, UNVERIFIED") |
| 10 | `docs/build/readouts/HUMAN-H18.md:23` | line anchors into `probe.py` (3, 11, 48, 112, 411) | **sound** | a record, not a contract; the anchors drift (`ISSUER` at 48 is gone); not edited |
| 11 | `docs/spec_src/09_edge-deployment-ops.md:139`, `:142`, `:605`; ADR-076 decision 1; ADR-077 decision 13; design note 16_F1 | "Let's Encrypt only", `ES_ACME_DIR` selects the directory, "that CA's chain" | **sound** | no issuer attribute string; `grep -n "(STAGING)" docs/spec_src/` finds none (no erratum); ADR-085 amends ADR-077 decision 13 by addition |

## Evidence log

- E1 — `https://letsencrypt.org/docs/staging-environment/` ("Last updated: December 16, 2026"), read 2026-12-26:
  the four staging roots "are **not present** in browser/client trust stores": `O = (STAGING) Internet Security
  Research Group, CN = (STAGING) Pretend Pear X1`, `… CN = (STAGING) Bogus Broccoli X2`, `O = ISRG, CN = (STAGING)
  Yearning Yucca Root YE`, `O = ISRG, CN = (STAGING) Yonder Yam Root YR`; the intermediates' list includes
  "(STAGING) Artificial Amaranth YE1"; "These intermediates are subject to change at any time, and should not be
  pinned or trusted by any system."
- E2 — `https://letsencrypt.org/certificates/` ("Last updated: November 11, 2026"), read 2026-12-26: intermediates
  `C=US, O=Let's Encrypt, CN=YE1` (and YE2, YR1, YR2; backups YE3, YR3; retired E5–E9, R10–R14, same O); YE1's default
  chain `EE ← YE1 ← Root YE ← ISRG Root X2 ← ISRG Root X1 (Default)`; YR1's `EE ← YR1 ← Root YR ← ISRG Root X1
  (Default)`; Root YE and YR "have been submitted for inclusion in Root Program Trust Stores, but are not yet widely
  trusted".
- E3 — `https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/` § ".env file syntax",
  read 2026-12-26: `#` lines and blank lines ignored; "Delimiter separating key and value can be either `=` or `:`";
  "Spaces before and after value are ignored"; "Inline comments for unquoted values must be preceded with a space"
  (`VAR=VAL # comment` → `VAL`, `VAR=VAL# not a comment` → `VAL# not a comment`); "Inline comments for quoted values
  must follow the closing quote"; "Single-quoted (`'`) values are used literally"; "Quotes can be escaped with `\`";
  `\n`, `\r`, `\t`, `\\` in double-quoted values; "Single-quoted values can span multiple lines"; "Unquoted and
  double-quoted (`"`) values have interpolation applied"; several `--env-file`: "Later files can override variables
  from earlier files". The page names neither duplicate keys in one file nor an `export` prefix.
- E4 — local `docker compose config` (Docker Compose v2.40.3-desktop.1), a scratch service with
  `A: ${ES_ACME_DIR:-STAGING_DEFAULT}`, the shell's `ES_ACME_DIR` unset: `ES_ACME_DIR=first` then `=second` → `second`
  (the last line wins); `=first` then `=` → the default; `'single'` → `single`; `"double"` → `double`;
  `val # comment` → `val`; `val# kept` → `val# kept`; `"val" # c` → `val`; `export ES_ACME_DIR=exp` → `exp`;
  `ES_ACME_DIR: colon` → `colon`; `  ES_ACME_DIR = spaced  ` → `spaced`; `# ES_ACME_DIR=…` → the default; `=` and
  `=''` → the default.
- E5 — the recorded `openssl` outputs: `es-app:local` (Debian 13.8, OpenSSL 3.5.9), `--network none`; a throwaway P-256
  CA per issuer (subjects `/C=US/O=Let's Encrypt/CN=(STAGING) Artificial Amaranth YE1`, `/C=US/O=Let's Encrypt/CN=YE1`,
  and a multi-valued `/C=US/O=Let's Encrypt+OU=(STAGING) Unit/CN=YE1`), each leaf `CN=search.example.test` with SAN
  `DNS:search.example.test`; `openssl x509 -inform DER -noout -issuer -enddate -ext subjectAltName -nameopt multiline`
  printed once and pasted into the test (no key or PEM committed; the scratch directory is outside the repository).
  The multi-valued RDN prints as one line, `organizationName = Let's Encrypt + organizationalUnitName = (STAGING) Unit`.
  `-subject -issuer` prints the subject block first, so its indented `organizationName` precedes the issuer's.
- E6 — mutations, each in an `rsync` copy of the tree (no `.git`, `.venv` or `__pycache__`), the worktree's
  `.venv` Python with the copy on `PYTHONPATH`, restored after each (89 passed on the restored copy). Failing tests, by
  mutation (the check-1, 3–9 seed failures M1 and M2 also cause are left out: the good reading itself fails):
  - M1 the old organisation-only rule restored (`{"(STAGING) Let's Encrypt": staging, "Let's Encrypt": production}`):
    33 failed, among them `test_check_2_passes_only_the_expected_ca_s_issuer_and_names_it[production expected-the
    current staging chain (marker in CN)]` (a staging certificate passing the production expectation),
    `[…-the marker in OU only]`, `[…-the marker in lower case]`, `test_check_2_s_fail_line_is_the_one_h18_item_4_needed`;
  - M2 the marker read from the organisation only: 33 failed, among them `[staging expected-the current staging chain
    (marker in CN)]`, `test_check_2_s_pass_line_names_the_issuer_and_the_ca_and_the_others_read_ok`;
  - M3 the marker read from the common name only: 6 failed: `[… -the marker in OU only]` and `[… -the older staging O,
    an unmarked CN]` and `[… -the marker in O only]`, under each expectation;
  - M4 a case-sensitive match: 2 failed, `[… -the marker in lower case]` under each expectation;
  - M5 production's `verify=True` dropped: 2 failed, `test_check_2_verifies_the_handshake_only_on_production` and
    `test_check_2_expects_the_staging_chain_while_es_acme_dir_names_it_and_verifies_production`;
  - M6 the pass detail reduced to `ok`: 8 failed, the table's seven pass rows and
    `test_check_2_s_pass_line_names_the_issuer_and_the_ca_and_the_others_read_ok`;
  - M7 (review 1) the issuer block never ends: 1 failed, `test_parse_x509_reads_every_issuer_attribute_in_order_the_sans_and_the_end[the subject's block after]`;
  - M8 (review 2) a tab starts an inline comment: 1 failed, `test_the_host_env_values_are_compose_s`;
  - M9 (review 3) a byte-order mark kept: 1 failed, `…_as_compose_reads_the_host_env[a byte-order mark]`;
  - M10 the first line of a key wins: 2 failed, `…[last line wins]`, `…[a last empty line wins]`.
- E7 — Pass 2 (fresh-context subagent; spec, diff and files only; it re-ran the conversion commit's tests in a copy,
  35 passed, rebuilt the multi-valued output byte for byte on OpenSSL 4.1.0, and compared `read_env_file` with local
  Compose on edge inputs): should-fix 1, the block's end untested when another header follows (a mutation passed all
  87); nits: a tab before `#` read as a comment where Compose keeps it; a byte-order mark hiding the first key;
  interpolation, an unterminated quote and `'a\\'` not matched (each fails towards the production expectation);
  `passed` settable from the constructor; a rescan for `issuer=`; two env readers side by side; the docstring's
  "empty"; provenance comments; 370 changed lines against 350. Re-checked here on Compose v2.40.3: `prod\t# c` → the
  value keeps `\t# c`; a BOM-prefixed line → `prod`; `${UNSET}` → the default. All applied (§ Progress), the
  divergences listed.

## Gap table

Rebuilt from the contract's deliverables 1–7, AC-1 to AC-7, the out-of-scope list and the invariants; diffed against
§ Requirements (no drift) and the code on disk.

| item | required layer | achieved layer | status | evidence | if not met |
|---|---|---|---|---|---|
| d1 issuer read whole, in order; multi-valued RDN one attribute; the block's end | engineered | engineered | met | `probe.py:379` `parse_x509`; `test_parse_x509_reads_every_issuer_attribute_in_order_the_sans_and_the_end` (5 recorded outputs incl. subject before and after); M7 | |
| d1 `CertInfo.issuer` pairs + `organization`, `common_name` (empty when absent); used only by probe.py and its test | engineered | engineered | met | `probe.py:84–97`; `test_parse_x509_reads_the_ca_of_each_recorded_issuer`; `git grep CertInfo` | |
| d1 errors: no `issuer=`, empty block (message names the issuer), missing `notAfter` its own; check 2 fails with it | engineered | engineered | met | `probe.py:402–407`; `test_parse_x509_refuses_an_output_without_an_issuer_or_an_end` (separate inputs; `Unnamed` net → `ValueError: openssl printed an issuer with no attribute`) | |
| d2 the rule: marker in any attribute, case-insensitive; staging O less a leading marker; production no marker; else None; `ISSUER` gone | engineered | engineered | met | `probe.py:411` `issuer_ca`; `ISSUERS` table × both expectations (26 cases); M1–M4 | |
| d2 production root = verified handshake; pin both; no served-chain parsing | engineered | engineered | met | `probe.py:158` unchanged; `test_check_2_verifies_the_handshake_only_on_production`; M5 | |
| d3 fail detail O, CN, answer, expectation; pass detail O, CN, CA; others `ok`; line shape unchanged; no key | engineered | engineered | met | `check_2`; `test_check_2_passes_only_the_expected_ca_s_issuer_and_names_it`, `test_check_2_s_pass_line_names_the_issuer_and_the_ca_and_the_others_read_ok`, `test_check_2_s_fail_line_is_the_one_h18_item_4_needed`; M6 | |
| d4 the expectation as a function of a path; five cases unchanged; = compose.prod.yaml | engineered | engineered | met | `probe.py:471` `acme_staging`; the five first rows of `test_the_expectation_follows_es_acme_dir_as_compose_reads_the_host_env`; `test_the_expectation_s_default_is_compose_prod_s` | |
| d4 Compose's reading: duplicates, both quotes, trailing unquoted comment, a test per point, the page cited; unmatched points listed; `_env_value`'s other caller unchanged | engineered | engineered | met | `read_env_file`; the rows "last line wins", "a last empty line wins", "single quotes", "double quotes", "an unquoted comment", "a quoted comment", and `test_the_host_env_values_are_compose_s`; ADR-085 decision 6; § Audit row 3; M8–M10; `_env_value` body unchanged (`git diff`) | |
| d5 the audit, one row per place, in the PR body, this ledger and the ADR | engineered | engineered | met | § Audit (11 rows + 3a); ADR-085 § The audit, in short; `docs/build/pr/M4c.9d.md` | |
| d5 row 8 routed through the recorder | engineered | engineered | met | LEDGER OPEN FINDINGS line (this run's close commit) | |
| d6 conversion commit first, green | engineered | engineered | met | f3669e6: 35 passed; the next commit moves `FakeNet.cert` to the current staging chain | |
| d6 recorded outputs, three issuers, version and platform named, SAN the test host, no PEM | engineered | engineered | met | `OPENSSL_OUTPUT` (kept), `CURRENT_STAGING_OUTPUT`, `PRODUCTION_OUTPUT` (+ multi-valued, subject before/after); E5. Made on `es-app:local` (python:3.14-slim-trixie, Debian 13.8, OpenSSL 3.5.9) rather than `debian:trixie-slim` (not present; no pull): the same Debian release and OpenSSL 3.5 line | |
| d6 the rule by table, the pass line, the expectation, six mutations | engineered | engineered | met | E6 (ten mutations, each failing named tests) | |
| d6 `test_deploy_compose.py`'s probe test unchanged | engineered | engineered | met | file not touched; it runs checks 4–9 only through `Probe(net, HOST, "127.0.0.1", …, probe_api_key=None, local=True)`, which the change keeps (the new `passed` field is `init=False`); not run locally (nightly's `deploy` job, D-M4c.4b-1) | |
| d7 ADR-085, amends ADR-077 decision 13 by addition; `adr-index.sh docs/adr` | engineered | engineered | met | `docs/adr/ADR-085-…`; `docs/adr/README.md` regenerated (one row added); ADR-077 not edited | |
| AC-1 | engineered | engineered | met | as d1 rows | |
| AC-2 | engineered | engineered | met | `ISSUERS` rows "the current staging chain", "the older staging chain", "the older staging O, an unmarked CN" under staging; "a production chain" under production | |
| AC-3 | engineered | engineered | met | the table's fail rows under the other expectation, each detail asserted whole; the pass line test (the other eight `ok`) | |
| AC-4 | engineered | engineered | met | f3669e6; the converted tests green on the new rule; the expectation tests; the verification pin | |
| AC-5 | engineered | engineered | met | E6: M1 (the old organisation-only rule) fails `…[production expected-the current staging chain (marker in CN)]` and `test_check_2_s_fail_line_is_the_one_h18_item_4_needed` | |
| AC-6 | engineered, CI | engineered (CI at close) | met | § Audit; `make lint` clean; `make pytest` green; the PR's `test` and `images` (the `ci:` line at close) | |
| AC-7 live read | live-executed | engineered | met-engineered(D-M4c.9d-1) | tickets never merge; no PR check runs on `es-vm` | D-M4c.9d-1 (owner: the orchestrator at HUMAN-H18 item 4, after the merge) |
| phase-gate AC | agentic | engineered | met | dates from `date -u`; CI read at close; layers stated; no living-record pin (the tests assert recorded outputs and rules only); protected records only appended; gate words verbatim in the contract; harness in this header | |
| out of scope: no spec, Compose, Caddyfile, `caddy_lint.py`, `images.yml`, `deploy.py`, `install.sh`, runbook, checklist, readout, `ops_check` change; no served-chain check; no live act | — | — | met | `git diff --stat 60f6d46`: only `probe.py`, `test_es_probe.py`, ADR-085, the ADR index and build memory; § Gate status | |
| I-5 no network in tests; I-8 no secret; privacy | — | — | met | the tests use recorded text and `tmp_path`; no key or PEM committed; no project id, registry host or login in any file | |

## Evidence report

1. **PR:** https://github.com/SteveVitali/episteme-search/pull/84 (base `main`; head 5ee9482; the conversion f3669e6).
2. **Acceptance criteria:** AC-1 to AC-6 and the phase-gate AC `met` at `engineered` (AC-6 also CI); AC-7
   `met-engineered(D-M4c.9d-1)`, owed at HUMAN-H18 item 4 after the merge (§ Gap table).
3. **Gap analysis:** the gap walk found no unmet row after the first implementation. The independent review found
   one should-fix (no test pinned the issuer block's end when another header follows) and three Compose divergences
   (a tab before `#`, a byte-order mark, the unfollowed points); all closed with a test or listed (E7, § Progress).
4. **Verification:** unit file 89 passed; ten mutations caught (E6); `make lint` clean; `make pytest` 6279 passed,
   4 skipped + serial 22; `pytest -n 4 tests/unit` after the fixes 4409 passed, 2 skipped. Not run here:
   `tests/images/test_deploy_compose.py` (nightly; its `Probe` call is unchanged) and AC-7 (live).
5. **Deviations:** the recorded outputs were made on `es-app:local` (Debian 13.8, OpenSSL 3.5.9) rather than
   `debian:trixie-slim`, which was absent and would have needed a pull; size 393 changed lines against 350 (tests
   263). ADR-085 records the decisions the contract owns.
6. **CI:** `ci: pass #84@5ee9482 (images 51986645880; test 51986645983)`.
