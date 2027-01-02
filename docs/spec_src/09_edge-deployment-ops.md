# Part 09 — Edge, deployment and operations

This part states how the one VM is built, exposed, deployed, watched, backed up, upgraded and repaired. Sources: 12_D1
and 16_F1, amended by 17_F2, 18_F3 and 15_E1 and by Q-77, Q-79, Q-81, Q-86, Q-90, Q-92, Q-100 and Q-102. "O1" marks a point no note
settles, decided by the synthesis; "O2" one decided by the review. A value is measured, documented, derived or assumed
where it says so; any other is a design choice.

| Term | Meaning |
|---|---|
| capper | the function that acts on GCP budget notifications |
| `es-deploy` | the script on the VM that applies one release; the deploy workflow calls it (§9.9) |
| ops check | the two 60-second jobs that write `ops.alert` (§9.11) |
| `es-edge` | the host tool and timer that own the host firewall, the egress meter and the incident controls |

## 9.1 Project, infrastructure as code, VM

| Item | Value |
|---|---|
| Project | a new GCP project on Episteme's billing account (Q-25); labels `app=episteme-search`, `cost-line=search` |
| Location | `us-central1`, one zone; everything regional stays in it |
| APIs | compute, iam, iamcredentials, iap, oslogin, sts, secretmanager, artifactregistry, storage, logging, monitoring, pubsub, run, cloudfunctions, eventarc, cloudbuild, billingbudgets, cloudresourcemanager |
| IaC | Pulumi (Python) in `ops/infra/`; state in a versioned project bucket; secrets are created empty |
| Who runs it | the operator, with the operator's own credentials (a budget needs a billing role); CI runs mock tests only |
| VM | `es-vm`, e2-standard-2 (2 vCPU, 8 GB), on demand and never committed (Q-26, Q-54), Debian 13 |
| Hardening | Shielded VM (secure boot, vTPM, integrity monitoring); OS Login; project SSH keys blocked; serial port off |
| Boot disk | 20 GB pd-balanced; also holds the certificate store (§9.3) and host state under `/var/lib/es` |
| Data disk | `es-data`, 50 GB pd-balanced, ext4 `noatime`, mounted at `/srv`; `/srv/pgdata` holds the whole cluster; the only snapshot target; grows online at 70% |
| Disk limits | both disks share 3,000 IOPS and 140 MiB/s (documented, 12_D1) |
| Network | VPC `es-vpc`, subnet 10.10.0.0/24, Private Google Access on; default network unused; one static Standard-tier IPv4 address; no IPv6; no NAT |
| Host software | Docker Engine and Compose plugin (held packages), Ops Agent, nftables, the units below |

No staging environment exists; the local Compose stack and the drill VM take its place.

| Host unit | Runs | Job |
|---|---|---|
| `es-edge.service` | at boot, before `es-stack` | loads the nftables table, the shaper, saved blocks and any saved mode (§9.4, §9.7) |
| `es-edge.timer` | every 15 s | meter, ceiling, expiry of blocks (§9.6, §9.7) |
| `es-secrets.service` | at boot, before `es-stack`; on reload | writes the five secrets to tmpfs (§9.8) |
| `es-gcp-token.timer` | before `es-stack`, then every 20 min | writes the containers' storage token (below, O1) |
| `es-stack.service` | at boot | starts the applied release |
| `es-ops-check.timer` | every 60 s | the host half of the ops check (§9.11, O1) |
| `es-userstate-dump.timer` | hourly | §9.10 (O1) |
| `es-snapshot-sweep.timer` | daily | deletes `predeploy-*` snapshots older than 11 days, whether or not a release runs (§9.10, O2) |

**Identities.** No service-account key exists anywhere. A row names an account by its role. GCP takes account ids of
6 to 30 characters, so the accounts of `es-vm@` and `es-ci@` are `es-vm-sa@` and `es-ci-sa@`; the other three roles
are their own ids (Q-108). No other name changes: the VM, its network tag and every other `es-vm` name stay as written.

| Account | May do |
|---|---|
| `es-vm@` | write logs and metrics; pull from the `es` repository; read the five secrets; list snapshots and disks; delete snapshots named `predeploy-*` (an IAM condition on the name; O2, assumed until M4c.10); read `control/` in `gs://<project>-es-control`; create, list and read objects in `gs://<project>-es-backup`; mint tokens for `es-app@` only |
| `es-app@` | create, list and read `safety/`, and list and read `userstate/manifests/`, in the backup bucket; nothing else |
| `es-ci@` | `artifactregistry.writer` on the `es` repository, by Workload Identity Federation (§9.9) |
| `es-deployer@` | create and list snapshots; read and tag images of the `es` repository (O2); open an IAP tunnel to `es-vm` and log in there by OS Login without administrator rights, with the right to act as `es-vm@` that this login needs (assumed until M4c.10); by federation (§9.9) |
| `es-capper@` | `compute.instances.stop` and `.get`; replace `control/gcp-budget.json` |

- **Storage from containers (O1).** Containers cannot reach the metadata server (§9.4) and no key exists, yet the safety
  records and the restore gate (Part 03 §3.11) use Cloud Storage from containers. `es-gcp-token` therefore mints a
  one-hour token for `es-app@` by impersonation and writes it to `/run/es/gcp/token` (tmpfs, mounted read-only in `api`,
  where `es-admin` also runs, the worker and migrate). A stale token makes an upload fail, which fails the revocation,
  suppression or other restriction that needed it (unless the operator repeats it with `--mirror-later`, Part 08 §8.12)
  and raises the alert.
- **Create and read, never delete (O1).** 12_D1 gave `es-vm@` create rights only; the restore gate, the dump-age check
  and `es-restore` also read. Neither account can delete or overwrite in the backup bucket.
- **One replaceable object (O1).** Replacing an object needs delete rights, so `es-capper@` holds create and delete
  under a condition on that one object name.
- **Evaluation bucket** (created at M4c.1): no lifecycle, except age 97 days on any `text/` prefix (Part 10 §10.6).

## 9.2 The spend-cap layers

| Line | 1 · software, before spending | 2 · vendor limit | 3 · GCP backstop |
|---|---|---|---|
| Claude | reservations, `llm_day`, `llm_month`, `variable_month` (Part 06 §6.9, §6.10) | dedicated Anthropic workspace, spend limit **$22** (`llm_month` + 10%) | — |
| Voyage | `voyage_day`, `voyage_month`, `variable_month` (Part 05 §5.11) | project limits: 8 M TPM for `voyage-4-lite` (derived: 2 × Part 04 §4.12's 4 M) and 600 RPM until the backfill is done; then 400,000 TPM and 600 RPM for embeddings, 200,000 TPM and 60 RPM for the reranker (assumed, from Part 10 §10.4's demand and a peak; O2). They bound the rate, not the spend | — |
| GCP | fixed lines; egress ceiling (§9.7) | — | project budget **$64**, stop at **$76.80** |

Budget values are Part 10 §10.5's; this section owns the vendor and GCP controls.

