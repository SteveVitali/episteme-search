"""The release's images, present or pulled, as the VM's own account (Part 09 §9.1's ``es-vm@`` row "pull from the
``es`` repository", §9.9 step 4 "so a rollback or a rebuilt VM can always pull them"; M4c.10a, ADR-087).

One registry login, ``Login``: the metadata server's token for the VM's default account, ``docker --config <dir under
/run> login --username oauth2accesstoken --password-stdin https://<registry host>``, the directory removed at the end
and on a failure. ``es-deploy`` step 2 (``es_host.deploy.SystemHost``) and ``ensure`` below both use it, so the token
and the registry host cannot change for one path and not the other.

``ensure(release_dir)`` is what ``es-stack start``, ``es-drill`` (its ``images`` step) and RB-4/RB-5's raw ``compose``
steps run first (``es-images <release dir>``):

1. ``release.env`` (read as Compose reads it) names ``ES_REGISTRY``, ``ES_APP_DIGEST`` and ``ES_DB_DIGEST``; the two
   references ``<registry>/app@<digest>`` and ``<registry>/db@<digest>`` must pass ``es_host.digest.pinned``, always,
   before anything else: a tag, a malformed digest or a registry that is not an ``es`` repository is refused there.
2. Each reference is looked up in the local image store (``docker image inspect``). When both are present nothing else
   happens: no metadata read, no token, no registry connection, no change, so es-vm's boot (REQ-D1-28) keeps no
   registry dependency.
3. Only for a missing one: the project is read from the metadata server and the registry must be the VM's own
   (``us-central1-docker.pkg.dev/<that project>/es``, as ``SystemHost.registry``), refused before a token is read;
   then one login and a pull by digest of each missing reference.

The proxy's image (``compose.prod.yaml``'s public ``caddy`` pin) is not this module's: it is public, and the drill VM
never starts it. Standard library and ``es_host`` only.
"""

from __future__ import annotations

import json
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from es_host.digest import ReferenceRefused, pinned
from es_host.probe import read_env_file

__all__ = ["DOCKER", "REGION", "RUN_DIR", "ImagesFailed", "ImagesRefused", "Login", "ensure", "main", "metadata",
           "own_registry", "release_references"]  # fmt: skip

REGION = "us-central1"  # §9.9: us-central1-docker.pkg.dev/<project>/es/ (§9.1 "Location": the one region)
DOCKER = "/usr/bin/docker"
RUN_DIR = Path("/run")  # tmpfs: a login's client configuration never reaches a disk
TOKEN = "instance/service-accounts/default/token"  # noqa: S105 - the metadata path of the token, not a token
PROJECT = "project/project-id"
_METADATA = "http://metadata.google.internal/computeMetadata/v1/"

# run(argv, stdin) -> the finished process (check=False); the tests pass a recording fake.
Run = Callable[[Sequence[str], bytes | None], subprocess.CompletedProcess[bytes]]


class ImagesRefused(ValueError):
    """The release does not name two digest references in the VM's own ``es`` repository (exit 2)."""


class ImagesFailed(RuntimeError):
    """A lookup, the login or a pull failed; the message names the reference and never holds the token (exit 1)."""


