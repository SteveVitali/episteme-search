# Run ledger — M4c.4a (edge: proxy and certificates, firewalls, shaper and ceiling, `es-edge`)

- **Spec:** `docs/tickets/62_M4c.4a__edge-proxy-certificates-host-firewall.md` (+ Part 09 §9.3, §9.4, §9.5, §9.6,
  §9.7, §9.11's edge rows, §9.14, §9.15; Part 03 §3.1; Part 08 §8.12; Part 11 §11.1, §11.3, §11.4.3, §11.5.2, §11.6)
- **Base:** chain tip `build/m4c.3b-ops-check-alerts-graduation-metrics` @ deed3f6 (PR #74 merged to `main` at
  2026-12-23T12:13:18Z as 06d69a7, under ext:merge-in-order; `origin/main` @ 06d69a7 holds the tip)
- **Branch:** `build/m4c.4a-edge-proxy-certificates-host-firewall`, created 2026-12-23T12:14:57Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T12:14:57Z

## Boundary read before the start

- `ci: pass #74@deed3f6 (test 51326773004; images 51326772922; eval-replay 51326773023)`
  (`ci-boundary.sh --ticket M4c.3b --stack --no-wait`, read 2026-12-23T12:13Z).
- External state: expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a); retargeted(#74 → main)` under the
  pre-authorized `ext:merge-in-order` (GATE DECISIONS 2026-12-14T21:38:06Z, confirmed 2026-12-22T05:39:38Z).
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- The contract's one item, the landing barrier (spec §11.1, "before M4c.4"): **met**. At 2026-12-23T12:13Z the chain
  through M4c.3b was not on `main` (PR #74 open, CI green at 12:11:38Z); the recorder waited on the operator's merge
  tool (GATE DECISIONS 2026-12-03T06:24:43Z: the merge tool lands, no ticket merges). PR #74 merged at
  2026-12-23T12:13:18Z (06d69a7); `git merge-base --is-ancestor origin/build/m4c.3b-ops-check-alerts-graduation-metrics
  origin/main` true at 2026-12-23T12:14Z. Nothing was merged by this run.
- `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud`, CA or VM call is made; the first
  proxy start is HUMAN-H18's, every "on the VM" clause M4c.10's.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes or advances:
- D-M4c.3b-3 (H, M4c.4a): `es-edge`'s status file in `es_host.edge_status`'s shape, and the certificate path.
- D-M4b.2-2 (H): its remaining half, "Caddy access logs off", is this ticket's Caddyfile.
The found-later clauses of REQ-C6-15 (proxy logs), REQ-C6-16 (proxy half) and REQ-B2-27/REQ-D1-09 (the proxy's ACME
row) have no kind-H rows: Q-97 folded the found-later table into §11.1 (manifest, "Late-closing clauses not in §11.1
at seed ... applied 2026-12-03"), so each is discharged here by a test naming the id, as M4c.3a and M4c.3b did.

## Requirements

Stamped: REQ-C1-30, REQ-D1-14, REQ-F1-02, REQ-F1-03, REQ-F1-04, REQ-F1-05, REQ-F1-06, REQ-F1-07, REQ-F1-14,
REQ-F1-15, REQ-F1-16, REQ-F1-17, REQ-F1-19, REQ-F1-22. Discharged (named, not stamped): REQ-C6-15's proxy-log clause,
REQ-C6-16's proxy half, REQ-B2-27 and REQ-D1-09's proxy row; D-M4c.3b-3; D-M4b.2-2's Caddy half. Close later (§11.1;
no D-row): REQ-F1-03's serial after a deploy, reload and reboot, REQ-F1-04's probes, REQ-F1-05's outside scan,
REQ-F1-06's and REQ-F1-17's clauses on the VM → M4c.10; the first run of the ACME path, the table, the shaper with
`fq_codel` and the sysctls on the VM (§11.1's open-items row) → M4c.10.

## Acceptance criteria

1. `caddy validate` and `nft -c -f` in `images`; the adapt-output lint passes and fails on each seeded deviation.
   *(engineered)*
2. `docker compose config`: `proxy` (fixed address) and `api` on `edge`, `db` not, `extract` on none, only `proxy`
   publishing 443. *(engineered)*
3. The weekly `tls internal` Compose test holds §9.5. *(fixture-verified)*
4. Compression header tests per path. *(fixture-verified)*
5. After forced 502s the canaries are absent and health-checker lines excluded. *(fixture-verified)*
6. `es-edge`: one test per command, `block`'s refusals, the 30-day cap, reload, `shut`/`resume`. *(engineered)*
7. The ceiling with a fake counter. *(engineered)*
8. Unit files: `es-stack` requires and follows `es-edge`; the sysctls. *(engineered)*
9. `ES_ACME_DIR`; CI and local use `tls internal`; the socket guard fails a CA dial. *(engineered)*
10. The certificate path in no snapshot, bucket, image or secret list. *(engineered)*
11. A fixture per edge alert to an `ops.alert` line; A6 on mocks. *(engineered)*
12. The outside-scan script on loopback, failing on each seeded deviation. *(engineered)*
13. Found later: REQ-C6-15 (proxy log), REQ-C6-16 (proxy half), REQ-B2-27/REQ-D1-09 (ACME egress row).
    *(engineered)*
14. Universal phase-gate AC. *(agentic)*

## Plan

- **Proxy** (`ops/Caddyfile`, `compose.prod.yaml`, `compose.yaml`): §9.5's file with the `ES_TLS_ISSUER` snippet
  switch and `ES_ACME_DIR`; the official image by digest, read-only, `NET_BIND_SERVICE` only, 192 MiB,
  `GOMEMLIMIT`, `/data` on the boot disk's `/var/lib/es/caddy`, `/config` tmpfs.
- **Lint** (`ops/ci/caddy_lint.py`) over `caddy adapt` output; committed adapt fixtures; the image test regenerates
  and compares them; `images` validates both issuers and runs `nft --check` on the files and on `es-edge`'s commands.
- **Host network** (`ops/vm/nftables/`, `sysctl/`, `modules-load/`, `systemd/es-edge*`, `install.sh`, `tmpfiles`):
  §9.4's table verbatim, the `DOCKER-USER` rule, sysctls, `es-stack` → `Requires=`/`After=` `es-edge.service`.
- **`es-edge`** (`ops/vm/lib/es_host/edge.py`, `bin/es-edge`): the commands, the state file, the ceiling, the
  status file in ADR-075's shape plus three members.
- **Ops check** (`es_host.ops_check`, `edge_status`): `egress-half` once a month with ten sources, `egress-shut` from
  the ceiling shut; `CERT_STORE` corrected.
- **Outside scan** (`ops/outside_scan.py`).
- **Weekly Compose test** (`tests/images/test_edge_compose.py`, stub `api`) and `nightly`'s `edge` job.
- ADR-076 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/unit/test_caddy_lint.py` (fixtures clean; every seeded deviation fails); `tests/images/test_caddy_adapt.py` (the image's output equals the fixtures; `caddy validate`); `tests/unit/test_workflows.py::test_images_wires_caddy_validate_and_nft_check`; `tests/unit/test_es_edge.py::test_the_check_script_holds_both_files_and_every_command_shape` |
| 2 | `tests/unit/test_compose.py` (networks, the proxy's fixed address, the only published port, the §9.5 container) |
| 3 | `tests/images/test_edge_compose.py` (TLS and certificate, 421, refused SNI, 405, 413, 431, header/body/idle limits, 100 s SSE on h1 and h2, disconnect, slow reader, spoofed headers, 30 s hold and the static 503) |
| 4 | `tests/images/test_edge_compose.py` (the three compression tests) |
| 5 | `tests/images/test_edge_compose.py::test_forced_502s_get_the_static_problem`, `::test_the_proxy_log_holds_no_canary_uri_header_or_health_checker_line` |
| 6 | `tests/unit/test_es_edge.py` (one test per command, refusals, cap, renew/overlap, reload, gate) |
| 7 | `tests/unit/test_es_edge.py` (half, shut, resume `--ceiling`, roll-over, reset and restart) |
| 8 | `tests/unit/test_vm_install.py` (edge order and units, the files, sysctls, the table verbatim) |
| 9 | `tests/unit/test_caddy_lint.py::test_the_issuer_switch_has_no_default_and_the_prod_file_starts_on_staging`; `tests/unit/test_compose.py` (staging default, override, local `internal`); `tests/unit/test_netguard.py::test_a_test_that_reaches_a_ca_fails`; `tests/images/test_caddy_adapt.py::test_a_missing_issuer_fails_the_start` |
| 10 | `tests/unit/test_certificate_path.py` |
| 11 | `tests/unit/test_edge_alerts.py`; `tests/unit/test_infra_alerts.py` (A6, M4c.3b's, cited) |
| 12 | `tests/unit/test_outside_scan.py` |
| 13 | `tests/unit/test_caddy_lint.py::test_the_proxy_log_carries_no_uri_query_or_header`; `tests/images/test_edge_compose.py::test_spoofed_forwarding_headers_are_discarded_and_x_forwarded_for_is_the_tcp_peer`; `tests/unit/test_client_inventory.py::test_the_proxy_s_only_egress_is_the_acme_directory` |

## Progress

Times are UTC. The earlier entries are read from the files' modification times.

- 2026-12-23T12:15Z — orient, the contract, deferrals, spec sections and anchors read; plan recorded.
- 2026-12-23T12:19Z — `ops/Caddyfile` (§9.5 with the issuer snippets), the adapt fixtures from the pinned image, the
  lint and its 48 seeded deviations. The public-safety lint flagged the host name in the Caddyfile, the fixtures and a
  compose comment: four per-occurrence allowlist entries (the fixtures written compact, one line each), the comment
  reworded.
- 2026-12-23T12:30Z to 12:50Z — the host files, `es-edge` and its tests, the edge alerts end to end, the outside scan,
  the certificate-path test. Found on the way: ADR-075's `CERT_STORE` one level short of where Caddy writes; the
  ops check raised `egress-half` hourly and `egress-shut` at a fixed 60 GiB, against §9.7's once a month and a
  raisable ceiling (ADR-076 decision 6).
- 2026-12-23T12:55Z to 13:00Z — the weekly Compose test against Docker Desktop. Its first runs found two stub
  defects: a HEAD answered with a body corrupted the proxy's kept-alive upstream connection, and the spoof probe read
  its address on the wrong network. Caddy writes no line for a handled 5xx at the default level, so the log scan was
  rewritten to what Caddy emits (ADR-076 decision 8); removing the health-checker exclusion was tried and shows a
  line every 2 s.
- 2026-12-23T13:00Z — `nft --check` of both files and `check_script()` on nftables 1.1.3 in a trixie container: clean.
  A real load of every `es-edge` command on that kernel (with `sfq` for `fq_codel`, which Docker Desktop's kernel
  lacks): reload, block with expiry, the refusals, shut, the re-add after reload, resume, unblock, tick, status.
- 2026-12-23T13:01Z — ADR-076; the `nightly` `edge` job; `images` pipes `check_script()` to `nft --check`.
- 2026-12-23T13:04Z — the harness lint's `config-readers` rule refused `es-edge` and the Caddy lint reading
  `edge.toml` and `brand.toml` themselves: both now go through `es.config.edge` and `es.config.brand`, and the install
  carries `es/config/edge.py`.
- 2026-12-23T13:05Z — §9.1's unit table names the timer `es-edge.timer`: renamed from `es-edge-tick.timer`, with
  `Unit=es-edge-tick.service`; the install test follows `Unit=`. The first full `make pytest` (13:00Z to 13:05Z) ran
  across the rename: 5,715 passed, 2 failed, both reading the old timer name, and the serial leg did not run.
- 2026-12-23T13:09Z to 13:18Z — fresh-context review (§ Review). Mutation pass in a copy of the tree (§ Evidence log).
- 2026-12-23T13:19Z to 13:26Z — the review's fixes, with tests; iptables-nft's reading of the `DOCKER-USER` rules
  measured; the outside scan's TCP case made strict on Linux and run on a Linux kernel (9 passed).
- 2026-12-23T13:26Z — final full runs started on the fresh server, at 2 workers.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 `ops/Caddyfile` per §9.5, the issuer switch (REQ-C1-30, REQ-D1-14, REQ-F1-02, -04, -14, -16) | engineered | engineered | met | `ops/Caddyfile`; `tests/unit/test_caddy_lint.py`; `tests/images/test_caddy_adapt.py` | serving Let's Encrypt live: HUMAN-H18 and M4c.10 (§11.1) |
| D1 the `proxy` service in `compose.prod.yaml` (digest ≥ 2.11.9, no plugins, read-only, capabilities, memory, `/data` on the boot disk, `/config` tmpfs, only 443) | engineered | engineered | met | `tests/unit/test_compose.py::test_the_proxy_runs_section_9_5s_container`, `::test_prod_proxy_keeps_its_certificates_on_the_boot_disk_and_starts_on_staging`, `::test_prod_only_proxy_publishes_a_port` | |
| D2 the adapt-output lint, `proxy_write_s` included (REQ-F1-02) | engineered | engineered | met | `ops/ci/caddy_lint.py`; 48 seeded deviations; `test_write_is_compared_with_the_application_s_proxy_write_s` | |
| D3 the Compose networks (REQ-F1-07) | engineered | engineered | met | `tests/unit/test_compose.py` (M0.1's network tests and the proxy's fixed address) | |
| D4 the table, `DOCKER-USER`, chain `out`, sysctls, boot order (REQ-F1-06) | engineered | engineered | met | `ops/vm/nftables/`, `sysctl/`, `modules-load/`, `systemd/`; `tests/unit/test_vm_install.py`; `nft --check` in `images` | the VM's clauses: M4c.10 (§11.1) |
| D5 the shaper and the ceiling, replies on 443 and 80, state across reboots (REQ-F1-17) | engineered | engineered | met | `es_host.edge` (`SHAPER`, `tick`); the ceiling tests of `tests/unit/test_es_edge.py` | `fq_codel` and the counter on the VM: M4c.10 (§11.1) |
| D6 `es-edge`: the commands, reasons, state, 30-day expiry, reload, the edge-status interface (REQ-F1-19) | engineered | engineered | met | `ops/vm/lib/es_host/edge.py`, `bin/es-edge`, `es-edge.service`, `es-edge.timer`; `tests/unit/test_es_edge.py` | ADR-076 decisions 5 and 6 |
| D7 the edge alerts end to end; A6 (REQ-F1-22) | engineered | engineered | met | `tests/unit/test_edge_alerts.py`; A6: `tests/unit/test_infra_alerts.py` (M4c.3b, cited) | |
| D8 the outside-scan script (REQ-F1-05 offline part) | engineered | engineered | met | `ops/outside_scan.py`; `tests/unit/test_outside_scan.py` (strict on Linux) | the scan of the VM: M4c.10 (§11.1); the firewall's IaC test is M4c.1's `tests/unit/test_infra_firewall.py`, cited |
| D9 the weekly `tls internal` Compose test, compression, the forced-502 scan (REQ-F1-15, -16, -14) | fixture-verified | fixture-verified | met | `tests/images/test_edge_compose.py` (28 passed locally); `nightly`'s `edge` job; `tests/unit/test_workflows.py::test_nightly_runs_the_edge_compose_test_weekly_under_the_minutes_throttle` | journald on `main`: D-M4c.4a-1 |
| AC-1 `caddy validate`, `nft -c -f`; the lint and its seeded deviations | engineered | engineered | met | AC-1 row of § Test matrix; `images` on the PR (§ Evidence report) | |
| AC-2 `docker compose config` for networks and the proxy | engineered | engineered | met | `tests/unit/test_compose.py` | |
| AC-3 the §9.5 suite | fixture-verified | fixture-verified | met | `tests/images/test_edge_compose.py` | the FakeClaude call: the stub's upstream stands in; the application half is `tests/db/test_ask_stream.py::test_a_client_that_leaves_stops_claude_and_is_charged` (ADR-076 decision 7) |
| AC-4 compression per path | fixture-verified | fixture-verified | met | the three compression tests | |
| AC-5 canaries absent after forced 502s, health-checker lines excluded | fixture-verified | fixture-verified | met | `test_forced_502s_get_the_static_problem`, `test_the_proxy_log_holds_no_canary_uri_header_or_health_checker_line` | Caddy writes no line for a handled 5xx (measured); the URI and header filter is held by the lint (ADR-076 decision 8) |
| AC-6 `es-edge` per command, refusals, cap, reload, gate | engineered | engineered | met | `tests/unit/test_es_edge.py` | |
| AC-7 the ceiling with a fake counter | engineered | engineered | met | `tests/unit/test_es_edge.py` | |
| AC-8 unit files and sysctls | engineered | engineered | met | `tests/unit/test_vm_install.py` | |
| AC-9 `ES_ACME_DIR`, `tls internal` in CI and local, the socket guard | engineered | engineered | met | AC-9 row of § Test matrix | the guard sees Python's sockets only. In the Compose test, the local CA's certificate (verified against its root) shows that no CA was used |
| AC-10 the certificate path in no snapshot, bucket, image or secret list | engineered | engineered | met | `tests/unit/test_certificate_path.py` | |
| AC-11 a fixture per edge alert; A6 | engineered | engineered | met | `tests/unit/test_edge_alerts.py`; `tests/unit/test_infra_alerts.py` | |
| AC-12 the outside scan on loopback | engineered | engineered | met | `tests/unit/test_outside_scan.py` | |
| AC-13 REQ-C6-15 proxy log; REQ-C6-16 proxy half; REQ-B2-27 and REQ-D1-09 | engineered | engineered | met | AC-13 row of § Test matrix; trust only from the proxy's address: `tests/unit/test_client_ip.py::test_the_start_command_trusts_only_the_proxys_address_from_edge_toml` (M1.2a, cited) | no kind-H rows exist for them (Q-97, § Deferrals read) |
| AC-14 the universal phase-gate AC | agentic | agentic | met | this ledger; ADR-076; DEFERRALS; BUILD_INDEX and LEDGER at closeout | |
| D-M4c.3b-3; D-M4b.2-2's Caddy half | engineered | engineered | DONE | the rows' evidence | |
| Out of scope: `deploy.yml`, `es-deploy`, the release path and probe (M4c.4b); the ops-check framework (M4c.3b); the GCP firewall (M4c.1); DNS and the CA agreement (HUMAN-H15); the first issuance (HUMAN-H18); the VM (M4c.10); RB text (M4c.6) | — | — | met | none built | |
| I-5 (no CA or network in tests), I-8, I-9, I-14, I-16 | engineered | engineered | met | `tls internal` everywhere and the socket guard; the store is outside every snapshot and secret list; the log filter and scan; the proxy has no fetcher or mailer; the client inventory's ACME row | |
| Size budget (≤ 2,000) | — | — | EXCEEDED, not split | 3,076 changed lines without `docs/` and fixtures (about 1,260 product and host, 1,818 tests); one context sufficed | as M4c.1, M4b.4, M4c.3a and M4c.3b |
| Operating clauses: no merge, no `deploy.yml` start, no paid call, no production mutation, no personal data | — | — | met | no `pulumi`, `gcloud`, CA or VM call; the only addresses are documentation ranges and invented ones | |

## Review

A fresh-context subagent was given the contract, the spec sections, ADR-075, ADR-076 and the diff, but not the plan.
It ran the new unit files (315 passed, 2 skipped) and ruff. Its findings and their dispositions:

1. **High: no lock between the 15 s tick, `reload` and the operator's commands.** A tick that loaded the state before
   a `block` or `shut` would write it back, losing the block or reopening the mode in the state. Fixed: every command
   holds `flock` on `/var/lib/es/edge/lock` from load to save. Each write uses its own temporary file, and the
   directory is fsynced. `test_one_command_at_a_time_so_a_tick_cannot_undo_a_block`.
2. **High: `top_sources` counted the VM's own outbound calls on 443** (the worker's downloads, the vendors). Fixed:
   only a source `block` could take is counted. `test_top_sources_leave_out_the_vm_s_own_outbound_calls`.
3. **Medium: `reload` loaded the table and the state in separate batches**, so a failure between them, or the moment
   between them, left the edge open and empty. Fixed: one `nft -f` batch, then the shaper. The real-kernel run was
   repeated (§ Evidence log).
4. **Medium-low: the status file named sources below 30 GiB** (from `status`), and a command between ticks wrote
   none above it. Fixed: the tick's list is kept in the state, and the file carries it only at 30 GiB or more.
   `test_the_status_file_names_sources_only_from_30_gib_and_a_command_keeps_the_tick_s`.
5. **Low: `check_script` lacked the renewal batch.** Added, with its test.
6. **Low: `sudo es-edge` would not find the command** (`/opt/es/host/bin` is not on sudo's `secure_path`). Fixed:
   `/usr/local/sbin/es-edge` links it, and the entry puts `/opt/es/host/lib` on its own path. Tested in
   `tests/unit/test_vm_install.py`.
7. **Low: a host failure exited 1, which means a refusal, and `--ceiling nan` gave a traceback.** Fixed: exit 3,
   and a non-finite ceiling is refused. `test_a_failing_host_command_exits_3_not_1`.
8. **Low: a corrupt state file keeps the stack down.** Kept: fail closed, recorded in ADR-076 decision 5.
9. **Deviations not recorded:** `block`'s wider refusal list, a `shut` over a ceiling shut becoming manual, and the
   host's copy of `edge.toml`. All three are now in ADR-076 (decision 5, Consequences).
10. **Tests that prove less than their names:**
    - The outside scan's TCP case is now strict on Linux and was run on a Linux kernel.
    - The socket guard cannot see Caddy. In the Compose test, the local CA's certificate shows that no CA was
      reached, and the gap table says so.
    - The canary half of the log scan is recorded as such (ADR-076 decision 8).
11. **Asked to check on the VM: does iptables-nft accept the `DOCKER-USER` rules?** Measured here: iptables-nft
    1.8.11 lists them as plain rules, and Docker-style appends still work (ADR-076 decision 4). Whether
    `nftables.service` is enabled is M4c.10's check (ADR-076, Consequences).

The reviewer checked and found fine:

- The table is byte for byte §9.4's, and the names `es-edge` sends match it.
- The gate rule, the shaper commands and the sysctl values.
- The ceiling arithmetic and the block expiry, overlap and renewal.
- The systemd ordering.
- The Linux CI paths.
- No secret, path, personal data or private name in the change.
- I-9 and I-16 in the adapt fixtures.

## Evidence log

All local, on this branch's working tree. The test server is `make testdb ES_TEST_DB_PORT=55451`, a fresh one from
the pin.

- `make lint`: ruff check and format clean, mypy clean over 727 files, and `tests.lint` clean with every rule
  (`config-readers` included). `shellcheck ops/vm/install.sh ops/vm/bin/es-stack`: clean.
  `python3 tests/lint/public.py`: clean.
- Final `make pytest PYTEST_WORKERS=2` after every fix (2026-12-23T13:26:36Z to 13:34:56Z): 5,721 passed, 4 skipped,
  0 failed, no connection error. The serial leg: 22 passed.
- `make contract PYTEST_WORKERS=2`: 455 passed. `make canary`: 16 passed (to 13:36:56Z).
- Earlier, `make pytest` at 4 workers (13:00Z to 13:05Z) ran across the timer rename: 5,715 passed, and the 2 failures
  were the old name (§ Progress).
- `tests/images/test_caddy_adapt.py` (`-m image`, the pinned Caddy image): 3 passed at 13:37Z.
- `tests/images/test_edge_compose.py` (`-m compose`, `ES_COMPOSE_LOG_DRIVER=local`, Docker Desktop):
  - The first attempt at 13:37:07Z ended at setup: 28 errors in 15 s, in the fixture's `docker compose up`. The
    quiet output kept no message, and Docker kept no events for that window.
  - The immediate re-run: 28 passed in 6 min 15 s, ending about 13:44Z. The run before the review's fixes also
    passed every test, the last one after a closed-pipe fix.
  - Its first runs found the two stub defects and the log-scan premise (§ Progress).
- Linux kernel checks, in containers on Docker Desktop's kernel (6.12):
  - `nft --check` of `es-edge.nft`, `es-docker-user.nft` and `check_script()`: clean, on nftables 1.1.3.
  - A real load and run of every `es-edge` command, through `SystemHost`'s `nft` and `tc`, before and after the
    single-batch reload. `sfq` stood in for `fq_codel`, which that kernel lacks.
  - iptables-nft 1.8.11 read the `DOCKER-USER` rules back as plain rules.
  - `tests/unit/test_outside_scan.py`: 9 passed, with the strict Linux TCP case.
- Mutation pass in an `rsync` copy of the tree. Each mutation failed at least one test:
  - `block`'s 30-day cap removed;
  - a manual shut reopened at the month's end;
  - `egress-half` hourly instead of once a month;
  - `egress-shut` at a fixed 60 GiB;
  - `es-stack` not requiring `es-edge`;
  - `nf_conntrack_acct` off;
  - IAP's range taken off the refusals;
  - the outside scan expecting 80 open;
  - the proxy's store moved to `/srv`;
  - the health-checker exclusion dropped from the adapt fixture.

  The lock, the outbound filter, the single batch and the status-file rule each have a test written to fail without
  them (§ Review).
- Diff scan: no local path, personal address, key or token. The addresses are documentation ranges (192.0.2.0/24,
  198.51.100.0/24, 203.0.113.0/24), private ones, and one invented external address in a test.

## Evidence report

See `docs/build/pr/M4c.4a.md`, the PR body. It holds the deliverables, the decisions, the review and the
verification summary.

- **Verdicts:**
  - AC-1 to AC-14 are met.
  - AC-3, AC-4 and AC-5 are fixture-verified (the Compose test, locally); the rest are engineered.
  - CI's journald run of the weekly test is D-M4c.4a-1. The VM's clauses are M4c.10's (§11.1).
- **Size budget:** exceeded, not split (§ Gap table).
- **Deferrals:**
  - Closed: D-M4c.3b-3 and D-M4b.2-2 (its Caddy half).
  - Opened: D-M4c.4a-1 (V, the first weekly `edge` run on `main`; GATE-G3).
- **PR:** #75, base `main`. The chain tip it forks from, `build/m4c.3b-ops-check-alerts-graduation-metrics` @
  deed3f6, was merged to `main` (PR #74) before this run started.
- **ci:** pass #75@bb78c2b (test 51348676996; images 51348676950).
  - Read by `ci-boundary.sh --pr 75 --stack` at 2026-12-23T14:05Z.
  - `test` took 13m3s and `images` 6m11s. `images` ran `caddy validate` for both issuers, `nft --check` on
    the files and on `check_script()`, and the adapt-fixture equality test, all on ubuntu-24.04.
  - `eval-replay` did not run: its paths were not touched.
- **External state at the close:** expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a,M4c.3b)` under
  `ext:merge-in-order`.
- **Outcome:** done. next → M4c.4b.
- **Closed:** 2026-12-23T14:07:09Z
- **Validator:** `check-build-memory.sh . --staged` clean. `check-build-memory.sh .` reports one violation, `docs/build/LEDGER.md.drive-lock`: the drive loop's own lock directory, untracked. Its 59 warnings are earlier tickets' requirement-index notes.
