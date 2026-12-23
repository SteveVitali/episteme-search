"""``es-deploy`` on a recording host and the fake clock (Part 09 §9.9's step table; REQ-D1-19, REQ-D1-18's refusal
clause; ADR-077).

The strict three-argument pattern and M4c.1's digest rule (a tag, a foreign registry, another repository, a fourth
argument, a pattern mismatch: refused at step 1, before the lock); a good release through the eight steps in order;
``db`` recreated only when its digest changed, with ``api`` stopped meanwhile so the proxy holds requests; the
user-state copy only when migrations are pending, and always before ``migrate``; the proxy reloaded, recreated or left
alone; ``applied.json`` with the last five; a failure at each step stops there with ``deploy.failed`` naming it; the
lock. ``SystemHost`` against a fake ``docker`` and ``install.sh --check`` on a scratch root (the host-file comparison
``deploy.applied`` reports, on a fixture with a mismatch). The release under real Compose is
``tests/images/test_deploy_compose.py``.
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from es_host import deploy as deploy_module
from es_host.deploy import KEEP, Deploy, DeployFailed, HostError, Release, SystemHost, main

from es.clock import FakeClock
from tests.support.pins import REPO_ROOT

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
REGISTRY = "us-central1-docker.pkg.dev/es-test-project/es"
APP = "sha256:" + "a" * 64
DB = "sha256:" + "d" * 64
SHA = "1" * 40
CADDYFILE = b"search.example {\n}\n"
VALUED = ("--wait-timeout", "--config", "--adapter")  # options whose value the recorded words leave out


class FakeHost:
    """Records every call in order; ``fail`` names a call (``"compose up … api"`` by its words) that raises."""

    def __init__(self, tmp: Path, *, pending: str = "none", fail: str = "", registry: str = REGISTRY,
                 caddyfile: bytes = CADDYFILE) -> None:  # fmt: skip
        self.tmp = tmp
        self.calls: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.pending = pending
        self.fail = fail
        self._registry = registry
        self.caddyfile = caddyfile
        self.running: dict[str, str] = {}  # service -> container id
        self.digests: dict[str, str] = {}  # service -> the digest its container was created from
        self.healthy_after = 0  # healthz answers ok from this call on
        self.health_calls = 0
        self.differ: list[str] = []
        self.clock = 0.0

    def _call(self, text: str) -> None:
        self.calls.append(text)
        if self.fail and text.startswith(self.fail):
            raise HostError(f"{text}: exit 1: planted")

    def registry(self) -> str:
        self._call("registry")
        return self._registry

    def login(self, registry: str) -> None:
        self._call(f"login {registry}")

    def pull(self, reference: str) -> None:
        self._call(f"pull {reference}")

    def extract(self, reference: str, dest: Path) -> None:
        self._call(f"extract {reference}")
        for name in deploy_module.RELEASE_FILES:
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            (dest / name).write_text(name)
        for name in deploy_module.RELEASE_DIRS:
            (dest / name).mkdir(exist_ok=True)
        (dest / "ops/Caddyfile").write_bytes(self.caddyfile)

    def validate(self, release_dir: Path) -> None:
        self._call(f"validate {release_dir.name}")

    def compose(self, release_dir: Path, *args: str, timeout: float = 600) -> str:
        words = [a for i, a in enumerate(args) if not a.startswith("-") and args[i - 1] not in VALUED]
        self._call("compose " + " ".join(words))
        if args[:1] == ("up",):
            for service in words[1:]:
                if True:
                    recreate = "--force-recreate" in args or service in ("api", "db") or service not in self.running
                    if service == "proxy":
                        recreate = service not in self.running or getattr(self, "proxy_digest_changed", False)
                    if recreate:
                        self.running[service] = f"{service}-{len(self.calls)}"
                        if service == "db":
                            env = (release_dir / "release.env").read_text()
                            self.digests["db"] = env.split("ES_DB_DIGEST=", 1)[1].split("\n", 1)[0]
        if "--pending" in args:
            return f"migrate_and_gate: pending: {self.pending}\n"
        return ""

    def container(self, release_dir: Path, service: str) -> str:
        return self.running.get(service, "")

    def start(self, container: str) -> None:
        assert container == self.running["api"]  # the old api's own container
        self._call("compose start api")

    def running_digest(self, release_dir: Path, service: str) -> str | None:
        return self.digests.get(service) if service in self.running else None

    def roles(self, *roles: str) -> None:
        self._call("roles " + " ".join(roles))

    def userstate_copy(self) -> None:
        self._call("userstate-copy")

    def healthz(self, release_dir: Path) -> dict[str, Any] | None:
        self.health_calls += 1
        env = (release_dir / "release.env").read_text()
        digest = env.split("ES_APP_DIGEST=", 1)[1].split("\n", 1)[0]
        if self.health_calls > self.healthy_after:
            return {"http": 200, "body": {"status": "ok", "release": digest}}
        return {"http": 503, "body": {"status": 503, "detail": "starting"}}

    def host_files(self, release_dir: Path) -> list[str]:
        self._call("host-files")
        return list(self.differ)

    def log(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def progress(self, event: dict[str, Any]) -> None:
        pass

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def monotonic(self) -> float:
        return self.clock


def _deploy(tmp: Path, host: FakeHost, **kwargs: Any) -> Deploy:
    return Deploy(host, FakeClock(NOW), releases=tmp / "releases", current=tmp / "current",
                  state_dir=tmp / "state", proxy_dir=tmp / "proxy", **kwargs)  # fmt: skip


def _run(tmp: Path, host: FakeHost, argv: list[str] | None = None, **kwargs: Any) -> int:
    paths = {"releases": tmp / "releases", "current": tmp / "current", "state_dir": tmp / "state",
             "proxy_dir": tmp / "proxy", **kwargs}  # fmt: skip
    return main(argv if argv is not None else [APP, DB, SHA], host, FakeClock(NOW), **paths)


def _steps(host: FakeHost) -> list[str]:
    return [c for c in host.calls if c != "registry"]


# ---- step 1: the arguments and the digest rule (REQ-D1-18) ------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param([f"{REGISTRY}/app:latest", DB, SHA], id="a tag"),
        pytest.param(["latest", DB, SHA], id="a bare tag"),
        pytest.param([f"{APP}:v1", DB, SHA], id="a tag beside the digest"),
        pytest.param([f"ghcr.io/evil/app@{APP}", DB, SHA], id="a foreign registry"),
        pytest.param([APP, f"us-central1-docker.pkg.dev/es-test-project/other/db@{DB}", SHA], id="another repository"),
        pytest.param([APP, f"{REGISTRY}/db@{DB}", SHA], id="a full reference"),
        pytest.param([APP, DB, SHA, "--force"], id="a fourth argument"),
        pytest.param([APP, DB], id="two arguments"),
        pytest.param(["sha256:" + "A" * 64, DB, SHA], id="upper-case hex"),
        pytest.param(["sha256:" + "a" * 63, DB, SHA], id="a short digest"),
        pytest.param([APP, DB, "1" * 39], id="a short commit"),
        pytest.param([APP, DB, "main"], id="a branch for the commit"),
        pytest.param([APP, DB, SHA + "\n"], id="a trailing newline"),
        pytest.param([APP, DB, f"{SHA};id"], id="a shell suffix"),
    ],
)
def test_a_tag_a_foreign_registry_another_repository_a_fourth_argument_or_a_mismatch_is_refused(
    tmp_path: Path, argv: list[str]
) -> None:
    host = FakeHost(tmp_path)
    assert _run(tmp_path, host, argv) == 2
    (event,) = host.events
    assert event["event"] == "deploy.failed" and event["step"] == 1
    assert host.calls == []  # nothing pulled, no lock taken, nothing read
    assert not (tmp_path / "state").exists()
    assert set(event) <= {"event", "severity", "step", "reason", "git_sha"}
    assert "evil" not in json.dumps(event) and "--force" not in json.dumps(event)  # no raw argument in the line


def test_the_digest_rule_refuses_a_registry_outside_a_project_s_es_repository(tmp_path: Path) -> None:
    host = FakeHost(tmp_path, registry="us-central1-docker.pkg.dev/es-test-project/other")
    assert _run(tmp_path, host) == 2
    (event,) = host.events
    assert event["step"] == 1 and event["reason"].startswith("digest rule:") and event["git_sha"] == SHA
    assert _steps(host) == []


def test_the_references_pulled_are_the_digests_in_the_project_s_es_repository(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    assert _run(tmp_path, host) == 0
    assert [c for c in host.calls if c.startswith("pull")] == [f"pull {REGISTRY}/app@{APP}", f"pull {REGISTRY}/db@{DB}"]


# ---- a good release ------------------------------------------------------------------------------------------------


def test_a_first_release_runs_the_eight_steps_in_order_and_logs_deploy_applied(tmp_path: Path) -> None:
    host = FakeHost(tmp_path, pending="0001 0002 0003")
    assert _run(tmp_path, host) == 0
    assert _steps(host) == [
        f"login {REGISTRY}", f"pull {REGISTRY}/app@{APP}", f"pull {REGISTRY}/db@{DB}", f"extract {REGISTRY}/app@{APP}",
        f"validate {SHA}",
        "compose up db", "roles es_owner",  # step 3: nothing serves yet, so nothing to stop
        "compose run migrate python es.ops.migrate_and_gate", "userstate-copy", "compose run migrate",
        "roles es_api es_worker",
        "compose up api",
        "compose up proxy",
        "compose up extract worker",
        "host-files",
    ]  # fmt: skip
    (event,) = host.events
    assert event == {
        "event": "deploy.applied", "git_sha": SHA, "app_digest": APP, "db_digest": DB, "releases": [SHA],
        "db_recreated": True, "migrations_pending": True, "proxy": "started", "host_files": "match",
        "host_files_differ": [],
    }  # fmt: skip
    release = tmp_path / "releases" / SHA
    assert (release / "release.env").read_text() == (
        f"ES_REGISTRY={REGISTRY}\nES_APP_DIGEST={APP}\nES_DB_DIGEST={DB}\nES_GIT_SHA={SHA}\n"
        "ES_BACKUP_BUCKET=es-test-project-es-backup\n"  # the safety records' bucket (Part 09 §9.10; M4c.5a)
    )
    assert (tmp_path / "current").resolve() == release.resolve()
    assert (tmp_path / "proxy" / "Caddyfile").read_bytes() == CADDYFILE
    applied = json.loads((tmp_path / "state" / "applied.json").read_text())
    assert applied == {"releases": [{"git_sha": SHA, "app_digest": APP, "db_digest": DB,
                                     "applied_at": NOW.isoformat()}]}  # fmt: skip


def _second(tmp: Path, host: FakeHost, app: str = "sha256:" + "b" * 64, db: str = DB, sha: str = "2" * 40) -> int:
    first = FakeHost(tmp)
    assert _run(tmp, first) == 0
    host.running, host.digests = dict(first.running), dict(first.digests)
    return _run(tmp, host, [app, db, sha])


def test_a_release_with_the_same_db_and_no_migration_leaves_db_alone_and_makes_no_copy(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    assert _second(tmp_path, host) == 0
    steps = _steps(host)
    assert "compose up db" not in steps and "compose stop api" not in steps
    assert "userstate-copy" not in steps and "compose run migrate" in steps  # the gate runs on every release
    assert host.events[-1]["db_recreated"] is False and host.events[-1]["migrations_pending"] is False
    assert host.events[-1]["proxy"] == "unchanged"


def test_a_new_db_digest_stops_api_recreates_db_and_starts_the_old_api_before_migrate(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    assert _second(tmp_path, host, db="sha256:" + "e" * 64) == 0
    steps = _steps(host)
    i = steps.index("compose stop api")
    assert steps[i : i + 3] == ["compose stop api", "compose up db", "compose start api"]
    assert i < steps.index("compose run migrate") < steps.index("compose up api")


def test_pending_migrations_make_the_user_state_copy_first_and_a_refused_copy_stops_before_migrate(
    tmp_path: Path,
) -> None:
    host = FakeHost(tmp_path, pending="0004")
    assert _second(tmp_path, host) == 0
    steps = _steps(host)
    assert steps.index("userstate-copy") < steps.index("compose run migrate")
    refused = FakeHost(tmp_path / "again", pending="0004", fail="userstate-copy")
    assert _second(tmp_path / "again", refused) == 1
    assert refused.events[-1]["step"] == 4 and "compose run migrate" not in _steps(refused)


def test_the_system_hook_is_es_userstate_dump_and_its_absence_stops_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step-4 contract M4c.5b implements: the file, run with no argument; exit 0 means a copy was made."""
    assert Path("/opt/es/host/bin/es-userstate-dump") == deploy_module.USERSTATE_COPY
    monkeypatch.setattr(deploy_module, "USERSTATE_COPY", tmp_path / "es-userstate-dump")
    with pytest.raises(HostError, match="is not installed"):
        SystemHost().userstate_copy()
    tool = tmp_path / "es-userstate-dump"
    tool.write_text('#!/bin/sh\n[ $# -eq 0 ] && echo copied > "$(dirname "$0")/made" && exit 0\nexit 3\n')
    tool.chmod(0o755)
    SystemHost().userstate_copy()
    assert (tmp_path / "made").read_text() == "copied\n"
    tool.write_text("#!/bin/sh\nexit 3\n")
    with pytest.raises(HostError, match="exit 3"):
        SystemHost().userstate_copy()


