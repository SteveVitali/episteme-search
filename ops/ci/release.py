#!/usr/bin/env python3
"""``images`` on ``main``: push ``app`` and ``db`` by digest and write ``release.json`` (Part 09 §9.9 "Build"; spec
§11.6; REQ-D1-18, REQ-D1-19; ADR-077).

The job has built and tested ``es-app:ci`` and ``es-db:ci``; its federation step (``es-ci@``, by the claims of §9.9's
table) hands this script a short-lived access token through the environment (``ES_ACCESS_TOKEN``), never on a command
line. The script logs Docker in to the registry's host with it, pushes each image under the moving tag ``main`` (so
the digest the previous merge pushed becomes untagged, and the repository's cleanup policy keeps the 10 newest and
deletes untagged ones at 30 days), reads the digest the registry gave, logs out, and writes

    release.json = {"app_digest": "sha256:…", "db_digest": "sha256:…", "git_sha": "<40 hex>", "migrations": [...]}

The digest is the one of the tag it pushed (ADR-083, amending ADR-077 decision 9): ``docker push``'s own line
``main: digest: sha256:… size: <n>``, exactly one, which must equal what ``docker image inspect <repository>:main``
names in ``RepoDigests`` for that repository. Never an untagged name: Docker reads one as ``:latest``, which this
script never creates (``images`` run 51530027098). The runner's Docker server version and storage driver go to
standard error first, so a run says which image store produced the digest.

``migrations`` is the release's migration files (``es/db/migrations/NNNN_<name>.sql``) by name; ``deploy.yml`` reads
it to decide its step-2 snapshot. Nothing secret is in the file. The workflow keeps it as the run's artifact
``release``.

    python3 ops/ci/release.py --registry us-central1-docker.pkg.dev/<project>/es --git-sha SHA --out release.json

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = REPO_ROOT / "es" / "db" / "migrations"
IMAGES = {"app": "es-app:ci", "db": "es-db:ci"}
MOVING_TAG = "main"
REGISTRY = re.compile(r"us-central1-docker\.pkg\.dev/[a-z][a-z0-9-]{4,28}[a-z0-9]/es")
GIT_SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MIGRATION = re.compile(r"\d{4}_[a-z0-9][a-z0-9_]*\.sql")
PUSHED = re.compile(r"^(\S+): digest: (sha256:[0-9a-f]{64}) size: \d+$", re.MULTILINE)  # push's digest line

Run = Callable[[list[str], str | None], str]  # argv, stdin -> stdout; raises on a non-zero exit


def system_run(argv: list[str], stdin: str | None = None) -> str:
    proc = subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = (proc.stderr.strip().splitlines() or [""])[-1][:300]
        raise RuntimeError(f"{' '.join(argv[:3])}: exit {proc.returncode}: {tail}")
    return proc.stdout


def migrations(directory: Path = MIGRATIONS) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if MIGRATION.fullmatch(p.name))


def digest_of(run: Run, repository: str, tag: str) -> str:
    """The registry's digest of ``repository:tag``, from its ``RepoDigests`` entries for ``repository`` (an entry is
    ``<repository>@sha256:…`` and never carries a tag); exactly one, or the release stops."""
    reference = f"{repository}:{tag}"
    found = json.loads(run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference], None))
    digests = {entry.split("@", 1)[1] for entry in found or [] if entry.startswith(repository + "@")}
    if len(digests) != 1 or not DIGEST.fullmatch(next(iter(digests))):
        raise RuntimeError(f"no single registry digest for {reference}: {sorted(digests)}")
    return str(digests.pop())


def pushed_digest(output: str, tag: str, name: str) -> str:
    """The digest ``docker push`` printed for ``name``'s ``tag``: its one line ``<tag>: digest: sha256:… size: <n>``."""
    lines = PUSHED.findall(output)
    if len(lines) != 1 or lines[0][0] != tag:
        found = [line_tag for line_tag, _ in lines]
        raise RuntimeError(f"{name}: docker push printed digest lines for {found}, not one for the tag {tag}")
    return str(lines[0][1])


def push(run: Run, registry: str, token: str, git_sha: str, migration_names: list[str]) -> dict[str, object]:
    if not REGISTRY.fullmatch(registry):
        raise ValueError(f"not the project's es repository: {registry}")
    if not GIT_SHA.fullmatch(git_sha):
        raise ValueError(f"not a commit: {git_sha}")
    host = registry.split("/", 1)[0]
    engine = run(["docker", "info", "--format", "{{.ServerVersion}} {{.Driver}}"], None).strip()
    print(f"release: docker {engine}", file=sys.stderr)  # the server version and storage driver; no host
    run(["docker", "login", "--username", "oauth2accesstoken", "--password-stdin", f"https://{host}"], token)
    try:
        digests = {}
        for name, local in IMAGES.items():
            repository = f"{registry}/{name}"
            run(["docker", "tag", local, f"{repository}:{MOVING_TAG}"], None)
            pushed = pushed_digest(run(["docker", "push", f"{repository}:{MOVING_TAG}"], None), MOVING_TAG, name)
            digest = digest_of(run, repository, MOVING_TAG)
            if digest != pushed:
                raise RuntimeError(f"{repository}:{MOVING_TAG}: the push printed {pushed}, RepoDigests names {digest}")
            digests[name] = digest
    finally:
        run(["docker", "logout", f"https://{host}"], None)
    return {"app_digest": digests["app"], "db_digest": digests["db"], "git_sha": git_sha, "migrations": migration_names}


def main(argv: list[str] | None = None, run: Run = system_run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--registry", required=True)
    parser.add_argument("--git-sha", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("ES_ACCESS_TOKEN", "")
    if not token:
        print("release: no ES_ACCESS_TOKEN (the federation step's output)", file=sys.stderr)
        return 1
    release = push(run, args.registry, token, args.git_sha, migrations())
    args.out.write_text(json.dumps(release, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(release))
    return 0


if __name__ == "__main__":
    sys.exit(main())
