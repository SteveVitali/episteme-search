# The operations log

The operator's record of what was done to the running service and what was found (ADR-080; spec Part 06 §6.13, Part
09 §9.2, §9.13, Part 10 §10.5). One file a UTC month, `docs/ops-log/<YYYY-MM>.md`, committed to this repository like
any change. Records are only appended: a correction is a new record naming the one it corrects.

Each record is one list item:

```text
- <date -u +%FT%TZ> · <kind> · <key>=<value> · <key>=<value> …
```

Values are times, amounts in USD with two decimals, counts, percentages, versions, and ids of the service's own
objects (a snapshot's name, a copy number, an incident's start time). A record never holds an address, an account id,
a key or a secret's value, a GitHub login, an email address or a billing account id (I-8; K13): a block is counted, a
ban is named by its audit row, a secret by its name and version number.

| Kind | Written by | Keys |
|---|---|---|
| `incident` | RB-3, RB-6, RB-13, RB-C6-1 | `start`, `end`, `class` (edge, vm, database, vendor, abuse, key), `cause`, `fix`, `follow_up`, `bytes`, `cost_usd` |
| `restore` | RB-4 | `snapshot`, `snapshot_age_h`, `copy`, `gate` (open or the failing step), `stopped_at`, `started_at`, `spend_raised_usd` |
| `drill` | RB-5 | `path` (snapshot or cold), `snapshot`, `result` (pass or fail and the step), `seconds` (each step), `total_s`, `es_stack_s` (`es-stack start`'s duration, the image pull included); on a cold-path drill `es_restore` (its line, "loaded copy N (K tables)") and the Verify checks |
| `budget-move` | RB-5 (a real cold path), a space migration | `month`, `amount_usd`, `moved` (`yes`, or `no` while D-M4c.6-1 is open), `voyage_month` (before → after), `llm_month` (before → after), `reverted` (the next month's record) |
| `budget` | RB-7 | `alert`, `cause`, `action`, `vm_started` (yes or no) |
| `llm-reconciliation` | RB-7, monthly | `month`, `ledger_usd`, `console_usd`, `drift_pct`, `incident` (none or its start time) |
| `cost-review` | RB-7, monthly | `month`, one `<line>=billed_usd/worksheet_usd/off_pct/csv_update` per billed line, `egress=billed_gib/web_tx_gib` |
| `window` | RB-8 | `old_days`, `new_days`, `hot_set_gb`, `latency_reading` |
| `capacity` | RB-8 | `disk` (old → new GB) or `cpu_ruling` |
| `pg-major` | RB-9 | `from`, `to`, `queries_match`, `replay`, `snapshot`, `downtime_s`, `old_cluster_deleted` |
| `host` | RB-10 | `packages`, `host_files` (installed or not), `rebooted_at` |
| `edge` | RB-11 | `failed`, `ca`, `port_80_opened`, `port_80_closed` |
| `vendor-limits` | the launch checklist, M4c.7, any later re-embedding (Part 09 §9.2) | `vendor`, `limits` (before → after), `reason` |
| `workspace-limit` | the launch checklist (HUMAN-H11) | `limit_usd`, `llm_month_usd` |
| `dmca-designation` | the launch checklist (HUMAN-H13), each renewal | `registered` (the date also set in `config/ops.toml`) |

No record of a month exists until that month's first one; the first reconciliation and cost review are M4c.8's.
