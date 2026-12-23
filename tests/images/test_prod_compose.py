"""``compose.prod.yaml`` with its host side (Part 09 §9.8, §9.11, §11.5.2, §11.6; REQ-D1-15, REQ-D1-24; M4c.3a AC-1,
AC-4, AC-7).

The production file, with the images built from this tree and the proxy left out (M4c.4a's Caddyfile), in its own
Compose project. ``es_host.secrets.write`` writes the secret files from a fixture payload as ``es-secrets.service``
does, and ``es-stack``'s order starts the stack: db, ``es_owner``'s password, migrate, the application roles'
passwords (``es_host.db_roles``, the same script and ``psql`` command line), api and worker. Then:

- ``docker inspect``: no secret value in any container's ``Env``; each container's ``/run/secrets`` mounts are
  §9.8's path table for its service (``extract`` none, the worker no Anthropic key) (D-M4a.4-1, D-M4b.1-1,
  D-M4b.4-3);
- ``es_api`` logs in with its own ``es-db`` password, and is refused without one or with another role's (D-M1.2a-1);
- the api serves ``/healthz`` and ``/auth/github/start`` (303), and a search writes exactly one request line with
  §9.11's fields;
- the log scan over every container's lines: the query canary only in that request line; no secret value, key or
  OAuth ``code`` canary anywhere (REQ-C6-15's journald case).

The logs are read through ``docker compose logs``, which reads the journal under the journald driver, as on the VM.
Docker Desktop has no journald: ``ES_COMPOSE_LOG_DRIVER=local`` swaps the driver there. Off the VM no process runs as
root, so the files the writer makes 0400 for their container's uid are opened to all here (their modes and owners are
``tests/unit/test_host_secrets.py``'s). The `nightly` workflow's `compose` job runs it:
``ES_APP_IMAGE=es-app:local ES_DB_IMAGE=es-db:local uv run pytest -m compose tests/images/test_prod_compose.py``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from es_host import db_roles, gcp_token
from es_host.secrets import write

from es.config.secrets import SECRET_FILES
from es.shell.keys import mint_key
from tests.support.pins import REPO_ROOT
from tests.support.shell import new_account

pytestmark = pytest.mark.compose

PROJECT = "es-prod-test"
CANARY = "CANARYSECRET"  # in every secret value
QUERY = "harborCANARYQUERY"
CODE = "CANARYOAUTHCODE"
TOKEN = "ya29.CANARYTOKEN"  # noqa: S105 -- a canary: the storage token's file
BODY = "CANARYBODY"  # in a request body the api refuses
WRONG_KEY = "esk_" + "0" * 12 + "CANARYKEY" * 3  # well formed, unknown; its display prefix holds no canary
SERVICES = ("db", "migrate", "api", "worker", "extract")
APP_KEYS = ("cookie_key", "ip_key", "identity_key", "webhook_master", "cursor_key", "probe_key", "probe_api_key")
READY = "import socket; socket.create_connection(('127.0.0.1', 8000), timeout=2).close()"
ROLE_PASSWORDS = {role: f"{role}-{CANARY}" for role in ("es_owner", "es_api", "es_worker")}
# The worker in production mode, on a network with db and no way out: it reaches no vendor (a drill starts no worker,
# Part 09 §9.10, so drill mode cannot stand in for that any more).
WORKER_NETWORK = """\
services:
  db: {networks: [data, quiet]}
  worker: {networks: !override [quiet]}
networks:
  quiet: {internal: true}
