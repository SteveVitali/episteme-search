"""The ``es-deploy`` Compose test (Part 09 §9.9; REQ-D1-19; M4c.4b AC-2, AC-6's local half; ADR-077).

``deploy.yml``'s steps 2 to 4 (``ops/ci/deploy.py``) drive ``es-deploy`` (``es_host.deploy``, its eight steps as on
the VM) against a real Compose project: ``compose.prod.yaml`` as each release copies it out of its own ``app`` image,
the images built from this tree, the proxy on ``tls internal`` at a loopback port. What stands in for the VM, and why:

- *the registry*: each release's ``app`` and ``db`` are images derived here from the built ones (a label, or one
  changed file), so each has its own ``sha256:`` id, which stands for the registry digest; ``ComposeHost`` maps an id
  to its local tag (an override file per release) and "pulls" only an id it built;
- ``gcloud`` (snapshots, tags, the run key's OS Login profile), ``ssh`` through IAP and ``git ls-tree``: a recording
  fake (``tests.support.oslogin`` for the key and the logins, M4c.9c), so the pre-deploy snapshot is *requested* only
  when a release adds migrations, a login needs the run's imported key, and the ``applied-*`` tags are the fake
  registry's;
- the backup bucket: a directory (the store port's, §3.11.1), which ``migrate``'s gate reads and ``api`` writes; the
  step-4 user-state copy is ``es-userstate-dump``'s own function (``es_host.userstate.main``), its ``pg_dump`` run
  in the release's ``db`` container and its objects written to that directory, so a release that adds a migration
  holds a copy there before its ``migrate`` runs (M4c.5b; D-M4c.4b-3). ``migrate``'s gate opens ``serving_gate``,
  which step 5 waits on;
- the worker: production mode on a network with ``db`` and no way out, so it reaches no vendor (a drill starts no
  worker, so drill mode no longer stands in for that);
- ``nft -c`` needs root and the VM's kernel: recorded here (the ``images`` job checks every ``.nft`` file);
- ``install.sh --files-only`` into a scratch root is "the installed host files" that step 8 compares; the root is
  the test's uid's, not root's, so the proxy's directory is opened to be entered there (``tests.support.scratch_host``;
  ADR-089).

The sequence: a first release; a second (new ``app`` and ``db``) under load, with a 5 s request that completes and a
15 s request that is cut at the restart, and requests held or failed only between step 3 and step 6; one release
failing at each of steps 1, 2, 4, 5, 6 and 8, each stopping there with ``deploy.failed`` naming the step; a rollback
to the release before; then ``es-probe``'s checks 4 to 9 through the proxy (checks 1 to 3 need the public name).
Steps 3 and 7 fail only in the unit tests' fake host (``tests/unit/test_es_deploy.py``): here a db that never becomes
healthy costs Compose's two-minute wait, and ``up`` of a crashing worker succeeds.

The ``nightly`` workflow's ``deploy`` job runs it under the journald driver; Docker Desktop has none
(``ES_COMPOSE_LOG_DRIVER=local``):
``ES_APP_IMAGE=es-app:ci ES_DB_IMAGE=es-db:ci uv run pytest -m compose tests/images/test_deploy_compose.py``.
About twelve minutes.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import tomllib
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from es_host import db_roles, gcp_token, userstate
from es_host import deploy as es_deploy
from es_host.deploy import HostError, SystemHost
from es_host.probe import Probe, SystemNet
from es_host.secrets import write

from es.clock import SYSTEM_CLOCK
from tests.images.test_prod_compose import TOKEN, _payloads
from tests.support.loader import load_script
from tests.support.oslogin import OsLogin
from tests.support.pins import REPO_ROOT
from tests.support.scratch_host import install_host_files

pytestmark = pytest.mark.compose

ci_deploy = load_script("ops/ci/deploy.py")

PROJECT = "es-deploy-test"
GCP_PROJECT = "es-deploy-test"
REGISTRY = f"us-central1-docker.pkg.dev/{GCP_PROJECT}/es"
BRAND = tomllib.loads((REPO_ROOT / "config/brand.toml").read_text(encoding="utf-8"))
HOST = str(urllib.parse.urlsplit(BRAND["public_base_url"]).hostname)
SITE = REPO_ROOT / "tests/images/deploy_site"
MIGRATIONS = sorted(p.name for p in (REPO_ROOT / "es/db/migrations").glob("*.sql"))
FAILING_MIGRATION = f"{len(MIGRATIONS) + 1:04d}_deploy_test_fails.sql"
HEALTH_WAIT_S = 60  # es-deploy's 180 s is for the VM; a release that never answers fails sooner here
REFUSING_ENTRYPOINT = 'ENTRYPOINT ["/bin/sh", "-c", "case \\"$*\\" in *es.api*) exit 3;; esac; exec \\"$@\\"", "sh"]'


def _required(name: str) -> str:
    return os.environ.get(name) or pytest.fail(
        f"{name} is not set: the Compose test runs on images built from the tree"
    )


def _sha(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()  # noqa: S324 -- a 40-hex stand-in for a commit


def _derive(base: str, tag: str, files: dict[str, bytes] | None = None, extra: str = "") -> str:
    """An image from ``base`` with its own id (a label), the given files copied in, and ``extra`` lines."""
    with tempfile.TemporaryDirectory() as context:
        lines = [f"FROM {base}", f"LABEL es.deploy-test.release={tag.rsplit(':', 1)[1]}"]
        for n, (target, data) in enumerate((files or {}).items()):
            (Path(context) / f"f{n}").write_bytes(data)
            lines.append(f"COPY --chown=10001:10001 f{n} {target}")
        (Path(context) / "Dockerfile").write_text("\n".join([*lines, extra, ""]), encoding="utf-8")
        build = ["docker", "build", "--quiet", "--tag", tag, context]
        built = subprocess.run(build, capture_output=True, text=True, check=False)
        if built.returncode:
            pytest.fail(f"docker build {tag}: {built.stderr[-2000:]}")
    # A stopped container holds the image for the test's length: an image pruner on the host (`image prune -a`)
    # removes only images that no container uses.
    holder = ["docker", "create", "--label", "es.deploy-test=hold", tag, "true"]
    subprocess.run(holder, capture_output=True, check=True)
    inspect = ["docker", "image", "inspect", "--format", "{{.Id}}", tag]
    return subprocess.run(inspect, capture_output=True, text=True, check=True).stdout.strip()


@dataclass(frozen=True)
class Rel:
    app: str
    db: str
    sha: str
    migrations: tuple[str, ...] = tuple(MIGRATIONS)


@dataclass
class World:
    run_dir: Path
    root: Path  # the scratch host: releases, current, state, proxy file, installed host files
    port: int
    tags: dict[str, str] = field(default_factory=dict)  # image id -> local tag
    releases: dict[str, Rel] = field(default_factory=dict)  # name -> release
    events: list[dict[str, Any]] = field(default_factory=list)  # deploy.applied / deploy.failed
    steps: list[tuple[float, str, int]] = field(default_factory=list)  # (monotonic, commit, step)
    calls: list[tuple[str, ...]] = field(default_factory=list)  # compose commands and the user-state copy
    snapshots: list[str] = field(default_factory=list)  # what deploy.yml's step 2 requested
    registry_tags: dict[str, dict[str, str]] = field(default_factory=dict)  # repository -> tag -> digest
    nft: list[str] = field(default_factory=list)
    at_api_restart: Callable[[], None] | None = None
    commit: str = ""
    context: ssl.SSLContext | None = None

    @property
    def paths(self) -> dict[str, Any]:
        return {"releases": self.root / "opt/es/releases", "current": self.root / "opt/es/current",
                "state_dir": self.root / "var/lib/es/deploy", "proxy_dir": self.root / "var/lib/es/proxy",
                "health_wait_s": HEALTH_WAIT_S}  # fmt: skip

    @property
    def bucket(self) -> Path:
        return self.run_dir / "bucket"

    def manifests(self) -> list[str]:
        return userstate.DirectoryStore(self.bucket).list(userstate.MANIFESTS)

    def applied(self) -> list[str]:
        path = self.paths["state_dir"] / "applied.json"
        return [r["git_sha"] for r in json.loads(path.read_text())["releases"]] if path.is_file() else []

    def psql(self, script: str) -> None:
        command = db_roles.psql_command(f"{PROJECT}-db-1")
        command[0] = "docker"
        subprocess.run(command, input=script.encode(), check=True, capture_output=True)


class ComposeHost(SystemHost):
    """``SystemHost`` with the registry, the roles' script, the user-state copy, ``nft`` and the journal swapped for
    the test's (see the module docstring); Docker, Compose, ``caddy validate`` and ``install.sh --check`` are real."""

    docker = "docker"

    def __init__(self, world: World) -> None:
        super().__init__()
        self.world = world
        self.root = world.root

    def _run(self, argv: Any, *, timeout: float = 600, stdin: bytes | None = None,
             env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:  # fmt: skip
        if env is None and list(argv[1:2]) == ["compose"]:  # the VM's mode (es-stack); the test process's is test
            env = {**os.environ, "ES_MODE": "production"}
        return super()._run(argv, timeout=timeout, stdin=stdin, env=env)

    def registry(self) -> str:
        return REGISTRY

    def login(self, registry: str) -> None:
        assert registry == REGISTRY

    def pull(self, reference: str) -> None:
        if reference.split("@", 1)[1] not in self.world.tags:
            raise HostError(f"docker pull {reference}: exit 1: manifest unknown")

    def extract(self, reference: str, dest: Path) -> None:
        super().extract(self.world.tags[reference.split("@", 1)[1]], dest)

    def running_digest(self, release_dir: Path, service: str) -> str | None:
        """The id of the local image its container runs (the stand-in for a digest; see ``pull``)."""
        container = self.container(release_dir, service)
        if not container:
            return None
        image = self._run([self.docker, "inspect", "--format", "{{.Config.Image}}", container]).stdout.decode().strip()
        return next((digest for digest, tag in self.world.tags.items() if tag == image), None)

    def nft_check(self, files: Any) -> None:
        self.world.nft.extend(str(f) for f in files)

    def compose_args(self, release_dir: Path) -> list[str]:
        env = dict(line.split("=", 1) for line in (release_dir / "release.env").read_text().splitlines() if line)
        app, db = self.world.tags[env["ES_APP_DIGEST"]], self.world.tags[env["ES_DB_DIGEST"]]
        driver = {"driver": os.environ.get("ES_COMPOSE_LOG_DRIVER", "journald")}
        proxy_dir = self.world.paths["proxy_dir"]
        override = f"""\
services:
  db:
    image: {db}
    volumes: !override ["pgdata:/var/lib/postgresql"]
    networks: [data, quiet]
    logging: {json.dumps(driver)}
  migrate:
    image: {app}
    environment: {{ES_SAFETY_DIR: /run/es-backup}}
    volumes: ["{self.world.bucket}:/run/es-backup"]
    logging: {json.dumps(driver)}
  api:
    image: {app}
    environment: {{ES_TEST_SLEEP_ROUTE: "1", PYTHONPATH: "/test:/app", ES_SAFETY_DIR: /run/es-backup}}
    volumes: ["{SITE}:/test:ro", "{self.world.bucket}:/run/es-backup"]
    logging: {json.dumps(driver)}
  worker:
    image: {app}
    environment: {{ES_SAFETY_DIR: /run/es-backup}}
    volumes: ["{self.world.bucket}:/run/es-backup"]
    networks: !override [quiet]
    logging: {json.dumps(driver)}
  extract: {{image: {app}, logging: {json.dumps(driver)}}}
  proxy:
    environment: {{ES_TLS_ISSUER: internal}}
    ports: !override ["127.0.0.1:{self.world.port}:443"]
    volumes: !override ["caddydata:/data", "{proxy_dir}:/etc/caddy:ro"]
    logging: {json.dumps(driver)}
volumes:
  pgdata: {{}}
  caddydata: {{}}
networks:
  quiet: {{internal: true}}
"""
        path = self.world.run_dir / f"override-{release_dir.name}.yaml"
        path.write_text(override, encoding="utf-8")
        (self.world.run_dir / "test.env").write_text(f"ES_RUN_DIR={self.world.run_dir}\n", encoding="utf-8")
        args = super().compose_args(release_dir)
        return [*args[:2], "--project-name", PROJECT, *args[2:], "--file", str(path),
                "--env-file", str(self.world.run_dir / "test.env")]  # fmt: skip

    def compose(self, release_dir: Path, *args: str, timeout: float = 600) -> str:
        if args[:4] == ("up", "--detach", "--no-deps", "api") and self.world.at_api_restart is not None:
            self.world.at_api_restart()
        self.world.calls.append(args)
        return super().compose(release_dir, *args, timeout=timeout)

    def roles(self, *roles: str) -> None:
        self.world.psql(db_roles.alter_statements(roles, self.world.run_dir))

    def userstate_copy(self) -> None:
        """``es-userstate-dump``: the release's db container, the bucket's directory (see the module docstring)."""
        self.world.calls.append(("userstate-copy",))
        pg = userstate.Postgres(("docker", "exec", "-i", f"{PROJECT}-db-1"), "es")
        if userstate.main(pg, userstate.DirectoryStore(self.world.bucket)):
            raise HostError("es-userstate-dump: exit 1")

    def log(self, event: dict[str, Any]) -> None:
        self.world.events.append(event)
        print(json.dumps(event), flush=True)

    def progress(self, event: dict[str, Any]) -> None:
        self.world.steps.append((time.monotonic(), self.world.commit, int(event["step"])))


class LocalDeployer(ci_deploy.Deployer):  # type: ignore[misc,name-defined]
    """deploy.yml's steps on the fake ``gcloud``; step 1's GitHub reads are the unit tests' (the release is given)."""

    def __init__(self, world: World, host: ComposeHost) -> None:
        super().__init__("owner/episteme-search", GCP_PROJECT, "us-central1-a", _never, _never, self.fake,
                         log=print)  # fmt: skip
        self.world, self.host = world, host
        self.oslogin = OsLogin(GCP_PROJECT, "us-central1-a", ci_deploy.CommandFailed)
        self.calls: list[list[str]] = []

    def release_for_deploy(self, git_sha: str) -> Any:
        rel = next(r for r in self.world.releases.values() if r.sha == git_sha)
        return ci_deploy.Release(rel.app, rel.db, rel.sha, frozenset(rel.migrations))

    def remote(self, command: str) -> str:
        """``es-vm``'s side of a login: the ``applied.json`` read, or ``sudo es-deploy`` on the Compose host."""
        if not command.startswith("sudo "):
            path = self.world.paths["state_dir"] / "applied.json"
            return path.read_text() if path.is_file() else "{}"
        words = command.split()
        assert words[:2] == ["sudo", "/opt/es/host/bin/es-deploy"] and len(words) == 5
        return self.es_deploy_on_the_vm(words[2:])

    def fake(self, argv: list[str]) -> str:  # noqa: PLR0911 -- gcloud's, git's and ssh's commands, recorded
        self.calls.append(argv)
        if argv == ["gcloud", "version"]:
            return "Google Cloud SDK 594.0.1\n"
        if self.oslogin.handles(argv):  # the run key, its profile and the logins; `gcloud compute ssh` is refused
            return self.oslogin.run(argv, self.remote)
        if argv[:2] == ["git", "ls-tree"]:
            sha = argv[3].split(":")[0]
            rel = next((r for r in self.world.releases.values() if r.sha == sha), None)
            if rel is None:
                raise ci_deploy.CommandFailed("git ls-tree: exit 128")
            return "\n".join(rel.migrations)
        if argv[:4] == ["gcloud", "compute", "snapshots", "describe"]:
            if argv[4] not in self.world.snapshots:
                raise ci_deploy.CommandFailed("not found")
            return argv[4]
        if argv[:4] == ["gcloud", "compute", "disks", "snapshot"]:
            self.world.snapshots.append(argv[argv.index("--snapshot-names") + 1])
            return ""
        if argv[:4] == ["gcloud", "artifacts", "docker", "images"]:
            repository, tag = argv[5].rsplit(":", 1)
            if tag not in self.world.registry_tags.get(repository, {}):
                raise ci_deploy.CommandFailed("NOT_FOUND")
            return self.world.registry_tags[repository][tag]
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "add"]:
            source, target = argv[5], argv[6]
            repository, tag = target.rsplit(":", 1)
            self.world.registry_tags.setdefault(repository, {})[tag] = source.split("@", 1)[1]
            return ""
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "list"]:
            return json.dumps([{"tag": f"x/tags/{t}"} for t in self.world.registry_tags.get(argv[5], {})])
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "delete"]:
            repository, tag = argv[5].rsplit(":", 1)
            del self.world.registry_tags[repository][tag]
            return ""
        raise AssertionError(argv)

    def es_deploy_on_the_vm(self, args: list[str]) -> str:
        self.world.commit = args[2]
        before = len(self.world.events)
        code = es_deploy.main(args, host=self.host, clock=SYSTEM_CLOCK, **self.world.paths)
        out = "\n".join(json.dumps(e) for e in self.world.events[before:]) + "\n"
        if code:
            raise ci_deploy.CommandFailed(f"ssh -n -F none: exit {code}", out)
        return out


