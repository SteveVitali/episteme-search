"""The hourly ``purge_limits`` job (spec Part 03 §3.6.1, §3.8.1; Part 08 §8.5 "Purge"; REQ-C6-18) and the 15-minute
``purge_sessions`` job (§3.6.1, §3.8.1; Part 08 §8.2 "Purged"; REQ-C6-06; M4b.2).

``rate_limits`` rows with ``tat < now() - 23 hours`` are deleted. ``tat`` is at most 24 h past the last charge, so a row
lives at most 48 h after it, and a purged row equals a full bucket (O1). The job runs in the worker's maintenance slot,
one fenced step; it imports nothing of the API. Expired ``banned_identities`` rows (``expires_at <= now()``) are deleted
in the same step (§3.6.1's row; M4b.1): an expired ban counts for nothing already (``es.shell.accounts``).

``purge_sessions`` deletes ``console_sessions`` rows that are expired or idle
(``es.shell.sessions.PURGE_SESSIONS_SQL``), which validation already refuses, so a purge changes no one's state; a
session lives at most 8 hours, then until the next run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from es.shell.sessions import PURGE_SESSIONS_SQL

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["PURGE_BANS_SQL", "PURGE_LIMITS_SQL", "PURGE_SESSIONS_SQL", "purge_limits", "purge_sessions"]

PURGE_LIMITS_SQL = "DELETE FROM rate_limits WHERE tat < now() - interval '23 hours'"
PURGE_BANS_SQL = "DELETE FROM banned_identities WHERE expires_at <= now()"


async def purge_limits(job: JobContext) -> None:
    """One fenced step: the two deletes, then the job's finish, in one transaction."""
    async with job.step() as step:
        await step.conn.execute(PURGE_LIMITS_SQL)
        await step.conn.execute(PURGE_BANS_SQL)
        await step.finish()


async def purge_sessions(job: JobContext) -> None:
    """One fenced step: the delete, then the job's finish, in one transaction."""
    async with job.step() as step:
        await step.conn.execute(PURGE_SESSIONS_SQL)
        await step.finish()
