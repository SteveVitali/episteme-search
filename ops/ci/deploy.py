#!/usr/bin/env python3
"""``deploy.yml``'s four steps (Part 09 §9.9 "The workflow ``deploy.yml``"; REQ-D1-19, REQ-D1-18; ADR-077).

The operator starts the workflow on ``main`` with ``action`` (``deploy`` or ``rollback``) and ``git_sha``; its
federation step (``es-deployer@``, §9.9's claims, the operator's ``actor_id`` among them) leaves ``gcloud`` a
short-lived credential. Then:

1. *deploy:* refuse the commit unless the newest ``push`` run on ``main`` of ``ci.yml`` (the ``test`` job) and of
   ``images.yml`` for that commit both succeeded, and read the latter's artifact ``release`` (``release.json``).
   *rollback:* the digests are the images tagged ``applied-<git_sha>``; only the last five applied releases have one.
2. If the release adds migrations to the one ``es-vm`` runs (``/var/lib/es/deploy/applied.json``'s newest entry, read
   over the same login without ``sudo``; the migration files of each commit from ``git``), snapshot ``es-data`` as
   ``predeploy-<git_sha>``. No applied release, or a commit ``git`` cannot read, counts as adding them.
3. ``sudo es-deploy <app> <db> <git_sha>`` on ``es-vm`` as ``es-deployer@``, the login's one sudo rule. ``es-deploy``
   prints its JSON event lines; the job fails with it.
4. After ``deploy.applied``: tag both images ``applied-<git_sha>``, then drop every ``applied-*`` tag whose commit is
   not among the event's ``releases`` (es-deploy's last five), once that list holds five, so a rollback or a rebuilt
   VM can always pull them.

Every login to ``es-vm`` (step 2's read, step 3) is plain OpenSSH through an IAP tunnel (``gcloud compute
start-iap-tunnel … --listen-on-stdin`` as the ProxyCommand) with the run's own key: an ed25519 pair in a 0700 run
directory, its public half imported to ``es-deployer@``'s own OS Login profile with a TTL equal to the job's timeout,
and removed again at the end, whatever happened after step 1. ``gcloud compute ssh`` is not used: it reads the project
first, which ``es-deployer@`` may not (run 51837972478; M4c.9c, ADR-084).

It runs no test and no probe. Nothing is retried; a failure names its step and exits 1 (2 for a refused input).

    python3 ops/ci/deploy.py --action deploy|rollback --git-sha SHA --repo OWNER/NAME
        (GITHUB_TOKEN, ES_GCP_PROJECT and ES_GCP_ZONE from the environment)

Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

API = "https://api.github.com"
REGION = "us-central1"
VM = "es-vm"
DISK = "es-data"
ES_DEPLOY = "/opt/es/host/bin/es-deploy"
APPLIED_JSON = "/var/lib/es/deploy/applied.json"
GATING = ("ci.yml", "images.yml")  # the `test` job's workflow and `images`
ARTIFACT = "release"
KEEP = 5
GIT_SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
ZONE = re.compile(r"us-central1-[a-z]")
MIGRATION = re.compile(r"\d{4}_[a-z0-9][a-z0-9_]*\.sql")
APPLIED_TAG = re.compile(r"applied-([0-9a-f]{40})")
LOGIN = re.compile(r"sa_[0-9]{1,30}")  # OS Login's POSIX name for a service account: the form install.sh's rule checks
# The run key's life in es-deployer@'s profile: deploy.yml's `timeout-minutes` (a test reads the workflow), counted from
# the import a few minutes into the job, so a key the `finally` never removed (a SIGKILL, a lost runner) expires.
KEY_TTL_MINUTES = 150

GetJson = Callable[[str], Any]
GetBytes = Callable[[str], bytes]
Run = Callable[[list[str]], str]  # argv -> stdout; raises CommandFailed on a non-zero exit


class CommandFailed(RuntimeError):
    def __init__(self, message: str, stdout: str = "") -> None:
        super().__init__(message)
        self.stdout = stdout


class StepFailed(RuntimeError):
    def __init__(self, step: int, reason: str) -> None:
        super().__init__(f"step {step}: {reason}")
        self.step, self.reason = step, reason


def _run_directory() -> AbstractContextManager[str]:
    return tempfile.TemporaryDirectory(prefix="es-deploy-")  # mkdtemp: mode 0700, removed with what it holds


def _stderr(line: str) -> None:
    print(line, file=sys.stderr)


def login_name(answer: str) -> str:
    """The POSIX name OS Login gave ``es-deployer@`` (``gcloud compute os-login ssh-keys add --format json``): the one
    ``loginProfile.posixAccounts`` entry with ``primary`` true, or the only entry; it must be ``sa_<digits>``. Never
    logged."""
    try:
        profile = json.loads(answer)["loginProfile"]
        accounts = profile.get("posixAccounts", [])  # gcloud's JSON leaves out an empty list
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StepFailed(2, f"the key import answered no login profile ({type(exc).__name__})") from exc
    if not isinstance(accounts, list) or not all(isinstance(a, dict) for a in accounts):
        raise StepFailed(2, "the key import's login profile has no list of POSIX accounts")
    primary = [a for a in accounts if a.get("primary") is True]
    if len(primary) > 1 or (not primary and len(accounts) != 1):
        raise StepFailed(2, f"the login profile has {len(accounts)} POSIX accounts, {len(primary)} primary; not one")
    name = (primary or accounts)[0].get("username")
    if not isinstance(name, str) or not LOGIN.fullmatch(name):
        raise StepFailed(2, "the login profile's POSIX name is not an OS Login name sa_<id>")
    return name


@dataclass(frozen=True)
class Release:
    app_digest: str
    db_digest: str
    git_sha: str
    migrations: frozenset[str] | None  # None: git could not read the commit


@dataclass
class Deployer:
    repo: str
    project: str
    zone: str
    get_json: GetJson
    get_bytes: GetBytes
    run: Run
    log: Callable[[str], None] = print
    snapshots: list[str] = field(default_factory=list)  # what step 2 created (for the run's summary)
    run_directory: Callable[[], AbstractContextManager[str]] = _run_directory  # the run key's home, one per deploy
    warn: Callable[[str], None] = _stderr
    hide: Callable[[str], None] = lambda _: None  # main's SystemRun.hide: the login name never reaches the job log
    _key: Path | None = field(default=None, init=False, repr=False)  # set once ssh-keys add has been asked
    _login: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        # The ProxyCommand is a shell string: only the forms main matches may reach it (no metacharacter in either).
        if not PROJECT.fullmatch(self.project) or not ZONE.fullmatch(self.zone):
            raise ValueError("the project or zone is outside the pattern main matches")

    @property
    def registry(self) -> str:
        return f"{REGION}-docker.pkg.dev/{self.project}/es"

    @property
    def account(self) -> str:
        return "es-deployer@" + f"{self.project}.iam.gserviceaccount.com"

    def sdk_version(self) -> str:
        """The runner's Cloud SDK (``gcloud version``'s first line), so a run says which gcloud it met."""
        try:
            return (self.run(["gcloud", "version"]).strip().splitlines() or ["unknown"])[0]
        except (CommandFailed, OSError, subprocess.SubprocessError) as exc:
            return f"unknown ({type(exc).__name__}: {exc})"

    # -- step 1 ---------------------------------------------------------------------------------------------------

    def newest_main_run(self, workflow: str, git_sha: str) -> dict[str, Any] | None:
        query = urllib.parse.urlencode({"branch": "main", "event": "push", "head_sha": git_sha, "per_page": 20})
        runs = self.get_json(f"{API}/repos/{self.repo}/actions/workflows/{workflow}/runs?{query}")["workflow_runs"]
        mine = [r for r in runs if r.get("head_sha") == git_sha and r.get("head_branch") == "main"]
        return max(mine, key=lambda r: (r["run_number"], r.get("run_attempt", 1))) if mine else None

    def release_for_deploy(self, git_sha: str) -> Release:
        runs = {}
        for workflow in GATING:
            run = self.newest_main_run(workflow, git_sha)
            if run is None or run.get("status") != "completed" or run.get("conclusion") != "success":
                state = "no run" if run is None else f"{run.get('status')}/{run.get('conclusion')}"
                raise StepFailed(1, f"{workflow} on main did not succeed for {git_sha} ({state})")
            runs[workflow] = run
        artifacts = self.get_json(f"{API}/repos/{self.repo}/actions/runs/{runs['images.yml']['id']}/artifacts")
        found = [a for a in artifacts["artifacts"] if a["name"] == ARTIFACT and not a.get("expired")]
        if not found:
            raise StepFailed(1, f"images run {runs['images.yml']['id']} kept no {ARTIFACT} artifact")
        with zipfile.ZipFile(io.BytesIO(self.get_bytes(found[0]["archive_download_url"]))) as archive:
            data = json.loads(archive.read("release.json"))
        names = data.get("migrations")
        app, db = data.get("app_digest", ""), data.get("db_digest", "")
        if data.get("git_sha") != git_sha or not DIGEST.fullmatch(app) or not DIGEST.fullmatch(db):
            raise StepFailed(1, f"release.json does not name {git_sha} with two digests")
        if not isinstance(names, list) or not all(isinstance(n, str) and MIGRATION.fullmatch(n) for n in names):
            raise StepFailed(1, "release.json's migrations are not migration file names")
        return Release(app, db, git_sha, frozenset(names))

    def release_for_rollback(self, git_sha: str) -> Release:
        digests = []
        for name in ("app", "db"):
            reference = f"{self.registry}/{name}:applied-{git_sha}"
            try:
                out = self.run(["gcloud", "artifacts", "docker", "images", "describe", reference,
                                "--project", self.project, "--format=value(image_summary.digest)"]).strip()  # fmt: skip
            except CommandFailed as exc:
                raise StepFailed(1, f"{reference}: not one of the last five applied releases ({exc})") from exc
            if not DIGEST.fullmatch(out):
                raise StepFailed(1, f"{reference} has no digest")
            digests.append(out)
        return Release(digests[0], digests[1], git_sha, self.migrations_at(git_sha))

    # -- step 2 ---------------------------------------------------------------------------------------------------

    def open_login(self, directory: Path) -> None:
        """The run key: an ed25519 pair in ``directory``, its public half imported to ``es-deployer@``'s own OS Login
        profile for ``KEY_TTL_MINUTES``, and the POSIX name the import answers. Any failure is step 2's, before any
        ``ssh``."""
        key = directory / "key"
        try:
            self.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-q", "-C", "es-deploy", "-f", str(key)])
        except (CommandFailed, OSError, subprocess.SubprocessError) as exc:
            raise StepFailed(2, f"making the run key: {exc}") from exc
        self._key = key  # from here on, close_login removes it from the profile
        try:
            # --account names the OS Login user: gcloud takes it from core/account, which the federation step leaves
            # unset (the credential itself comes from the federation's credential file either way).
            answer = self.run(["gcloud", "compute", "os-login", "ssh-keys", "add", "--key-file", f"{key}.pub",
                               "--ttl", f"{KEY_TTL_MINUTES}m", "--account", self.account, "--project", self.project,
                               "--format", "json"])  # fmt: skip
        except (CommandFailed, OSError, subprocess.SubprocessError) as exc:
            raise StepFailed(2, f"importing the run key: {exc}") from exc
        self._login = login_name(answer)
        self.hide(self._login)
        self.log(f"deploy: step 2: imported a run key (expires in {KEY_TTL_MINUTES} min)")

    def close_login(self) -> None:
        """Remove the run key from the profile (best effort: a failure warns and the run keeps its exit code)."""
        key, self._key, self._login = self._key, None, None
        if key is None:
            return
        try:
            self.run(["gcloud", "compute", "os-login", "ssh-keys", "remove", "--key-file", f"{key}.pub",
                      "--account", self.account, "--project", self.project])  # fmt: skip
        except (CommandFailed, OSError, subprocess.SubprocessError) as exc:  # never hides the step's own error
            self.warn(f"deploy: warning: the run key could not be removed ({exc}); if the import took it, it expires "
                      f"{KEY_TTL_MINUTES} min after the import")  # fmt: skip

    def ssh(self, command: str) -> str:
        """``command`` on ``es-vm``: OpenSSH with the run key, through an IAP tunnel (``start-iap-tunnel`` with the
        flags ``gcloud compute ssh`` gives it; no Compute call before it connects), no terminal, the host key trusted on
        first use within the run. A failure's message and output name ``<login>``, never the POSIX name."""
        if self._key is None or self._login is None:
            raise RuntimeError("no run key: open_login comes first")
        login = self._login
        # __post_init__ matched the project and zone, so the ProxyCommand holds no shell metacharacter (a test checks).
        tunnel = (f"gcloud compute start-iap-tunnel {VM} 22 --listen-on-stdin --zone={self.zone} "
                  f"--project={self.project} --verbosity=warning")  # fmt: skip
        argv = [
            "ssh", "-n", "-F", "none", "-i", str(self._key),
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "CheckHostIP=no", "-o", "ConnectTimeout=60",
            "-o", "LogLevel=ERROR",
            "-o", f"UserKnownHostsFile={self._key.parent / 'known_hosts'}", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"HostKeyAlias={VM}",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
            "-o", f"ProxyCommand={tunnel}",
            f"{login}@{VM}", "--", command,
        ]  # fmt: skip
        try:
            return self.run(argv)
        except CommandFailed as exc:  # OpenSSH names the user in its refusal (`<user>@es-vm: Permission denied …`)
            raise CommandFailed(str(exc).replace(login, "<login>"), exc.stdout.replace(login, "<login>")) from None

    def running(self) -> str | None:
        """The commit ``es-vm`` runs: ``applied.json``'s newest entry, or None on a VM that applied none."""
        out = self.ssh(f"if test -e {APPLIED_JSON}; then cat {APPLIED_JSON}; else echo '{{}}'; fi")
        try:  # stray output from the login is step 2's failure, never a traceback (the text is not logged)
            releases = json.loads(out or "{}").get("releases") or []
            sha = releases[0].get("git_sha") if releases else None
        except (ValueError, AttributeError, TypeError, KeyError) as exc:
            raise StepFailed(2, f"applied.json did not read as JSON ({type(exc).__name__})") from exc
        return sha if isinstance(sha, str) and GIT_SHA.fullmatch(sha) else None

    def migrations_at(self, git_sha: str) -> frozenset[str] | None:
        try:
            out = self.run(["git", "ls-tree", "--name-only", f"{git_sha}:es/db/migrations"])
        except CommandFailed:
            return None
        return frozenset(n for n in out.split() if MIGRATION.fullmatch(n))

    def adds_migrations(self, release: Release) -> bool:
        running = self.running()
        if running is None or release.migrations is None:
            return True
        before = self.migrations_at(running)
        return before is None or bool(release.migrations - before)

    def snapshot(self, git_sha: str) -> None:
        name = f"predeploy-{git_sha}"
        try:
            self.run(["gcloud", "compute", "snapshots", "describe", name, "--project", self.project,
                      "--format=value(name)"])  # fmt: skip
        except CommandFailed:
            # Regional, as REQ-D1-21 and §9.10 store every snapshot (compute.py's schedule: storage_locations); without
            # the flag gcloud stores it in the multi-region "us" (D-M4c.10-9; ADR-087).
            self.run(["gcloud", "compute", "disks", "snapshot", DISK, "--zone", self.zone, "--project", self.project,
                      "--snapshot-names", name, "--storage-location", REGION])  # fmt: skip
            self.snapshots.append(name)
            self.log(f"deploy: step 2: snapshot {name} of {DISK}")
        else:
            self.log(f"deploy: step 2: {name} exists (an earlier run of this release made it)")

    # -- steps 3 and 4 --------------------------------------------------------------------------------------------

    def es_deploy(self, release: Release) -> dict[str, Any]:
        command = f"sudo {ES_DEPLOY} {release.app_digest} {release.db_digest} {release.git_sha}"
        try:
            out = self.ssh(command)
        except CommandFailed as exc:
            for line in exc.stdout.splitlines():
                self.log(line)  # es-deploy's own lines, deploy.failed among them
            raise StepFailed(3, f"es-deploy failed: {exc}") from exc
        applied = None
        for line in out.splitlines():
            self.log(line)
            with contextlib.suppress(ValueError):
                event = json.loads(line)
                if isinstance(event, dict) and event.get("event") == "deploy.applied":
                    applied = event
        if applied is None or applied.get("git_sha") != release.git_sha:
            raise StepFailed(3, "es-deploy printed no deploy.applied for this release")
        return applied

    def tag(self, release: Release, applied: dict[str, Any]) -> list[str]:
        keep = [r for r in applied.get("releases", []) if isinstance(r, str) and GIT_SHA.fullmatch(r)]
        dropped = []
        for name, digest in (("app", release.app_digest), ("db", release.db_digest)):
            repository = f"{self.registry}/{name}"
            self.run(["gcloud", "artifacts", "docker", "tags", "add", f"{repository}@{digest}",
                      f"{repository}:applied-{release.git_sha}", "--project", self.project])  # fmt: skip
            if len(keep) < KEEP:
                continue  # a rebuilt VM's short list: older tags stay pullable until five releases are applied
            listed = json.loads(self.run(["gcloud", "artifacts", "docker", "tags", "list", repository,
                                          "--project", self.project, "--format=json"]) or "[]")  # fmt: skip
            for entry in listed:
                match = APPLIED_TAG.fullmatch(str(entry.get("tag", "")).rsplit("/", 1)[-1])
                if match and match.group(1) not in keep:
                    self.run(["gcloud", "artifacts", "docker", "tags", "delete", f"{repository}:{match.group(0)}",
                              "--project", self.project, "--quiet"])  # fmt: skip
                    dropped.append(f"{name}:{match.group(0)}")
        return dropped

    def deploy(self, action: str, git_sha: str) -> dict[str, Any]:
        self.warn(f"deploy: {self.sdk_version()}")
        try:
            release = self.release_for_deploy(git_sha) if action == "deploy" else self.release_for_rollback(git_sha)
        except (urllib.error.URLError, zipfile.BadZipFile, KeyError, ValueError, TypeError, OSError) as exc:
            raise StepFailed(1, f"reading the release: {type(exc).__name__}: {exc}"[:300]) from exc
        self.log(f"deploy: step 1: {action} {git_sha}: app {release.app_digest}, db {release.db_digest}")
        with self.run_directory() as directory:
            try:
                return self.on_the_vm(action, release, Path(directory))
            finally:
                self.close_login()  # after success and after a failure at step 2, 3 or 4

    def on_the_vm(self, action: str, release: Release, directory: Path) -> dict[str, Any]:
        """Steps 2 to 4, with the run key."""
        git_sha = release.git_sha
        try:
            self.open_login(directory)
            adds = self.adds_migrations(release)
            if adds:
                self.snapshot(git_sha)
            else:
                self.log("deploy: step 2: the release adds no migration; no snapshot")
        except CommandFailed as exc:
            raise StepFailed(2, str(exc)) from exc
        applied = self.es_deploy(release)
        try:
            dropped = self.tag(release, applied)
        except CommandFailed as exc:
            raise StepFailed(4, str(exc)) from exc
        self.log(f"deploy: step 4: tagged applied-{git_sha}; dropped {dropped or 'none'}")
        return {"action": action, "git_sha": git_sha, "snapshot": self.snapshots, "dropped": dropped}


