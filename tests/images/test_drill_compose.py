"""The restore drill on Compose, both paths, timed (Part 09 §9.10, RB-5; Part 03 §3.11.3; REQ-D1-22, REQ-D1-23,
REQ-C1-18; M4c.5b, ADR-079): ``es_host.drill``'s steps, as RB-5 runs ``es-drill`` on the drill VM, against
``compose.prod.yaml`` on the images built from this tree, with ``ES_MODE=drill``.

1. *Production* (project ``es-drill-src``, ``es-stack``'s order): the data directory copied while ``db`` is stopped
   (the snapshot); then an account with a key and a monitor, ``window_days`` 45 and the user-state copy
   (``es_host.userstate.dump`` through the db container, into the bucket's directory); then the key revoked with
   ``es-admin`` in the api container, its safety record in the bucket.
2. *The snapshot path* (``es-drill-snap``, its db on the copied data directory) and *the cold path*
   (``es-drill-cold``, an empty one): ``Drill.run`` — db, ``migrate --migrate-only``, the roles, ``es-restore``, the
   gate, api, ``/healthz``. Each passes on its path; the monitor and the non-default window are back, the key is
   revoked, the drill wrote nothing to the bucket, and only ``db`` and ``api`` ever ran.

The drill's first step, ``images`` (ADR-087), is the test's own callable here: the images are built locally under
``ES_REGISTRY=local.invalid/es`` with their image ids for digests (``test_prod_compose._digest``), so no registry holds
them and ``es_host.images.ensure`` would refuse them. The callable checks both exist in the local store and records
that it never logged in; the helper itself is ``tests/unit/test_es_images.py``'s.

The ``nightly`` workflow's ``compose`` job runs it beside ``test_prod_compose.py``:
``ES_APP_IMAGE=es-app:ci ES_DB_IMAGE=es-db:ci uv run pytest -m compose tests/images/test_drill_compose.py``.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from es_host import db_roles, drill, gcp_token, userstate
from es_host.secrets import write

from es.shell.keys import mint_key
from tests.images.test_prod_compose import ROLE_PASSWORDS, TOKEN, _digest, _payloads, _required
from tests.support.pins import REPO_ROOT
from tests.support.shell import new_account
from tests.support.sweep import plant_monitor

pytestmark = pytest.mark.compose

SNAPSHOT = "es-drill-snap-data"  # the copied data directory, as a volume
HEALTHZ = (
    "import json, urllib.request, urllib.error\n"
    "try: r = urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5)\n"
    "except urllib.error.HTTPError as e: r = e\n"
    "print(json.dumps({'http': r.status, 'body': json.loads(r.read() or b'null')}))\n"
)


class Project:
    def __init__(self, name: str, run_dir: Path, app: str, db: str, *, mode: str, volume: str | None = None) -> None:
        self.name, self.run_dir, self.bucket = name, run_dir, run_dir / "bucket"
        self.app, self.db = app, db
        self.image_checks: list[str] = []
        self.env = {**os.environ, "ES_REGISTRY": "local.invalid/es", "ES_APP_DIGEST": _digest(app),
                    "ES_DB_DIGEST": _digest(db), "ES_RUN_DIR": str(run_dir), "ES_BACKUP_BUCKET": "local-es-backup",
                    "ES_MODE": mode}  # fmt: skip
        driver = {"driver": os.environ.get("ES_COMPOSE_LOG_DRIVER", "journald")}
        store = {"environment": {"ES_SAFETY_DIR": "/run/es-backup"}, "volumes": [f"{self.bucket}:/run/es-backup"]}
        data = f"{volume}:/var/lib/postgresql" if volume else "pgdata:/var/lib/postgresql"
        override = {"services": {
            "db": {"image": db, "ports": ["127.0.0.1::5432"], "logging": driver, "volumes": [data]},
            **{s: {"image": app, "logging": driver, **store} for s in ("migrate", "api", "worker")},
            "extract": {"image": app, "logging": driver}, "proxy": {"profiles": ["edge"]},
        }, "volumes": {"pgdata": {}, **({volume: {"external": True}} if volume else {})}}  # fmt: skip
        (run_dir / f"override-{name}.yaml").write_text(yaml.safe_dump(override))

    def compose(self, *args: str) -> str:
        command = ["docker", "compose", "--project-name", self.name, "--project-directory", str(REPO_ROOT),
                   "--file", str(REPO_ROOT / "compose.prod.yaml"), "--file",
                   str(self.run_dir / f"override-{self.name}.yaml"), *args]  # fmt: skip
        done = subprocess.run(command, env=self.env, capture_output=True, check=False, timeout=900)
        if done.returncode:
            raise RuntimeError(f"docker compose {args[0]}: exit {done.returncode}: {done.stderr.decode()[-2000:]}")
        return done.stdout.decode()

    def roles(self, *roles: str) -> None:
        command = db_roles.psql_command(f"{self.name}-db-1")
        command[0] = "docker"
        script = db_roles.alter_statements(roles or ("es_api", "es_worker"), self.run_dir)
        subprocess.run(command, input=script.encode(), check=True, capture_output=True)

    def postgres(self) -> userstate.Postgres:
        return userstate.Postgres(("docker", "exec", "-i", f"{self.name}-db-1"), "es")

    def healthz(self) -> dict[str, Any] | None:
        try:
            return dict(json.loads(self.compose("exec", "-T", "api", "python", "-c", HEALTHZ).splitlines()[-1]))
        except RuntimeError, ValueError, IndexError:
            return None

    def owner(self) -> psycopg.Connection[Any]:
        port = self.compose("port", "db", "5432").strip().rsplit(":", 1)[1]
        return psycopg.connect(f"host=127.0.0.1 port={port} dbname=es user=es_owner password="
                               f"{ROLE_PASSWORDS['es_owner']}", autocommit=True)  # fmt: skip

    def images(self) -> str:
        """The drill's ``images`` step off the VM: both release images in the local store, no login, no pull."""
        for image in (self.app, self.db):
            inspect = ["docker", "image", "inspect", "--format", "{{.Id}}", image]
            subprocess.run(inspect, check=True, capture_output=True)
        self.image_checks.append("present, no login")
        return "es-images: present (local images, no registry)"

    def drill(self) -> dict[str, Any]:
        bucket = userstate.DirectoryStore(self.bucket)
        result = drill.Drill(self.compose, self.roles, lambda: userstate.restore(self.postgres(), bucket),
                             self.healthz, images=self.images).run()  # fmt: skip
        print(json.dumps(result, sort_keys=True))  # the drill's record: result and duration (REQ-D1-23)
        return result

    def down(self) -> None:
        subprocess.run(["docker", "compose", "--project-name", self.name, "down", "--volumes", "--remove-orphans"],
                       env=self.env, capture_output=True, check=False, timeout=300)  # fmt: skip


