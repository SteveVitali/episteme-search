# 12_D1 — GCP deployment and operations

**Stream:** D
**Ledger rows covered:** D1 (and the wave-1 fold item "Edge timeouts"; C1 open question 5)
**Researched:** 2026-12-01
**Author:** row worker (D1)
**Depends on notes:** 06_C1 (read first), 04_B1, 05_B2, 01_A1, 03_A3
**Confidence overall:** medium-high.
- **Read or measured:** prices, edge limits and platform behaviour come from current vendor pages, read 2026-12-01. The
  Postgres major-upgrade path was measured.
- **Medium where a fact could not be read:** Free-plan zone-level origin pulls; SSE on a proxied record; the Cloud Run
  and Pub/Sub free tiers.
- **Medium where it waits on the operator:** the `episteme.live` DNS host, and Q-26.

## Summary

One e2-standard-2 in `us-central1` runs C1's Compose stack behind Cloudflare's Free plan. This note settles how the VM is
provisioned, reached, deployed, backed up, watched and repaired, and what the operator must do by hand.

| Topic | Decision |
|---|---|
| Project (Q-25) — D1 | A new project on Episteme's billing account. A Pulumi (Python) program, run by the operator. CI never changes infrastructure. |
| Spend cap — D2 | Three automatic layers: (1) C1 D12's software caps; (2) vendor limits, i.e. an Anthropic workspace spend limit and Voyage project rate limits; (3) a GCP budget whose feed drives a **capper that stops the VM at 120 %**. Billing is never disabled automatically. |
| VM — D3 | e2-standard-2 (2 vCPU, 8 GB, **$48.92/month** on demand), Debian 13, Shielded VM, 20 GB + 50 GB pd-balanced. |
| Q-26 — D4 | 1-year E2 resource CUD $30.82/month (−37 %); 3-year $22.01 (−55 %); 1-year flexible $35.22 (−28 %). Recommended: run on demand for 60 days, then buy the 1-year resource CUD. |
| Network — D5 | Custom VPC and a static Standard-tier IPv4 ($3.65/month). Port 443 is open only to Cloudflare's 15 IPv4 ranges, 22 only to IAP. Containers are cut off from the metadata server. |
| DNS — D6 | Add `search.episteme.live A <static IP>`, proxied. **Cloudflare Free proxies only zones it hosts in full**, and `episteme.live` sits on Google-hosted nameservers, so where the zone lives is an operator decision (OQ-1). |
| TLS and edge — D7 | Full (strict) with a Cloudflare Origin CA certificate in Caddy, plus authenticated origin pulls. Bot Fight Mode off; one rate-limiting rule; HTTP on `/v1` is blocked, not redirected. |
| Edge timeouts — D8 | Fold item settled. The proxy read timeout is **125 s**, fixed on Free. A 90 s Ask deadline fits. SSE sends its first event at once, then a keep-alive at least every 15 s. |
| Secrets — D9 | Six Secret Manager secrets, read at boot into tmpfs and mounted as Compose file secrets. Never environment variables, images or CI. |
| Deploy — D10 | GitHub Actions builds images by digest into Artifact Registry over Workload Identity Federation. An approved job writes a desired-release pointer. A converge agent on the VM migrates, switches **blue/green API containers**, smoke-tests through the edge and rolls back on failure. |
| Backups — D11 | Disk snapshots every 4 h, kept 11 days plus the 3-day recycle bin (B2's 14 days). The journal and a nightly user-state dump go to a bucket (13-day lifecycle, soft delete off). A monthly restore drill. |
| Logs — D12 | Docker `journald` driver → Ops Agent → the `_Default` bucket, 30 days (Q-28). No sinks; one request log per call. |
| Monitoring — D13 | An uptime check through the edge and five alert policies. App health checks alert through one log-match policy; Ops Agent metrics are cut to memory and disk. |
| Upgrades — D14 | Daily security updates with a Sunday reboot window; weekly image rebuilds. Postgres minor: a digest bump. Major: `pg_upgrade --link`, **measured at 5.7 s on a 713 MB cluster, with identical answers**. |

**Key numbers:**
- GCP lines on demand come to **about $62.5/month**, or up to $68.2 if Episteme uses up the free tiers the two projects
  share. With a 1-year CUD, about $44.4.
- A VM stopped by the capper still costs about $16.8/month.
- Paid API calls: none ($0).

**Human prerequisites** (HP-1 to HP-14):
- renew `episteme.live` before **2027-01-07**;
- choose its DNS host;
- switch off Voyage's training on inputs before the first Voyage call (Q-41);
- Episteme's legal entity and DMCA agent (Q-39);
- the accounts, keys and alert address.

## Inputs and method

- **Notes:** 06_C1 (D1–D4, D11, D12, D14, D15, F12, open questions, requirements); 04_B1 (§4.1, §4.2, EP-06, §9, §11, §13,
  open question 11); 05_B2 (F2, F9, D7–D11, requirements); 01_A1 (F1, F2); 03_A3 (F7, F12, F13); the ledger (§Q, the
  wave-1 fold); the brief.
- **Episteme-r2 at `e1a536ed`** (repository-relative paths):
  - `infra/pulumi/edge.ts`;
  - `infra/config/edge.ts` (`dnsRecordPlan`);
  - `infra/pulumi/edge.test.ts`;
  - `infra/budgets/budgets.ts`;
  - `infra/pulumi/budget.ts`;
  - `infra/config/monitoring.ts`;
  - `infra/config/stages.ts`;
  - `docs/research/R2-C2_hosting-inventory.md` (F12, F15);
  - `docs/design/R2-C4_cutover-ops-v2.md` (F7);
  - `docs/research/R2-C5_permissions-budget-v2.md` (PRM-N1, PRM-N2, FS-9).
- **Live reads, 2026-12-01:**
  - public DNS and RDAP for `episteme.live`;
  - GCP pricing pages, rendered in a browser because their tables load by script (default region `us-central1`);
  - GCP, Cloudflare, Anthropic, MongoDB and GitHub documentation;
  - Cloudflare's IP list;
  - Docker Hub tags.
- **Measurement:** `pg_upgrade --link` from 18.7 to 19.0 with pgvector 0.8.7, in local containers limited to 2 CPUs and
  6 GB (F15). It cost $0, and the containers and volumes were removed.
- **Not touched:** no GCP, Cloudflare, Voyage or Claude account was used.

## Findings

### F1 — `episteme.live`: Squarespace registrar, Google-hosted nameservers, owner of the zone unknown, expiry 2027-01-07

**Claim:** The zone sits on Google-hosted nameservers, its owner is unknown, and the domain expires on 2027-01-07.
- **Nameservers:** `ns-cloud-d{1..4}.googledomains.com`, SOA `cloud-dns-hostmaster.google.com`. That is either a Cloud
  DNS zone in some GCP project or Squarespace's Google-Domains-heritage DNS; public data cannot tell which.
- **Registration:** registrar Squarespace Domains II LLC; registered 2026-01-07; **expires 2027-01-07**; not
  DNSSEC-signed.
- **Records today:**
  - apex `A 66.241.124.93` (Fly);
  - `www` CNAME to Fly;
  - `staging` `A 34.102.160.130`;
  - `MX 1 smtp.google.com.`;
  - TXT: SPF including Google, and a site-verification token;
  - no CAA.
- **`search.episteme.live` does not exist.**

**Status:** VERIFIED (public DNS). Who owns the zone is also open in Episteme-r2.
**Evidence:**
- `dig` for NS, SOA, A, AAAA, CAA, MX, TXT and DS, at the apex and per host.
- `https://rdap.org/domain/episteme.live`.
- Episteme-r2:
  - `docs/research/R2-C2_hosting-inventory.md` F12: "public data cannot tell which";
  - `docs/research/R2-C5_permissions-budget-v2.md` PRM-N1, which asks for auto-renew "**now**", and FS-9: "zone owner
    **unknown**";
  - `infra/pulumi/edge.ts`: "It writes no DNS record"; the operator applies the `dnsRecords` output.

**Retrieved:** 2026-12-01T19:10:36Z
**Implication for the spec:**
- The record is a human step (HP-3), and renewal is a hard prerequisite (HP-1).
- The MX has changed since Episteme's September capture, so a zone move must copy the live zone.

### F2 — Cloudflare Free proxies only zones it hosts in full

**Claim:**
- "If you are on a Free or Pro plan, primary setup (full) is the only one available." CNAME (partial) setup needs
  Business; subdomain setup needs Enterprise.
- A full setup moves the zone's nameservers; records may stay "DNS only".
- DNSSEC must be off before the switch, and activation can take 24 h.
- Cloudflare for SaaS is on Free (100 hostnames included), but needs a separate zone on Cloudflare.
- Cloudflare adds CAA records for its CAs automatically when a zone has CAA records and uses Universal SSL.

**Status:** VERIFIED
**Evidence:**
- https://developers.cloudflare.com/dns/zone-setups/
- https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/ ("the quick scan is not guaranteed to find all
  existing DNS records")
- https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans/
- https://developers.cloudflare.com/ssl/edge-certificates/caa-records/

**Retrieved:** 2026-12-01T19:11Z–19:24Z
**Implication for the spec:** Q-24 can be met only by moving `episteme.live` to Cloudflare DNS, by fronting the host
through Cloudflare for SaaS from a second domain, or by dropping the proxy. Each touches Episteme or the ruling
(OQ-1, D6).

### F3 — Cloudflare's proxy read timeout is 125 s, configurable only on Enterprise

**Claim:**

| Limit | Value | Result | Changeable |
|---|---|---|---|
| Proxy read timeout | 125 s | 524 | Enterprise only (up to 6,000 s) |
| Proxy write timeout | 30 s | 524 | no |
| Proxy idle timeout | 900 s | 520 | no |
| Client keep-alive or HTTP/2 idle | 400 s | — | no |

A 524 means the origin "did not provide an HTTP response before the default 125 seconds". The page does not say
whether data that is already flowing resets the timer.
**Status:** VERIFIED. Behaviour mid-stream is PARTIALLY VERIFIED.
**Evidence:**
- https://developers.cloudflare.com/fundamentals/reference/connection-limits/
- https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/

**Retrieved:** 2026-12-01T19:11Z
**Implication for the spec:**
- B1's 90 s Ask deadline fits (D8).
- Caddy keeps idle connections open longer than 900 s.

### F4 — Streaming and bot features on Free

**Claim:**
- `text/event-stream` is not among the default compressed types.
- `Cache-Control: no-transform` "prevents Cloudflare from altering compression".
- Body inspection mostly targets `text/html`.
- Bot Fight Mode "may challenge API or mobile app traffic", and "You cannot bypass or skip Bot Fight Mode using WAF
  custom rules or Page Rules".
- Browser Integrity Check is on by default and "challenges visitors without a user agent". A configuration rule can
  skip it.

**Status:** VERIFIED. That proxied responses stream unbuffered by default is PARTIALLY VERIFIED: a search summary of the
response-buffering page said so, but the fetched page said nothing about SSE.
**Evidence:**
- https://developers.cloudflare.com/speed/optimization/content/compression/
- https://developers.cloudflare.com/rules/configuration-rules/response-body-inspection/
- https://developers.cloudflare.com/bots/get-started/bot-fight-mode/
- https://developers.cloudflare.com/waf/tools/browser-integrity-check/
- https://developers.cloudflare.com/network/response-buffering/

**Retrieved:** 2026-12-01T19:14Z–19:16Z
**Implication for the spec:**
- Bot Fight Mode off.
- Skip the integrity check on API paths.
- SSE sends the right type and `no-transform`.
- A post-deploy probe proves streaming (REQ-D1-16).

### F5 — Edge controls and origin authentication on Free

**Claim:**
- **Rate limiting:** one rule; matching on path; counting per IP over 10 s; a 10 s block; no throttle.
- **WAF:** five custom rules, with no regex.
- **Origin CA certificates:** on every plan; "compatible with Strict SSL mode"; Cloudflare "does not currently send
  expiration notifications".
- **Authenticated origin pulls:** listed on every plan.
  - The global certificate "only proves a request came from the Cloudflare network".
  - The zone level needs your own uploaded leaf certificate. Its Free availability is not stated separately.
- **Cloudflare's ranges:** 15 IPv4 and 7 IPv6.

**Status:** VERIFIED. Zone-level pulls on Free are UNVERIFIED.
**Evidence:**
- https://developers.cloudflare.com/waf/rate-limiting-rules/
- https://developers.cloudflare.com/waf/custom-rules/
- https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/
- https://developers.cloudflare.com/ssl/origin-configuration/authenticated-origin-pull/ and its `set-up/zone-level/`
  page
- https://api.cloudflare.com/client/v4/ips (etag `38f79d05…`)

**Retrieved:** 2026-12-01T19:13Z–19:18Z
**Implication for the spec:**
- Per-account limits stay in the app (B1 §9).
- The edge rule is a flood guard.
- Use zone-level pulls when offered, else global (D7).
- The ops check tracks certificate expiry.

### F6 — VM prices in `us-central1` (USD per month = hourly × 730)

**Claim:**

| Machine type | vCPU / RAM | On demand | Flex 1 y | Flex 3 y | Resource 1 y | Resource 3 y |
|---|---|---|---|---|---|---|
| e2-medium | 2 shared / 4 GB | 24.46 | 17.61 | 13.21 | 15.41 | 11.01 |
| **e2-standard-2** | 2 / 8 GB | **48.92** | 35.22 | 26.42 | **30.82** | **22.01** |
| e2-highmem-2 | 2 / 16 GB | 65.99 | 47.51 | 35.64 | 41.57 | 29.70 |
| e2-standard-4 | 4 / 16 GB | 97.84 | 70.44 | 52.83 | 61.64 | 44.03 |
| t2d-standard-2 | 2 full cores / 8 GB | 61.68 | — | — | 38.86 | 27.76 |
| t2a-standard-2 (Arm) | 2 / 8 GB | 56.21 | — | — | — | — |
| n4a-standard-2 (Arm) | 2 / 8 GB | 56.21 | 40.47 | 30.35 | 37.10 | 25.30 |
| n2d-standard-2 | 2 / 8 GB | 61.68 | 44.41 | 33.31 | 38.86 | 27.76 |
| n4-standard-2 | 2 / 8 GB | 66.21 | 47.67 | 35.75 | 41.71 | 29.80 |
| c4a-standard-2 (Arm) | 2 / 8 GB | 65.55 | 47.20 | 35.40 | 43.23 | 29.51 |

The hourly source rates for e2-standard-2 are $0.06701142 on demand, $0.042217196 with a 1-year resource CUD and
$0.030155144 with a 3-year resource CUD.
**Status:** VERIFIED (read; the monthly values are derived).
**Evidence:** https://cloud.google.com/products/compute/pricing/general-purpose (the target of the
`compute/vm-instance-pricing` redirect), section "Iowa (us-central1)".
**Retrieved:** 2026-12-01T19:12Z
**Implication for the spec:** e2-standard-2 is the cheapest 8 GB shape, and C1's memory plan needs 8 GB.

### F7 — Committed-use discounts (Q-26)

**Claim:**
- Resource CUDs cover vCPU and memory "specific to a project, region, and machine configuration".
- Compute flexible CUDs commit an hourly spend across Compute Engine, GKE and Cloud Run, at 28 % (1 year) or 46 %
  (3 years). E2 is eligible.
- "You can't cancel a commitment after its purchase"; commitments bill monthly whether or not they are used.
- E2 resource CUDs come to 37 % and 55 % off (F6).

**Status:** VERIFIED
**Evidence:** https://docs.cloud.google.com/compute/docs/instances/committed-use-discounts-overview; F6.
**Retrieved:** 2026-12-01T19:21Z
**Implication for the spec:** D4.

### F8 — Disks, snapshots, IP, egress and disk performance (`us-central1`)

**Claim:**

| Item | Price |
|---|---|
| pd-balanced | $0.10/GiB-month |
| pd-standard | $0.04/GiB-month, after 30 GiB-month free per account |
| pd-ssd | $0.17/GiB-month |
| Regional snapshot storage | $0.05/GiB-month, incremental and compressed |
| IPv4 in use / static IPv4 unused | $3.65 / $7.30 per month |
| Standard-tier egress | first 200 GiB a month free "per account, across all regions", then $0.085/GiB |
| Premium-tier egress to North America | $0.12/GiB |

- **Snapshots:** deleted snapshots sit in a recycle bin "for 3 days (default; configurable)", billed at the storage rate
  once generally available.
- **pd-balanced:** baseline **3,000 IOPS and 140 MiB/s per instance**, at 6 IOPS/GiB.
- **E2 with 2–7 vCPUs:** caps at 15,000 IOPS and 240 MiB/s.
- **pd-standard:** reads at 0.75 IOPS/GiB.

**Status:** VERIFIED
**Evidence:**
- https://cloud.google.com/compute/disks-image-pricing
- https://cloud.google.com/vpc/network-pricing
- https://docs.cloud.google.com/compute/docs/disks/performance

**Retrieved:** 2026-12-01T19:14Z–19:30Z
**Implication for the spec:**
- Both disks are pd-balanced.
- The recycle bin counts inside B2's 14 days.
- Egress uses the Standard tier.
- CC-NEWS download (about 12 GB a day, 01_A1 F1) is inbound and free; never route it through Cloud NAT.

### F9 — Logging and monitoring prices

**Claim:**
- **Logging:** $0.50/GiB, which "includes up to 30 days of storage". The **first 50 GiB per project per month** are free.
  Retention past 30 days costs $0.01/GiB-month. `_Required` (400 days, audit logs) is free.
- **Monitoring:**
  - **150 MiB per billing account** free, then $0.2580/MiB;
  - a scalar point counts as 8 bytes, so one 60 s series is 0.334 MiB a month and 150 MiB is about 449 series.
- **Uptime checks:** 1 M executions per project free.
- **Alerting, from 2027-09-01:** $0.35 per metric reference per month. A log-match condition counts as one reference.
  Billing, quota and uptime metrics are not charged.

**Status:** VERIFIED
**Evidence:** https://cloud.google.com/products/observability/pricing
**Retrieved:** 2026-12-01T19:16Z
**Implication for the spec:** The metric allotment is shared with Episteme, so agent metrics are cut and health checks
alert through one log-match policy (D13).

### F10 — Secrets, registry, storage, soft delete

**Claim:**
- **Secret Manager:** $0.06 per version per month after 6 free per account.
- **Artifact Registry:** $0.10/GiB-month after 0.5 GiB free per billing account; same-location transfer is free.
- **Cloud Storage Standard:** $0.020/GiB-month; Class A operations $0.005 per 1,000.
- **Soft delete:** "The default retention duration is 7 days"; 0 disables it.

**Status:** VERIFIED
**Evidence:**
- https://cloud.google.com/secret-manager/pricing
- https://cloud.google.com/artifact-registry/pricing
- https://cloud.google.com/storage/pricing
- https://docs.cloud.google.com/storage/docs/soft-delete

**Retrieved:** 2026-12-01T19:17Z–19:22Z
**Implication for the spec:** Backup buckets set soft delete to 0; otherwise B2's 14 days becomes 13 + 7 (D11).

### F11 — GCP budgets notify; they do not cap

**Claim:**
- **Notifications:** they reach Pub/Sub "multiple times per day". The first can take "several hours", and the data is
  an estimate. Fields include `costAmount`, `budgetAmount`, `costIntervalStart`, `alertThresholdExceeded` and
  `forecastThresholdExceeded`.
- **Disabling billing:** "Resources might be irretrievably deleted."
- **The gentler documented response:** stop, but do not delete, the instances, from a function on the budget's topic
  with Compute Instance Admin or a narrower custom role.
- **Episteme's precedent:** thresholds `[0.5, 0.8, 1.0]`; a pause budget whose 100 % notification pauses work.

**Status:** VERIFIED
**Evidence:**
- https://docs.cloud.google.com/billing/docs/how-to/budgets-programmatic-notifications
- https://docs.cloud.google.com/billing/docs/how-to/disable-billing-with-notifications
- https://docs.cloud.google.com/billing/docs/how-to/control-usage
- Episteme-r2 `infra/config/monitoring.ts`, `infra/config/stages.ts`, `infra/pulumi/budget.ts`

**Retrieved:** 2026-12-01T19:20Z–19:23Z
**Implication for the spec:**
- The automatic action stops the VM and never disables billing.
- It acts hours late, so it is a backstop.
- Variable spend (Claude, Voyage) is capped before each call (D2).

### F12 — Vendor-side limits: Anthropic caps spend; Voyage caps only rate

**Claim:**
- **Anthropic:**
  - an organization or workspace may set its own monthly spend limit;
  - at that limit, requests return **HTTP 400 `invalid_request_error`** ("You have reached your specified … usage
    limits");
  - at the tier cap they return 429 `enforced_spend_limit_reached`, with no `retry-after`.
- **Voyage:**
  - projects may set TPM and RPM at or below the organization's limits;
  - Tier 1 is 16 M TPM / 2,000 RPM for `voyage-4-lite`, and 4 M TPM / 2,000 RPM for `rerank-3-lite`;
  - no spend cap is documented.

**Status:** VERIFIED (for Voyage: rate limits verified, no spend cap found).
**Evidence:**
- https://platform.claude.com/docs/en/api/rate-limits
- https://www.mongodb.com/docs/voyageai/management/rate-limits/

**Retrieved:** 2026-12-01T19:24Z
**Implication for the spec:** A dedicated Anthropic workspace with a spend limit is a hard backstop. Voyage's worst case
is bounded by rate only (D2).

### F13 — CI identity and minutes

**Claim:**
- `google-github-actions/auth` prefers "Direct Workload Identity Federation" to keys ("these credentials never expire").
  It needs `id-token: write`, and says "Always add an Attribute Condition".
- GitHub Free includes $12 a month of Actions compute for private repositories. That is about 2,000 Linux 2-core
  minutes at $0.006 each. Without a payment method, usage stops at the quota.

**Status:** VERIFIED
**Evidence:**
- https://github.com/google-github-actions/auth
- https://docs.github.com/en/billing/concepts/product-billing/github-actions

**Retrieved:** 2026-12-01T19:22Z
**Implication for the spec:**
- No service-account keys (D10).
- CI must fit about 2,000 minutes a month, or the operator sets an Actions budget (HP-10).

### F14 — Ops Agent, Debian 13 and journald; IAP

**Claim:**
- **Supported systems:** the Ops Agent supports Debian 12 and 13 and Ubuntu 22.04, 24.04 and 26.04. Container-Optimized
  OS is not on the list.
- **Collection:**
  - it reads `systemd_journald` and files;
  - `parse_json` fills `jsonPayload`;
  - `exclude_metrics` takes `metrics_pattern` globs;
  - `hostmetrics` collects cpu, disk, interface, memory, network, swap and processes every 60 s.
- **IAP TCP forwarding:** connections come from `35.235.240.0/20`. It needs `roles/iap.tunnelResourceAccessor`, and no
  external IP.

**Status:** VERIFIED
**Evidence:**
- https://docs.cloud.google.com/stackdriver/docs/solutions/agents/ops-agent and its `/configuration` page
- https://docs.cloud.google.com/iap/docs/using-tcp-forwarding

**Retrieved:** 2026-12-01T19:31Z
**Implication for the spec:** Debian 13, which matches the `trixie` images, with Docker's `journald` driver (D12).

### F15 — `pg_upgrade --link` 18.7 → 19.0 with pgvector 0.8.7 works using only the pgvector images (measured)

**Claim:** On a 713 MB cluster, `--check` took **1.9 s** and `--link` **5.7 s**; stopping took about 2 s and starting
about 5 s.
- **The cluster:**
  - 100,000 1,024-dimension `halfvec` rows in two weekly partitions, each with a binary-code HNSW index;
  - 100,000 `tsvector` rows under GIN;
  - checksums on in both versions.
- **Statistics:** 13 `pg_stats` rows before and after. `vacuumdb --analyze-in-stages --missing-stats-only` took 1 s.
- **Results:**
  - the top-20 Hamming neighbours (md5 of the ids) and a full-text count were identical before and after;
  - the new plan uses both partitions' HNSW indexes.

**Status:** VERIFIED (measured; two runs, both identical before and after).
**Evidence:**
- **Images:** `pgvector/pgvector:0.8.7-pg18-trixie` (`sha256:ab49524d…`) and `0.8.7-pg19-trixie` (`sha256:ace863af…`).
- **Binaries:** the 18 binaries (52 MB) and share files (4 MB) were copied from the pg18 image and mounted read-only into
  a pg19 container.
- **Layout:** both clusters were in one volume under `/var/lib/postgresql/{18,19}/docker`, the images' own PGDATA layout.
- **Host:** an arm64 laptop, Docker 29.1.3, `--cpus 2 --memory 6g`.
- **Index build:** the HNSW build took 77–86 s.

**Retrieved:** 2026-12-01T19:25:06Z–19:27:13Z
**Implication for the spec:**
- In link mode the time scales with the number of relations, not bytes, so a major upgrade means minutes of downtime.
  A dump-and-restore would rebuild every HNSW index instead (C1 D15).
- After the new server starts, the old cluster is unusable, so the rollback is the pre-upgrade snapshot (RB-9).

### F16 — The pgvector image lags the postgres base image

**Claim:** `library/postgres` 18.7 was updated 2026-11-26. `pgvector/pgvector:0.8.7-pg18-trixie` was last pushed
2026-11-12.
**Status:** VERIFIED
**Evidence:** Docker Hub tag listings for both repositories.
**Retrieved:** 2026-12-01T19:18:43Z
**Implication for the spec:** Debian fixes reach the pgvector image late. The `db` image is rebuilt weekly `FROM` the
pinned pgvector digest with `apt-get upgrade`, holding PostgreSQL and pgvector (D14).

## Decisions

### D1 — Project and infrastructure as code (Q-25)

**Decision:**
- **The project:** a new GCP project (for example `episteme-search-prod`) on Episteme's billing account.
  - Labels: `app=episteme-search`, `cost-line=search`.
  - Region `us-central1`; one zone.
- **APIs enabled:**
  - compute, iam, iamcredentials, sts;
  - secretmanager, artifactregistry, storage;
  - logging, monitoring, pubsub;
  - run, cloudfunctions, eventarc, cloudbuild;
  - billingbudgets, cloudresourcemanager.
- **Infrastructure as code:** a **Pulumi program in Python** at `ops/infra/`.
  - Its state lives in a versioned project bucket.
  - It holds **no secret values**: secrets are created empty and the operator adds the versions.
  - The operator runs it with their own credentials, including the budget, which needs a billing role. Episteme's
    `infra/budgets/budgets.ts` works the same way.
  - CI only unit-tests it, with Pulumi mocks.
- **Cloudflare:** configured by hand from D7's table and verified by a behavioural probe (REQ-D1-16). No API token.

**Alternatives rejected:**
- *Terraform or OpenTofu:* a second toolchain beside Episteme's Pulumi, outside Python (K8).
- *`gcloud` scripts:* drift.
- *A Cloudflare token in CI:* a standing credential that could re-point the zone, for about 15 one-time settings.

**Why:** Q-25, K8, K11, T7, and Episteme-r2's pattern of operator-only budgets and DNS (F1, F11).
**Revisit when:** a staging stack is wanted.

### D2 — The spend cap: three automatic layers

**Decision:**

| Line | 1 · software, before spending (C1 D12) | 2 · vendor-enforced | 3 · GCP backstop |
|---|---|---|---|
| Claude | `llm_month` and `llm_day` reservations; 503 `llm-budget-exhausted` | **Dedicated Anthropic workspace** with spend limit = `llm_month` + 10 %; its 400 maps to `llm-budget-exhausted` (F12) | — |
| Voyage | `voyage_month` check, then commit | Atlas project limits: TPM = 2 × the planned backfill rate, RPM = 600 (bounds the rate, not the spend) | — |
| GCP | fixed lines | — | project budget, below |

- **The GCP budget:**
  - Amount: D2's GCP line; the working value is $65 on demand, or $50 with a CUD.
  - Scope: this project only, `INCLUDE_ALL_CREDITS`.
  - Thresholds: 0.5, 0.8 and 1.0 actual, plus 1.0 forecast.
  - Notifications go to the billing admins and to Pub/Sub topic `es-budget-topic`.
- **The capper:** `es-capper`, a Cloud Run function in Python, triggered by that topic. It acts only when
  `costIntervalStart` is the current month.
  - **At 1.0 × budget** it writes `control/gcp-budget.json`. The VM's ops check then raises `ops.alert` and samples 2xx
    request logs at 10 %. Logging is the only GCP line the app can shrink.
  - **At 1.2 × budget** it **stops `es-vm`** (idempotently), logs `capper.stopped`, and alerts.
  - It runs as `es-capper@` with a custom role (`compute.instances.stop` and `.get`) and object-create rights on
    `control/`.
  - It **never disables billing** (F11) and never restarts anything; restarting is RB-7.
- **Lag and residual cost:** notifications lag by hours, and a stopped VM still bills about $16.8 a month.
- **Why 120 %:** the GCP lines are about 95 % fixed, so a 20 % overrun signals abuse, misconfiguration or compromise,
  not drift.

**Alternatives rejected:**
- *Disable billing:* could delete the disks and snapshots the restore needs (F11).
- *Stop at 100 %:* an outage over a few dollars of noise.
- *Run the capper on the VM:* it must survive a compromised VM.

**Why:** K6, D19, F11, F12, Episteme's thresholds.
**Revisit when:** a GCP line becomes variable (for example egress above 200 GiB), or a paid tier appears.

### D3 — VM shape, image and disks

**Decision:**
- **`es-vm`:** e2-standard-2 on the `debian-13` image.
  - Shielded VM: secure boot, vTPM, integrity monitoring.
  - OS Login on, project SSH keys blocked, serial port off.
  - Service account `es-vm@` (roles in D9 and D11), with no keys.
- **Disks:**
  - **Boot:** 20 GB pd-balanced.
  - **Data:** **50 GB pd-balanced**, ext4 with `noatime`, mounted at `/srv`. It holds `/srv/pgdata`, the whole cluster
    (C1 D15), and it is the only snapshot target. It grows online at 70 % (RB-8).
  - **Performance:** both disks share the instance baseline of 3,000 IOPS and 140 MiB/s (F8). Below about 500 GB, more
    size buys no speed.
- **Host software:**
  - Docker Engine and the Compose plugin from Docker's Debian repository, held between windows;
  - the Ops Agent;
  - the systemd units `es-secrets.service` (D9), `es-stack.service` (`docker compose up -d` after secrets) and
    `es-converge.timer` (D10).

**Alternatives rejected** (F6):

| Alternative | Why not now | Trigger |
|---|---|---|
| e2-medium (4 GB) | below C1's memory plan | — |
| e2-highmem-2 (+$17.07) | not needed while the hot set ≤ 4 GB (about 1.75 M documents, C1) | hot set > 4 GB |
| t2d-standard-2 (+$12.76) | two full cores for ingest; C3 has not shown the need | ingest backlog > 6 h, or CPU > 80 % for a week |
| Arm t2a or n4a (+$7.29) | arm64 builds, no saving | — |
| e2-standard-4 (+$48.92) | doubles the VM line against K6 | — |
| Spot VM | preemption of the only node | never |
| Container-Optimized OS | no Ops Agent (F14), no Compose plugin, read-only root | — |
| pd-standard boot | about 15 read IOPS at 20 GB (F8) | — |

**Why:** C1's memory plan, F6, F8, F14, K7.
**Revisit when:** a trigger above fires. The move is stop, `set-machine-type`, start (RB-8).

### D4 — Q-26: committed-use discount numbers

**Decision:** The operator chooses at deploy (OQ-3):

| Option | VM/month | Saves/month | Liability | Covers |
|---|---|---|---|---|
| On demand | $48.92 | — | — | any shape |
| 1-year flexible (28 %) | $35.22 | $13.70 | $422.65 | eligible Compute Engine, GKE and Cloud Run spend |
| **1-year E2 resource, 2 vCPU + 8 GB (37 %)** | **$30.82** | **$18.10** | **$369.82** | E2 in `us-central1`; still applies after a move to e2-highmem-2 |
| 3-year resource (55 %) | $22.01 | $26.91 | $792.48 | as above |
| 3-year flexible (46 %) | $26.42 | $22.50 | $950.97 | as the 1-year flexible |

**Recommendation:**
- Run on demand for the first 60 days, until C3's real document rate and the hot set confirm the shape.
- Then buy the 1-year resource CUD.
- Avoid 3-year terms: the service graduates onto Episteme's backend (K3).
- If graduation within the year is likely, the flexible CUD may be safer: other eligible spend could absorb it, if its
  scope can be the billing account. Confirm that at purchase.

**Why:** F6, F7. D2's worksheet keeps on demand as the baseline.
**Revisit when:** at deploy + 60 days, and at each renewal.

### D5 — Network, firewall and egress

**Decision:**
- **Network:** a custom VPC `es-vpc` with one subnet (`10.10.0.0/24`) and Private Google Access on (for the drill VM).
  The default network is never used.
- **Ingress:** only two rules. `es-allow-cf-443` allows tcp:443 from Cloudflare's 15 IPv4 ranges (F5).
  `es-allow-iap-22` allows tcp:22 from `35.235.240.0/20` (F14). There is no port 80.
- **Address:** a regional **static** Standard-tier IPv4. It survives a capper stop and start, so the Cloudflare record
  stays valid. No IPv6.
- **Metadata server:** a `DOCKER-USER` iptables rule drops traffic from the Docker networks to `169.254.169.254`. A
  compromised container then cannot mint `es-vm@` tokens; host agents keep access.
- **Egress allow-list** (the mechanism behind REQ-B2-27): enforced in the application's outbound clients.
  - **Pinned hosts:** `api.anthropic.com`, `api.voyageai.com`, `data.commoncrawl.org`, `github.com`, `api.github.com`,
    `*.googleapis.com`.
  - **Text:** only the Anthropic and Voyage clients may carry document or query text.
  - **Webhooks:** the only arbitrary-host client. They go through C5's SSRF guard and carry match payloads only.
  - **Why not a VM firewall:** VPC firewall rules match addresses, not names, and webhooks go to customer hosts, so a
    VM-level list cannot hold.
- **Range drift:** a weekly CI job diffs Cloudflare's IP list against the IaC constant and opens a PR on any change.

**Why:** Q-24, C1 D4, B2 D9, F5, F14.
**Revisit when:** Cloudflare's ranges change.

### D6 — DNS for `search.episteme.live`

**Decision:** Add `search.episteme.live. A <es-ip>`, **proxied**, in whichever DNS host serves `episteme.live`.
Cloudflare Free proxies only zones it hosts (F2), so the host is an operator decision (OQ-1). The working default is
option A.

| Option | Change | Cost | Risk |
|---|---|---|---|
| **A. Move `episteme.live` to Cloudflare (Free, full setup)** | the registrar's nameservers point to Cloudflare; every current record is re-created DNS-only; only `search` is proxied | $0 | A copying error breaks Episteme's mail, staging or apex. Episteme's DNS plan (Episteme-r2 `docs/design/R2-C4_cutover-ops-v2.md` F7) then edits Cloudflare. |
| B. Cloudflare for SaaS from a second domain on Cloudflare | `episteme.live` gains only a `search` CNAME plus validation records | a second domain | two zones; more moving parts |
| C. No proxy | `search A` in today's zone; Let's Encrypt at Caddy; abuse controls in the app | $0 | **overrides Q-24** |

**Option A, step by step (RB-11):**
1. Export the live zone, from Cloud DNS or the registrar's editor.
2. Lower the TTLs a day ahead.
3. Confirm DNSSEC is off; it is (F1).
4. Create the Cloudflare zone and review its scan record by record: apex A, `www`, `staging`, MX, SPF, site
   verification.
5. Check every name with `dig @<cloudflare-ns>` before switching the nameservers.
6. Add `search` only after the origin serves its certificate.

When Episteme adds its CAA record, Cloudflare appends its own CAs automatically (F2).
**Why:** F1, F2, Q-24, D18.
**Revisit when:** Episteme moves its DNS, or a paid plan allows a CNAME setup.

### D7 — TLS and the Cloudflare zone configuration

**Decision:**

| Setting | Value | Why |
|---|---|---|
| SSL/TLS mode | **Full (strict)** | Q-24, F5 |
| Origin certificate | Cloudflare Origin CA for `search.episteme.live` only; key in `es-origin-tls`; the ops check alerts 30 days before expiry | Cloudflare sends no expiry notice (F5) |
| Authenticated origin pulls | **Zone-level**, with an operator-generated client CA. Order: upload the leaf to Cloudflare, Caddy `verify_if_given`, enable, then `require_and_verify`. Fallback: **global**. | the global certificate proves only "from Cloudflare" |
| Caddy site | `search.episteme.live` only; any other Host or SNI is aborted | a foreign Cloudflare zone pointed at the IP gets nothing |
| Minimum TLS / TLS 1.3 | 1.2 / on | — |
| Always Use HTTPS | **off**. A redirect rule sends HTTP → HTTPS except `/v1/*`; WAF rule 1 **blocks** HTTP on `/v1/*` | B1 §4.1; a redirect would hide a leaked key |
| HSTS | sent by Caddy, `max-age=15552000`, no `includeSubDomains`, no preload | the zone is shared |
| Bot Fight Mode | **off** | F4 |
| Browser Integrity Check | skipped for `/v1/*`, `/healthz`, `/auth/*` | F4 |
| Rate limiting (one rule) | `/v1/` paths: > 50 requests per 10 s per IP → block for 10 s | a flood guard; account limits stay in the app |
| WAF custom rules | 1: HTTP on `/v1` → block. 2: methods outside GET, HEAD, POST, PATCH, DELETE and OPTIONS → block. 3–5: kept free for incidents (RB-3). | — |
| Caching | defaults; `/v1` and `/healthz` send `no-store` (B1 D13) | — |
| Rocket Loader, Email Obfuscation, "I'm Under Attack" | off / never on this host | they modify HTML or challenge API clients |

**Alternatives rejected:**
- *Flexible or Full mode:* the origin goes unauthenticated.
- *Cloudflare Tunnel:* still needs the zone on Cloudflare (F2).
- *Let's Encrypt at the origin:* needs port 80 or a DNS token.

**Why:** Q-24, C1 D4, B1 §4.1, F4, F5.
**Revisit when:** zone-level pulls prove unavailable on Free (keep global and record it), or Free's limits change.

### D8 — Edge timeouts and streaming (settles the fold item and C1 open question 5)

**Decision:**
- **Ask deadline:** JSON Ask (EP-06) and MCP `ask_news` keep B1's **90 s**, measured from receipt to the last byte. That
  is 35 s inside the 125 s read timeout (F3). Startup validation refuses `ask_deadline_s > 100`; C4 sets the value.
- **SSE:**
  - headers and the `turn` event go immediately;
  - `: keep-alive` follows at most every 15 s;
  - the stream closes at the deadline;
  - headers: `Content-Type: text/event-stream` and `Cache-Control: no-store, no-transform`.
- **Caddy:**
  - idle timeout 905 s, longer than Cloudflare's 900 s;
  - no read or write timeout below 130 s;
  - `flush_interval` unset (C1 D4);
  - `lb_try_duration 30s` and `fail_duration 10s` across the two API colours (D10).
- **API containers:** graceful shutdown waits 95 s, so an in-flight Ask finishes during a deploy.
- **Request bodies:** at most 16 KiB, far under the 30 s write timeout.

**Alternatives rejected:**
- *A grey-clouded host for long calls:* it exposes the origin.
- *A 60 s deadline:* unnecessary.

**Why:** F3, F4, B1 D6 and open question 11.
**Revisit when:** C4's Ask p99 exceeds 80 s, or Cloudflare changes the 125 s limit.

### D9 — Secrets

**Decision:**

| Secret | Contents | Read by | Rotation |
|---|---|---|---|
| `es-anthropic` | Claude key (dedicated workspace) | api, worker | 180 d, or on leak |
| `es-voyage` | Voyage key (dedicated project) | api, worker | 180 d, or on leak |
| `es-github-oauth` | OAuth client id and secret (C6) | api | on leak |
| `es-app-keys` | console session-signing key; the Monitor webhook master key (C1, C5) | api, worker | session key 90 d; master only with a `secret_version` bump |
| `es-db` | `es_owner`, `es_api` and `es_worker` passwords | db, migrate, api, worker | on leak |
| `es-origin-tls` | Origin CA certificate and key; the pull-auth CA certificate | proxy | before expiry |

- **Delivery:** `es-secrets.service` runs on the host at boot and on reload. It reads `latest` as `es-vm@`, which can
  access these six secrets only. It writes them to `/run/es/secrets/` (tmpfs, mode 0400), and Compose mounts them as
  file secrets.
- **Never:** in environment variables (`docker inspect` shows them), images, the repository, CI, logs or Pulumi state.
- **Offline:** the pull-auth CA's private key stays with the operator.
- **Cost:** $0.36 a month, if Episteme already uses the 6 free versions (F10).

**Alternatives rejected:**
- *A `.env` file on disk:* it would persist in snapshots.
- *Metadata environment variables:* readable by any metadata client.
- *One bundled secret:* rotating each credential separately is worth $0.30.

**Why:** K13, B2 D9, F10.
**Revisit when:** a second VM needs the same secrets.

### D10 — Build and deploy path

**Decision:**
- **CI, every push:** lint, unit and contract tests, and Postgres in a service container, all with no cloud credentials
  (T7). Then build the `app` and `db` images.
- **CI, on `main`:** push both images by digest to `us-central1-docker.pkg.dev/<project>/es/`.
  - Identity: `es-ci@`, via direct Workload Identity Federation with the condition
    `assertion.repository == '<owner>/episteme-search'`.
  - It holds `artifactregistry.writer` on that repository only.
  - Retention: keep the 10 newest digests; delete untagged images after 30 days.
- **The deploy job** runs in GitHub Environment `production`, which needs the operator's approval.
  - Identity: `es-deployer@`, via the same federation, with the further condition `ref == 'refs/heads/main'`.
  - A custom role lets it create, list and delete snapshots, and write `gs://<project>-es-control/releases/desired.json`.
  - Steps:
    1. If the release adds migrations, snapshot `es-data` as `predeploy-<sha>` and delete `predeploy-*` older than
       11 days.
    2. Write `desired.json` = `{app_digest, db_digest, git_sha, migrations[], created_at}`.
- **The converge agent** (`es-converge.timer`, every 30 s on the VM) acts when `desired.json` differs from
  `applied.json`:
  1. Refuse any digest outside the project's `es/` repository.
  2. Pull by digest.
  3. If `db_digest` changed, recreate `db`. Caddy holds requests for up to 30 s.
  4. Run `migrate`: migrations, then the restore gate (C1 D15).
  5. Start the idle colour (`api_blue` or `api_green`). Wait up to 180 s for its `/healthz` to report the new digest
     with the gate open.
  6. Stop the old colour with a 95 s grace. Caddy's health checks move new requests across, and dial failures are
     retried.
  7. Restart `worker`. Its jobs are fenced (C1 D11).
  8. Run the edge probe (REQ-D1-16).
  9. Write `applied.json` and log `deploy.applied`.

  If step 5 or 8 fails, the agent re-applies the previous digests, logs `deploy.rolled_back`, and alerts.
- **Rollback:** a `workflow_dispatch` writes any of the last five applied digests.
- **Migrations: expand, then contract.**
  - A release's migrations must work with the previous release's code.
  - A destructive statement needs a `-- contract-after: <release>` header naming a release already applied. That covers
    `DROP`, `RENAME`, `ALTER … TYPE`, and `SET NOT NULL` on existing data.
  - A CI lint enforces this.
- **Amends REQ-C1-01:** `api` becomes two colour services from one image.

**Alternatives rejected:**
- *CI deploying over IAP SSH:* gives CI root on the VM. The pull model gives it one object to write.
- *Recreating a single `api`:* requests fail for the whole drain, up to 95 s.
- *GitHub Container Registry:* puts a GitHub token on the VM.
- *Cloud Build:* a second CI.
- *Auto-update from `latest`:* no approval and no digest.

**Why:** C1 D1, K11, T7, F10, F13.
**Revisit when:** there are more than about 10 deploys a day, or a second VM.

### D11 — Backups and restore

**Decision:**
- **Snapshots** (C1 D15), on schedule `es-data-4h`:
  - every 4 h from 00:00 UTC, which confirms C1's interval;
  - `--max-retention-days 11`; with the **3-day recycle bin** that makes at most 14 days (B2 D11, F8);
  - stored in `us-central1`;
  - `--on-source-disk-delete apply-retention-policy`.
- **Bucket `<project>-es-backup`:**
  - `us-central1`, Standard class, uniform access, public-access prevention on;
  - **soft delete 0** (F10), versioning off;
  - lifecycle delete at **13 days**, a day of margin because lifecycle runs asynchronously (this amends C1 D15's 15 days).
  - **`journal/`** holds C1 D15's mirror.
  - **`userstate/`** holds a **nightly `pg_dump -Fc`** of the non-corpus tables: `accounts`, `api_keys`, `monitors`,
    `suppressions`, `audit_log`, `outlets`, `outlet_registry_versions`, `policy_config`, `banned_identities`,
    `spend_budgets`, `spend_calls`, `usage_daily`, `ingest_files`, `source_cursors` and `schema_migrations`.
  - `es-vm@` has only `storage.objectCreator` there: it cannot delete or overwrite.
- **Cold path**, used if both the disk and the snapshots are lost:
  1. Restore `userstate/`.
  2. The gate replays `journal/`.
  3. The worker re-ingests the 90-day window under the same ids (C1 D5).

  This costs about a day of CPU and about 800 M Voyage tokens (roughly $16 at list price).
- **Targets:**

  | Path | RPO | RTO |
  |---|---|---|
  | Restore on the same VM | corpus ≤ 4 h (re-derivable); user state ≤ 1 min; suppressions and revocations 0 | ≤ 1 h |
  | Rebuild the VM from IaC + a snapshot | same | ≤ 3 h |
  | Cold path | same | search back in ≤ 6 h; the window refills in about 2 days |

- **Monthly restore drill** on a throwaway VM (RB-5), about $0.10 each.

**Alternatives rejected:**
- *Cross-project copies:* a second copy of data that carries query text.
- *A locked retention policy:* irreversible.
- *Multi-regional snapshots:* "for higher availability at a higher cost", which nothing here needs.

**Why:** C1 D15, B2 D11, REQ-B2-32, REQ-A3-27, F8, F10.
**Revisit when:** a drill takes more than 1 h, or the operator wants point-in-time recovery (pgBackRest, C1).

### D12 — Logs

**Decision:**
- **The path:** every container uses Docker's **`journald`** driver (this amends C1 D1's `local` driver, which the Ops
  Agent cannot read).
  - journald keeps at most 2 GB or 7 days.
  - The Ops Agent (`systemd_journald` + `parse_json`) ships to `_Default`, with retention set explicitly to **30 days**
    (Q-28, F9).
- **No sinks:** nothing goes to BigQuery, exports or vendors (B2 D9).
- **One request log per call**, written by the app:
  - `request_id`, `account_id`, `key_id`, `endpoint_id`, `status`, `latency_ms`, `units`;
  - `client_ip`, from `CF-Connecting-IP`, trusted only from Cloudflare's ranges;
  - `surface`, `api_version`;
  - `q` (the query text) on search and Ask only. This is the only store of query text, as Q-28 allows.
- **Caddy access logs:** off, so URLs carrying `q` are not logged twice.
- **Never logged:** body text, keys, tokens, prompt text, SQL parameters (C1 D2). B2's canary test scans journald.
- **Exclusions:** debug lines are dropped. While `gcp-budget.json` reads ≥ 1.0, 2xx request logs are sampled at 10 %;
  5xx responses and errors are always kept.
- **Volume:** about 0.6 GiB a month at 20,000 calls a day, inside the free 50 GiB.

**Why:** Q-28, B2 D9 and D11, C1 D14, F9, F14.
**Revisit when:** ingestion passes 25 GiB a month.

### D13 — Monitoring, uptime and alerts

**Decision:**
- **Metrics:**
  - Free hypervisor metrics: CPU, disk I/O and network.
  - Ops Agent: memory, disk usage and swap only. `exclude_metrics` drops `processes/*`, `interface/*`, `network/*`,
    `cpu/*` and the disk I/O series. That leaves about 15 series: about 5 MiB a month, at most $1.30 (F9).
- **Uptime check:**
  - `GET https://search.episteme.live/healthz` through the edge, every 60 s from 3 regions, expecting
    `"status":"ok"`. That is about 131,000 executions a month, free.
  - `/healthz` returns 200 only with the gate open and Postgres reachable.
  - It reports the release digest, the worker heartbeat age and the ingest lag, and no secret.
- **The ops check** is a worker job every 60 s. It writes one `ops.alert` line per breached check, rate-limited per
  check:

  | Check | Threshold |
  |---|---|
  | Data disk / boot disk | ≥ 70 % / ≥ 80 % (REQ-C1-29) |
  | Hot set | > 4 GB (REQ-C1-29) |
  | Ingest stall | no CC-NEWS file applied for 6 h (files arrive about every 2 h, 01_A1 F1) |
  | Journal mirror lag | > 5 min |
  | Latest snapshot / nightly dump | older than 6 h / 26 h (`compute.snapshots.list` through a custom role) |
  | `llm_month`, `voyage_month` | ≥ 80 % and 100 % |
  | `/v1` 5xx rate | > 2 % over 10 min |
  | Gate closed; worker heartbeat | > 5 min; > 3 min |
  | Origin certificate; DMCA designation; domain registration | < 30 days; < 60 days; < 60 days |
  | GCP budget ratio | ≥ 1.0 |

- **Alert policies:**

  | # | Policy | Condition | Charge from 2027-09 |
  |---|---|---|---|
  | A1 | Uptime | fails from ≥ 2 regions for 3 min | free |
  | A2 | Health | log match on `ops.alert`, `deploy.rolled_back` or `capper.stopped`; at most one notification per 5 min | $0.35 |
  | A3 | CPU | > 90 % for 30 min | $0.35 |
  | A4 | Memory | > 90 % for 10 min | $0.35 |
  | A5 | Disk | ≥ 85 % (backstop if the ops check stalls) | $0.35 |

- **Channels:** email to the operator's role address, and the Cloud Monitoring mobile app. The address lives in
  configuration outside the repository (K13).

**Alternatives rejected:**
- *A custom metric per check:* billed series. A log match keeps the thresholds in tested code.
- *An APM vendor:* B2 D9 forbids it.
- *Synthetic monitors:* $1.20 per 1,000 runs.

**Why:** K11, F9, F14, REQ-C1-29.
**Revisit when:** a paging rota exists, or alerts exceed about 2 a week.

### D14 — Upgrades

**Decision:**

| Layer | How | When | Downtime |
|---|---|---|---|
| Debian security updates | `unattended-upgrades` from the security origin; `Automatic-Reboot` at **Sunday 09:00 UTC** | daily; reboot weekly if needed | 1–2 min |
| Docker, containerd | packages held; upgraded by RB-10 | monthly | about 1 min |
| Debian major release | new boot disk from the new image family, re-attaching `es-data` and the IP (IaC) | when stable and supported by the Ops Agent | about 15 min |
| `app` image | weekly Dependabot PRs (base image digest, Python pins); a normal deploy | weekly | none |
| `db` image | weekly rebuild `FROM` the pinned pgvector digest: `apt-mark hold postgresql-18 postgresql-18-pgvector`, then `apt-get upgrade` (F16) | weekly | 10–30 s (Caddy holds requests) |
| Postgres minor | bump the tag digest; deploy | within 14 days of a release | same |
| pgvector | image bump, then `ALTER EXTENSION vector UPDATE` in a migration; rebuild HNSW only if the release notes say so | per release | — |
| **Postgres major** | **RB-9**, `pg_upgrade --link` (F15) | after C1 D2's trigger | **< 5 min expected** |

**Alternatives rejected:**
- *Dump-and-restore majors:* HNSW rebuilds take hours (C1 D15).
- *Logical replication:* a second Postgres on 8 GB.
- *Auto-upgrading Docker:* restarts at random times.

**Why:** F15, F16, C1 D2, K11.
**Revisit when:** an advisory needs a reboot outside the window (RB-10).

## Cost lines for D2 (GCP and edge, USD per month)

| Line | Expected | High (free tiers shared with Episteme used up) | Evidence |
|---|---|---|---|
| e2-standard-2 on demand | 48.92 | 48.92 | documented (F6) |
| Boot 20 GB + data 50 GB pd-balanced | 7.00 | 7.00 | documented (F8) |
| Static IPv4 in use | 3.65 | 3.65 | documented (F8) |
| Snapshots, about 50 GiB (16 GiB base + 14 days × about 2 GiB of changed blocks) | 2.50 | 3.50 | derived; churn **assumed** |
| Backup and control buckets (< 2 GiB; about 45k Class A operations) | 0.30 | 0.30 | derived (F10) |
| Artifact Registry (about 1.5 GiB) | 0.10 | 0.15 | derived (F10) |
| Secret Manager (6 versions) | 0.00 | 0.36 | documented (F10) |
| Logging (under 50 GiB per project) | 0.00 | 0.00 | documented (F9) |
| Monitoring metrics (about 5 MiB) | 0.00 | 1.30 | derived (F9) |
| Alert policies (4 charged references, from 2027-09-01) | 0.00 | 1.40 | documented (F9) |
| Standard-tier egress (about 5–20 GiB) | 0.00 | 1.70 | derived (F8) |
| Capper function and Pub/Sub | 0.00 | 0.05 | **assumed** (free tiers not read) |
| Cloudflare Free | 0.00 | 0.00 | documented |
| **Total, on demand** | **62.47** | **68.23** | |
| With the 1-year resource CUD | 44.37 | 50.13 | F7 |
| While stopped by the capper | ≈ 16.8 | | F8 |

Outside GCP:
- the DMCA designation, $6 every 3 years (B2 F2);
- GitHub Actions, within the included $12 (F13);
- a cold-path re-embed, about $16 once (D11).

## Operations runbook

Each entry becomes a checklist in `ops/runbook/` (E1 places it). The operator is the only responder.

| Id | Trigger | Steps |
|---|---|---|
| **RB-1 Deploy** | merged change | 1. Approve `production`. 2. Wait for `deploy.applied` (≤ 5 min). 3. Check the edge probe. On `deploy.rolled_back`, read the converge log and fix forward; never re-push the same digest. |
| **RB-2 Roll back** | bad release | 1. Run the `rollback` dispatch with the previous digest. 2. If a migration damaged data: turn the maintenance switch on (503 with `Retry-After`), stop the stack, swap `es-data` for a disk made from `predeploy-<sha>` (RB-4 steps 2–4), deploy the previous digest, verify the journal replay. |
| **RB-3 Incident triage** | A1–A5, or a user report | 1. Acknowledge. 2. Check `/healthz` through the edge and on the VM (IAP SSH, `curl localhost`). 3. Read errors from the last 30 min in Logs Explorer. 4. Classify: edge (52x), VM (CPU, memory, disk), database (gate, connections), or vendor (search falls back to lexical-only and says so, A3 F7). 5. For abuse: WAF rules 3–5 on the IPs or ASN, and ban the account (C6). 6. Write an incident note: time, cause, fix, follow-up. |
| **RB-4 Restore on the same VM** | data-disk loss or corruption | 1. Stop the stack. 2. Create a disk from the newest good snapshot. 3. Swap it in as `es-data`; keep the old disk ≤ 14 days for forensics. 4. Start; the gate replays the journal and re-applies suppressions and the retention cut (C1 D15). 5. Verify: a known suppression gives 404, a revoked test key gives 401, and `read_model_watermark` has not dropped. 6. Reconcile the month's Claude spend with Anthropic's usage page. |
| **RB-5 Restore drill** (monthly) | schedule | 1. Latest snapshot → disk `es-drill-data`. 2. A throwaway `es-drill` VM with no external IP and `ES_MODE=drill`, which disables the worker and every vendor and webhook client. 3. Time the gate; run RB-4 step 5. 4. Delete the VM and the disk. 5. Record the duration and result (REQ-C1-19). Quarterly, also drill the cold path: `userstate/` plus a one-day CC-NEWS re-ingest. |
| **RB-6 Key leak** | a secret exposed | **Anthropic or Voyage key:** revoke at the vendor first; add a new version; `systemctl reload es-secrets`; restart api and worker; disable the old version; check vendor usage. **GitHub OAuth secret:** regenerate, same path. **`es-app-keys`:** a new session key signs everyone out; the webhook master needs a `secret_version` bump (C5) and a dashboard notice. **`es-db`:** `ALTER ROLE … PASSWORD`, a new version, restart. **Origin key:** revoke in Cloudflare (Full strict fails until replaced), issue a new one, update `es-origin-tls`. **A user's `esk_` key:** revoke in the console (immediate). **A GCP identity:** disable the service account, read the `_Required` audit logs, rotate whatever it could read. |
| **RB-7 Budget exhaustion** | `llm_month` 100 %, Anthropic 400, or `capper.stopped` | **LLM:** generation already returns 503 `llm-budget-exhausted`. Check the top accounts in `usage_daily`; tighten quotas or ban abusers. Raising the cap is an operator call against K6; it resets at 00:00 UTC on the 1st. **GCP stop:** find the line in billing reports (egress, logging, unexpected resources), remove the cause, `gcloud compute instances start`, verify `/healthz`, record it. Never automate the restart. |
| **RB-8 Capacity** | disk ≥ 70 %, hot set > 4 GB, CPU | **Disk:** `gcloud compute disks resize`, then `resize2fs` online. **Hot set:** C2's shrink options, or e2-highmem-2 (stop, `set-machine-type`, start; about 3 min). **CPU:** t2d-standard-2, the same way. |
| **RB-9 Postgres major** | C1 D2's trigger | 1. Build the N+1 `db` image; mount the N binaries as in F15. 2. Rehearse on a drill VM: F15's two queries plus a D3 golden-set run. 3. Live: maintenance on, stop api and worker, take a `predeploy` snapshot, stop db cleanly. 4. In a one-shot container: `initdb` with the same locale and checksums, `pg_upgrade --check`, then `--link`. 5. Start N+1, run `vacuumdb --analyze-in-stages --missing-stats-only`, compare the queries. 6. Deploy the new `db` digest; maintenance off. 7. Rollback before reopening = restore the snapshot; after reopening, fix forward. 8. Delete the old cluster after 7 days. |
| **RB-10 OS and Docker** | monthly, or an advisory | 1. Unhold, upgrade and re-hold `docker-ce` and `containerd.io`. 2. Reboot in the Sunday window (or now, if critical). 3. Verify `/healthz` and the probe. |
| **RB-11 DNS and edge** | zone move, certificate expiry, IP-range PR | Zone move: as in D6. Certificate renewal: issue it, add a secret version, reload the proxy, probe. Range PR: review, `pulumi up`, check the firewall. |
| **RB-12 Takedown** | `/legal` intake (B2 D7) | 1. Acknowledge within 2 business days. 2. Check §512(c)(3)(A); if incomplete, mark it `needs_info`. 3. Apply the suppression with the admin command within 1 business day of a valid notice; the mirror is synchronous (C1 D13). 4. Verify within 60 s: 404, absent from search and similar, summary gone. 5. The purge clears body, vectors and summary within 24 h; snapshots age out within 14 days; restores re-apply suppressions first. 6. Keep the record for 3 years (B2 D11). Repeat infringers are terminated (B2 D7). |

## Human prerequisites

These cannot be delegated to agents:
- HP-1 to HP-7 block the first deploy;
- HP-8 blocks the first Voyage call;
- HP-9 and HP-14 block public launch.

| # | Prerequisite | When | Ref |
|---|---|---|---|
| HP-1 | **Renew `episteme.live`**, with auto-renew on | **before 2027-01-07** | F1; Episteme-r2 PRM-N1 |
| HP-2 | Decide the DNS host (OQ-1). For option A: a Cloudflare account and zone, then switch the nameservers. | before the M4 deploy | D6 |
| HP-3 | Add `search.episteme.live` (proxied) once the origin answers | M4 | D6 |
| HP-4 | Create the project on Episteme's billing account, hold budget rights, run `pulumi up` | M4 | D1, Q-25 |
| HP-5 | Issue the Origin CA certificate into `es-origin-tls` | M4 | D7 |
| HP-6 | Generate the pull-auth CA offline; upload the leaf | M4 | D7 |
| HP-7 | Add the secret versions: an Anthropic key from a dedicated workspace with its spend limit; a Voyage key from a dedicated project with TPM and RPM limits; the GitHub OAuth app (no scopes, Q-38; callback path per C6); `es-app-keys`; `es-db` | M4 | D2, D9 |
| HP-8 | **Voyage: a payment method on file, and *Help Improve Voyage AI Models* off and dated, before any Voyage call** | before the first Voyage call | Q-41, B2 F9, REQ-B2-26 |
| HP-9 | **Episteme's legal entity and the DMCA designated agent**, with alternate names `search.episteme.live` and `episteme-search`. The date goes in config; the street address stays out of the repository. | before launch | Q-39, B2 D8 |
| HP-10 | GitHub: the repository owner; the `production` environment with the operator as reviewer; an Actions budget if CI exceeds $12 | M0, M4 | F13 |
| HP-11 | The alert role address and the Cloud Monitoring app | M4 | D13 |
| HP-12 | Q-26, at deploy and at deploy + 60 days | M4 | D4 |
| HP-13 | Episteme's agreement to the zone move (option A), or a second domain (option B) | with HP-2 | D6 |
| HP-14 | Publish `/legal` and a privacy policy naming GCP, Cloudflare, Anthropic, Voyage and GitHub | before launch | B2 D8, D12 |

## Fold items settled

| Item | Resolution |
|---|---|
| Edge timeouts (wave-1 fold; B1 open question 11) | The 125 s read timeout leaves 35 s above the 90 s Ask deadline. SSE sends its first event at once and a keep-alive at least every 15 s. The deadline is capped at 100 s. No progress stream is needed (D8). |
| C1 open question 5 | Snapshots every 4 h confirmed, kept 11 + 3 days (D11). Origin pulls: zone-level if Free offers it, else global (D7). Timeouts: as above. |
| C1 D1, "ships logs to Cloud Logging" | journald driver + Ops Agent; amends C1's `local` driver (D12). |
| C1, "D1 owns deploy wiring and secrets" | D9 and D10. `api` becomes `api_blue`/`api_green` (amends REQ-C1-01). |
| C1 D15's 15-day journal lifecycle vs B2's 14-day bound | 13 days, with soft delete off (D11). |
| REQ-B2-27's egress allow-list "on the VM" | Moved into the application's pinned clients: customer webhooks make a list on the VM impossible (D5). |
| Q-39, DMCA agent | HP-9, plus the expiry check (D13). |

## Open questions

1. **(operator)** Where should `episteme.live` DNS live, so that Cloudflare Free can proxy `search.episteme.live`?
   - A: move the whole zone to Cloudflare, with only `search` proxied. This is the working default, but it changes
     Episteme's DNS host and its cutover plan.
   - B: Cloudflare for SaaS from a second domain.
   - C: no proxy, which overrides Q-24.
2. **(operator, time-critical)** `episteme.live` expires on 2027-01-07. Confirm auto-renew now (HP-1).
3. **(operator)** Q-26: the recommendation is on demand for 60 days, then a 1-year E2 resource CUD ($30.82 a month,
   $369.82 liability). D4 lists the other options.
4. **(operator)** Should the capper **stop the VM** at 120 % of the GCP budget, with a manual restart, rather than only
   alert? The working default is yes.
5. **(operator)** Which GitHub account or organisation owns the repository and the OAuth app, and which role address
   receives alerts? Both answers go in configuration outside the repository.
6. Are zone-level origin pulls available on Free? Verify at HP-6; the fallback is global.
7. For the synthesis:
   - amend REQ-C1-01, C1 D1's log driver and C1 D15's lifecycle;
   - reword REQ-B2-27 as an application-level allow-list;
   - REQ-B2-11 (no Voyage call for `deny` documents) is superseded by Q-35.
8. If C4's Ask p99 exceeds 80 s, C4 lowers the deadline. D8's bound of 100 s holds either way.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-D1-01 | MUST | spec | A Pulumi (Python) program in `ops/infra/` declares D1–D13's GCP resources. Its state is in a project bucket. No secret values in code or state. CI only tests it. | Mock tests assert the resources, firewall sources, IAM bindings and budget thresholds; a grep finds no credential. |
| REQ-D1-02 | MUST | M4 | Project budget at D2's GCP amount: thresholds 0.5, 0.8 and 1.0 actual plus 1.0 forecast, publishing to `es-budget-topic`. | IaC test. |
| REQ-D1-03 | MUST | M4 | `es-capper` acts on the current month only. At 1.0 it writes `control/gcp-budget.json`; at 1.2 it stops `es-vm`. It is idempotent, never touches billing, and holds a least-privilege role. | Unit tests over sample messages: below, at and over each threshold; a stale month; a duplicate. The role has no `billing.*` and no `instances.delete`. |
| REQ-D1-04 | MUST | M3 | Anthropic's 400 "specified … usage limits" and 429 `enforced_spend_limit_reached` map to `llm-budget-exhausted`, with no retry. | Fake-client fixtures give a 503 after exactly one call. |
| REQ-D1-05 | MUST | M4 | The VM per D3: e2-standard-2, `debian-13`, Shielded VM, OS Login, project SSH keys blocked; 20 + 50 GB pd-balanced; data disk at `/srv`. | IaC test, plus a post-provision check script. |
| REQ-D1-06 | MUST | M4 | Ingress is 443 from Cloudflare's IPv4 ranges only and 22 from `35.235.240.0/20` only, in a custom VPC. | IaC test; a probe of the origin on 443 from outside Cloudflare times out. |
| REQ-D1-07 | SHOULD | M4 | A weekly CI job diffs Cloudflare's ranges and opens a PR on change. | A test with a changed fixture opens a PR. |
| REQ-D1-08 | MUST | M4 | Containers cannot reach the metadata server; the host can. | `curl 169.254.169.254` fails from a container and succeeds on the host. |
| REQ-D1-09 | MUST | M3 | Outbound clients are host-pinned (D5). Only the Anthropic and Voyage clients carry document or query text. Webhooks go only through C5's guarded client. | A test lists the clients and their hosts; a canary body never reaches the webhook client. |
| REQ-D1-10 | MUST | M4 | `search.episteme.live` resolves only through the proxy, and the origin IP is in no public record. | `dig` returns Cloudflare addresses; the edge certificate is Cloudflare's. |
| REQ-D1-11 | MUST | M4 | Full (strict), with an Origin CA certificate for this host only. Caddy requires the origin-pull client certificate (zone-level if available) and aborts other Host or SNI values. | Origin probes without the client certificate, or with a wrong SNI, are refused; the edge returns 200. |
| REQ-D1-12 | MUST | M4 | D7's edge settings: Bot Fight Mode off; integrity check skipped on API paths; HTTP on `/v1` blocked; one rate-limiting rule. | Edge probe: `http://…/v1/versions` gives 403; a request without a User-Agent is not challenged; 60 requests in 10 s trip the rule. |
| REQ-D1-13 | MUST | M3 | Ask (JSON and MCP) has a total deadline ≤ 100 s, validated at startup. SSE sends headers and `turn` at once, keep-alives ≤ 15 s apart, and `no-store, no-transform`. | A config test rejects 101. An SSE test with a slow fake model sees the first event within 1 s and no gap over 15 s. |
| REQ-D1-14 | MUST | M4 | Caddy: idle timeout ≥ 905 s; no proxy read or write timeout under 130 s; `flush_interval` unset; `lb_try_duration 30s` with health checks over both colours. | Caddyfile lint test. |
| REQ-D1-15 | MUST | M4 | D9's six secrets, in tmpfs as Compose file secrets. None in env vars, images, the repository, CI or logs. | `docker inspect` shows no secret in `Env`; the image scan and the canary-secret log test pass. |
| REQ-D1-16 | MUST | M4 | The post-deploy edge probe: `/healthz` reports the digest, and an ops-token stream probe runs 100 s through Cloudflare with no gap over 15 s and no 524. | The converge agent runs it; a failure rolls back and raises `ops.alert`. |
| REQ-D1-17 | MUST | M4 | CI reaches GCP only by Workload Identity Federation with attribute conditions (the repository; `main` for the deployer). No service-account key exists. | An IAM test finds zero user-managed keys; a fork cannot get a token. |
| REQ-D1-18 | MUST | M4 | Images deploy by digest from the project's `es` repository, which keeps 10. | The agent refuses a tag or a foreign registry; IaC test of the cleanup policy. |
| REQ-D1-19 | MUST | M4 | Deploys per D10: an approved pointer; then pull, migrate, start the idle colour, switch, smoke-test, and roll back on failure. A pre-deploy snapshot when migrations are added. | A local Compose integration test: a good release switches with zero failed requests under load; a failing one rolls back. |
| REQ-D1-20 | MUST | M1 | Migrations expand then contract: destructive statements need a `contract-after` header. | The CI lint fails an unannotated `DROP COLUMN`. |
| REQ-D1-21 | MUST | M4 | Snapshots: every 4 h, 11 days, regional, `apply-retention-policy`. Backup bucket: 13-day lifecycle, soft delete 0, public-access prevention, `es-vm@` as `objectCreator` only. | IaC test; a live check that the oldest snapshot is ≤ 14 days old, recycle bin included. |
| REQ-D1-22 | MUST | M4 | A nightly `pg_dump -Fc` of D11's user-state tables goes to `userstate/`. The cold path restores it with journal replay. | A local drill: dump, restore into an empty database, replay; the user-state rows match. |
| REQ-D1-23 | MUST | M4 | A monthly drill (RB-5) runs with `ES_MODE=drill`, which disables every vendor and webhook call, and records its result and duration. | A config test that drill mode refuses outbound calls; a drill record each month. |
| REQ-D1-24 | MUST | M4 | Logs go journald → Ops Agent → `_Default`, kept 30 days. No sinks; Caddy access logs off; one request log per call with D12's fields; query text only there. | IaC test; B2's canary over journald; one search writes exactly one request line. |
| REQ-D1-25 | MUST | M4 | Ops Agent metrics are limited to memory, disk usage and swap. | Agent configuration test. |
| REQ-D1-26 | MUST | M4 | An uptime check on `/healthz` through the edge (60 s, 3 regions). `/healthz` returns 200 only with the gate open and Postgres reachable, and exposes no secret. | Unit tests for each health state; IaC test. |
| REQ-D1-27 | MUST | M4 | The ops check implements D13's table, and alert policies A1–A5 exist. | A fixture test per check; IaC test of the policies. |
| REQ-D1-28 | MUST | M4 | Unattended security upgrades with the Sunday reboot window; Docker held; the stack recovers unattended after a reboot. | An apt configuration check; a drill reboot returns `/healthz` to 200. |
| REQ-D1-29 | SHOULD | M4 | Weekly `app` and `db` rebuilds through Dependabot, with the PostgreSQL and pgvector packages held in `db`. | A test build shows `postgresql-18` unchanged and the OS packages upgraded. |
| REQ-D1-30 | MUST | spec | Postgres majors follow RB-9: `pg_upgrade --link`, a rehearsal, a pre-upgrade snapshot and a query comparison. | A rehearsal record in which F15's queries match. |
| REQ-D1-31 | MUST | spec | RB-1 to RB-12 are in the repository, each with trigger, steps and verification. | A documentation test finds all 12 ids, each with a "Verify" step. |
| REQ-D1-32 | MUST | spec | HP-1 to HP-14 form the launch checklist. HP-1, HP-8 and HP-9 block launch; HP-8 also blocks the first Voyage call. | The checklist exists; the real Voyage client refuses to start without `voyage_optout_recorded_at` (REQ-B2-26). |
| REQ-D1-33 | SHOULD | M4 | The Anthropic workspace limit is `llm_month` + 10 %; Voyage has project TPM and RPM limits (D2). | The checklist records both; a config test checks `llm_month` ≤ the recorded limit. |
| REQ-D1-34 | MUST | spec | D2's worksheet carries these cost lines with their evidence classes, and the GCP budget amount equals its GCP line. | `assumptions.csv` rows cite 12_D1. |

## Register deltas

- **Glossary:** *capper*; *desired/applied release pointer*; *converge agent*; *API colour*; *ops check* and
  `ops.alert`; *cold path*; *edge probe*.
- **Sources:** the Cloudflare, GCP, Anthropic, MongoDB and GitHub pages cited in F1–F14 (read 2026-12-01); RDAP for
  `episteme.live`; Docker Hub tags.
- **Risks:**
  - *R-D1-1, zone move:* a mis-copied record breaks Episteme's mail, staging or apex.
  - *R-D1-2, domain lapse* on 2027-01-07.
  - *R-D1-3, budget lag:* the capper acts hours late.
  - *R-D1-4, project loss:* the snapshots and the bucket go with it, leaving only the cold path, and user state is lost.
  - *R-D1-5, shared free tiers:* Episteme uses up the per-billing-account allotments.
  - *R-D1-6, Cloudflare Free changes:* the 125 s timeout, rule counts, origin pulls.
  - *R-D1-7, origin certificate expiry:* Cloudflare sends no notice.
  - *R-D1-8, SSE buffering at the edge:* undocumented; REQ-D1-16 detects it.
