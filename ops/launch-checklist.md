# Launch checklist

Spec Part 09 §9.13 ("Launch checklist") owns the items; Part 11 §11.8 owns the HUMAN rows and §11.13 the placement
(REQ-D1-32, REQ-E1-19, REQ-B2-23, REQ-C4-22, REQ-D1-33; REQ-D2-06's and REQ-F3-07's checklist clauses). M4c.6 wrote
it; M4c.10 and M4c.7 record their rows, and the operator ticks every box. Nothing here is ticked by an agent.

A row is done when its box is ticked and its evidence names where the record is (the HUMAN row's marker, a readout,
an operations-log record of `docs/ops-log/`). Values that the repository must not hold (account and billing ids,
addresses, keys) stay outside it: a row records `provided: yes` and where the value lives, never the value.

## HP items

Every HP item of §9.13 and §11.8, mapped to its HUMAN row or marked closed, removed or void.

| Item | What | Row | Status | Blocks | Done |
|---|---|---|---|---|---|
| HP-1 | — (H1's item) | H1 | closed: the domain renews automatically (Q-45) | nothing | n/a |
| HP-2 | — (with H9 and H10) | H9, H10 | removed: no DNS move and no origin certificate (Q-44, Q-61) | nothing | n/a |
| HP-3 | find the zone's host; add §9.3's records; note them in Episteme's DNS plan | H15 | open | first proxy start (H18); launch | [ ] |
| HP-4 | create the project, hold budget rights | H8; H20 (the project created early); H18 (`pulumi up` creates the budget) | open | M4c.1 | [ ] |
| HP-5 | — (with H9 and H10) | H9, H10 | removed: no DNS move and no origin certificate (Q-44, Q-61) | nothing | n/a |
| HP-6 | — (with H9 and H10) | H9, H10 | removed: no DNS move and no origin certificate (Q-44, Q-61) | nothing | n/a |
| HP-7 | add the secret versions, the Voyage one a second API key of H3's project for production, apart from the evaluation key (Q-100: no second project; Q-102); the Anthropic workspace with §9.2's limit; the Voyage project's §9.2 limits checked | H11 | open | first deploy | [ ] |
| HP-8 | Voyage payment method, and training opt-out dated in `voyage_training_opt_out_at`, in production too: the one project's switch-off (Q-100), so H19 writes H3's date | H3; H19 in production | open | first Voyage call; the backfill; launch | [ ] |
| HP-9 | Episteme's legal entity and DMCA agent, with the alternate names; the date in configuration, the street address outside the repository | H13 | waived by the operator until the entity exists (Q-112; GATE DECISIONS 2026-12-30T07:54:23Z, 2026-12-30T07:55:48Z) | launch | n/a |
| HP-10 | repository owner (Q-47); no Actions spending increase (Q-59) | H2 | open | first push | [ ] |
| HP-11 | alert role address, Cloud Monitoring app | H12 | open | first deploy | [ ] |
| HP-12 | — (H16's item) | H16 | void: no committed-use discount (Q-26, Q-54) | nothing | n/a |
| HP-13 | — (with H9 and H10) | H9, H10 | removed: no DNS move and no origin certificate (Q-44, Q-61) | nothing | n/a |
| HP-14 | publish `/legal` and the privacy policy (Part 02 §2.14, §9.14): on the launch day (confirmed at GATE-G3), in `api`, `es-admin terms publish terms 2026-12-30 --effective <launch day>`, then `es-admin terms publish acceptable-use 2026-12-30 --effective <launch day>`, then `es-admin terms publish privacy 2026-12-30 --effective <launch day>`, after the operator approved the texts (D-M4c.10d-2); a date chosen in advance works the same way (Q-112) | H14 | open | launch (GATE-G3) | [ ] |
| HP-C6-1 | the GitHub OAuth apps' client ids and secrets (Part 08 §8.1), as secret versions | H11 | open | first deploy | [ ] |
| HP-C6-2 | the one contact address for legal, privacy and abuse mail, and the provider that receives its mail (Q-112); the operator's name for the pages (Part 08 §8.10; Q-93) | H13 | open | launch | [ ] |
| HP-C6-3 | GitHub secret-scanning enrolment; the feature stays behind its flag until then | H17 | open | nothing (after launch, optional) | [ ] |
| HP-F1-1 | accept Let's Encrypt's subscriber agreement; Caddy agrees at first issuance | H15 | open | first proxy start | [ ] |

HP-3, HP-8 and HP-9 block launch (HP-9 waived by the operator until the entity exists, Q-112), and HP-14 does through
GATE-G3; HP-8 also blocks the first Voyage call: the real Voyage client refuses to send anything while
`voyage_training_opt_out_at` is unset (REQ-B2-26, I-4). A waived row is never shown done.

The rows that rely on a separate Anthropic key or workspace, or a second Voyage key (HP-7, L-4, the budget row's
workspace limit and the Recorded values row), stay open and unchanged: production and evaluation share the keys (GATE
DECISIONS 2026-12-24T04:17:36Z and 2026-12-30T07:46:22Z), so these rows are a GATE-G3 finding for the operator, not done
and not waived here (§11.9 row 15 as amended waives only HP-9 and the DMCA date).

## Launch rows

The rows of §9.13 that no HP item carries.

| Row | What | Blocks | Evidence | Done |
|---|---|---|---|---|
| L-1 | run `pulumi up`, install the host files, start the first deploy (H18; RB-10's first install, RB-1) | M4c.10 | H18's marker | [ ] |
| L-2 | the nine probe checks of §9.9 passed on the staging CA (`sudo es-probe`, every check `pass`) | launch | M4c.10's record | [ ] |
| L-3 | the nine probe checks passed on the production CA, after `ES_ACME_DIR` names the production directory in `/etc/es/host.env` | launch | M4c.10's record | [ ] |
| L-4 | the Anthropic workspace limit and the Voyage project's limits recorded (the table below, before the backfill) | launch | `workspace-limit` and `vendor-limits` records | [ ] |
| L-5 | one live capper test (O2): a synthetic budget message at ratio 1.2, with the function's target set to the drill VM (`es-infra:capperInstance` `es-drill`), rewrites the control file, makes the cut (it lasts that month) and stops the drill VM; then `capperInstance` back to `es-vm` | launch | M4c.10's record | [ ] |
| L-6 | after the backfill and M4c.7's evaluation runs, the Voyage limits lowered to §9.2's steady values (O2; Q-100) | launch | M4c.7's `vendor-limits` record | [ ] |
| L-7 | `probe_api_key` minted on the operator's account and stored in `es-app-keys` (RB-6's path); check 9 returns 200 under it (O2) | launch | M4c.10's record | [ ] |
| L-8 | the DMCA designation's registration date in `config/ops.toml` `[renewals] dmca_registered`, so `dmca-designation` alerts 60 days before its three-year end (REQ-B2-23) | launch | waived by the operator until the entity exists (Q-112; GATE DECISIONS 2026-12-30T07:54:23Z, 2026-12-30T07:55:48Z); H13's marker; a `dmca-designation` record | n/a |
| L-9 | the outlet registry loaded in production, the committed versions in order (`es-admin registry load 1`, then `2`; `es-admin registry show` lists both `stored`), before `es-admin backfill seed` (Part 02 §2.4; Q-110) | the backfill; launch | the live record of D-M4c.10b-1 | [ ] |

## The budget row

The deploy checklist's row of the three amounts (REQ-D2-06, REQ-F3-07; Part 09 §9.2, Part 10 §10.5).
`tests/unit/test_launch_checklist.py` reads them against `config/quotas.toml`.

| Amount | Value | Configured as | Done |
|---|---|---|---|
| GCP project budget | $64 | `[budgets] gcp_budget`; the IaC budget (`ops/infra`) | [ ] |
| Capper stop | $76.80 | `gcp_budget` × `capper_stop_ratio` (1.2) | [ ] |
| Anthropic workspace spend limit | $22 | `[budgets] anthropic_workspace_limit`, `llm_month` + 10% | [ ] |

The workspace limit relies on a workspace of the product's own. The key is shared with evaluation (GATE DECISIONS
2026-12-24T04:17:36Z and 2026-12-30T07:46:22Z), so this row is a GATE-G3 finding for the operator, not done and not
waived here.

## Recorded values

The operator fills "Recorded" when the value is set at the vendor, with the time from `date -u`; `—` until then. The
configuration test checks `llm_month` against the recorded workspace limit once it is recorded (REQ-D1-33).

| Value | Planned (§9.2) | Recorded | Recorded at |
|---|---|---|---|
| Anthropic workspace spend limit | $22 | — | — |
| Voyage `voyage-4-lite` TPM, until the backfill is done | 8,000,000 | — | — |
| Voyage RPM, until the backfill is done | 600 | — | — |
| Voyage embeddings TPM, after the backfill | 400,000 | — | — |
| Voyage embeddings RPM, after the backfill | 600 | — | — |
| Voyage reranker TPM, after the backfill | 200,000 | — | — |
| Voyage reranker RPM, after the backfill | 60 | — | — |

The vendor limit's answer is REQ-C4-22's: Anthropic's usage-limit 400 or `enforced_spend_limit_reached` sets
`llm_vendor_block` after one call, every generation then answers 503 `llm-budget-exhausted` with no call until the
month turns or `es-admin llm clear-vendor-block`, and the ops check's `llm-vendor-block` row alerts (RB-7).