def test_api_is_waited_for_until_healthz_reports_the_new_digest_and_times_out_at_180_s(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    host.healthy_after = 5
    assert _second(tmp_path, host) == 0
    slow = FakeHost(tmp_path / "slow")
    slow.healthy_after = 10_000
    assert _second(tmp_path / "slow", slow) == 1
    event = slow.events[-1]
    assert event["step"] == 5 and "within 180 s" in event["reason"] and slow.clock >= 180
    assert "compose up proxy" not in _steps(slow)  # stopped there: nothing later ran


def test_a_changed_caddyfile_is_installed_and_reloaded_and_a_new_proxy_digest_recreates_it(tmp_path: Path) -> None:
    host = FakeHost(tmp_path, caddyfile=CADDYFILE + b"# changed\n")
    assert _second(tmp_path, host) == 0
    i = host.calls.index("compose up proxy")
    assert host.calls[i + 1] == "compose exec proxy caddy reload"  # the same container, reloaded
    assert host.events[-1]["proxy"] == "reloaded"
    assert (tmp_path / "proxy" / "Caddyfile").read_bytes() == CADDYFILE + b"# changed\n"
    bumped = FakeHost(tmp_path / "bump")
    bumped.proxy_digest_changed = True  # type: ignore[attr-defined]
    assert _second(tmp_path / "bump", bumped) == 0
    assert bumped.events[-1]["proxy"] == "recreated" and "compose exec proxy caddy reload" not in bumped.calls


def test_applied_json_keeps_the_last_five_newest_first_and_a_redeploy_moves_to_the_front(tmp_path: Path) -> None:
    shas = [str(i) * 40 for i in range(1, 8)]
    for i, sha in enumerate(shas):
        assert _run(tmp_path, FakeHost(tmp_path), ["sha256:" + f"{i:x}" * 64, DB, sha]) == 0
    kept = [e["git_sha"] for e in json.loads((tmp_path / "state" / "applied.json").read_text())["releases"]]
    assert kept == shas[::-1][:KEEP] and KEEP == 5
    assert sorted(p.name for p in (tmp_path / "releases").iterdir()) == sorted(kept)  # older directories removed
    host = FakeHost(tmp_path)
    assert _run(tmp_path, host, ["sha256:" + "4" * 64, DB, shas[3]]) == 0  # a rollback to one of the five
    kept = [e["git_sha"] for e in json.loads((tmp_path / "state" / "applied.json").read_text())["releases"]]
    assert kept == [shas[3], shas[6], shas[5], shas[4], shas[2]]
    assert host.events[-1]["releases"] == kept


def test_deploy_applied_reports_installed_host_files_that_differ_from_the_release(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    host.differ = ["/opt/es/host/bin/es-edge"]
    assert _run(tmp_path, host) == 0
    assert host.events[-1]["host_files"] == "mismatch"
    assert host.events[-1]["host_files_differ"] == ["/opt/es/host/bin/es-edge"]


# ---- a failure at each step ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fail", "step"),
    [
        ("login", 2), ("pull", 2), ("extract", 2), ("validate", 2),
        ("compose up db", 3), ("roles es_owner", 3),
        ("compose run migrate python", 4), ("compose run migrate", 4), ("roles es_api", 4),
        ("compose up api", 5),
        ("compose up proxy", 6),
        ("compose up extract", 7),
    ],
)  # fmt: skip
def test_a_failure_at_each_step_stops_there_and_logs_deploy_failed_naming_it(
    tmp_path: Path, fail: str, step: int
) -> None:
    host = FakeHost(tmp_path, fail=fail)
    assert _run(tmp_path, host) == 1
    (event,) = host.events
    assert event["event"] == "deploy.failed" and event["severity"] == "ERROR"
    assert event["step"] == step and event["git_sha"] == SHA and "planted" in event["reason"]
    failed_at = next(i for i, c in enumerate(host.calls) if c.startswith(fail))
    assert host.calls[failed_at + 1 :] == []  # nothing after the failure
    assert not (tmp_path / "state" / "applied.json").exists() and not (tmp_path / "current").exists()


def test_a_failed_host_file_comparison_is_reported_and_the_release_still_recorded(tmp_path: Path) -> None:
    """Step 8 compares first and never fails on it: once applied.json lists a release, its tags must follow."""
    host = FakeHost(tmp_path, fail="host-files")
    assert _run(tmp_path, host) == 0
    event = host.events[-1]
    assert event["event"] == "deploy.applied" and event["host_files"] == "unknown"
    assert "planted" in event["host_files_differ"][0]
    assert json.loads((tmp_path / "state" / "applied.json").read_text())["releases"][0]["git_sha"] == SHA


def test_a_failed_db_recreation_starts_the_old_api_again(tmp_path: Path) -> None:
    """Before step 5 the old release still serves: the api stopped for the db is started even when the db fails."""
    host = FakeHost(tmp_path, fail="compose up db")
    assert _second(tmp_path, host, db="sha256:" + "e" * 64) == 1
    assert host.events[-1]["step"] == 3
    assert _steps(host)[-3:] == ["compose stop api", "compose up db", "compose start api"]


def test_a_rollback_after_a_failed_db_change_recreates_the_db_the_release_names(tmp_path: Path) -> None:
    """Step 3 reads the running db, not applied.json: a release that failed after its own step 3 left its db."""
    first = FakeHost(tmp_path)
    assert _run(tmp_path, first) == 0  # applied: DB
    failed = FakeHost(tmp_path, fail="compose run migrate python")
    failed.running, failed.digests = dict(first.running), dict(first.digests)
    other = "sha256:" + "e" * 64
    assert _run(tmp_path, failed, [APP, other, "2" * 40]) == 1  # its db is now running
    assert failed.digests["db"] == other
    back = FakeHost(tmp_path)
    back.running, back.digests = dict(failed.running), dict(failed.digests)
    assert _run(tmp_path, back) == 0  # the first release again
    assert "compose up db" in _steps(back) and back.events[-1]["db_recreated"] is True
    assert back.digests["db"] == DB


def test_a_signal_fails_the_running_step_with_deploy_failed(tmp_path: Path) -> None:
    """A dropped SSH session (SIGHUP) or a cancelled job (SIGTERM) mid-step logs deploy.failed naming the step; the
    handlers are put back afterwards."""
    before = signal.getsignal(signal.SIGTERM)

    class Hung(FakeHost):
        def compose(self, release_dir: Path, *args: str, timeout: float = 600) -> str:
            if args[:4] == ("run", "--rm", "--no-deps", "migrate") and "--pending" not in args:
                os.kill(os.getpid(), signal.SIGTERM)
            return super().compose(release_dir, *args, timeout=timeout)

    host = Hung(tmp_path)
    assert _run(tmp_path, host) == 1
    assert host.events[-1]["step"] == 4 and host.events[-1]["reason"] == "interrupted by SIGTERM"
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_malformed_applied_json_fails_step_3_not_with_a_traceback(tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "applied.json").write_text('{"releases": [{"sha": 1}]}')
    host = FakeHost(tmp_path)
    assert _run(tmp_path, host) == 1
    assert host.events[-1]["step"] == 3


def test_a_release_image_without_its_files_fails_at_step_2(tmp_path: Path) -> None:
    class Empty(FakeHost):
        def extract(self, reference: str, dest: Path) -> None:
            self._call(f"extract {reference}")

    host = Empty(tmp_path)
    assert _run(tmp_path, host) == 1
    assert host.events[-1]["step"] == 2 and "carries no release files" in host.events[-1]["reason"]


def test_a_failed_reload_is_step_6_and_an_unwritable_state_is_step_8(tmp_path: Path) -> None:
    host = FakeHost(tmp_path, caddyfile=CADDYFILE + b"# changed\n", fail="compose exec proxy")
    assert _second(tmp_path, host) == 1 and host.events[-1]["step"] == 6
    # The file is in place now; the same release again still reloads, so the proxy does not keep the old config.
    again = FakeHost(tmp_path, caddyfile=CADDYFILE + b"# changed\n")
    again.running, again.digests = dict(host.running), dict(host.digests)
    assert _run(tmp_path, again, ["sha256:" + "b" * 64, DB, "2" * 40]) == 0
    assert "compose exec proxy caddy reload" in _steps(again) and again.events[-1]["proxy"] == "unchanged"
    state = tmp_path / "ro" / "state"
    host = FakeHost(tmp_path / "ro")
    state.mkdir(parents=True)
    (state / "lock").touch()
    state.chmod(0o500)  # the lock opens; applied.json's new file cannot be made
    try:
        assert _run(tmp_path / "ro", host, state_dir=state) == 1 and host.events[-1]["step"] == 8
    finally:
        state.chmod(0o700)


def test_the_migrate_pending_line_is_required(tmp_path: Path) -> None:
    host = FakeHost(tmp_path, pending="garbage")
    assert _run(tmp_path, host) == 1 and host.events[-1]["step"] == 4


# ---- the lock ------------------------------------------------------------------------------------------------------


def test_a_second_run_while_the_lock_is_held_is_refused(tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    with open(tmp_path / "state" / "lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        host = FakeHost(tmp_path)
        assert _run(tmp_path, host) == 2
        assert host.events[-1]["step"] == 1 and "lock" in host.events[-1]["reason"]
        assert host.calls == []
    assert _run(tmp_path, FakeHost(tmp_path)) == 0  # released: the next run goes ahead


def test_release_from_args_is_the_strict_pattern() -> None:
    assert Release.from_args([APP, DB, SHA]) == Release(APP, DB, SHA)
    with pytest.raises(DeployFailed) as refused:
        Release.from_args([APP, DB, SHA, SHA])
    assert refused.value.step == 1


# ---- SystemHost against a fake docker -------------------------------------------------------------------------------


@pytest.fixture
def fake_docker(tmp_path: Path) -> tuple[SystemHost, Path]:
    log = tmp_path / "docker.log"
    script = tmp_path / "docker"
    script.write_text(f"""#!/bin/sh
echo "$@" >> {log}
case "$1" in
  create) echo cid123 ;;
  cp) mkdir -p "$3" ;;
  compose)
    case "$*" in
      *"exec -T api"*) echo '{{"http": 200, "body": {{"status": "ok", "release": "{APP}"}}}}' ;;
      *"up --detach --no-deps broken"*) echo "service broken failed: the reason" >&2; exit 17 ;;
    esac ;;
esac
""")
    script.chmod(0o755)
    host = SystemHost()
    host.docker = str(script)
    return host, log


def test_system_host_copies_the_three_trees_out_of_the_image_and_removes_the_container(
    fake_docker: tuple[SystemHost, Path], tmp_path: Path
) -> None:
    host, log = fake_docker
    host.extract(f"{REGISTRY}/app@{APP}", tmp_path / "out")
    assert log.read_text().splitlines() == [
        f"create {REGISTRY}/app@{APP}", f"cp cid123:/app/release/. {tmp_path / 'out'}",
        f"cp cid123:/app/es {tmp_path / 'out' / 'es'}", f"cp cid123:/app/config {tmp_path / 'out' / 'config'}",
        "rm --force cid123",
    ]  # fmt: skip


def test_system_host_runs_compose_on_the_release_with_its_env_files_and_names_a_failure(
    fake_docker: tuple[SystemHost, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, log = fake_docker
    release = tmp_path / "rel"
    host_env = tmp_path / "host.env"
    host_env.write_text("ES_ACME_DIR=x\n")
    monkeypatch.setattr(deploy_module, "HOST_ENV", host_env)
    assert host.healthz(release) == {"http": 200, "body": {"status": "ok", "release": APP}}
    (line,) = [entry for entry in log.read_text().splitlines() if entry.startswith("compose")]
    assert line.startswith(f"compose --project-directory {release} --file {release}/compose.prod.yaml "
                           f"--env-file {release}/release.env --env-file {host_env} exec -T api python -c")  # fmt: skip
    with pytest.raises(HostError) as failed:
        host.compose(release, "up", "--detach", "--no-deps", "broken")
    reason = "docker compose up --detach --no-deps broken: exit 17: service broken failed: the reason"
    assert str(failed.value) == reason


def test_system_host_compares_the_installed_host_files_with_the_release(tmp_path: Path) -> None:
    """AC-4's fixture: a scratch root installed from this tree, then one file edited and one link removed."""
    root = tmp_path / "root"
    subprocess.run(["bash", str(REPO_ROOT / "ops/vm/install.sh"), "--root", str(root), "--files-only",
                    str(REPO_ROOT)], check=True, capture_output=True)  # fmt: skip
    host = SystemHost()
    host.root = root
    release = tmp_path / "release"
    (release / "ops").mkdir(parents=True)
    os.symlink(REPO_ROOT / "ops" / "vm", release / "ops" / "vm")
    for tree in ("es", "config"):
        os.symlink(REPO_ROOT / tree, release / tree)
    assert host.host_files(release) == []
    with open(root / "opt/es/host/bin/es-edge", "a") as edited:
        edited.write("# edited on the host\n")
    (root / "etc/tmpfiles.d/es.conf").chmod(0o600)
    (root / "usr/local/sbin/es-probe").unlink()
    assert host.host_files(release) == [
        "/opt/es/host/bin/es-edge", "/usr/local/sbin/es-probe", "/etc/tmpfiles.d/es.conf",
    ]  # fmt: skip
    assert stat.S_IMODE((root / "etc/tmpfiles.d/es.conf").stat().st_mode) == 0o600  # --check changed nothing
