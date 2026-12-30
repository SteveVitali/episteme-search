"""``es-restore``'s choice of manifest, the drill harness and drill mode, without a database (Part 03 §3.11.3; Part 09
§9.10; REQ-D1-22, REQ-D1-23 (its M4c.5 part: the configuration test), REQ-F2-12; M4c.5b, ADR-079).

Drill mode refuses every vendor and webhook call and every storage write, and starts no worker; the dump and the
ops-check timers and their services do not start on the drill VM, and ``es-stack`` starts ``db`` only there.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest
from es_host import drill, images, userstate
from es_host.google import STORAGE, GoogleError, Session

from es.clock import FakeClock
from es.config.settings import Settings
from es.monitors.guarded import GuardedClient
from es.shell.safety import ReadOnlyStore, SafetyStoreError, store_from_env
from es.vendors.factory import RealClientRefusedError, require_real_client
from tests.conftest import TEST_EPOCH
from tests.support.images import APP, DB, REGISTRY, World, release
from tests.support.pins import REPO_ROOT

SYSTEMD = REPO_ROOT / "ops/vm/systemd"


def _copy(store: userstate.DirectoryStore, n: int, migration: int, body: bytes, *, sha: str | None = None) -> None:
    objects = [f"{userstate.HOURLY}{n:012d}.dump"]
    store.put(objects[0], body)
    manifest = {"copy": n, "time": "t", "clock": 1, "migration": migration,
                "sha256": sha or hashlib.sha256(body).hexdigest(), "objects": objects}  # fmt: skip
    store.put(f"{userstate.MANIFESTS}{n:012d}.json", json.dumps(manifest).encode())


def test_the_newest_manifest_at_or_below_the_schema_with_its_dump_is_chosen(tmp_path: Path) -> None:
    store = userstate.DirectoryStore(tmp_path)
    assert userstate.choose(store, 5) is None
    _copy(store, 1, 3, b"one")
    _copy(store, 2, 4, b"two")
    _copy(store, 3, 5, b"three")  # after a migration
    _copy(store, 4, 4, b"four", sha="0" * 64)  # its dump does not match
    store.put(f"{userstate.MANIFESTS}000000000005.json", b"{not json")
    store.put(f"{userstate.MANIFESTS}6.json", b"{}")  # not a manifest's name
    chosen = userstate.choose(store, 4)
    assert chosen is not None and chosen[0]["copy"] == 2 and chosen[1] == b"two"
    assert userstate.choose(store, 5)[0]["copy"] == 3  # type: ignore[index]
    (tmp_path / userstate.HOURLY / "000000000002.dump").unlink()  # gone (the lifecycle rule)
    assert userstate.choose(store, 4)[0]["copy"] == 1  # type: ignore[index]
    assert userstate.choose(store, 2) is None


class _Unreadable(userstate.DirectoryStore):
    """A bucket that lists ``name`` but fails to read it (a 403, a 503, a timeout)."""

    def __init__(self, root: Path, name: str) -> None:
        super().__init__(root)
        self.name = name

    def get(self, name: str) -> bytes:
        if name == self.name:
            raise GoogleError("storage get: HTTP 503")
        return super().get(name)


@pytest.mark.parametrize("unreadable", ["dump", "manifest"])
def test_a_listed_copy_that_cannot_be_read_stops_es_restore_and_nothing_is_marked(
    tmp_path: Path, unreadable: str
) -> None:
    """Only a dump the listing lacks, or one whose SHA-256 differs, is passed over; passing over an unreadable one would
    load the older copy and record the newer number (§3.11.3 step 3), losing that copy for good."""
    _copy(userstate.DirectoryStore(tmp_path), 1, 3, b"one")
    _copy(userstate.DirectoryStore(tmp_path), 2, 3, b"two")
    name = f"{userstate.HOURLY}000000000002.dump" if unreadable == "dump" else f"{userstate.MANIFESTS}000000000002.json"
    store = _Unreadable(tmp_path, name)
    with pytest.raises(GoogleError, match="503"):
        userstate.choose(store, 3)

    class Pg(userstate.Postgres):
        def query(self, statement: str) -> list[str]:
            return ["3"]

        def script(self, text: bytes) -> None:
            raise AssertionError("nothing is loaded or marked")

    assert userstate.main_restore(Pg(), store) == 1


def test_a_failed_load_reports_its_error_line_without_the_row(capsys: pytest.CaptureFixture[str]) -> None:
    stderr = ('psql:<stdin>:40: ERROR:  invalid input syntax for type uuid: "someone@example.test"\n'
              'CONTEXT:  COPY accounts, line 1: "0190 someone@example.test Some One"\n'
              "DETAIL:  Failing row contains (someone@example.test).\n")  # fmt: skip
    pg = userstate.Postgres((sys.executable, "-c", f"import sys; sys.stderr.write({stderr!r}); sys.exit(3)"))
    with pytest.raises(userstate.RestoreError) as caught:
        pg.run("psql")
    assert str(caught.value) == "psql: exit 3: psql:<stdin>:40: ERROR:  invalid input syntax for type uuid"


def test_a_bucket_directory_is_create_only(tmp_path: Path) -> None:
    store = userstate.DirectoryStore(tmp_path)
    store.put("userstate/hourly/000000000001.dump", b"a")
    with pytest.raises(FileExistsError):
        store.put("userstate/hourly/000000000001.dump", b"b")
    assert store.get("userstate/hourly/000000000001.dump") == b"a" and store.list("userstate/") == [
        "userstate/hourly/000000000001.dump"
    ]


@pytest.mark.parametrize(("umask", "mode"), [(0o022, 0o644), (0o002, 0o664), (0o077, 0o600)], ids=["022", "002", "077"])
def test_a_stored_object_has_a_plain_file_s_mode_so_another_uid_with_the_grant_reads_it(
    tmp_path: Path, umask: int, mode: int
) -> None:
    """M4c.10c (ADR-089): a bucket's objects are readable by every reader with the grant, so the directory store's are
    created as a plain file is (``0o666 & ~umask``), and its root directory is the access control. ``mkstemp``'s 0600
    kept the drill's copy from ``migrate``'s gate (uid 10001) on CI's Linux runner (nightly 52224716014)."""
    old = os.umask(umask)
    try:
        store = userstate.DirectoryStore(tmp_path)
        store.put("userstate/manifests/000000000001.json", b"{}")
    finally:
        os.umask(old)
    st = (tmp_path / "userstate/manifests/000000000001.json").stat()
    assert stat.S_IMODE(st.st_mode) == mode
    assert bool(st.st_mode & stat.S_IROTH) is (umask != 0o077)  # another uid reads it unless the umask says no
    assert not [p for p in tmp_path.rglob(".put-*")]  # the temporary name is gone


