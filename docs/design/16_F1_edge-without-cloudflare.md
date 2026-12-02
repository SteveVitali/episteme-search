# 16_F1 — The public edge without Cloudflare

**Stream:** F
**Ledger rows covered:** F1 (Q-44, Q-61; also Q-45, Q-46, Q-49)
**Researched:** 2026-12-02
**Author:** row worker (F1)
**Depends on notes:** 12_D1, 11_C6, 06_C1 (amended here); 04_B1, 05_B2, 09_C4, 10_C5, 13_D2, 15_E1
**Confidence overall:** medium — limits, prices, client-IP and timeout behaviour are read or measured, but the Caddyfile
and nftables file were **not executed** (no Caddy or nft binary; no image pulled). REQ-F1-02, -06, -15 validate them.

Supersedes the earlier notes wherever they rely on Cloudflare.

## Summary

| Topic | Decision |
|---|---|
| Cost — D1 | $0 added; a large flood takes the service down (accepted, Q-61) |
| DNS and TLS — D2, D3 | One A record and CAA at `search`; Caddy ≥ 2.11.9, Let's Encrypt only, TLS-ALPN-01 on 443, state on the boot disk |
| Firewalls — D4 | GCP: 443 and 80 (80 only to refuse it) from anywhere, 22 from IAP. Host: per-IP and total connection caps |
| Client IP, timeouts — D5, D6 | The TCP peer Caddy sees; Caddy `write` 130 s; Ask stays at 90 s and startup refuses 91 |
| L1 and WAF — D7 | Host firewall, per-IP app bucket, 10-minute automatic blocks, `es-edge`, a GCP deny rule |
| Port 80 — D8 | Refused; a key that arrives in clear anyway is revoked (Q-49). Operator question 1 |
| Egress — D9 | Shaped to 20 Mbit/s; 60 GiB monthly ceiling, at most **$5.10**. Operator question 2 |

## Inputs and method

- **Notes** above, the Q register, and Episteme-r2 at `47bf62fe` (`docs/design/R2-C4_cutover-ops-v2.md` F7).
- **Measurement:** Go 1.27.4 `net/http` (the library Caddy embeds) and uvicorn 0.55.0 on Python 3.14.10, on a loaded
  laptop. CPU times carry over; throughput does not.

## Findings

### F1 — No CAA and no `search` record exist, and Episteme plans a CAA that would stop Let's Encrypt

**Claim:** `search.episteme.live` is NXDOMAIN; the zone (`ns-cloud-d{1..4}.googledomains.com`) is unsigned and has no CAA.
RDAP shows expiry 2027-01-07; auto-renew is confirmed (Q-45). Episteme's plan ends with "CAA → Google's CA only" at the
apex. A CA obeys "the CAA record closest to the domain name", so a record at `search` overrides the apex.
**Status:** VERIFIED. **Retrieved:** 2026-12-02T17:48:43Z–17:58Z
**Evidence:** `dig`, rdap.org; Episteme-r2 note above, F7 (P4, P10);
https://letsencrypt.org/docs/caa/. Both candidate zone hosts (12_D1 F1) support CAA:
https://docs.cloud.google.com/dns/docs/records-overview, https://support.squarespace.com/hc/en-us/articles/360002101888
**Implication for the spec:** CAA goes in with the A record (D2), or renewal fails when Episteme reaches P10.

### F2 — Let's Encrypt needs only 443, publishes no validator addresses, and is shortening lifetimes

**Claim:** HTTP-01 "can only be done on port 80"; TLS-ALPN-01 "works if port 80 is unavailable to you". Validators come
from several unpublished addresses, so 443 must be open to the world. Lifetimes are 90 days now, 64 from 2027-02-10, 45
from 2028-02-16. Expiry e-mails ended 2025-06-04. Staging is not meant for CI.

| Limit | Production | Staging |
|---|---|---|
| Certificates per exact identifier set | 5 per 7 days | 30,000 per week |
| Certificates per registered domain (shared with Episteme) | 50 per 7 days | 30,000 per second |
| New accounts per IP | 10 per 3 h | 50 per 3 h |
| Failed authorizations per identifier per account | 5 per hour | 200 per hour |
| ARI-coordinated renewals | exempt | — |

**Status:** VERIFIED. **Retrieved:** 2026-12-02T17:48:41Z–17:49:52Z
**Evidence:** https://letsencrypt.org/docs/ `challenge-types/`, `faq/`, `rate-limits/`, `staging-environment/`;
https://letsencrypt.org/ `2025/12/02/from-90-to-45`, `2025/06/26/expiration-notification-service-has-ended`
**Implication for the spec:** Our monitoring owns expiry, with thresholds that suit 45-day certificates (D10).

### F3 — Caddy: 2.11.9 or later, and the defaults to change

**Claim:** 2.11.6 (2026-10-01) added idle timeouts that reset quiet HTTP/2 SSE streams; 2.11.7 and 2.11.8 fixed that;
2.11.9 (2026-11-05) is the latest. By default Caddy falls back to ZeroSSL (our CAA would refuse it). Account, keys and
certificates live in `/data`, "must not be treated as a cache". `X-Forwarded-For`, `-Proto` and `-Host` from clients are
ignored and rewritten; other forwarding headers pass through. Upstream keep-alive longer than uvicorn's (5 s) gives 502s.
**Responses of 500 and above are logged with the request URI even with access logs off**, and search URLs carry `q`.
**Status:** VERIFIED (read). **Retrieved:** 2026-12-02T17:48:41Z–17:49:53Z
**Evidence:** https://caddyserver.com/docs/ `automatic-https`, `conventions`, `caddyfile/options`, and the
`reverse_proxy`, `tls`, `encode`, `log` directives; GitHub releases; `modules/caddyhttp/server.go`, `app.go` at v2.11.9.
**Implication for the spec:** D3, D5, D6. The log filter closes a leak against 12_D1 D12.

