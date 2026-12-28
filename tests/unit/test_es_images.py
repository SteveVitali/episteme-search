"""The release's images, present or pulled, as the VM's own account (Part 09 §9.1, §9.9 step 4; REQ-D1-28; M4c.10a,
ADR-087; D-M4c.10-1), and the host entries' library path (REQ-D1-05; D-M4c.10-8).

``es_host.images`` on a recording fake of ``docker`` and of the metadata server (I-5: no network): absent, present and
mixed stores, a foreign registry, a tag, a failed login, the login's directory removed on success and on failure, no
token in any line. ``es-stack`` itself under ``bash`` with fakes for ``docker`` and ``es-images``: the helper runs
before the first ``compose up`` on es-vm and on the drill VM, and its exit status stops ``start``.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from es_host import deploy, images

from tests.support.images import APP, DB, PROJECT, REGISTRY, TOKEN, World, release
from tests.support.pins import REPO_ROOT

BIN = REPO_ROOT / "ops" / "vm" / "bin"


@pytest.fixture
def world(tmp_path: Path) -> World:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    return World(run_dir)


def ensure(world: World, directory: Path) -> str:
    return images.ensure(directory, run=world.run, read=world.read, docker="/usr/bin/docker", run_dir=world.run_dir)


def test_absent_images_are_pulled_by_digest_under_one_login_whose_directory_is_then_gone(
    world: World, tmp_path: Path
) -> None:
    line = ensure(world, release(tmp_path))
    app, db = f"{REGISTRY}/app@{APP}", f"{REGISTRY}/db@{DB}"
    (config,) = world.configs
    assert world.calls == [
        ["/usr/bin/docker", "image", "inspect", "--format", "{{.Id}}", app],
        ["/usr/bin/docker", "image", "inspect", "--format", "{{.Id}}", db],
        ["/usr/bin/docker", "--config", config, "login", "--username", "oauth2accesstoken", "--password-stdin",
         "https://us-central1-docker.pkg.dev"],
        ["/usr/bin/docker", "--config", config, "pull", "--quiet", app],
        ["/usr/bin/docker", "--config", config, "pull", "--quiet", db],
    ]  # fmt: skip
    assert world.stdins[2] == TOKEN.encode() and world.reads == [images.PROJECT, images.TOKEN]
    assert not Path(config).exists() and list(world.run_dir.iterdir()) == []
    assert line == f"es-images: pulled app@{APP[:19]}, db@{DB[:19]}" and TOKEN not in line and PROJECT not in line


def test_present_images_read_no_token_make_no_registry_call_and_change_nothing(world: World, tmp_path: Path) -> None:
    """es-vm's boot (REQ-D1-28): with both in the store, nothing but two local lookups."""
    world.present = {f"{REGISTRY}/app@{APP}", f"{REGISTRY}/db@{DB}"}
    assert ensure(world, release(tmp_path)) == f"es-images: present: app@{APP[:19]}, db@{DB[:19]}"
    assert [c[1:3] for c in world.calls] == [["image", "inspect"]] * 2 and world.reads == []


def test_a_mixed_store_pulls_only_the_missing_image(world: World, tmp_path: Path) -> None:
    world.present = {f"{REGISTRY}/app@{APP}"}
    assert ensure(world, release(tmp_path)) == f"es-images: pulled db@{DB[:19]}"
    assert [c[-1] for c in world.calls if "pull" in c] == [f"{REGISTRY}/db@{DB}"]


@pytest.mark.parametrize(
    ("registry", "app", "match"),
    [
        pytest.param(REGISTRY, "latest", "malformed digest|no digest", id="a tag"),
        pytest.param(REGISTRY, "sha256:" + "A" * 64, "malformed digest", id="an upper-case digest"),
        pytest.param("docker.io/library", APP, "not a project's es repository", id="another registry"),
        pytest.param("us-central1-docker.pkg.dev/es-test-project/other", APP, "not a project's es repository",
                     id="another repository"),
    ],
)  # fmt: skip
def test_a_tag_or_a_reference_outside_an_es_repository_is_refused_before_any_command(
    world: World, tmp_path: Path, registry: str, app: str, match: str
) -> None:
    with pytest.raises(images.ImagesRefused, match=match):
        ensure(world, release(tmp_path, registry, app=app))
    assert world.calls == [] and world.reads == []


def test_another_projects_registry_is_refused_before_a_token_is_read(world: World, tmp_path: Path) -> None:
    with pytest.raises(images.ImagesRefused, match="not this VM's es repository"):
        ensure(world, release(tmp_path, "us-central1-docker.pkg.dev/other-project/es"))
    assert world.reads == [images.PROJECT] and not [c for c in world.calls if "login" in c or "pull" in c]