def _never(url: str) -> Any:
    raise AssertionError(f"step 1's GitHub reads are the unit tests': {url}")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class Stack:
    world: World
    host: ComposeHost
    deployer: LocalDeployer

    def deploy(self, name: str, action: str = "deploy") -> dict[str, Any] | None:
        """deploy.yml for the release ``name``: its summary, or None when it failed (the event says where)."""
        rel = self.world.releases[name]
        try:
            return dict(self.deployer.deploy(action, rel.sha))
        except ci_deploy.StepFailed:
            return None

    def last_event(self) -> dict[str, Any]:
        return self.world.events[-1]

    def request(self, method: str, path: str, timeout: float = 60) -> tuple[int, bytes]:
        assert self.world.context is not None
        raw = socket.create_connection(("127.0.0.1", self.world.port), timeout=timeout)
        sock = self.world.context.wrap_socket(raw, server_hostname=HOST)
        connection = http.client.HTTPConnection(HOST, self.world.port, timeout=timeout)
        connection.sock = sock
        try:
            connection.request(method, path, headers={"Host": HOST, "Content-Length": "0"})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def compose(self, *args: str) -> str:
        current = self.world.paths["current"].resolve()
        return self.host.compose(current, *args)

    def trust_the_local_ca(self) -> None:
        deadline = time.monotonic() + 90
        while True:
            with contextlib.suppress(HostError):
                root = self.compose("exec", "-T", "proxy", "cat", "/data/caddy/pki/authorities/local/root.crt")
                break
            if time.monotonic() > deadline:
                pytest.fail("the proxy's local CA never appeared")
            time.sleep(1)
        self.world.context = ssl.create_default_context(cadata=root)
        while True:
            with contextlib.suppress(OSError, ssl.SSLError, http.client.HTTPException):
                if self.request("GET", "/healthz")[0] == 200:
                    return
            if time.monotonic() > deadline:
                pytest.fail("the proxy never reached the api")
            time.sleep(1)


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    app, db = _required("ES_APP_IMAGE"), _required("ES_DB_IMAGE")
    run_dir = tmp_path_factory.mktemp("run-es")
    write(_payloads().get, run_dir)
    gcp_token.write_token(TOKEN, run_dir)
    if os.geteuid() != 0:  # as test_prod_compose: no chown off the VM
        for path in run_dir.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o444)
        run_dir.chmod(0o755)
    root = tmp_path_factory.mktemp("host")
    install_host_files(root)  # and, off the VM, the proxy's directory entered as root's is on es-vm (ADR-089)
    world = World(run_dir, root, _free_port())
    world.bucket.mkdir()
    world.bucket.chmod(0o777)  # the app's uid writes it
    caddyfile = (REPO_ROOT / "ops/Caddyfile").read_bytes()
    db_1, db_2 = _derive(db, "es-deploy-test-db:1"), _derive(db, "es-deploy-test-db:2")
    db_3 = _derive(db, "es-deploy-test-db:3")  # F5's: a release that fails after recreating the db
    failing = {f"/app/es/db/migrations/{FAILING_MIGRATION}": b"SELECT 1 / 0;\n"}
    bad_caddyfile = {"/app/release/ops/Caddyfile": b"not a caddyfile {\n"}
    new_caddyfile = {"/app/release/ops/Caddyfile": caddyfile + b"# F6\n"}
    variants = {  # name: (app image, db image); the failing releases keep B's db
        "A": (_derive(app, "es-deploy-test-app:a"), db_1),
        "B": (_derive(app, "es-deploy-test-app:b"), db_2),
        "F2": (_derive(app, "es-deploy-test-app:f2", bad_caddyfile), db_2),
        "F4": (_derive(app, "es-deploy-test-app:f4", failing), db_2),
        "F5": (_derive(app, "es-deploy-test-app:f5", extra=REFUSING_ENTRYPOINT), db_3),
        "F6": (_derive(app, "es-deploy-test-app:f6", new_caddyfile), db_2),
        "F8": (_derive(app, "es-deploy-test-app:f8"), db_2),
    }
    world.tags.update({db_1: "es-deploy-test-db:1", db_2: "es-deploy-test-db:2", db_3: "es-deploy-test-db:3"})
    for name, (app_id, db_id) in variants.items():
        world.tags[app_id] = f"es-deploy-test-app:{name.lower()}"
        migrations = (*MIGRATIONS, FAILING_MIGRATION) if name == "F4" else tuple(MIGRATIONS)
        world.releases[name] = Rel(app_id, db_id, _sha(name), migrations)
    host = ComposeHost(world)
    s = Stack(world, host, LocalDeployer(world, host))
    try:
        yield s
    finally:
        dirs = sorted((p for p in world.paths["releases"].glob("*") if (p / "release.env").is_file()),
                      key=lambda p: p.stat().st_mtime)  # fmt: skip
        if dirs:
            with contextlib.suppress(HostError):
                print(host.compose(dirs[-1], "ps", "--all"))
                print(host.compose(dirs[-1], "logs", "--no-color", "--tail", "150")[-30000:])
            with contextlib.suppress(HostError):
                host.compose(dirs[-1], "down", "--volumes", "--remove-orphans", timeout=300)
        held = subprocess.run(["docker", "ps", "--all", "--quiet", "--filter", "label=es.deploy-test=hold"],
                              capture_output=True, text=True, check=False).stdout.split()  # fmt: skip
        subprocess.run(["docker", "rm", *held], capture_output=True, check=False)
        subprocess.run(["docker", "image", "rm", *set(world.tags.values())], capture_output=True,
                       check=False)  # fmt: skip


