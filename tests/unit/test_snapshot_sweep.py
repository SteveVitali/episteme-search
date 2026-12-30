"""The daily `predeploy-*` sweep on a fake compute client and the fake clock (Part 09 §9.1, §9.10; REQ-D1-21;
M4c.1 AC-4), its Compute Engine client on a fake transport, and its systemd timer."""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import pytest
from es_host.gce import COMPUTE, METADATA, GceCompute
from es_host.snapshot_sweep import MAX_AGE, Snapshot, sweep

from es.clock import FakeClock
from tests.support.pins import REPO_ROOT

NOW = datetime(2026, 6, 15, 3, 30, tzinfo=UTC)  # synthetic
UNITS = REPO_ROOT / "ops" / "vm" / "systemd"


class FakeCompute:
    def __init__(self, snapshots: Iterable[Snapshot], refuse: frozenset[str] = frozenset()) -> None:
        self.stored = {s.name: s for s in snapshots}
        self.refuse = refuse
        self.deleted: list[str] = []

    def snapshots(self) -> list[Snapshot]:
        return list(self.stored.values())

    def delete_snapshot(self, name: str) -> None:
        if name in self.refuse:
            raise PermissionError(name)
        self.deleted.append(name)
        del self.stored[name]


def _aged(name: str, days: float) -> Snapshot:
    return Snapshot(name, NOW - timedelta(days=days))


def test_only_predeploy_snapshots_older_than_11_days_are_deleted() -> None:
    compute = FakeCompute([
        _aged("predeploy-aaa", 11.01), _aged("predeploy-bbb", 30), _aged("predeploy-ccc", 10.99),
        _aged("predeploy-ddd", 11), _aged("es-data-us-central1-20260601", 40), _aged("manual-predeploy-x", 40),
    ])  # fmt: skip
    logged: list[tuple[str, dict[str, object]]] = []
    deleted, failed = sweep(compute, FakeClock(NOW), lambda event, **f: logged.append((event, f)))
    assert deleted == compute.deleted == ["predeploy-aaa", "predeploy-bbb"]
    assert failed == []
    assert set(compute.stored) == {
        "predeploy-ccc",
        "predeploy-ddd",
        "es-data-us-central1-20260601",
        "manual-predeploy-x",
    }
    assert logged[-1] == ("snapshot_sweep.done", {"deleted": 2, "failed": 0})
    assert timedelta(days=11) == MAX_AGE


RELEASE_STATE = ("es-deploy", "applied.json", "/var/lib/es/deploy", "/opt/es/current", "/opt/es/releases")
DRILL_ONLY = ["ConditionPathExists=!/etc/es/drill"]  # Part 09 §9.10 as Q-111 amends it (M4c.10c, ADR-089)


def _conditions(text: str) -> list[str]:
    """Every ``Condition…=`` and ``Assert…=`` line of a unit (comments aside)."""
    lines = [line.strip() for line in text.splitlines() if not line.lstrip().startswith("#")]
    return [line for line in lines if line.startswith(("Condition", "Assert"))]


def test_the_sweep_runs_with_no_release_in_progress_and_needs_no_release_state() -> None:
    """It waits for no release and reads no ``es-deploy`` or release state; the one condition it may carry is the drill
    VM's marker (converted from "no Condition at all" by M4c.10c: the drill VM runs as es-vm@, and a sweep there would
    delete production's snapshots; ``test_vm_install.py`` requires that gate)."""
    # It takes a compute client and a clock, nothing else: no lock, no applied.json, no release argument.
    assert list(inspect.signature(sweep).parameters) == ["compute", "clock", "log"]
    service = (UNITS / "es-snapshot-sweep.service").read_text(encoding="utf-8")
    timer = (UNITS / "es-snapshot-sweep.timer").read_text(encoding="utf-8")
    assert _conditions(service) in ([], DRILL_ONLY) and _conditions(timer) in ([], DRILL_ONLY)  # no other condition
    for text in (service.split("[Service]")[1], timer):  # as strict as before: comments included
        assert not [ref for ref in RELEASE_STATE if ref in text], text
    assert "OnCalendar=*-*-* 03:30:00 UTC" in timer and "Persistent=true" in timer


def test_one_refused_deletion_does_not_stop_the_others() -> None:
    compute = FakeCompute([_aged("predeploy-a", 20), _aged("predeploy-b", 20)], refuse=frozenset({"predeploy-a"}))
    deleted, failed = sweep(compute, FakeClock(NOW), lambda *a, **k: None)
    assert (deleted, failed) == (["predeploy-b"], ["predeploy-a"])


def test_the_gce_client_reads_the_metadata_token_pages_the_list_and_deletes_by_name() -> None:
    calls: list[tuple[str, str, dict[str, str]]] = []
    pages = {
        "": {"items": [{"name": "predeploy-a", "creationTimestamp": "2026-06-01T01:02:03.004-07:00"}],
             "nextPageToken": "p2"},
        "p2": {"items": [{"name": "predeploy-b", "creationTimestamp": "2026-06-14T00:00:00.000-00:00"}]},
    }  # fmt: skip

    def fetch(method: str, url: str, headers: dict[str, str]) -> bytes:
        calls.append((method, url, headers))
        if url == f"{METADATA}/project/project-id":
            return b"es-mock-project"
        if url.endswith("/service-accounts/default/token"):
            return json.dumps({"access_token": "synthetic-token", "expires_in": 3599}).encode()
        if method == "GET":
            return json.dumps(pages["p2" if "pageToken=p2" in url else ""]).encode()
        return b"{}"

    compute = GceCompute.from_metadata(fetch)
    snapshots = list(compute.snapshots())
    assert [(s.name, s.created.astimezone(UTC)) for s in snapshots] == [
        ("predeploy-a", datetime(2026, 6, 1, 8, 2, 3, 4000, tzinfo=UTC)),
        ("predeploy-b", datetime(2026, 6, 14, tzinfo=UTC)),
    ]
    compute.delete_snapshot("predeploy-a")
    base = f"{COMPUTE}/projects/es-mock-project/global/snapshots"
    assert calls[-1] == ("DELETE", f"{base}/predeploy-a", {"Authorization": "Bearer synthetic-token"})
    assert all(c[2] == {"Metadata-Flavor": "Google"} for c in calls[:2])
    assert all(url.startswith((METADATA, COMPUTE)) for _, url, _ in calls)  # two hosts only (I-16)


@pytest.mark.parametrize("name", ["es-snapshot-sweep", "es-post-provision-check"])
def test_the_host_entries_run_their_module_on_debian_python(name: str) -> None:
    text = (REPO_ROOT / "ops" / "vm" / "bin" / name).read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/python3 -P\n")
    assert (REPO_ROOT / "ops" / "vm" / "bin" / name).stat().st_mode & 0o111
