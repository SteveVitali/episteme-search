# ADR-090: M4c.10d: launch before the legal entity, and answer labels settled by the model

- **Status:** Accepted
- **Date:** 2026-12-30
- **Ticket:** M4c.10d
- **Requirement ids:** none owned. Brought into line as amended (Q-112, Q-113), not stamped: REQ-B2-23 (waived until
  the entity exists; the alert half), REQ-C6-27 (the stand-in rule), REQ-D1-32 (HP-9 waived); REQ-D3-04, REQ-D3-11,
  REQ-F3-08, REQ-F3-13, REQ-F3-15 (the model settlement). Cited: REQ-D1-27, REQ-C6-29.
- **Spec:** v1.11. Part 02 §2.9, §2.10, §2.14; Part 08 §8.8, §8.10; Part 09 §9.11, §9.13; Part 10 §10.7, §10.10,
  §10.15; Part 11 §11.8, §11.9 rows 11, 12, 15; Appendix B Q-112, Q-113
- **Amends by addition (none edited):** ADR-069, ADR-070 (decisions 1 to 4), ADR-075, ADR-080, ADR-087 (decision 12),
  ADR-054, ADR-058.

## Context

Q-112 (2026-12-30): the service launches while the operator is a person, before the legal entity, and without a DMCA
designated agent. HP-9 and L-8 are waived by the operator (GATE DECISIONS 2026-12-30T07:54:23Z, 07:55:48Z), one
contact address takes every kind of request, and the evaluation keeps sharing the product's Anthropic key (GATE
DECISIONS 2026-12-24T04:17:36Z, 2026-12-30T07:46:22Z). Q-113 (2026-12-30T07:35:59Z): no human answer labelling for
now; three blind reads by Claude Opus 5.5 at `xhigh` settle the answer labelers' disagreements until the operator does,
and HUMAN-H7 stays open. The release running in production reads an `es-legal` of eight keys and refuses to start
without them, and HUMAN-H19's backfill is running, so this release must start on the stand-in production holds today.

## Decision

1. **`es-legal`'s key set is three:** `ENTITY_NAME`, `LEGAL_EMAIL`, `MAIL_PROVIDER` (`es/console/legal.py`
   `PLACEHOLDERS`). `{{PRIVACY_EMAIL}}` and `{{ABUSE_EMAIL}}` render `LEGAL_EMAIL`'s value (`ALIASES`), so every text
   keeps the token names the spec lists. `DMCA_AGENT`, `DMCA_REGISTRATION_DATE` and `GOVERNING_LAW` are known tokens with
   no value (`UNSET`): a page that uses one keeps its `{{…}}` and fails the launch check.
2. **Start-up accepts the five retired keys, and never renders them.** `parse_values` takes the three keys plus any of
   `RETIRED` and refuses any other key, naming keys, never values. Requiring exactly three at start-up would make this
   release's deploy, and with it M4c.10c's (D-M4c.10c-2), wait for the operator's new `es-legal` version. The launch
   check, not start-up, refuses a stand-in (§8.10: launch fails).
3. **The stand-in rules** (`stand_in_problems`, run by `launch_check`), one problem line a rule, naming no value:
   (a) a retired key is still present; (b) `LEGAL_EMAIL` is at a reserved domain (RFC 2606, RFC 6761: the top-level
   names `test`, `example`, `invalid`, `localhost`, a bare one included, and `example.com`, `example.net`,
   `example.org` with their subdomains); else (c) it is not one `local@domain` with a dotted domain of non-empty labels;
   (d) a value says it is pending (`pending`, `tbd`, `todo`, `placeholder` as whole words, any case, or `HUMAN-H`);
   (e) `[renewals] dmca_registered` is set while the pages say no agent is registered. Production's eight-key stand-in
   (`Pending (HUMAN-H13)`, `.invalid` addresses) passes start-up and fails (a), (b) and (d). The invented values of the
   local stack fail (b) only, as intended.
4. **"No agent registered" is one representation:** `dmca_registered = ""` in `config/ops.toml`. The pages say it in
   words (Terms, `/legal`; the launch check refuses a set date while they do, rule 3e); the ops check reads the empty
   date as nothing to renew, so `dmca-designation` is quiet (`renewals`' `unset_alerts` False), while a set date alerts
   from the 60th day before its three-year end as before. `domain-registration` still alerts on no date.
5. **`effective`:** the versions value in `policy_config` gains a map `effective` (version → effective date).
   `terms publish` records the version's date in it; pages show "Effective <date>" and a listing "(status, effective
   <date>)", never the file name as a date. A value written before the map existed parses with an empty map and is
   served without dates (no migration: the member is inside the jsonb, and no migration constrains or seeds its
   members). A version is named by the day it was written. The launch day needs only
   `es-admin terms publish terms|acceptable-use|privacy 2026-12-30 --effective <launch day>` (HP-14); no file is
   renamed, no image built.
