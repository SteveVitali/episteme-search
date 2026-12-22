"""The safety-record call points of the platform shell (spec Part 03 §3.11.1; Part 08 §8.3 "Revoke", §8.11 step 1;
M4b.2 owns the call points, M4c.5a the function).

§3.11.1: "One application function writes a safety record, in the transaction of the change: it inserts the
``ops_journal`` row, uploads the record, then sets ``mirrored_at`` and clears ``row_image``." A failed upload rolls the
change back. That function, its bucket port and its ``--mirror-later`` path are M4c.5a's (Part 11 §11.2, "Decisions
that sit in an earlier seam"). Until then the shell's changes that §3.11.1 names call ``SafetyRecords.save`` at the
point the record belongs, inside their transaction, and the default ``UNWIRED`` records nothing:

- ``revoke_key`` (``es.shell.revoke``): ``op = 'revoke_key'``, the image ``key_id``, ``reason``, ``at``;
- ``delete_account`` (``es.shell.deletion``): ``op = 'delete_account'``, the image ``account_id``; then its cooldown
  ban, ``op = 'ban'``, the image the ban row (the ban has its own record).

A ``save`` that raises aborts the change it sits in: the revocation or the deletion rolls back, which is §8.4's and
§8.11's "a failed upload aborts". The call points go through ``save_record``, which turns the failure into
``SafetyRecordError`` (naming the ``op``, never the image), so the console can say what was not done (§8.3 "Revoke":
"the console action fails and says so"). M4c.5a replaces ``UNWIRED`` with the function; the call points stay.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Protocol

import psycopg

__all__ = ["UNWIRED", "SafetyRecordError", "SafetyRecords", "Unwired", "save_record"]


class SafetyRecordError(Exception):
    """A safety record could not be saved; the change it belonged to was rolled back."""

    def __init__(self, op: str) -> None:
        super().__init__(f"the {op} safety record could not be saved")
        self.op = op


class SafetyRecords(Protocol):
    """The safety-record function's call shape (§3.11.1's ``op``, ``table_name``, ``pk`` and image)."""

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Mapping[str, Any]
    ) -> None: ...


class Unwired:
    """No safety record until M4c.5a wires the function in (the call points exist; nothing is written)."""

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Mapping[str, Any]
    ) -> None:
        return None

    def __repr__(self) -> str:
        return "Unwired()"


UNWIRED: Final[SafetyRecords] = Unwired()


async def save_record(
    safety: SafetyRecords, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str,
    image: Mapping[str, Any],
) -> None:  # fmt: skip
    """``safety.save`` at a call point: any failure becomes ``SafetyRecordError``, raised inside the change's
    transaction so that the change rolls back."""
    try:
        await safety.save(conn, op=op, table_name=table_name, pk=pk, image=image)
    except Exception as exc:
        raise SafetyRecordError(op) from exc
