# ADR-068: M4b.2: sessions, the signed-in console, self-deletion, export and the store table

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4b.2
- **Requirement ids:** REQ-C6-06, REQ-C6-07, REQ-C6-08, REQ-C6-11, REQ-A3-23, REQ-B2-29, REQ-C6-24, REQ-C6-33
- **Spec:** Part 08 §8.2, §8.3, §8.7, §8.8, §8.9, §8.11, §8.12, §8.13; Part 03 §3.11.1; Part 11 §11.11.2

## Context

M4b.2 builds everything a signed-in person reaches: session validation and its purge, CSRF on every console POST, the
page headers, the key lifecycle in the console, the banners, usage, export, self-deletion and the suspended console.
The spec fixes the lifetimes, the checks, the header values, the deletion steps and the store table's text. The ticket
owns five decisions (the store table's source, the banner set, the session-deletion hook for suspension, the deletion
path for `account terminate`, and the safety-record call points), and the spec leaves open several details: the
status codes of the forms, how a mint refusal is answered, which timestamps a page shows, how deletion is audited, and
how a store-table row maps to columns the row's text does not name. Those choices are recorded here.

## Decision

1. **The store table is `config/store_table.toml`, read only by `es/config/store_table.py`.** Each `[[store]]` row
   holds §8.11's three cells verbatim (`store`, `fields`, `kept`) and, for a row that names database tables, a
   `tables.<table>` map from every column to the phrase of the row that discloses it; `never_stored` holds the "Never
   stored" sentence. A test compares the file with the spec word for word; a schema test fails on a user-linked table
   or column that the file does not list, and on a listed one that no longer exists. M4b.4's privacy page renders the
   same file. `export_omits` names the columns the export leaves out (`api_keys.secret_sha256`; the monitor's derived
   `query_tsq`, `query_embedding` and `query_space_id`). `ops_journal` (whose rows can hold any of these images) maps
   to the "Disk snapshots, safety records, user-state copies" row.
2. **Columns that §8.11's text does not name map to the phrase that covers them:** `api_keys.account_id` to "while
   the account exists", `rate_limits.limit_class` to "HMAC of the account id or the IP prefix", `monitors.account_id`
   to "monitors while they exist". The wording gap is recorded for REC.2 (D-M4b.2-3); the text stays verbatim.
3. **The banner set** is one ordered list of sources in `es/console/banners.py` (`SOURCES`), each a query over live
   state at render: leaked-key revocations in the last 30 days, keys in grace or expiring within 7 days, suspended
   monitors with their reason, the account's suspension, a suspended LLM feature (Ask, summaries), and the operator's
   `console_banner` policy value. Nothing is stored for a banner. M4b.3 inserts the pending-terms source after the
   monitor source.
4. **The suspension hook is `end_account_sessions(conn, account_id)`** (`es/shell/sessions.py`): it deletes every
   session of the account and returns how many. M4b.4's `account suspend` calls it in its transaction. "Sign out
   everywhere" calls the same function, the current session included (§8.2's table: "every session of the account").
5. **The deletion path is `delete_account(conn, account_id, *, identity_key, actor, safety)`**
   (`es/shell/deletion.py`), §8.11's steps 1 to 4 in one transaction: revoke each live key (`account_deleted`, through
   `revoke_key`, which writes each key's audit row), save the `delete_account` safety record, delete the step-2 rows
   and null `spend_calls`, delete the account, upsert the `deletion_cooldown` ban and save its safety record. M4b.4's
   `account terminate` reuses it with its own actor and then writes its `abuse` ban, which the upsert lets replace the
   cooldown. Self-deletion writes no audit row of its own: §8.11 leaves only `usage_events` and `audit_log` holding
   the id, and the key revocations' rows are the record.
6. **Safety-record call points** (`es/shell/safety.py`): `SafetyRecords.save(conn, *, op, table_name, pk, image)`,
   called through `save_record`, inside the change's transaction, by `revoke_key` (`revoke_key`), `delete_account`
   (`delete_account`, then `ban`). A failure becomes `SafetyRecordError` and rolls the change back; the console then
   answers 503 and says what was not done (§8.3 "Revoke": "the console action fails and says so"). The default
   `UNWIRED` records nothing until M4c.5a wires the function; the call points stay.