6. **The unpublished-draft rule.** A page lists and serves a version only if it is the newest on disk or published (in
   `effective`, or named by `current`, `required` or `next`); another is 404. A pending `next` replaced before it took
   effect leaves `effective`, so it is hidden too. The contract said such a version stays "listed as a draft"; it is
   older than its replacement and was never in force, so §8.10's never-published rule wins (the tested behaviour).
7. **The texts.** New versions `legal/terms/2026-12-30.md`, `legal/privacy/2026-12-30.md`,
   `legal/acceptable-use/2026-12-30.md`; the 2026-12-22 files are byte-identical. The operator is "{{ENTITY_NAME}}, an
   individual"; no company, agent, registration or safe harbor is claimed; no designated agent is registered yet and
   notices go to `{{LEGAL_EMAIL}}`; the governing-law clause is removed; Privacy states the shared Anthropic key and the
   settlement use. The AUP changes only its two address sentences (one now reads "…go to the same address, as the
   legal page says"). `/legal` says the same. The one reply (`es/shell/legal.py`, RB-12) ends "<the operator's name>,
   operator of Episteme search"; the agent's line returns with a registration.
8. **The checklist.** HP-9 and L-8 are "waived by the operator until the entity exists" with their GATE DECISIONS
   times, Done `n/a`, never `[x]`, and the test ties them to `load_ops().dmca_registered`. HP-C6-2 is the one address.
   The separate-workspace rows (HP-7, L-4, the budget limit, Recorded values) and GATE-G3 row 10 are not touched: the
   operator's waiver of the separate key is a GATE-G3 finding for the operator, not done and not waived here.
9. **The separation sweep** found five places that said or relied on evaluation having its own key or workspace:
   the privacy text, `eval/vendor_passes.toml`'s `[anthropic] conditions`, `eval/es_eval/keys.py`'s docstring,
   `eval/README.md`, and RB-07 step 2 (which now subtracts the month's `eval/ledger.jsonl` Anthropic rows from the
   Console spend, so evaluation's spend is no "false incident"). All five are corrected. The spec, records, HUMAN markers
   and ADRs that state the old design are left alone (amended by addition only). No code parses `conditions`.
10. **The labeler value** `model-settlement:claude-opus-5.5-xhigh@<prompt>` is a sixth kind (`golden._LABELERS`,
    `LABELER_KINDS`); its model part is fixed, as `reference`'s is. It is a model label (the banner applies) and maps
    to `llm_only`, `model_id`/`model_version` from the value, `double_disagree_adjudicated` with the value as adjudicator
    and the two-of-three rule as rationale: never `annotator_id="operator"`, never `human`.
11. **The rule and the record.** Three reads; the settlement is the label at least two give, its citation verdicts
    from `labels.settled_as`, the very function the operator's key uses (factored out of `_chosen`). No two alike
    leaves the unit unsettled (unsupported in gates, out of the judge's calibration, as an operator `x`). Fewer than
    three valid reads is no settlement. A `ModelSettlement` row (item, unit, sentence hash, labeler value, prompt
    version, each read's label, model, effort, time, session id and prompt hash, the settled label or null, its time) is
    appended to `model-settlements.jsonl` beside `settlements.jsonl`, outside git, never rewritten.
12. **Precedence** in `consensus()`: an operator row of the same `(item_id, unit, sentence_sha256)` beats a model row,
    an `x` included; a model row beats nothing; `Reference.labeler` names who settled. Order of the rows does not
    matter.
13. **The command** `es-eval settle-model` (`eval/es_eval/settlemodel.py`). `run --dir DIR [--forbid S]…`: three fresh
    print-mode sessions a packet nobody has settled, through `reference`'s `session_command`, `session_environment`,
    `run_session` and the refusals of `label` (`check_marker`, `check_environment`, `check_settings`); each read whole
    or not at all in `DIR/model-reads/<item>-<unit>-<hash12>-r<n>.json`, `.err` beside one that erred, a non-zero exit
    stops the loop. **Blind prompt** `eval/prompts/settle-model-1.md`: the sentence (`[output sentence]`) and its
    numbered passages (`audit.PacketPassage`, a new part admitted for Answer labels only, with
    `audit.settlement_payload`), audited with forbidden: both labelers' and the judge's roles, models and prompts, the
    item id, each label as the operator's screen renders it, the answering model (`load_llm().model`) and every
    `--forbid` string. Read schema `{"label": <one of the four>}`. `import --dir DIR [--reads FILE]` refuses, at the
    first, a read that is not of schema `es-model-read/1`, has no packet, is not numbered 1 to 3 or repeats a number,
    is of another prompt version or effort, carries a prompt hash other than the one `prompt_for` builds for its packet
    now, holds an error or an answer outside the schema, answered as another model than Opus 5.5, or records no fresh
    `session_id` or one already used.
14. **The reads-file schema** (`es-model-read/1`, documented in the module docstring): JSON lines, one object a read,
    the same object `run` writes: `schema`, `item_id`, `unit`, `sentence_sha256`, `read` (1 to 3), `prompt_version`,
    `prompt_sha256`, `model_requested`, `effort`, `read_at`, and `session` (the session's own `claude -p
    --output-format json` output). It is how D-M4c.10d-4's reads come in; the worker never looked for them.
15. **The disclosure** (`labels.disclosure`): after the banner, "Settlements: <o> by the operator, <m> by the model
    (<labeler value>)", "; <u> left unsettled, no two of the model's 3 reads alike" when any, then "Claude Opus 5.5
    settled <m> of the labelers' disagreements; Claude also wrote the answers being judged." None without a model row.
    The run report (`runreport.labelled_by`: the value and its count under `labelers`, the disclosure in `banner`, so
    M3.8's report schema is unchanged) and the judge's calibration report (`passtwo.banner_with`; `left_out_why` no
    longer says H7 is deferred once a model row covers a unit) print it. `passtwo._settlements` reads both files. A
    run report writes its unsettled flags as packets to the run's `h7` directory (`runreport.write_open_flags`; nothing
    when none is left), for `settle-model run` and `settle`.

## Consequences

- This release starts on production's stand-in and on the operator's later three-key version alike. The launch check
  keeps failing until D-M4c.10d-1 (the values), D-M4c.10d-2 (the approval of the changed texts; H14 readout block
  161c63ee03fd) and D-M4b.4-2 (the publish).
- A DMCA registration later needs a new text version, a set `dmca_registered` and a spec change; rule 3e and the test
  of the checklist make a half-done registration visible.
- A model settlement is labelled as such everywhere a report rests on one; an operator settlement made later wins
  without rewriting the model's row.
- **Live-unverified:** the deploy of this merge and `/legal` as served (D-M4c.10d-3); the operator's `es-legal`
  version (D-M4c.10d-1); the twelve real sessions and the import of H7's four items (D-M4c.10d-4); the quiet
  `dmca-designation` row on the VM (D-M4c.10d-3 step 4).

## Alternatives considered

- **Rename the approved files to the launch date** (ADR-070 decision 2): needs a file rename, an image and a deploy
  at launch; `effective` needs only the publish.
- **Exactly three keys at start-up:** blocks this release's deploy on the operator's new secret version.
- **A sentinel DMCA date or a "pending" flag** to quiet the alert: a new state that could outlive the waiver; the empty
  date already means "none registered" and the launch check pins it to the texts.
- **A new report member for the settlement counts:** changes M3.8's answer-report schema; the banner string carries it.
- **Showing the readers the labelers' labels** (a tie-break): not blind; Q-113 asks for blind reads.

## Revisit trigger

The legal entity exists or a DMCA agent is registered (new text versions, `dmca_registered`, a spec change); the
operator settles answer labels themselves (HUMAN-H7), or rules otherwise on Q-113; the reference model or its effort
changes (a new labeler value and prompt version).

### Amendments by addition to earlier ADRs

- **ADR-069** (terms changes): a version also records its effective date in `effective` at publish; a replaced
  pending `next` leaves it.
- **ADR-070** decision 1: three keys, not eight (decision 1 above); decision 2: a version is named by its writing
  date, the effective date is given at publish (decision 5); decision 3: the launch check gains the stand-in rules
  (decision 3); decision 4: RB-12's template ends with the operator's line (decision 7).
- **ADR-075**: a renewal row with no date is quiet when no date means nothing to renew (`dmca-designation`); the
  domain's row still alerts.
- **ADR-080**: HP-9 and L-8 may be waived by the operator, with GATE DECISIONS times, never done.
- **ADR-087** decision 12: superseded for `dmca-designation` by Q-112: the alert is quiet by design while no agent is
  registered (decision 4).
- **ADR-054**: a settlement is the operator's or the model's (decisions 10 to 12); decision 13 (by the sentence's hash)
  holds for both.
- **ADR-058**: pass 2's reports carry the disclosure and `left_out_why` follows the settlements (decision 15).

### Addendum 2026-12-30 (M4c.10d's fresh-context review, before the PR)

- Decision 15's packets: a run report **adds** the flags not yet in `disagreements.jsonl` and drops none
  (`labels.write_packets(..., add=True)`). Rewriting the file with only the units still open would have left the
  earlier reads with no packet, so `settle-model import` refused them, and taken a model-settled unit off the
  operator's `settle` screen. Nothing is written when no flag is new.
- Decision 13's forbidden strings also hold the work directory's run id (`<work>/run.json` beside the `h7` packets),
  without `--forbid`.
- Decision 15's counts: "by the operator" counts the units the operator settled (an `x` settles nothing), and
  `labelers` counts the model settler's settled units only.