def _window(world: World, sha: str, first: int, last: int) -> tuple[float, float]:
    times = {step: t for t, commit, step in world.steps if commit == sha}
    return times[first], times[last]


# ---- a first release, then one under load ------------------------------------------------------------------------


def test_a_first_release_is_applied_with_its_snapshot_and_host_files_matching(stack: Stack) -> None:
    world, rel = stack.world, stack.world.releases["A"]
    summary = stack.deploy("A")
    event = stack.last_event()
    assert summary is not None, event
    assert event["event"] == "deploy.applied" and event["git_sha"] == rel.sha
    assert event["db_recreated"] is True and event["migrations_pending"] is True and event["proxy"] == "started"
    assert event["host_files"] == "match", event["host_files_differ"]  # install.sh's files are the release's
    assert world.snapshots == [f"predeploy-{rel.sha}"]  # no applied release: it adds every migration
    assert world.calls.index(("userstate-copy",)) < world.calls.index(("run", "--rm", "--no-deps", "migrate"))
    assert world.applied() == [rel.sha]
    assert world.paths["current"].resolve().name == rel.sha
    assert (world.paths["proxy_dir"] / "Caddyfile").read_bytes() == (REPO_ROOT / "ops/Caddyfile").read_bytes()
    assert world.registry_tags[f"{REGISTRY}/app"] == {f"applied-{rel.sha}": rel.app}
    assert world.nft and all(p.endswith(".nft") for p in world.nft)  # step 2 checked the release's nft files
    # M4c.9c: both logins were plain ssh with the run's imported key, which is out of the profile again afterwards
    oslogin = stack.deployer.oslogin
    assert len(oslogin.logins) == 2 and oslogin.refused == [] and oslogin.profile == {} and len(oslogin.removed) == 1
    assert not [c for c in stack.deployer.calls if c[:3] == ["gcloud", "compute", "ssh"]]
    stack.trust_the_local_ca()