### F4 — Measured: `write` cuts a live stream, `read_body` does not, `read_header` stops slowloris

**Claim:** A 6 s SSE response over TLS, each limit set to 2 s:

| Limit (Go field behind the Caddy option) | HTTP/1.1 | HTTP/2 |
|---|---|---|
| `read_body` (`ReadTimeout`) | 12 of 12 events | 12 of 12 |
| `write` (`WriteTimeout`) | **cut at 2.0 s** | **cut at 2.0 s** |
| `read_header`: half-sent header, or silent connection | closed at 2.0 s | — |
| plain HTTP with a key on the TLS port | 400 from the TLS layer; handler never ran | — |

Go's HTTP/2 server allows 250 streams a connection, so a connection cap alone does not bound requests.
**Status:** VERIFIED for `net/http`; PARTIALLY VERIFIED for Caddy. **Retrieved:** 2026-12-02T17:51:14Z–17:51:53Z
**Evidence:** scratch Go program; Go 1.27.4 `internal/http2/server.go`.
**Implication for the spec:** `write` must exceed the Ask deadline plus the deploy hold (D6).

### F5 — Measured: uvicorn takes the client IP only from a trusted peer, else it silently reports the proxy

**Claim:** Trusted peer: the rightmost untrusted `X-Forwarded-For` value is the client, and the scheme follows
`X-Forwarded-Proto`. Untrusted peer: the client is the peer, scheme `http`. `CF-Connecting-IP`, `X-Real-IP`, `Forwarded`
and `True-Client-IP` change nothing.
**Status:** VERIFIED (measured). **Retrieved:** 2026-12-02T17:52:44Z
**Evidence:** scratch server; https://uvicorn.dev/settings/
**Implication for the spec:** A wrong trust setting makes every caller one address; D5 detects it.

### F6 — Measured: cost of a connection, a handshake and a refusal

