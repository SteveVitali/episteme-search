# M4c.4a: the edge — proxy and certificates, host firewall, shaper and ceiling, `es-edge`

Implements `docs/tickets/62_M4c.4a__edge-proxy-certificates-host-firewall.md`. Spec: Part 09 §9.3, §9.4, §9.5,
§9.6, §9.7, §9.11's edge rows; Part 03 §3.1; Part 08 §8.12; Part 11 §11.1, §11.4.3, §11.5.2, §11.6. Decision record:
ADR-076. Base: chain tip `build/m4c.3b-ops-check-alerts-graduation-metrics` @ deed3f6 (PR #74, merged to `main` before
this ticket started: the §11.1 landing barrier, "before M4c.4").

**Requirement ids:** REQ-C1-30, REQ-D1-14, REQ-F1-02, REQ-F1-03, REQ-F1-04, REQ-F1-05, REQ-F1-06, REQ-F1-07,
REQ-F1-14, REQ-F1-15, REQ-F1-16, REQ-F1-17, REQ-F1-19, REQ-F1-22.

**Clauses discharged here** (named, not stamped): REQ-C6-15's proxy-log clause; REQ-C6-16's proxy half; REQ-B2-27
and REQ-D1-09's proxy row (the ACME egress in the client inventory); D-M4c.3b-3 and D-M4b.2-2's Caddy half (DONE).

**Close later (spec §11.1, M4c.10):** REQ-F1-03's serial after a deploy, a reload and a reboot; REQ-F1-04's two
probes; REQ-F1-05's outside scan; REQ-F1-06's and REQ-F1-17's clauses on the VM; the first run of the ACME path, the
table, the shaper with `fq_codel` and the sysctls on the VM.

**Nothing here touches a CA, a cloud or a VM.** Every test uses `tls internal`, and the socket guard fails a test that
dials Let's Encrypt. The production file starts on the staging directory. The first proxy start is HUMAN-H18's.

## Summary

- **The proxy** (`ops/Caddyfile`, `compose.prod.yaml`). §9.5's file on the official `caddy:2.11.9` image by digest,
  no plugins.
  - `import tls_{$ES_TLS_ISSUER}` picks Let's Encrypt (TLS-ALPN-01 at `ES_ACME_DIR`) or `tls internal`. There is no
    default, so a missing value fails the start.
  - Production starts on staging. The operator adds the production directory to `/etc/es/host.env` once the probe
    passes (§9.3).
  - The container is read-only, keeps `NET_BIND_SERVICE` only, and runs with 192 MiB and `GOMEMLIMIT`. Only 443 is
    published. `/data` is the boot disk's `/var/lib/es/caddy` (0700) and `/config` is a tmpfs.
  - `compose.yaml` runs the same file with `tls internal` on `127.0.0.1:8443`.
- **The adapt-output lint** (`ops/ci/caddy_lint.py`). It reads what Caddy will run, not the Caddyfile's text, and
  checks every setting of §9.3, §9.5 and §9.6. `write` must equal `config/edge.toml`'s `proxy_write_s`. No unnamed
  key is allowed, so `flush_interval` fails it.
  - The pinned image's output for both issuers is committed (`tests/fixtures/caddy/`). The `images` job regenerates
    it and requires equality.
  - Each of 48 seeded deviations fails the lint.
- **The host firewall** (`ops/vm/nftables/`). §9.4's `inet es_edge` table verbatim, plus `DOCKER-USER`: a container
  reaches the metadata server's DNS and nothing else of it.
  - Sysctls and `nf_conntrack` loading are in place.
  - `es-stack.service` `Requires=` and follows `es-edge.service`, so a failed edge keeps the stack down.
  - `images` runs `nft --check` on both files and on a sample of every command `es-edge` sends.
- **`es-edge`** (`ops/vm/lib/es_host/edge.py`, `es-edge.service` at boot, `es-edge.timer` every 15 s). The commands
  are `status`, `block`, `unblock`, `shut`, `resume [--ceiling]` and `reload`; each change is logged with its reason.
  - `block` refuses garbage, private, CGNAT, loopback, link-local, multicast, reserved and IAP ranges, and the VM's
    own addresses. A block lasts at most 30 days.
  - A reload re-adds the shared ranges, the blocks with their remaining time, and the mode.
  - The ceiling counts replies on 443 and 80:
    - at 30 GiB, `egress-half` once a month with the ten top sources;
    - at 60 GiB the port shuts, and `resume --ceiling` raises the ceiling;
    - a new month reopens a ceiling shut, never a manual one;
    - a lower counter is a reset.
  - State is written atomically and survives a restart.
