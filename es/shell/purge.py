"""The hourly ``purge_limits`` job (spec Part 03 §3.6.1, §3.8.1; Part 08 §8.5 "Purge"; REQ-C6-18).

``rate_limits`` rows with ``tat < now() - 23 hours`` are deleted. ``tat`` is at most 24 h past the last charge, so a row
lives at most 48 h after it, and a purged row equals a full bucket (O1). The job runs in the worker's maintenance slot,
one fenced step; it imports nothing of the API. Expired ``banned_identities`` rows (``expires_at <= now()``) are deleted
in the same step (§3.6.1's row; M4b.1): an expired ban counts for nothing already (``es.shell.accounts``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["PURGE_BANS_SQL", "PURGE_LIMITS_SQL", "purge_limits"]

PURGE_LIMITS_SQL = "DELETE FROM rate_limits WHERE tat < now() - interval '23 hours'"
PURGE_BANS_SQL = "DELETE FROM banned_identities WHERE expires_at <= now()"


async def purge_limits(job: JobContext) -> None:
    """One fenced step: the two deletes, then the job's finish, in one transaction."""
    async with job.step() as step:
        await step.conn.execute(PURGE_LIMITS_SQL)
        await step.conn.execute(PURGE_BANS_SQL)
        await step.finish()