| Item | Measured (laptop; Go `net/http`, so Caddy's overhead is extra) | Use |
|---|---|---|
| Idle TLS connection | 29 KB (HTTP/1.1), 35 KB (HTTP/2) at 2,000; 45–53 KB at 500 | cap 2,000 ≈ 70–100 MB |
| Full TLS handshake, both ends | 0.96 ms CPU | 200/s ≤ about 0.2 core |
| Request refused in process (uvicorn) | 94–100 µs CPU | one core refuses at most about 10,000/s, so floods go to the kernel |

**Status:** VERIFIED (measured). **Retrieved:** 2026-12-02T17:52:08Z–17:56:27Z

### F7 — GCP: prices, firewall semantics, and how fast unbounded egress costs money

**Claim:** Standard-tier egress from Iowa: first 200 GiB a month free per account, then **$0.085/GiB** to 10 TiB; ingress
free. e2-standard-2 sends up to 4 Gbit/s: 1,676 GiB or **$142 an hour** (derived). Budget notifications lag "several
hours". VPC rules are free, take 5,000 source ranges each, and a new deny rule applies only to new connections. Standard
network DDoS protection is always on and free but "does not look for attack signatures". Geography and threat-list
matching is a paid tier.
**Status:** VERIFIED. **Retrieved:** 2026-12-02T17:48:41Z–17:58:28Z
**Evidence:** https://cloud.google.com/vpc/network-pricing ; https://cloud.google.com/firewall/pricing ;
https://docs.cloud.google.com/ `compute/docs/general-purpose-machines`,
`billing/docs/how-to/budgets-programmatic-notifications`, `firewall/docs/firewalls`, `firewall/docs/quotas`,
`armor/docs/advanced-network-ddos`
**Implication for the spec:** The VM bounds egress (D9); incident blocks start on the host (D7).

### F8 — Uptime checks can watch the certificate, with one caveat

**Claim:** An alert on `monitoring.googleapis.com/uptime_check/time_until_ssl_cert_expires` is free. The page lists
certificates "with AIA extensions" as unsupported under validation; the effect on a Let's Encrypt chain is UNVERIFIED.
**Status:** PARTIALLY VERIFIED. **Retrieved:** 2026-12-02T17:48:42Z–17:49:52Z
**Evidence:** https://docs.cloud.google.com/monitoring/uptime-checks ; https://cloud.google.com/products/observability/pricing
**Implication for the spec:** Two independent expiry checks (D10).

### F9 — Host firewall and Docker

**Claim:** nftables has per-source rate limits and connection counts in dynamic sets. Docker publishes ports by DNAT, and
only outgoing container traffic is masqueraded, so the container should see the original source.
**Status:** VERIFIED (read); source preservation PARTIALLY VERIFIED. **Retrieved:** 2026-12-02T17:48:42Z–17:49:52Z
**Evidence:** https://wiki.nftables.org/wiki-nftables/index.php/Meters, `Connlimits`;
https://docs.docker.com/engine/network/firewall-iptables/
**Implication for the spec:** A separate nftables table (D4); the probe proves the source address (D10).

### F10 — Hosted MCP clients share egress addresses; browsers default to HTTPS

**Claim:** Anthropic's outbound ranges (`160.79.104.0/21`, `153.61.208.0/20`) carry MCP tool calls. Chrome announced HTTPS
by default from version 154 (October 2026). Let's Encrypt recommends port 80 stay open for general web use.
**Status:** VERIFIED (read; the Chrome change as announced). **Retrieved:** 2026-12-02T17:49:52Z–17:58Z
**Evidence:** https://platform.claude.com/docs/en/api/ip-addresses ;
https://security.googleblog.com/2025/10/https-by-default.html ; https://letsencrypt.org/docs/allow-port-80/
**Implication for the spec:** D7 makes room for shared egress; D8 weighs port 80.

## Decisions

### D1 — What Cloudflare was doing, and who does it now

**Decision:**

| Job (12_D1 D5–D8, 11_C6 D6) | Now |
|---|---|
| Edge TLS, Origin CA, origin pulls | Caddy + Let's Encrypt (D3) |
| Per-IP rate rule; WAF and incident rules | host firewall + app bucket (D4, D7); D8 for plain HTTP |
| Client-IP header; buffering and the 125 s limit; compression | D5; D6 (no edge limit); Caddy `encode` (D6) |
| Page redirects from HTTP | dropped (D8) |
| **Accepted as lost (Q-61):** volumetric absorption · hidden origin IP · IPv6 · HTTP/3 · bot challenges · ASN or country matching | none, at $0 |

**Why:** Q-44, Q-61, K6. **Revisit when:** two floods in 30 days, or over 4 hours a month lost; a network in front is then
an operator ruling.

### D2 — DNS

**Decision:** The operator adds three records to the zone that serves `episteme.live` today, and nothing else changes:

| Name | Type | TTL | Value |
|---|---|---|---|
| `search` | A | 300 | `<es-ip>`, the static address (survives stop, start and rebuild) |
| `search` | CAA | 300 | `0 issue "letsencrypt.org"` |
| `search` | CAA | 300 | `0 issuewild ";"` |

- **No AAAA** (Q-61). IPv6-only clients without NAT64 cannot connect.
- **Order.** The records come **before** the first proxy start (reverses 12_D1 HP-3); issuance needs them.
- **No `accounturi` or `validationmethods`:** a rebuilt VM makes a new ACME account, and RB-11's HTTP-01 fallback must work.

**Alternative rejected:** *DNS-01* (a credential for a shared zone on the VM). **Why:** F1, F2, Q-61.
**Revisit when:** Episteme moves its zone (copy the three records).

### D3 — Certificates

**Decision:**

| Item | Choice |
|---|---|
| Issuer | Let's Encrypt only (no ZeroSSL fallback, matching the CAA), `classic` profile, P-256, no account e-mail |
| Challenge | TLS-ALPN-01 only; needs 443 open to the world (F2) |
| Storage | `/var/lib/es/caddy` on the **boot disk**, at `/data`, mode 0700. Not on `es-data`, so no private key enters a snapshot or a restore. |
| Staging | `ES_ACME_DIR` selects the CA. A new host passes the probe on Let's Encrypt staging, then switches to production and passes again. |
| Tests | `tls internal` in CI and local Compose; no test reaches a CA. The drill VM (RB-5) does not start `proxy`. |
| Secret | `es-origin-tls` is gone: **five** remain (12_D1 D9) |

| Event | Effect on the certificate | Issuance used |
|---|---|---|
| App deploy or rollback, Caddyfile reload, `proxy` bump (≤ 15 s down), RB-4 | none; same storage | 0 |
| Reboot; capper stop and start | none, unless expired meanwhile: renewed at start | 0–1 |
| VM rebuild or new boot disk | new account and certificate | 1 of 5 a week |
| Renewal; key compromise | ARI or one third of life left; RB-6 | exempt under ARI; 1 |

**Alternatives rejected:** *storage on `es-data`* (the key would sit in snapshots, against 12_D1 D9); *Secret Manager copy*
(a write role, to save one issuance per rebuild); *HTTP-01* (a listener on 80). **Why:** F2, F3.
**Revisit when:** a rebuild coincides with a Let's Encrypt outage.

### D4 — Firewalls

**Decision:** GCP (VPC rules, free):

| Rule | Priority | Source | Ports | Note |
|---|---|---|---|---|
| `es-allow-web` | 1000 | 0.0.0.0/0 | tcp 443, 80 | **80 has no listener**: the kernel answers with a reset (D8) |
| `es-allow-iap-22` | 1000 | 35.235.240.0/20 | tcp 22 | unchanged |
| `es-deny-incident` | 500 | up to 5,000 CIDRs; disabled while empty | tcp 443, 80 | D7; reviewed at 30 days |

`udp:443` stays closed (no HTTP/3). Rule logging stays off. Everything else is the implied deny.

**Host (`/etc/nftables.d/es-edge.nft`; separate from Docker's rules and from 12_D1 D5's metadata drop, which stays):**

```nft
define wan = "ens4"
table inet es_edge {
  set block4  { type ipv4_addr; flags interval, timeout; }
  set shared4 { type ipv4_addr; flags interval; }   # shared_egress_cidrs (D7)
  set syn4    { type ipv4_addr; size 65535; flags dynamic, timeout; timeout 1m; }
  set conn4   { type ipv4_addr; size 65535; flags dynamic; }
  counter web_tx {}
  counter d_block {}
  counter d_syn {}
  counter d_conn {}
  counter d_total {}
  chain pre {  # before Docker's DNAT: the original port is visible
    type filter hook prerouting priority mangle; policy accept;
    iifname != $wan accept
    tcp dport != { 80, 443 } accept                # SSH over IAP is never limited
    ip saddr @block4 counter name d_block drop     # cuts open connections too
    ip saddr != @shared4 tcp flags & (syn|ack) == syn update @syn4 { ip saddr limit rate over 20/second burst 100 packets } counter name d_syn drop
    ip saddr != @shared4 tcp dport 443 ct state new add @conn4 { ip saddr ct count over 64 } counter name d_conn drop
    tcp dport 443 ct state new limit rate over 200/second burst 400 packets counter name d_total drop
    tcp dport 443 ct state new ct count over 2000 counter name d_total drop
  }
  chain post {  # replies on 443 and 80 only; backups and vendor calls are not metered
    type filter hook postrouting priority mangle; policy accept;
    oifname $wan ct direction reply ct original proto-dst { 80, 443 } meta mark set 1 counter name web_tx
  }
}
```

- **Sysctls:** `net.ipv4.tcp_syncookies=1`, `net.netfilter.nf_conntrack_max=131072`,
  `nf_conntrack_tcp_timeout_established=7440`, `net.core.somaxconn=4096`.
- **Boot order:** `es-edge.service` loads the table, the shaper (D9) and any shut flag before `es-stack.service`.
- **Numbers** are assumed (F6) and tuned from the drop counters. **`proxy` stays on a Compose bridge:** host networking
  would bypass the metadata drop (REQ-D1-08).

**Alternatives rejected:** *GCP load balancer with Cloud Armor* (not $0); *`DOCKER-USER` connlimit* (after DNAT); *a Caddy
rate-limit plugin* (a custom build). **Why:** Q-61, F4, F6, F7, F9. **Revisit when:** `d_total` drops outside an incident.

### D5 — Client IP

**Decision:**
1. `trusted_proxies` is **unset** in Caddy, so it discards every incoming `X-Forwarded-*` and writes the TCP peer (F3).
   It also deletes `Forwarded`, `X-Real-IP`, `True-Client-IP`, `X-Client-IP` and `CF-*`.
2. `proxy` has a fixed address on a small Compose network shared only with the two API colours. uvicorn runs with
   `--proxy-headers --forwarded-allow-ips <that address>` (F5). `db` is not on that network.
3. One helper, `client_ip(request)`, returns `request.client.host`. A lint forbids reading any forwarding header elsewhere.
4. **Failure mode.** In production a non-global address is not a client: per-IP throttles skip it, per-account limits
   still apply, and `client-ip-lost` fires unless the request is a health check or the deploy smoke test.
5. IPv6 by /64 and the HMAC form (11_C6 D6) stay in code; production sees IPv4 only.

**Why:** F3, F5; ADR-0561's rule (11_C6 F8). **Revisit when:** anything is placed in front of Caddy.

### D6 — Caddy limits, timeouts, streaming

**Decision:**

| Limit | Value | Reason or relation |
|---|---|---|
| `read_header` | 10 s | slowloris, silent TCP (F4) |
| `read_body` / `read_body_idle` | 15 s / 5 s | slow POST; does not cut a response (F4) |
| `request_body max_size`, `request_buffers` | 64 KiB | above the app's 16 KiB, so the app still answers 413; slow bodies never hold a uvicorn slot |
| `max_header_size` | 16 KiB | 431; above B1's 4 KiB URL plus headers |
| `write` / `write_idle` | **130 s** / 20 s | slow readers; `write` ≥ `ask_deadline_s` + 30 s deploy hold + 10 s |
| `idle` | 60 s | connection hoarding; the 905 s edge pool is gone |
| Upstream keep-alive; per colour | 30 s; 100 connections | uvicorn `--timeout-keep-alive 75` (F3); HTTP/2's 250 streams (F4) |
| Container | 192 MiB, `GOMEMLIMIT=160MiB`, read-only, `cap_drop ALL` + `NET_BIND_SERVICE` | F6; replaces 06_C1's 50 MiB |

- **Deadlines.** Ask (REST and MCP) stays at **90 s**. Startup refuses `ask_deadline_s` unless it is ≤ the drain grace − 5 s
  (95 − 5) and ≤ `write` − 40 s, so the bound is 90 s. 12_D1's 100 s could be cut by its own 95 s drain.
- **SSE** is unchanged: first event at once, keep-alives ≤ 15 s apart, `no-store, no-transform`, `flush_interval` unset.
- **Proxy-made responses.** Caddy's 400, 405, 413 (> 64 KiB), 421 and 431 carry no problem body; 502–504 become a static
  `service-unavailable` problem with `Retry-After: 30`.

```caddyfile
# ops/Caddyfile — not executed in this row (REQ-F1-02)
{
	persist_config off
	auto_https disable_redirects
	grace_period 100s
	log {
		output stderr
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
	@public not path /account* /auth* /keys*
	encode @public zstd gzip {
		match {
			header Content-Type application/json*
			header Content-Type application/problem+json*
			header Content-Type text/html*
			header Content-Type text/css*
		}
	}
	reverse_proxy api_blue:8000 api_green:8000 {
		lb_policy first
		lb_try_duration 30s
		fail_duration 10s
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

- **Compression** excludes SSE (by type) and the cookie pages (BREACH). Unknown SNI gets no certificate; a Host that differs
  gets 421.

**Why:** F3, F4, F6, 12_D1 D8 and D10, 04_B1 D6. **Revisit when:** C4's Ask p99 passes 80 s.

### D7 — The L1 rate rule and the incident controls

**Decision:**

| Layer (replaces 11_C6 D6's L1 rows) | Where | Limit (assumed, in configuration) |
|---|---|---|
| **L1a** connections | nftables (D4) | per IP 64 open, 20 new/s; total 2,000 and 200/s |
| **L1b** requests per IP | app, before any database work; new | `ip_rate` 100 per 10 s per process, then 429 `rate-limited`; `ip_inflight` 32 per process |
| **L1c** flood escalation | app → host | > 600 refusals from one IP in 60 s: the app drops a file in tmpfs; `es-edge` (every 15 s) validates it and blocks for 10 minutes |
| L2, L3 | unchanged (11_C6 D6) | — |

- **Shared egress.** `shared_egress_cidrs` (seeded with Anthropic's ranges, F10) skip the per-IP part of L1a (totals still
  hold), get 4× L1b, and are never auto-blocked.
- **Failed-auth throttle.** A key that authenticated from that IP in the last 10 minutes skips it, so one bad client behind
  a shared address cannot lock out the rest. The database lookup still runs, so revocation stays immediate.
- **Never blocked:** private, loopback and IAP ranges, or any port but 443 and 80.

| WAF control gone | Replacement | Speed |
|---|---|---|
| Block IPs (rules 3–5) | `es-edge block <cidr> --for 24h --reason …` over IAP SSH; longer: `es-deny-incident` (before the VM) | immediate, cuts open connections; GCP rule: new ones only (F7) |
| Block an ASN or country | expand to prefixes by hand, then as above | manual |
| Managed Challenge on sign-up | `es-admin signup pause`, lower the sign-up budgets, raise the age gate | immediate |
| "I'm Under Attack" | `es-edge allow-only <cidr…>` (renewal stops meanwhile; alerts daily) | immediate |
| Shut the edge | `es-edge shut` / `resume`: drops 80 and 443 unanswered | immediate |
| Method allow-list | Caddy `@method` (D6) | — |

**Why:** Q-61, F4, F6, F7, F10. **Revisit when:** auto-blocks exceed 10 a day, or a real user is caught by one.

### D8 — Port 80 and keys in clear

**Decision:** Nothing listens on port 80. GCP admits it so the kernel **resets** the connection at once: a client given
`http://` by mistake fails at connect and never sends its key. On 443, plain HTTP is answered 400 unread (F4).

**If plain HTTP ever reaches the app** (a later listener or a proxy mistake), it answers 403 to any request from a global
client address whose scheme is not `https`. Health checks and the smoke test come from private addresses. A live key in
its header, query or body is **revoked at once** (Q-49), reason `leak_http`, with `leak_url`'s banner and audit.

| Option | Passive listener sees the key | User effect |
|---|---|---|
| **Refuse (chosen)** | never | `http://` links fail; browsers try HTTPS first (F10) |
| Redirect pages, 403 and revoke on `/v1` (B1 §4.1) | once, before the 403 | pages redirect; a mistake costs the key |

An active attacker can answer port 80 whatever we do. 04_B1 §4.1's page redirect is withdrawn (**operator question 1**).
**Why:** Q-49, F4, F10. **Revisit when:** the operator prefers page redirects.

### D9 — Egress cost under abuse

**Decision:**

| Layer | Mechanism | Bounds |
|---|---|---|
| 1–2 · quotas; connection limits | 11_C6, B1; D4, D7 | about 40 MB a day per account at full read quota (13_D2) |
| 3 · **shaper** | `tc` class of 20 Mbit/s on the WAN interface for marked traffic (D4: replies on 443 and 80) | ≤ 8.4 GiB or $0.71 an hour |
| 4 · **ceiling** | `es-edge` reads `web_tx` every 15 s, keeping state in `/var/lib/es/edge`: alert at 30 GiB; at **60 GiB** `shut` and alert | ≤ 60.1 GiB a month: **$5.10** if Episteme has used the whole free tier, $0 otherwise |
| 5 · capper (Q-46) | stops the VM at 120% of the GCP budget, hours late | backstop: $13.30 over the line, about 156 GiB |

- **Without layers 3 and 4:** $142 an hour at line rate (F7), noticed hours later. With layer 3 alone: $503 a month.
- **Fit.** Expected egress is 7.9 GiB a month; phase-A headroom is $5.23 (13_D2), about 62 GiB past the free tier. The
  ceiling closes the flood path to the capper's stop case; F3 re-checks it. At 10× traffic the operator raises it.
- **At full attack rate** the ceiling comes after 7.2 h (alert at 3.6 h); then only `es-edge resume --ceiling <GiB>` or the
  month's end reopens.
- 20 Mbit/s is about 775× the design's monthly mean (derived). Uploads and vendor calls fall outside; the capper covers them.

**Alternative rejected:** *capper only* (hours late; K6 is a hard cap). **Operator question 2.**
**Why:** K6, Q-46, Q-61, F7. **Revisit when:** real egress passes 20 GiB a month.

### D10 — Probe, monitoring and alerts

**Decision:** the post-deploy probe (converge agent, public name; a failure rolls back):

| # | Check | Pass |
|---|---|---|
| 1 | DNS | A = the static IP only; no AAAA; CAA as D2 |
| 2 | TLS | Let's Encrypt chain, SAN exactly the host, ≥ 10 days left, TLS ≥ 1.2, HSTS present |
| 3 | Port 80 | connection refused, zero bytes sent |
| 4 | Wrong SNI; wrong Host | handshake failure; 421 |
| 5 | `/healthz` | new digest, gate open |
| 6 | Ops-token SSE stream, 100 s | no gap over 15 s, not cut |
| 7 | Spoofed forwarding headers (D5) | echoed client IP is global and not the spoofed value |
| 8 | Header of 17 KiB; body of 17 KiB | 431; the app's 413 problem |
| 9 | MCP `tools/list` with an agent User-Agent, and with none | 200 |

The deploy workflow repeats 1–5 and 7 from its GitHub runner, outside GCP (alert only); 1–5 also run daily on the VM. The
uptime check (12_D1 D13) uses the public name with SSL validation; if F8's caveat bites, validation goes off and check 2
carries it.

| Alert | Condition | Route |
|---|---|---|
| A6 (new policy) | `time_until_ssl_cert_expires` < 10 days | uptime metric, free (F8) |
| `cert-days-left` | daily probe < 10 days | `ops.alert` (and all below) |
| `egress-half`, `egress-shut` | 30 GiB, 60 GiB | |
| `edge-flood` | `d_syn + d_conn + d_total` > 10,000 in 5 min, or conntrack > 80% | |
| `edge-autoblock`; `client-ip-lost` | > 10 a day; D5 | |
| `edge-mode` | `allow-only` or `shut` for > 24 h | daily |
| Domain registration | < 14 days (was 60; Q-45) | |

Ten days is below the renewal point of 45-day certificates (15 left), so it means failing renewals.

### D11 — Runbook changes

**Decision:**

| RB | Change |
|---|---|
| RB-3 Incident | Classify "edge" as DNS, certificate, host firewall, Caddy or flood. Abuse: `es-edge status` (top sources); `block`; `es-deny-incident`; ban the account; if distributed, `signup pause`, then `allow-only` or `shut`. Record bytes and cost. |
| RB-6 Key leak | Origin key → **TLS key**: stop `proxy`, remove the host's files under `/var/lib/es/caddy`, start (one issuance), revoke the old certificate, probe. |
| RB-7 Budget | Add the egress ceiling: find the source, block, `resume --ceiling`, record it. |
| RB-9, RB-10 | Maintenance answers are Caddy's static 503. After a reboot, verify `es-edge.service`. |
| RB-11 DNS and edge | **Replaced.** Renewal failing: check DNS, CAA and 443 from outside; read Caddy's log; try staging; never loop on production (F2). Last resort: publish port 80 for HTTP-01, reverse afterwards. Zone change by Episteme: re-add the three records and probe. |
| **RB-13 Attacking IP** (new) | Confirm from the request log; `es-edge block`; `es-deny-incident` if it returns; remove at 30 days; unblock and note a false positive. Verify: `d_block` rises, `/healthz` stays up. |
| RB-C6-1 Sign-up wave | Step 2 becomes: `signup pause`, lower the global budget, `es-edge block` the source /24s. |

### D12 — Privacy, MCP clients, human prerequisites

**Decision:** processors are GCP, Anthropic, Voyage (MongoDB), GitHub (sign-in). **Cloudflare is removed**,
with its cookies; only the `__Host-` cookies remain. Let's Encrypt receives the hostname only; the certificate is public in CT logs. New store:
blocked addresses, **at most 30 days**. Caddy's error log holds an address and status, no URI, 30 days.

**MCP clients:** better: no challenge or agent policy can refuse an agent, and no 125 s cut. Same: transport, auth, host
allow-list, 90 s `ask_news`, 15 s pings. Worse: IPv4 only, and users of one host share its egress IP (D7).

**Human prerequisites:**

| # | Change |
|---|---|
| HP-1 (H1) | closed by Q-45; the registration check stays |
| HP-2 (H9), HP-13 | **removed** (no zone move) |
| HP-3 (H15) | **amended:** find the zone's host, add D2's records before the first proxy start (M4c.4), and note them in Episteme's DNS plan |
| HP-5, HP-6 (H10) | **removed** |
| HP-14 (H14) | amended: processors as above |
| **HP-F1-1** (new) | accept Let's Encrypt's subscriber agreement (Caddy agrees at first issuance) |

## Requirement map

Every requirement that names Cloudflare or rests on the edge, plus neighbours checked and kept.

| Id | Verdict | New text, or why it stands |
|---|---|---|
| REQ-C1-01, -19, -27; REQ-B1-02, -38, -42, -45; REQ-B2-27 (as 12_D1 reworded it) | keep | app, data-disk and log rules do not rest on the edge |
| REQ-C4-09 to -13; REQ-C5-13, -14, -19, -22, -28, -29 | keep | deadlines are inside 90 s; SSRF, host and origin checks are the app's |
| REQ-C6-01 to -14, -18, -20 to -23, -28 | keep | no step used an edge feature (D2's Turnstile fallback is withdrawn) |
| REQ-D1-02 to -05, -08, -17 to -22, -25, -30, -33, -34 | keep | -34: F3 drops the Cloudflare line; -19's probe is REQ-F1-20 |
| REQ-D2-01, -06; REQ-E1-08, -12 | keep | budget and 120% stop unchanged (Q-46); GATE-G3's edge probe is D10's |
| REQ-C1-30 | **amend** (M4c) | "`proxy` serves a Let's Encrypt certificate, discards every client-sent forwarding header and passes the TCP peer, never sets `flush_interval -1`, and meets REQ-F1-02." Acceptance: lint; the unbuffered SSE test; a disconnect cancels the fake Claude call. |
| REQ-B1-05 | **amend** | "Every non-2xx response **made by the application** …" Proxy-made responses follow D6. |
| REQ-B2-25 | **amend** | processors: GCP, Anthropic, Voyage, GitHub; block-list retention 30 days; no edge cookies |
| REQ-C5-30 | **amend** | "After deploy, a hosted MCP client connects **directly**, lists the tools and calls `search_news` …" Record kept with REQ-F1-25. |
| REQ-C6-15 | **amend** | add REQ-F1-12 and REQ-F1-14 |
| REQ-C6-16 | **amend** | "Client IP is the TCP peer seen by Caddy, delivered as the `X-Forwarded-For` value Caddy writes and trusted only from Caddy's address; IPv6 by /64; IPs reach Postgres only as an HMAC." Acceptance: v4, v6 and same-/64 tests; client-sent forwarding headers change nothing; no IP column. |
| REQ-C6-17 | **amend** | add `ip_rate`, `ip_inflight` and flood escalation (REQ-F1-09); a key valid from that IP in the last 10 min skips the failed-auth throttle (REQ-F1-10). Acceptance stands for keys not seen before. |
| REQ-C6-19 | **amend** | step 1 is "L1a host firewall: dropped, no response"; step 3 is "L1b and L2 per-IP: 429" |
| REQ-C6-24, -27 | **amend** | the privacy page as D12 |
| REQ-C6-31 | **amend** | `es-edge` commands join, each logged with a reason |
| REQ-C6-32 | **amend** | add D10's alerts |
| REQ-C6-34 | **void** | no Cloudflare zone; replaced by REQ-F1-25 |
| REQ-D1-01 | **amend** | firewall sources per D4; no Cloudflare step. Acceptance adds: no `cloudflare` resource or token. |
| REQ-D1-23 | **amend** | add: "`proxy` does not start in drill mode." |
| REQ-D1-06 | **amend** | "Ingress in a custom VPC: tcp 443 and 80 from anywhere (nothing listens on 80), 22 from `35.235.240.0/20`, and a disabled incident deny rule." Acceptance: REQ-F1-05. |
| REQ-D1-07 | **void** | no ranges to track; the `cf-ranges` job is removed |
| REQ-D1-09 | **amend** | add: "Caddy connects out only to the ACME CA." |
| REQ-D1-10 | **amend** | "`search.episteme.live` resolves to the static IPv4 only, with D2's CAA." Acceptance: `dig`. |
| REQ-D1-11 | **void → REQ-F1-02, -03** | no origin certificate or pulls |
| REQ-D1-12 | **void → REQ-F1-06, -09, -11** | no edge settings |
| REQ-D1-13 | **amend** | deadline ≤ **90 s** (REQ-F1-13). Acceptance: a config test rejects 91; the SSE test is unchanged. |
| REQ-D1-14 | **amend** | "Caddy per D6's table; `lb_try_duration 30s` with health checks over both colours." Acceptance: lint, REQ-F1-13, REQ-F1-15. |
| REQ-D1-15 | **amend** | **five** secrets (`es-origin-tls` removed) |
| REQ-D1-16 | **amend** | the probe is D10's, through the public name: no Cloudflare, no 524 |
| REQ-D1-24 | **amend** | add REQ-F1-14; access logs stay off |
| REQ-D1-26 | **amend** | "on the public name, with SSL validation" (F8) |
| REQ-D1-27 | **amend** | D10's alerts replace the origin-certificate and domain rows; policies A1–A6 |
| REQ-D1-28 | **amend** | acceptance adds: the nftables table, sysctls and shaper load at boot |
| REQ-D1-29 | **amend** | Dependabot also bumps the `proxy` digest (minimum 2.11.9) |
| REQ-D1-31 | **amend** | RB-1 to RB-13, with D11's changes |
| REQ-D1-32 | **amend** | the checklist per D12; HP-3, HP-8 and HP-9 block launch (HP-1 is closed) |
| REQ-D2-11 | **amend** | the monthly review compares billed egress with `web_tx` |
| REQ-E1-01 | **amend** | REQ-F1 ids take their stages below; D1-07, -11, -12 and C6-34 leave. M4c.4 = D1-10, -14, -16, -19; C1-30; F1-01 to -07, -11, -14 to -22, -25 |
| REQ-E1-09 | **amend** | D10's CI table loses `cf-ranges`; `images` also runs `caddy validate` and `nft -c` |
| REQ-E1-11 | **amend** | H9 and H10 removed; H15 as D12, scheduled at M4c.4; H1 closed |
| REQ-E1-14 | **amend** | adds D1's trigger and the egress ceiling |
| REQ-E1-19 | **amend** | RB-01 to RB-13; HP list per D12 |

**Text superseded:** 06_C1 D4, OQ-5, `/srv/tls`, Caddy's 50 MiB; 04_B1 §4.1 (page redirect), §4.3, §9, EP-06, EP-16, EP-17
("edge"), R-B1-5; 05_B2 D9, D12; 10_C5 D16; 11_C6 F5, F6, D2 (Turnstile), D6, D7 step 1, D11, RB-C6-1, OQ-6; 12_D1 F2–F5,
D1, D5–D8, D9 (`es-origin-tls`), D12 (`client_ip`), D13, the Cloudflare cost line, RB-3, -6, -11, HP-2, -3, -5, -6, -13,
-14, OQ-1, -2, -6; 13_D2 §8; 15_E1 D10 (`cf-ranges`), H9, H10, H15, M4c.4; the 125 s limit in 09_C4 and 10_C5.

## Spec requirements emitted

Stage M4 means M4c in 15_E1's ladder unless another is given.

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-F1-01 | MUST | M4 | DNS per D2: one A to the static IP, the two CAA records at `search`, no AAAA. | The probe's check 1. |
| REQ-F1-02 | MUST | M4 | `proxy` is the official Caddy image by digest, ≥ 2.11.9, no plugins, configured per D6, on a bridge network. | CI runs `caddy validate` and a lint over `caddy adapt` output for every D3, D5 and D6 setting; a metadata request from the container fails (REQ-D1-08). |
| REQ-F1-03 | MUST | M4 | Certificates per D3; the path is in no snapshot, bucket, image or secret. | A deploy, a reload and a reboot leave the serial unchanged; the snapshot source list excludes the path. |
| REQ-F1-04 | MUST | M4 | A new host starts on the staging CA and switches after the probe passes; tests use `tls internal`. | The launch checklist records both probes; a socket guard fails a CI job that reaches a CA. |
| REQ-F1-05 | MUST | M4 | GCP rules per D4. | IaC test; outside scan: 443 open, 80 refused, 22 and udp 443 unanswered. |
| REQ-F1-06 | MUST | M4 | Host firewall, sysctls and boot order per D4. | `nft -c -f` in CI. On the VM: the 65th parallel connection from one IP is refused; `block` cuts an open stream; SSH over IAP works with every set full. |
| REQ-F1-07 | MUST | M4 | `proxy` (fixed address) and the API colours share a private network; `db` is not on it. | `docker compose config` test. |
| REQ-F1-08 | MUST | M1 | Client IP per D5, with the non-global rule and its alert. | F5's cases as tests; a lint finds no other reader of forwarding headers. |
| REQ-F1-09 | MUST | M1 | `ip_rate` and `ip_inflight` per D7, before any SQL, with `shared_egress_cidrs`. | A flood from one IP gets 429 and `Retry-After` with zero SQL; a shared-egress IP gets 4×. |
| REQ-F1-10 | SHOULD | M1 | D7's failed-auth exemption. | After 31 bad keys, a known key gets 200, an unknown key 429, a revoked known key 401. |
| REQ-F1-11 | MUST | M4 | Port 80 is refused, not dropped (D8). | `curl http://search.episteme.live/` fails at connect within 2 s. |
| REQ-F1-12 | MUST | M1 | D8's 403 and revocation (`leak_http`, Q-49). | Header, query and body cases; the key is dead on its next call; the audit row exists; health checks pass. |
| REQ-F1-13 | MUST | M3 | D6's deadline relations are checked at startup. | 90 passes; 91 fails; `write` 120 s fails. |
| REQ-F1-14 | MUST | M4 | Proxy logs carry no URI, query or header. | The `QUERY` and `KEY` canaries are absent from journald after forced 502s. |
| REQ-F1-15 | MUST | M4 | A weekly Compose test with `tls internal` holds D6. | Header, body and idle limits; a 100 s SSE stream on HTTP/1.1 and HTTP/2; a disconnect cancels upstream; 413, 431; a slow reader is cut. |
| REQ-F1-16 | SHOULD | M4 | Compression per D6. | Header tests per path; never SSE or cookie pages. |
| REQ-F1-17 | MUST | M4 | D9's shaper and ceiling, counting only replies on 443 and 80, with state that survives reboots. | Unit tests with a fake counter (30, 60, roll-over, reset); on the VM, a bucket upload moves no counter and `shut` leaves a client unanswered. |
| REQ-F1-18 | SHOULD | M4 | D7's flood escalation: 10 minutes, never a protected range. | Garbage, private, IAP and shared-egress inputs are refused. |
| REQ-F1-19 | MUST | M4 | `es-edge` (standard-library Python, systemd): `status`, `block`, `unblock`, `allow-only`, `shut`, `resume`, `probe`, each logged with a reason. | One test per command. |
| REQ-F1-20 | MUST | M4 | The post-deploy probe is D10's; a failure rolls back. | Each check, seeded to fail, rolls back. |
| REQ-F1-21 | SHOULD | M4 | Checks 1–5 and 7 run from outside GCP per deploy; 1–5 daily on the VM. | Workflow test; a daily `probe.ok` line. |
| REQ-F1-22 | MUST | M4 | D10's alerts; policy A6 exists. | IaC test; a fixture per alert. |
| REQ-F1-23 | MUST | M4 | Runbooks per D11, RB-13 included. | REQ-D1-31's documentation test finds RB-1 to RB-13. |
| REQ-F1-24 | MUST | M4 | Privacy text per D12; block entries expire at 30 days. | Content checklist; a job alerts on older entries. |
| REQ-F1-25 | MUST | M4 | No request is challenged by user agent; MCP clients connect directly. | Probe check 9; REQ-C5-30's recorded run. |
| REQ-F1-26 | MUST | spec | The spec names no Cloudflare service as a component and applies the requirement map. | A grep finds Cloudflare only in history and in 05_B2's robots-signal terms. |

## Open questions

1. **(operator)** Port 80: **refuse it** (working default, recommended, D8), so a key is never sent in clear but `http://`
   links fail; or redirect pages and revoke keys sent to `/v1`, as 04_B1 had it?
2. **(operator)** Egress: **shut the public port automatically at 60 GiB a month**, with a manual reopen (working default,
   recommended, D9; at most $5.10); or only alert, leaving the capper's hours-late stop as the bound?
3. For F3: drop `cloudflare_usd_month`; confirm the ceiling fits the headroom; carry Caddy's 192 MiB in the memory plan.
4. For F2 and O1: add `leak_http` to the `api_keys.revoked_reason` CHECK; drop `es-origin-tls`.
5. At M4c.4, first execution of the Caddyfile, nftables file and shaper: confirm F8 (AIA), the source address inside the
   container (F9), and the interface name `ens4`.
6. Which host serves the zone (Cloud DNS or Squarespace): found at HP-3.

## Register deltas

- **Glossary:** *shared egress*; *flood escalation*; *egress ceiling*; *`es-edge`*; *shut*, *allow-only*; *L1a–L1c*.
- **Risks:** *R-F1-1* a flood takes the service down (accepted, Q-61). *R-F1-2* Let's Encrypt outage during a rebuild.
  *R-F1-3* Episteme drops the `search` records (daily probe). *R-F1-4* a client-IP regression merges all callers (check 7).
  *R-F1-5* a shared-egress host is throttled for one user. *R-F1-6* an attacker spends the ceiling on purpose. *R-F1-7*
  unexecuted Caddyfile, nftables, `tc`. *R-F1-8* about 32 addresses (2,000 ÷ 64) can fill the total cap.
- **Voided risks:** R-D1-1, R-D1-6, R-D1-7, R-D1-8, R-C6-3.
