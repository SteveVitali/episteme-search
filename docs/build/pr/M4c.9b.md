# M4c.9b: the release push on `main` finds the digest it pushed

Implements `docs/tickets/67b_M4c.9b__release-push-finds-its-digest.md` (a run-time insert after M4c.9a). Spec: Part 09
§9.9 (**Build**; `deploy.yml` steps 1 and 4; `es-deploy` steps 1–2). Decision record: ADR-083, which amends ADR-077
decision 9 by addition.

Base: `main` (PR #81 merged as 5893fd5). The branch also carries the chain tip's docs-only commit after that merge,
1b6c56d, the M4c.9b insert.

- **Requirement ids:** none owned. Cited: REQ-D1-18 (deploy by digest from the project's `es` repository) and
  REQ-D1-19 (the release path).
- **DEFERRALS:**
  - opened D-M4c.9b-1 (V: the first `images` run on `main` after this lands writes `release.json`; read at HUMAN-H18
    item 3);
  - closed none;
  - D-M4c.4b-2 stays OPEN (its `deploy.yml` half is live-only).
- **Production:** none. No push from this machine and no `gcloud` or `pulumi` call. No workflow start, re-run or merge.

## Summary

`images` run 51530027098 on `main` @ 5893fd5 failed in "Push by digest and write release.json (main only)". `docker
push <registry>/app:main` succeeded. Then `release.py`'s `digest_of` inspected `<registry>/app` with no tag, which
Docker reads as `:latest`, and it failed with "No such image: …/es/app:latest". So `db` was not pushed and no
`release.json` was written.

The unit fake answered an inspect of any reference, so the push test pinned the untagged argv. This PR:

1. **The tagged inspect.** `digest_of(run, repository, tag)` inspects `<registry>/<name>:main`. It keeps the one
   `RepoDigests` entry of that repository.
2. **The push's own digest.** `docker push`'s `<tag>: digest: sha256:… size: <n>` line is required: exactly one, for
   the pushed tag, and equal to the inspect's digest. Otherwise the step fails, writes no `release.json`, and still
   logs out. The reason: on Docker's containerd store, `RepoDigests` also lists names that were never pushed (seen in
   AC-5), so only the push line proves the push.
3. **The engine line.** The runner's Docker server version and storage driver go to standard error before the login,
   without the host.
4. **The fake models Docker's tag resolution.** A name with no tag reads `:latest`. An unknown reference raises.
   `RepoDigests` is keyed on the tag-stripped name. A push prints one digest line.

Nothing about what is pushed or where changes. No workflow file is touched.

**Commits:**
- 26c58ef converts the pinned argv to `…/app:main` and `…/db:main`, test-only, in its own commit (BM-TEST-01). It is
  red alone.
- 37f24a7 is the fix, the new tests and ADR-083.

## Acceptance criteria → evidence

| AC | layer (required → achieved) | status | evidence |
|---|---|---|---|
| AC-1 tagged inspect, push line = inspect, no untagged argv | engineered → engineered | met | `ops/ci/release.py` `digest_of`, `pushed_digest`, `push`; `test_images_pushes_both_by_digest_…` (converted), `test_every_image_the_script_names_carries_a_tag_or_a_digest` |
| AC-2 an untagged inspect fails a test | engineered → engineered | met | `test_an_untagged_inspect_reads_latest_which_the_script_never_tags`. Mutation: `:{tag}` dropped → 9 tests fail |
| AC-3 refusals; no `release.json`; logout | engineered → engineered | met | `test_digest_of_refuses_…` (no entry, two, foreign only); `test_a_push_without_its_one_digest_line_…` (absent, doubled, another tag); `test_a_push_digest_that_disagrees_…`. The failed-push and token tests stay green |
| AC-4 the audit table | engineered → engineered | met | below, and `docs/build/runs/M4c.9b.md` § Audit |
| AC-5 local reproduction | local-executed → local-executed | met | Docker 29.1.3, `overlayfs` (containerd store). A throwaway `registry` (pulled by digest) on `127.0.0.1`: the push printed `main: digest: sha256:577ac3d1…`, and `digest_of(system_run, "localhost:55099/es/app", "main")` returned the same (an OCI index). An untagged inspect gave "No such image: localhost:55099/es/app:latest". Everything was removed afterwards |
| AC-6 `make pytest`, `make lint`, the PR checks | engineered, CI | see § Verification | |
| AC-7 the live read on `main` | live-executed (deferred) → engineered | met-engineered(D-M4c.9b-1) | tickets never merge. On a pull request the `main only` steps are skipped, so this PR's `images` check is not evidence for it |

**Mutation checks.** Each was applied, the file run, and the file restored.

| mutation | tests that fail |
|---|---|
| `:{tag}` dropped | 9 |
| `RepoDigests` filter dropped | 7, including the foreign-entry refusal |
| push-line comparison removed | 1, the disagreeing test |
| push-line count check removed | 2: absent and doubled |

## Audit of the release and deploy path (deliverable 3)

| file:line | what it reads | verdict |
|---|---|---|
| `.github/workflows/images.yml:70`, `:73` | `docker build --tag es-app:ci` / `es-db:ci`: local, tagged | sound |
| `.github/workflows/images.yml:127-129` | the proxy image `caddy:<v>@sha256:…` from `compose.prod.yaml` | sound |
| `.github/workflows/images.yml:161-173` | `release.py --registry …/<project>/es`; the artifact `release` | sound |
| `ops/ci/release.py:68` | the inspect of `<registry>/<name>` with no tag (`:latest`) | **fixed** (`:main`, filtered); AC-2, AC-3 |
| `ops/ci/release.py:90`, `:92`, `:97`, `:98`, `:104` | `info`; `login` (host); `tag` (tagged both sides); `push <repo>:main` (its line now read); `logout` | sound |
| `ops/ci/deploy.py:114-130` | step 1: the run is `success`; `release.json`'s two `DIGEST`s and `git_sha` | sound |
| `ops/ci/deploy.py:133-144` | rollback: `images describe <repo>:applied-<sha>` → `image_summary.digest` | sound in form; **listed**: the field has never been read live (D-M4c.4b-2) |
| `ops/ci/deploy.py:189`, `:212-223` | es-deploy's digest arguments; `tags add <repo>@<digest>`; `tags list` and `delete` by tag name | sound |
| `ops/vm/lib/es_host/deploy.py:210-211` (`digest.pinned`) | refuses a tag or a foreign registry | sound |
| `ops/vm/lib/es_host/deploy.py:217-219`, `:409-414` | `pull` of `<registry>/<name>@<digest>` with its own login; `docker create` of the same reference | sound |
| `ops/vm/lib/es_host/deploy.py:224`, `:455-462` | `running_digest` from `.Config.Image`: the compose reference's `@sha256:…` | sound, the same kind as `release.json` |
| `ops/vm/lib/es_host/deploy.py:284-286`, `:296-305`; `compose.prod.yaml:16`, `:23`, `:68`, `:137` | `release.env`'s digests; `app` and `db` `@${digest}`; `ES_RELEASE=${ES_APP_DIGEST}` waited on as is; the caddy digest | sound |
| `ops/vm/bin/es-stack:14-35` | Compose from `release.env`, no login. The images are local, and nothing on the VM prunes images | sound |
| `ops/infra/es_infra/storage.py:74-92` | `keep-newest-10`, `keep-tagged` (`applied-`), `delete-untagged-30d`; `main` lives because DELETE matches untagged only | sound for tags. **Listed** for an index's child and attestation manifests: the docs say cleanup "don't delete images referenced by a parent manifest", but not whether children count toward `keep-newest-10`. Routed: OPEN FINDINGS, read live at M4c.10 |
| `tests/images/test_deploy_compose.py:109`, `:184-197` | the stand-in registry's `{{.Id}}` digests | sound inside the test. **Listed**: it never meets a registry, which is how this reached `main`; ADR-083 decision 6 |

## Design decisions

- There are two witnesses, the push line and the tagged inspect, and the step fails if either disagrees (ADR-083
  decisions 1 and 2).
- No permanent registry-backed test. It would need a `registry` image in the test images, or network in a test
  (I-5). ADR-083 decision 6 records this.

## Verification

- `uv run --no-sync pytest -q tests/unit/test_ci_deploy.py`: 57 passed.
- `make lint`: clean (ruff, format, mypy, `tests.lint` with `public`).
- `make pytest` on a fresh es-testdb-55471, and the PR's own checks: recorded in `docs/build/runs/M4c.9b.md`
  § Evidence report, and in the close commit's `ci:` line.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
