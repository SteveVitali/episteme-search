"""The daily `predeploy-*` sweep (Part 09 §9.1 host units, §9.10; REQ-D1-21; O2).

`es-snapshot-sweep.timer` runs it once a day, whether or not a release runs: no release gates it and it reads no
release state. It deletes every snapshot named ``predeploy-*`` created more than 11 days before now; the 3-day
snapshot recycle bin then bounds every copy at 14 days. The scheduled snapshots of `es-data-4h` age out by their own
retention, so the sweep never touches another name. It acts as es-vm@, whose delete right holds only under a
condition on that name (ops/infra, `esVmSnapshotSweep`). A deletion that fails is logged and the others go on; the
run then exits 1, which the unit's journal shows.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from es.clock import Clock

__all__ = ["MAX_AGE", "PREFIX", "Compute", "Snapshot", "sweep"]

PREFIX = "predeploy-"
MAX_AGE = timedelta(days=11)


@dataclass(frozen=True)
class Snapshot:
    name: str
    created: datetime  # timezone-aware


class Compute(Protocol):
    def snapshots(self) -> Iterable[Snapshot]: ...

    def delete_snapshot(self, name: str) -> None: ...


def _log(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)


def sweep(compute: Compute, clock: Clock, log: Callable[..., None] = _log) -> tuple[list[str], list[str]]:
    """Delete the `predeploy-*` snapshots older than 11 days; return (deleted, failed) names."""
    cutoff = clock.now() - MAX_AGE
    due = sorted(s.name for s in compute.snapshots() if s.name.startswith(PREFIX) and s.created < cutoff)
    deleted: list[str] = []
    failed: list[str] = []
    for name in due:
        try:
            compute.delete_snapshot(name)
        except Exception as exc:  # one failure never stops the others
            failed.append(name)
            log("snapshot_sweep.failed", snapshot=name, reason=type(exc).__name__)
        else:
            deleted.append(name)
            log("snapshot_sweep.deleted", snapshot=name)
    log("snapshot_sweep.done", deleted=len(deleted), failed=len(failed))
    return deleted, failed


def main() -> int:  # pragma: no cover - the VM's entry; M4c.10 runs it there
    from es.clock import SYSTEM_CLOCK  # noqa: PLC0415  # the wall clock only in the VM's entry
    from es_host.gce import GceCompute  # noqa: PLC0415  # gce imports this module's Snapshot

    _, failed = sweep(GceCompute.from_metadata(), SYSTEM_CLOCK)
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