def test_a_release_under_load_holds_or_fails_requests_only_during_the_restart(stack: Stack) -> None:  # noqa: PLR0915
    """REQ-D1-19, Q-81/Q-86: a 5 s request running at the stop completes; a 15 s one is cut; the rest wait."""
    world, rel = stack.world, stack.world.releases["B"]
    stop = threading.Event()
    seen: list[tuple[float, float, int]] = []
    releases: list[tuple[float, str]] = []  # (start, the digest /healthz reported)
    long: dict[float, tuple[int, float]] = {}

    def load() -> None:
        while not stop.is_set():
            start = time.monotonic()
            try:
                status, body = stack.request("GET", "/healthz", timeout=45)
                if status == 200:
                    releases.append((start, json.loads(body)["release"]))
            except OSError, ssl.SSLError, http.client.HTTPException:
                status = -1
            seen.append((start, time.monotonic(), status))
            time.sleep(0.05)

    def held(seconds: float) -> None:
        start = time.monotonic()
        try:
            status, body = stack.request("POST", f"/__test/sleep?s={seconds:g}", timeout=60)
            ok = status == 200 and json.loads(body) == {"slept": seconds}
            long[seconds] = (200 if ok else status, time.monotonic() - start)
        except OSError, ssl.SSLError, http.client.HTTPException:
            long[seconds] = (-1, time.monotonic() - start)

    sleepers = [threading.Thread(target=held, args=(s,)) for s in (5.0, 15.0)]

    def at_restart() -> None:  # step 5, just before Compose stops the old api
        # Step 3 stopped the old api and started it again. Until the proxy sees it, a request waits and then runs in the
        # new api, which no stop cuts (nightly 52721845108): the sleepers start once a request is answered by release A.
        deadline = time.monotonic() + 60
        while True:
            with contextlib.suppress(OSError, ssl.SSLError, http.client.HTTPException, ValueError):
                status, body = stack.request("GET", "/healthz", timeout=45)
                if status == 200 and json.loads(body)["release"] == world.releases["A"].app:
                    break
            assert time.monotonic() < deadline, "the old api did not serve again before step 5"
            time.sleep(0.1)
        for thread in sleepers:
            thread.start()
        time.sleep(1.5)  # both are running in the old api when its stop begins
        world.at_api_restart = None

    world.at_api_restart = at_restart
    workers = [threading.Thread(target=load) for _ in range(4)]
    for thread in workers:
        thread.start()
    time.sleep(3)
    try:
        summary = stack.deploy("B")
        time.sleep(3)
    finally:
        stop.set()
        for thread in [*workers, *sleepers]:
            thread.join(timeout=90)
    event = stack.last_event()
    assert summary is not None, event
    assert event["event"] == "deploy.applied" and event["git_sha"] == rel.sha
    assert event["db_recreated"] is True and event["migrations_pending"] is False and event["proxy"] == "unchanged"
    assert world.snapshots == [f"predeploy-{world.releases['A'].sha}"]  # B adds no migration: no snapshot
    assert ("userstate-copy",) not in world.calls[world.calls.index(("stop", "api")) :]
    opened, closed = _window(world, rel.sha, 3, 6)  # the db's restart (step 3) through the api's (step 5)
    # The old api, started again after the db, serves until step 5 replaces it (§9.9 step 4: "the old api keeps
    # serving"): some request sent after the db's restart began is answered by release A.
    assert any(s > opened and digest == world.releases["A"].app for s, digest in releases)
    bad = [(s - opened, e - opened, st) for s, e, st in seen if st != 200]
    assert all(e >= 0 and s <= closed - opened for s, e, _ in bad), bad  # every failure overlaps the restart
    slow = [(s - opened, e - s) for s, e, st in seen if st == 200 and e - s > 3]
    assert all(s + d >= 0 and s <= closed - opened for s, d in slow), slow  # and every wait
    assert len([1 for s, _, st in seen if st == 200 and s > closed]) >= 4  # served again afterwards
    assert long[5.0][0] == 200, long  # it ran at the stop and finished within the 10 s of grace
    assert long[15.0][0] != 200 and long[15.0][1] < 15, long  # cut at the end of the grace
    assert stack.request("GET", "/healthz")[0] == 200