class Harness:
    def __init__(self, *, fail: str | None = None, path: str = "snapshot") -> None:
        self.calls: list[tuple[str, ...]] = []
        self.fail, self.path, self.t = fail, path, 0.0

    def compose(self, *args: str) -> str:
        self.calls.append(args)
        if self.fail and self.fail in " ".join(args):
            raise RuntimeError("exit 1")
        return ""

    def restore(self) -> str:
        self.calls.append(("es-restore",))
        if self.fail == "es-restore":
            raise RuntimeError("no copy")
        return f"es-restore: {self.path} path: loaded copy 7 (14 tables); userstate_copy 7; restored set"

    def tick(self) -> float:
        self.t += 1.5
        return self.t

    def images(self) -> str:
        self.calls.append(("es-images",))
        if self.fail == "images":
            raise RuntimeError("es-images: failed: docker pull …: exit 1")
        return "es-images: present: app@sha256:aaaaaaaaaaaa, db@sha256:dddddddddddd"


@pytest.mark.parametrize("path", ["snapshot", "cold"])
def test_the_drill_runs_its_steps_in_order_times_each_and_starts_no_worker_extract_or_proxy(path: str) -> None:
    h = Harness(path=path)
    run = drill.Drill(h.compose, lambda: h.calls.append(("roles",)), h.restore,
                      lambda: {"http": 200, "body": {"status": "ok"}}, FakeClock(TEST_EPOCH), h.tick,
                      images=h.images)  # fmt: skip
    result = run.run()
    assert h.calls == [("es-images",), ("up", "--detach", "--wait", "db"),
                       ("run", "--rm", "migrate", "python", "-m", "es.ops.migrate_and_gate", "--migrate-only"),
                       ("roles",), ("es-restore",), ("run", "--rm", "--no-deps", "migrate"),
                       ("up", "--detach", "--no-deps", "--wait", "api")]  # fmt: skip
    assert not {w for c in h.calls for w in c} & {"worker", "extract", "proxy"}
    assert result["result"] == "pass" and result["path"] == path and result["failed"] is None
    assert list(result["steps"]) == list(drill.STEPS) and all(s == 1.5 for s in result["steps"].values())
    assert result["seconds"] == 1.5 * (2 * len(drill.STEPS) + 1) and result["at"] == TEST_EPOCH.isoformat()


