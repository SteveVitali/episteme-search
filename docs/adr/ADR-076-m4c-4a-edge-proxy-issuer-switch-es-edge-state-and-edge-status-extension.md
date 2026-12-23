# ADR-076: M4c.4a: the proxy's issuer switch and certificate store, the adapt-output lint, `es-edge`'s state and commands, the edge-status interface's three new members, and the weekly edge test

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.4a
- **Requirement ids:** REQ-C1-30, REQ-D1-14, REQ-F1-02, REQ-F1-03, REQ-F1-04, REQ-F1-05, REQ-F1-06, REQ-F1-07,
  REQ-F1-14, REQ-F1-15, REQ-F1-16, REQ-F1-17, REQ-F1-19, REQ-F1-22; discharged here: REQ-C6-15 (proxy-log clause),
  REQ-C6-16 (proxy half), REQ-B2-27 and REQ-D1-09 (the proxy's row), D-M4c.3b-3, D-M4b.2-2 (the Caddy half)
- **Spec:** Part 09 §9.3, §9.4, §9.5, §9.6, §9.7, §9.11; Part 03 §3.1; Part 08 §8.12; Part 11 §11.1, §11.5.2, §11.6

## Context

The contract (`docs/tickets/62_M4c.4a__edge-proxy-certificates-host-firewall.md`) gives this ticket everything
between the Internet and `api`, and its Notes make the Caddy, nftables, sysctl and `es-edge` configuration, `es-edge`'s
state file and its implementation of ADR-075's edge-status interface this ticket's decisions. The spec fixes the
Caddyfile, the table, the sysctls and the shaper's commands. It leaves open how one file serves Let's Encrypt in
production and `tls internal` in tests (§9.3 "Tests"), where `/data` lives, and what `es-edge` keeps. Two §9.7 rules
do not fit ADR-075's interface. `egress-half` is raised once a month, naming ten sources, and the hourly throttle
would repeat it. The ceiling can be raised by `resume --ceiling`, so 60 GiB alone does not mean the port is shut.

## Decision

1. **One Caddyfile, two issuers.** The site imports `tls_{$ES_TLS_ISSUER}`, one of two snippets: `tls_acme`
   (Let's Encrypt at `{$ES_ACME_DIR}`, TLS-ALPN-01 only) or `tls_internal`. The variable has no default, so a missing
   value fails the start (`caddy adapt` refuses an unknown snippet; tested). `compose.prod.yaml` sets `acme` and
   `ES_ACME_DIR=${ES_ACME_DIR:-<staging directory>}`. A new host is on staging until the operator adds the production
   directory to `/etc/es/host.env`, which `es-stack` already passes to Compose (§9.3 "Staging CA"; HUMAN-H18).
   `compose.yaml` and every test use `internal`. The rest of the file is §9.5's text.
2. **The certificate store** is the boot disk's `/var/lib/es/caddy` (0700, root; install and `tmpfiles.d`), mounted
   as `/data`, so Caddy's files are under `/var/lib/es/caddy/caddy/`. ADR-075's `CERT_STORE` named
   `/var/lib/es/caddy/certificates`, one level short. It is corrected here, and the edge test reads the certificate at
   that path inside the proxy. `/config` is a tmpfs (`persist_config off`). The compose file's `caddy-data` volume is
   removed.
3. **The adapt-output lint** (`ops/ci/caddy_lint.py`, standard library) reads `caddy adapt`'s JSON, not the
   Caddyfile. It holds every setting of §9.3, §9.5 and §9.6 by exact value, `write` equal to `config/edge.toml`'s
   `proxy_write_s`, the host and problem type from `config/brand.toml`, and no key the spec does not name (so a
   `flush_interval` fails it). The image output for each issuer is committed under `tests/fixtures/caddy/`. The
   images job regenerates it on the pinned image and requires equality, so the unit lint and its seeded deviations
   run without Docker.
4. **The host firewall files.** `/etc/nftables.d/es-edge.nft` is §9.4's table verbatim. `es-docker-user.nft` holds
   the `DOCKER-USER` rule: containers may reach the metadata server's DNS and nothing else on it. It declares and
   flushes that chain, so `es-edge` owns it; Docker only creates it empty. iptables-nft 1.8.11, which Docker drives,
   reads these rules back as plain `-A DOCKER-USER … -j DROP` lines, and Docker's own appends still work (measured
   in a trixie container). Neither file is loaded by `nftables.service`. `es-edge reload` sends both files and the
   state (shared ranges, blocks, mode) as one `nft -f` batch, which nft applies whole or not at all, and then the
   shaper. One unit orders all of it before `es-stack.service` (`Requires=` and `After=`; a failed reload keeps the
   stack down).
5. **`es-edge`** (`ops/vm/lib/es_host/edge.py`, standard library with `es.clock` and `es.config.edge`, which the
   install now carries for the shared ranges) keeps
   `/var/lib/es/edge/state.json` (0600). Each write goes to a temporary file of its own, is fsynced and renamed, and
   then the directory is fsynced. Every command holds `/var/lib/es/edge/lock` (`flock`) from reading the state to
   writing it, so the 15 s tick cannot write back a state that a `block` or `shut` has just changed. A state file that
   does not parse fails the command, and at boot keeps the stack down: fail closed, the operator repairs it. It holds the mode, its time and who shut it
   (`manual` or `ceiling`), the UTC month, its reply bytes and ceiling, the last counter reading, the blocks with
   reason, start and end, and the VM's addresses. The VM's addresses are read from the metadata server at each reload
   for `block`'s refusal list. `es-edge.timer` (§9.1's name) runs `tick` every 15 s through `Unit=es-edge-tick.service`,
   so it never starts the boot-time load. A counter below the last reading is
   a reset and adds its whole value. A new month zeroes the bytes, restores the 60 GiB ceiling and reopens a `ceiling`
   shut, never a `manual` one. `block --for` above 30 days is cut to 30 days and logged `capped: true`, not refused.
   A range overlapping a different existing block is refused, and the same range renews. `resume --ceiling` must
   exceed the month's bytes, and a plain `resume` at or over the ceiling is refused. Every change writes one JSON line
   with its reason to the journal. Exit 1 is a refusal, 2 usage, 3 a host failure (`nft`, `tc`, a file).
   `/opt/es/host/bin/es-edge` puts `/opt/es/host/lib` on its own path, and the install links it as
   `/usr/local/sbin/es-edge`, so an operator's `sudo es-edge …` finds it on sudo's `secure_path` with no unit
   environment.
   - `block` refuses more than §9.6 lists. Besides private, loopback, link-local, IAP and the VM's own addresses it
     refuses `0.0.0.0/8`, CGNAT (`100.64.0.0/10`), `192.0.0.0/24`, `198.18.0.0/15`, multicast and `240.0.0.0/4`.
     None of these is a client on the Internet.
   - A `shut` while the ceiling holds the port shut makes the shut `manual`. The month's end then does not reopen
     it, because the operator's decision outlasts the meter.