# ---- a release failing at each step -------------------------------------------------------------------------------


def test_a_tag_is_refused_at_step_1(stack: Stack) -> None:
    world = stack.world
    rel = world.releases["B"]
    before = list(world.calls)
    assert es_deploy.main(["main", rel.db, rel.sha], host=stack.host, clock=SYSTEM_CLOCK, **world.paths) == 2
    assert stack.last_event()["event"] == "deploy.failed" and stack.last_event()["step"] == 1
    assert world.calls == before


@pytest.mark.parametrize(
    ("name", "step", "reason"),
    [("F2", 2, "Caddyfile"), ("F4", 4, "migrate"), ("F5", 5, "/healthz did not report")],
)
def test_a_release_failing_at_a_step_stops_there_and_the_old_release_still_serves_before_step_5(
    stack: Stack, name: str, step: int, reason: str
) -> None:
    world, rel, applied = stack.world, stack.world.releases[name], stack.world.releases["B"]
    count = len(world.events)
    assert stack.deploy(name) is None
    (event,) = world.events[count:]
    assert event["event"] == "deploy.failed" and event["step"] == step and event["git_sha"] == rel.sha, event
    assert reason in event["reason"], event
    assert world.applied() == [applied.sha, world.releases["A"].sha]  # nothing recorded, nothing undone
    assert f"applied-{rel.sha}" not in world.registry_tags[f"{REGISTRY}/app"]
    if step < 5:  # the old api keeps serving
        status, body = stack.request("GET", "/healthz")
        assert status == 200 and json.loads(body)["release"] == applied.app
    if name == "F4":  # it adds a migration: the snapshot was requested, and the copy came before migrate
        assert world.snapshots[-1] == f"predeploy-{rel.sha}"
        copy = len(world.calls) - 1 - world.calls[::-1].index(("userstate-copy",))
        assert world.calls[copy + 1] == ("run", "--rm", "--no-deps", "migrate")
        (newest,) = world.manifests()[-1:]  # in the bucket, made by the copy before migrate ran
        manifest = json.loads((world.bucket / newest).read_bytes())
        assert manifest["migration"] == len(MIGRATIONS) and set(manifest["objects"]) <= {
            n.relative_to(world.bucket).as_posix() for n in world.bucket.rglob("*.dump")
        }
    else:
        assert world.snapshots[-1] != f"predeploy-{rel.sha}"


