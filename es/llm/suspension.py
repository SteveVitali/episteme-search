"""The suspension provider behind EP-15's ``llm_features`` (spec Part 01 §1.13.2, Part 08 §8.7; ADR-045 §6).

Part 06 §6.10's suspension test is per feature (Ask suspends before summaries) and M3.4's to build. M3.2 defines the
interface EP-15 reads and its default, which answers ``available`` with no ``resumes_at``; M3.4 supplies the
implementation on ``es.api.services.ApiServices.llm_suspension``. No Anthropic client is imported here (I-3).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

__all__ = ["AlwaysAvailable", "Feature", "LlmSuspension", "Suspension"]

type Feature = Literal["ask", "summary"]


@dataclass(frozen=True)
class Suspension:
    """One feature's state: ``suspended`` with ``resumes_at``, the next reset of the budget that suspends it."""

    status: Literal["available", "suspended"]
    resumes_at: datetime | None = None


class LlmSuspension(Protocol):
    async def state(self, feature: Feature) -> Suspension: ...


class AlwaysAvailable:
    """The default until M3.4: no LLM feature is suspended."""

    async def state(self, feature: Feature) -> Suspension:
        return Suspension("available")
