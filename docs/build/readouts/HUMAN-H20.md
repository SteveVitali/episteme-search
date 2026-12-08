# HUMAN-H20 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Items 1 and 2 unblock M1.11. Item 3 is ticked after M1.11's measurement and before GATE-G1.
- The GCP project of H8 is created now, early (§11.8 H20).
- Leave to create one e2-standard-2 VM and its disk, and to delete them the same day, under the operator's own login (§11.8 H20; §11.4.6; Part 05 §5.12.2). About $2 to $4, once, at build time (§11.8).
- After M1.11's run: the VM and its disk deleted the same day they were created, recorded in the readout.

## Evidence (per item: source, `date -u` of the read, layer reached)
- Item 1 (project created) — no operator record in GATE DECISIONS or chat — read 2026-12-07T07:23:38Z — layer: none (pending)
- Item 2 (leave for the throwaway VM and its spend) — no operator record — read 2026-12-07T07:23:38Z — layer: none (pending)
- Item 3 (VM and disk deleted the same day) — not yet applicable (after M1.11) — read 2026-12-07T07:23:38Z — layer: none (pending)

<!-- agent-drafted:begin sha256=173d257f0fd661dde3fd10381a8a80620bd7aaddb69c1f8ed330d2287600ce73 -->
What the operator does, for M1.11 to run: (1) create the GCP project of H8 now, under the operator's own login (H20 owns the creation; H8 later adds Episteme's billing account and budget rights to the same project and creates no other); (2) give leave, in words, to create one e2-standard-2 VM and its disk in that project and to delete both the same day, accepting the one-time spend of about $2 to $4 (spec §11.8 H20; Part 05 §5.12.2; Q-78); (3) name the project id, so M1.11 can capture the instance and disk lists before creation. M1.11 also asks that the operator's login be active on the build machine for that run only, with no credential written to the repository, CI or the VM. Item 3 of the marker (VM and disk deleted the same day) is ticked after M1.11's run and before GATE-G1. No probe of any cloud account was made: no workflow holds a cloud credential before M4c (§11.4.6), and the leave in item 2 is a decision only the operator gives.
<!-- agent-drafted:end -->

## Signature
Item 1 evidence: operator-performed. The operator ran `gcloud projects create episteme-search-prod --name=episteme-search` and `gcloud billing projects link` under their own login, in chat; read back 2026-12-07T08:10:34Z: project `episteme-search-prod` ACTIVE, created 2026-12-07T08:10:06Z, billingEnabled true. Layer: live (read by the recording session; the billing account id is deliberately not recorded). This project is H8's too.
Operator decision (verbatim, received 2026-12-07T07:34:25Z via chat), item 1, answering which GCP project episteme-search uses: "New dedicated project (Recommended)"
Operator decision (verbatim, received 2026-12-07T07:34:25Z via chat), item 2, answering whether M1.11 may create one e2-standard-2 VM and its disk in that project with the operator's gcloud login on the build machine and delete both the same day (about $2 to $4, once): "Yes, approved"
GATE DECISIONS rows: 2026-12-07T07:34:25Z | H20 (items 1 and 2); 2026-12-07T08:10:34Z | H20 (item 1, project created)
Items 1 and 2 met 2026-12-07; M1.11 may run. Item 3 (the VM and its disk deleted the same day) stays open until M1.11 records the deletion here, before GATE-G1; Status stays PENDING until then.
Items 1 and 2 signed by: the operator, in the words above. Recorded 2026-12-07T08:12:16Z by claude-code/claude-opus-5-5/headless, which does not sign.

Item 3 evidence (recorded 2026-12-07T17:29:43Z by claude-code/claude-opus-5-5/headless, which does not sign): M1.11's live stage ran once under the leave of 2026-12-07T07:34:25Z, on the operator's words of 2026-12-07T16:02:47Z (GATE DECISIONS). One instance, `es-early-vm-2026-12-07` (e2-standard-2, us-central1-a), and its one 60 GB pd-balanced boot disk. Created: gcloud insert operation 2026-12-07T16:05:08.217Z, done 16:05:20.547Z; clock `created_at` 16:05:21Z. Deleted: gcloud delete operation (`--delete-disks=all`) 2026-12-07T17:27:05.897Z, done 17:27:30.423Z; clock `deleted_at` 17:27:31Z. Post-delete lists: the lifecycle's at 17:27:31Z and a read-only re-read at 17:29:10Z (`gcloud compute instances list`, `gcloud compute disks list`) show no instance and no disk in the project. Same UTC day. About 1 h 22 min; roughly $0.10 at list prices (an estimate, not a billing read). Record: `eval/results/early-vm-2026-12-07.json` (`deleted: true`); run ledger `docs/build/runs/M1.11.md`, "Return pass".
The measurement itself failed (pass 2 aborted; no report), so M1.11 needs a re-run, and a re-run means a second VM. The leave was for one VM, once, and it is spent. The marker's item 3 is left unticked: the orchestrator ticks it once the operator has ruled on a second VM, so that it covers every VM created under H20. This VM and its disk are gone. Status stays PENDING.

Item 3 evidence, the re-run (recorded 2026-12-08T01:27:29Z by claude-code/claude-opus-5-5/headless, which does not sign): M1.11a ran the second VM under H20 on the operator's pre-authorization of 2026-12-07T17:34:54Z ("Yes, up to two more", GATE DECISIONS). It was the first of the two allowed, and the second was not used. Instance `es-early-vm-2026-12-08` (e2-standard-2, us-central1-a) and its one 60 GB pd-balanced boot disk. Created: gcloud creationTimestamp 2026-12-08T00:00:55.992Z, clock `created_at` 00:01:06Z. Deleted with its disk: clock `deleted_at` 01:23:59Z. Post-delete lists: the lifecycle's (empty) and a read-only re-read at 01:25:07Z (`gcloud compute instances list`, `gcloud compute disks list`) show no instance and no disk in the project. Same UTC day. About 1 h 23 min, roughly $0.10 at list prices (an estimate, not a billing read). Record: `eval/results/early-vm-2026-12-08.json` (`deleted: true`). The measurement succeeded: report `eval/reports/early-vm-2026-12-08.{json,md}`; run ledger `docs/build/runs/M1.11a.md`.
So two VMs were created under H20 in all (2026-12-07 and 2026-12-08), and each was deleted with its disk the same UTC day. No VM or disk of H20 remains. M1.11's measurement has succeeded, so the pre-authorization has expired. Item 3 is now ready for the operator to tick; this agent does not tick it, and Status stays PENDING until the operator does.