@pytest.mark.parametrize(("fail", "step"), [("images", "images"), ("--migrate-only", "migrate-only"),
                                            ("es-restore", "es-restore"), ("--no-deps migrate", "gate")])  # fmt: skip
def test_a_failing_step_ends_the_drill_as_its_result(fail: str, step: str) -> None:
    h = Harness(fail=fail)
    result = drill.Drill(h.compose, lambda: None, h.restore, lambda: None, FakeClock(TEST_EPOCH), h.tick,
                         images=h.images).run()  # fmt: skip
    assert result["result"] == "fail" and result["failed"] == step and "RuntimeError" in result["reason"]
    assert list(result["steps"])[-1] == step  # nothing after it ran
    if step == "images":  # M4c.10's failure, now at the first step and named: no compose ran
        assert h.calls == [("es-images",)] and "docker pull" in result["reason"]


def test_a_drill_cannot_be_built_without_its_images_step() -> None:
    h = Harness()
    with pytest.raises(TypeError, match="images"):
        drill.Drill(h.compose, lambda: None, h.restore, lambda: None)  # type: ignore[call-arg]
    assert drill.STEPS[0] == "images"


@pytest.mark.parametrize("after_es_stack", [True, False], ids=["after es-stack", "alone"])
def test_the_images_step_is_a_lookup_after_es_stack_and_the_pull_without_it(
    tmp_path: Path, after_es_stack: bool
) -> None:
    """D-M4c.10-1 (ADR-087): es-drill's ``images`` step is ``es_host.images.ensure`` on the release. After
    ``es-stack start`` (RB-5 step 7) both images are in the store: two lookups, no token, no pull. On a store
    ``es-stack`` never filled it logs in once and pulls both by digest, then the drill goes on."""

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    world = World(run_dir)
    if after_es_stack:
        world.present = {f"{REGISTRY}/app@{APP}", f"{REGISTRY}/db@{DB}"}
    rel = release(tmp_path)
    h = Harness()

    def pull() -> str:
        return images.ensure(rel, run=world.run, read=world.read, run_dir=run_dir)

    result = drill.Drill(h.compose, lambda: None, h.restore, lambda: {"http": 200, "body": {"status": "ok"}},
                         FakeClock(TEST_EPOCH), h.tick, images=pull).run()  # fmt: skip
    assert result["result"] == "pass" and next(iter(result["steps"])) == "images"
    pulls = [c[-1] for c in world.calls if "pull" in c]
    assert pulls == ([] if after_es_stack else [f"{REGISTRY}/app@{APP}", f"{REGISTRY}/db@{DB}"])
    assert (world.reads == []) is after_es_stack and list(run_dir.iterdir()) == []


def test_drill_mode_refuses_every_vendor_webhook_and_storage_write_and_starts_no_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ES_MODE", "drill")
    monkeypatch.setenv("ES_DATABASE_URL", "postgresql://es_worker@127.0.0.1:9/es")  # never reached
    settings = Settings.from_env()
    for service in ("anthropic", "voyage", "github", "storage"):
        with pytest.raises(RealClientRefusedError, match="drill"):
            require_real_client(settings, service=service, secret_file=None)
    client = GuardedClient()
    with pytest.raises(RealClientRefusedError):
        asyncio.run(client.check("https://receiver.example/hook"))
    with pytest.raises(RealClientRefusedError):
        asyncio.run(client.send("https://receiver.example/hook", b"{}", {}))
    for env in ({"ES_SAFETY_DIR": str(tmp_path)}, {"ES_BACKUP_BUCKET": "project-es-backup"}):
        store = store_from_env({"ES_MODE": "drill", **env})
        assert isinstance(store, ReadOnlyStore), env
        with pytest.raises(SafetyStoreError, match="drill"):
            asyncio.run(store.put("safety/000000000001-00000000.json", b"{}"))
    assert asyncio.run(store_from_env({"ES_MODE": "drill", "ES_SAFETY_DIR": str(tmp_path)}).list("safety/")) == []
    worker = subprocess.run([sys.executable, "-m", "es.worker"], capture_output=True, text=True, timeout=60,
                            env={**os.environ, "ES_MODE": "drill"}, check=False)  # fmt: skip
    assert worker.returncode == 2 and "worker: not started in ES_MODE=drill" in worker.stderr