def test_a_release_env_without_the_three_keys_is_refused(world: World, tmp_path: Path) -> None:
    directory = tmp_path / "release"
    directory.mkdir()
    (directory / "release.env").write_text(f"ES_REGISTRY={REGISTRY}\nES_APP_DIGEST={APP}\n")
    with pytest.raises(images.ImagesRefused, match="ES_DB_DIGEST"):
        ensure(world, directory)
    with pytest.raises(images.ImagesRefused, match="ES_REGISTRY"):
        ensure(world, tmp_path)  # no release.env at all
    assert world.calls == []


@pytest.mark.parametrize(
    ("fail", "match"),
    [
        ("login", "docker login https://us-central1-docker.pkg.dev: exit 1"),
        ("pull --quiet " + REGISTRY + "/db", f"docker pull {REGISTRY}/db@"),
    ],
)
def test_a_failed_login_or_pull_names_its_reference_and_still_removes_the_directory(
    world: World, tmp_path: Path, fail: str, match: str
) -> None:
    world.fail = fail
    with pytest.raises(images.ImagesFailed, match=re.escape(match)) as failed:
        ensure(world, release(tmp_path))
    assert TOKEN not in str(failed.value) and list(world.run_dir.iterdir()) == []


def test_an_unreadable_token_fails_without_a_directory_left(world: World, tmp_path: Path) -> None:
    def read(leaf: str) -> bytes:
        return world.read(leaf) if leaf == images.PROJECT else b"{not json"

    with pytest.raises(images.ImagesFailed, match="token: JSONDecodeError"):
        images.ensure(release(tmp_path), run=world.run, read=read, run_dir=world.run_dir)
    assert list(world.run_dir.iterdir()) == [] and not [c for c in world.calls if "login" in c]


