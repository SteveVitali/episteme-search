# Run ledger — M4c.9b (the release push on `main` finds the digest it pushed)

- **Spec:** `docs/tickets/67b_M4c.9b__release-push-finds-its-digest.md` (Part 09 §9.9 **Build**, `deploy.yml` steps 1
  and 4, `es-deploy` steps 1–2; REQ-D1-18, REQ-D1-19 cited)
- **Base:** chain tip `build/m4c.9a-first-pulumi-up-from-the-repository` @ 1b6c56d (PR #81 merged to `main` as
  5893fd5; the chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.9b-release-push-finds-its-digest`, created 2026-12-24T07:16:17Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-24T07:16:17Z
- **Closed:** 2026-12-24T07:46:15Z
- **ci:** `ci: pass #82@4484f72 (images 51537275813; test 51537275923)`

## Boundary read before the start

- `ci: pass #81@a073af4 (images 51526072468; test 51526072522; extraction-gate 51526072599)` (`ci-boundary.sh --ticket
  M4c.9a --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.9a)` (pre-authorized in-order operator merge,
  GATE DECISIONS line 138). origin/main @ 5893fd5.
- `pauseRequested: false`; `blockedOn` empty. The ledger's `harness:` names this session (claude-code/claude-opus-5-5/
  headless): no switch.

## Gate status

The contract's gate block is the operator's pre-authorization of GATE DECISIONS 2026-12-24T04:17:36Z, already copied
into the contract. Here it covers only this fix's placement before HUMAN-H18 item 3. This run made no live act:
- no push to the project's registry;
- no `gcloud` or `pulumi` call, reads included;
- no `workflow_dispatch` and no re-run;
- no merge;
- no H18 tick.

The one GitHub read was `gh run view 51530027098 --log-failed`, read-only. What is quoted from it has the host and the
project elided.

## Deferrals read

`docs/tickets/DEFERRALS.md` read first. No `OPEN` row is unblocked by this ticket.
- D-M4c.4b-2 (the live release path, OPEN, owner HUMAN-H18 and M4c.10) is related. It is not closed here, because its
  `deploy.yml` half stays live-only.
- D-M4c.2a-2 (`images` ≤ 7.5 min) is unaffected: the change adds one `docker info` call.
- Opened: D-M4c.9b-1 (AC-7's live read).

## Requirements

1. `release.py` learns each digest from `<registry>/<name>:main`, never an untagged name (deliverable 1).
2. `digest_of(run, repository, tag)`: a tagged inspect, the filter on `repository + "@"`, exactly one entry, `DIGEST`.
3. `docker push`'s one `<tag>: digest: sha256:… size: <n>` line is required, and the inspect must equal it.
   Otherwise the step fails, writes no `release.json`, and still logs out.
4. `docker info --format '{{.ServerVersion}} {{.Driver}}'` is logged to standard error once, before the login, with
   no host.
5. Nothing else about the push changes.
6. Tests (deliverable 2):
   - the pin converted in its own commit;
   - the fake's tag resolution;
   - the untagged-inspect test (mutation-checked);
   - the push-line tests (disagreeing, absent, doubled);
   - the `digest_of` refusal tests (no entry, two entries, a foreign entry only);
   - the failed-push and token tests still green.
7. The audit of every docker, `gcloud artifacts` and registry reference on the release and deploy path (deliverable 3).
8. ADR-083 amends ADR-077 decision 9 by addition, and `adr-index.sh docs/adr` is re-run (deliverable 4).

## Acceptance criteria

AC-1 to AC-7 and the universal phase-gate AC, as in the contract.

## Plan

1. A test-only commit: the pinned argv names `…/app:main` and `…/db:main`. It stays red until the fix commit (literal
   "in its own commit").
2. `release.py`:
   - `digest_of(run, repository, tag)`;
   - `PUSHED` and `pushed_digest(output, tag)`;
   - in `push`, the engine line before the login, then the push line, the inspect and the equality check inside the
     `try` (so the `finally` logs out).
3. The fake: `_resolved` (untagged → `:latest`) and `_repository` (tag stripped). `tag` creates a reference; `inspect`
   and `push` raise on an unknown one. `push` prints one digest line. Plus overrides (`repo_digests`, `push_lines`)
   for the refusal cases.
4. The new tests and the four mutation checks.
5. AC-5's reproduction on the worker's Docker with a throwaway `registry` container on `localhost`.
6. The audit, ADR-083, the index, lint, and `make pytest`.

## Test matrix

| AC | test(s) in `tests/unit/test_ci_deploy.py` |
|---|---|
| AC-1 | `test_images_pushes_both_by_digest_with_the_token_on_stdin_and_logs_out` (the converted pin; `docker info` first); `test_every_image_the_script_names_carries_a_tag_or_a_digest` |
| AC-2 | `test_an_untagged_inspect_reads_latest_which_the_script_never_tags`; mutation (a) |
| AC-3 | `test_digest_of_refuses_anything_but_one_entry_for_the_repository[3]`; `test_a_push_without_its_one_digest_line_fails_and_logs_out[absent,doubled,another-tag]`; `test_a_push_digest_that_disagrees_with_the_inspect_fails_and_logs_out`; `test_a_failed_push_still_logs_out_and_writes_no_release`; `test_release_json_is_written_with_the_tree_s_migrations` (token) |
| deliverable 1, engine line | `test_the_engine_is_logged_before_the_login_without_a_host` |
| AC-5 | a run step, not a test (I-5): § Evidence log |

## Progress

- 2026-12-24T07:17:16Z: pin conversion committed (26c58ef, test-only).
- 2026-12-24T07:18Z: `release.py` and the fake changed, and the new tests added. `tests/unit/test_ci_deploy.py`: 57
  passed.
- 2026-12-24T07:19Z: mutation checks (a) to (d), and AC-5's local reproduction (07:19:14Z to 07:19:37Z, cleaned up).
- 2026-12-24T07:21Z: `make lint` clean, and `make pytest` started on a fresh server, es-testdb-55471.
- ADR-083 written, and the index regenerated.

## Audit (deliverable 3)

One row per docker, `gcloud artifacts` or registry reference on the release and deploy path.

| file:line | what it reads | verdict |
|---|---|---|
| `.github/workflows/images.yml:70` | `docker build --pull --tag es-app:ci .` — a local tagged name | sound |
| `.github/workflows/images.yml:73` | `docker build … --tag es-db:ci .` — a local tagged name | sound |
| `.github/workflows/images.yml:127-129` | `caddy validate` runs the proxy image grepped from `compose.prod.yaml` as `caddy:<v>@sha256:<64>` — a digest | sound |
| `.github/workflows/images.yml:161-166` | `release.py --registry us-central1-docker.pkg.dev/<project>/es` — the same repository `REGISTRY` checks and `deploy.py`'s `registry` names | sound |
| `.github/workflows/images.yml:168-173` | the artifact `release` = `release.json`, 90 days | sound |
| `ops/ci/release.py:68` (was :59) | `docker image inspect … <registry>/<name>` with no tag, which Docker reads as `:latest` | **fixed**: `…:main`, filtered on the repository; tests AC-2 and AC-3 |
| `ops/ci/release.py:90` | `docker info --format '{{.ServerVersion}} {{.Driver}}'` — no image | sound (new) |
| `ops/ci/release.py:92`, `:104` | `docker login` / `logout https://<host>` — a host, not an image | sound |
| `ops/ci/release.py:97` | `docker tag es-app:ci <registry>/app:main` — tagged on both sides | sound |
| `ops/ci/release.py:98` | `docker push <registry>/<name>:main`; its digest line is now required and compared | sound; the line read is new |
| `ops/ci/deploy.py:114-130` | step 1: the `images.yml` run for the commit is `completed/success`; `release.json`'s `app_digest` and `db_digest` are `DIGEST`, and `git_sha` equals the commit | sound: the value is the registry's digest of the pushed tag (manifest or index) |
| `ops/ci/deploy.py:133-144` | rollback: `gcloud artifacts docker images describe <repo>:applied-<sha> --format=value(image_summary.digest)` — tagged; the digest the tag names | sound in form; **listed**: the field name has never been read live (D-M4c.4b-2) |
| `ops/ci/deploy.py:189` | `sudo es-deploy <app digest> <db digest> <sha>` — digests only | sound |
| `ops/ci/deploy.py:212-213` | step 4: `tags add <repo>@<digest> <repo>:applied-<sha>` — the same digest `release.json` holds | sound |
| `ops/ci/deploy.py:216-223` | `tags list <repo>` and `tags delete <repo>:applied-<sha>` — tags, by name | sound |
| `ops/vm/lib/es_host/deploy.py:210-211` → `digest.py` `pinned` | `<registry>/app@<digest>`; a tag, a foreign registry or a malformed digest is refused | sound |
| `ops/vm/lib/es_host/deploy.py:217-218`, `:409-411` | `docker --config <run dir> pull --quiet <registry>/<name>@<digest>` — by digest, with es-deploy's own login | sound: `docker pull` accepts a manifest or an index digest |
| `ops/vm/lib/es_host/deploy.py:219`, `:413-414` | `extract`: `docker create <registry>/app@<digest>`, local after the pull | sound |
| `ops/vm/lib/es_host/deploy.py:284-286` | `release.env`: `ES_REGISTRY`, `ES_APP_DIGEST`, `ES_DB_DIGEST` — the same strings | sound |
| `ops/vm/lib/es_host/deploy.py:224`, `:455-462` | `running_digest`: `docker inspect --format {{.Config.Image}}` → the `@sha256:…` of the compose reference, not an image id | sound: the same kind as `release.json` |
| `ops/vm/lib/es_host/deploy.py:296-305` + `compose.prod.yaml:68` | `/healthz`'s `release` = `ES_RELEASE=${ES_APP_DIGEST}`, waited on as `release.app_digest` | sound: the same string |
| `compose.prod.yaml:16`, `:23` | `${ES_REGISTRY}/app@${ES_APP_DIGEST}`, `/db@${ES_DB_DIGEST}` — digests | sound |
| `compose.prod.yaml:137` | `caddy:2.11.9@sha256:…` — a digest (REQ-F1-02) | sound |
| `ops/vm/bin/es-stack:14-35` | Compose from `/opt/es/current/release.env`, with no registry login. The images are local, from es-deploy's pull. Nothing on the VM prunes images (`_prune` removes release directories only, `deploy.py:340-343`) | sound |
| `ops/infra/es_infra/storage.py:74-92` | cleanup: `keep-newest-10`; `keep-tagged` (`applied-`); `delete-untagged-30d`. `main` survives because the DELETE rule matches untagged images only | sound for tags. **Listed** for an index's child and attestation manifests. Artifact Registry's cleanup-policy page: "Cleanup policies for Docker images don't delete images referenced by a parent manifest". It does not say whether children count toward `keep-newest-10`. Routed: OPEN FINDINGS (the recorder's line at close), read live at M4c.10 |
| `tests/images/test_deploy_compose.py:109`, `:184-197` | the stand-in registry: `{{.Id}}` as the digest (a config digest on the classic store, a manifest or index digest on containerd), mapped back by `ComposeHost` | sound inside the test (one string travels the whole path). **Listed**: it never meets a registry, the gap this defect came through. ADR-083 decision 6 (no permanent registry test); AC-5 and D-M4c.9b-1 cover it |

## Gap table

The contract was re-read in full, and this table was rebuilt from it (written 2026-12-24T07:26:01Z), not from § Requirements.
The extraction had no drift. Layers follow BM-STATUS-01.

| item (contract) | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| D1: the tagged inspect and the repository filter | engineered | engineered, local-executed | met | `ops/ci/release.py:64-71` (`digest_of(run, repository, tag)`), `:99`; AC-5 |
| D1: the push's one digest line, equal to the inspect's | engineered | engineered, local-executed | met | `release.py:47` (`PUSHED`), `:74-80` (`pushed_digest`), `:98-101`; AC-5 (both `sha256:577ac3d1…`) |
| D1: no `release.json` on failure, and logout always | engineered | engineered | met | `release.py:93-104` (the `try`/`finally`); `_no_release` asserts no file and logout last |
| D1: the engine logged once, before the login, with no host | engineered | engineered | met | `release.py:90-91`; `test_the_engine_is_logged_before_the_login_without_a_host` |
| D1: the ADR amends ADR-077 decision 9 by addition | engineered | engineered | met | ADR-083; ADR-077 untouched (`git diff 1b6c56d -- docs/adr/ADR-077*` empty) |
| D1: nothing else about the push changes | engineered | engineered | met | `git diff 1b6c56d --stat`: no workflow file; `IMAGES`, `MOVING_TAG`, `REGISTRY`, the login, the logout and `release.json`'s keys are unchanged |
| D2: the pin converted in its own commit, not relaxed | engineered | engineered | met | 26c58ef (test-only; it stays red until 37f24a7) |
| D2: the fake models tag resolution, unknown refs, the tag-stripped `RepoDigests` and one push line | engineered | engineered | met | `tests/unit/test_ci_deploy.py` `_resolved`, `_repository`, `Docker._known`, `Docker.run` |
| D2 / AC-2: the untagged inspect fails a test (mutation-checked) | engineered | engineered | met | `test_an_untagged_inspect_reads_latest_which_the_script_never_tags`; mutation (a): 9 failed |
| D2 / AC-3: refusals (no entry, two, foreign only; push line absent, doubled, another tag, disagreeing) | engineered | engineered | met | `test_digest_of_refuses_…[3]`, `test_a_push_without_its_one_digest_line_…[3]`, `test_a_push_digest_that_disagrees_…`; failed-push and token tests green |
| Mutation checks (a) to (d), each caught by a test other than the pin | engineered | engineered | met | § Evidence log: 9, 7, 1 and 2 failures, re-run after the review fixes |
| D3 / AC-4: the audit, one row per reference | engineered | engineered | met | § Audit (and the PR body): 1 fixed; listed rows routed to D-M4c.4b-2, an OPEN FINDINGS line and ADR-083 decision 6 |
| D4: ADR-083 and the index | engineered | engineered | met | `docs/adr/ADR-083-…md`; `adr-index.sh docs/adr` (91 lines, ADR-083 last) |
| AC-1 | engineered | engineered | met | the converted push test; `test_every_image_the_script_names_carries_a_tag_or_a_digest` |
| AC-5: the local reproduction | engineered, local-executed | local-executed | met | § Evidence log, AC-5 |
| AC-6: `make pytest`, `make lint` and the PR's checks | engineered, CI | engineered, CI | met | § Evidence log; `ci: pass #82@4484f72 (images 51537275813; test 51537275923)` |
| AC-7: the live read on `main` | live-executed (deferred) | engineered | met-engineered(D-M4c.9b-1) | tickets never merge; D-M4c.9b-1 OPEN |
| Out of scope: no push, no `gcloud` or `pulumi`, no dispatch or re-run, no merge, no H18 tick, D-M4c.4b-2 left OPEN, `test_ask_stream` untouched | — | — | met | § Gate status; `git diff 1b6c56d --name-only` |
| I-5 (no network in tests) | — | — | met | the fake only; AC-5's pull is a run step, recorded |
| I-8 (no secret) | — | — | met | the token on stdin only (`test_images_pushes_…`, `_no_release`) |
| K13 (no live registry host, project id or digest in a committed file) | — | — | met | the quotes are elided (`…/es/app:latest`); AC-5's digests are the throwaway local registry's; `tests.lint` `public` clean |
| BM-CLOCK-01 | — | — | met | every stamp from `date -u` |
| BM-TEST-01 | — | — | met | no living-record pin; the pin converted in its own commit |
| BM-PROD-01 | — | — | met | no production mutation (header: none) |
| BM-GATE-05…09 | — | — | met | the gate words were already copied into the contract; none added or widened |
| BM-HARNESS-01 | — | — | met | header `Harness:` |
| BM-HIST-01 | — | — | met | `check-build-memory.sh .` and `--staged` exit 0 before the close commit |
| BM-CI-01 | — | — | met | `ci-boundary.sh --pr 82`: pass at 4484f72 |
| BM-DIGEST-01 | — | — | met | `digest.sh --write` at session end |
| BM-STATUS-01 | — | — | met | layers stated per AC |
| Project rules: no merge, no `deploy.yml`, no paid call | — | — | met | none was run |

**Gaps found after the first implementation, and how each closed** (the fresh-context review, returned before 2026-12-24T07:26:01Z, found
no blocker):
- should-fix: a push-line failure did not name the image, and its count read oddly ("printed 1 digest lines" for another
  tag). Now it reads `<name>: docker push printed digest lines for [<tags>], not one for the tag main`
  (`pushed_digest(output, tag, name)`), and the test matches it anchored.
- nit: the `PUSHED` comment said "last line". It now reads "push's digest line"; the code never depended on position.
- nit: the fake's `_repository` now strips at `@` first, and an unknown push now raises Docker's push message.
- nit: ADR-083 names the one unreproduced containerd case: a platform manifest pushed while `RepoDigests` names the
  index. The step fails loudly.
- The reviewer's "`docs/adr/README.md` truncated" did not hold. It had 91 lines on disk, ending at ADR-083, so the
  reviewer most likely read it mid-write.

## Evidence log

- **Run 51530027098** (`gh run view --log-failed`, read-only): `RuntimeError: docker image inspect: exit 1: Error
  response from daemon: No such image: …/es/app:latest`, at `release.py` line 59 (`digest_of`). The log does not print
  the runner's Docker version.
- **Unit tests:** `uv run --no-sync pytest -q tests/unit/test_ci_deploy.py` → `57 passed in 0.92s`.
- **Mutation checks.** Each was applied to `ops/ci/release.py`, the whole file was run, and the file was restored with
  `cp` from a copy; `cmp` confirmed the restore.
  - (a) `:{tag}` dropped from the inspect argv: 9 failed, among them
    `test_an_untagged_inspect_reads_latest_which_the_script_never_tags`, `test_every_image_…`, the refusal tests and
    `test_a_push_digest_that_disagrees…`.
  - (b) the `RepoDigests` filter dropped: 7 failed, among them `test_digest_of_refuses_…[a foreign repository's entry
    only]` and `test_release_json_is_written…`.
  - (c) the push-line comparison removed: 1 failed, `test_a_push_digest_that_disagrees_with_the_inspect_fails_and_logs_out`.
  - (d) the push-line count check removed: 2 failed, `test_a_push_without_its_one_digest_line_fails_and_logs_out[absent]`
    and `[doubled]`.
- **AC-5, local reproduction** (2026-12-24T07:19:14Z to 07:19:37Z, a run step, not a test):
  - `docker info --format '{{.ServerVersion}} {{.Driver}}'` → `29.1.3 overlayfs`; `DriverStatus` `driver-type
    io.containerd.snapshotter.v1`, the containerd image store.
  - Registry: `docker pull registry@sha256:5632e29d…4efa04` (`registry:3`'s index, resolved with `docker buildx
    imagetools inspect`). That is network in a run step, recorded here. It ran as `es-m4c9b-registry` on
    `127.0.0.1:55099`.
  - Image: `FROM scratch` plus one file, built as `es-m4c9b:ci`, tagged `localhost:55099/es/app:main` and pushed. The
    push printed `main: digest: sha256:577ac3d1…b320f6 size: 855`.
  - `release.pushed_digest(out, "main")` and `release.digest_of(release.system_run, "localhost:55099/es/app",
    "main")` both returned `sha256:577ac3d1…b320f6`: equal.
  - The registry's `Docker-Content-Digest` for `…/es/app/manifests/main` is the same, with `Content-Type
    application/vnd.oci.image.index.v1+json`: an index.
  - `RepoDigests` of the tagged image: `["es-m4c9b@sha256:577ac3d1…", "localhost:55099/es/app@sha256:577ac3d1…"]`.
    The unpushed local name is listed too, so the repository filter matters.
  - Untagged inspect `localhost:55099/es/app` → `docker image inspect: exit 1: Error response from daemon: No such
    image: localhost:55099/es/app:latest`. That is the failure of run 51530027098.
  - Cleanup: the container, `localhost:55099/es/app:main`, `es-m4c9b:ci` and the registry image were removed. None is
    left (`docker ps -a` and `docker images` grep empty).
- **Artifact Registry documentation** was read through a web-fetch sub-agent: the cleanup-policy page and the
  manage-images, container-concepts and REST repositories pages. It is quoted in the audit row; the rest is
  unanswered there.
- `make lint`: clean (ruff, format, mypy over 767 files, `tests.lint` including `public`). Re-run on the two changed
  files after the review fixes: ruff, format and mypy clean.
- `make pytest ES_TEST_DB_PORT=55471`, on a fresh es-testdb-55471, at host load about 50: `6180 passed, 4 skipped in
  807.96s`, then the serial leg `22 passed`, exit 0 (finished before 2026-12-24T07:34:52Z). It started at 07:21Z,
  before the review fixes to `release.py` and the test. After those fixes, `tests/unit/test_ci_deploy.py` was
  re-run alone (57 passed) and the four mutations re-checked. No other file changed after the start.
- No suite `make pytest` leaves out (`tests/contract`, `tests/canary`, `eval-replay`) touches `ops/ci/release.py`.
  The Compose deploy test does not load it (`grep -rn 'ci/release\|release\.py' tests/images` finds nothing). They were not run.

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/82 (base `main`). Commits: 26c58ef (the pin, test-only),
  37f24a7 (the fix, the tests, ADR-083), 4484f72 (this run ledger, the PR body, D-M4c.9b-1).
- **AC table:** § Gap table. AC-1 to AC-6 are met. AC-7 is met-engineered(D-M4c.9b-1).
- **Gap analysis:** a fresh-context review found 0 blockers, 1 should-fix and 3 nits. All were applied, and one
  claimed blocker did not hold (§ Gap table).
- **Verification:**
  - unit: 57 tests, plus four mutations, each caught;
  - `make pytest`: 6180 passed, 4 skipped, then the serial leg 22 passed;
  - `make lint`: clean;
  - AC-5: local-executed against a throwaway registry;
  - not run: `contract`, `canary` and `eval-replay` (none touches `release.py`), and the live push (D-M4c.9b-1).
- **Deviations:** none from the contract. One addition: `pushed_digest` takes the image's name, for the error message
  (the review's should-fix).
- **ci:** `ci: pass #82@4484f72 (images 51537275813; test 51537275923)`. On a pull request `images` skips the three
  `main only` steps, so this check is not evidence for deliverable 1 (AC-7).
- **Validators at close:** `check-build-memory.sh . --staged` exit 0. `check-build-memory.sh .` exit 1 on one
  violation, `docs/build/LEDGER.md.drive-lock`: the empty, untracked lock directory of the `drive-build.sh` loop that
  started this unit. It is not a build-memory record. There were 63 warnings, including the two `reqindex` notes for
  REQ-D1-18 and REQ-D1-19, which are cited, not owned.