def _unit(name: str) -> str:
    return (SYSTEMD / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["es-userstate-dump.timer", "es-userstate-dump.service", "es-ops-check.timer",
                                  "es-ops-check.service"])  # fmt: skip
def test_the_dump_and_ops_check_units_do_not_start_on_the_drill_vm(name: str) -> None:
    assert "ConditionPathExists=!/etc/es/drill\n" in _unit(name)
    assert str(userstate.DRILL_MARKER) == "/etc/es/drill"


def test_the_dump_runs_hourly_at_ten_past_and_its_entry_refuses_on_the_drill_vm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert re.search(r"^OnCalendar=\*-\*-\* \*:10:00 UTC$", _unit("es-userstate-dump.timer"), re.M)
    assert "ExecStart=/usr/bin/python3 -P /opt/es/host/bin/es-userstate-dump" in _unit("es-userstate-dump.service")
    marker = tmp_path / "drill"
    marker.touch()
    monkeypatch.setattr(userstate, "DRILL_MARKER", marker)
    assert userstate.main(userstate.Postgres(("false",)), userstate.DirectoryStore(tmp_path)) == 2
    assert not (tmp_path / "userstate").exists()


def test_es_stack_starts_only_db_on_the_drill_vm_and_passes_the_mode_to_compose() -> None:
    script = (REPO_ROOT / "ops/vm/bin/es-stack").read_text(encoding="utf-8")
    drill_branch = script[script.index("if [[ $drill -eq 1 ]]; then\n      echo") :]
    assert "export ES_MODE=drill" in script and drill_branch.index("exit 0") < drill_branch.index("compose run")
    prod = (REPO_ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    assert prod.count("ES_MODE: ${ES_MODE:-production}") == 3  # migrate, api, worker


def test_es_drill_runs_only_on_the_drill_vm(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(userstate, "DRILL_MARKER", tmp_path / "absent")
    assert drill.main() == 2


def test_the_bucket_lists_every_page_reads_and_creates_only_through_the_host_session() -> None:
    """es-vm@'s calls (``es_host.google``): the JSON API on ``storage.googleapis.com`` only, an upload that never
    overwrites (``ifGenerationMatch=0``), errors that name the call and not the body."""
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []
    pages = {"": {"items": [{"name": "userstate/manifests/000000000002.json"}], "nextPageToken": "p2"},
             "p2": {"items": [{"name": "userstate/manifests/000000000001.json"}]}}  # fmt: skip

    def fetch(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        calls.append((method, url, headers, body))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        if method == "GET" and "alt" not in query:
            return 200, json.dumps(pages[query.get("pageToken", [""])[0]]).encode()
        if method == "GET":
            return (
                (200, b"dump")
                if url.split("?", maxsplit=1)[0].endswith("hourly%2F000000000001.dump")
                else (404, b"secret")
            )
        return (412, b"exists") if "000000000009" in url else (200, b"{}")

    bucket = userstate.Bucket(Session("p-1", "vm-token", fetch), "p-1-es-backup")
    assert bucket.list(userstate.MANIFESTS) == [f"{userstate.MANIFESTS}{n:012d}.json" for n in (1, 2)]
    assert bucket.get("userstate/hourly/000000000001.dump") == b"dump"
    with pytest.raises(GoogleError, match="storage get: HTTP 404") as caught:
        bucket.get("userstate/hourly/000000000002.dump")
    assert "secret" not in str(caught.value)
    bucket.put("userstate/manifests/000000000003.json", b"{}")
    with pytest.raises(GoogleError, match="storage put: HTTP 412"):  # never an overwrite
        bucket.put("userstate/manifests/000000000009.json", b"{}")
    method, url, headers, body = calls[-2]
    assert method == "POST" and body == b"{}" and headers["Authorization"] == "Bearer vm-token"
    assert url.startswith(f"{STORAGE}/upload/storage/v1/b/p-1-es-backup/o?")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["ifGenerationMatch"] == ["0"]
    assert {urllib.parse.urlsplit(c[1]).netloc for c in calls} == {"storage.googleapis.com"}
