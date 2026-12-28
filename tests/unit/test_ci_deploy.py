"""deploy.yml's four steps and images' push on main (ops/ci/deploy.py, ops/ci/release.py; Part 09 §9.9; REQ-D1-19,
REQ-D1-18's workflow tag clause; ADR-077), on a fake GitHub API and fake ``gcloud``, ``git`` and ``docker``. Tier 1."""

from __future__ import annotations

import contextlib
import io
import json
import re
import shlex
import tempfile
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.support.loader import load_script
from tests.support.oslogin import PRIVATE, USERNAME, OsLogin
from tests.support.pins import REPO_ROOT

deploy = load_script("ops/ci/deploy.py")
release = load_script("ops/ci/release.py")

REPO = "owner/episteme-search"
PROJECT = "es-project-1"
ZONE = "us-central1-a"
REG = f"us-central1-docker.pkg.dev/{PROJECT}/es"
SDK = "Google Cloud SDK 594.0.1"
SHA = "a" * 40
OLD = "b" * 40
APP = "sha256:" + "1" * 64
DB = "sha256:" + "2" * 64
MIGRATIONS = ["0001_init.sql", "0002_roles.sql"]
ADDED = [*MIGRATIONS, "0003_more.sql"]


def _zip(payload: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("release.json", json.dumps(payload))
    return buffer.getvalue()


def _run(n: int, conclusion: str = "success", status: str = "completed", sha: str = SHA) -> dict[str, Any]:
    return {"id": 1000 + n, "run_number": n, "head_sha": sha, "head_branch": "main", "status": status,
            "conclusion": conclusion}  # fmt: skip


@dataclass
class Fake:
    """GitHub's API, and every command the script runs, recorded."""

    runs: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {"ci.yml": [_run(7)], "images.yml": [_run(9)]}
    )
    release: dict[str, Any] = field(
        default_factory=lambda: {"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": ADDED}
    )
    artifacts: list[dict[str, Any]] | None = None
    applied: list[str] | None = field(default_factory=lambda: [OLD])  # applied.json's commits, newest first
    applied_text: str | None = None  # step 2's read, verbatim, when a test needs one that is not JSON
    trees: dict[str, list[str]] = field(default_factory=lambda: {SHA: ADDED, OLD: MIGRATIONS})
    tags: dict[str, list[str]] = field(default_factory=dict)  # repository -> its applied-* tags
    snapshots: set[str] = field(default_factory=set)
    events: list[str] = field(default_factory=list)  # es-deploy's stdout
    es_deploy_exit: int = 0
    fail: str = ""  # an argv prefix, word by word (`ssh` is not `ssh-keygen`), that exits 1
    calls: list[list[str]] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    oslogin: OsLogin = field(default_factory=lambda: OsLogin(PROJECT, ZONE, deploy.CommandFailed))
    directories: list[Path] = field(default_factory=list)  # every run directory the script asked for

    def get_json(self, url: str) -> Any:
        self.urls.append(url)
        assert url.startswith(deploy.API + f"/repos/{REPO}/actions/")
        if "/workflows/" in url:
            workflow = url.split("/workflows/")[1].split("/", maxsplit=1)[0]
            assert "branch=main" in url and "event=push" in url and f"head_sha={SHA}" in url
            return {"workflow_runs": self.runs[workflow]}
        if url.endswith("/artifacts"):
            default = [{"name": "release", "expired": False, "archive_download_url": f"{deploy.API}/zip/1"}]
            return {"artifacts": default if self.artifacts is None else self.artifacts}
        raise AssertionError(url)

    def get_bytes(self, url: str) -> bytes:
        self.urls.append(url)
        return _zip(self.release)

    def remote(self, command: str) -> str:
        """``es-vm``'s side of a login: the ``applied.json`` read (no ``sudo``) or ``sudo es-deploy``."""
        if "applied.json" in command and "sudo" not in command:
            if self.applied_text is not None:
                return self.applied_text
            if self.applied is None:
                return "{}\n"
            return json.dumps({"releases": [{"git_sha": s} for s in self.applied]})
        assert command.startswith("sudo /opt/es/host/bin/es-deploy ")
        out = "\n".join(self.events) + "\n"
        if self.es_deploy_exit:
            raise deploy.CommandFailed("ssh -n -F none: exit 1: ", out)
        return out

    def run(self, argv: list[str]) -> str:  # noqa: PLR0911, PLR0912 - one fake for every command the script runs
        self.calls.append(argv)
        line = " ".join(argv)
        if self.fail and argv[: len(self.fail.split())] == self.fail.split():
            raise deploy.CommandFailed(f"{self.fail}: exit 1: denied")
        if argv == ["gcloud", "version"]:
            return f"{SDK}\nbq 2.1.25\ncore 2026.11.21\n"
        if self.oslogin.handles(argv):  # the run key, its profile and the logins; `gcloud compute ssh` is refused
            return self.oslogin.run(argv, self.remote)
        if argv[:2] == ["git", "ls-tree"]:
            sha = argv[3].split(":")[0]
            if sha not in self.trees:
                raise deploy.CommandFailed("git ls-tree: exit 128: not a tree object")
            return "\n".join(self.trees[sha]) + "\n"
        if argv[:4] == ["gcloud", "artifacts", "docker", "images"]:
            reference = argv[5]
            repository, tag = reference.rsplit(":", 1)
            if tag not in self.tags.get(repository, []):
                raise deploy.CommandFailed("gcloud artifacts docker images describe: exit 1: NOT_FOUND")
            return (APP if repository.endswith("/app") else DB) + "\n"
        if argv[:4] == ["gcloud", "compute", "snapshots", "describe"]:
            if argv[4] not in self.snapshots:
                raise deploy.CommandFailed("gcloud compute snapshots describe: exit 1: not found")
            return argv[4] + "\n"
        if argv[:4] == ["gcloud", "compute", "disks", "snapshot"]:
            self.snapshots.add(argv[argv.index("--snapshot-names") + 1])
            return ""
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "add"]:
            repository, tag = argv[6].rsplit(":", 1)
            self.tags.setdefault(repository, [])
            if tag not in self.tags[repository]:
                self.tags[repository].append(tag)
            return ""
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "list"]:
            path = f"projects/{PROJECT}/locations/us-central1/repositories/es/packages/{argv[5].rsplit('/', 1)[1]}"
            return json.dumps([{"tag": f"{path}/tags/{t}"} for t in self.tags.get(argv[5], [])])
        if argv[:5] == ["gcloud", "artifacts", "docker", "tags", "delete"]:
            repository, tag = argv[5].rsplit(":", 1)
            self.tags[repository].remove(tag)
            return ""
        raise AssertionError(line)

    @contextlib.contextmanager
    def directory(self) -> Iterator[str]:
        with tempfile.TemporaryDirectory(prefix="es-deploy-test-") as path:
            self.directories.append(Path(path))
            yield path

    def deployer(self, **kwargs: Any) -> Any:
        kwargs.setdefault("log", lambda _: None)
        return deploy.Deployer(REPO, PROJECT, ZONE, self.get_json, self.get_bytes, self.run,
                               run_directory=self.directory, **kwargs)  # fmt: skip

    def commands(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls if c[: len(prefix)] == list(prefix)]


