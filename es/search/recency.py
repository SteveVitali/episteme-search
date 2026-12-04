"""The recency multiplier (spec Part 05 §5.6.4; REQ-C2-14).

``m(age) = floor + (1 - floor) · 2^(-age / half_life)``, with ``search.recency.recency_floor`` (0.75) and
``search.recency.recency_half_life_h`` (72 h): 1.0 at age 0, 0.875 at 3 days, about 0.80 at 7 days, about 0.75 at 30.

- **Age** is ``max(0, ingested_through - published_at)``, with ``ingested_through`` read in the request's snapshot, so
  the order does not depend on the wall clock. If ``ingested_through`` is absent, m is 1 (O1).
- **Off** (m = 1) when the caller sets a date bound, with ``sort=newest``, and for similar documents.
- It multiplies; it never filters, adds or relaxes. The values are assumed until M1.9 tunes them (Part 10 §10.9).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from es.config.search import RecencySettings

__all__ = ["Recency"]


@dataclass(frozen=True, slots=True)
class Recency:
    """One request's multiplier: the settings, ``ingested_through`` read in its snapshot, and whether it is off."""

    settings: RecencySettings
    ingested_through: datetime | None
    off: bool = False

    @classmethod
    def for_request(
        cls,
        settings: RecencySettings,
        ingested_through: datetime | None,
        *,
        date_bound: bool,
        sort_newest: bool,
        similar: bool = False,
    ) -> Recency:
        return cls(settings, ingested_through, date_bound or sort_newest or similar)

    def m(self, published_at: datetime) -> float:
        if self.off or self.ingested_through is None:
            return 1.0
        age_h = max(0.0, (self.ingested_through - published_at).total_seconds()) / 3600.0
        floor = self.settings.recency_floor
        return floor + (1.0 - floor) * math.exp2(-age_h / self.settings.recency_half_life_h)