def test_a_rollback_to_the_release_before_succeeds(stack: Stack) -> None:
    world, rel = stack.world, stack.world.releases["B"]
    summary = stack.deploy("B", action="rollback")  # its digests from the fake registry's applied-<sha> tags
    event = stack.last_event()
    assert summary is not None and event["event"] == "deploy.applied" and event["git_sha"] == rel.sha, event
    # F5 left its own db running: step 3 reads the running db, not applied.json, and recreates B's.
    assert event["db_recreated"] is True and event["migrations_pending"] is False
    assert world.applied() == [rel.sha, world.releases["A"].sha]
    kept = {p.name for p in world.paths["releases"].iterdir() if not p.name.startswith(".")}
    assert kept == {rel.sha, world.releases["A"].sha}  # the failed releases' copies are pruned
    status, body = stack.request("GET", "/healthz")
    assert status == 200 and json.loads(body)["release"] == rel.app
    # M4c.9c: every run so far, the failed ones among them, removed its run key; no login was refused
    oslogin = stack.deployer.oslogin
    assert oslogin.profile == {} and oslogin.refused == [] and len(oslogin.removed) == len(oslogin.generated)


def test_the_probe_s_local_checks_pass_through_the_proxy(stack: Stack) -> None:
    """AC-6's local half: checks 4 to 9 of es-probe against this stack (checks 1 to 3 need the public name, M4c.10)."""
    world = stack.world
    assert world.context is not None
    probe_key = (world.run_dir / "secrets/api/es-app-keys.probe_key").read_bytes()
    net = SystemNet(HOST, "127.0.0.1", port=world.port, trust=world.context)
    probe = Probe(net, HOST, "127.0.0.1", world.releases["B"].app, probe_key, probe_api_key=None, local=True)
    lines: list[str] = []
    assert probe.run((4, 5, 6, 7, 8, 9), emit=lines.append), lines
    assert [json.loads(line)["check"] for line in lines] == [4, 5, 6, 7, 8, 9]


@pytest.mark.parametrize(("name", "step"), [("F6", 6), ("F8", 8)])
def test_a_release_failing_after_the_api_moved_stops_at_its_step(stack: Stack, name: str, step: int) -> None:
    world, rel = stack.world, stack.world.releases[name]
    target = world.paths["proxy_dir"] if step == 6 else world.paths["state_dir"]
    count = len(world.events)
    target.chmod(0o555)  # the proxy's file (6) or applied.json (8) cannot be written
    try:
        assert stack.deploy(name) is None
    finally:
        target.chmod(0o755)
    (event,) = world.events[count:]
    assert event["event"] == "deploy.failed" and event["step"] == step, event
    assert world.applied()[0] == world.releases["B"].sha  # not recorded
    status, body = stack.request("GET", "/healthz")
    assert status == 200 and json.loads(body)["release"] == rel.app  # the new api serves (no automatic rollback)
    run = [args for args in world.calls if args[:2] == ("up", "--detach")]
    assert run, "step 5 ran"
    if step == 6:
        assert (world.paths["proxy_dir"] / "Caddyfile").read_bytes() == (REPO_ROOT / "ops/Caddyfile").read_bytes()