- **One Voyage project (Q-100).** Evaluation and production use one project, H3's, with training on API data switched
  off. It has two API keys (Q-102): the evaluation key, in the operator's local environment file, and a second key for
  production, in `es-voyage` (§9.8), added at H11. A leaked evaluation key is revoked without stopping production, and
  the reverse (RB-6). The project limits above are therefore shared, and their lowering after
  the backfill covers evaluation too. Evaluation runs keep clear of the service's limits by when they run: M1.9 and M3.9
  run before any production key exists, under the backfill values, and M4c.7's runs (R6, ρ on the production corpus,
  the benchmark) run in the backfill window, before the limits are lowered. A later run that calls Voyage (Part 10
  §10.14's re-runs after launch) shares the steady limits with the service; one that would exceed them, such as a
  re-embedding of S1, is run as the backfill is: the operator raises the limits to the backfill values for the run and
  lowers them after, and records both changes in the operations log. The Voyage dashboard then shows evaluation spend
  beside the service's; the monthly cost review (Part 10 §10.5) sets it apart by the evaluation ledger (Part 10 §10.14)
  before comparing.

- **Anthropic's answers.** A 400 `invalid_request_error` whose message says the specified usage limits are reached,
  and a 429 `enforced_spend_limit_reached` (no `retry-after`), both become 503 `llm-budget-exhausted` after exactly
  one call, and set `llm_vendor_block` (Part 06 §6.10).
- **The GCP budget** covers this project only, with `INCLUDE_ALL_CREDITS`; thresholds 0.5, 0.8 and 1.0 of actual spend
  and 1.0 of forecast. It notifies the billing administrators and Pub/Sub topic `es-budget-topic`. $64 is the expected
  GCP line of $63.50 (Part 10 §10.5) rounded up.
- **The capper**, `es-capper`, is a Cloud Run function (Python) on that topic. It must survive a compromised VM, so it
  runs outside it.

| Notification | Action |
|---|---|
| `costIntervalStart` is not the current UTC month | ignore |
| any other | replace `control/gcp-budget.json` = `{"month":"YYYY-MM","ratio":n,"written_at":…}`, so that a silent feed shows as an old file (§9.11; O2) |
| ratio ≥ 1.2 | the above; stop `es-vm` if it runs; log `capper.stopped`; alert (A7) |

The capper is idempotent, never disables billing (that can delete the disks a restore needs) and never starts anything
(RB-7).

- **Effects on the VM** of a control file for the current month with ratio ≥ 1.0: one `ops.alert`; 2xx request logs
  sampled at 10% (§9.11); and the cut of `variable_month` to **$22.93**, by Part 10 §10.5's formula (Q-66). The worker
  half of the ops check applies the cut. A file of another month is ignored, and a ratio below 1.0 changes nothing. The
  host half fetches the file every 5 minutes (assumed) and mounts it read-only for the worker and `api` (O1).
- **Why 120%.** The GCP lines are about 95% fixed (derived), so a 20% overrun means abuse or a fault, not drift.
  Notifications lag by hours, and a stopped VM still bills about $16.8 a month (derived). Part 10 §10.5 has every total.
- **Worksheet lines.** Part 10's `assumptions.csv` carries each GCP line of 12_D1 with its evidence class: VM, boot and
  data disks, static IPv4, snapshots, backup and control buckets, Artifact Registry, Secret Manager, logging,
  monitoring metrics, alert policies, Standard-tier egress, capper function and Pub/Sub.

## 9.3 DNS and certificates

The operator adds three records to the zone that serves `episteme.live` (its host is found at HP-3), **before** the
first proxy start, because issuance needs them. Nothing else in the zone changes.

| Name | Type | TTL | Value |
|---|---|---|---|
| `search` | A | 300 | the static address of `es-vm`; it survives stop, start and rebuild |
| `search` | CAA | 300 | `0 issue "letsencrypt.org"` |
| `search` | CAA | 300 | `0 issuewild ";"` |

- There is no AAAA record (Q-61): clients with IPv6 only and no NAT64 cannot connect.
- The CAA set carries no `accounturi` or `validationmethods`, because a rebuilt VM makes a new ACME account and RB-11's
  fallback uses another method. CAA at `search` overrides any CAA Episteme later puts at the apex.
- If Episteme moves its zone, the three records move with it (RB-11), and the operator repeats the probe. A missing
  address record also fails the uptime check (§9.11).

| Certificate item | Value |
|---|---|
| Issuer | Let's Encrypt only, no fallback issuer (it matches the CAA), `classic` profile, P-256, no account e-mail |
| Challenge | TLS-ALPN-01 only; it needs 443 open to the world |
| Storage | `/var/lib/es/caddy` on the boot disk, mounted at `/data`, mode 0700; not on `es-data`, so no private key enters a snapshot or restore |
| Staging CA | `ES_ACME_DIR` selects the directory; a new host passes the probe on Let's Encrypt staging, then on production |
| Tests | `tls internal` in CI and local Compose; the drill VM does not start the proxy |

| Event | Issuances used |
|---|---|
| Deploy, rollback, Caddyfile reload, proxy bump (≤ 15 s down), RB-4 | 0 |
| Reboot, capper stop and start | 0, or 1 if the certificate expired meanwhile |
| VM rebuild or new boot disk | 1 of 5 a week (new account and certificate) |
| Renewal (ARI, or one third of the life left) | exempt under ARI |
| Key compromise (RB-6) | 1 |

Let's Encrypt limits (documented, 16_F1): per 7 days, 5 certificates for this name and 50 for the registered domain,
shared with Episteme; 5 failed authorizations an hour. Lifetimes are 90 days now, 64 from 2027-02-10 and 45 from
2028-02-16. No expiry e-mail is sent, so §9.11 watches.

**Accepted as lost (Q-61):** absorption of volumetric floods, a hidden origin address, IPv6, HTTP/3, bot challenges, and
matching by network or country. Two residuals of 16_F1 are accepted with it (O2). R-F1-6: one address inside every
limit could bring the 60 GiB ceiling within 7.2 h, if responses near 125 KB existed (derived, §9.7). R-F1-8: about 32
addresses (2,000 ÷ 64) fill the total of open connections, and a small SYN flood can deny service; RB-3 and RB-13 are
the answer. Two floods in 30 days, or more than 4 hours a month lost, put the question to the
operator again.

## 9.4 Firewalls, container network, port 80

**GCP firewall** (VPC `es-vpc`, rules target the tag of `es-vm`; rule logging off; everything else is the implied deny):

| Rule | Priority | Source | Ports | Note |
|---|---|---|---|---|
| `es-allow-web` | 1000 | 0.0.0.0/0 | tcp 443, 80 | nothing listens on 80, so the kernel resets the connection |
| `es-allow-iap-22` | 1000 | 35.235.240.0/20 | tcp 22 | SSH through IAP only |
| `es-deny-incident` | 500 | up to 5,000 CIDRs | tcp 443, 80 | disabled while empty; new connections only; each entry reviewed at 30 days |

`udp:443` stays closed (no HTTP/3).

**Port 80** is admitted and unserved. A client given `http://` by mistake fails at connect and never sends its key
(Q-68). Plain HTTP on 443 gets 400 from the TLS layer, unread.

**Host firewall**, `/etc/nftables.d/es-edge.nft`, separate from Docker's rules. Loaded and reloaded on nftables 1.1.3 in
a container (measured, O1, and again after O2's changes); not yet run on the VM. The chain `gate` is O1's, for `shut`
(§9.6); the chain `out` is O2's.

```nft
define wan = "ens4"
table inet es_edge
delete table inet es_edge
table inet es_edge {
  set block4  { type ipv4_addr; flags interval, timeout; }
  set shared4 { type ipv4_addr; flags interval; }          # shared_egress_cidrs
  set syn4    { type ipv4_addr; size 65535; flags dynamic, timeout; timeout 1m; }
  set conn4   { type ipv4_addr; size 65535; flags dynamic; }
  counter web_tx {}
  counter d_block {}
  counter d_syn {}
  counter d_conn {}
  counter d_total {}
  chain gate {}                    # rewritten by es-edge: empty or shut
  chain pre {                      # before Docker's DNAT: the original port is visible
    type filter hook prerouting priority mangle; policy accept;
    iifname != $wan accept
    meta l4proto != tcp accept
    tcp dport != { 80, 443 } accept                         # SSH over IAP is never limited
    jump gate
    ip saddr @block4 counter name d_block drop              # cuts open connections too
    ip saddr != @shared4 tcp flags & (syn|ack) == syn update @syn4 { ip saddr limit rate over 20/second burst 100 packets } counter name d_syn drop
    ip saddr != @shared4 tcp dport 443 ct state new add @conn4 { ip saddr ct count over 64 } counter name d_conn drop
    tcp dport 443 ct state new ct count over 2000 counter name d_total drop
  }
  chain post {                     # replies on 443 and 80 only
    type filter hook postrouting priority mangle; policy accept;
    oifname $wan ct direction reply ct original proto-dst { 80, 443 } meta mark set 1 counter name web_tx
  }
  chain out {                      # on the host only root reads the metadata server
    type filter hook output priority filter; policy accept;
    ip daddr 169.254.169.254 tcp dport 80 meta skuid != 0 drop
  }
}
```

| Mode | What `es-edge` writes into `gate` |
|---|---|
| open | nothing |
| shut | `counter name d_block drop` |

- **L1a values** (assumed, 16_F1; tuned from the drop counters): per address 64 open connections and 20 new a second
  with a burst of 100; in total 2,000 open. Basis: an idle TLS connection costs 29 to 53 KB, so
  2,000 cost 70 to 100 MB, and a handshake costs 0.96 ms of CPU (measured, 16_F1). 16_F1's total of 200 new connections
  a second is dropped (O2): ten addresses inside their own limit, or forged SYNs, would fill it and shut out every other
  client, while SYN cookies and the other limits already bound the cost.
- **Sysctls:** `net.ipv4.tcp_syncookies=1`, `net.netfilter.nf_conntrack_max=131072`,
  `net.netfilter.nf_conntrack_tcp_timeout_established=7440`, `net.core.somaxconn=4096`,
  `net.netfilter.nf_conntrack_acct=1` (byte counts for §9.7, O2).
- **A reload empties the sets and counters.** `es-edge` then re-adds blocks and mode from its state file and treats a
  lower `web_tx` as a reset (§9.7).
- **Boot order.** `es-edge.service` completes before `es-stack.service` starts; if it fails, the stack does not start.
- **Metadata server.** A rule in Docker's `DOCKER-USER` chain drops container traffic to 169.254.169.254. Port 53 to it
  stays open, because it is the VM's resolver and Docker forwards container lookups there (O1, assumed; M4c.10 checks).
  On the host only root keeps access (chain `out`, O2): the deployer's login (§9.9) must not be able to take the token
  of `es-vm@`, which reads the secrets.

| Compose network | Members |
|---|---|
| `edge` (fixed subnet) | `proxy` at a fixed address, `api` |
| `data` | `db`, `migrate`, `api`, `worker` |
| none (`network_mode: none`) | `extract`, reached over its socket (Part 03 §3.1; O2) |

`db` is not on `edge`. Only `proxy` publishes a port (443). `proxy` stays on a bridge: host networking would bypass the
metadata rule.

## 9.5 The proxy: limits, deadlines, streaming, logs, compression

`proxy` is the official Caddy image, by digest, at least 2.11.9 and without plugins. It keeps its ACME store at `/data`,
uses a tmpfs at `/config`, and runs read-only with `cap_drop ALL` plus `NET_BIND_SERVICE`, 192 MiB of memory and
`GOMEMLIMIT=160MiB`. 2.11.6 resets quiet HTTP/2 streams; 2.11.7 and 2.11.8 fix it (16_F1).

| Limit | Value | Relation or reason |
|---|---|---|
| `read_header` | 10 s | closes slow headers and silent connections (measured, 16_F1) |
| `read_body`, `read_body_idle` | 15 s, 5 s | slow POST; does not cut a response (measured, 16_F1) |
| `request_body max_size`, `request_buffers` | 64 KiB | above the app's 16 KiB (Part 01 §1.3), so the app still answers 413; a slow body never holds an app slot |
| `max_header_size` | 16 KiB | above Part 01's 4 KiB URL plus headers. Caddy adds about 4 KiB of slack (measured, O1): over HTTP/1.1 17 KiB passed and 24 KiB got 431; over HTTP/2 17 KiB ended without a status |
| `write`, `write_idle` | 130 s, 20 s | `write` cuts a live stream (measured), so it is ≥ `ask_deadline_s` + the 30 s hold of a restart + 10 s |
| `idle` | 60 s | connection hoarding |
| upstream | keep-alive 30 s; 100 connections | uvicorn runs with `--timeout-keep-alive 75`; HTTP/2 allows 250 streams a connection |

**Deadlines.** `ask_deadline_s` is **90**, for REST and MCP, from receipt to the last byte. Startup refuses any value
unless this relation holds:

```text
ask_deadline_s ≤ proxy_write_s − 40     proxy_write_s = 130  (Caddy write)
```

A deploy or a restart does not wait for it: `api` gets 10 s to finish (uvicorn `--timeout-graceful-shutdown 10`,
`stop_grace_period: 12s`; Q-86), and a longer stream is cut (§9.9).

`proxy_write_s` is an application setting (O1); a CI lint compares it with the `caddy adapt` output. The application's
`config/edge.toml` (O1 name) holds it, `ip_rate`, `ip_inflight` and `shared_egress_cidrs`; `es-edge` reads the same
file. The LLM deadlines inside the 90 s are Part 06 §6.7.

**Streaming.** Headers and the `turn` event go out at once. A `: keep-alive` comment follows at most 15 s after the last
byte. The stream closes at the deadline. Responses carry `Content-Type: text/event-stream` and
`Cache-Control: no-store, no-transform`; `X-Accel-Buffering: no` stays as a generic hint. `flush_interval` is never set
(Part 03 §3.1): Caddy flushes this type by itself.

**Responses the proxy makes itself** carry no request id. 400, 405, 413 (over 64 KiB), 421 and 431 have no problem body;
502 to 504 become a static 503 `service-unavailable` with `Retry-After: 30`. An unknown SNI gets no certificate; a Host
that differs from the SNI gets 421. With `api` down a request waits up to 30 s, then gets that 503 (measured, O1, and
again with one upstream, O2: 503 after 30 s; a request sent 1 s after the upstream stopped, which came back at 8 s, was
held and answered 200). This is also the maintenance answer.

**Compression** covers JSON, problems, HTML and CSS. It never covers SSE (by type) or pages that set or read a cookie
(`/account*`, `/auth*`, `/keys*`, `/signin*`, `/signup*`), because compressing a page that mixes a secret with
attacker-chosen text leaks the secret (BREACH). The last two paths are O1's, from Part 08's routes.

**Logs.** Access logs are off. Caddy's 5xx error lines would carry the URI and headers, so the log filter deletes both;
address and status remain. Health-checker lines are excluded (O1), because a stopped `api` would log a failure every
2 s.

`ops/Caddyfile` validates on Caddy 2.11.9. With `tls internal` and a stub upstream, that image gave: 421, refused SNI,
405, 413, zstd on JSON and none on SSE or cookie pages, spoofed forwarding headers discarded, the 30 s hold, and no
canary in the log (measured, O1). With one upstream it validates again, and the hold above was run (O2); the other
checks were not repeated, because nothing they read changed. The ACME path has not run.

```caddyfile
{
	persist_config off
	auto_https disable_redirects
	grace_period 10s
	log {
		output stderr
		exclude http.handlers.reverse_proxy.health_checker.active
		format filter {
			wrap json
			request>uri delete
			request>headers delete
		}
	}
	servers {
		protocols h1 h2
		strict_sni_host on
		max_header_size 16KiB
		timeouts {
			read_header 10s
			read_body 15s
			read_body_idle 5s
			write 130s
			write_idle 20s
			idle 60s
		}
	}
}
search.episteme.live {
	tls {
		issuer acme {
			dir {$ES_ACME_DIR}
			disable_http_challenge
		}
	}
	header Strict-Transport-Security "max-age=15552000"
	@method not method GET HEAD POST PATCH DELETE OPTIONS
	respond @method 405
	request_body {
		max_size 64KiB
	}
	request_header -Forwarded
	request_header -X-Real-IP
	request_header -True-Client-IP
	request_header -X-Client-IP
	request_header -CF-*
	@public not path /account* /auth* /keys* /signin* /signup*
	encode @public zstd gzip {
		match {
			header Content-Type application/json*
			header Content-Type application/problem+json*
			header Content-Type text/html*
			header Content-Type text/css*
		}
	}
	reverse_proxy api:8000 {
		lb_try_duration 30s
		health_uri /healthz
		health_interval 2s
		request_buffers 64KiB
		transport http {
			dial_timeout 3s
			keepalive 30s
			max_conns_per_host 100
		}
	}
	handle_errors 502 503 504 {
		header Content-Type application/problem+json
		header Retry-After 30
		respond `{"type":"https://episteme.live/problems/service-unavailable","title":"Service unavailable","status":503}` 503
	}
}
```

## 9.6 Client IP, request-rate layers, plain HTTP, incident controls

**Client IP.** `trusted_proxies` is unset, so Caddy discards every incoming `X-Forwarded-*` and writes the TCP peer.

1. uvicorn runs with `--proxy-headers --forwarded-allow-ips <the proxy's fixed address>`.
2. One helper, `client_ip(request)`, returns `request.client.host`. A lint forbids any other reader of a forwarding
   header.
3. In production a non-global address is not a client: per-IP throttles skip it, per-account limits still apply, and
   `client-ip-lost` fires unless the request is a health check or the deploy smoke test.
4. Grouping IPv6 by /64 and the keyed hash form of an address are Part 08 §8.5's. Production sees IPv4 only.

| Layer | Where | Limit (assumed, 16_F1) |
|---|---|---|
| L1a connections | nftables | §9.4 |
| L1b requests | app, per process, before any SQL | `ip_rate` 100 per 10 s, then 429 `rate-limited` with `Retry-After`; `ip_inflight` 32, same answer |
| L2, L3 | app | Part 08 §8.5; the order of all checks is Part 08 §8.6 |

- **Shared egress.** `shared_egress_cidrs` is seeded with Anthropic's `160.79.104.0/21` and `153.61.208.0/20`
  (documented, 16_F1), because users of one hosted client share its addresses. They skip the per-address part of L1a
  (totals hold) and get 4 × L1b. Nothing blocks an address by itself (Q-81); the operator does.
- **Failed-auth exemption.** A key that authenticated from the same address in the last 10 minutes skips the failed-auth
  throttle (Part 08 §8.5). The database lookup still runs, so a revocation stays immediate.
- **`block` refuses** private, loopback, link-local and IAP ranges and the VM's own address (O1: the probe calls from
  it), and touches no port but 443 and 80.

**Plain HTTP reaching the app** (a later listener or a proxy mistake): any request from a global address whose scheme is
not `https` gets 403 `invalid-request` (Part 01 §1.3). A live key in its header, query or body is revoked at once with
reason `leak_http`, through Part 08 §8.4's path (Q-49). Health checks and the smoke test come from private addresses and
pass.

**Callers are never challenged by user agent.** MCP clients connect directly, over IPv4 only.

**Incident controls.** `es-edge` is standard-library Python under systemd. Every command takes `--reason` and logs it;
state lives in `/var/lib/es/edge`.

| Command | Effect | Speed |
|---|---|---|
| `status` | mode, month bytes, counters, blocks, top sources by connections and by bytes | — |
| `block <cidr> --for 24h`, `unblock <cidr>` | `block4`, with expiry; a block lasts at most 30 days | immediate; cuts open connections |
| `shut`, `resume [--ceiling <GiB>]` | drops 80 and 443 unanswered; reopens | immediate |

| Need | Control |
|---|---|
| One address or range for longer | `es-deny-incident` (stops new connections before the VM) |
| A network or country | expand to prefixes by hand, then the rows above |
| A sign-up wave | `es-admin signup pause`, lower sign-up budgets, raise the age gate (Part 08 §8.1, §8.12; RB-C6-1) |
| Methods | `@method` in the Caddyfile |

A refused request costs 94 to 100 µs in process (measured, 16_F1).

## 9.7 Outbound clients, egress shaper and ceiling

| Client | Hosts | May carry |
|---|---|---|
| Claude | `api.anthropic.com` | document and query text (Part 02 §2.10) |
| Voyage | `api.voyageai.com` | document and query text |
| CC-NEWS reader | `data.commoncrawl.org` | nothing |
| GitHub sign-in and leak reports | `github.com`, `api.github.com` | identity calls only |
| Google | `*.googleapis.com` | safety records, user-state copies, logs |
| Webhooks | any host that passes Part 07 §7.6 | match payloads only |
| Proxy | the ACME directory host | certificate orders |

Each application client refuses any other host. A list on the VM itself is impossible, because customers choose webhook
hosts.

**Shaper.** A `tc` HTB class of 20 Mbit/s on the WAN interface takes the traffic that §9.4 marks (replies on 443 and
80); the default class is unshaped. That is at most 8.4 GiB or $0.71 an hour (derived, $0.085 a GiB). HTB classes and
the mark filter loaded in a container (measured, O1).

```text
tc qdisc  del dev ens4 root                (ignore an error; replacing a loaded HTB root fails: measured, O1)
tc qdisc  add dev ens4 root handle 1: htb default 10
tc class  add dev ens4 parent 1: classid 1:10 htb rate 10gbit
tc class  add dev ens4 parent 1: classid 1:20 htb rate 20mbit ceil 20mbit
tc qdisc  add dev ens4 parent 1:20 handle 20: fq_codel
tc filter add dev ens4 parent 1: protocol ip prio 1 handle 1 fw flowid 1:20
```

**Ceiling (Q-67).** Every 15 s `es-edge` runs:

```text
delta        = web_tx − last        if web_tx ≥ last, else web_tx      (reload or reboot)
month_bytes += delta; last = web_tx; state written atomically
new UTC month: month_bytes = 0; ceiling = 60 GiB; a shut made by the ceiling reopens
month_bytes ≥ 30 GiB    → egress-half, once a month
month_bytes ≥ ceiling   → shut, egress-shut
```

- Only `es-edge resume --ceiling <GiB>` (above `month_bytes`) or the month's end reopens the port. A manual `shut` is
  reopened only by `resume`.
- `egress-half` names the ten sources with the most reply bytes on tracked connections, so that the hours before `shut`
  can be used to block one (O2).
- A month is bounded at 60.1 GiB: $5.10 if Episteme has used the 200 GiB shared free tier, else $0 (derived). At full
  attack rate the alert comes after 3.6 h and the stop after 7.2 h. Without the shaper and ceiling, line rate costs $142
  an hour (derived) and the capper reacts hours later.
- Expected egress is 7.9 GiB a month (derived). Uploads and vendor calls are not counted; the capper covers them.

## 9.8 Secrets

| Secret | Content | Mounted in | Rotation |
|---|---|---|---|
| `es-anthropic` | key of the dedicated workspace | api | 180 days |
| `es-voyage` | the production key of the one Voyage project, H3's: a second key, never the evaluation key (§9.2; Q-100, Q-102) | api, worker | 180 days |
| `es-github-oauth` | client id and secret | api | on a leak |
| `es-app-keys` | the members below | each member as its own file, only where the table says (O2) | by member |
| `es-db` | passwords of `es_owner`, `es_api`, `es_worker` | db, migrate, api, worker (each its own role's) | on a leak |

| Member of `es-app-keys` | Mounted in | Use | Rotating it |
|---|---|---|---|
| `cookie_key` | api | OAuth binding, PKCE, sign-up cookie, CSRF (Part 08 §8.1, §8.2); rotated every 90 days | breaks only sign-ins in flight |
| `ip_key` | api | keyed hash of addresses (Part 08 §8.5) | resets per-IP state |
| `identity_key` | api | hash of banned GitHub ids (Part 08 §8.11) | never while a ban is live |
| webhook master | api, worker | derives signing secrets (Part 07 §7.5) | only with Part 07's `secret_version` procedure |
| `cursor_key` | api | seals cursors (Part 07 §7.7) | invalidates open cursors |
| `probe_key` | api; host | the probe stream (§9.9) | none visible |
| `probe_api_key` | host | an ordinary `esk_` key of the operator's account, for probe check 9 (O1); absent until that account exists; a launch-checklist item | mint and replace |

- No key signs sessions: sessions are rows, and signing everyone out deletes the rows (Part 08 §8.2).
- **Delivery.** `es-secrets.service` reads the `latest` version of each secret as `es-vm@` at boot and on
  `systemctl reload es-secrets`, and writes `/run/es/secrets/` (tmpfs, mode 0400, owned by the reading
  container's uid, one file per secret, member and consumer). Containers get them as Compose file secrets; `extract`
  gets none (O2). They are never in environment variables, images, the
  repository, CI, logs or Pulumi state.

## 9.9 Build, deploy, migration safety, probe

**Build.** Every push runs lint and tests without cloud credentials and builds `app` and `db` (Part 11 §11.6). On
`main`, CI pushes both by digest to `us-central1-docker.pkg.dev/<project>/es/` as `es-ci@` (the account `es-ci-sa@`,
§9.1), and keeps the release file `release.json` = `{app_digest, db_digest, git_sha, migrations[]}` as an artifact of
that run (O2). The repository keeps the 10 newest digests and every tagged image, and deletes untagged images at 30
days.

**Credentials (Q-77).** Required reviewers are not available on this private repository's plan, so no GitHub Environment
is used: nothing deploys until the operator starts the workflow, and Google gives its token only to that workflow. Both
federation conditions compare the claims below by value (names O2):

| Claim | `es-ci@` (image push) | `es-deployer@` (deploy and rollback) |
|---|---|---|
| `repository_id`, `repository_owner_id` | the repository's and its owner's numeric ids | the same |
| `ref` | `refs/heads/main` | `refs/heads/main` |
| `event_name` | `push` | `workflow_dispatch` |
| `workflow_ref` | `<owner>/episteme-search/.github/workflows/images.yml@refs/heads/main` | `<owner>/episteme-search/.github/workflows/deploy.yml@refs/heads/main` |
| `actor_id` | not compared | the operator's numeric account id (the claim is documented; that a run which another workflow starts with its own token then gets nothing is assumed until M4c.10) |

Ids are compared, not names, so a new repository under an old name gets nothing. Who may start the workflow, and who may
change `main`, is who may write to the repository: the operator (H2).

**Release contents (O1).** The `app` image carries the files a release needs outside containers: `compose.prod.yaml`
(with the pinned `proxy` digest), `Caddyfile`, `config/`, and `ops/vm/` (host units, `es-edge`, `es-deploy`, nftables,
sysctls). `es-deploy` copies them from the image at the given digest to `/opt/es/releases/<git_sha>/`. The registry rule
of step 1 governs `app` and `db`; the proxy's public digest is trusted because it is part of the release. Host files are
installed by the operator (RB-10); `deploy.applied` reports whether they match the release.

**The workflow `deploy.yml`** (`workflow_dispatch` only, on `main`, one run at a time; inputs `action` = `deploy` or
`rollback`, and `git_sha`):

1. *deploy:* refuse a commit whose `test` or `images` run on `main` did not succeed, and read the latter's
   `release.json`. *rollback:* take the digests from the tags `applied-<git_sha>`; only the last five applied releases
   have one;
2. if the release adds migrations, snapshot `es-data` as `predeploy-<git_sha>`;
3. open SSH to `es-vm` through IAP as `es-deployer@` and run `sudo es-deploy <app digest> <db digest> <git_sha>`. The
   login has no other sudo rule, and `es-deploy` accepts only these three arguments, matched against a strict pattern
   (assumed until M4c.10);
4. after a success, tag both images `applied-<git_sha>` and drop all but the five newest such tags, so a rollback or a
   rebuilt VM can always pull them (O2).

**`es-deploy`** holds a lock, one run at a time; state in `/var/lib/es/deploy/applied.json` (the last five applied
releases).

| Step | Action |
|---|---|
| 1 | refuse a tag, or a digest outside the project's `es/` repository |
| 2 | pull by digest; copy the release files; `caddy validate` and `nft -c` |
| 3 | if `db_digest` changed, recreate `db`; requests wait in the proxy for at most 30 s |
| 4 | if migrations are pending, make a user-state copy (Part 03 §3.11.3); run `migrate`: migrations, then the restore gate (Part 03 §3.11); the old `api` keeps serving |
| 5 | recreate `api`: 10 s to finish (§9.5), then the new container; wait at most 180 s for `/healthz` to report the new digest with the gate open |
| 6 | reload the proxy if the Caddyfile changed (recreate it if its digest changed) |
| 7 | restart `extract` and `worker`; jobs are fenced (Part 03 §3.8) |
| 8 | write `applied.json`; log `deploy.applied` |

- **What a deploy costs the caller (Q-81, Q-86).** New requests are held by the proxy until `api` answers again; a
  request that is still running 10 s after the stop fails, and a longer stream is cut. An Ask cut this way settles as
  orphaned (Part 06 §6.9). "About 10 s" is the ruling's figure; M4c.10 measures it.
- **On a failure** the script stops at that step, logs `deploy.failed` with the step and the reason, and the job fails;
  A7 alerts. Nothing is undone and nothing is retried by itself. Before step 5 the old release still serves; after it,
  the operator reads the log and either starts `rollback` or fixes forward (RB-1, RB-2). Migrations are not reversed,
  which is why they expand first.
- **No second writer.** Nothing on the VM polls for a release, and no object in a bucket names one (Q-81).

**Migration safety.** A release's migrations work with the previous release's code. A destructive statement (`DROP`,
`RENAME`, `ALTER … TYPE`, `SET NOT NULL` on existing data) carries a `-- contract-after: <release>` header naming a
release already applied; a CI lint enforces it. Ownership of migration files is Part 11 §11.7.

**`/healthz`** (outside `/v1` and OpenAPI; `Cache-Control: no-store`):

| State | Answer |
|---|---|
| gate open and Postgres answers | 200 `{"status":"ok","release":"sha256:…","worker_heartbeat_age_s":n,"ingest_lag_s":n,"client_ip":"…"}` |
| anything else | 503 `service-unavailable` problem (Part 01 §1.7) whose `detail` names the state: starting, gate closed, database unreachable |

`client_ip` echoes the caller's own address through §9.6's helper (O1), so check 7 needs no secret. A
stale worker or late ingest does not change the status; the ops check reports them. The body holds no secret.

**Probe stream (O1; S-88).** `GET /internal/probe/stream` with `Authorization: Bearer <probe_key>` sends SSE for 100 s
with a keep-alive every 10 s (assumed). Any other request there gets the 404 of an unknown path. It sits outside
`/v1`, OpenAPI, quotas and the ledger, and is not bound by `ask_deadline_s`.

**The probe** (`ops/vm/es-probe`, through the public name). The operator runs it on the VM from the launch checklist: on
the staging CA, on the production CA, again after RB-6, RB-10 and RB-11 (Q-81), and after an RB-1 release that changes
the Caddyfile or the proxy digest. It does not run by itself, and it gates no deploy; `es-deploy` waits for `/healthz`
instead.

| # | Check | Pass |
|---|---|---|
| 1 | DNS | A is the static address only; no AAAA; CAA as §9.3 |
| 2 | TLS | Let's Encrypt chain, SAN exactly the host, at least 10 days left, TLS ≥ 1.2, HSTS present |
| 3 | Port 80 | connection refused, zero bytes sent |
| 4 | Wrong SNI; wrong Host | handshake failure; 421 |
| 5 | `/healthz` | the new digest, gate open |
| 6 | Probe stream | 100 s, no gap over 15 s, not cut |
| 7 | Spoofed forwarding headers on `/healthz` | `client_ip` is global and is not the spoofed value |
| 8 | Over HTTP/1.1: a 24 KiB header; a 17 KiB body | 431; the app's 413 problem |
| 9 | MCP `tools/list` with an agent User-Agent, and with none, under `probe_api_key` | 200 |

- Check 8's header is 24 KiB, not 16_F1's 17 KiB, because of the slack measured in §9.5 (O1).
- `tools/list` needs a key and `probe_key` is not one, so check 9 uses `probe_api_key`. While that member is absent,
  check 9 passes on the app's own 401 `unauthenticated` problem for both calls (O1).
- While `ES_ACME_DIR` names the staging CA, check 2 expects that CA's chain (O1).
## 9.10 Snapshots, user-state copies, drills

What each copy holds, the gate and the cold path's steps are Part 03 §3.11; this section owns schedules, grants and
drills.

| Copy | Schedule and lifetime |
|---|---|
| Snapshots of `es-data` | schedule `es-data-4h`, every 4 h from 00:00 UTC; `--max-retention-days 11`, then a 3-day recycle bin, so at most 14 days; stored in `us-central1`; `--on-source-disk-delete apply-retention-policy` |
| `predeploy-*` | before a release with migrations, and by RB-9; deleted after 11 days by the daily sweep of §9.1, which no release gates (O2) |
| `gs://<project>-es-backup/safety/` | before each change commits (Part 03 §3.11.1) |
| `gs://<project>-es-backup/userstate/` | hourly at :10 (assumed), `pg_dump -Fc --data-only` run by a host timer through the `db` container and uploaded by the host (O1), and by `es-deploy` before pending migrations: the dump to `hourly/`, the day's first one also to `daily/`, then the manifest to `manifests/` |

The backup bucket is in `us-central1`, Standard class, with uniform access, public-access prevention, soft delete 0,
versioning off and a lifecycle delete at 2 days for `userstate/hourly/` and at 13 days for the rest (a day of margin,
because lifecycle runs asynchronously). Grants are in §9.1.

- **The stack is stopped during a restore**, so no process reads the restored gate state before the gate closes it.
- **Cold path.** Part 03 §3.11.3's steps. The re-embedding is 371 M Voyage tokens, $7.41 (derived), and is a planned
  budget move (Part 10 §10.4).

| Path | RPO | RTO (estimates, unmeasured until the first drill) |
|---|---|---|
| Restore on the same VM | corpus ≤ 4 h and re-derivable; user state and the spend ledger ≤ 1 h (Q-81, Q-86); suppressions, AI-output purges, key revocations, account deletions, bans, outlet tightenings and restricting policy changes 0, except one committed with `--mirror-later`, or a suspension, until its record is uploaded (O2) | ≤ 1 h |
| Rebuild the VM from IaC and a snapshot | same | ≤ 3 h |
| Cold path | user state ≤ 1 h; safety records 0; corpus re-derived | search back ≤ 6 h; the window refills in about 2 days |

**Monthly drill** (RB-5), about $0.10 (derived). `ES_MODE=drill` makes the application refuse to build any vendor or
webhook client, refuse every Cloud Storage write (O1: the drill database would otherwise write production safety
records), and not start `worker`. `proxy` does not start, and neither do the dump, ops-check, snapshot-sweep and
reboot-window timers (Q-111: the drill VM runs as `es-vm@`, so a sweep there would delete production's `predeploy-*`
snapshots, a production write no drill makes).

The drill VM has no external address while it holds data. It is created with a temporary one for package installation,
which is removed before the data disk is attached (O1: the network has no NAT). It runs as `es-vm@`.

## 9.11 Logs, metrics, uptime, alerts

**Path.** Every container logs to Docker's `journald` driver. journald keeps at most 2 GB or 7 days. The Ops Agent
(`systemd_journald`, `parse_json`) ships to the `_Default` bucket, kept 30 days (Q-28). There is no sink to anywhere
else.

**Request log.** The app writes exactly one line per call:

| Field | Note |
|---|---|
| `request_id`, `account_id`, `key_id`, `endpoint_id`, `surface`, `api_version` | ids only |
| `status`, `latency_ms`, `units` | |
| `client_ip` | from the helper of §9.6 |
| `q` | query text, search and Ask only; with Part 02 §2.12's stores, the only place it is kept |

- After an account is deleted its lines stay until they age out (Part 08 §8.11).
- Never logged: body text, keys, tokens, prompt text, SQL parameters. The canary test (Part 11 §11.5) scans journald.
- Caddy logs no access lines (§9.5). Debug lines are dropped.
- While the GCP control file reads ≥ 1.0, 2xx request lines are sampled at 10% and carry `sample_rate`; 5xx responses
  and errors are always kept.
- Expected volume is 0.6 GiB a month (derived).

**Metrics.** Hypervisor metrics are free. The Ops Agent sends memory, disk usage and swap only; `exclude_metrics` drops
`processes/*`, `interface/*`, `network/*`, `cpu/*` and disk I/O. That is about 15 series and 5 MiB a month (derived).
Everything else a part calls a metric is a log line or a database check, never a billed custom series.

**Uptime check.** `GET https://search.episteme.live/healthz` every 60 s from 3 regions, expecting `"status":"ok"`,
with SSL validation. If validation cannot follow Let's Encrypt's chain (16_F1 F8, UNVERIFIED), validation is turned
off, and `cert-days-left` with probe check 2 carries it.

**The ops check** runs every 60 s in two halves (O1): the worker sees the database, and the host sees what a dead worker
cannot report. Each breached check writes one `ops.alert` line, at most once an hour per check (assumed).

| Check | Threshold | Half |
|---|---|---|
| Data disk; boot disk | ≥ 70%; ≥ 80% | host |
| Newest snapshot; newest user-state copy (`userstate-age`) | older than 6 h; 2 h | host |
| Any snapshot, or a detached former data disk (O2) | older than 13 days | host |
| `control/gcp-budget.json` (O2) | missing, older than 24 h (assumed), or its fetch failing for 1 h | host |
| `/v1` 5xx rate | > 2% over 10 min, sampled lines weighted by `sample_rate`, at least 20 requests (assumed) | host |
| Gate closed; worker heartbeat | > 5 min; > 3 min | host |
| `cert-days-left` | < 10 days, read from the certificate in the proxy's store (§9.3; O2) | host |
| `egress-half`; `egress-shut` | 30 GiB; 60 GiB (§9.7) | host |
| `edge-flood` | `d_syn + d_conn + d_total` > 10,000 in 5 min, or conntrack above 80% of its maximum | host |
| `edge-mode` | `shut` for more than 24 h; then daily | host |
| A block entry, host or GCP | older than 30 days | host |
| `client-ip-lost` | any (§9.6) | worker |
| Hot set | ticket 3.5 GB; alert 4.0 GB (Part 10 §10.2) | worker |
| `ccnews_stalled` | 6 h (Part 04 §4.3) | worker |
| Safety record not uploaded | any committed row without `mirrored_at` for 5 min, and any committed with `--mirror-later` at once, until it is uploaded (O2) | worker |
| `llm_month`, `voyage_month` | ≥ 80% and 100%; `llm_month` also 50% (Part 06 §6.13) | worker |
| `anthropic-key-refused` | the Anthropic key answered 401 or 403 to an hourly `count_tokens` call, which the vendor documents as free; one api process makes it (Q-120) | api |
| GCP budget ratio | ≥ 1.0 for the current month; also applies the cut (§9.2) | worker |
| DMCA designation; domain registration | < 60 days; < 14 days (Q-45), from dates in configuration that the operator updates at each renewal (O1). No DMCA date means that no designation is registered (Q-112): that row is quiet until a date is set | worker |
| Other parts' alerts | Parts 03 §3.6 and §3.11, 04, 05 §5.11.2, 06 §6.13, 07 §7.8, 08 §8.12 | worker |

| Policy | Condition | Charge (documented, 12_D1; from 2027-09-01) |
|---|---|---|
| A1 | uptime fails from at least 2 regions for 3 min | free |
| A2 | log match on `ops.alert` for any check not routed to A8 to A10; at most one notification per 5 min | $0.35 a month |
| A3 | CPU > 90% for 30 min | $0.35 |
| A4 | memory > 90% for 10 min | $0.35 |
| A5 | disk ≥ 85% (backstop if the ops check stalls) | $0.35 |
| A6 | `uptime_check/time_until_ssl_cert_expires` < 10 days | free |
| A7 | log match on `deploy.failed` or `capper.stopped` | $0.35 |
| A8 | log match on `ops.alert` for `ccnews_stalled` | $0.35 |
| A9 | log match on `ops.alert` for the data and backup checks: data and boot disk, hot set, snapshots, detached disks, `userstate-age`, safety records | $0.35 |
| A10 | log match on `ops.alert` for `cert-days-left`, the domain registration and the DMCA designation | $0.35 |

Cloud Monitoring allows each log-match policy 20 alerts and 20 notifications a day; the split keeps one check from
spending another group's allowance (Q-117). A7 to A10 are A2's kind: at most one notification per 5 min each.

Notifications go to an e-mail role address (Q-47; held in configuration outside the repository) and the Cloud Monitoring
mobile app.

## 9.12 Upgrades

| Layer | How | When | Downtime (assumed unless noted) |
|---|---|---|---|
| Debian security updates | `unattended-upgrades`; automatic reboot Sunday 09:00 UTC | daily; reboot if needed | 1–2 min |
| Docker, containerd | held packages; RB-10 | monthly | about 1 min |
| Debian major | a new boot disk from the new image, `es-data` and the address re-attached by IaC | when stable and supported by the Ops Agent | about 15 min |
| `app` | weekly Dependabot (base digest, Python pins); a normal deploy | weekly | about 10 s (§9.9) |
| `proxy` | Dependabot bumps the digest; minimum 2.11.9 | per release | ≤ 15 s |
| `db` | weekly rebuild from the pinned pgvector digest: `apt-mark hold postgresql-18 postgresql-18-pgvector`, then `apt-get upgrade` | weekly | 10–30 s; the proxy holds requests |
| Postgres minor | digest bump, normal deploy | within 14 days of release | same |
| pgvector | image bump, then `ALTER EXTENSION vector UPDATE` in a migration; HNSW rebuilt only if the notes say so | per release | — |
| Postgres major | RB-9, `pg_upgrade --link` | 19.2 ships and every extension supports 19 (06_C1 D2) | < 5 min expected |

**Postgres major, measured** (12_D1 F15; 18.7 to 19.0 with pgvector 0.8.7, 713 MB, arm64 laptop): `--check` 1.9 s,
`--link` 5.7 s, stop about 2 s, start about 5 s, `vacuumdb --analyze-in-stages --missing-stats-only` 1 s. HNSW indexes
survive. Two queries matched before and after: the md5 of the top-20 Hamming neighbor ids, and a full-text count. Both
clusters live in one volume, `/var/lib/postgresql/{18,19}/docker`. The 18 binaries (52 MB) and share directory (4 MB)
are mounted read-only in the 19 container.

## 9.13 Runbooks and launch checklist

Runbooks are `ops/runbook/RB-01.md` to `RB-13.md` and `RB-C6-1.md`, each with Trigger, Steps and Verify. The operator is
the only responder. "Maintenance" means `api` stopped, so the proxy gives its static 503. RB-12 carries the written
intake checklists of Part 02 §2.9 and its one reply template.

| Id and trigger | Steps | Verify |
|---|---|---|
| **RB-1 Deploy**: a merged change | start `deploy.yml` with the commit, at a quiet hour; wait for `deploy.applied`; on `deploy.failed` read the job's log, then start `rollback` (RB-2) or fix forward | `deploy.applied`; `/healthz` shows the digest; A1 stays quiet; the probe, when the release changes the Caddyfile or the proxy digest |
| **RB-2 Roll back**: a bad release | start `deploy.yml` with `rollback` and one of the last five applied commits. If a migration damaged data: maintenance, stop the stack, swap `es-data` for a disk from `predeploy-<sha>` (RB-4, with the previous release's images, so that `migrate --migrate-only` leaves the old schema and `es-restore` takes the copy made before the migration), then `rollback`. The gate refuses a record that the old schema cannot hold (Part 03 §3.11): then fix forward | `deploy.applied`; the gate's log |
| **RB-3 Incident**: A1–A10 or a report | acknowledge; `/healthz` by public name and on the VM over IAP SSH; errors of the last 30 min; classify: edge (DNS, certificate, host firewall, Caddy, flood), VM, database, vendor. Abuse: `es-edge status` (top sources by connections and bytes), `block`, `es-deny-incident`, ban the account; if distributed, `signup pause`, then `shut`; record bytes and cost; write an incident note (time, cause, fix, follow-up) | `/healthz` 200; counters back to normal |
| **RB-4 Restore on the same VM**: data disk lost or corrupt | stop `es-userstate-dump.timer` and the stack; make a disk from the newest good snapshot, never one older than 11 days (safety records are read for 12; older means the cold path); attach it as `es-data`; delete the old disk within 13 days; start `db`; `migrate --migrate-only`; `es-restore` (Part 03 §3.11.3); start the rest (the gate applies the safety records), and the timer last. If the gate stops on a bad object, delete that object with the operator's own credentials and start again. Repeat what the last hour lost and the operator knows of: lifts and other loosening (Q-90), policy values, legal requests | a known suppression gives 404; a revoked test key gives 401; the watermark has not dropped; the month's Claude and Voyage spend compared with the vendors' reports and `committed` raised to them (Part 06 §6.13) |
| **RB-5 Restore drill**: monthly | newest snapshot to `es-drill-data`; `es-drill` as §9.10, `ES_MODE=drill`; time the gate; delete VM and disk; record duration and result; delete intake mail past Part 02 §2.12's period. Quarterly also the cold path: newest `userstate/` loaded into an empty, migrated database and counted; no re-ingest, because drill mode starts no worker and calls no vendor (§9.10; Q-109). A real cold path first moves the budget (Part 10 §10.4) | RB-4's checks; the recorded times against §9.10; the monitor count and a non-default `window_days` after the cold path |
| **RB-6 Key leak**: a secret exposed | *Anthropic, Voyage:* revoke at the vendor first; new version; `systemctl reload es-secrets`; restart api and worker; disable the old version; read vendor usage. *GitHub:* regenerate, same path. *`es-app-keys`:* by member (§9.8); a session leak is `DELETE FROM console_sessions`. *`es-db`:* `ALTER ROLE … PASSWORD`, new version, restart. *TLS key:* stop `proxy`, remove the host's files under `/var/lib/es/caddy`, start (one issuance), revoke the old certificate. *User key:* console or `es-admin key revoke`; while the bucket is unreachable, `account suspend` at once (it commits without its upload), then `key revoke --mirror-later`. *GCP identity:* disable the account, read the audit logs, rotate what it could read | the old credential fails; the probe passes |
| **RB-7 Budget**: `llm_month` 100%, a vendor limit, `capper.stopped`, `egress-shut` | *LLM:* 503s are already served; find top accounts; tighten or ban; raising a cap is an operator ruling against K6. *GCP stop:* find the line in billing, remove the cause, start the VM. *Egress:* find the source, block it, `resume --ceiling`. Record each. Never automate a restart | `/healthz` 200; the cause is named in the note |
| **RB-8 Capacity**: disk ≥ 70%, hot set, CPU | *Disk:* `gcloud compute disks resize`, `resize2fs`. *Hot set:* the ladder of Part 10 §10.2 (confirm, levers, `window_days` in 5-day steps to at most 3.5 GB, ask below 30), irreversible after the next retention run. *CPU:* a move to t2d-standard-2 costs $12.76 more and needs an operator ruling first | the metric under its threshold; tabletop reading 4.1 GB |
| **RB-9 Postgres major**: §9.12's trigger | build the new `db` image; rehearse on a drill VM (the two queries, the search replay of Part 10 §10.14); maintenance; stop api and worker; `predeploy-pg<major>` snapshot (the sweep deletes it); stop `db` cleanly; `initdb` with the same locale and checksums, `pg_upgrade --check`, `--link`; start; analyze; deploy the new digest; reopen. Before reopening, roll back by the snapshot; after, fix forward; delete the old cluster at 7 days | the two queries match; replay ≥ 99% identical ids, nDCG@10 within 0.005 |
| **RB-10 OS, Docker, host files**: monthly, an advisory, or a mismatch in `deploy.applied` | unhold, upgrade, re-hold Docker; install host files from the applied release; reboot in the Sunday window, or now if critical | `/healthz`; the probe; `es-edge.service` active; table, sysctls and shaper loaded |
| **RB-11 DNS and edge**: renewal failing, zone change | check DNS, CAA, 443 from outside and Caddy's log; try the staging CA; never loop on production. Last resort: publish port 80 for HTTP-01, then reverse it. Zone change: re-add the three records | probe checks 1 to 5 |
| **RB-12 Takedown**: a notice by email (Part 02 §2.9) | the checklist of its kind, then `es-admin legal add`; the operator procedure and deadlines of Part 02 §2.8 and §2.9, with the admin command; if it fails on the upload, repeat it with `--mirror-later`. A DMCA notice in `needs_info` that carries elements (ii) to (iv) gets the fixed reply template of Part 02 §2.9, once, sent by hand from the intake mailbox; no other mail is sent, and nothing sends mail automatically (Q-92) | within 60 s: 404, absent from search and similar, summary gone |
| **RB-13 Attacking address** | confirm in `es-edge status` and the request log; `es-edge block`; `es-deny-incident` if it returns; remove at 30 days; unblock and note a false positive | `d_block` rises; `/healthz` stays up |
| **RB-C6-1 Sign-up wave** | `signup pause`; lower the global budget; `es-edge block` the source /24s; raise the age gate if it persists; terminate the farm accounts (Part 08 §8.12) | sign-up rate back under its alert |

**Launch checklist**, `ops/launch-checklist.md`; HUMAN rows are Part 11 §11.8.

| Item | What | Row | Blocks |
|---|---|---|---|
| HP-3 | find the zone's host; add §9.3's records; note them in Episteme's DNS plan | H15 | first proxy start (H18); launch |
| HP-4 | create the project, hold budget rights | H8 | M4c.1 |
| — | run `pulumi up`, install the host files, start the first deploy | H18 | M4c.10 |
| HP-7 | add the secret versions, the Voyage one a second API key of H3's project for production, apart from the evaluation key (Q-100: no second project; Q-102); the Anthropic workspace with §9.2's limit; the Voyage project's §9.2 limits checked | H11 | first deploy |
| HP-8 | Voyage payment method, and training opt-out dated in `voyage_training_opt_out_at`, in production too: the one project's switch-off (Q-100), so H19 writes H3's date | H3; H19 in production | first Voyage call; the backfill; launch |
| HP-9 | Episteme's legal entity and DMCA agent, with the alternate names; the date in configuration, the street address outside the repository | H13 | launch; waived by the operator until the entity exists (Q-112) |
| HP-10 | repository owner (Q-47); no Actions spending increase (Q-59) | H2 | first push |
| HP-11 | alert role address, Cloud Monitoring app | H12 | first deploy |
| HP-14 | publish `/legal` and the privacy policy (Part 02 §2.14, §9.14) | H14 | launch (GATE-G3) |
| HP-F1-1 | accept Let's Encrypt's subscriber agreement; Caddy agrees at first issuance | H15 | first proxy start |
| — | the outlet registry loaded in production, the committed versions in order (`es-admin registry load`, Part 02 §2.4; Q-110) | — | the backfill; launch |
| — | the nine probe checks (§9.9) passed on the staging CA and on the production CA; workspace and Voyage limits recorded | — | launch |
| — | one live capper test (O2): a synthetic budget message at ratio 1.2, with the function's target set to the drill VM, rewrites the control file, makes the cut (it lasts that month) and stops the drill VM | — | launch |
| — | after the backfill and M4c.7's evaluation runs, the Voyage limits lowered to §9.2's steady values (O2; Q-100) | — | launch |
| — | `probe_api_key` minted on the operator's account and stored; check 9 returns 200 under it (O2) | — | launch |

HP-1 is closed (Q-45). HP-2, HP-5, HP-6 and HP-13 are removed and HP-12 is void (Q-26, Q-54). HP-C6-1 to HP-C6-3 are
Part 08's (H11, H13, H17).

## 9.14 Edge privacy and the naming rule

- **Processors** that see traffic or content: Google Cloud, Anthropic, Voyage (MongoDB), GitHub (sign-in) and, for intake
  mail only, the mail provider (Part 02 §2.10). No network stands in front of the VM. Only `__Host-` cookies exist.
- **Let's Encrypt** receives the host name only; the certificate is public in certificate-transparency logs.
- **Addresses** are kept in the request log (30 days), in the proxy's error log (address and status, 30 days) and as
  block entries in `es-edge` and `es-deny-incident` (at most 30 days).
- **Naming rule.** No third-party edge network service is a component, and none is named in this part.

## 9.15 Requirements

| id | level | stage | requirement | acceptance | source |
|---|---|---|---|---|---|
| REQ-D1-01 | MUST | M4c | A Pulumi (Python) program in `ops/infra/` declares the GCP resources of §9.1 to §9.11, with the firewall of §9.4. Its state is in a project bucket. Code and state hold no secret value, and there is no third-party edge resource or token. CI only tests it. | Mock tests assert the resources, firewall sources, IAM bindings and budget thresholds; a grep finds no credential and no edge-vendor resource or token. | 12_D1 D1–D13; 16_F1 |
| REQ-D1-02 | MUST | M4c | A project budget at $64 (§9.2): thresholds 0.5, 0.8 and 1.0 actual plus 1.0 forecast, publishing to `es-budget-topic`. | IaC test. | 12_D1 D2 |
| REQ-D1-03 | MUST | M4c | `es-capper` acts on the current month only and rewrites `control/gcp-budget.json` on each of its notifications. From 1.0 the file makes the VM cut `variable_month` (REQ-F3-06, Q-66). At 1.2 it stops `es-vm`. It is idempotent, never touches billing and holds a least-privilege role. | Unit tests over sample messages: below, at and over each threshold; a stale month; a duplicate; every message of the current month rewrites the file. The role has no `billing.*` and no `instances.delete`. The live test of §9.13's checklist is recorded (M4c.10). | 12_D1 D2; 18_F3; Q-46, Q-66 |
| REQ-D1-04 | MUST | M3 | Anthropic's 400 "specified … usage limits" and 429 `enforced_spend_limit_reached` map to `llm-budget-exhausted`, with no retry. | Fake-client fixtures give a 503 after exactly one call. | 12_D1 D2 |
| REQ-D1-05 | MUST | M4c | The VM is §9.1's: e2-standard-2, Debian 13, Shielded VM, OS Login, project SSH keys blocked; 20 + 50 GB pd-balanced; the data disk at `/srv`. | IaC test, plus a post-provision check script. | 12_D1 D3 |
| REQ-D1-06 | MUST | M4c | Ingress in a custom VPC: tcp 443 and 80 from anywhere (nothing listens on 80), 22 from `35.235.240.0/20`, and a disabled incident deny rule. | REQ-F1-05's. | 12_D1 D5; 16_F1 D4 |
| REQ-D1-08 | MUST | M4c | Containers cannot reach the metadata server; the host can. | `curl 169.254.169.254` fails from a container and succeeds on the host; a container still resolves names. | 12_D1 D5 |
| REQ-D1-09 | MUST | M3 | Outbound clients are host-pinned (§9.7). Only the Anthropic and Voyage clients carry document or query text. Webhooks go only through Part 07 §7.6's guarded client. Caddy connects out only to the ACME CA. | A test lists the clients and their hosts; a canary body never reaches the webhook client. | 12_D1 D5; 16_F1 |
| REQ-D1-10 | MUST | M4c | `search.episteme.live` resolves to the static IPv4 only, with §9.3's CAA. | `dig`. | 16_F1 D2 |
| REQ-D1-13 | MUST | M3 | Ask (JSON, SSE and MCP) has a total deadline of at most 90 s, validated at startup. SSE sends headers and `turn` at once, keep-alives at most 15 s apart, and `no-store, no-transform`. | A configuration test rejects 91. An SSE test with a slow fake model sees the first event within 1 s and no gap over 15 s. | 12_D1 D8; 16_F1 D6 |
| REQ-D1-14 | MUST | M4c | Caddy follows §9.5's table, with `lb_try_duration 30s` and a health check of `api`. | Lint; REQ-F1-13's and REQ-F1-15's. | 12_D1 D8; 16_F1 D6; Q-81 |
| REQ-D1-15 | MUST | M4c | The five secrets of §9.8, in tmpfs, as Compose file secrets. None is in an environment variable, image, the repository, CI or a log, and each container holds only §9.8's files: `extract` none, the worker no Anthropic key. | `docker inspect` shows no secret in `Env` and each container's secret list equals §9.8's; the image scan and the canary-secret log test pass. | 12_D1 D9; 16_F1; 11_C6; S-87, S-88 |
| REQ-D1-16 | MUST | M4c | The probe is §9.9's nine checks, through the public name: `/healthz` reports the digest, and a token-guarded stream runs 100 s with no gap over 15 s. The operator runs it from the launch checklist. | Each check, seeded to fail, makes the script fail; the checklist records both CA runs. | 12_D1 D10; 16_F1 D10; Q-81 |
| REQ-D1-17 | MUST | M4c | CI reaches GCP only by Workload Identity Federation. Each account is bound to `repository_id`, `repository_owner_id`, `ref`, `event_name` and `workflow_ref`, and the deployer also to `actor_id`, as §9.9's table says; the deployer's token exists only in a deploy run the operator started on `main`. No service-account key exists. | An IaC test compares both conditions; an IAM test finds zero user-managed keys; a run of another workflow, another event, another branch or a fork, and a deploy run that another workflow started, get no token (M4c.10). | 12_D1 D10; Q-77 |
| REQ-D1-18 | MUST | M4c | The `app` and `db` images deploy by digest from the project's `es` repository, which keeps 10 and the images tagged `applied-*` for the last five applied releases; `proxy` is pinned by REQ-F1-02. | `es-deploy` refuses a tag or a foreign registry; IaC test of the cleanup policy (it deletes untagged images only); a workflow test of the tags. | 12_D1 D10; Q-81; O2 |
| REQ-D1-19 | MUST | M4c | Deploys and rollbacks follow §9.9: started by the operator; pull, migrate, restart `api` with a 10 s drain, wait for the new digest; on a failure stop and alert. A pre-deploy snapshot is taken when migrations are added. | A local Compose test of `es-deploy`: under load a good release ends with `deploy.applied`, requests are held or fail only during the restart; a request that needs 5 s and runs at the stop completes, one that needs 15 s is cut; a release that fails at each step stops there and logs `deploy.failed`; a rollback to the one before succeeds. | 12_D1 D10; Q-77, Q-81, Q-86 |
| REQ-D1-20 | MUST | M0 | Migrations expand, then contract: a destructive statement needs a `contract-after` header. | The CI lint fails an unannotated `DROP COLUMN`. | 12_D1 D10; 15_E1 D2 |
| REQ-D1-21 | MUST | M4c | Snapshots every 4 h, kept 11 days, regional, `apply-retention-policy`. The backup bucket has the lifecycles of §9.10 (13 days; 2 for hourly copies), soft delete 0 and public-access prevention; the VM's accounts may create and read there, never delete or overwrite. `predeploy-*` snapshots are deleted after 11 days by a daily sweep. | IaC test; a sweep test that runs without a release; a live check that the oldest snapshot is at most 14 days old, recycle bin included (M4c.10). | 12_D1 D11; S-201; Q-81 |
| REQ-D1-22 | MUST | M4c | An hourly `pg_dump -Fc` of Part 03 §3.11.3's user-state tables, with its manifest, goes to `userstate/`. `es-restore` loads it on the snapshot path and on the cold path, data-only into a migrated database, `embedding_spaces` first on the cold path and before any seeding; the gate then applies the safety records. | A local drill of both paths: copy, restore, gate; the user-state rows match, the monitors are counted, and a non-default `window_days` survives. With the newest copy made after a migration and the one before it made before, a restore under the old schema loads the older one, and the next start passes the gate; a manifest whose dump is gone or does not match is passed over. A copy older than 2 h alerts. | 12_D1 D11; 17_F2 X25; Q-81, Q-86 |
| REQ-D1-23 | MUST | M4c | A monthly drill (RB-5) runs with `ES_MODE=drill`, which disables every vendor and webhook call; `proxy` does not start. The drill records its result and duration. | A configuration test that drill mode refuses outbound calls (M4c.5); the first drill's record (M4c.10), then one a month by RB-5. | 12_D1 D11; 16_F1 |
| REQ-D1-24 | MUST | M4c | Logs go from journald through the Ops Agent to `_Default`, kept 30 days. No sinks; Caddy access logs off; proxy logs follow REQ-F1-14; one request log per call with §9.11's fields; query text only there. | IaC test; the canary scan over journald; one search writes exactly one request line. | 12_D1 D12; 16_F1 |
| REQ-D1-25 | MUST | M4c | Ops Agent metrics are limited to memory, disk usage and swap. | Agent configuration test. | 12_D1 D13 |
| REQ-D1-26 | MUST | M4c | An uptime check on `/healthz` by the public name, with SSL validation (60 s, 3 regions). `/healthz` returns 200 only with the gate open and Postgres reachable, and exposes no secret. | Unit tests for each health state; IaC test. | 12_D1 D13; 16_F1 D10 |
| REQ-D1-27 | MUST | M4c | The ops check implements §9.11's table, edge alerts included, and policies A1 to A10 exist. | A fixture test per check; IaC test of the policies. | 12_D1 D13; 16_F1 D10 |
| REQ-D1-28 | MUST | M4c | Unattended security upgrades run with the Sunday reboot window. Docker is held. The stack recovers unattended after a reboot, with the host firewall table, sysctls and shaper loaded at boot. | An apt configuration check; a drill reboot returns `/healthz` to 200 and they are loaded. | 12_D1 D14; 16_F1 |
| REQ-D1-29 | SHOULD | M4c | `app` and `db` are rebuilt weekly through Dependabot, with the PostgreSQL and pgvector packages held in `db`; Dependabot also bumps the `proxy` digest (minimum 2.11.9). | A test build shows `postgresql-18` unchanged and the OS packages upgraded. | 12_D1 D14; 16_F1 |
| REQ-D1-30 | MUST | M4c | Postgres majors follow RB-9: `pg_upgrade --link`, a rehearsal, a pre-upgrade snapshot and a query comparison. | RB-9 exists, with 12_D1 F15's record as its rehearsal until §9.12's trigger fires; from then a rehearsal record in which §9.12's two queries match. | 12_D1 D14; 15_E1 D2 |
| REQ-D1-31 | MUST | M4c | RB-1 to RB-13 are in the repository, each with trigger, steps and verification; RB-8 carries the window ladder. | A documentation test finds all 13 ids, each with a "Verify" step. | 12_D1; 15_E1 D2; 16_F1 D11; 18_F3 D2 |
| REQ-D1-32 | MUST | M4c | §9.13's checklist is the launch checklist. HP-3, HP-8 and HP-9 block launch (HP-9 waived by the operator until the entity exists, Q-112), and HP-14 does through GATE-G3; HP-8 also blocks the first Voyage call. | The checklist exists; the real Voyage client refuses to start without `voyage_training_opt_out_at` (REQ-B2-26). | 12_D1; 15_E1 D2; 16_F1 D12; 18_F3 |
| REQ-D1-33 | SHOULD | M4c | The Anthropic workspace limit is `llm_month` + 10% ($22); Voyage has project TPM and RPM limits, lowered after the backfill (§9.2). | The checklist records both, before and after the backfill; a configuration test checks `llm_month` ≤ the recorded limit. | 12_D1 D2 |
| REQ-D1-34 | MUST | spec | The worksheet carries §9.2's cost lines with their evidence classes, and the GCP budget amount equals its GCP line, rounded up. | `assumptions.csv` rows cite 12_D1. | 12_D1; 18_F3 |
| REQ-F1-01 | MUST | M4c | DNS is §9.3's: one A record to the static address, the two CAA records at `search`, no AAAA. | Probe check 1. | 16_F1 D2 |
| REQ-F1-02 | MUST | M4c | `proxy` is the official Caddy image by digest, at least 2.11.9, without plugins, configured by §9.5, on a bridge network. | CI runs `caddy validate` and a lint over `caddy adapt` output for every setting of §9.3, §9.5 and §9.6; a metadata request from the container fails (REQ-D1-08). | 16_F1 D3, D5, D6 |
| REQ-F1-03 | MUST | M4c | Certificates follow §9.3; their path is in no snapshot, bucket, image or secret. | A deploy, a reload and a reboot leave the serial unchanged; the snapshot source list excludes the path. | 16_F1 D3 |
| REQ-F1-04 | MUST | M4c | A new host starts on the staging CA and switches after the operator's probe passes; tests use `tls internal`. | The launch checklist records both probes; a socket guard fails a CI job that reaches a CA. | 16_F1 D3; Q-81 |
| REQ-F1-05 | MUST | M4c | The GCP firewall rules are §9.4's. | IaC test; an outside scan finds 443 open, 80 refused, 22 and udp 443 unanswered. | 16_F1 D4 |
| REQ-F1-06 | MUST | M4c | The host firewall, sysctls and boot order are §9.4's. | `nft -c -f` in CI. On the VM: the 65th parallel connection from one address is refused; `block` cuts an open stream; SSH over IAP works with every set full; a login that is not root cannot read the metadata server. | 16_F1 D4; O2 (no total rate of new connections; chain `out`) |
| REQ-F1-07 | MUST | M4c | `proxy` (fixed address) and `api` share a private network; `db` is not on it; `extract` is on none. | `docker compose config` test. | 16_F1 D5; Q-81; O2 |
| REQ-F1-08 | MUST | M1 | The client IP follows §9.6, with the non-global rule and its alert. | 16_F1 F5's cases as tests; a lint finds no other reader of forwarding headers. | 16_F1 D5 |
| REQ-F1-09 | MUST | M1 | `ip_rate` and `ip_inflight` follow §9.6, before any SQL, with `shared_egress_cidrs`. | A flood from one address gets 429 and `Retry-After` with zero SQL; a shared-egress address gets 4×. | 16_F1 D7 |
| REQ-F1-10 | SHOULD | M1 | §9.6's exemption from the failed-auth throttle. | After 31 bad keys, a known key gets 200, an unknown key 429, a revoked known key 401. | 16_F1 D7 |
| REQ-F1-11 | MUST | M4c | Port 80 is refused, not dropped (Q-68). | `curl http://search.episteme.live/` fails at connect within 2 s. | 16_F1 D8 |
| REQ-F1-12 | MUST | M1 | Plain HTTP reaching the app from a global address gets 403, and a live key in it is revoked (`leak_http`, Q-49), by §9.6. | Header, query and body cases; the key is dead on its next call; the audit row exists; health checks pass. | 16_F1 D8 |
| REQ-F1-13 | MUST | M3 | §9.5's deadline relation is checked at startup. | 90 passes; 91 fails; `write` 120 s fails. | 16_F1 D6; Q-81 |
| REQ-F1-14 | MUST | M4c | Proxy logs carry no URI, query or header. | The `QUERY` and `KEY` canaries are absent from journald after forced 502s. | 16_F1 D6 |
| REQ-F1-15 | MUST | M4c | A weekly Compose test with `tls internal` holds §9.5. | Header, body and idle limits; a 100 s SSE stream on HTTP/1.1 and HTTP/2; a disconnect cancels upstream; 413, 431; a slow reader is cut. | 16_F1 D6 |
| REQ-F1-16 | SHOULD | M4c | Compression follows §9.5. | Header tests per path; never SSE or cookie pages. | 16_F1 D6 |
| REQ-F1-17 | MUST | M4c | §9.7's shaper and ceiling, counting only replies on 443 and 80, with state that survives reboots (Q-67). | Unit tests with a fake counter (30, 60, roll-over, reset), the sources named at 30 included; on the VM, a bucket upload moves no counter and `shut` leaves a client unanswered. | 16_F1 D9 |
| REQ-F1-19 | MUST | M4c | `es-edge` (standard-library Python, systemd): `status`, `block`, `unblock`, `shut`, `resume`, each logged with a reason. | One test per command; `block` refuses garbage, private and IAP inputs. | 16_F1 D7; Q-81 |
| REQ-F1-22 | MUST | M4c | §9.11's edge alerts exist, and policy A6. | IaC test; a fixture per alert. | 16_F1 D10 |
| REQ-F1-23 | MUST | M4c | The runbooks are §9.13's, RB-13 included. | REQ-D1-31's documentation test finds RB-1 to RB-13. | 16_F1 D11 |
| REQ-F1-24 | MUST | M4c | The privacy text follows §9.14; block entries expire at 30 days. | Content checklist; a job alerts on older entries. | 16_F1 D12 |
| REQ-F1-25 | MUST | M4c | No request is challenged by user agent; MCP clients connect directly. | Probe check 9; REQ-C5-30's recorded run. | 16_F1 D7, D12 |
| REQ-F1-26 | MUST | spec | The spec names no third-party edge network service as a component, and every requirement of 16_F1's requirement map is applied. | A grep finds such a name only in the decision register and in Part 02's robots-signal terms. | 16_F1; Q-44, Q-61 |

**Withdrawn**

| id | level | disposition |
|---|---|---|
| REQ-D1-07 | SHOULD | void: there are no edge address ranges to track (16_F1) → none |
| REQ-D1-11 | MUST | void: there is no origin certificate and no origin pull (16_F1) → REQ-F1-02, REQ-F1-03 |
| REQ-D1-12 | MUST | void: there are no third-party edge settings (16_F1) → REQ-F1-06, REQ-F1-09, REQ-F1-11 |
| REQ-F1-18 | SHOULD | void: no automatic blocks (Q-81) → the operator's `block`, REQ-F1-19 |
| REQ-F1-20 | MUST | void: the probe gates no deploy and nothing rolls back by itself (Q-81) → REQ-D1-16, REQ-D1-19 |
| REQ-F1-21 | SHOULD | void: no outside and no daily probe (Q-81) → REQ-D1-16, REQ-D1-26 |

**Open items**

| Item | Resolved at |
|---|---|
| First run on the VM of the Caddyfile's ACME path, the nftables table, the shaper (with `fq_codel`) and the sysctls; the interface name `ens4` | M4c.10 |
| Whether Docker's DNAT keeps the source address inside the container (16_F1 F9), and whether the VM can call its own public address; the probe shows both | M4c.10 |
| Whether uptime SSL validation and the A6 metric follow Let's Encrypt's chain (16_F1 F8, UNVERIFIED) | M4c.10 |
| `es-gcp-token` impersonation, the metadata rules (port-53 exception, root only on the host), the name condition on `predeploy-*` deletion, the deployer's IAP and OS Login path with its one sudo rule, and how long a deploy holds requests | M4c.10 |
| Which host serves the zone (HP-3) | before H18 |
| L1 numbers (assumed); read from the drop counters | 30 days after opening |
| RTO figures; they are estimates until the first drill | M4c.10 |
| Snapshot churn and the capper's cost (assumed); 12_D1's cost lines | first monthly cost review (Part 10 §10.5) |
| `pg_upgrade` time on the VM class; measured on an arm64 laptop | RB-9's first rehearsal, at §9.12's trigger |