def metadata(leaf: str) -> bytes:  # pragma: no cover - the VM's metadata server
    request = urllib.request.Request(_METADATA + leaf, headers={"Metadata-Flavor": "Google"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the metadata server only
        body: bytes = response.read()
        return body


def own_registry(read: Callable[[str], bytes] = metadata) -> str:
    """This VM's ``es`` repository: ``us-central1-docker.pkg.dev/<the metadata server's project>/es``."""
    return f"{REGION}-docker.pkg.dev/{read(PROJECT).decode('ascii').strip()}/es"


def _system_run(argv: Sequence[str], stdin: bytes | None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(list(argv), input=stdin, capture_output=True, timeout=900, check=False)  # noqa: S603
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(list(argv), 124, b"", b"no end within 900 s")
    except OSError as exc:  # docker absent or not executable: a failure line, not a traceback
        return subprocess.CompletedProcess(list(argv), 127, b"", f"{type(exc).__name__}: {exc.strerror}".encode())


def _tail(done: subprocess.CompletedProcess[bytes]) -> str:
    lines = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:300] if lines else ""


@dataclass
class Login:
    """One registry login as the VM's default account. ``config`` is the docker client configuration directory that
    holds it (under ``run_dir``), or None before ``login`` and after ``close``. The token goes to ``docker login``'s
    stdin only. ``login`` raises ``failed(reason)`` on a non-zero exit, or whatever ``run`` raises (``es-deploy``'s
    ``SystemHost._run`` raises ``HostError``); on any failure the directory is gone before it raises."""

    run: Run = _system_run
    read: Callable[[str], bytes] | None = None  # None: the metadata server (``metadata``, read at call time)
    docker: str = DOCKER
    run_dir: Path | None = None  # None: ``RUN_DIR``
    prefix: str = "es-docker."
    failed: Callable[[str], Exception] = ImagesFailed
    config: str | None = field(default=None, init=False)

    def login(self, registry: str) -> None:
        self.close()  # a second login replaces the first; never two directories
        argv = [self.docker, "--config", "<dir>", "login", "--username", "oauth2accesstoken", "--password-stdin",
                f"https://{registry.split('/', 1)[0]}"]  # fmt: skip
        read, run_dir = self.read or metadata, self.run_dir or RUN_DIR
        try:
            token = str(json.loads(read(TOKEN))["access_token"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise self.failed(f"the metadata server's token: {type(exc).__name__}") from None
        try:
            self.config = tempfile.mkdtemp(prefix=self.prefix, dir=run_dir)
        except OSError as exc:
            raise self.failed(f"a login directory under {run_dir}: {type(exc).__name__}") from None
        argv[2] = self.config
        try:
            done = self.run(argv, token.encode())
        except BaseException:
            self.close()
            raise
        if done.returncode:
            self.close()
            raise self.failed(f"docker login {argv[-1]}: exit {done.returncode}: {_tail(done)}")

    def args(self) -> list[str]:
        """``--config <dir>`` while logged in, else nothing (a pull then goes unauthenticated)."""
        return ["--config", self.config] if self.config else []

    def close(self) -> None:
        if self.config is not None:
            shutil.rmtree(self.config, ignore_errors=True)
            self.config = None


def release_references(release_dir: Path) -> tuple[str, tuple[str, str]]:
    """``(registry, (app reference, db reference))`` from ``release_dir/release.env``, each through ``pinned``."""
    env = read_env_file(release_dir / "release.env")
    missing = [k for k in ("ES_REGISTRY", "ES_APP_DIGEST", "ES_DB_DIGEST") if not env.get(k)]
    if missing:
        raise ImagesRefused(f"{release_dir / 'release.env'} names no {', '.join(missing)}")
    registry = env["ES_REGISTRY"]
    try:
        return registry, (pinned(registry, "app", env["ES_APP_DIGEST"]), pinned(registry, "db", env["ES_DB_DIGEST"]))
    except ReferenceRefused as refused:
        raise ImagesRefused(f"digest rule: {refused}") from None


def ensure(release_dir: Path, *, run: Run = _system_run, read: Callable[[str], bytes] = metadata,
           docker: str = DOCKER, run_dir: Path = RUN_DIR) -> str:  # fmt: skip
    """The release's two images in the local store: present ones untouched, missing ones pulled by digest under one
    login (module docstring). Returns the line ``es-images`` prints; raises ``ImagesRefused`` or ``ImagesFailed``."""
    registry, references = release_references(release_dir)
    lookup = [docker, "image", "inspect", "--format", "{{.Id}}"]
    missing = [ref for ref in references if run([*lookup, ref], None).returncode]
    if not missing:
        return "es-images: present: " + ", ".join(_short(ref) for ref in references)
    try:
        own = own_registry(read)
    except (OSError, ValueError) as exc:
        raise ImagesFailed(f"the metadata server's project: {type(exc).__name__}") from None
    if registry != own:
        raise ImagesRefused(f"{registry!r} is not this VM's es repository ({own})")
    login = Login(run, read, docker, run_dir, prefix="es-images-docker.")
    try:
        login.login(registry)
        for ref in missing:
            done = run([docker, *login.args(), "pull", "--quiet", ref], None)
            if done.returncode:
                raise ImagesFailed(f"docker pull {ref}: exit {done.returncode}: {_tail(done)}")
    finally:
        login.close()
    return "es-images: pulled " + ", ".join(_short(ref) for ref in missing)


def _short(reference: str) -> str:
    """``<image>@sha256:<12 hex>``: the line names the image and its digest, not the project."""
    name, _, digest = reference.partition("@")
    return f"{name.rsplit('/', 1)[-1]}@{digest[:19]}"


def main(argv: Sequence[str] | None = None, **options: Any) -> int:
    """``es-images <release dir>``: exit 0 present or pulled, 1 failed (the reference named), 2 refused. ``options``
    go to ``ensure`` (the tests' fakes; none on the VM)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: es-images <release dir>", file=sys.stderr)
        return 2
    # systemd's stop or es-stack.service's start timeout sends SIGTERM: exit through ``ensure``'s ``finally``, so the
    # login directory (it holds a live token until it expires) is removed.
    previous = signal.signal(signal.SIGTERM, _terminated)
    try:
        print(ensure(Path(args[0]), **options), flush=True)
    except ImagesRefused as refused:
        print(f"es-images: refused: {refused}", file=sys.stderr)
        return 2
    except ImagesFailed as failed:
        print(f"es-images: failed: {failed}", file=sys.stderr)
        return 1
    except OSError as exc:  # release.env unreadable, or the like
        print(f"es-images: failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0


def _terminated(number: int, _frame: object) -> None:
    raise SystemExit(128 + number)
