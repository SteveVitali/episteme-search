"""``es-drill``: the restore drill's timed steps (Part 09 §9.10, RB-5; Part 03 §3.11.3; REQ-D1-22, REQ-D1-23; M4c.5b,
ADR-079). RB-5 runs it as root on the drill VM (``/etc/es/drill`` present, ``es-drill-data`` attached, a snapshot's
data or an empty disk for the cold path); the local Compose drill runs the same steps against a test project.

| Step | Action |
|---|---|
| ``images`` | the release's ``app`` and ``db`` images present or pulled as the VM's own account (``es_host.images``;
               ADR-087): about 0 s after ``es-stack``, which ran it first; the pull on a store it never filled |
| ``db`` | ``up --detach --wait db``, nothing else (``ES_MODE=drill``: es-stack exports it on the drill VM) |
| ``migrate-only`` | ``run --rm migrate … migrate_and_gate --migrate-only``: the migrations; no seed, no gate |
| ``roles`` | ``es-db-roles es_api es_worker``: the roles a cold path's migrations create get their passwords |
| ``es-restore`` | the copy chosen and loaded (``es_host.userstate``); it names the path, snapshot or cold |
| ``gate`` | ``run --rm migrate``: the gate of §3.11.2, the safety records applied |
| ``api`` | ``up --detach --no-deps --wait api`` |
| ``healthz`` | ``/healthz`` from inside ``api`` reports the gate open |

``worker``, ``extract`` and ``proxy`` never start, and the drill's application refuses every vendor, webhook and
storage write (``ES_MODE=drill``). The result is one JSON line, ``drill.result``: the path, ``pass`` or ``fail`` and
the failing step, each step's seconds and the total (REQ-D1-23: "the drill records its result and duration"; the
first record is M4c.10's). Exit 0 only on ``pass``. A real cold path re-ingests after its restore (RB-5 "A real cold
path" steps 4 and 5); the drill never does (§9.13's RB-5 row as Q-109 amended it). Standard library, ``es.clock`` and
``es_host`` only.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from es.clock import SYSTEM_CLOCK, Clock

__all__ = ["STEPS", "Drill", "main"]

STEPS: Final = ("images", "db", "migrate-only", "roles", "es-restore", "gate", "api", "healthz")
_PATH = re.compile(r"es-restore: (snapshot|cold) path")


@dataclass
class Drill:
    """``compose(*args)`` runs a Compose command of the release (stdout; raises on failure); ``roles()`` sets the
    application roles' passwords; ``restore()`` is ``es-restore`` (its line; raises when it stops); ``healthz()`` is
    ``/healthz``'s answer from inside ``api``; ``images()`` has the release's images present or pulled (its line;
    raises when it fails), keyword-only and required, so no caller drills without it."""

    compose: Callable[..., str]
    roles: Callable[[], object]
    restore: Callable[[], str]
    healthz: Callable[[], dict[str, Any] | None]
    images: Callable[[], str] = field(kw_only=True)
    clock: Clock = SYSTEM_CLOCK
    monotonic: Callable[[], float] = time.monotonic
    steps: dict[str, float] = field(default_factory=dict)

    def _healthy(self) -> str:
        for _ in range(60):
            answer = self.healthz() or {}
            if answer.get("http") == 200 and (answer.get("body") or {}).get("status") == "ok":  # 200 only when open
                return "gate open"
            time.sleep(1)
        raise RuntimeError(f"/healthz does not report the gate open: {answer}")

    def run(self) -> dict[str, Any]:
        only = ("run", "--rm", "migrate", "python", "-m", "es.ops.migrate_and_gate", "--migrate-only")
        actions: dict[str, Callable[[], str]] = {
            "images": self.images,
            "db": lambda: self.compose("up", "--detach", "--wait", "db"),
            "migrate-only": lambda: self.compose(*only),
            "roles": lambda: str(self.roles()),
            "es-restore": self.restore,
            "gate": lambda: self.compose("run", "--rm", "--no-deps", "migrate"),
            "api": lambda: self.compose("up", "--detach", "--no-deps", "--wait", "api"),
            "healthz": self._healthy,
        }
        result: dict[str, Any] = {"event": "drill.result", "at": self.clock.now().isoformat(), "path": None,
                                  "result": "pass", "failed": None, "reason": None}  # fmt: skip
        start = self.monotonic()
        for step in STEPS:
            began = self.monotonic()
            try:
                out = actions[step]()
            except Exception as exc:
                result.update(result="fail", failed=step, reason=f"{type(exc).__name__}: {exc}"[:300])
                break
            finally:
                self.steps[step] = round(self.monotonic() - began, 3)
            if step == "es-restore":
                found = _PATH.search(out or "")
                result["path"] = found.group(1) if found else None
        result.update(steps=dict(self.steps), seconds=round(self.monotonic() - start, 3))
        return result


def main() -> int:  # pragma: no cover - the drill VM (RB-5; M4c.10's first drill)
    from es_host import images, userstate  # noqa: PLC0415
    from es_host.deploy import CURRENT, SystemHost  # noqa: PLC0415

    if not userstate.DRILL_MARKER.exists():
        print(f"es-drill: {userstate.DRILL_MARKER} is absent: es-drill runs on the drill VM only", file=sys.stderr)
        return 2
    os.environ["ES_MODE"] = "drill"  # Compose reads it for migrate and api (compose.prod.yaml), as es-stack exports it
    host, release = SystemHost(), Path(CURRENT)
    drill = Drill(lambda *a: host.compose(release, *a, timeout=3600), lambda: host.roles("es_api", "es_worker"),
                  lambda: userstate.restore(userstate.postgres_from_env(), userstate.store_from_env()),
                  lambda: host.healthz(release), images=lambda: images.ensure(release))  # fmt: skip
    result = drill.run()
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result["result"] == "pass" else 1