7. **Page headers are applied in `ApiMiddleware`** (`es/console/headers.py`) to every response outside `/v1`: an HTML
   response gets the four headers, replacing a handler's value; a response on §8.2's `no-store` paths gets
   `Cache-Control: no-store` whatever its type. The policy has no `script-src`; the console ships no script.
8. **Status codes.** A created key is 201 and a rotation 200, each the one page that shows the secret, never a
   redirect; a refused form re-renders its page with 400 (or 429 with `Retry-After` for `key_mint`); a CSRF refusal
   and a suspended account's key action are 403; a key that is not a live key of this account is 404 (one answer for
   "missing" and "someone else's"); revoke, sign-out and sign-out-everywhere answer 303. A page without a valid
   session answers 303 to `/signin` and clears the cookie.
9. **Reading the forms.** At most 4,096 bytes and 16 fields; the login retyped for deletion is compared without case
   (GitHub logins ignore case). The expiry is one of the listed choices or none.
10. **Times on the pages are UTC**, formatted to the minute, and the console's days are UTC days computed in SQL
    (`(now() AT TIME ZONE 'UTC')::date`), whatever the session's time zone. The keys page shows each key's calls on
    each of the last 7 days and its last use (§8.3 "Grace"); `/account/usage` shows 30 days from `usage_daily` plus the
    events of the days not folded yet.
11. **The export** is one JSON document (`account`, `api_keys`, `monitors`, 13 months of `usage_daily`) read in one
    repeatable-read, read-only transaction; its columns are the store table's less `export_omits`, with ids in their
    wire form. It includes the monitor's `q` (I-9 allows the person's own query in their own export).
12. **The nightly fold joins `accounts`** (`es/worker/retention.py`), so a deleted account's remaining events are not
    folded back into `usage_daily` (§8.11 "the roll-up … skip it"); before M4b.2 the fold would have re-created them.
13. **The merge-key lint** is a row of the one harness (`merge-keys`, `tests/lint/merge.py`): over the migrations,
    GitHub identity columns only on `accounts`, no index or foreign key on `github_login` elsewhere, every foreign key
    to `accounts` on `account_id`; and §11.11 names E-6 and E-7. The live catalog check sits beside the store-table
    test.

## Consequences

- The privacy policy, the schema test and the export read one file; a new user-linked column fails CI until the
  policy text discloses it, which is §8.11's intent, and a change to the spec's table needs the file changed in step.
- REQ-F3-01's config grep (`tests/unit/test_quotas.py`) skips the store table's column maps: their keys are schema
  column names (`spend_calls.budgets`), not settings.
- Until M4c.5a, no safety record is written; the console's failure page is reachable only through a test double.
- When M4c.5a writes real `ops_journal` rows, the `delete_account` record's `pk` names the account id for up to 13
  days; §8.11's "only `usage_events` and `audit_log`" then holds for the tables the user can reach, with the safety
  records disclosed by their own row (D-M4b.2-4).
- Deletion is auditable through the revocation rows only; an account with no live key leaves no audit row, which is
  §8.11's "no row there links it to a person".

## Alternatives considered

- **The store table as a Python module or as Markdown parsed from the spec.** A module mixes policy text into code
  the privacy page must import; parsing the spec at runtime couples the deployed service to `docs/`. TOML with a
  verbatim test keeps the text exact and the reader small.
- **Stored banners** (a table of dismissible notices). Every banner §8.8 lists derives from live state, so a store
  would add a writer and a staleness bug for nothing.
- **A deletion audit row** (`account_delete`). It would put the account id in `audit_log` beside an action that names
  the person's choice; the revocation rows already record what changed.
- **Redirect after create (POST/redirect/GET).** The secret would have to survive the redirect (a cookie or a store);
  §8.3 says the secret is shown once, in the answer.

## Revisit trigger

M4b.4's privacy page or `account terminate` needs a different shape from the store table or `delete_account`; M4c.5a's
safety-record function needs a different call shape; or REC.2 amends §8.11's text (the column phrases of decision 2
then follow the new wording).