"""


def _required(name: str) -> str:
    return os.environ.get(name) or pytest.fail(
        f"{name} is not set: the Compose test runs on images built from the tree"
    )


def _payloads() -> dict[str, bytes]:
    legal = subprocess.run(["uv", "run", "--no-sync", "python", "-m", "es.console.legal", "local-values"],
                           cwd=REPO_ROOT, capture_output=True, check=True).stdout  # fmt: skip
    keys = {k: os.urandom(32).hex() + CANARY for k in APP_KEYS}
    oauth = {"client_id": "Iv1compose", "client_secret": f"oauth-{CANARY}"}
    return {
        "es-anthropic": f"sk-ant-{CANARY}".encode(), "es-voyage": f"pa-{CANARY}".encode(),
        "es-github-oauth": json.dumps(oauth).encode(), "es-db": json.dumps(ROLE_PASSWORDS).encode(),
        "es-app-keys": json.dumps(keys).encode(), "es-legal": legal,
    }  # fmt: skip


def _digest(image: str) -> str:
    inspect = ["docker", "image", "inspect", "--format", "{{.Id}}", image]
    return subprocess.run(inspect, capture_output=True, text=True, check=True).stdout.strip()


class Stack:
    def __init__(self, run_dir: Path, app: str, db: str) -> None:
        digest = _digest
        self.run_dir = run_dir
        self.env = {
            **os.environ,
            "ES_REGISTRY": "local.invalid/es",
            "ES_APP_DIGEST": digest(app),
            "ES_DB_DIGEST": digest(db),
            "ES_RUN_DIR": str(run_dir),
            "ES_BACKUP_BUCKET": "local-es-backup",
            "ES_MODE": "production",
        }  # fmt: skip -- the VM's (es-stack); the test process's own is test
        driver = {"driver": os.environ.get("ES_COMPOSE_LOG_DRIVER", "journald")}
        bucket = run_dir / "bucket"  # the backup bucket's stand-in (the store port's directory, §3.11.1)
        bucket.mkdir(mode=0o777)
        bucket.chmod(0o777)  # the app's uid writes it
        store = {"environment": {"ES_SAFETY_DIR": "/run/es-backup"}, "volumes": [f"{bucket}:/run/es-backup"]}
        override = {"services": {
            "db": {"image": db, "ports": ["127.0.0.1::5432"], "logging": driver,
                   "volumes": ["pgdata:/var/lib/postgresql"]},  # not the VM's /srv/pgdata
            **{s: {"image": app, "logging": driver, **store} for s in ("migrate", "api")},
            "extract": {"image": app, "logging": driver},
            "worker": {"image": app, "logging": driver, **store},
            "proxy": {"profiles": ["edge"]},
        }, "volumes": {"pgdata": {}}}  # fmt: skip
        (run_dir / "override.yaml").write_text(yaml.safe_dump(override))
        (run_dir / "override-worker.yaml").write_text(WORKER_NETWORK)

    def compose(self, *args: str, check: bool = True, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        command = [
            "docker",
            "compose",
            "--project-name",
            PROJECT,
            "--project-directory",
            str(REPO_ROOT),
            "--file",
            str(REPO_ROOT / "compose.prod.yaml"),
            "--file",
            str(self.run_dir / "override.yaml"),
            "--file",
            str(self.run_dir / "override-worker.yaml"),
            *args,
        ]
        done = subprocess.run(command, env=self.env, capture_output=True, input=stdin, check=False, timeout=600)
        if check and done.returncode:
            pytest.fail(f"docker compose {args[0]}: exit {done.returncode}: {done.stderr.decode()[-3000:]}")
        return done

    def roles(self, *roles: str) -> None:
        command = db_roles.psql_command(f"{PROJECT}-db-1")
        command[0] = "docker"
        script = db_roles.alter_statements(roles, self.run_dir)
        subprocess.run(command, input=script.encode(), check=True, capture_output=True)

    def http(self, path: str, key: str | None = None, body: str | None = None) -> tuple[int, dict[str, str], str]:
        """A request from inside the api container, on loopback (a private peer: no plain-HTTP refusal); a POST of
        ``body`` (JSON) when given."""
        probe = (
            "import json, sys, urllib.request, urllib.error\n"
            "class NoRedirect(urllib.request.HTTPRedirectHandler):\n"
            "    def redirect_request(self, *a): return None\n"
            "data = sys.argv[3].encode() if sys.argv[3] else None\n"
            "req = urllib.request.Request('http://127.0.0.1:8000' + sys.argv[1], data=data,\n"
            "                             headers=json.loads(sys.argv[2]))\n"
            "try: r = urllib.request.build_opener(NoRedirect).open(req, timeout=20)\n"
            "except urllib.error.HTTPError as e: r = e\n"
            "print(json.dumps([r.status, dict(r.headers), r.read().decode()]))\n"
        )
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        out = self.compose("exec", "-T", "api", "python", "-c", probe, path, json.dumps(headers), body or "").stdout
        status, got, body = json.loads(out)
        return status, {k.lower(): v for k, v in got.items()}, body

    def ready(self, timeout_s: float = 120) -> None:
        """uvicorn listens once the api's start checks pass (``es.api.__main__``); it has no Compose healthcheck."""
        deadline = time.monotonic() + timeout_s
        while self.compose("exec", "-T", "api", "python", "-c", READY, check=False).returncode:
            if time.monotonic() > deadline:
                pytest.fail(f"the api did not listen in {timeout_s:.0f} s: {self.logs()[-3000:]}")
            time.sleep(2)

    def dsn(self, role: str, password: str | None) -> str:
        port = self.compose("port", "db", "5432").stdout.decode().strip().rsplit(":", 1)[1]
        secret = f" password={password}" if password is not None else ""
        return f"host=127.0.0.1 port={port} dbname=es user={role} connect_timeout=5{secret}"

    def logs(self) -> str:
        return self.compose("logs", "--no-color", "--no-log-prefix", *SERVICES).stdout.decode()


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    run_dir = tmp_path_factory.mktemp("run-es")
    write(_payloads().get, run_dir)
    gcp_token.write_token(TOKEN, run_dir)  # es-gcp-token's file, mounted into migrate, api and worker
    if os.geteuid() != 0:  # see the module docstring: no chown off the VM
        for path in run_dir.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o444)
        run_dir.chmod(0o755)
    stack = Stack(run_dir, _required("ES_APP_IMAGE"), _required("ES_DB_IMAGE"))
    try:
        stack.compose("up", "--detach", "--wait", "db")  # es-stack start, step by step
        stack.roles("es_owner")
        stack.compose("run", "--rm", "migrate")
        stack.roles("es_api", "es_worker")
        stack.compose("up", "--detach", "--wait", "api", "worker", "extract")
        stack.ready()
        yield stack
    finally:
        print(stack.logs()[-20000:])
        stack.compose("down", "--volumes", "--remove-orphans", check=False)


