"""Safety-record stores for tests (spec Part 03 §3.11.1; M4c.5a): a directory store that can be made to fail, and the
reads a test makes of ``ops_journal`` and of the uploaded objects."""

from __future__ import annotations

import json
from typing import Any

from es.shell.safety import DirectoryStore, SafetyStoreError
from tests.support.database import Database

__all__ = ["FlakyStore", "journal", "uploaded"]


class FlakyStore(DirectoryStore):
    """A ``DirectoryStore`` whose ``put`` fails while ``failing`` is set (the bucket unreachable)."""

    def __init__(self, root: Any, *, failing: bool = True) -> None:
        super().__init__(root)
        self.failing = failing

    async def put(self, name: str, body: bytes) -> None:
        if self.failing:
            raise SafetyStoreError("put: unreachable (test)")
        await super().put(name, body)


def journal(db: Database) -> list[tuple[str, str, Any, bool, bool]]:
    """``ops_journal`` in ``seq`` order: (op, table_name, pk, uploaded, image held)."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT op, table_name, pk, mirrored_at IS NOT NULL, row_image IS NOT NULL FROM ops_journal ORDER BY seq"
        ).fetchall()
    return [(str(r[0]), str(r[1]), r[2], bool(r[3]), bool(r[4])) for r in rows]


def uploaded(store: DirectoryStore) -> list[dict[str, Any]]:
    """The uploaded records, in name order (so ``seq`` order)."""
    import asyncio

    async def read() -> list[dict[str, Any]]:
        return [json.loads(await store.get(n)) for n in await store.list("safety/")]

    return asyncio.run(read())