def test_es_images_prints_one_line_and_exits_by_the_outcome(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = {"run": world.run, "read": world.read, "run_dir": world.run_dir}
    assert images.main([str(release(tmp_path))], **options) == 0
    out = capsys.readouterr()
    assert out.out.splitlines() == [f"es-images: pulled app@{APP[:19]}, db@{DB[:19]}"]
    assert TOKEN not in out.out + out.err
    world.present.clear()
    world.fail = "pull"
    assert images.main([str(release(tmp_path))], **options) == 1
    assert capsys.readouterr().err.startswith(f"es-images: failed: docker pull {REGISTRY}/app@{APP}: exit 1")
    assert images.main([str(release(tmp_path, app="tag"))], **options) == 2
    assert images.main([], **options) == 2 and images.main(["a", "b"], **options) == 2


def test_es_deploy_keeps_no_login_of_its_own() -> None:
    """One login implementation (ADR-087): the old private copy in ``deploy.py`` is gone."""
    source = (REPO_ROOT / "ops/vm/lib/es_host/deploy.py").read_text(encoding="utf-8")
    assert "images.Login(" in source
    for gone in ("oauth2accesstoken", "_metadata", 'mkdtemp(prefix="es-deploy'):
        assert gone not in source, gone


def test_es_deploy_step_2s_login_runs_through_its_own_run_and_fails_as_a_host_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Step 2 unchanged (ADR-087 decision 1): the argv, the 600 s ``_run`` and its ``HostError`` form; the token on
    stdin only; the directory gone on a failure; the pulls carry the login's ``--config``."""
    run_dir, log, stdin = tmp_path / "run", tmp_path / "docker.log", tmp_path / "stdin"
    run_dir.mkdir()
    docker = tmp_path / "docker"
    docker.write_text(f'#!/bin/sh\necho "$@" >> {log}\ncase "$*" in *login*) cat > {stdin}; [ -n "$FAIL" ] && '
                      f'{{ echo "denied" >&2; exit 3; }} ;; esac\nexit 0\n')  # fmt: skip
    docker.chmod(0o755)
    monkeypatch.setattr(images, "metadata", World(run_dir).read)
    monkeypatch.setattr(images, "RUN_DIR", run_dir)
    host = deploy.SystemHost()
    host.docker = str(docker)
    host.login(REGISTRY)
    config = host._login.config if host._login else None
    assert config is not None and Path(config).parent == run_dir and stdin.read_text() == TOKEN
    host.pull(f"{REGISTRY}/db@{DB}")
    assert log.read_text().splitlines() == [
        f"--config {config} login --username oauth2accesstoken --password-stdin https://us-central1-docker.pkg.dev",
        f"--config {config} pull --quiet {REGISTRY}/db@{DB}",
    ]
    host.login(REGISTRY)  # a second login replaces the first
    assert not Path(config).exists() and len(list(run_dir.iterdir())) == 1
    host.close()
    assert list(run_dir.iterdir()) == []
    monkeypatch.setenv("FAIL", "1")
    with pytest.raises(deploy.HostError) as failed:
        host.login(REGISTRY)
    reason = (
        "docker login --username oauth2accesstoken --password-stdin https://us-central1-docker.pkg.dev: exit 3: denied"
    )
    assert str(failed.value) == reason and TOKEN not in reason and list(run_dir.iterdir()) == []


def test_a_missing_docker_is_a_failure_line_not_a_traceback(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = images.main([str(release(tmp_path))], read=world.read, docker=str(tmp_path / "no-docker"),
                       run_dir=world.run_dir)  # fmt: skip
    err = capsys.readouterr().err  # the lookups fail too (exit 127), so the login is where it stops
    assert code == 1 and err.startswith("es-images: failed: docker login") and "exit 127: FileNotFoundError" in err


# ---- es-stack start under bash, with fakes for docker and es-images --------------------------------------------------


def _stack(tmp_path: Path, *, drill: bool, images_exit: int = 0) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = tmp_path / "calls.log"
    fake_images = tmp_path / "es-images"
    fake_images.write_text(f'#!/bin/sh\necho "es-images $*" >> {log}\nexit {images_exit}\n')
    fake_docker = tmp_path / "docker"
    fake_docker.write_text(f'#!/bin/sh\necho "docker $*" >> {log}\n')
    for fake in (fake_images, fake_docker):
        fake.chmod(0o755)
    marker = tmp_path / "drill"
    if drill:
        marker.touch()
    rel = release(tmp_path)
    env = {"PATH": os.environ["PATH"], "ES_RELEASE_DIR": str(rel), "ES_DRILL_MARKER": str(marker),
           "ES_DOCKER": str(fake_docker), "ES_IMAGES": str(fake_images)}  # fmt: skip
    done = subprocess.run(["bash", str(BIN / "es-stack"), "start"], env=env, capture_output=True, text=True,
                          check=False, timeout=60)  # fmt: skip
    return done, (log.read_text().splitlines() if log.exists() else [])


@pytest.mark.parametrize("drill", [False, True], ids=["es-vm", "the drill VM"])
def test_es_stack_start_has_the_images_first_on_both_vms(tmp_path: Path, drill: bool) -> None:
    _, calls = _stack(tmp_path, drill=drill)
    assert calls[0] == f"es-images {tmp_path / 'release'}"
    assert calls[1].startswith("docker compose --project-directory") and calls[1].endswith("up --detach --wait db")


@pytest.mark.parametrize("drill", [False, True], ids=["es-vm", "the drill VM"])
def test_a_failed_es_images_stops_es_stack_start_with_its_status(tmp_path: Path, drill: bool) -> None:
    done, calls = _stack(tmp_path, drill=drill, images_exit=7)
    assert done.returncode == 7 and calls == [f"es-images {tmp_path / 'release'}"]  # no compose at all


def test_es_stack_stop_does_not_call_es_images(tmp_path: Path) -> None:
    script = (BIN / "es-stack").read_text(encoding="utf-8")
    stop = script[script.index("  stop)") : script.index(";;", script.index("  stop)"))]
    assert "es-images" not in stop and "ES_IMAGES" not in stop
    assert '"${ES_IMAGES:-/opt/es/host/bin/es-images}" "$release"' in script  # the VM's path when the unit sets none


# ---- every Python host entry finds its library (D-M4c.10-8) ---------------------------------------------------------


def _python_entries() -> list[Path]:
    return sorted(p for p in BIN.iterdir() if p.read_text(encoding="utf-8").startswith("#!/usr/bin/python3"))


@pytest.mark.parametrize("entry", _python_entries(), ids=lambda p: p.name)
def test_every_python_host_entry_inserts_the_fixed_library_path_before_es_host(entry: Path) -> None:
    """REQ-D1-05's ``es-post-provision-check`` with no environment, and every other entry the same way: the fixed
    path, never the caller's, before the first ``es_host`` import; no docstring asks for ``PYTHONPATH``."""
    text = entry.read_text(encoding="utf-8")
    insert = text.find('sys.path.insert(0, "/opt/es/host/lib")')
    first = text.find("from es_host")
    assert insert != -1 and first != -1 and insert < first, entry.name
    assert "PYTHONPATH=/opt/es/host/lib on the VM" not in text


def test_the_entries_glob_covers_every_python_entry_including_es_images() -> None:
    names = {p.name for p in _python_entries()}
    assert {"es-images", "es-post-provision-check", "es-db-roles", "es-gcp-token", "es-ops-check", "es-secrets",
            "es-snapshot-sweep"} <= names  # fmt: skip
    assert os.access(BIN / "es-images", os.X_OK)
