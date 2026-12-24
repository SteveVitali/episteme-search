"""Step 3 of the window ladder (spec Part 10 §10.2 "The window ladder"; RB-8; REQ-D2-09, REQ-F3-04; M4c.6, ADR-080).

RB-8 carries the ladder; this module is its arithmetic, so the operator's reading and the tabletop agree::

    1  confirm on the VM that latency, not arithmetic, degrades (Part 05 §5.12, REQ-C2-23)
    2  apply the three levers, rebuild the affected relations, re-measure
    3  if the hot set is still above 4.0 GB:
           new window_days = floor(window_days * 3.5 / hot_set_GB / 5) * 5
    4  if that is below 30: change nothing and ask the operator

``ladder_step`` is step 3 and step 4 over a post-lever reading: integers only (bytes, days), so 4.1 GB at the default
90 gives 75 exactly, never 70 by a rounding error. The trigger is REQ-D2-08's metric (``es.ops.ops_check``'s
``hot_set_bytes``) and its 4.0 GB alert (``config/ops.toml``). Nothing here changes the window: the audited
``es-admin window set`` does, after the operator reads this step (§10.1's change protocol; §3.5: it cannot be undone
once retention has run).

``python -m es.ops.window_ladder [--hot-set-gb <GB>]`` prints the step for the window in force: over the measured
hot set, or over a post-lever reading the operator gives (RB-8's step 2 re-measures after the rebuild). It runs where
``es-admin`` runs, in the ``api`` container as ``es_api`` (ADR-075 decision 6's pattern: §8.12's command table is
closed), and writes nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import psycopg

from es.config.ops import load_ops
from es.config.secrets import SecretFiles, database_conninfo
from es.config.settings import Settings
from es.ingest.admission import window_bounds
from es.ops.ops_check import hot_set_bytes

__all__ = [
    "LADDER_TARGET_BYTES", "STEP_DAYS", "WINDOW_FLOOR_DAYS", "LadderStep", "gigabytes", "ladder_step", "main",
    "read_step", "render",
]  # fmt: skip

LADDER_TARGET_BYTES = 3_500_000_000  # §10.2: "to at most 3.5 GB", 0.5 GB under the alert for the delete tail
STEP_DAYS = 5  # §10.2: the window moves in 5-day steps
WINDOW_FLOOR_DAYS = 30  # §10.2 step 4; Part 03 §3.5's range is 30 to 90


@dataclass(frozen=True)
class LadderStep:
    """``keep``: the reading is at or under the alert, the window stays; ``set``: step 3's value, for the operator's
    ``es-admin window set``; ``ask``: step 3's value is below 30 days, so nothing changes and the operator decides."""

    action: Literal["keep", "set", "ask"]
    window_days: int  # the current value
    hot_set_bytes: int
    proposed_days: int | None  # step 3's value (``set`` and ``ask``)


def ladder_step(window_days: int, hot_set_bytes: int, alert_bytes: int) -> LadderStep:
    """Step 3 and step 4 of §10.2's ladder for a post-lever reading of ``hot_set_bytes``."""
    if window_days <= 0 or hot_set_bytes < 0 or alert_bytes <= 0:
        raise ValueError("the window, the reading and the alert are positive")
    if hot_set_bytes <= alert_bytes:
        return LadderStep("keep", window_days, hot_set_bytes, None)
    proposed = window_days * LADDER_TARGET_BYTES // (hot_set_bytes * STEP_DAYS) * STEP_DAYS
    action: Literal["set", "ask"] = "ask" if proposed < WINDOW_FLOOR_DAYS else "set"
    return LadderStep(action, window_days, hot_set_bytes, proposed)


async def read_step(conn: Any, reading: int | None = None) -> LadderStep:
    """Step 3 over the window in force and the measured hot set, or ``reading`` (a post-lever value in bytes) in its
    place; one REPEATABLE READ READ ONLY transaction, so the two values are of one moment. Writes nothing."""
    hot = load_ops().hot_set
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        measured = await hot_set_bytes(conn, hot) if reading is None else reading
        bounds = await window_bounds(conn)
    return ladder_step(bounds.window // timedelta(days=1), measured, hot.alert_bytes)


def render(step: LadderStep, alert_bytes: int) -> str:
    seen = f"hot set {step.hot_set_bytes / 10**9:.2f} GB at {step.window_days} days"
    if step.action == "keep":
        return f"window ladder: {seen}, at or under the {alert_bytes / 10**9:.1f} GB alert: keep the window\n"
    if step.action == "ask":
        return f"window ladder: {seen}: step 3 gives {step.proposed_days}, below 30: change nothing, ask the operator\n"
    return (f"window ladder: {seen}: step 3 gives {step.proposed_days}; after the operator's reading: "
            f"es-admin window set {step.proposed_days} --reason <text> (not undone once retention runs)\n")  # fmt: skip


def gigabytes(text: str) -> int:
    """A reading in GB (10^9 bytes, as ``config/ops.toml`` counts them) as whole bytes."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of GB") from None
    if not value.is_finite() or value < 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of GB")
    return int(value * 10**9)


async def _run(conninfo: str, reading: int | None) -> str:
    async with await psycopg.AsyncConnection.connect(conninfo, application_name="es-window-ladder") as conn:
        return render(await read_step(conn, reading), load_ops().hot_set.alert_bytes)


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - the operator's entry; tests call the above
    parser = argparse.ArgumentParser(
        prog="python -m es.ops.window_ladder", description="RB-8: step 3 of §10.2's ladder"
    )
    parser.add_argument("--hot-set-gb", type=gigabytes, help="a post-lever reading in GB (default: measure it now)")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    conninfo = database_conninfo(settings, SecretFiles.from_settings(settings))
    sys.stdout.write(asyncio.run(_run(conninfo, args.hot_set_gb)))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