def _inspect(stack: Stack) -> dict[str, dict[str, Any]]:
    ids = stack.compose("ps", "--all", "--quiet").stdout.decode().split()
    found = json.loads(subprocess.run(["docker", "inspect", *ids], capture_output=True, check=True).stdout)
    return {c["Config"]["Labels"]["com.docker.compose.service"]: c for c in found}


def test_no_secret_in_any_env_and_each_container_mounts_its_own_secrets(stack: Stack) -> None:
    """REQ-D1-15; D-M4a.4-1, D-M4b.1-1, D-M4b.4-3: §9.8's lists, from the one path table."""
    containers = _inspect(stack)
    assert set(containers) == set(SERVICES)  # migrate exited, the others run
    for service, container in containers.items():
        assert not [e for e in container["Config"]["Env"] if CANARY in e], service
        mounted = {m["Destination"].removeprefix("/run/secrets/") for m in container["Mounts"]
                   if m["Destination"].startswith("/run/secrets/")}  # fmt: skip
        assert mounted == {f.name for f in SECRET_FILES.values() if service in f.consumers}, service
    assert "es-anthropic" not in {m["Destination"].rsplit("/", 1)[1] for m in containers["worker"]["Mounts"]}


def test_each_role_logs_in_with_its_own_password_only(stack: Stack) -> None:
    """D-M1.2a-1: ``es_api`` connects with its ``es-db`` file, and is refused without it or with another role's."""
    with psycopg.connect(stack.dsn("es_api", ROLE_PASSWORDS["es_api"])) as conn:
        assert conn.execute("SELECT current_user").fetchone() == ("es_api",)
    for password in (None, ROLE_PASSWORDS["es_worker"], ROLE_PASSWORDS["es_owner"]):
        with pytest.raises(psycopg.OperationalError, match="password"):
            psycopg.connect(stack.dsn("es_api", password)).close()
    containers = _inspect(stack)
    assert containers["api"]["State"]["Running"] and containers["worker"]["State"]["Running"]
    assert containers["migrate"]["State"]["ExitCode"] == 0


