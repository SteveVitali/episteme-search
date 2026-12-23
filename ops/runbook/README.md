# Runbooks

Spec Part 09 §9.13 owns the content and Part 11 §11.13 the placement. M4c.6 wrote these files (RB-12 is M4b.4's) and
M4c.10 runs them first. The operator is the only responder.

| File | Runbook |
|---|---|
| `RB-01.md` | RB-1 Deploy |
| `RB-02.md` | RB-2 Roll back |
| `RB-03.md` | RB-3 Incident |
| `RB-04.md` | RB-4 Restore on the same VM |
| `RB-05.md` | RB-5 Restore drill |
| `RB-06.md` | RB-6 Key leak |
| `RB-07.md` | RB-7 Budget, with the monthly reconciliation and cost review |
| `RB-08.md` | RB-8 Capacity, with the window ladder |
| `RB-09.md` | RB-9 Postgres major |
| `RB-10.md` | RB-10 OS, Docker, host files |
| `RB-11.md` | RB-11 DNS and edge |
| `RB-12.md` | RB-12 Takedown |
| `RB-13.md` | RB-13 Attacking address |
| `RB-C6-1.md` | RB-C6-1 Sign-up wave |

The launch checklist is `ops/launch-checklist.md`.

## Format

Each runbook is `# RB-<id> <title>`, a line naming its spec rows, then `## Trigger`, `## Steps` (numbered) and
`## Verify`, in that order. A runbook that writes the operations log has a `## Record` section with the record's
line. Further sections follow those. `tests/unit/test_runbooks.py` checks the shape, that every `es-admin` and
`es-edge` command named here exists, and that no runbook holds an address, a key or an email address.

## Conventions

- **On es-vm** means a shell on the VM over IAP: `gcloud compute ssh es-vm --zone <zone> --tunnel-through-iap`, under
  the operator's own login. Host commands run with `sudo`: `es-edge` and `es-probe` by name (on sudo's path), the
  others by their path under `/opt/es/host/bin/` (`es-restore`, `es-drill`); the stack is the `es-stack` unit
  (`sudo systemctl start es-stack`, `… stop es-stack`).
- **`compose …`** means the Compose command `es-stack` runs, on es-vm: `sudo docker compose --project-directory
  /opt/es/current --file /opt/es/current/compose.prod.yaml --env-file /opt/es/current/release.env --env-file
  /etc/es/host.env …` (the last option only while `/etc/es/host.env` exists): the applied release.
  **`compose@<sha> …`** is the same command with `/opt/es/releases/<sha>` in place of `/opt/es/current`: another
  release's files and images.
- **`es-admin …`** means `compose exec api python -m es.ops.admin …` (Part 08 §8.12): it connects as `es_api`. The
  read-only reports run the same way: `compose exec api python -m es.ops.triggers`, `… es.ops.window_ladder`,
  `… es.ops.ledger_month`.
- **Maintenance** means `compose stop api`: the proxy then answers its static 503. Reopening is `compose up --detach
  --no-deps --wait api`.
- **The operations log** is `docs/ops-log/<YYYY-MM>.md` in this repository (ADR-080); `docs/ops-log/README.md` gives
  each record's line. A record holds times, amounts, counts and ids of our own objects, never an address, an account
  id, a key, a login or an email address.
- **The public name** is the host of `config/brand.toml`; no runbook spells it out.
- Every time written is `date -u +%FT%TZ` at that moment.
- No runbook sends mail, and nothing in the service does (I-14). Values the repository must not hold (addresses,
  account and billing ids, keys) stay in configuration outside it (Part 08 §8.10; I-8).