- **The edge alerts** (`es_host.ops_check`). `egress-shut` follows the ceiling shut, and `egress-half` is raised once
  a month with `src1`..`src10`.
  - The edge-status interface gains `shut_by`, `ceiling_bytes` and `top_sources` (ADR-076).
  - `CERT_STORE` is corrected to where Caddy writes: `/var/lib/es/caddy/caddy/certificates`.
  - One fixture per alert goes from `es-edge`'s state to an `ops.alert` line.
- **The outside scan** (`ops/outside_scan.py`), which M4c.10 runs: 443 open, 80 refused, 22 and udp 443 unanswered.
- **The weekly `tls internal` Compose test** (`tests/images/test_edge_compose.py`; `nightly`'s `edge` job, Monday UTC
  or a dispatch). It runs `compose.prod.yaml`'s own proxy in front of a stub `api`, and checks:
  - the certificate at the store path;
  - 421, refused SNI, no h3, 405, 413 and 431;
  - the header, body, body-idle and idle limits, each cut on time;
  - a 100 s event stream on HTTP/1.1 and HTTP/2, unbuffered;
  - a client disconnect closing the upstream, and a stalled reader being cut;
  - spoofed forwarding headers discarded, with `X-Forwarded-For` the TCP peer;
  - compression per path;
  - forced 502s and the 30 s hold, then the static 503 with `Retry-After`;
  - a log scan: no canary, no health-checker line.

## Deviations and owned decisions (ADR-076)

- **The issuer switch** is a new variable, `ES_TLS_ISSUER`, beside `ES_ACME_DIR`, so an unset value cannot quietly
  serve a local-CA certificate in production.
- **`es-edge` owns `DOCKER-USER`** and loads both nft files itself, not through `nftables.service`. A hand edit is
  undone by the next reload.
- **`block --for` above 30 days is capped and logged** (`capped: true`), not refused.
- **ADR-075's interface gains three members**, and its `CERT_STORE` was one directory short.
- **What the log scan can see (measured on 2.11.9).** Caddy writes no line for a handled 5xx at the default level, so
  the URI and header filter is held by the adapt lint, and the Compose scan holds the canaries and the health-checker
  exclusion. Removing the exclusion fails the scan.
- **The weekly test's `api` is a stub.** The application halves are cited: the Ask turn cancelled on disconnect
  (`tests/db/test_ask_stream.py`) and the forwarded-address trust (M1.2a).

## Deferrals

- Closed: D-M4c.3b-3 and D-M4b.2-2 (its Caddy half; the row is DONE).
- Opened: D-M4c.4a-1 (V). The `edge` job's first run on `main` under the journald driver on a Linux kernel.

## Review

A fresh-context review found three `es-edge` defects:
- no lock between the 15 s tick and the operator's commands, so a tick could undo a `block`;
- `top_sources` counting the VM's own outbound calls;
- a reload in two batches, which could leave the edge open.

It also found five smaller items: the status file's sources, the renewal batch in `nft --check`, `sudo` finding
the command, exit codes, and a corrupt state file. All are fixed with tests, or recorded in ADR-076. The list is in
`docs/build/runs/M4c.4a.md` § Review.

## Verdicts

- AC-1 to AC-14 are met.
- AC-3, AC-4 and AC-5 are at the fixture-verified layer (the Compose test, locally), the rest at the engineered
  layer.
- CI's journald run of the weekly test is D-M4c.4a-1. The VM's clauses close at M4c.10 (§11.1).
- The size budget is exceeded and the ticket was not split: 3,076 changed lines without `docs/` and fixtures, of
  which 1,818 are tests.

## Verification

All local, on a fresh test server started from the pin:

- `make lint`: clean (ruff, format, mypy over 727 files, `tests.lint` with every rule). `shellcheck` on
  `install.sh`: clean.
- `make pytest PYTEST_WORKERS=2`: 5,721 passed, 4 skipped, 0 failed; the serial leg: 22 passed.
- `make contract`: 455 passed. `make canary`: 16 passed.
- `-m image tests/images/test_caddy_adapt.py`: 3 passed.
- `-m compose tests/images/test_edge_compose.py` with the `local` driver: 28 passed. An earlier attempt hit a setup
  error that did not reproduce.
- On a Linux kernel in a container:
  - `nft --check` of both files and of `es-edge`'s command sample;
  - a real load and run of every `es-edge` command;
  - iptables-nft reading the `DOCKER-USER` rules;
  - the outside-scan tests.
- A mutation pass of ten changes; each failed at least one test.
- CI: read at the boundary and recorded in `docs/build/runs/M4c.4a.md` § Evidence report.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
