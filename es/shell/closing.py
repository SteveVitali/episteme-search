"""Work that finishes although its caller is cancelled (spec Part 06 §6.7, §6.9; Part 08 §8.6).

A turn ends early when its client leaves, when its deadline passes and when the server stops, and each of these cancels
the task that runs it. What the turn then owes (a settlement, the release of a lease or a claim) is a database write
that must not stop halfway. ``run`` gives it a task of its own; ``drain`` waits for every such task before the pool
closes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

__all__ = ["Closing"]


class Closing:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()  # the loop holds its tasks weakly

    async def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """``work``'s result. A caller cancelled meanwhile stops waiting; the work goes on."""
        task = asyncio.get_running_loop().create_task(work, name="closing")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
