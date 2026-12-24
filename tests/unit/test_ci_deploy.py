"""deploy.yml's four steps and images' push on main (ops/ci/deploy.py, ops/ci/release.py; Part 09 §9.9; REQ-D1-19,
REQ-D1-18's workflow tag clause; ADR-077), on a fake GitHub API and fake ``gcloud``, ``git`` and ``docker``. Tier 1."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.support.loader import load_script

deploy = load_script("ops/ci/deploy.py")
release = load_script("ops/ci/release.py")

REPO = "owner/episteme-search"
PROJECT = "es-project-1"
ZONE = "us-central1-a"
REG = f"us-central1-docker.pkg.dev/{PROJECT}/es"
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
    trees: dict[str, list[str]] = field(default_factory=lambda: {SHA: ADDED, OLD: MIGRATIONS})
    tags: dict[str, list[str]] = field(default_factory=dict)  # repository -> its applied-* tags
    snapshots: set[str] = field(default_factory=set)
    events: list[str] = field(default_factory=list)  # es-deploy's stdout
    es_deploy_exit: int = 0
    fail: str = ""  # a command prefix that exits 1
    calls: list[list[str]] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)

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

    def run(self, argv: list[str]) -> str:  # noqa: PLR0911, PLR0912 - one fake for every command the script runs
        self.calls.append(argv)
        line = " ".join(argv)
        if self.fail and line.startswith(self.fail):
            raise deploy.CommandFailed(f"{self.fail}: exit 1: denied")
        if argv[:3] == ["gcloud", "compute", "ssh"]:
            assert argv[3] == "es-vm" and "--tunnel-through-iap" in argv
            assert argv[argv.index("--zone") + 1] == ZONE and argv[argv.index("--project") + 1] == PROJECT
            command = argv[argv.index("--command") + 1]
            if "applied.json" in command and "sudo" not in command:
                if self.applied is None:
                    return "{}\n"
                return json.dumps({"releases": [{"git_sha": s} for s in self.applied]})
            assert command.startswith("sudo /opt/es/host/bin/es-deploy ")
            out = "\n".join(self.events) + "\n"
            if self.es_deploy_exit:
                raise deploy.CommandFailed("gcloud compute ssh es-vm: exit 1: ", out)
            return out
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

    def deployer(self) -> Any:
        return deploy.Deployer(REPO, PROJECT, ZONE, self.get_json, self.get_bytes, self.run, log=lambda _: None)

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
    (ssh,) = [c for c in fake.commands("gcloud", "compute", "ssh") if "sudo" in c[-1]]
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
    assert fake.calls == []  # no snapshot, no SSH, no tag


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
    assert why in capsys.readouterr().err and fake.calls == []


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
    assert [c[:5] for c in fake.calls] == [["gcloud", "artifacts", "docker", "images", "describe"]]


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
    assert made == ([["gcloud", "compute", "disks", "snapshot", "es-data", "--zone", ZONE, "--project", PROJECT,
                      "--snapshot-names", f"predeploy-{SHA}"]] if snapshot else [])  # fmt: skip
    order = [" ".join(c[:4]) for c in fake.calls]
    if snapshot:  # before es-deploy runs
        assert order.index("gcloud compute disks snapshot") < max(
            i for i, c in enumerate(fake.calls) if "sudo" in c[-1]
        )


def test_an_existing_predeploy_snapshot_is_not_made_twice() -> None:
    fake = Fake(snapshots={f"predeploy-{SHA}"}, events=[_applied(SHA, OLD)])
    assert _main(fake) == 0
    assert fake.commands("gcloud", "compute", "disks", "snapshot") == []


def test_a_failed_snapshot_stops_the_run_at_step_2(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake(fail="gcloud compute disks snapshot", events=[_applied(SHA, OLD)])
    assert _main(fake) == 1
    assert "failed at step 2" in capsys.readouterr().err
    assert not [c for c in fake.calls if "sudo" in c[-1]]


# ---- steps 3 and 4 -----------------------------------------------------------------------------------------------


def test_a_failed_es_deploy_fails_the_job_at_step_3_and_tags_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    lines: list[str] = []
    fake = Fake(events=['{"event": "deploy.failed", "step": 4, "reason": "gate"}'], es_deploy_exit=1)
    deployer = deploy.Deployer(REPO, PROJECT, ZONE, fake.get_json, fake.get_bytes, fake.run, log=lines.append)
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


# ---- images on main: ops/ci/release.py ---------------------------------------------------------------------------

TOKEN = "ya29.short-lived"  # noqa: S105 - a fake


@dataclass
class Docker:
    fail: str = ""
    calls: list[tuple[list[str], str | None]] = field(default_factory=list)

    def run(self, argv: list[str], stdin: str | None) -> str:
        self.calls.append((argv, stdin))
        if self.fail and " ".join(argv).startswith(self.fail):
            raise RuntimeError(f"{self.fail}: exit 1")
        if argv[:3] == ["docker", "image", "inspect"]:
            repository = argv[-1]
            digest = APP if repository.endswith("/app") else DB
            return json.dumps([f"{repository}@{digest}", f"other.example/x@{DB}"])
        return ""


def test_images_pushes_both_by_digest_with_the_token_on_stdin_and_logs_out() -> None:
    docker = Docker()
    out = release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    assert out == {"app_digest": APP, "db_digest": DB, "git_sha": SHA, "migrations": MIGRATIONS}
    argvs = [" ".join(argv) for argv, _ in docker.calls]
    assert argvs == [
        "docker login --username oauth2accesstoken --password-stdin https://us-central1-docker.pkg.dev",
        f"docker tag es-app:ci {REG}/app:main", f"docker push {REG}/app:main",
        f"docker image inspect --format {{{{json .RepoDigests}}}} {REG}/app:main",
        f"docker tag es-db:ci {REG}/db:main", f"docker push {REG}/db:main",
        f"docker image inspect --format {{{{json .RepoDigests}}}} {REG}/db:main",
        "docker logout https://us-central1-docker.pkg.dev",
    ]  # fmt: skip
    assert [stdin for _, stdin in docker.calls] == [TOKEN] + [None] * 7  # never in an argument
    assert all(TOKEN not in a for a in argvs)


def test_a_failed_push_still_logs_out_and_writes_no_release() -> None:
    docker = Docker(fail=f"docker push {REG}/db")
    with pytest.raises(RuntimeError):
        release.push(docker.run, REG, TOKEN, SHA, MIGRATIONS)
    assert docker.calls[-1][0][:2] == ["docker", "logout"]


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
    assert "failed at step 1: reading the release: BadZipFile" in capsys.readouterr().err and fake.calls == []