@pytest.fixture(scope="module")
def drills(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """Each path's drill and what it left; the projects run one at a time (compose.prod.yaml pins the edge subnet)."""
    app, db = _required("ES_APP_IMAGE"), _required("ES_DB_IMAGE")
    run_dir = tmp_path_factory.mktemp("run-es")
    write(_payloads().get, run_dir)
    gcp_token.write_token(TOKEN, run_dir)
    if os.geteuid() != 0:  # as test_prod_compose: no chown off the VM
        for path in run_dir.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o444)
        run_dir.chmod(0o755)
    (run_dir / "bucket").mkdir()
    (run_dir / "bucket").chmod(0o777)
    src = Project("es-drill-src", run_dir, app, db, mode="production")
    snap = Project("es-drill-snap", run_dir, app, db, mode="drill", volume=SNAPSHOT)
    cold = Project("es-drill-cold", run_dir, app, db, mode="drill")
    try:
        src.compose("up", "--detach", "--wait", "db")  # es-stack start
        src.roles("es_owner")
        src.compose("run", "--rm", "migrate")
        src.roles("es_api", "es_worker")
        src.compose("stop", "db")  # the snapshot: the data directory copied
        subprocess.run(["docker", "volume", "create", SNAPSHOT], check=True, capture_output=True)
        copy = ["docker", "run", "--rm", "--user", "0", "--entrypoint", "sh", "-v", "es-drill-src_pgdata:/from:ro",
                "-v", f"{SNAPSHOT}:/to", db, "-c", "cp -a /from/. /to/"]  # fmt: skip
        subprocess.run(copy, check=True, capture_output=True)
        src.compose("up", "--detach", "--wait", "db", "api")
        key = _user_state(src)
        assert userstate.dump(src.postgres(), userstate.DirectoryStore(src.bucket)) is not None
        src.compose("exec", "-T", "api", "python", "-m", "es.ops.admin", "key", "revoke", key)
        safety = sorted((run_dir / "bucket" / "safety").iterdir())
        assert len(safety) == 1  # the revocation's record
        src.down()
        yield {"snapshot": _drill(snap, key), "cold": _drill(cold, key), "safety": safety, "bucket": run_dir / "bucket"}
    finally:
        for project in (src, snap, cold):
            project.down()
        subprocess.run(["docker", "volume", "rm", SNAPSHOT], capture_output=True, check=False)


