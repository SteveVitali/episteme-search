"""Work that finishes although its caller is cancelled (spec Part 06 §6.7, §6.9; Part 08 §8.6).

A turn ends early when its client leaves, when its deadline passes and when the server stops, and each of these cancels
the task that runs it. What the turn then owes (a settlement, the release of a lease or a claim, the record of a call
already billed) must not stop halfway. ``run`` gives it a task of its own; ``drain`` waits for every such task before
the pool closes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

__all__ = ["Closing"]

log = logging.getLogger(__name__)


class Closing:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()  # the loop holds its tasks weakly

    async def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """``work``'s result. A caller cancelled meanwhile stops waiting; the work goes on, and only the class of an
        error it then ends with is logged."""
        task = asyncio.get_running_loop().create_task(work, name="closing")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.add_done_callback(_unheard)
            raise

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)


def _unheard(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and (failure := task.exception()) is not None:
        log.warning("work of a cancelled request failed: %s", type(failure).__name__)