@dataclass
class SystemRun:
    """``Run`` on the runner: argv -> stdout, the command's standard error echoed with every hidden value (the OS
    Login name, once the import answers it) elided as ``<login>``, in the echo and in ``CommandFailed``'s tail."""

    hidden: list[str] = field(default_factory=list)

    def hide(self, value: str) -> None:
        self.hidden.append(value)

    def elide(self, text: str) -> str:
        for value in self.hidden:
            text = text.replace(value, "<login>")
        return text

    def __call__(self, argv: list[str]) -> str:
        # es-deploy's own bounds add up to about two hours (two pulls, the user-state copy, migrate, the health wait);
        # the job's timeout is above this one, so es-deploy, not the runner, ends a hung step.
        proc = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=8400)
        stderr = self.elide(proc.stderr)
        if stderr:
            sys.stderr.write(stderr)
        if proc.returncode != 0:
            tail = (stderr.strip().splitlines() or [""])[-1][:300]
            message = self.elide(f"{' '.join(argv[:4])}: exit {proc.returncode}: {tail}")
            raise CommandFailed(message, self.elide(proc.stdout))
        return proc.stdout


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # the artifact's signed URL is fetched without the token (and must not receive it)


def github(token: str) -> tuple[GetJson, GetBytes]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}  # fmt: skip

    def get_json(url: str) -> Any:
        if not url.startswith(API + "/"):
            raise ValueError(f"refusing a non-GitHub-API URL: {url}")
        request = urllib.request.Request(url, headers=headers)  # noqa: S310 - the host is fixed above
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.load(response)

    def get_bytes(url: str) -> bytes:
        if not url.startswith(API + "/"):
            raise ValueError(f"refusing a non-GitHub-API URL: {url}")
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:  # noqa: S310
                return bytes(response.read())
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location") if exc.code in (301, 302, 303, 307, 308) else None
            if not location or not location.startswith("https://"):
                raise
        with urllib.request.urlopen(location, timeout=60) as response:  # noqa: S310 - https, signed by GitHub
            return bytes(response.read())

    return get_json, get_bytes


