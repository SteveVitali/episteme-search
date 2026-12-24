# HUMAN-H15 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H15: "find the zone's host, add the three records of Part 09 §9.3, note them in Episteme's DNS plan, accept the certificate authority's subscriber agreement" — HP-3, HP-F1-1; Q-98 — blocks "H18 (first proxy start); GATE-G3" — "before H18 (Q-98). The A record names the static address that H18's `pulumi up` creates, so unless the operator reserves the address earlier it is added within H18, after `pulumi up` and before the first proxy start".
Spec §9.3: "The operator adds three records to the zone that serves `episteme.live` (its host is found at HP-3), **before** the first proxy start, because issuance needs them. Nothing else in the zone changes."
Spec §9.13, launch checklist rows: HP-3 "find the zone's host; add §9.3's records; note them in Episteme's DNS plan" — H15 — "first proxy start (H18); launch"; HP-F1-1 "accept Let's Encrypt's subscriber agreement; Caddy agrees at first issuance" — H15 — "first proxy start".
Spec §9.15, open items: "Which host serves the zone (HP-3)" — resolved "before H18".
Marker `docs/tickets/70_HUMAN-H15__dns-records-and-ca-agreement.md`, exit criterion: "All four items ticked before the first proxy start."
- The host that serves the zone found (Part 09 §9.13 HP-3; the open item of Part 09 §9.15).
- The three records of Part 09 §9.3 added (the `search` A record and the two CAA records).
- The records noted in Episteme's DNS plan.
- The certificate authority's subscriber agreement accepted (Part 09 §9.13 HP-F1-1).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Trigger ("before HUMAN-H18's first proxy start"; manifest: "Depends on: none"): HUMAN-H12 answered on the schedule, "Go on to H15; H12 later (Recommended)" (GATE DECISIONS 2026-12-24T02:40:05Z), next → HUMAN-H15. HUMAN-H18 has not started. Read 2026-12-24T02:41:10Z. Layer: live (trigger met).
- All four items: GATE DECISIONS and RETURN PASS hold no H15 words or row; DEFERRALS holds no row that names H15. The marker's four boxes are unticked. Read 2026-12-24T02:41:10Z. Layer: none (pending).
- Item 1, the zone's host, as public DNS shows it (not a tick: which account holds the zone and who can edit it is the operator's to find): `dig +short episteme.live NS` answered `ns-cloud-d1` to `ns-cloud-d4.googledomains.com.`, and the SOA names `cloud-dns-hostmaster.google.com.`, the form of a Google Cloud DNS managed zone. The project that holds that zone was not read. Read 2026-12-24T02:42:18Z. Layer: live (public resolver only).
- Item 2, the records today: `dig +short` for `search.episteme.live` A, AAAA and CAA returned nothing, and `episteme.live` CAA returned nothing (so no apex CAA exists for `search`'s CAA to override, §9.3). Read 2026-12-24T02:42:18Z. Layer: live (public resolver only).
- Where the A record's value comes from: `ops/infra/es_infra/network.py` lines 44–47 (the external Standard-tier address `es-ip`, created by the program) and `ops/infra/es_infra/__init__.py` line 53 (`pulumi.export("address", ...)`, readable after `pulumi up` as `pulumi stack output address`). Read 2026-12-24T02:41:40Z. Layer: engineered (Pulumi mocks).
- What checks the records: `ops/vm/lib/es_host/probe.py` lines 10, 50, 133–139 (probe check 1: A is the static address only, no AAAA, CAA exactly §9.3's two records). `ops/runbook/RB-11.md` line 19 (a zone change re-adds the three records "in the zone's host (HUMAN-H15's provider)"). Read 2026-12-24T02:42:35Z. Layer: engineered.
- Item 4, the agreement: `ops/Caddyfile` lines 6–9, 38–45 (Let's Encrypt over TLS-ALPN-01 only, at the directory `ES_ACME_DIR` names; staging until the probe passes, then production); §9.3 "no account e-mail"; `ops/launch-checklist.md` line 34 (HP-F1-1 "open", unticked). Caddy agrees to the CA's terms when it first registers an account, so the operator's own acceptance is the record this item asks for. Read 2026-12-24T02:42:35Z. Layer: engineered.
- Item 3, Episteme's DNS plan: it lives outside this repository (in Episteme's own records), and this session did not read it. Read 2026-12-24T02:42:35Z. Layer: none.
- Launch checklist: `ops/launch-checklist.md` lines 19 and 34, HP-3 and HP-F1-1 "open", unticked. Read 2026-12-24T02:42:35Z. Layer: n-a.
- No change made: this session made no `gcloud`, `pulumi` or Cloud DNS call, edited no record, read no stack file and accepted no agreement. Its only outside reads are the public `dig` queries above. Read 2026-12-24T02:42:35Z. Layer: n-a.
- CI at the chain tip: `ci-boundary.sh --ticket M4c.9 --stack` read pass #80@ef95564 (images 51488500490; eval-replay 51488500533; test 51488500465). Read 2026-12-24T02:41:50Z. Layer: live.

<!-- agent-drafted:begin sha256=0646c16bdd7699077c85e2add76ebdfb6e209f7499d4b3bb9cdfad09d7eb6689 -->
What the operator does to pass this row (marker HUMAN-H15; spec §11.8 H15, §9.3, §9.13 HP-3 and HP-F1-1, §9.15; Q-98).
(1) Item 1, the zone's host. Public DNS shows `episteme.live` served by Google Cloud DNS name servers (`ns-cloud-d*.googledomains.com`). Find which project and login hold that managed zone, and confirm you can edit it. Report it as done, and name the provider if you want it recorded. RB-11's zone-change step depends on that answer.
(2) Item 2, the three records of §9.3. They go in that zone, and nothing else in the zone changes:
    `search` CAA 300 `0 issue "letsencrypt.org"`
    `search` CAA 300 `0 issuewild ";"`
    `search` A 300 <the static address of `es-vm`>
    Add no AAAA record (Q-61). The two CAA records do not depend on the address, so they can be added now. The A record's value is `es-ip`, which M4c.1's program creates at H18's `pulumi up` (read it with `pulumi stack output address`). Two ways fit Q-98, and you choose: (i) add the CAA records now, and add the A record within H18, after `pulumi up` and before the first proxy start. Item 2's box is ticked then. (ii) Reserve the address earlier, for example with a `pulumi up --target` of `es-ip` alone under your own login (the stack's required keys, including H12's `es-infra:alertEmail`, must be set first), and add all three records now. An address reserved outside the program would have to be imported into it. M4c.1 does not do that, so (ii) means the program's own `es-ip`. Probe check 1 later reads the records: A is the static address only, no AAAA, and CAA is exactly the two records. Report each record as added, provided: yes/no.
(3) Item 3. Note the three records in Episteme's DNS plan, in Episteme's own records. This repository holds nothing of that plan. Report it as done.
(4) Item 4, the CA's subscriber agreement. Read Let's Encrypt's current Subscriber Agreement and accept it in your own words. Caddy agrees to it when it first registers an ACME account, on the staging CA first and then on production. The account has no e-mail (§9.3). This acceptance must come before the first proxy start. Report it as done, with the agreement's version or date if you want that recorded.
The question at this boundary: (a) report the items now, in your words, and tick the marker's boxes as each is done (with (i) or (ii) for item 2). (b) Go on to HUMAN-H18 with H15 on RETURN PASS. That would not be a deferral, because H15's trigger is H18's first proxy start, which comes after `pulumi up`. But H18's own trigger needs HUMAN-H11, H12 and H15 ticked (manifest row HUMAN-H18), and H11 and H12 are still open, so the chain would stop at H18 for all three. Or (c) hold the chain here until H15 is done.
After the answer, the recorder copies your words to GATE DECISIONS, appends the Signature here (changing only the `Status:` line) and moves `nextTicket`. This draft proposes no answer and ticks no box. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->

## Signature   <!-- appended at signing; nothing above is edited or deleted -->

- 2026-12-24T02:48:36Z: schedule answer only — "Go on to H18; H15 later (Recommended)" (operator, received 2026-12-24T02:48:25Z, chat). Not a signature: no item is reported or ticked; Status stays PENDING; H15 stays owed before HUMAN-H18's first proxy start.