def _drill(project: Project, key: str) -> dict[str, Any]:
    result = project.drill()
    with project.owner() as conn:
        rows = {"monitors": conn.execute("SELECT count(*) FROM monitors").fetchone(),
                "window": conn.execute("SELECT value FROM policy_config WHERE key = 'window_days'").fetchone(),
                "key": conn.execute("SELECT status FROM api_keys WHERE display_prefix = %s", [key]).fetchone(),
                "gate": conn.execute("SELECT value->>'state' FROM instance_state "
                                     "WHERE key = 'serving_gate'").fetchone()}  # fmt: skip
    ids = project.compose("ps", "--all", "--quiet").split()
    found = json.loads(subprocess.run(["docker", "inspect", *ids], capture_output=True, check=True).stdout)
    ran = {c["Config"]["Labels"]["com.docker.compose.service"]: c["Config"]["Env"] for c in found}
    project.down()
    return {"result": result, "rows": rows, "ran": ran, "images": project.image_checks}


def _user_state(src: Project) -> str:
    """An account with a key and a monitor, and window_days 45: the key's display prefix."""
    with src.owner() as conn:
        dsn = conn.info.dsn.replace("user=es_owner", "user=es_api") + f" password={ROLE_PASSWORDS['es_api']}"

        async def minted() -> tuple[Any, str]:
            ip_key = (src.run_dir / "secrets" / "api" / "es-app-keys.ip_key").read_bytes()
            async with await psycopg.AsyncConnection.connect(dsn) as aconn:
                account = await new_account(aconn, 4343)
                return account, (await mint_key(aconn, account_id=account, name="drill", ip_key=ip_key)).display_prefix

        account, prefix = asyncio.run(minted())
        plant_monitor(conn, account, "harbor ferry")
        conn.execute("UPDATE policy_config SET value = '45' WHERE key = 'window_days'")
    return prefix


@pytest.mark.parametrize("path", ["snapshot", "cold"])
def test_the_drill_passes_on_its_path_with_each_step_timed(drills: dict[str, Any], path: str) -> None:
    result = drills[path]["result"]
    assert result["result"] == "pass" and result["path"] == path, result
    assert list(result["steps"]) == list(drill.STEPS) and drill.STEPS[0] == "images"
    assert all(s > 0 for step, s in result["steps"].items() if step != "images")  # a lookup may round to 0.0
    assert drills[path]["images"] == ["present, no login"]
    assert result["seconds"] >= sum(result["steps"].values()) - 0.001 * len(drill.STEPS)  # each rounded to 1 ms


@pytest.mark.parametrize("path", ["snapshot", "cold"])
def test_the_restored_database_holds_the_copy_and_the_records_made_since(drills: dict[str, Any], path: str) -> None:
    assert drills[path]["rows"] == {"monitors": (1,), "window": (45,), "key": ("revoked",), "gate": ("open",)}


@pytest.mark.parametrize("path", ["snapshot", "cold"])
def test_only_db_and_api_ran_in_drill_mode_and_nothing_was_written_to_the_bucket(
    drills: dict[str, Any], path: str
) -> None:
    ran = drills[path]["ran"]
    assert set(ran) == {"db", "api"}  # migrate's runs are --rm; no worker, extract or proxy
    assert "ES_MODE=drill" in ran["api"]
    assert sorted((drills["bucket"] / "safety").iterdir()) == drills["safety"]
    assert len(userstate.DirectoryStore(drills["bucket"]).list(userstate.MANIFESTS)) == 1
