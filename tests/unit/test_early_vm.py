"""The throwaway VM's lifecycle script, offline (M1.11 AC-3, AC-5, AC-6; spec Part 05 §5.12.2, Part 11 §11.8 H20).

A fake runner stands in for ``gcloud`` and ``git``: it records every command and answers from a script, so no test
touches the network or a cloud API (I-5). The gate reads planted copies of the ticket and the H20 marker, never the
living ones (BM-TEST-01).
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from es_eval.early_vm import BUNDLE, MARKER, TICKET, GateError, Lifecycle, bundle_files, gate_problems, remote_script

from es.clock import FakeClock

ROOT = Path(__file__).resolve().parents[2]
TICKED = "- [x] 2026-12-07 (GATE DECISIONS …)"


def _plant(root: Path, *, ticket: tuple[str, str] = ("x", "x"), marker: tuple[str, str, str] = ("x", "x", " ")) -> Path:
    (root / "docs" / "tickets").mkdir(parents=True)
    (root / TICKET).write_text(
        "# M1.11\n\n- **Kind:** ticket\n- **Gate status:**\n"
        f"  - [{ticket[0]}] HUMAN-H20 ticked\n  - [{ticket[1]}] The operator's login is active\n"
        "- **Live stage:** operator-gated\n",
        encoding="utf-8",
    )
    (root / MARKER).write_text(
        "# HUMAN-H20\n\n## Checklist\n"
        + "".join(f"- [{m}] item {i}\n" for i, m in enumerate(marker, 1))
        + "\n## Exit\n",
        encoding="utf-8",
    )
    return root


class FakeRunner:
    """Records commands; answers ``gcloud`` and ``git`` from a small script of the live run."""

    def __init__(self, *, compute: bool = True, remote_status: str = "0", files: str = "es/clock.py\nuv.lock") -> None:
        self.commands: list[list[str]] = []
        self.compute, self.remote_status, self.files = compute, remote_status, files
        self.instances: list[str] = ["other-vm"]
        self.polls = 0

    def __call__(self, command: Sequence[str]) -> str:
        c = list(command)
        self.commands.append(c)
        text = " ".join(c)
        if c[:2] == ["git", "-C"] and "ls-tree" in c:
            return self.files
        if "services list" in text:
            return "compute.googleapis.com\n" if self.compute else ""
        if "instances list" in text or "disks list" in text:  # the boot disk carries the instance's name
            return json.dumps([{"name": n} for n in self.instances])
        if "instances create" in text:
            self.instances.append(c[4])
        if "instances delete" in text:
            self.instances.remove(c[4])
        if "compute ssh" in text and "test -f done" in text:
            self.polls += 1
            return "running\n" if self.polls < 2 else self.remote_status + "\n"
        if "compute ssh" in text and "cat done" in text:
            return self.remote_status + "\n"
        return ""

    def gcloud(self) -> list[list[str]]:
        return [c for c in self.commands if c[0] == "gcloud"]


def _lifecycle(root: Path, runner: FakeRunner) -> Lifecycle:
    clock = FakeClock(datetime(2026, 12, 7, 9, 0, tzinfo=UTC))
    return Lifecycle("synthetic-project", runner=runner, clock=clock, sleep=lambda _: None, root=root)


@pytest.mark.parametrize(
    ("ticket", "marker"),
    [((" ", "x"), ("x", "x", " ")), (("x", " "), ("x", "x", " ")), (("x", "x"), ("x", " ", " "))],
)
def test_an_unticked_gate_runs_no_command_at_all(
    tmp_path: Path, ticket: tuple[str, str], marker: tuple[str, str, str]
) -> None:
    """AC-3: the script refuses before any cloud command (or any command) runs."""
    root = _plant(tmp_path, ticket=ticket, marker=marker)
    assert gate_problems(root)
    runner = FakeRunner()
    with pytest.raises(GateError, match=r"not .*ticked"):
        _lifecycle(root, runner).run(tmp_path / "raw")
    assert runner.commands == []


def test_the_ticked_gate_has_no_problem(tmp_path: Path) -> None:
    assert gate_problems(_plant(tmp_path)) == []  # H20's item 3 is ticked only after the run


def test_without_the_compute_api_nothing_is_created(tmp_path: Path) -> None:
    runner = FakeRunner(compute=False)
    with pytest.raises(GateError, match="Compute Engine API is not enabled"):
        _lifecycle(_plant(tmp_path), runner).run(tmp_path / "raw")
    assert len(runner.gcloud()) == 1 and runner.gcloud()[0][1:3] == ["services", "list"]


def test_the_run_creates_one_hardened_vm_and_deletes_it_with_its_disk(tmp_path: Path) -> None:
    """AC-5 and AC-6 on the script: pre-state, one e2-standard-2 with a pd-balanced disk and no cloud credential,
    the bundle copied, the delete, and post-delete lists that show neither."""
    runner = FakeRunner()
    life = _lifecycle(_plant(tmp_path), runner)
    record = life.run(tmp_path / "raw")
    calls = [" ".join(c) for c in runner.gcloud()]
    assert all(c[-2:] == ["--project", "synthetic-project"] for c in runner.gcloud())
    create = next(c for c in calls if "instances create" in c)
    for flag in (
        "--machine-type e2-standard-2",
        "--boot-disk-type pd-balanced",
        "--no-service-account",
        "--no-scopes",
        "--metadata block-project-ssh-keys=TRUE",
        "--boot-disk-auto-delete",
        "--image-family debian-13",
    ):
        assert flag in create
    order = [
        next(i for i, c in enumerate(calls) if key in c)
        for key in ("instances list", "instances create", "compute scp", "instances delete")
    ]
    assert order == sorted(order)
    assert calls.index(next(c for c in calls if "instances delete" in c)) < len(calls) - 2  # post lists follow
    assert record["pre"] == {"instances": ["other-vm"], "disks": ["other-vm"]}
    assert record["post"] == {"instances": ["other-vm"], "disks": ["other-vm"]}
    assert record["deleted"] is True and record["created_at"][:10] == record["deleted_at"][:10]
    assert record["bundle"] == ["es/clock.py", "uv.lock"]


def test_a_failed_remote_run_still_deletes_the_vm(tmp_path: Path) -> None:
    runner = FakeRunner(remote_status="1")
    life = _lifecycle(_plant(tmp_path), runner)
    with pytest.raises(RuntimeError, match="remote run exited 1"):
        life.run(tmp_path / "raw")
    assert any("instances delete" in " ".join(c) for c in runner.gcloud())
    assert life.record["deleted"] is True and "es-early-vm-2026-12-07" not in runner.instances


def test_an_ssh_failure_still_deletes_the_vm(tmp_path: Path) -> None:
    runner = FakeRunner()

    def failing(command: Sequence[str]) -> str:
        if "scp" in command:
            raise subprocess.CalledProcessError(1, list(command))
        return runner(command)

    life = Lifecycle("synthetic-project", runner=failing, sleep=lambda _: None, root=_plant(tmp_path))
    with pytest.raises(subprocess.CalledProcessError):
        life.run(tmp_path / "raw")
    assert life.record["deleted"] is True


@pytest.mark.parametrize(
    "bad", [".secrets/local/es-app-keys.ip_key", "config/.env", "es/x.pem", "eval/golden/q.jsonl", "a/credentials.json"]
)
def test_the_bundle_refuses_a_secret_or_a_text_path(bad: str) -> None:
    with pytest.raises(GateError, match="forbidden"):
        bundle_files(ROOT, runner=lambda _: f"es/clock.py\n{bad}\n")


def test_the_committed_bundle_is_code_the_generator_and_its_configuration() -> None:
    """AC-6: what ``git archive HEAD`` would copy: the paths of ``BUNDLE`` only, none forbidden, no docs."""
    files = bundle_files(ROOT)
    assert "eval/es_eval/synthetic.py" in files and "eval/es_eval/bench.py" in files and "uv.lock" in files
    assert all(f == b or f.startswith(b + "/") for f in files for b in [next(b for b in BUNDLE if f.startswith(b))])
    assert not any(f.startswith(("docs/", ".secrets", "eval/golden", "eval/results", ".github")) for f in files)


def test_the_remote_script_runs_the_production_database_settings_and_no_key() -> None:
    script = remote_script(1_060_000, 1)
    assert "docker/db/Dockerfile" in script and "migrate_and_gate" in script
    assert "--documents 1060000 --seed 1" in script and "drop_caches" in script
    assert not any(word in script.lower() for word in ("api_key", "secret", "token", "password"))
