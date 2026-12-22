# ADR-070: M4b.4: the legal pages and their placeholders, intake, the leaked-key endpoints and the operator commands

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4b.4
- **Requirement ids:** REQ-B2-21, REQ-B2-22, REQ-B2-24, REQ-B2-25, REQ-B2-36, REQ-B2-39, REQ-B2-40, REQ-C6-13,
  REQ-C6-14, REQ-C6-27, REQ-C6-28, REQ-C6-31 (and the terms legs of REQ-B2-33 and REQ-C4-32)
- **Spec:** Part 02 §2.8, §2.9, §2.14, §2.15; Part 08 §8.4, §8.5, §8.8, §8.10, §8.11, §8.12; Part 03 §3.2.3, §3.6.1,
  §3.11.1; Part 09 §9.13 (RB-12); Part 11 §11.1 (M4b exit)

## Context

M4b.4 closes M4b: the legal texts and pages, email intake through `es-admin legal`, the `request_ref` check, the
AI-output purge, the audit events of §2.9, the transparency page, RB-12, the two leaked-key endpoints and the rest of
§8.12's commands. The spec fixes the clauses, the eight placeholders and that their values stay out of the repository,
the checklists, the states, the one reply, the verification steps and the command table. The ticket owns three
decisions (RB-12's template block; the legal-text file dates before HUMAN-H14 and how H14's effective dates reach them;
the per-command test harness) and had to settle how the placeholder values reach a running service.

## Decision

1. **Placeholder values are a secret file.** The eight values of §8.10 are one JSON object in `es-legal`, a new row of
   `SECRET_FILES` (consumer `api`), delivered like every secret (Part 09 §9.8), so they never enter the repository
   (I-8, K13). The api's production start (`start_inputs`, so `python -m es.api` before uvicorn forks) refuses while
   the file is missing or a value is empty; the test-mode stand-in never has values (tests pass invented ones,
   `INVENTED_VALUES`, with `.invalid` addresses); the local stack's `make local-secrets` writes the invented values.
   A page renders a value when present and leaves `{{NAME}}` when not. Computed tokens are always filled:
   `{{WINDOW_DAYS}}` from `search_window()`, `{{STORE_TABLE}}` and `{{NEVER_STORED}}` from M4b.2's store table, and
   `{{DMCA_ELEMENTS}}` from the list the one reply quotes, so the reply's "in the words of the list" holds by
   construction.
