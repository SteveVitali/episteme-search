# ADR-083: M4c.9b: the release push reads the digest of the tag it pushed

- **Status:** Accepted
- **Date:** 2026-12-24
- **Ticket:** M4c.9b
- **Requirement ids:** none owned; cited REQ-D1-18 (deploy by digest from the project's `es` repository) and
  REQ-D1-19 (the release path)
- **Spec:** Part 09 §9.9 (**Build**; `deploy.yml` steps 1 and 4; `es-deploy` steps 1–2); amends ADR-077 decision 9 by
  addition (ADR-077 is not edited)

## Context

`images` run 51530027098 ran on `main` @ 5893fd5 (PR #81's merge) on 2026-12-24 and failed in "Push by digest and
write release.json (main only)". `ops/ci/release.py` tagged `<registry>/app:main` and `docker push` exited 0. Then
`digest_of` ran `docker image inspect --format {{json .RepoDigests}} <registry>/app`, with no tag. Docker reads an
untagged reference as `:latest`, so the step failed with "No such image: …/es/app:latest". The loop stopped there:
`db` was not pushed, no `release.json` was written, and HUMAN-H18 item 3 had no release to deploy.

The unit fake hid this. `tests/unit/test_ci_deploy.py`'s `Docker` answered an inspect of any reference. It modelled no
tag resolution, so the push test pinned the untagged argv as correct. No off-cloud test pushes to a registry and
reads a digest back. The Compose test's stand-in registry uses local image ids for digests (ADR-077 decision 14), so
`release.py` first met a real registry on `main`.

The local reproduction (AC-5, 2026-12-24T07:19Z, Docker 29.1.3 on the containerd image store, driver `overlayfs`,
a throwaway `registry` container on `localhost`) showed two more facts:

- On the containerd store, `RepoDigests` of the pushed image also lists the unpushed local name
  (`es-m4c9b@sha256:…`), so the filter on the pushed repository is needed.
- The push's digest was an OCI image index (BuildKit's attestation manifest beside the image), and it equalled the
  tagged inspect's entry for the repository.

## Decision

1. **The inspect names the pushed tag.** `digest_of(run, repository, tag)` inspects `f"{repository}:{tag}"` and keeps
   the `RepoDigests` entries that start with `repository + "@"`. An entry never carries a tag. Exactly one is required,
   and it must match `DIGEST`. `push` passes `MOVING_TAG` (`main`).
2. **The push's own digest line is required, and the two must agree.** `docker push`'s standard output carries
   `<tag>: digest: sha256:<64 hex> size: <n>` (`pushed_digest`). Exactly one such line, for the pushed tag, is
   required: no line, two lines, or a line for another tag fails the step. If the inspect's digest differs from it,
   the step fails and names both. The reason: on the containerd store `RepoDigests` can name a tagged image before any
   push, so only the push's line proves the push. The inspect keeps the repository filter as the second witness.
   Either failure writes no `release.json`, and the `finally` still logs out.
3. **The engine is logged.** Before the login the script writes `release: docker <ServerVersion> <Driver>` to standard
   error once (`docker info --format '{{.ServerVersion}} {{.Driver}}'`). The line names no registry host. On the classic
   store the driver reads `overlay2`, on the containerd store `overlayfs`. So a run says which image store produced
   the digest, and AC-7's live read can say it too.
4. **Nothing else about the push changes.** It pushes the same images, under the same `MOVING_TAG`, with the same
   `REGISTRY` rule. The login and logout are the same, the token goes on standard input only, and `release.json` has
   the same keys. No workflow file changes.
5. **The fake models tag resolution.** A name with no tag and no digest resolves to `:latest`. An inspect or push of
   a reference that no `docker tag` call created raises, as `system_run` does on Docker's exit 1. `RepoDigests`
   answers on the reference with its tag stripped. A push prints one digest line for the pushed tag. One test fails
   if the inspect argv drops `:{tag}`; four mutations were each caught by a test other than the converted pin.
6. **No permanent registry-backed test.** One would need a `registry` image in the test images and a push in CI's
   `images` job, or a network pull in a test (I-5). The fake's tag resolution, the two-witness check and AC-5's
   recorded run cover the defect. The live read of the first `images` run on `main` after landing is D-M4c.9b-1.

### The audit (deliverable 3), in short

The full table is in `docs/build/runs/M4c.9b.md` § Audit. There is one fix, `release.py`'s untagged inspect
(decision 1). These rows are sound: `images.yml`'s local tags `es-app:ci` and `es-db:ci`; `release.json` and
`deploy.py`'s step 1 (`DIGEST` on both); the rollback's `describe <repo>:applied-<sha>`; step 4's
`tags add <repo>@<digest>`; `es-deploy`'s `pinned`, its pull by digest, `docker create` on that reference,
`running_digest` from `.Config.Image`, and `/healthz`'s `ES_RELEASE`; and `es-stack` (the images are already local).
Two rows are listed:

- The cleanup policy against an index's child and attestation manifests. Artifact Registry's documentation says
  cleanup "don't delete images referenced by a parent manifest", but not whether children count toward
  `keep-newest-10`. Routed to an OPEN FINDINGS line and to the live read at M4c.10.
- The rollback field `image_summary.digest`, never read live. Already owed by D-M4c.4b-2.

The Compose test's `{{.Id}}` stand-in is self-consistent (one string travels the whole path), but it never meets a
registry. That gap is decision 6's.

## Consequences

- The first `images` run on `main` after this lands writes `release.json` with the registry's digest of each pushed
  tag: a manifest digest on the classic store, an index digest on containerd. Both are what `docker pull
  <repo>@<digest>` and `gcloud artifacts docker tags add <repo>@<digest>` accept.
- 5893fd5 never deploys: a re-run of 51530027098 runs the old script. The first deployable commit is this PR's merge
  or a later one.
- A Docker that changes `docker push`'s digest line fails the step loudly rather than writing an unproven digest.
- One case was not reproduced. If a containerd store ever pushes one platform's manifest from a local index while
  `RepoDigests` names the index, the two witnesses differ. The step then fails and names both, rather than writing
  either. AC-5's single-platform build did not hit it.

## Alternatives considered

- **Inspect the tag only (no push line).** This was enough for run 51530027098. It loses the proof of the push on the
  containerd store, where `RepoDigests` can name a digest no push produced. Rejected.
- **Parse the push line only.** That has one witness and no repository filter. Rejected: the two together cost one
  regex.
- **`docker buildx imagetools inspect` or `gcloud artifacts docker images describe` after the push.** That is a
  second registry round trip and a new credential path for `es-ci@`. Rejected as out of scope ("what is pushed or
  where" is unchanged).

## Revisit trigger

- AC-7's live read (D-M4c.9b-1) finds `release.json` absent or a digest `docker pull` refuses.
- A Docker release changes `docker push`'s `<tag>: digest: … size: …` line, or `RepoDigests`' form.
- The `images` job moves to a builder that pushes itself (e.g. `docker buildx build --push`), which returns the
  digest in its metadata file instead.
