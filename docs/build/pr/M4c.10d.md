# M4c.10d: launch before the legal entity, and answer labels settled by the model

Implements `docs/tickets/72d_M4c.10d__launch-before-the-legal-entity-and-model-settled-labels.md` (a run-time insert,
row 72d, after M4c.10c and before HUMAN-H19). Spec v1.11: Part 02 §2.9, §2.10, §2.14; Part 08 §8.8, §8.10; Part 09
§9.11, §9.13; Part 10 §10.7, §10.10, §10.15; Part 11 §11.8, §11.9, as Q-112 and Q-113 amend them. Decision record:
ADR-090.

Base: `main`. The branch carries the chain tip's commits after the last merge (the insert of this ticket, the
deploy-under-load test repair 0973698 with the known-item score in the log, and the nightly read); they land with this
PR.

- **Requirement ids:** none owned. Brought into line as amended, named, not stamped: REQ-B2-23 (waived until the entity
  exists; the alert half), REQ-C6-27 (the stand-in rule), REQ-D1-32 (HP-9 waived); REQ-D3-04, REQ-D3-11, REQ-F3-08,
  REQ-F3-13, REQ-F3-15 (the model settlement). Cited: REQ-D1-27, REQ-C6-29.
- **DEFERRALS:** opened D-M4c.10d-1 (P: the operator's three-key `es-legal` version, after the deploy), D-M4c.10d-2
  (P: the operator's approval of the changed texts; H14 block 161c63ee03fd), D-M4c.10d-3 (V: one deploy in
  D-M4c.10c-2's window, after HUMAN-H19's backfill, on the operator's yes), D-M4c.10d-4 (H: H7's four items settled by
  the model and M3.9's return pass). Notes appended to D-M4b.4-1, D-M4b.4-2, D-M4c.3b-2, D-M3.9-2, D-M4c.10c-2. None
  closed.
- **Production:** none. No SSH, no `es-admin` against production, no `deploy.yml`, no `workflow_dispatch`, no Secret
  Manager read or write, no `terms publish`, no mail alias. No `claude` session was started, by the worker or a test,
  and no paid call was made.

## Summary

### Part A: launch before the legal entity (Q-112)

- **`es-legal` holds three keys:** `ENTITY_NAME`, `LEGAL_EMAIL`, `MAIL_PROVIDER`. `{{PRIVACY_EMAIL}}` and
  `{{ABUSE_EMAIL}}` render the one address. Start-up also accepts the five retired keys, so this release starts on
  production's eight-key stand-in, and never renders them.
- **The launch check's stand-in rules**, one line a rule, naming no value: a retired key; `LEGAL_EMAIL` at a reserved
  domain (RFC 2606, RFC 6761) or not one `local@domain`; a value that says it is pending; a set `dmca_registered` while
  the pages say no agent is registered. Production's stand-in passes start-up and fails the launch check.
- **New text versions `2026-12-30`** of the Terms, Privacy and Acceptable Use. The 2026-12-22 files are byte-identical
  to `main`'s. The operator is an individual. The texts claim no company, agent, registration or safe harbor, say no
  agent is registered yet and give the one address. The governing-law clause is gone, and Privacy states the shared
  Anthropic key and the settlement use. The AUP changes only its two address sentences. `/legal` says the same.
- **"No agent registered" is one representation:** `dmca_registered = ""`. The `dmca-designation` row is quiet with
  no date and alerts from the 60th day before a set date's end. `domain-registration` is unchanged.
- **`effective`:** `terms publish` records each version's effective date in the versions value. Pages show it, never
  the file name as a date. A never-published older draft is neither listed nor served, and a value written before
  `effective` existed still parses. On the launch day: `es-admin terms publish terms|acceptable-use|privacy
  2026-12-30 --effective <launch day>` (HP-14), with no rename.
- **The one reply and RB-12** end "<the operator's name>, operator of Episteme search".
- **The launch checklist:**
  - HP-9 and L-8 are waived with their GATE DECISIONS times, never done, and tied to `config/ops.toml` by the test;
  - HP-C6-2 is the one address;
  - the separate-workspace rows stay open as a GATE-G3 finding for the operator.

### Part B: answer labels settled by the model (Q-113)

- **`model-settlement:claude-opus-5.5-xhigh@settle-model-1`** is a sixth labeler kind. It is a model label and maps to
  a model's provenance, never the operator's.
- **`es-eval settle-model run --dir DIR`** takes three fresh, tool-less print-mode sessions per packet nobody has
  settled, at Opus 5.5 `xhigh`. It goes through `reference`'s `session_command`, `session_environment` and
  `run_session` and reuses `label`'s refusals: the H5 marker, no Anthropic key, no `apiKeyHelper`.
  - The prompt is blind: the sentence and its passages only, audited with the labelers', judge's and answering model's
    strings, the item id and the rendered labels forbidden.
  - Each read is written whole or not at all, so a stopped run resumes. A non-zero exit stops the loop.
- **`import`** checks each read and refuses any that fails: a fresh session, Opus 5.5, `xhigh`, the schema, and a
  prompt hash equal to the command's own prompt for its packet. It then appends the two-of-three settlement to
  `model-settlements.jsonl`. The citation verdicts come from the operator key's own function (`settled_as`). With no
  two reads alike, the unit stays unsettled. The reads-file schema (`es-model-read/1`) is in the module docstring and
  ADR-090.
- **`consensus()`:** an operator row replaces the model's, an `x` included; the model row is kept.
- **Reports:**
  - Pass 2 reads both files.
  - The run report and the judge's calibration report print the banner, the labeler value, the two counts and "Claude
    Opus 5.5 settled <n> of the labelers' disagreements; Claude also wrote the answers being judged."
  - The run report writes its unsettled flags as packets for `settle-model` and `settle`.

## The separation sweep (AC-6)

Every line of the current content that said or relied on evaluation having its own Anthropic key or workspace:

| Where | Finding | Done |
|---|---|---|
| `legal/privacy/2026-12-30.md` | the processors rows named no evaluation use of the service's own key | corrected: the Anthropic API row and the shared-key sentence |
| `eval/vendor_passes.toml` `[anthropic] conditions` | "a separate evaluation key, never the product workspace's" | corrected: one key and workspace, with the three GATE DECISIONS times (no code parses `conditions`) |
| `eval/es_eval/keys.py` docstring | "No key reaches … Secret Manager, the VM" | corrected: the shared key is also the product's Anthropic secret (the secret's name is not written under `eval/`, `test_eval_isolation`) |
| `eval/README.md` | the same | corrected, as above |
| `ops/runbook/RB-07.md` step 2 | Console spend compared alone: evaluation's spend under the shared key reads as a "false incident" | corrected: the month's `eval/ledger.jsonl` Anthropic rows are subtracted |
| the spec, the research ledger, HUMAN markers, ADRs, executed contracts | state the old design | left alone: they change only by the amendment protocol or by addition (ADR-090 amends by addition) |
| HP-7, L-4, the budget limit, Recorded values; GATE-G3 row 10 | the separate workspace | left open: a GATE-G3 finding for the operator, not done and not waived here |

## Pins converted (BM-TEST-01)

- **2f9701d (Q-112):**
  - the eight-key tests;
  - the 2026-12-22 content tests moved to the 2026-12-30 versions;
  - the `{{GOVERNING_LAW}}` and `{{DMCA_AGENT}}` presence pins;
  - the reply's last line (`test_legal_rules.py`);
  - the launch check's passing case on invented values (now built at run time);
  - "HP-9 blocks launch";
  - the DMCA alert on an unset date (`test_ops_check.py`, two tests);
  - `test_runbook_rb12.py`'s two template tests;
  - the canary's and the console tests' `/legal/<doc>/2026-12-22` paths;
  - the versions-value equality pins, which now include `effective` (`test_terms.py`, `test_console_public.py`).
- **cc60528 (Q-113):** the labeler vocabulary pin (`test_eval_golden.py`: six kinds).
- No other assertion was loosened.

## The approval question (AC-7)

`docs/build/readouts/HUMAN-H14.md` ends with an agent-drafted block, sha256 prefix **161c63ee03fd**. It holds:
- the exact `git diff --no-index` of each text and `git diff 10a2158 -- legal/index.md`;
- one line per token, saying what it renders, with no value;
- the questions: approve each changed text and `/legal`; "we" or "I"; whether `/legal` may go live with the deploy
  before that approval.

Nothing in it is ticked or answered.

## Acceptance criteria → evidence

| AC | Layer | Status | Evidence |
|---|---|---|---|
| AC-1 | engineered | met | `test_legal_texts.py` (parse, aliases, each stand-in rule, the stand-in shape's three lines); 3 mutations |
| AC-2 | engineered | met | content checks; each `{{ENTITY_NAME}}` sentence quoted in the run ledger; 2026-12-22 files byte-identical; public lint clean |
| AC-3 | engineered (live in D-M4c.10d-3) | met | `tests/db/test_ops_check.py`; mutation |
| AC-4 | engineered | met | `test_terms.py`; `tests/db/test_legal_pages.py`; 2 mutations |
| AC-5 | engineered | met | `test_legal_rules.py`, `test_runbook_rb12.py`, `test_launch_checklist.py` |
| AC-6 | agentic | met | the sweep table above |
| AC-7 | engineered (human-completed in D-M4c.10d-2) | met | H14 block 161c63ee03fd, nothing ticked or answered |
| AC-8 | engineered | met | `test_eval_settlemodel.py` (fake runner, `subprocess` refused), `test_eval_golden.py`; 4 mutations |
| AC-9 | engineered | met | the report tests; mutation |
| AC-10 | engineered, CI | met locally; the PR's checks below | pins 2f9701d, cc60528; ADR-090 indexed; verification below |
| AC-11 | live-executed, deferred | met-engineered (D-M4c.10d-1..4) | four rows opened, five notes |

## Verification

- `make lint`: clean (ruff, format, mypy over 781 files, and the lint harness with `public`).
- `make pytest`: 6527 passed, 4 skipped, 1 failed.
  - The failure, `test_compose.py::test_the_db_digest_lives_in_one_file`, is caused by two gitignored `scratch/`
    files that an earlier session left in this worktree. CI has none. The test reports no other holder of the digest.
  - The serial leg, run by hand: 22 passed.
- `make contract`: 455 passed. `make canary`: 18 passed.
- After the review's fixes, the eval suites (`tests/unit/test_eval_*`, `tests/db/test_eval_*`) and the CLI tests: 952
  passed, 1 skipped.
- Mutation checks: eleven, each caught by a named test (run ledger).
- Self-review in a fresh context. It found:
  - a later run report rewriting the packets file, which broke `import` and the operator's screen: fixed, packets are
    now only added;
  - an operator `x` counted as a settlement: fixed;
  - the run id forbidden only through `--forbid`: fixed, the work directory's run id is now forbidden by default.

  ADR-090's addendum records the three.
- Not run: `make eval-replay-measure`. No path the replay calls changed.
- **The PR's checks:** `ci: pass #89@3a14050` (test 52736102448, images 52736102485, eval-replay 52736102383; read with `ci-boundary.sh --pr 89` at 2026-12-30T11:11:14Z).

## Size

About 2,200 changed lines outside `docs/`, against the contract's 1,600:
- code ≈ 900;
- tests ≈ 1,060;
- the three new text versions ≈ 240, mostly copies of the approved texts.

The model-settlement command's tests (fake sessions, 14 forbidden strings, 11 import refusals) account for most of the
excess.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