2. **Version = file date = effective date.** A version's name is its file's date. The drafts are
   `legal/<doc>/2026-12-22.md` (the date they were written). HUMAN-H14 approves them and, for each, renames the
   approved text to its effective date and publishes it with M4b.3's `es-admin terms publish <doc> <date> --effective
   <date>`; `terms publish` now refuses a version without its file. `/legal/<doc>` shows the version in force, else a
   pending one with its date, else the newest draft marked "draft, not in force"; every page lists the other versions.
3. **The launch check** (`python -m es.console.legal launch-check`, M4c.6's launch checklist runs it) fails while the
   values are absent, any rendered page still holds `{{`, a page mentions a blurb, or a document has no version in
   force (`current`) whose file exists. It therefore fails while HUMAN-H13 (values) or HUMAN-H14 (approval and publish) is open,
   as M4b's exit intends.
4. **RB-12** is `ops/runbook/RB-12.md`: §9.13's row as Trigger, Steps and Verify, §2.9's checklist table and the six
   elements, and the reply template copied from the spec byte for byte. `es.shell.legal.REPLY_TEMPLATE` is the same
   block; a documentation test compares the spec's block with both. M4c.6 may append to the file and never alters the
   template.
5. **Intake.** `legal add` takes the kind's checklist as flags (`--element i`… for a DMCA notice; `--domain --scope
   --effect --dmarc` for a publisher request) and writes `received` or `needs_info`; a DMCA notice missing only (i),
   (v) or (vi) gets `statements.reply_due_on` (2 business days, Monday to Friday UTC) and the filled reply printed;
   `legal replied` records `statements.reply_sent_at` once. `legal state` enforces §2.9's transition table and, back to
   `received`, needs the checklist complete. Requester text is escaped (non-printable characters shown as escapes)
   wherever the operator reads it. Audit rows carry ids, kinds and states only.
6. **Citations** (`request_ref`, REQ-B2-22, REQ-C6-28): a suppression, a lift or `outlet flag --request` names an
   `accepted` `legal_requests` row by id (a free-text reference is refused); a publisher request needs a DMARC pass and
   every host in scope inside its verified domain; the basis matches the kind; a DMCA notice removes only URLs it
   lists; an outlet flag cannot cite a DMCA or privacy request; the effect is one §2.9's "Effects available" gives the
   kind (a publisher request: the effect it recorded in `statements.effect`; a privacy request: `remove`; an
   AI-output report: `ai_off` or `summary_disabled`). The citing suppression's id is appended to `suppression_ids`.
   `accepted` → `closed` does not require a stored suppression id: a request answered by an outlet flag stores none
   (the flag's `outlet.rights` row names the request), so the operator's decision to close is the check (a
   deviation from §2.9's "their ids stored in `suppression_ids`", which holds whenever a suppression was applied).
7. **Audit names** follow §2.9's table: `outlet flag` writes `outlet.rights` (was `outlet.flag`); a registry load
   writes `outlet.rights` for a new outlet or one whose `in_scope`, `rights_class` or a flag changed, `registry.update`
   for other changes, and one `registry.load` per loaded version (object kind `registry_version`; before, every new
   outlet wrote `registry.load`).
8. **Secret scanning** (§8.4): the flag is read from `policy_config` per request before the body; off answers the
   unrouted 404 problem. Keys come from `GitHubClient.secret_scanning_keys` (host-pinned, unauthenticated), cached 24 h;
   an unknown identifier refetches at most once a minute, so unsigned traffic cannot turn every request into a fetch;
   every fetch attempt, failed or not, starts the throttle; a failed refresh of a stale list keeps the cached keys
   (503 only when the key is unknown). The route takes every method, so with the flag off any method answers the
   unrouted 404, and with it on a method other than `POST` is 405. `cryptography` (already in the lock through `mcp`)
   becomes a direct pin for ECDSA P-256. FakeGitHub holds a test key pair, serves it and signs deliveries.
9. **`/keys/report-leak`** answers one fixed page with 200 for any input (an oversized or undecodable body, DB and
   safety failures included), revokes at most three keys per post (each a transaction), and passes §8.2's checks 1
   and 2 only (no session, no token); only a failed check is 403.
10. **Per-command harness**: one table of argv lines runs every `es-admin` command of §8.12 through `main` as `es_api`,
    and a completeness test fails when the parser gains a command the table lacks.
11. **Transparency** (the MAY) is built: `/legal/transparency` counts non-lift suppressions per basis per UTC quarter;
    every count below 10, zero included, reads "fewer than 10".

## Consequences

- M4c.3a mounts `es-legal` in `compose.prod.yaml` and writes it host-side (a DEFERRALS row); until H13 supplies the
  values, a production start refuses, which is the intended state before launch.
- The `outlet.flag` audit action is gone; readers of `audit_log` use `outlet.rights`.
- Safety records for `suppress`, `purge_output` and `ban` are called at their points through the M4b.2 hook
  (`UNWIRED` until M4c.5a); `--mirror-later` is accepted and audited, and changes nothing else until then.
- `account suspend` commits even when its `ban` safety record fails (Q-93): the failure is logged as an alert line.

## Alternatives considered

- **Values in a committed config file or environment variables.** Refused: K13 keeps them out of the repository, and
  the `secret-env` lint forbids secrets in the environment; one more secret file reuses the one reader.
- **Rendering values at build time into the image.** Refused: the image would carry H13's values and a value change
  would need a rebuild.
- **A version name independent of its effective date.** Refused: `policy_config` keeps no effective date for
  `current`, so the page could not show one; naming the file by its effective date makes the date self-describing.
- **A transparency table that merges small cells across bases.** Refused for simplicity: replacing each small count
  by "fewer than 10" discloses less and needs no merge rule.

## Revisit trigger

H14 approves texts with an effective date that differs from the file's date; GitHub changes the secret-scanning key
endpoint or algorithm; a web intake form is added (Q-81).