def test_the_api_serves_health_sign_in_and_one_request_line_per_search(stack: Stack) -> None:
    """REQ-D1-24, REQ-D1-26; D-M4b.1-1 (``/auth/github/start`` answers 303); REQ-C6-15's journald case."""
    status, _, body = stack.http("/healthz")  # migrate's gate opened it; the real statement as es_api, the digest
    assert status == 200 and json.loads(body)["release"] == stack.env["ES_APP_DIGEST"], body
    status, headers, _ = stack.http("/auth/github/start")
    assert status == 303 and headers["location"].startswith("https://github.com/login/oauth/authorize?")
    assert stack.http(f"/auth/github/callback?code={CODE}&state=x")[0] in (303, 400)  # refused: no state cookie

    async def minted() -> str:
        ip_key = (stack.run_dir / "secrets" / "api" / "es-app-keys.ip_key").read_bytes()
        async with await psycopg.AsyncConnection.connect(stack.dsn("es_api", ROLE_PASSWORDS["es_api"])) as conn:
            account = await new_account(conn, 4242)
            return (await mint_key(conn, account_id=account, name="compose", ip_key=ip_key)).key

    key = asyncio.run(minted())
    assert stack.http(f"/v1/search?q={QUERY}&retrieval=lexical", key)[0] == 200
    assert stack.http("/v1/sources", WRONG_KEY)[0] == 401  # an unknown key: refused, and never logged
    assert stack.http("/v1/monitors", key, json.dumps({"name": BODY, "unknown": 1}))[0] == 400  # a body, refused

    logs = stack.logs()
    lines = [json.loads(line) for line in logs.splitlines() if line.startswith('{"request_id"')]
    (search,) = [line for line in lines if line["route"] == "/v1/search"]
    assert list(search) == ["request_id", "account_id", "key_id", "endpoint_id", "surface", "api_version", "status",
                            "latency_ms", "units", "client_ip", "route", "q"]  # fmt: skip
    assert (search["endpoint_id"], search["status"], search["q"]) == (1, 200, QUERY)
    assert [line for line in logs.splitlines() if QUERY in line] == [json.dumps(search, separators=(",", ":"))]
    for canary in (CANARY, CODE, "CANARYKEY", key, TOKEN, BODY):
        assert canary not in logs, canary


def test_neither_image_holds_a_secret(stack: Stack) -> None:
    """REQ-D1-15's image scan: no secret-named variable in either image's configuration, and no file in either image
    named as a secret file, so a secret reaches a container only as the host's tmpfs file."""
    names = sorted(f.name for f in SECRET_FILES.values())
    find = "find / -xdev \\( " + " -o ".join(f"-name '{n}'" for n in names) + " \\) -print 2>/dev/null; true"
    for image in (_required("ES_APP_IMAGE"), _required("ES_DB_IMAGE")):
        env = json.loads(subprocess.run(["docker", "image", "inspect", "--format", "{{json .Config.Env}}", image],
                                        capture_output=True, check=True).stdout)  # fmt: skip
        assert not [e for e in env if re.search(r"KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL", e.split("=", 1)[0])], image
        files = subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c", find],
                               capture_output=True, text=True, check=True).stdout  # fmt: skip
        assert files == "", (image, files)
