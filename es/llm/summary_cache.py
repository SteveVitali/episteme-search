"""What the summary cache is valid for now, and its nightly sweep (spec Part 06 §6.8 "Validity", §6.5 "Versioning"; Part
03 §3.8.1; Part 02 §2.3; REQ-C4-15, REQ-B2-05).

``InForce`` reads the versions of a valid summary at each request: the configured model, the prompt version every call
uses, and the ``guard`` row of ``pipeline_versions`` for the k that ``policy_config`` holds. So ``es-admin policy set
verbatim_guard_k`` invalidates every summary with its own commit, without a restart. The API's reads use ``read``, which
writes nothing: before the guard's row exists, no summary is valid. Whoever generates or sweeps uses ``register``, which
writes a missing row.

``summary_sweep`` deletes what is not valid any more. It calls no model and generates nothing. The worker imports this
module, so it never imports the Claude SDK.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import psycopg

from es.config.llm import load_llm
from es.db import summaries
from es.db.summaries import SummaryVersions
from es.db.versions import ensure_version, find_version
from es.guard import GUARD_COMPONENT, K, guard_version_string
from es.llm.system_prompt import PROMPT_VERSION

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["InForce", "guard_k", "summary_sweep"]

log = logging.getLogger("es.worker")

_GUARD_K = "SELECT value FROM policy_config WHERE key = 'verbatim_guard_k'"


async def guard_k(conn: psycopg.AsyncConnection[Any]) -> int:
    """The guard's k in force. An absent or malformed k reads as the seed, as no change of it is valid without a ruling
    (Part 02 §2.3)."""
    row = await (await conn.execute(_GUARD_K)).fetchone()
    k = row[0] if row is not None else K
    return k if isinstance(k, int) and not isinstance(k, bool) and k >= 1 else K


@dataclass(frozen=True, slots=True)
class InForce:
    """The versions a summary needs to be valid, read from the database that holds it."""

    model: str = field(default_factory=lambda: load_llm().model)
    prompt_version: int = PROMPT_VERSION

    async def read(self, conn: psycopg.AsyncConnection[Any]) -> SummaryVersions | None:
        found = await find_version(conn, GUARD_COMPONENT, guard_version_string(await guard_k(conn)))
        return None if found is None else SummaryVersions(self.model, self.prompt_version, found)

    async def register(self, conn: psycopg.AsyncConnection[Any], k: int) -> SummaryVersions:
        """The versions of a summary that passed the guard at ``k``."""
        guard = await ensure_version(conn, GUARD_COMPONENT, guard_version_string(k))
        return SummaryVersions(self.model, self.prompt_version, guard)


async def summary_sweep(job: JobContext) -> None:
    """``summary_sweep``: one fenced step."""
    in_force = InForce()
    async with job.step() as step:
        deleted = await summaries.sweep(step.conn, await in_force.register(step.conn, await guard_k(step.conn)))
        await step.finish()
    log.info("summary_sweep: %d stale summaries deleted", deleted)