def main(argv: list[str] | None = None, deployer: Deployer | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--action", required=True)
    parser.add_argument("--git-sha", required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args(argv)
    project, zone = os.environ.get("ES_GCP_PROJECT", ""), os.environ.get("ES_GCP_ZONE", "")
    problems = [
        f"action {args.action!r} is neither deploy nor rollback" if args.action not in ("deploy", "rollback") else "",
        f"git_sha {args.git_sha!r} is not a 40-hex commit" if not GIT_SHA.fullmatch(args.git_sha) else "",
        "ES_GCP_PROJECT is not a project id" if not PROJECT.fullmatch(project) else "",
        f"ES_GCP_ZONE is not a zone of {REGION}" if not ZONE.fullmatch(zone) else "",
    ]
    if any(problems):
        print("deploy: refused: " + "; ".join(p for p in problems if p), file=sys.stderr)
        return 2
    if deployer is None:
        get_json, get_bytes = github(os.environ.get("GITHUB_TOKEN", ""))
        runner = SystemRun()
        deployer = Deployer(args.repo, project, zone, get_json, get_bytes, runner, hide=runner.hide)
    try:
        summary = deployer.deploy(args.action, args.git_sha)
    except StepFailed as exc:
        print(f"deploy: failed at {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"event": "deploy.done", **summary}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
