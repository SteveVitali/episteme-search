# M4c.10b: the operator loads the outlet registry; no file is read without one

Implements `docs/tickets/72b_M4c.10b__the-production-outlet-registry-load.md` (a run-time insert after HUMAN-H19's
first two items). Spec: Part 02 §2.4 ("The operator's load"), Part 03 §3.4, §3.11.3, Part 04 §4.13, §4.14 ("Seeding",
"Reset"), Part 08 §8.12, Part 09 §9.11, §9.13, as Q-110 amended them (v1.9, applied by the planner). Decision record:
ADR-088.

Base: `main`. The branch carries the chain tip's docs-only commits after the last merge (the insert, the gate answers).

- **Requirement ids:** none owned and none changed (Q-110). Cited: REQ-A2-01 and REQ-A2-07 (the loader, §2.4),
  REQ-A1-10 and REQ-C3-17 (the counters, §4.13), REQ-C3-18 (the backfill, withheld until H19's end). Not stamped, by
  the contract's rule.
- **DEFERRALS:** opened D-M4c.10b-1 (V: the live order after the merge). None closed. D-M4c.10a-1 keeps its last
  clause (the next `predeploy-*` snapshot's `storageLocations`): this release adds no migration, so its deploy takes no
  predeploy snapshot.
- **Production:** none in this PR. No `es-admin` against production, no SSH, no `deploy.yml`, no `compose` on es-vm,
  no bucket write. After the merge the orchestrator runs D-M4c.10b-1 under GATE DECISIONS 2026-12-29T08:28:15Z and
  09:01:56Z.

## Summary

HUMAN-H19's first run found production with no outlet registry: `outlets` empty, so every file read matched no host
and stored nothing, and its counters said so. Nothing in the release loaded the committed CSVs.

- **`es-admin registry load <n> --reason`** runs §2.4's loader on the image's committed version `n`
  (`data/registry/us-outlets-v<n>.csv`, never a path), actor `es-admin`, the reason as the version's note. Each of the
  loader's refusals exits 1 as `registry version <n> refused: …` and writes nothing; a missing file is named with the
  versions the image holds; a same-SHA reload writes nothing. **`registry show`** prints the stored versions and the
  image's, each `stored`, `not stored` or `stored with another SHA-256`.
- **The `registry_missing` guard.** `production_source` raises `RegistryMissingError` (a `PermanentJobError`, code
  `registry_missing`) before it builds a client or `run_unit` reads the file's row. The job fails; `jobs-failed`
  counts it (it is not a configuration refusal).
- **The refusals.** `backfill seed` (before any client or listing), `--file` and `backfill reset` refuse while no
  version is stored: `no outlet registry is loaded: run es-admin registry load 1 first`.
- **`es-admin backfill reset (--reason | --dry-run)`**, §4.14 "Reset": the files read without a registry are queued
  afresh.
  - Selection: (a) `done`, `processing` or `failed`, read before the first stored version or the origin of no stored
    document; (b) `listed` with its job absent, `failed` or `dead`. Never: `skipped`, a `cancelled` job, a `listed`
    file with a queued or running job, a read in flight under a live lease.
  - Inside the window the file is reset (counters `{}`, offset 0, `listed_at` kept) and its job queued afresh (payload
    `{file_id, path}`, generation + 1, priority kept, newest first; a missing job created at 100). Outside it an
    unfinished candidate is `skipped` `before_window` and its open job cancelled; a finished one is left.
  - Jobs locked before files (§3.4), the selection re-read under the locks, one audit row per file, idempotent; a lock
    wait past `es_api`'s 5 s timeout exits 1 having written nothing. `--dry-run` prints the selection and writes nothing.
- **`ES_CCNEWS_CONTACT_URL` on the `api` service**, as the worker has it, so `es-admin backfill seed` run in `api`
  reads the same value.
- **RB-5's real cold path step 5** checks the registry (`registry show`, a load in order from 1), then `backfill reset
  --dry-run`, `backfill reset`, `backfill seed`. **L-9** in the launch checklist: the registry loaded before the seed.

## Readings beyond the contract's words (ADR-088)

- A `listed` file under a `running` job whose lease has expired is not a clause (b) candidate. That claim committed no
  batch, and the reaper returns it to the queue (§3.8). The reaper runs in the worker, so on a host whose worker stays
  stopped such a file waits for the worker's start. The contract's "a candidate like any other" is read as clause (a)'s.
- A path with no CC-NEWS name time is never selected, so one odd row cannot abort the reset.
- A same-SHA reload can still meet the 5 s limit while worker batches hold the shared rights lock (the loader locks
  before it compares). It exits 1 and is run again; the loader is not this ticket's to change.

## The runbook audit

| Runbook | Verdict | Why |
|---|---|---|
| RB-5 real cold path step 5 | changed | the registry check, then the reset (dry run first), then the seed |
| RB-5 drill steps 1–10 | no step | the drill runs no backfill or re-ingest (Q-109) |
| RB-4 (restore from a snapshot) | no step | a snapshot holds the whole database, `outlet_registry_versions` and `outlets` included, so a restore never empties the registry |
| RB-1 (deploy) | no step | migrations never touch the registry's rows, and the containers are recreated on the same data disk |

Not taken (the contract's § Out of scope; named in ADR-088): OPEN FINDINGS 2026-12-28's drill-VM row, D-M4c.10a-1's.

## Acceptance criteria → evidence

| AC | Layer | Status | Evidence |
|---|---|---|---|
| AC-1 | engineered | met | `tests/db/test_registry_command.py` (v1 then v2 through `admin.main` as `es_api`, 0.318 s; no-op; four refusal kinds; both missing-file cases; `show`); `tests/db/test_es_admin_commands.py` rows |
| AC-2 | engineered | met | guard tests (file row unchanged, no client built, `:registry_missing`, `jobs-failed` fires; with a version, past the guard); mutation 1 |
| AC-3 | engineered | met | refusal tests through `main` and directly; the existing seed and `--file` tests green with a fixture registry, assertions unchanged; mutation 2 |
| AC-4 | engineered | met | `tests/db/test_backfill_reset.py` (7), `tests/pipeline/test_backfill_reset_reread.py` (3: done, fenced `processing`, part-read then resumed); mutations 3–7 |
| AC-5 | engineered | met | `tests/unit/test_compose.py::test_es_admin_in_api_reads_the_same_contact_url_as_the_worker`; mutation 8 |
| AC-6 | engineered | met | `tests/unit/test_runbooks.py`, `tests/unit/test_launch_checklist.py`; the audit above |
| AC-7 | engineered, CI | met at the PR's checks | ADR-088 indexed; `make lint` clean; `make pytest` (run ledger); `test` and `images` checks |
| AC-8 | live-executed | met-engineered(D-M4c.10b-1) | after the merge, the orchestrator under the operator's words |

## Verification

- `make lint` clean (ruff, format, mypy over 777 files, the lint harness with `public`).
- `make pytest`: 6378 passed, 4 skipped, 2 failed under load (`tests/db/test_ask_stream.py`'s two deadline cases); the
  file alone, 58 passed. After the review fixes the touched files were rerun: 85 and 27 passed.
- No Compose test reads the api's environment, so `tests/images` is left to the `images` check.
- Mutation checks: eight, each caught by a named test (run ledger).

## Size

About 1,600 changed lines with records, against the contract's 1,250 (code ≈ 355, tests ≈ 940, ADR ≈ 200); under the
manifest's 2,000-line ceiling. The three full re-reads' setup and the review's additions account for most of it.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
