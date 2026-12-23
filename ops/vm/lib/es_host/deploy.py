"""``es-deploy``: one release onto ``es-vm`` (Part 09 §9.9's step table; REQ-D1-19, REQ-D1-18; ADR-077).

``deploy.yml`` runs ``sudo es-deploy <app digest> <db digest> <git_sha>`` over IAP SSH as ``es-deployer@``, whose one
sudo rule is this command (``/etc/sudoers.d/es-deploy``, installed by ``install.sh``). The three arguments must match
``sha256:<64 hex>``, ``sha256:<64 hex>`` and a 40-hex commit exactly; nothing else is accepted, so a tag, a reference
into another registry or repository, a fourth argument or any other shape is refused at step 1, before the lock.

| Step | What this module does |
|---|---|
| 1 | the arguments' pattern; M4c.1's digest rule (``es_host.digest.pinned``) on ``<registry>/app`` and ``/db``, the
       registry being ``us-central1-docker.pkg.dev/<project from the metadata server>/es`` |
| 2 | ``docker login`` with the VM's own token (in a directory under ``/run``, gone at the end), pull both by digest;
       copy the release files out of the ``app`` image into ``/opt/es/releases/<git_sha>/`` with ``release.env``
       (which also names the backup bucket, ``<project>-es-backup``, for the safety records; M4c.5a);
       ``caddy validate`` (the release's pinned proxy image) and ``nft -c`` on every nftables file |
| 3 | if ``db_digest`` differs from the last applied release's (or none is applied): ``api`` stopped, so the proxy
       holds requests (at most 30 s, §9.5), ``db`` recreated and waited healthy, the old ``api`` started again;
       ``es-db-roles es_owner`` (``es-stack``'s order) |
| 4 | ``migrate_and_gate --pending`` on the new image; if any is pending, the user-state copy (the hook below) first;
       then ``migrate`` (migrations, then the gate) while the old ``api`` serves; ``es-db-roles es_api es_worker`` |
| 5 | ``api`` recreated (Compose stops the old one: uvicorn's 10 s, ``stop_grace_period`` 12 s); ``/healthz`` read
       inside the container until it reports the new digest with the gate open, at most 180 s |
| 6 | the release's Caddyfile installed into ``/var/lib/es/proxy`` (the proxy's ``/etc/caddy``) if it changed; ``proxy``
       brought up (recreated by Compose if its digest changed); otherwise, if the file changed, ``caddy reload`` |
| 7 | ``extract`` and ``worker`` recreated (jobs are fenced, Part 03 §3.8) |
| 8 | ``applied.json`` (the last five applied releases, newest first), ``/opt/es/current`` pointed at the release,
       older release directories removed, the host files compared with the release (``install.sh --check``), and
       ``deploy.applied`` logged with that comparison |

**On a failure** the run stops at that step, logs ``deploy.failed`` with the step and the reason (policy A2 matches it
in ``_Default``) and exits 1 (2 for a refusal at step 1); nothing is undone or retried. ``es-deploy`` holds
``/var/lib/es/deploy/lock`` for its whole run and refuses to start while another run holds it.

**The step-4 hook** (the contract M4c.5b implements): ``/opt/es/host/bin/es-userstate-dump``, run with no argument as
root, makes one user-state copy of Part 03 §3.11.3 (its manifest written last) and exits 0 only when that copy exists;
any other exit, or the file absent, stops the release at step 4 before ``migrate`` runs.

Standard library, ``es.clock`` and ``es_host`` only (the host carries them, ADR-071 decision 1).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from es.clock import Clock
from es_host.digest import ReferenceRefused, pinned

__all__ = [
    "CURRENT", "HEALTH_WAIT_S", "KEEP", "PROXY_DIR", "RELEASES", "STATE_DIR", "USERSTATE_COPY", "Applied", "Deploy",
    "DeployFailed", "HostError", "Release", "SystemHost", "main",
]  # fmt: skip

REGION = "us-central1"  # §9.9: us-central1-docker.pkg.dev/<project>/es/ (§9.1 "Location": the one region)
STATE_DIR = Path("/var/lib/es/deploy")
RELEASES = Path("/opt/es/releases")
CURRENT = Path("/opt/es/current")  # es-stack starts what this points at (ADR-074)
PROXY_DIR = Path("/var/lib/es/proxy")  # the proxy's /etc/caddy (compose.prod.yaml): a reload reads the file here
HOST_ENV = Path("/etc/es/host.env")  # the operator's host configuration, passed to Compose as es-stack does
HOST_LIB = Path("/opt/es/host/lib")
USERSTATE_COPY = Path("/opt/es/host/bin/es-userstate-dump")  # the step-4 hook (M4c.5b)
KEEP = 5  # applied.json and the applied-* tags: the last five applied releases (§9.9 step 4)
HEALTH_WAIT_S = 180
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")
_PROXY_IMAGE = re.compile(r"caddy:[^\s\"']+@sha256:[0-9a-f]{64}")
_PENDING = re.compile(r"^migrate_and_gate: pending: (none|\d{4}(?: \d{4})*)$", re.M)
# What a valid release directory holds (Dockerfile: /app/release, /app/es, /app/config): these files, and config/
# (install.sh installs the host tools' configuration from it).
RELEASE_FILES = ("compose.prod.yaml", "ops/Caddyfile", "ops/vm/install.sh", "es/__init__.py", "es/clock.py",
                 "es/config/edge.py")  # fmt: skip
RELEASE_DIRS = ("config",)
_HEALTHZ = (
    "import json, urllib.request, urllib.error\n"
    "try: r = urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5)\n"
    "except urllib.error.HTTPError as e: r = e\n"
    "print(json.dumps({'http': r.status, 'body': json.loads(r.read() or b'null')}))\n"
)


class DeployFailed(Exception):
    """The release stopped at ``step``; ``reason`` is logged in ``deploy.failed``."""

    def __init__(self, step: int, reason: str) -> None:
        super().__init__(f"step {step}: {reason}")
        self.step = step
        self.reason = reason


class HostError(Exception):
    """A host command failed; the message is the reason (never a token or a secret value)."""


@dataclass(frozen=True)
class Release:
    app_digest: str
    db_digest: str
    git_sha: str

    @classmethod
    def from_args(cls, argv: Sequence[str]) -> Release:
        """The strict three-argument pattern (§9.9 step 3): ``sha256:<64 hex>`` twice, then a 40-hex commit."""
        if len(argv) != 3:
            raise DeployFailed(1, f"es-deploy takes exactly three arguments, not {len(argv)}")
        app, db, sha = argv
        for name, value, pattern in (("app digest", app, _DIGEST), ("db digest", db, _DIGEST),
                                     ("git_sha", sha, _GIT_SHA)):  # fmt: skip
            if not pattern.fullmatch(value):
                raise DeployFailed(1, f"the {name} does not match its pattern (a digest or a commit only)")
        return cls(app, db, sha)


@dataclass(frozen=True)
class Applied:
    git_sha: str
    app_digest: str
    db_digest: str
    applied_at: str


class Host(Protocol):
    """What ``Deploy`` needs of the VM: ``SystemHost`` there; a recording fake in the unit tests, a subclass that maps
    the registry onto images built from the tree in the Compose test."""

    def registry(self) -> str: ...  # <region>-docker.pkg.dev/<project>/es
    def login(self, registry: str) -> None: ...
    def pull(self, reference: str) -> None: ...
    def extract(self, reference: str, dest: Path) -> None: ...  # the release files of the app image into dest
    def validate(self, release_dir: Path) -> None: ...  # caddy validate, nft -c
    def compose(self, release_dir: Path, *args: str, timeout: float = 600) -> str: ...  # stdout; HostError
    def start(self, container: str) -> None: ...  # docker start: a stopped container as it was
    def running_digest(self, release_dir: Path, service: str) -> str | None: ...  # its container's image digest
    def container(self, release_dir: Path, service: str) -> str: ...  # the running container's id, or ""
    def roles(self, *roles: str) -> None: ...  # es-db-roles
    def userstate_copy(self) -> None: ...  # the step-4 hook; HostError unless a copy was made
    def healthz(self, release_dir: Path) -> dict[str, Any] | None: ...  # {"http": status, "body": …}
    def host_files(self, release_dir: Path) -> list[str]: ...  # installed host files that differ from the release
    def log(self, event: dict[str, Any]) -> None: ...  # deploy.applied, deploy.failed: stdout and the journal
    def progress(self, event: dict[str, Any]) -> None: ...  # a step's line, stdout only (the job's log)
    def sleep(self, seconds: float) -> None: ...
    def monotonic(self) -> float: ...


class Deploy:
    def __init__(
        self, host: Host, clock: Clock, *, releases: Path = RELEASES, current: Path = CURRENT,
        state_dir: Path = STATE_DIR, proxy_dir: Path = PROXY_DIR, health_wait_s: float = HEALTH_WAIT_S,
    ) -> None:  # fmt: skip
        self.host = host
        self.clock = clock
        self.releases = releases
        self.current = current
        self.state_dir = state_dir
        self.proxy_dir = proxy_dir
        self.health_wait_s = health_wait_s

    @property
    def applied_path(self) -> Path:
        return self.state_dir / "applied.json"

    def applied(self) -> list[Applied]:
        """The last applied releases, newest first (empty before the first deploy)."""
        try:
            raw = json.loads(self.applied_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        return [Applied(**entry) for entry in raw["releases"]]

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        """One run at a time: a second run while the lock is held is refused (step 1), not queued."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.state_dir / "lock", "a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise DeployFailed(1, "another es-deploy run holds the lock") from None
            yield  # released when the file closes

    @contextlib.contextmanager
    def _step(self, step: int, action: str) -> Iterator[None]:
        self.host.progress({"event": "deploy.step", "step": step, "action": action})
        try:
            yield
        except DeployFailed:
            raise
        except (HostError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            raise DeployFailed(step, str(exc) or type(exc).__name__) from exc

    def run(self, release: Release) -> dict[str, Any]:  # noqa: PLR0915 -- §9.9's eight steps, in order
        host = self.host
        with self._step(1, "check the references"):
            registry = host.registry()
            try:
                app = pinned(registry, "app", release.app_digest)
                db = pinned(registry, "db", release.db_digest)
            except ReferenceRefused as refused:
                raise DeployFailed(1, f"digest rule: {refused}") from None
        target = self.releases / release.git_sha
        with self._step(2, "pull, copy the release files, validate"):
            host.login(registry)
            host.pull(app)
            host.pull(db)
            self._copy_release(app, registry, release, target)
            host.validate(target)
        with self._step(3, "db"):
            previous = self.applied()
            # The running db, not applied.json: a release that failed after step 3 left its own db running.
            db_changed = host.running_digest(target, "db") != release.db_digest
            if db_changed:
                serving = host.container(target, "api")
                if serving:  # the proxy holds requests while api is down (§9.5's 30 s)
                    host.compose(target, "stop", "api")
                try:
                    host.compose(target, "up", "--detach", "--no-deps", "--wait", "--wait-timeout", "120", "db")
                finally:  # the same container, the old release (`compose start` refuses: migrate's is gone)
                    if serving:
                        host.start(serving)
            host.roles("es_owner")
        with self._step(4, "migrate"):
            out = host.compose(target, "run", "--rm", "--no-deps", "migrate", "python", "-m",
                               "es.ops.migrate_and_gate", "--pending")  # fmt: skip
            found = _PENDING.search(out)
            if found is None:
                raise HostError("migrate_and_gate --pending printed no pending line")
            pending = found.group(1) != "none"
            if pending:
                host.userstate_copy()  # Part 03 §3.11.3, before any migration runs
            host.compose(target, "run", "--rm", "--no-deps", "migrate", timeout=3600)
            host.roles("es_api", "es_worker")
        with self._step(5, "api"):
            host.compose(target, "up", "--detach", "--no-deps", "api")
            self._wait_healthy(target, release.app_digest)
        with self._step(6, "proxy"):
            proxy = self._proxy(target)
        with self._step(7, "extract and worker"):
            host.compose(target, "up", "--detach", "--no-deps", "--force-recreate", "extract", "worker")
        with self._step(8, "record"):
            # The comparison first, and reported, never fatal: once applied.json lists the release, the step is done.
            try:
                differ: list[str] | None = host.host_files(target)
                files = "mismatch" if differ else "match"
            except (HostError, OSError, subprocess.SubprocessError) as exc:
                differ, files = [str(exc)[:300]], "unknown"
            entry = Applied(release.git_sha, release.app_digest, release.db_digest, self.clock.now().isoformat())
            kept = [entry, *[a for a in previous if a.git_sha != release.git_sha]][:KEEP]
            _write_atomic(self.applied_path, json.dumps({"releases": [asdict(a) for a in kept]}, indent=1) + "\n")
            self._point_current(target)
            self._prune({a.git_sha for a in kept})
            event = {
                "event": "deploy.applied", "git_sha": release.git_sha, "app_digest": release.app_digest,
                "db_digest": release.db_digest, "releases": [a.git_sha for a in kept], "db_recreated": db_changed,
                "migrations_pending": pending, "proxy": proxy, "host_files": files, "host_files_differ": differ,
            }  # fmt: skip
            host.log(event)
        return event

    def _copy_release(self, app: str, registry: str, release: Release, target: Path) -> None:
        self.releases.mkdir(parents=True, exist_ok=True)
        partial = self.releases / f".{release.git_sha}.partial"
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(mode=0o755)
        self.host.extract(app, partial)
        missing = [name for name in RELEASE_FILES if not (partial / name).is_file()]
        missing += [f"{name}/" for name in RELEASE_DIRS if not (partial / name).is_dir()]
        if missing:
            raise HostError(f"the app image carries no release files ({', '.join(missing)})")
        project = registry.split("/")[1]  # <region>-docker.pkg.dev/<project>/es
        (partial / "release.env").write_text(
            f"ES_REGISTRY={registry}\nES_APP_DIGEST={release.app_digest}\nES_DB_DIGEST={release.db_digest}\n"
            f"ES_GIT_SHA={release.git_sha}\nES_BACKUP_BUCKET={project}-es-backup\n",
            encoding="utf-8",
        )
        old = self.releases / f".{release.git_sha}.old"
        shutil.rmtree(old, ignore_errors=True)
        if target.exists():  # the same commit again (a redeploy, or a rollback to it)
            target.rename(old)
        partial.rename(target)
        shutil.rmtree(old, ignore_errors=True)

    def _wait_healthy(self, target: Path, digest: str) -> None:
        deadline = self.host.monotonic() + self.health_wait_s
        last: dict[str, Any] | None = None
        while True:
            last = self.host.healthz(target)
            body = last.get("body") if last else None
            if isinstance(body, dict) and body.get("status") == "ok" and body.get("release") == digest:
                return
            if self.host.monotonic() >= deadline:
                seen = body.get("release") or body.get("detail") if isinstance(body, dict) else None
                status = last["http"] if last else "no answer"
                raise HostError(f"/healthz did not report {digest} with the gate open within "
                                f"{self.health_wait_s:g} s (last: {status}, {seen})")  # fmt: skip
            self.host.sleep(2)

    def _proxy(self, target: Path) -> str:
        """Install the release's Caddyfile where the proxy reads it, bring the proxy up, and reload it when only the
        file changed. Returns what happened: started, recreated, reloaded or unchanged."""
        new = (target / "ops" / "Caddyfile").read_bytes()
        live = self.proxy_dir / "Caddyfile"
        changed = not live.is_file() or live.read_bytes() != new
        before = self.host.container(target, "proxy")
        if changed:
            self.proxy_dir.mkdir(parents=True, exist_ok=True)
            _write_atomic(live, new)
        self.host.compose(target, "up", "--detach", "--no-deps", "proxy")
        after = self.host.container(target, "proxy")
        if not before:
            return "started"
        if before != after:
            return "recreated"
        # Reloaded even when this run found the file in place: a run that failed at this reload left it so, and Caddy
        # keeps its running config when the file holds the same one.
        self.host.compose(target, "exec", "-T", "proxy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                          "--adapter", "caddyfile")  # fmt: skip
        return "reloaded" if changed else "unchanged"

    def _point_current(self, target: Path) -> None:
        link = self.current.with_name(f".{self.current.name}.new")
        with contextlib.suppress(FileNotFoundError):
            link.unlink()
        link.symlink_to(target)
        os.replace(link, self.current)

    def _prune(self, keep: set[str]) -> None:
        for child in self.releases.iterdir():
            if child.is_dir() and not child.is_symlink() and child.name not in keep and _GIT_SHA.fullmatch(child.name):
                shutil.rmtree(child)


def _write_atomic(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data.encode("utf-8") if isinstance(data, str) else data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


_METADATA = "http://metadata.google.internal/computeMetadata/v1/"


def _metadata(leaf: str) -> bytes:  # pragma: no cover - the VM's metadata server
    request = urllib.request.Request(_METADATA + leaf, headers={"Metadata-Flavor": "Google"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the metadata server only
        body: bytes = response.read()
        return body


class SystemHost:
    """Docker, Compose, ``nft`` and the metadata server, as root on ``es-vm`` (M4c.10 runs it there; the Compose test
    runs everything but the registry, ``nft`` and the journal)."""

    docker = "/usr/bin/docker"
    root = Path("/")  # where install.sh --check compares the host files (a scratch root in the tests)

    def __init__(self) -> None:
        self._config: str | None = None  # a docker client configuration holding this run's registry login

    def _run(self, argv: Sequence[str], *, timeout: float = 600, stdin: bytes | None = None,
             env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:  # fmt: skip
        try:
            done = subprocess.run(list(argv), input=stdin, capture_output=True, timeout=timeout, check=False, env=env)  # noqa: S603
        except subprocess.TimeoutExpired:
            raise HostError(
                f"{Path(argv[0]).name} {argv[1] if len(argv) > 1 else ''}: no end within {timeout:g} s"
            ) from None
        if done.returncode:
            tail = (done.stderr or done.stdout).decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise HostError(f"{' '.join(_shown(argv))}: exit {done.returncode}: {tail[0][:300]}")
        return done

    def registry(self) -> str:  # pragma: no cover - the metadata server
        return f"{REGION}-docker.pkg.dev/{_metadata('project/project-id').decode('ascii').strip()}/es"

    def login(self, registry: str) -> None:  # pragma: no cover - the VM's token
        token = json.loads(_metadata("instance/service-accounts/default/token"))["access_token"]
        self._config = tempfile.mkdtemp(prefix="es-deploy-docker.", dir="/run")
        self._run([self.docker, "--config", self._config, "login", "--username", "oauth2accesstoken",
                   "--password-stdin", f"https://{registry.split('/', 1)[0]}"], stdin=str(token).encode())  # fmt: skip

    def close(self) -> None:
        if self._config is not None:
            shutil.rmtree(self._config, ignore_errors=True)
            self._config = None

    def pull(self, reference: str) -> None:
        config = ["--config", self._config] if self._config else []
        self._run([self.docker, *config, "pull", "--quiet", reference], timeout=900)

    def extract(self, reference: str, dest: Path) -> None:
        cid = self._run([self.docker, "create", reference]).stdout.decode().strip()
        try:
            self._run([self.docker, "cp", f"{cid}:/app/release/.", str(dest)])
            for tree in ("es", "config"):
                self._run([self.docker, "cp", f"{cid}:/app/{tree}", str(dest / tree)])
        finally:
            subprocess.run([self.docker, "rm", "--force", cid], capture_output=True, check=False, timeout=60)  # noqa: S603

    def validate(self, release_dir: Path) -> None:
        compose_file = (release_dir / "compose.prod.yaml").read_text(encoding="utf-8")
        found = _PROXY_IMAGE.search(compose_file)
        if found is None:
            raise HostError("compose.prod.yaml pins no proxy image by digest")
        caddyfile = f"{release_dir / 'ops' / 'Caddyfile'}:/etc/caddy/Caddyfile:ro"
        self._run([self.docker, "run", "--rm", "--network", "none", "--env", "ES_TLS_ISSUER=acme",
                   "--env", f"ES_ACME_DIR={STAGING}", "--volume", caddyfile, found.group(0),
                   "caddy", "validate", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"],
                  timeout=300)  # fmt: skip
        self.nft_check(sorted((release_dir / "ops" / "vm" / "nftables").glob("*.nft")))

    def nft_check(self, files: Sequence[Path]) -> None:  # pragma: no cover - the VM's nft
        for path in files:
            self._run(["/usr/sbin/nft", "--check", "--file", str(path)])

    def compose_args(self, release_dir: Path) -> list[str]:
        args = [self.docker, "compose", "--project-directory", str(release_dir),
                "--file", str(release_dir / "compose.prod.yaml"),
                "--env-file", str(release_dir / "release.env")]  # fmt: skip
        if HOST_ENV.is_file():
            args += ["--env-file", str(HOST_ENV)]
        return args

    def compose(self, release_dir: Path, *args: str, timeout: float = 600) -> str:
        return self._run([*self.compose_args(release_dir), *args], timeout=timeout).stdout.decode("utf-8", "replace")

    def container(self, release_dir: Path, service: str) -> str:
        return self.compose(release_dir, "ps", "--quiet", service).strip()

    def start(self, container: str) -> None:
        self._run([self.docker, "start", container], timeout=120)

    def running_digest(self, release_dir: Path, service: str) -> str | None:
        """The digest in the reference its container was created from (``<registry>/<name>@sha256:…``), or None."""
        container = self.container(release_dir, service)
        if not container:
            return None
        image = self._run([self.docker, "inspect", "--format", "{{.Config.Image}}", container]).stdout.decode().strip()
        found = re.search(r"@(sha256:[0-9a-f]{64})$", image)
        return found.group(1) if found else None

    def roles(self, *roles: str) -> None:  # pragma: no cover - the VM's es-db-roles
        env = {**os.environ, "PYTHONPATH": str(HOST_LIB)}
        self._run(["/usr/bin/python3", "-P", "/opt/es/host/bin/es-db-roles", *roles], env=env)

    def userstate_copy(self) -> None:
        if not USERSTATE_COPY.is_file():
            raise HostError(f"the user-state copy {USERSTATE_COPY} is not installed (Part 03 §3.11.3; RB-10)")
        env = {**os.environ, "PYTHONPATH": str(HOST_LIB)}
        self._run([str(USERSTATE_COPY)], env=env, timeout=1800)

    def healthz(self, release_dir: Path) -> dict[str, Any] | None:
        try:
            out = self.compose(release_dir, "exec", "-T", "api", "python", "-c", _HEALTHZ, timeout=30)
        except HostError:
            return None  # not up yet
        try:
            answer: dict[str, Any] = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None
        return answer

    def host_files(self, release_dir: Path) -> list[str]:
        done = subprocess.run(["/bin/bash", str(release_dir / "ops" / "vm" / "install.sh"), "--root", str(self.root),  # noqa: S603
                               "--files-only", "--check", str(release_dir)], capture_output=True, timeout=120,
                              check=False)  # fmt: skip
        if done.returncode not in (0, 1):
            raise HostError(f"install.sh --check: exit {done.returncode}")
        return [line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip()]

    def log(self, event: dict[str, Any]) -> None:  # pragma: no cover - the journal
        line = json.dumps(event, sort_keys=True, separators=(",", ":"))
        print(line, flush=True)
        _journal(line, error=event.get("event") == "deploy.failed")

    def progress(self, event: dict[str, Any]) -> None:
        print(json.dumps(event, sort_keys=True, separators=(",", ":")), flush=True)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def monotonic(self) -> float:
        return time.monotonic()


def _shown(argv: Sequence[str]) -> list[str]:
    """A command for a reason: the program's name and its first words, without this host's paths (Compose's file
    options) or an inline script."""
    words = [Path(argv[0]).name]
    skip = False
    for arg in argv[1:]:
        if skip:
            skip = False
        elif arg in ("--project-directory", "--file", "--env-file", "--config"):
            skip = True
        else:
            words.append(arg if len(arg) <= 80 else arg[:77] + "...")
    return words[:12]


def _journal(line: str, *, error: bool) -> None:  # pragma: no cover - the VM's journal (the Ops Agent ships it)
    import logging.handlers  # noqa: PLC0415

    handler = logging.handlers.SysLogHandler(address="/dev/log")
    handler.ident = "es-deploy: "
    level = logging.ERROR if error else logging.INFO
    handler.emit(logging.LogRecord("es-deploy", level, __file__, 0, line, None, None))
    handler.close()


def _interrupted(number: int, _frame: object) -> None:
    raise HostError(f"interrupted by {signal.Signals(number).name}")  # inside a step: DeployFailed(step)


def failed_event(failure: DeployFailed, argv: Sequence[str]) -> dict[str, Any]:
    """``deploy.failed``: the step and the reason; the commit only when it matched its pattern (no raw argument)."""
    event: dict[str, Any] = {"event": "deploy.failed", "severity": "ERROR", "step": failure.step,
                             "reason": failure.reason[:500]}  # fmt: skip
    if len(argv) == 3 and _GIT_SHA.fullmatch(argv[2]):
        event["git_sha"] = argv[2]
    return event


def main(argv: Sequence[str] | None = None, host: Host | None = None, clock: Clock | None = None,
         **paths: Any) -> int:  # fmt: skip
    """``es-deploy <app digest> <db digest> <git_sha>``: exit 0 applied, 1 failed at a step, 2 refused at step 1."""
    argv = list(sys.argv[1:] if argv is None else argv)
    system = None
    if host is None:  # pragma: no cover - the VM
        from es.clock import SYSTEM_CLOCK  # noqa: PLC0415  # the wall clock only in the VM's entry

        host = system = SystemHost()
        clock = SYSTEM_CLOCK
    if clock is None:
        raise ValueError("a host without a clock")
    deploy = Deploy(host, clock, **paths)
    # A dropped SSH session, a cancelled job, ^C: the running step fails with deploy.failed instead of vanishing.
    handlers = {
        number: signal.signal(number, _interrupted) for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    }
    try:
        with contextlib.ExitStack() as stack:
            release = Release.from_args(argv)
            try:
                stack.enter_context(deploy.locked())
            except OSError as exc:
                raise DeployFailed(1, f"the state directory: {exc}") from exc
            deploy.run(release)
    except DeployFailed as failure:
        host.log(failed_event(failure, argv))
        return 2 if failure.step == 1 else 1
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        if system is not None:
            system.close()
    return 0
