# M4c.10 live-acceptance record
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form: M4c.10 contract deliverable 1 ("One live-acceptance record (in `docs/build/readouts/` …): for each clause below,
the command or act, who ran it, `date -u`, the result and the sha256 of the captured output"). Each capture is a file
in `docs/build/reports/live/M4c.10/`. Its full sha256 is in that directory's `SHA256SUMS`, and the first 12 hex
characters are quoted here. Who ran every act: the orchestrator's headless M4c.10 worker
(`claude-code/claude-opus-5-5/headless`), using the operator's gcloud credentials and the operator's OS Login over IAP,
under the pre-authorization "Do all six (Recommended)" (GATE DECISIONS 2026-12-28T16:17:01Z). The one exception is
`live-checks.yml` run 52348009023, which ran on a GitHub-hosted runner for PR #85. The `Status:` line waits for the
operator's launch-checklist ticks (deliverable 5), which are the operator's own.
Captures are sanitised (K13, I-8): any address of the build machine or a client becomes `<client-address>`; the drill
VM's temporary address becomes `<drill-temp-address>`; the project id and number become `<project>`; the operator's
login becomes `<operator-login>`; the deployer's POSIX name becomes `<es-deployer login>`. Tokens are reduced to their
`azp` placeholder and expiry. No capture holds body text or query text (I-1, I-9).

## Criterion (verbatim)
Spec §11.2, row M4c.10: "Live acceptance after the first deploy: every \"on the VM\" clause of M4c.1 to M4c.6, the
first restore drill, the live capper test". The contract's goal: "Every acceptance clause that needs the deployed host is
run once and recorded with its evidence: the §11.1 clauses that close at this seam, this seam's own ids, the first
restore drill, the live capper test, and the spec's \"assumed until M4c.10\" items."

## Evidence (per item: source, `date -u` of the read, layer reached)
Deliverable 2, the §11.1 clauses:
- REQ-D1-03 / REQ-F3-06 (live capper test, mutation 2): met. Pre-state `m2-pre-1.txt` (b3fed6402209) 16:58:30Z and
  `m2-pre-2.txt` (121098def3fe) 16:52:09Z. Retarget `m2-retarget.txt` (f7569d4700e4) 17:18:24Z: `pulumi config set
  es-infra:capperInstance es-drill`; preview 1 update and 100 unchanged; `up --target` gave revision `es-capper-00002`.
  Publish `m2-publish.txt` (3dd0553cdd14) 17:19:41Z: a budget message with threshold 1.0 and cost 76.80 of 64.00.
  Then `m2-after.txt` (79c51b4c5432) 17:20:48Z and `m2-vm-fetch.txt` (4ff000d174f5) 17:20:55Z: `capper.written` ratio
  1.2, `capper.stopped` es-drill at 17:19:47Z, the control file at `{"month":"2026-12","ratio":1.2,…}`, es-drill
  `TERMINATED` at 17:20:41Z, es-vm `RUNNING`. Cut `m2-cut.txt` (111f1acf3ae6) 17:22:20Z: `variable_month` cap
  31000000 → 22930000 at 17:20:48Z and `ops.alert gcp-budget`. Return `m2-return.txt` (90620594f1d2) 17:22:31Z:
  `config rm` (the key was absent before), a targeted up to revision 00003, `ES_CAPPER_INSTANCE=es-vm`, and a full
  preview reading 101 unchanged — layer: live-executed.
- REQ-D1-05 (post-provision check): met with a finding. `post-provision-check.txt` (a08d56d2b779) 16:39:19Z: `sudo
  PYTHONPATH=/opt/es/host/lib es-post-provision-check` printed "post-provision: conforms to Part 09 §9.1", rc 0.
  Without `PYTHONPATH` it fails with `ModuleNotFoundError: es_host` (D-M4c.10-8) — layer: live-executed.
- REQ-D1-16 / REQ-F1-04 (probes): met. `probe.txt` (b2950bd3b07f) 16:41:19Z: `sudo es-probe`, 9 of 9 pass, check 2 on
  the production YE1 issuer. HUMAN-H18's staging and production probe runs are recorded in that readout's addendum
  (sha256 4cbb50549e5a…), and D-M4c.9d-1 holds the nine lines of each — layer: live-executed.
- REQ-D1-17 (federation negative cases, mutation 6): part met. `live-checks-run.txt` (49e53e5d283e) 17:31:53Z: run
  52348009023 (event `pull_request`, ref `refs/pull/85/merge`, workflow `live-checks.yml`) asked STS for both
  providers. Each answered `400 unauthorized_client: The given credential is rejected by the attribute condition`, so
  another workflow, another event and another ref got no token. Still owed: the cases on `main` after #85 merges, a
  fork's PR, and a `deploy.yml` run another workflow started (D-M4c.10-2) — layer: live-executed (part).
- REQ-D1-21 (oldest snapshot): met today. `bucket-snapshots.txt` (ac2f990c8fa8) 16:52:46Z: the oldest snapshot,
  recycle bin included, is 2026-12-24T08:08:59Z (4.4 days; the schedule began 2026-12-24, so nothing has aged out yet).
  The bucket has a 2-day lifecycle for hourly copies and 13 days for the rest, soft delete 0, public-access prevention
  enforced, `US-CENTRAL1`. Finding: `predeploy-597ee3b…` is stored in multi-region `us`, against the requirement's
  "regional" (D-M4c.10-9). The re-read after retention takes effect is D-M4c.10-4 — layer: live-executed.
- REQ-D1-23 / REQ-C1-19 (first RB-5 drill, mutation 1): FAILED. `m1-pre.txt` (ed75dcbeaa80) 17:11:35Z. Steps 1–2
  (`m1-step1-2.txt`, 6743223c4bbc) at 17:11:52Z: es-drill-data from `es-data-us-central1-a-20261228160859-…` and
  es-drill created at 17:12:27Z. Step 3 (`m1-step3.txt`, 64e33f179c74): `/etc/es/drill` written at 17:13:06Z, before
  the install. Steps 4–5 (`m1-step4.txt` 90f508a7b3aa, `m1-step4-5.txt` 146269cb5abc, `m1-release.txt`
  991f013f2049): release tarball sha256 efd5b0eb…5fcb, `install.sh` rc 0 (17:15:35–17:16:21Z), timers enabled and
  inactive. Step 6 (`m1-step6a.txt` ff15028cf996, `m1-step6b.txt` 0f257efc29cd): address removed, disk attached and
  mounted at 17:16:47Z. Step 7 (`m1-step7.txt` 6dfa4d18dc4e): `es-secrets` ok, `es-stack` failed, and `es-drill`
  printed `drill.result` `fail`, failed `db`, 0.381 s. Cause (`m1-step7-cause.txt` 34bdc110368d, `docker-auth-vm.txt`
  6ae2e2c708a2): the registry refused an unauthenticated pull of the `db` image by digest. es-vm holds its images only
  because `es-deploy` step 2 logs in and pulls; neither RB-5, `es-stack` nor `es-drill` logs in. Duration: setup
  17:11:52–17:16:47Z (about 5 min); restore and gate not reached; the gate's time is not measured. Step 9
  (`m1-step9.txt` 79dc533132e1): es-drill and its disk deleted at 17:24:06Z. No workaround was applied (a step outside
  RB-5 would void the pre-authorization) (D-M4c.10-1) — layer: live-executed (fail).
- REQ-D1-28 (the reboot, mutation 3): met. `m3-pre.txt` (6d48833d4a16) and `m3-pre-vm.txt` (94903080cef4) at
  17:24:14Z. `m3-reboot.txt` (d27e036da4d4): `sudo systemctl reboot` at 17:24:26Z; first non-200 at 17:24:58Z;
  `/healthz` 200 again at 17:26:12Z with the same release. `m3-post-vm.txt` (1a1210441f3e) 17:26:26Z: es-edge finished
  17:25:30Z, es-stack 17:25:51Z, both active; the `inet es_edge` table, the five sysctls and htb/fq_codel are loaded;
  mode open. The organic reboot by `es-reboot-window` on 2026-12-27 09:00:46Z kept the same order (`boot-history.txt`
  c8da5310d453, `boot-order-paths.txt` 420807dba79f) — layer: live-executed.
- REQ-F1-03 (serial after a deploy, a reload and a reboot): met. Serial `069D83A836066665D1549D49BF289C72D4C8` (YE1,
  notAfter 2027-03-26). Reload, mutation 4 (`m4-pre.txt` 0e3252a48876, `m4-caddy-reload.txt` f3fce3ab8cbb,
  `m4-post.txt` 9f8b96d9bf55, `m4-proxy-journal.txt` 97b4fda4caef), 16:53:54Z: a forced Caddy reload gave "load
  complete" and no new order; serial unchanged; `/healthz` 200. Reboot (`m3-post-serial.txt` 97eaa30e2a14) 17:26:22Z:
  serial unchanged. Deploy (`f103-deploy-serial.txt` a8633385facc) 17:26:51Z: the operator-started deploy
  `deploy.yml` 51993721234 applied at 2026-12-26T19:01:53Z and caused no order; the only later order is the
  deliberate production switch at 19:04:33Z (HUMAN-H18 item 5) — layer: live-executed.
- REQ-F1-05 / REQ-D1-06 (outside scan): met. `live-checks-run.txt` (49e53e5d283e): from a GitHub-hosted runner
  outside Google Cloud, `ops/outside_scan.py` found 443 open, 80 refused, 22 unanswered and udp 443 unanswered (4 of 4).
  The build machine's own scan (`outside-scan.txt` 8a7923f6cac3, 3 of 4, with 80 "open") is a vantage artefact.
  `vantage.txt` (b9ebc94cfb09) and `local-network.txt` (962ab3f35cd7) show a transparent relay answering 80 and 443 for
  any address, including TEST-NET-1 (ADR-086) — layer: live-executed.
- REQ-F1-06 (edge, mutation 5): three of four parts met. `m5-conn-block.txt` (b5bebab0bab9) 16:54:49Z: from es-vm's
  own address, 64 connections held and the 65th timed out (`d_conn` 0 → 9). `m5-block-unblock.txt` (ab2b6eb90559) and
  `m5-block-stream.txt` (2025875c9687): `es-edge block <drill-temp-address>/32 --reason …` at 17:13:50Z cut es-drill's
  open keep-alive stream; after `unblock` at 17:14:02Z a new connection succeeded at 17:14:03Z (`d_block` 33 → 45).
  `m5-ssh-during-shut.txt` (3b771c96f72c): SSH over IAP worked during `shut` and `block`. `metadata.txt`
  (afe7eb456bf1): a non-root login cannot read the metadata server. Not done: "every set full" (D-M4c.10-3) —
  layer: live-executed (part).
- REQ-F1-17 (bucket upload, `shut`): met. `m5-shut-upload.txt` (98f3195696a4): `shut` 17:09:51–17:10:10Z; the
  user-state upload ran at 17:10:06–08Z; `web_tx` stayed 41015573 and tc class 1:20 stayed 43160971, so only class
  1:10 grew. `m5-shut-client.txt` (c11d5f6836b5): in a second `shut` (17:10:49–17:11:20Z) a client got http 000 with
  curl rc 28 at 5 s, three times; 200 after `resume` — layer: live-executed.

Deliverable 3, this seam's ids:
- REQ-D1-08: met. `metadata.txt` (afe7eb456bf1) 16:41:46Z: host root reads metadata (200); a non-root login times out
  (curl rc 28); a container times out and still resolves `storage.googleapis.com` and `db` — layer: live-executed.
- REQ-D1-10 / REQ-F1-01: met. `dig.txt` (40dc3393ac3c) 16:46:29Z, `dig-vm.txt` (18c00ba648ab) and `dig-doh.txt`
  (5974480e9cdf) 17:27:10Z: recursive and authoritative (`ns-cloud-d4.googledomains.com`) answers give A
  35.208.92.177 (TTL 300), CAA `0 issue "letsencrypt.org"` and `0 issuewild ";"`, and no AAAA — layer: live-executed.
- REQ-F1-11: met. `tcpdump-80.txt` (fb9fe4639492) 16:50:38Z: each SYN to port 80 is answered by an RST within about
  0.1 ms. `port-80-vm.txt` (6106324b3083): curl to port 80 fails at connect in 0 ms. The outside scan above reports 80
  refused. `port-80.txt` (f287e556ea94) is the build machine's relay artefact — layer: live-executed.
- REQ-C1-19: not met. The first drill failed before restore (REQ-D1-23 above; D-M4c.10-1).

Deliverable 4, the "assumed until M4c.10" items:

| item | measured value | source |
|---|---|---|
| interface name | `ens4` | `sysctl-tc.txt` (10e4893fd1cb) |
| Docker DNAT keeps the client address | `client_ip` 35.208.92.177 for a call from es-vm to its public name; probe check 7 passes; an outside comparison was inconclusive (rotating NAT) | `dnat-client-ip.txt` (75774460c116), `probe.txt` |
| uptime SSL validation; A6 metric | `validateSsl: true` from 3 regions, `check_passed` all true over 2 h; `time_until_ssl_cert_expires` 88.05 days | `monitoring.txt` (31d683dab695) |
| `es-gcp-token` | `/run/es/gcp/token` written at boot; its `azp` is es-app@'s unique id (impersonation works); the metadata default is `es-vm-sa@` | `port53-token-sudo.txt` (6cbdc83f3e81) |
| port-53 exception; root-only metadata | the DOCKER-USER port-53 RETURN rules counted 0 packets in about 31 h (Docker's resolver does not use them); root 200, non-root rc 28 | `port53-token-sudo.txt`, `metadata.txt` |
| name condition on `predeploy-*` deletion | role `esVmSnapshotSweep` (`compute.snapshots.delete`) with `resource.name.startsWith("projects/<project>/global/snapshots/predeploy-")`; the sweep runs (deleted 0); the first real delete is due when `predeploy-597ee3b…` passes 11 days, about 2027-01-06 (D-M4c.10-4) | `predeploy-iam.txt` (fa69a1837cca), `bucket-snapshots.txt` |
| deployer's IAP and OS Login path; one sudo rule | `<es-deployer login> ALL=(root) NOPASSWD: /opt/es/host/bin/es-deploy`, the only rule; 0 user-managed keys; run 51993721234 imported a run key and ran steps 1–8 to `deploy.applied`; both images tagged `applied-6702bb8…` | `port53-token-sudo.txt`, `image-tags.txt` (7de50b574c00) |
| how long a deploy holds requests | migration release: `api` down 19:00:58.9–19:01:30.7Z (about 32 s, db recreate and migrate); step 5 api restart 19:01:30.9–19:01:49.1Z (about 18 s) against "about 10 s" (D-M4c.10-6) | `deploy-hold.txt` (d1cba2636d9a) |
| PostgreSQL settings and usable cache | 18.7; shared_buffers 2 GiB, effective_cache_size 5 GiB, work_mem 16 MiB, maintenance_work_mem 512 MiB, max_connections 50, wal_buffers 16 MiB, max_wal_size 2048 MB, random_page_cost 1.1; 7945 MiB RAM, 6455 MiB available, no swap; db 146 MiB, api 450 MiB; database 13 MB | `pg-settings.txt` (c96f18247745), `pg-memory.txt` (ede58ddc4303) |
| RTO figures against §9.10 | not measured: the drill failed at `db` before restore (D-M4c.10-1) | `m1-step7.txt` |

Other reads: `edge-state.txt` (dd9187c9f102; mode open, conntrack 117/131072); `logs.txt` (a520af25ce16; request lines
in `_Default` as `jsonPayload` at INFO; only the `_Required` and `_Default` sinks); `logs-routes.txt` (4bbe42889277;
no `/v1/search` line yet, since a search needs HUMAN-H11's key, D-M4c.3a-2); `cert-store.txt` (33dc31cebb94; the
staging certificate with notAfter 2027-02-28 is still in the store, D-M4c.10-5); `jobs-failed.txt` (af1ba9c3821a;
hourly `jobs-failed` from `ccnews_list` `ClientDisabledError`, and `dmca-designation` and `domain-registration` with
renewal dates unset, D-M4c.10-10 and D-M4c.3b-2).

<!-- agent-drafted:begin sha256=b892730982e4bb750622aeada7af2c23809dde8497029845e9ed558b0698a481 -->
Verdict per clause: met, live-executed: REQ-D1-03, D1-05, D1-16, D1-21 (today), D1-28, F1-03, F1-04, F1-05 (with
D1-06), F1-17, D1-08, D1-10, F1-01, F1-11. Part met: REQ-D1-17 (the PR-event cases; the main, fork and
workflow-started cases are D-M4c.10-2) and REQ-F1-06 ("every set full" is D-M4c.10-3). Failed: REQ-D1-23 and
REQ-C1-19 (the first drill failed at `db` on an unauthenticated registry pull, D-M4c.10-1), so the RTO figures stay
estimates. Because a clause failed, the chain stops for the operator: an insert (M4c.10a, `decompose-spec
mode=extend`) adds the registry login to the drill and rebuild paths, `--storage-location` to the predeploy snapshot
and the post-provision wrapper's path, and then re-runs the drill. Cost of the day's mutations: one e2-standard-2 for
about 12 minutes, a 20 GB disk and two function revisions, under $1. All six mutations were rolled back or left as
the runbook leaves them: es-drill and its disk deleted, the capper target back on es-vm (preview 101 unchanged), es-vm
rebooted and serving, the block expired and lifted, `shut` resumed. The December cut of `variable_month` (22930000)
stays to 2026-12-31, as the operator chose.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->
