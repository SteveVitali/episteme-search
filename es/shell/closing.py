"""Work that finishes although its caller is cancelled (spec Part 06 §6.7, §6.9; Part 08 §8.6).

A turn ends early when its client leaves, when its deadline passes and when the server stops, and each of these cancels
the task that runs it. What the turn then owes (a settlement, the release of a lease or a claim, the record of a call
already billed) must not stop halfway. ``run`` gives it a task of its own; ``within`` also lets the caller go on after a
while, so that a slow database does not hold an answer; ``drain`` waits for every such task, and for the requests still
unwinding, before the pool closes. An error that reaches nobody is logged by its class.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from typing import Any

__all__ = ["Closing", "result_of"]

log = logging.getLogger(__name__)


class Closing:
    def __init__(self) -> None:
        self._open: set[asyncio.Future[Any]] = set()  # the loop holds its tasks weakly

    def start[T](self, work: Coroutine[Any, Any, T], *, shared: bool = False) -> asyncio.Task[T]:
        """``work`` in a task of its own. The task gets a copy of the caller's context variables; with ``shared`` it
        gets the caller's own, so that the caller reads what ``work`` sets."""
        caller = asyncio.current_task() if shared else None
        context = caller.get_context() if caller is not None else None
        task = asyncio.get_running_loop().create_task(work, name="closing", context=context)
        self._open.add(task)
        task.add_done_callback(self._open.discard)
        return task

    async def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """``work``'s result. A caller cancelled meanwhile stops waiting; the work goes on."""
        task = self.start(work)
        try:
            return await result_of(task)
        except asyncio.CancelledError:
            task.add_done_callback(_unheard)
            raise

    async def within(self, wait_s: float, work: Coroutine[Any, Any, None]) -> None:
        """Wait for ``work``, but at most ``wait_s``; the work goes on."""
        task = self.start(work)
        task.add_done_callback(_unheard)
        await asyncio.wait({task}, timeout=wait_s)

    async def stop(self, task: asyncio.Task[Any], wait_s: float | None = None) -> None:
        """Cancel ``task`` and wait until it has unwound, at most ``wait_s``; the unwinding goes on."""
        task.add_done_callback(_unheard)
        task.cancel()
        await asyncio.wait({task}, timeout=wait_s)

    @contextmanager
    def request(self) -> Iterator[None]:
        """A request in progress. The server cancels those it cuts before it closes the application, and what one owes
        may begin only as it unwinds."""
        ended = asyncio.get_running_loop().create_future()
        self._open.add(ended)
        try:
            yield
        finally:
            self._open.discard(ended)
            ended.cancel()

    async def drain(self) -> None:
        while self._open:
            await asyncio.wait(set(self._open))


async def result_of[T](task: asyncio.Task[T]) -> T:
    """``task``'s result. A caller cancelled meanwhile stops waiting, and the task goes on. ``asyncio.shield`` does that
    too, but some releases of Python 3.14 then log the task's failure with its message, which can hold a caller's
    text."""
    await asyncio.wait({task})
    return task.result()


def _unheard(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and (failure := task.exception()) is not None:
        log.warning("work that a request left behind failed: %s", type(failure).__name__)
