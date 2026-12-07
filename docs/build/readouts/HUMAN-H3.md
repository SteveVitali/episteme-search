# HUMAN-H3 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
Spec §11.8 row H3: "Voyage: payment method; training on API data switched off, its date written to `voyage_training_opt_out_at` of the evaluation database; the one Voyage project, which serves evaluation and production alike (Q-100), with the limits of Part 09 §9.2; its evaluation key in the local environment file" — blocks M1.9 (first Voyage call); GATE-G1; GATE-G3 — before M1.9.
Marker exit criterion: "All five items ticked. Until then every real Voyage client refuses to send (REQ-B2-26), and M1.9 reports no ρ."
- A Voyage payment method is on file (Part 02 §2.10).
- Training on API data is switched off; the observed default toggle state is recorded in the readout (Part 02 §2.16 open item: the default is UNVERIFIED).
- The **evaluation** database exists: created and migrated with M1.8b's `es-eval s1 create` (by the operator, or as M1.9 pass 1's first step before any embedding; a rerun never resets `policy_config`). Then the opt-out date is written to its `voyage_training_opt_out_at` through the audited `es-admin policy set` (Part 02 §2.3, §2.10; M1.3's key row). M1.9 embeds only after this item.
- The one Voyage project exists, with the limits of Part 09 §9.2 (the backfill values until M4c.7 lowers them). It serves evaluation and production alike (Q-100; ADR-001): no second project is made, and its training switch-off above covers both.
- The project's evaluation key is in the operator's local environment file only, outside the repository (I-8; §11.4.6).

## Evidence (per item: source, `date -u` of the read, layer reached)
- Item 1 (payment method on file) — no operator record in GATE DECISIONS or chat — read 2026-12-07T14:40:36Z — layer: none (pending)
- Item 2 (training switched off; default toggle state observed) — no operator record in GATE DECISIONS or chat — read 2026-12-07T14:40:36Z — layer: none (pending)
- Item 3 (evaluation database created; opt-out date written through `es-admin policy set`) — no operator record in GATE DECISIONS or chat — read 2026-12-07T14:40:36Z — layer: none (pending)
- Item 4 (one Voyage project, Part 09 §9.2 backfill limits) — no operator record in GATE DECISIONS or chat — read 2026-12-07T14:40:36Z — layer: none (pending)
- Item 5 (evaluation key in the local environment file; provided: yes/no) — no operator record in GATE DECISIONS or chat — read 2026-12-07T14:40:36Z — layer: none (pending)

<!-- agent-drafted:begin sha256=2348276c242b7371d0f969dbbfca3917b03b737c3b9c3cf562dd71b38458f2f4 -->
What the operator does, for M1.9 to make its first real Voyage call (spec §11.8 H3; Part 02 §2.10, §2.16; Part 09 §9.2; Q-41, Q-100, Q-102): (1) in Voyage's dashboard, put a payment method on file; (2) before switching anything, note the training-on-API-data toggle's state as found (the default is UNVERIFIED, Part 02 §2.16), then switch training off and note the UTC time it took effect, in `YYYY-MM-DDTHH:MM:SSZ` form, never later than now; (3) keep one Voyage project for evaluation and production alike and make no second one; set its limits to Part 09 §9.2's backfill values, 8 M TPM for `voyage-4-lite` and 600 RPM, which hold until M4c.7 lowers them; (4) create that project's evaluation key and put it in your local environment file only, as `ES_EVAL_VOYAGE_API_KEY`, outside the repository (I-8; §11.4.6). Report in chat "provided: yes", never the key itself. HUMAN-H11 adds a second key of the same project for production later; (5) the evaluation database's opt-out date. Either you run M1.8b's `make es-eval ARGS="s1 create --dsn <the evaluation database> --first-day <S1's first UTC day>"`, then M1.3's audited `es-admin` (`python -m es.ops.admin`) `policy set voyage_training_opt_out_at <the time from (2)> --reason "HUMAN-H3: Voyage training on API data switched off"` with `ES_DATABASE_URL` naming that evaluation database. Or you give words for M1.9 pass 1 to run both as its first step, before any embedding, with the time you reported in (2). A rerun of `s1 create` never resets the date. Answer each item in chat; each is recorded verbatim in GATE DECISIONS and ticked with its pointer. This session probed no Voyage account and read no environment file: the payment method, the toggle and the project limits are things only the operator can see or set, and silence is not approval. Until all five items are ticked, every real Voyage client refuses to send (REQ-B2-26), `s1 build` refuses before the archive, and M1.9 reports no ρ.
<!-- agent-drafted:end -->
