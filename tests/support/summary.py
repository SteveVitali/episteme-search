"""What the tests of EP-05 share (M3.7), over ``tests.support.ask.AskWorld``: replies that pass and fail the gate, the
cache's rows, and requests that run at the same time. Synthetic text only (I-6)."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Sequence
from typing import Any
from uuid import UUID

import httpx2

from es.db.guard_k import guard_k
from es.db.summaries import SummaryVersions
from es.llm.summary_cache import InForce
from tests.db.jobs import connect
from tests.support.ask import AskWorld, reply
from tests.support.database import Database
from tests.support.shell import owner

__all__ = ["ACROSS", "COPY", "GOOD", "TEXT", "at_once", "post", "rows", "until", "versions_in_force"]

GOOD = reply("More boats will sail each week.", "The board agreed to it.")
TEXT = "More boats will sail each week. The board agreed to it."
# Over ``BODIES[0]``: a run of 12 words, and one of 18 over two lines of 9, each shorter than k.
COPY = reply("The Lakemont board approved 14 extra sailings a week, a spokesperson said.")
ACROSS = reply(
    "The Lakemont board approved 14 extra sailings a week,", "a spokesperson said. They begin on 3 March. Riders"
)


def rows(db: Database) -> dict[UUID, dict[str, Any]]:
    """The cache by document."""
    names = ("document_id", "state", "text", "model", "prompt_version", "guard_version", "generated_at",
             "spend_call_id", "owner_request_id", "lease_expires_at")  # fmt: skip
    found = owner(db, f"SELECT {', '.join(names).replace('state', 'state::text')} FROM summaries")  # noqa: S608 -- fixed
    return {r[0]: dict(zip(names, r, strict=True)) for r in found}


def versions_in_force(db: Database) -> SummaryVersions:
    """The versions a summary needs to be valid in ``db``, the guard's row written where it is missing."""

    async def body() -> SummaryVersions:
        async with await connect(db.dsn) as conn:
            return await InForce().register(conn, await guard_k(conn))

    return asyncio.run(body())


async def post(world: AskWorld, name: str = "d1", key: str | None = None, **headers: str) -> Any:
    """One EP-05 request on the running loop, so that several are in progress together."""
    transport = httpx2.ASGITransport(app=world.app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(transport=transport, base_url="http://testserver", timeout=60) as client:
        return await client.post(
            world.summary_path(name), headers={"Authorization": f"Bearer {key or world.key}", **headers}
        )


async def at_once[T](work: Sequence[Coroutine[Any, Any, T]]) -> list[T]:
    return await asyncio.gather(*work)


async def until(held: Any, *, within_s: float = 20.0) -> None:
    """Wait for ``held()`` to be true."""
    async with asyncio.timeout(within_s):
        while not held():
            await asyncio.sleep(0.02)
