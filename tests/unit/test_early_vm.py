"""The throwaway VM's lifecycle script, offline (M1.11 AC-3, AC-5, AC-6; spec Part 05 §5.12.2, Part 11 §11.8 H20).

A fake runner stands in for ``gcloud`` and ``git``: it records every command and answers from a script, so no test
touches the network or a cloud API (I-5). The gate reads planted copies of the ticket and the H20 marker, never the
living ones (BM-TEST-01).
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from es_eval import early_vm
from es_eval.early_vm import (
    BUNDLE,
    DETACHED,
    MARKER,
    TICKET,
    GateError,
    Lifecycle,
    bundle_files,
    gate_problems,
    remote_script,
    vm_fields,
)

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


MORNING = FakeClock(datetime(2026, 12, 7, 9, 0, tzinfo=UTC))  # synthetic: early in a UTC day


def _lifecycle(root: Path, runner: FakeRunner) -> Lifecycle:
    return Lifecycle("synthetic-project", runner=runner, clock=MORNING, sleep=lambda _: None, root=root)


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
    assert not any("/" + "tmp" in c or str(tmp_path) in c for c in record["commands"])  # no local path is recorded
    ssh = [c for c in calls if "compute ssh" in c or "compute scp" in c]
    assert all("--quiet" in c for c in ssh)  # never a key-generation prompt while the VM bills
    assert DETACHED in calls[calls.index(next(c for c in calls if "tar -xzf" in c)) + 1]


def test_the_detached_run_survives_its_ssh_session() -> None:
    assert DETACHED.startswith("nohup setsid ") and DETACHED.endswith("< /dev/null > /dev/null 2>&1 &")
    assert "echo $? > done" in DETACHED


def test_a_failed_create_whose_instance_came_up_is_still_deleted(tmp_path: Path) -> None:
    """gcloud can fail (a timeout, an interrupt) while the instance still comes up: the finally finds and deletes it."""
    runner = FakeRunner()

    def flaky(command: Sequence[str]) -> str:
        out = runner(command)
        if "create" in command:
            raise subprocess.CalledProcessError(1, list(command))
        return out

    life = Lifecycle("synthetic-project", runner=flaky, sleep=lambda _: None, root=_plant(tmp_path), clock=MORNING)
    with pytest.raises(subprocess.CalledProcessError):
        life.run(tmp_path / "raw")
    assert any("instances delete" in " ".join(c) for c in runner.gcloud())
    assert life.record["deleted"] is True and runner.instances == ["other-vm"]


def test_a_failed_create_with_no_instance_deletes_nothing(tmp_path: Path) -> None:
    runner = FakeRunner()

    def refused(command: Sequence[str]) -> str:
        if "create" in command:
            raise subprocess.CalledProcessError(1, list(command))
        return runner(command)

    life = Lifecycle("synthetic-project", runner=refused, sleep=lambda _: None, root=_plant(tmp_path), clock=MORNING)
    with pytest.raises(subprocess.CalledProcessError):
        life.run(tmp_path / "raw")
    assert not any("instances delete" in " ".join(c) for c in runner.gcloud())
    assert life.record["deleted"] is True and "post" in life.record


def test_an_instance_of_the_same_name_refuses_the_run(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.instances.append("es-early-vm-2026-12-07")
    with pytest.raises(GateError, match="already exists"):
        _lifecycle(_plant(tmp_path), runner).run(tmp_path / "raw")
    assert not any("create" in c or "delete" in c for c in runner.gcloud())


def test_a_dropped_poll_is_retried_and_a_hung_run_ends_in_the_delete(tmp_path: Path, monkeypatch: Any) -> None:
    runner = FakeRunner()
    drops = iter([True, True])

    def dropping(command: Sequence[str]) -> str:
        if "test -f done" in " ".join(command) and next(drops, False):
            raise subprocess.CalledProcessError(255, list(command))
        return runner(command)

    life = Lifecycle("synthetic-project", runner=dropping, sleep=lambda _: None, root=_plant(tmp_path), clock=MORNING)
    assert life.run(tmp_path / "raw")["deleted"] is True

    hung = FakeRunner()
    hung.polls = -(10**9)  # never done
    monkeypatch.setattr(early_vm, "DEADLINE_S", 5 * early_vm.POLL_S)
    life = _lifecycle(_plant(tmp_path / "again"), hung)
    with pytest.raises(RuntimeError, match="did not finish"):
        life.run(tmp_path / "raw")
    assert hung.polls == -(10**9) + 5 and life.record["deleted"] is True


def test_a_failed_delete_is_retried_then_names_the_instance(tmp_path: Path, capsys: Any) -> None:
    runner = FakeRunner()

    def undeletable(command: Sequence[str]) -> str:
        if "delete" in command:
            runner.commands.append(list(command))
            raise subprocess.CalledProcessError(1, list(command))
        return runner(command)

    life = Lifecycle(
        "synthetic-project", runner=undeletable, sleep=lambda _: None, root=_plant(tmp_path), clock=MORNING
    )
    with pytest.raises(subprocess.CalledProcessError):
        life.run(tmp_path / "raw")
    assert sum("delete" in c for c in runner.commands) == early_vm.DELETE_TRIES
    assert life.record["deleted"] is False
    assert "es-early-vm-2026-12-07 in us-central1-a may still exist" in capsys.readouterr().out


def _args(**extra: Any) -> Any:
    return argparse.Namespace(
        vm_command="run", project="synthetic-project", zone="us-central1-a", documents=10, seed=1, **extra
    )


def test_the_command_keeps_a_record_only_past_the_gate(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 7, 9, 0, tzinfo=UTC))
    record = tmp_path / "eval" / "results" / "early-vm-2026-12-07.json"
    unticked = _plant(tmp_path / "a", ticket=(" ", "x"))
    assert early_vm.command(_args(), clock, sleep=lambda _: None, root=unticked, runner=FakeRunner()) == 2
    no_api = _plant(tmp_path / "b")
    assert early_vm.command(_args(), clock, sleep=lambda _: None, root=no_api, runner=FakeRunner(compute=False)) == 2
    assert not (unticked / "eval" / "results").exists() and not (no_api / "eval" / "results").exists()
    failed = _plant(tmp_path)
    with pytest.raises(RuntimeError, match="remote run exited 1"):
        early_vm.command(_args(), clock, sleep=lambda _: None, root=failed, runner=FakeRunner(remote_status="1"))
    kept = json.loads(record.read_text(encoding="utf-8"))
    assert kept["deleted"] is True and kept["pre"] and kept["post"]


def test_the_report_says_same_day_only_for_a_deleted_vm() -> None:
    record = {"created_at": "2026-12-07T09:00:00Z", "deleted_at": "2026-12-07T11:00:00Z", "deleted": True}
    assert vm_fields(record)["deleted_same_day"] is True
    assert vm_fields(record | {"deleted_at": "2026-12-08T00:00:05Z"})["deleted_same_day"] is False
    assert vm_fields(record | {"deleted": False})["deleted_same_day"] is False
    assert vm_fields(None)["deleted_same_day"] == "n/a"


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

    life = Lifecycle("synthetic-project", runner=failing, sleep=lambda _: None, root=_plant(tmp_path), clock=MORNING)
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


# ---- M1.11a deliverable 5 and AC-6: the leave's cap, its expiry, the UTC day, no overwrite ----------------------


def _record(root: Path, name: str, **fields: Any) -> Path:
    path = root / "eval" / "results" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fields), encoding="utf-8")
    return path


def test_the_gate_reads_m1_11as_gate_status_and_the_leave() -> None:
    assert TICKET.startswith("docs/tickets/26b_M1.11a__") and early_vm.LEAVE_RUNS == 2
    assert early_vm.LEAVE_AT == "2026-12-07T17:34:54Z"  # GATE DECISIONS, the pre-authorization's row


def test_a_third_vm_under_the_leave_is_refused_before_any_command(tmp_path: Path) -> None:
    root = _plant(tmp_path)
    _record(root, "early-vm-2026-12-07.json", started_at="2026-12-07T16:05:00Z", created_at="2026-12-07T16:05:21Z")
    _record(root, "early-vm-2026-12-08.json", started_at="2026-12-08T01:00:00Z", created_at="2026-12-08T01:00:20Z")
    assert gate_problems(root) == []  # one VM before the leave, one under it
    _record(root, "early-vm-2026-12-08-2.json", started_at="2026-12-08T09:00:00Z", deleted_at="2026-12-08T09:01:00Z")
    assert any("allows 2 VMs and 2 were created" in p for p in gate_problems(root))
    runner = FakeRunner()
    with pytest.raises(GateError, match="allows 2 VMs"):
        _lifecycle(root, runner).run(tmp_path / "raw")
    assert runner.commands == []


def test_a_committed_vm_report_after_the_leave_expires_it(tmp_path: Path) -> None:
    root = _plant(tmp_path)
    reports = root / "eval" / "reports"
    reports.mkdir(parents=True)
    local = {"vm": {"class": "local Compose stack (not the VM class)"}}
    (reports / "early-vm-2026-12-08.json").write_text(json.dumps(local), encoding="utf-8")
    before = {"vm": {"class": "e2-standard-2", "created_at": "2026-12-07T16:05:21Z"}}
    (reports / "early-vm-2026-12-07.json").write_text(json.dumps(before), encoding="utf-8")
    assert gate_problems(root) == []  # a local report, and a VM report from before the leave
    after = {"vm": {"class": "e2-standard-2", "created_at": "2026-12-08T01:00:20Z"}}
    (reports / "early-vm-2026-12-08-2.json").write_text(json.dumps(after), encoding="utf-8")
    assert any("expired" in p for p in gate_problems(root))


@pytest.mark.parametrize(("hour", "minute", "refused"), [(9, 0, False), (16, 59, False), (17, 1, True), (23, 0, True)])
def test_a_vm_too_late_in_the_utc_day_is_refused(tmp_path: Path, hour: int, minute: int, refused: bool) -> None:
    """DEADLINE_S (6 h) plus DAY_MARGIN_S (1 h) must remain before midnight UTC: no VM outlives its creation day."""
    assert early_vm.DEADLINE_S + early_vm.DAY_MARGIN_S == 7 * 3600
    root = _plant(tmp_path)
    now = datetime(2026, 12, 8, hour, minute, tzinfo=UTC)
    assert bool(gate_problems(root, now)) is refused
    if refused:
        runner = FakeRunner()
        life = Lifecycle("synthetic-project", runner=runner, clock=FakeClock(now), sleep=lambda _: None, root=root)
        with pytest.raises(GateError, match="outlive its creation day"):
            life.run(tmp_path / "raw")
        assert runner.commands == []


def test_no_record_or_report_is_ever_replaced(tmp_path: Path) -> None:
    results = tmp_path / "eval" / "results"
    assert early_vm.free_stem(results, "2026-12-08", (".json",)).name == "early-vm-2026-12-08"
    _record(tmp_path, "early-vm-2026-12-08.json", deleted=True)
    _record(tmp_path, "early-vm-2026-12-08-2.json", deleted=True)
    assert early_vm.free_stem(results, "2026-12-08", (".json",)).name == "early-vm-2026-12-08-3"
    reports = tmp_path / "eval" / "reports"
    reports.mkdir(parents=True)
    (reports / "early-vm-2026-12-08.md").write_text("earlier", encoding="utf-8")  # one file of the pair is enough
    assert early_vm.free_stem(reports, "2026-12-08", (".json", ".md")).name == "early-vm-2026-12-08-2"
    with pytest.raises(FileExistsError):
        early_vm.write_new(reports / "early-vm-2026-12-08.md", "later")
    assert (reports / "early-vm-2026-12-08.md").read_text(encoding="utf-8") == "earlier"


def test_the_command_keeps_the_earlier_record_and_writes_the_next_name(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 7, 9, 0, tzinfo=UTC))
    root = _plant(tmp_path)
    earlier = _record(root, "early-vm-2026-12-07.json", started_at="2026-12-07T08:00:00Z", deleted=True)
    text = earlier.read_text(encoding="utf-8")
    with pytest.raises(RuntimeError, match="remote run exited 1"):
        early_vm.command(_args(), clock, sleep=lambda _: None, root=root, runner=FakeRunner(remote_status="1"))
    assert earlier.read_text(encoding="utf-8") == text
    kept = json.loads((root / "eval" / "results" / "early-vm-2026-12-07-2.json").read_text(encoding="utf-8"))
    assert kept["deleted"] is True and "commit" in kept  # the archived commit is recorded


def test_the_vm_is_labelled_with_this_ticket(tmp_path: Path) -> None:
    runner = FakeRunner()
    _lifecycle(_plant(tmp_path), runner).run(tmp_path / "raw")
    create = next(" ".join(c) for c in runner.gcloud() if "instances create" in " ".join(c))
    assert "ticket=m1-11a" in create