6. **The edge-status interface gains `shut_by`, `ceiling_bytes` and `top_sources`** (ADR-075 decision 5 allows
   members; this ADR names them). `top_sources` is the ten addresses with the most reply bytes on tracked
   connections to 443 and 80, from `/proc/net/nf_conntrack` with `nf_conntrack_acct=1` (§9.4's sysctl). Only an
   address `block` could take counts: the VM's own outbound calls on 443, from containers or its own addresses, are
   left out. The list is written only at 30 GiB or more; below that the file names no client. Each tick keeps its
   list in the state, so a command between two ticks writes the same list. The host check now raises
   `egress-shut` while the mode is `shut` by `ceiling`, and `egress-half` once per UTC month at 30 GiB, with
   `src1`..`src10` (its state file keeps the month). A manual `shut` raises only `edge-mode` after 24 h.
7. **The weekly edge test** (`tests/images/test_edge_compose.py`, `nightly`'s `edge` job, Monday UTC or a dispatch)
   runs `compose.prod.yaml`'s own `proxy` with three overrides: the `internal` issuer, a named `/data` volume and a
   loopback port. Its `api` is a standard-library stub on the app's Python base image. A real api would need the
   database, the migrations and the secrets, and would test none of §9.5's limits better. The application halves are
   cited: the Ask turn cancelled on disconnect (`tests/db/test_ask_stream.py`) and the forwarded-address trust
   (M1.2a). The spoofed-header check is sent from a container on `edge`, so the expected `X-Forwarded-For` is a known
   address.
8. **What the log scan can see (measured on 2.11.9).** At the default level Caddy writes no line for a handled 502 or
   503. A stopped `api` makes the health checker write one every 2 s, and the exclusion removes them. So the Compose
   scan holds the canaries' absence and the exclusion, and the URI and header filter is held by the adapt lint.
9. **The outside scan** (`ops/outside_scan.py`) reports `tcp 443 open`, `tcp 80 refused`, `tcp 22 unanswered` and
   `udp 443 unanswered`, and exits 1 on any other reading. M4c.10 runs it from outside the VM's network. Its loopback
   fixture makes "unanswered" with a listener whose backlog is full. That works on Linux and is stubbed on macOS,
   where the kernel answers anyway.

## Consequences

- The production file reaches a CA only when the operator starts the proxy on the VM (HUMAN-H18). Every CI and local
  path uses `tls internal`, and the socket guard fails a test that dials either Let's Encrypt host.
- A Caddy digest bump (Dependabot, REQ-D1-29) changes the adapt output only if Caddy's defaults change. The images job
  then fails on the fixture's equality until the fixture is regenerated and the lint passes on it.
- `es-edge` is the only writer of the `gate` chain, the sets and `DOCKER-USER`. A hand edit with `nft` is undone by
  the next reload.
- The shaper's `fq_codel` exists on the GCE kernel, not on Docker Desktop's (measured here). Its first run is
  M4c.10's (§11.1), and every other `es-edge` command was run against real `nft` and `tc` in a container.
- The interface has three more members. `es-edge` writes them, and `tests/unit/test_edge_alerts.py` carries them from
  `es-edge`'s state to an `ops.alert` line.
- `es-edge` reads the host's copy of `config/edge.toml`, which the install writes. A release that changes
  `shared_egress_cidrs` reaches the table only when the host files are installed again (RB-10). How host files
  travel with a release is M4c.4b's.
- This ticket leaves `nftables.service` alone. If it were enabled, its `flush ruleset` would empty Docker's rules and
  this table when it starts, so M4c.10 checks that it is disabled on the VM.

## Alternatives considered

- **Two Caddyfiles, or a Compose override that swaps the file.** Refused: the tested file would not be the production
  file.
- **`ES_ACME_DIR` alone selecting `internal`** (an empty directory meaning the local CA). Refused: an unset variable
  in production would silently serve a certificate no browser trusts.
- **`/data` on `es-data`.** Refused by §9.3: snapshots and restores would carry the private key.
- **Loading the table with `nftables.service`.** Refused: that unit's ordering against Docker and `es-stack` is not
  ours. The sets would come up empty, and the mode and blocks would be lost at boot.
- **Refusing a block longer than 30 days.** Refused: an incident command should do the bounded thing and say so.
  The log line records the cap.
- **The full application behind the proxy in the weekly test.** Refused for the reasons in decision 7, and its run
  time.

## Revisit trigger

- Caddy starts writing request lines for handled errors at the default level, or a Caddy bump changes the adapt
  output's shape.
- M4c.10 finds `ens4`, `fq_codel`, `/proc/net/nf_conntrack` or the metadata addresses different on the VM.
- A second shut reason is needed, or the operator wants `egress-half` more than once a month.
- The `nightly` minutes throttle (Q-59) drops the `edge` job's Monday run often enough that a week passes untested.