def _applied(*releases: str) -> str:
    return json.dumps({"event": "deploy.applied", "git_sha": releases[0], "releases": list(releases)})


def _main(fake: Fake, action: str = "deploy", sha: str = SHA) -> int:
    return int(deploy.main(["--action", action, "--git-sha", sha, "--repo", REPO], deployer=fake.deployer()))


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ES_GCP_PROJECT", PROJECT)
    monkeypatch.setenv("ES_GCP_ZONE", ZONE)


# ---- step 1 ------------------------------------------------------------------------------------------------------


def test_a_deploy_reads_release_json_of_the_successful_images_run_and_runs_es_deploy_with_it() -> None:
    fake = Fake(events=['{"event": "deploy.progress"}', _applied(SHA, OLD)])
    assert _main(fake) == 0
    (ssh,) = [c for c in fake.commands("ssh") if "sudo" in c[-1]]
    assert ssh[-1] == f"sudo /opt/es/host/bin/es-deploy {APP} {DB} {SHA}"  # the login's one sudo rule, three words
    assert any(u.endswith("/actions/runs/1009/artifacts") for u in fake.urls)  # images' run, not ci's


@pytest.mark.parametrize(
    ("runs", "why"),
    [
        ({"ci.yml": [_run(7, "failure")], "images.yml": [_run(9)]}, "ci.yml on main did not succeed"),
        ({"ci.yml": [_run(7)], "images.yml": [_run(9, "failure")]}, "images.yml on main did not succeed"),
        ({"ci.yml": [_run(7)], "images.yml": []}, "images.yml on main did not succeed"),
        ({"ci.yml": [], "images.yml": [_run(9)]}, "ci.yml on main did not succeed"),
        ({"ci.yml": [_run(7)], "images.yml": [_run(9, None, "in_progress")]}, "in_progress"),  # type: ignore[arg-type]
        ({"ci.yml": [_run(7), _run(8, "failure")], "images.yml": [_run(9)]}, "ci.yml"),  # the newest run counts
        ({"ci.yml": [_run(7)], "images.yml": [{**_run(9), "head_branch": "feature"}]}, "images.yml"),
        ({"ci.yml": [_run(7)], "images.yml": [_run(9, sha=OLD)]}, "images.yml"),
    ],
)
def test_a_deploy_refuses_a_commit_whose_test_or_images_run_on_main_did_not_succeed(
    runs: dict[str, list[dict[str, Any]]], why: str, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(runs=runs)
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 1" in err and why in err
    assert fake.calls == [["gcloud", "version"]]  # no key, no snapshot, no SSH, no tag


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"artifacts": []}, "kept no release artifact"),
        ({"artifacts": [{"name": "release", "expired": True, "archive_download_url": "x"}]}, "kept no release"),
        ({"release": {"app_digest": APP, "db_digest": DB, "git_sha": OLD, "migrations": []}}, "does not name"),
        ({"release": {"app_digest": "main", "db_digest": DB, "git_sha": SHA, "migrations": []}}, "does not name"),
        ({"release": {"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": ["x; rm"]}}, "migrations"),
    ],
)
def test_a_deploy_refuses_a_missing_or_mismatched_release_json(
    change: dict[str, Any], why: str, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(**change)
    assert _main(fake) == 1
    assert why in capsys.readouterr().err and fake.calls == [["gcloud", "version"]]


def test_a_rollback_reads_only_the_applied_tags_of_the_last_five_releases() -> None:
    fake = Fake(tags={f"{REG}/app": [f"applied-{SHA}"], f"{REG}/db": [f"applied-{SHA}"]},
                trees={SHA: MIGRATIONS, OLD: ADDED}, events=[_applied(SHA, OLD)])  # fmt: skip
    assert _main(fake, "rollback") == 0
    described = [c[5] for c in fake.commands("gcloud", "artifacts", "docker", "images", "describe")]
    assert described == [f"{REG}/app:applied-{SHA}", f"{REG}/db:applied-{SHA}"]
    assert not any("/workflows/" in u for u in fake.urls)  # no run lookup, no release.json
    assert fake.commands("gcloud", "compute", "disks", "snapshot") == []  # going back adds no migration


def test_a_rollback_to_a_release_without_an_applied_tag_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake(tags={f"{REG}/app": [f"applied-{OLD}"], f"{REG}/db": [f"applied-{OLD}"]})
    assert _main(fake, "rollback") == 1
    assert "not one of the last five applied releases" in capsys.readouterr().err
    described = ["gcloud", "artifacts", "docker", "images", "describe"]
    assert [c[:5] for c in fake.calls] == [["gcloud", "version"], described]


@pytest.mark.parametrize(
    "argv",
    [
        ["--action", "destroy", "--git-sha", SHA],
        ["--action", "deploy", "--git-sha", "main"],
        ["--action", "deploy", "--git-sha", SHA[:39]],
        ["--action", "deploy", "--git-sha", SHA.upper()],
        ["--action", "deploy", "--git-sha", f"{SHA}; reboot"],
        ["--action", "deploy", "--git-sha", f"{SHA}\n"],
    ],
)
def test_an_input_outside_the_pattern_is_refused_before_any_call(argv: list[str]) -> None:
    fake = Fake()
    assert deploy.main([*argv, "--repo", REPO], deployer=fake.deployer()) == 2
    assert fake.calls == [] and fake.urls == []


@pytest.mark.parametrize(("variable", "value"), [("ES_GCP_PROJECT", ""), ("ES_GCP_ZONE", "europe-west1-b")])
def test_the_repository_variables_are_matched_too(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    monkeypatch.setenv(variable, value)
    fake = Fake()
    assert _main(fake) == 2 and fake.calls == []


# ---- step 2 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fake", "snapshot"),
    [
        pytest.param(Fake(), True, id="the release adds 0003"),
        pytest.param(Fake(release={"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": MIGRATIONS}),
                     False, id="the same migrations"),
        pytest.param(Fake(applied=None), True, id="no applied release"),
        pytest.param(Fake(trees={SHA: ADDED}), True, id="git cannot read the running commit"),
        pytest.param(Fake(applied=[SHA], trees={SHA: ADDED}), False, id="a re-run of the applied release"),
    ],
)  # fmt: skip
def test_the_predeploy_snapshot_is_requested_only_when_the_release_adds_migrations(fake: Fake, snapshot: bool) -> None:
    fake.events = [_applied(SHA, OLD)]
    assert _main(fake) == 0
    made = fake.commands("gcloud", "compute", "disks", "snapshot")
    # The whole argv; regional (REQ-D1-21; D-M4c.10-9).
    assert made == ([["gcloud", "compute", "disks", "snapshot", "es-data", "--zone", ZONE, "--project", PROJECT,
                      "--snapshot-names", f"predeploy-{SHA}", "--storage-location", "us-central1"]]
                    if snapshot else [])  # fmt: skip
    order = [" ".join(c[:4]) for c in fake.calls]
    if snapshot:  # before es-deploy runs
        assert order.index("gcloud compute disks snapshot") < max(
            i for i, c in enumerate(fake.calls) if c[0] == "ssh" and "sudo" in c[-1]
        )


def test_an_existing_predeploy_snapshot_is_not_made_twice() -> None:
    fake = Fake(snapshots={f"predeploy-{SHA}"}, events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    assert fake.commands("gcloud", "compute", "disks", "snapshot") == []


def test_a_failed_snapshot_stops_the_run_at_step_2(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake(fail="gcloud compute disks snapshot", events=[_applied(SHA, OLD)])
    assert _main(fake) == 1
    assert "failed at step 2" in capsys.readouterr().err
    assert not [c for c in fake.commands("ssh") if "sudo" in c[-1]]


# ---- steps 3 and 4 -----------------------------------------------------------------------------------------------


def test_a_failed_es_deploy_fails_the_job_at_step_3_and_tags_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    lines: list[str] = []
    fake = Fake(events=['{"event": "deploy.failed", "step": 4, "reason": "gate"}'], es_deploy_exit=1)
    deployer = fake.deployer(log=lines.append)
    assert deploy.main(["--action", "deploy", "--git-sha", SHA, "--repo", REPO], deployer=deployer) == 1
    assert "failed at step 3" in capsys.readouterr().err
    assert '{"event": "deploy.failed", "step": 4, "reason": "gate"}' in lines  # es-deploy's own line, in the log
    assert fake.commands("gcloud", "artifacts", "docker", "tags") == []


def test_es_deploy_without_deploy_applied_for_this_release_fails_at_step_3() -> None:
    fake = Fake(events=[_applied(OLD)])
    assert _main(fake) == 1
    assert fake.commands("gcloud", "artifacts", "docker", "tags") == []


def test_a_success_tags_both_images_applied_by_digest() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    added = [c[5:7] for c in fake.commands("gcloud", "artifacts", "docker", "tags", "add")]
    assert added == [[f"{REG}/app@{APP}", f"{REG}/app:applied-{SHA}"], [f"{REG}/db@{DB}", f"{REG}/db:applied-{SHA}"]]
    assert fake.commands("gcloud", "artifacts", "docker", "tags", "delete") == []  # two applied: nothing dropped


def test_the_applied_tags_keep_the_five_newest_releases() -> None:
    """REQ-D1-18's workflow tag clause: after the sixth release only es-deploy's last five keep `applied-*`."""
    shas = [c * 40 for c in "abcdef"]  # newest first; SHA is "a" * 40
    old = {f"{REG}/{n}": [f"applied-{s}" for s in reversed(shas[1:])] + ["main"] for n in ("app", "db")}
    fake = Fake(tags=old, events=[_applied(*shas[:5])])
    assert _main(fake) == 0
    for name in ("app", "db"):
        assert sorted(fake.tags[f"{REG}/{name}"]) == sorted([f"applied-{s}" for s in shas[:5]] + ["main"])
    dropped = [c[5] for c in fake.commands("gcloud", "artifacts", "docker", "tags", "delete")]
    assert dropped == [f"{REG}/app:applied-{'f' * 40}", f"{REG}/db:applied-{'f' * 40}"]


def test_a_short_applied_list_drops_no_tag() -> None:
    """A rebuilt VM's applied.json starts over: older tags stay pullable until it lists five."""
    old = {f"{REG}/{n}": [f"applied-{c * 40}" for c in "bcdef"] for n in ("app", "db")}
    fake = Fake(tags=old, events=[_applied(SHA)])
    assert _main(fake) == 0
    assert fake.commands("gcloud", "artifacts", "docker", "tags", "delete") == []
    assert len(fake.tags[f"{REG}/app"]) == 6


def test_a_failed_tag_fails_at_step_4(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake(fail="gcloud artifacts docker tags add", events=[_applied(SHA, OLD)])
    assert _main(fake) == 1
    assert "failed at step 4" in capsys.readouterr().err


def test_the_summary_line_names_the_snapshot(capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(Fake(events=[_applied(SHA, OLD)])) == 0
    summary = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert summary == {"event": "deploy.done", "action": "deploy", "git_sha": SHA,
                       "snapshot": [f"predeploy-{SHA}"], "dropped": []}  # fmt: skip


# ---- the login to es-vm: the run key, IAP and plain ssh (M4c.9c; ADR-084) -------------------------------------------

ACCOUNT = "es-deployer" + "@" + f"{PROJECT}.iam.gserviceaccount.com"  # built, never a literal address (public lint)
OS_LOGIN_KEYS = ["gcloud", "compute", "os-login", "ssh-keys"]
TUNNEL = (f"gcloud compute start-iap-tunnel es-vm 22 --listen-on-stdin --zone={ZONE} --project={PROJECT} "
          "--verbosity=warning")  # fmt: skip
SIX = [c * 40 for c in "abcdef"]  # newest first; SHA is "a" * 40


def path_fake(path: str) -> tuple[Fake, str]:
    """The deploy and rollback paths the permission model reads (tests/unit/test_infra_deployer_access.py)."""
    if path == "first deploy":  # no applied.json yet: the snapshot is made
        return Fake(applied=None, events=[_applied(SHA)]), "deploy"
    if path == "no migration":
        release = {"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": MIGRATIONS}
        return Fake(release=release, events=[_applied(SHA, OLD)]), "deploy"
    if path == "prune at five":
        old = {f"{REG}/{n}": [f"applied-{s}" for s in reversed(SIX[1:])] for n in ("app", "db")}
        return Fake(tags=old, events=[_applied(*SIX[:5])]), "deploy"
    assert path == "rollback"
    tags = {f"{REG}/app": [f"applied-{SHA}"], f"{REG}/db": [f"applied-{SHA}"]}
    return Fake(tags=tags, trees={SHA: MIGRATIONS, OLD: ADDED}, events=[_applied(SHA, OLD)]), "rollback"


PATHS = ("first deploy", "no migration", "prune at five", "rollback")


def _logins(fake: Fake) -> list[list[str]]:
    return fake.commands("ssh")


def _expected_ssh(directory: Path, command: str) -> list[str]:
    return [
        "ssh", "-n", "-F", "none", "-i", str(directory / "key"),
        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "CheckHostIP=no", "-o", "ConnectTimeout=60",
        "-o", "LogLevel=ERROR",
        "-o", f"UserKnownHostsFile={directory / 'known_hosts'}", "-o", "StrictHostKeyChecking=accept-new",
        "-o", "HostKeyAlias=es-vm", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
        "-o", f"ProxyCommand={TUNNEL}", f"{USERNAME}@es-vm", "--", command,
    ]  # fmt: skip


@pytest.mark.parametrize("path", PATHS)
def test_no_argv_the_script_runs_starts_with_gcloud_compute_ssh(path: str) -> None:
    """AC-1: es-vm is reached only by the import, ssh and its ProxyCommand; the old call is the live refusal."""
    fake, action = path_fake(path)
    assert _main(fake, action) == 0
    assert fake.commands("gcloud", "compute", "ssh") == []
    assert len(_logins(fake)) == 2 and fake.oslogin.refused == []  # step 2's read and step 3's es-deploy


def test_the_fakes_answer_the_old_login_as_run_51837972478_was_answered() -> None:
    """tests/support/oslogin.py, shared by this file and the Compose test: a revert to the old call fails end to end."""
    with pytest.raises(deploy.CommandFailed, match=r"Required 'compute\.projects\.get' permission for 'projects/…'"):
        Fake().run(["gcloud", "compute", "ssh", "es-vm", "--zone", ZONE, "--project", PROJECT, "--tunnel-through-iap"])


def test_the_login_name_is_the_one_the_import_answered() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    fake.oslogin.username = "sa_7"
    assert _main(fake) == 0
    assert {c[c.index("--") - 1] for c in _logins(fake)} == {"sa_7@es-vm"}


def test_a_login_the_guest_refuses_fails_step_2_without_naming_the_login(capsys: pytest.CaptureFixture[str]) -> None:
    """OpenSSH names the user in its refusal; the script's message names `<login>` instead (AC-8's third triage)."""
    fake = Fake(events=[_applied(SHA, OLD)])
    fake.oslogin.guest_refuses = True
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 2: ssh -n -F none: exit 255: <login>@es-vm: Permission denied (publickey)." in err
    assert USERNAME not in err and fake.oslogin.profile == {}


def test_the_runner_elides_the_login_from_what_it_echoes_and_raises(capsys: pytest.CaptureFixture[str]) -> None:
    """main's SystemRun: OpenSSH's own stderr reaches the job log with the POSIX name elided (a local `sh`, no ssh)."""
    runner = deploy.SystemRun()
    runner.hide(USERNAME)
    script = f"echo '{USERNAME}@es-vm: Permission denied (publickey).' >&2; echo out-{USERNAME}; exit 255"
    with pytest.raises(deploy.CommandFailed) as raised:
        runner(["sh", "-c", script])
    err = capsys.readouterr().err
    assert err == "<login>@es-vm: Permission denied (publickey).\n"
    assert USERNAME not in str(raised.value) and "<login>@es-vm" in str(raised.value)
    assert raised.value.stdout == "out-<login>\n"
    assert runner(["sh", "-c", "echo ok"]) == "ok\n"


@pytest.mark.parametrize(("project", "zone"), [("es-project-1;id", ZONE), ("$(id)-project", ZONE), (PROJECT, "a b")])
def test_a_deployer_refuses_a_project_or_zone_that_could_reach_the_proxy_command_s_shell(
    project: str, zone: str
) -> None:
    fake = Fake()
    with pytest.raises(ValueError, match="outside the pattern"):
        deploy.Deployer(REPO, project, zone, fake.get_json, fake.get_bytes, fake.run)


def test_the_run_key_is_made_imported_with_the_job_s_ttl_and_removed_in_that_order() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    (directory,) = fake.directories
    key = directory / "key"
    assert fake.commands("ssh-keygen") == [["ssh-keygen", "-t", "ed25519", "-N", "", "-q", "-C", "es-deploy", "-f",
                                            str(key)]]  # fmt: skip
    assert fake.commands(*OS_LOGIN_KEYS, "add") == [[*OS_LOGIN_KEYS, "add", "--key-file", f"{key}.pub", "--ttl",
                                                     "150m", "--account", ACCOUNT, "--project", PROJECT, "--format",
                                                     "json"]]  # fmt: skip
    assert fake.commands(*OS_LOGIN_KEYS, "remove") == [[*OS_LOGIN_KEYS, "remove", "--key-file", f"{key}.pub",
                                                        "--account", ACCOUNT, "--project", PROJECT]]  # fmt: skip
    order = [c[0] if c[0] != "gcloud" else " ".join(c[:5]) for c in fake.calls]
    first_ssh, last_ssh = order.index("ssh"), len(order) - 1 - order[::-1].index("ssh")
    assert order.index("ssh-keygen") < order.index(" ".join([*OS_LOGIN_KEYS, "add"])) < first_ssh
    assert last_ssh < order.index(" ".join([*OS_LOGIN_KEYS, "remove"])) == len(order) - 1  # after step 4's tags
    private = [(c[0], c[k - 1]) for c in fake.calls for k, a in enumerate(c) if a == str(key)]
    assert sorted(set(private)) == [("ssh", "-i"), ("ssh-keygen", "-f")]  # the private key's path, nowhere else
    assert not any(PRIVATE in a for c in fake.calls for a in c)  # the key's content is never an argument


def test_every_login_is_plain_ssh_through_iap_with_the_run_key_and_the_imported_name() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    (directory,) = fake.directories
    read, es_deploy = _logins(fake)
    assert read == _expected_ssh(directory, f"if test -e {deploy.APPLIED_JSON}; then cat {deploy.APPLIED_JSON}; "
                                            "else echo '{}'; fi")  # fmt: skip
    assert es_deploy == _expected_ssh(directory, f"sudo /opt/es/host/bin/es-deploy {APP} {DB} {SHA}")
    known = {a for c in (read, es_deploy) for a in c if a.startswith("UserKnownHostsFile=")}
    assert known == {f"UserKnownHostsFile={directory / 'known_hosts'}"}  # one per run, in the run directory
    assert "-t" not in read and "-tt" not in es_deploy  # no terminal, as `gcloud compute ssh --command` had none


def test_the_proxy_command_holds_no_shell_metacharacter() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    proxies = {a.removeprefix("ProxyCommand=") for c in _logins(fake) for a in c if a.startswith("ProxyCommand=")}
    assert proxies == {TUNNEL}
    assert re.fullmatch(r"[A-Za-z0-9 =._-]+", TUNNEL) and shlex.split(TUNNEL) == TUNNEL.split(" ")
    # main matches both values first; a project or zone that would add a metacharacter never reaches the tunnel
    for bad in ("es-project-1;id", "es-project-1 x", "$(id)-project"):
        assert not deploy.PROJECT.fullmatch(bad)
    assert not deploy.ZONE.fullmatch("us-central1-a;id")


def test_the_key_ttl_is_the_job_s_timeout() -> None:
    job = yaml.safe_load((REPO_ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8"))["jobs"]["deploy"]
    assert deploy.KEY_TTL_MINUTES == job["timeout-minutes"] == 150


def test_a_key_the_run_could_not_remove_still_expires_with_the_job(capsys: pytest.CaptureFixture[str]) -> None:
    """A failed removal warns once and keeps the exit code; the key left behind carries the job's timeout."""
    fake = Fake(fail=" ".join([*OS_LOGIN_KEYS, "remove"]), events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    warnings = [line for line in capsys.readouterr().err.splitlines() if "warning" in line]
    assert len(warnings) == 1 and "the run key could not be removed" in warnings[0]
    timeout = yaml.safe_load((REPO_ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8"))
    assert list(fake.oslogin.profile.values()) == [timeout["jobs"]["deploy"]["timeout-minutes"]]
    assert not fake.directories[0].exists()


def test_a_failed_removal_keeps_a_failed_run_s_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake(fail=" ".join([*OS_LOGIN_KEYS, "remove"]), events=['{"event": "deploy.failed"}'], es_deploy_exit=1)
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 3" in err and err.count("the run key could not be removed") == 1


def test_the_import_and_the_sdk_version_are_logged_without_an_account_project_or_login(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lines: list[str] = []
    fake = Fake(events=[_applied(SHA, OLD)])
    assert (
        deploy.main(["--action", "deploy", "--git-sha", SHA, "--repo", REPO], deployer=fake.deployer(log=lines.append))
        == 0
    )
    assert lines.count("deploy: step 2: imported a run key (expires in 150 min)") == 1
    assert capsys.readouterr().err == f"deploy: {SDK}\n"  # once, before step 1, on standard error
    assert lines[0].startswith("deploy: step 1: ")
    assert not [line for line in lines if any(s in line for s in (USERNAME, PROJECT, "es-deployer", "@"))]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        pytest.param({"fail": "ssh-keygen"}, "making the run key", id="keygen fails"),
        pytest.param({"fail": " ".join([*OS_LOGIN_KEYS, "add"])}, "importing the run key", id="import fails"),
        pytest.param({"answer": "Updated profile."}, "answered no login profile", id="import answer not JSON"),
        pytest.param({"posix_accounts": []}, "0 POSIX accounts, 0 primary", id="no POSIX account (key left out)"),
        pytest.param({"posix_accounts": "sa_1"}, "no list of POSIX accounts", id="not a list"),
        pytest.param({"posix_accounts": [{"username": "sa_1"}, {"username": "sa_2"}]}, "2 POSIX accounts, 0 primary",
                     id="several, none primary"),
        pytest.param({"posix_accounts": [{"primary": True, "username": "sa_1"}, {"primary": True, "username": "sa_2"}]},
                     "2 POSIX accounts, 2 primary", id="two primary"),
        pytest.param({"username": "root"}, "not an OS Login name", id="not sa_"),
        pytest.param({"username": "sa_1 ALL"}, "not an OS Login name", id="sa_ with more"),
        pytest.param({"username": "sa_" + "1" * 31}, "not an OS Login name", id="too long"),
    ],
)  # fmt: skip
def test_a_bad_or_failed_import_fails_step_2_before_any_login_and_leaves_no_key(
    change: dict[str, Any], why: str, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    for name, value in change.items():
        setattr(fake if name == "fail" else fake.oslogin, name, value)
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 2: " in err and why in err
    assert _logins(fake) == [] and fake.commands("gcloud", "compute", "disks") == []
    assert fake.oslogin.profile == {} and not fake.directories[0].exists()
    removals = fake.commands(*OS_LOGIN_KEYS, "remove")
    if why == "making the run key":  # no key, so nothing to import or remove
        assert fake.commands(*OS_LOGIN_KEYS) == []
    else:  # the removal is asked whatever the import did; after an import that answered badly it removes the key
        assert len(removals) == 1
        assert len(fake.oslogin.removed) == (0 if why == "importing the run key" else 1)
    assert USERNAME not in err and "sa_2" not in err and "root" not in err  # the login name is never logged


@pytest.mark.parametrize("text", ["Creating directory '/home/x'.\n{}", "<html>", "[1, 2]", '{"releases": [7]}'])
def test_a_step_2_read_that_is_not_applied_json_fails_step_2_and_removes_the_key(
    text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(applied_text=text, events=[_applied(SHA, OLD)])
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 2: applied.json did not read as JSON" in err and "Traceback" not in err
    assert "/home/x" not in err  # the read's text is not logged
    assert [c[-1] for c in _logins(fake) if "sudo" in c[-1]] == []
    assert fake.oslogin.profile == {} and len(fake.oslogin.removed) == 1


@pytest.mark.parametrize(
    ("change", "step"),
    [
        pytest.param({}, 0, id="success"),
        pytest.param({"fail": "gcloud compute disks snapshot"}, 2, id="step 2"),
        pytest.param({"es_deploy_exit": 1}, 3, id="step 3"),
        pytest.param({"fail": "gcloud artifacts docker tags add"}, 4, id="step 4"),
    ],
)
def test_the_run_key_is_removed_after_success_and_after_a_failure_at_step_2_3_or_4(
    change: dict[str, Any], step: int, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(events=[_applied(SHA, OLD)], **change)
    assert _main(fake) == (1 if step else 0)
    assert (f"failed at step {step}" in capsys.readouterr().err) is bool(step)
    assert fake.calls[-1][:5] == [*OS_LOGIN_KEYS, "remove"]  # the last thing the run does
    assert fake.oslogin.profile == {} and len(fake.oslogin.removed) == 1
    (directory,) = fake.directories
    assert not directory.exists()  # the key pair and known_hosts went with it


def test_a_step_1_failure_makes_no_key_no_import_and_no_removal() -> None:
    fake = Fake(runs={"ci.yml": [_run(7, "failure")], "images.yml": [_run(9)]})
    assert _main(fake) == 1
    assert fake.directories == [] and fake.oslogin.generated == [] and fake.oslogin.profile == {}
    assert fake.commands(*OS_LOGIN_KEYS) == [] and fake.commands("ssh-keygen") == []


def test_the_run_directory_is_private_by_default() -> None:
    """The real factory: a fresh directory, mode 0700, gone afterwards."""
    with deploy._run_directory() as path:
        assert (Path(path).stat().st_mode & 0o777) == 0o700
    assert not Path(path).exists()


def test_the_existing_positional_construction_still_works() -> None:
    fake = Fake(events=[_applied(SHA, OLD)])
    deployer = deploy.Deployer(REPO, PROJECT, ZONE, fake.get_json, fake.get_bytes, fake.run, lambda _: None)
    assert deployer.deploy("deploy", SHA)["git_sha"] == SHA
    assert fake.oslogin.profile == {} and len(_logins(fake)) == 2


# ---- images on main: ops/ci/release.py ---------------------------------------------------------------------------

TOKEN = "ya29.short-lived"  # noqa: S105 - a fake


def _resolved(reference: str) -> str:
    """Docker's reading of an image reference: a name with no tag and no digest means ``:latest``."""
    last = reference.rsplit("/", 1)[-1]
    return reference if "@" in last or ":" in last else f"{reference}:latest"


def _repository(reference: str) -> str:
    """The reference with its tag stripped (``RepoDigests`` is keyed on the repository, never on a tag)."""
    head, slash, last = reference.rpartition("/")
    return head + slash + last.split("@", 1)[0].split(":", 1)[0]


@dataclass
class Docker:
    """``docker`` as ``release.py`` meets it: ``tag`` creates a reference, and ``image inspect`` and ``push`` resolve
    one the way Docker does, so an untagged name reads ``:latest``, which no ``tag`` call created, and fails."""

    fail: str = ""
    repo_digests: dict[str, list[str]] | None = None  # repository -> RepoDigests; None: its own digest + a foreign one
    push_lines: dict[str, list[str]] | None = None  # repository -> the digest lines its push prints
    calls: list[tuple[list[str], str | None]] = field(default_factory=list)
    tags: set[str] = field(default_factory=set)

    @staticmethod
    def digest(repository: str) -> str:
        return APP if repository.endswith("/app") else DB

    def _known(self, argv: list[str]) -> str:
        resolved = _resolved(argv[-1])
        if resolved not in self.tags:  # system_run's RuntimeError on Docker's exit 1
            if argv[1] == "push":
                raise RuntimeError(f"docker push {argv[-1]}: exit 1: An image does not exist locally with the tag")
            raise RuntimeError(f"docker image inspect: exit 1: Error response from daemon: No such image: {resolved}")
        return resolved

    def run(self, argv: list[str], stdin: str | None) -> str:
        self.calls.append((argv, stdin))
        if self.fail and " ".join(argv).startswith(self.fail):
            raise RuntimeError(f"{self.fail}: exit 1")
        if argv[:2] == ["docker", "info"]:
            return "29.1.3 overlay2\n"
        if argv[:2] == ["docker", "tag"]:
            self.tags.add(_resolved(argv[3]))
        if argv[:3] == ["docker", "image", "inspect"]:
            repository = _repository(self._known(argv))
            if self.repo_digests is not None:
                return json.dumps(self.repo_digests.get(repository, []))
            return json.dumps([f"{repository}@{self.digest(repository)}", f"other.example/x@{DB}"])
        if argv[:2] == ["docker", "push"]:
            resolved = self._known(argv)
            repository, tag = _repository(resolved), resolved.rsplit(":", 1)[1]
            lines = [f"{tag}: digest: {self.digest(repository)} size: 2207"]
            if self.push_lines is not None:
                lines = self.push_lines.get(repository, [])
            return f"The push refers to repository [{repository}]\n5f70bf18a086: Pushed\n" + "\n".join(lines) + "\n"
        return ""


def test_images_pushes_both_by_digest_with_the_token_on_stdin_and_logs_out() -> None:
    docker = Docker()
    out = release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    assert out == {"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": MIGRATIONS}
    argvs = [" ".join(argv) for argv, _ in docker.calls]
    assert argvs == [
        "docker info --format {{.ServerVersion}} {{.Driver}}",
        "docker login --username oauth2accesstoken --password-stdin https://us-central1-docker.pkg.dev",
        f"docker tag es-app:ci {REG}/app:main", f"docker push {REG}/app:main",
        f"docker image inspect --format {{{{json .RepoDigests}}}} {REG}/app:main",
        f"docker tag es-db:ci {REG}/db:main", f"docker push {REG}/db:main",
        f"docker image inspect --format {{{{json .RepoDigests}}}} {REG}/db:main",
        "docker logout https://us-central1-docker.pkg.dev",
    ]  # fmt: skip
    assert [stdin for _, stdin in docker.calls] == [None, TOKEN] + [None] * 7  # never in an argument
    assert all(TOKEN not in a for a in argvs)


def test_a_failed_push_still_logs_out_and_writes_no_release() -> None:
    docker = Docker(fail=f"docker push {REG}/db")
    with pytest.raises(RuntimeError):
        release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    assert docker.calls[-1][0][:2] == ["docker", "logout"]


def _no_release(docker: Docker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, match: str) -> None:
    """The step fails naming ``match``, writes no ``release.json`` and logs out, with the token never in an argv."""
    monkeypatch.setenv("ES_ACCESS_TOKEN", TOKEN)
    out = tmp_path / "release.json"
    with pytest.raises(RuntimeError, match=match):
        release.main(["--registry", REG, "--git-sha", SHA, "--out", str(out)], run=docker.run)
    assert not out.exists()
    assert docker.calls[-1][0] == ["docker", "logout", "https://us-central1-docker.pkg.dev"]
    assert all(TOKEN not in " ".join(argv) for argv, _ in docker.calls)


def test_an_untagged_inspect_reads_latest_which_the_script_never_tags() -> None:
    """Run 51530027098's failure, on the fake: Docker resolves ``…/app`` to ``…/app:latest``, which does not exist."""
    docker = Docker()
    docker.run(["docker", "tag", "es-app:ci", f"{REG}/app:main"], None)
    with pytest.raises(RuntimeError, match=r"No such image: .*/es/app:latest$"):
        docker.run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", f"{REG}/app"], None)
    assert release.digest_of(docker.run, f"{REG}/app", "main") == APP
    inspected = [argv[-1] for argv, _ in docker.calls if argv[:3] == ["docker", "image", "inspect"]]
    assert inspected[-1] == f"{REG}/app:main"


def test_every_image_the_script_names_carries_a_tag_or_a_digest() -> None:
    docker = Docker()
    release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    named = [argv[-1] for argv, _ in docker.calls if argv[1] in ("push", "image")]
    named += [ref for argv, _ in docker.calls if argv[1] == "tag" for ref in argv[2:4]]
    assert len(named) == 8 and all(_resolved(ref) == ref for ref in named)  # nothing Docker would read as :latest


@pytest.mark.parametrize(
    ("entries", "reason"),
    [([], "no entry"), ([f"{REG}/app@{APP}", f"{REG}/app@{DB}"], "two entries for the repository"),
     ([f"{REG}/other@{APP}", f"other.example/es/app@{APP}"], "a foreign repository's entry only")],
)  # fmt: skip
def test_digest_of_refuses_anything_but_one_entry_for_the_repository(entries: list[str], reason: str) -> None:
    docker = Docker(repo_digests={f"{REG}/app": entries})
    docker.run(["docker", "tag", "es-app:ci", f"{REG}/app:main"], None)
    with pytest.raises(RuntimeError, match=f"no single registry digest for {REG}/app:main"):
        release.digest_of(docker.run, f"{REG}/app", "main")


@pytest.mark.parametrize(
    "lines",
    [[], [f"main: digest: {APP} size: 2207", f"main: digest: {APP} size: 2207"], [f"latest: digest: {APP} size: 2207"]],
    ids=["absent", "doubled", "another-tag"],
)
def test_a_push_without_its_one_digest_line_fails_and_logs_out(
    lines: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = Docker(push_lines={f"{REG}/app": lines})
    match = r"^app: docker push printed digest lines for \[.*\], not one for the tag main"
    _no_release(docker, tmp_path, monkeypatch, match)
    assert not any(argv[:3] == ["docker", "image", "inspect"] for argv, _ in docker.calls)


def test_a_push_digest_that_disagrees_with_the_inspect_fails_and_logs_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = Docker(push_lines={f"{REG}/app": [f"main: digest: {DB} size: 2207"]})
    _no_release(docker, tmp_path, monkeypatch, f"the push printed {DB}, RepoDigests names {APP}")


def test_the_engine_is_logged_before_the_login_without_a_host(capsys: pytest.CaptureFixture[str]) -> None:
    docker = Docker()
    release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    assert [argv[1] for argv, _ in docker.calls[:2]] == ["info", "login"]
    err = capsys.readouterr().err
    assert err == "release: docker 29.1.3 overlay2\n" and "pkg.dev" not in err


@pytest.mark.parametrize(
    "registry",
    ["docker.io/library/es", "us-central1-docker.pkg.dev/es-project-1/other",
     "europe-west1-docker.pkg.dev/es-project-1/es", f"{REG}/app"],
)  # fmt: skip
def test_images_refuses_another_registry_or_repository(registry: str) -> None:
    docker = Docker()
    with pytest.raises(ValueError, match="es repository"):
        release.push(docker.run, registry, TOKEN, SHA, MIGRATIONS)
    assert docker.calls == []


def test_release_json_is_written_with_the_tree_s_migrations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ES_ACCESS_TOKEN", TOKEN)
    out = tmp_path / "release.json"
    assert release.main(["--registry", REG, "--git-sha", SHA, "--out", str(out)], run=Docker().run) == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    names = sorted(p.name for p in release.MIGRATIONS.glob("*.sql"))
    assert written["migrations"] == names and "0001_init.sql" in names
    assert TOKEN not in out.read_text(encoding="utf-8") and TOKEN not in capsys.readouterr().out


def test_release_without_the_federation_token_pushes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ES_ACCESS_TOKEN", raising=False)
    docker = Docker()
    assert release.main(["--registry", REG, "--git-sha", SHA, "--out", str(tmp_path / "r.json")], run=docker.run) == 1
    assert docker.calls == []


def test_a_release_artifact_that_does_not_read_fails_step_1(capsys: pytest.CaptureFixture[str]) -> None:
    class Garbled(Fake):
        def get_bytes(self, url: str) -> bytes:
            return b"not a zip"

    fake = Garbled()
    assert _main(fake) == 1
    err = capsys.readouterr().err
    assert "failed at step 1: reading the release: BadZipFile" in err and fake.calls == [["gcloud", "version"]]
