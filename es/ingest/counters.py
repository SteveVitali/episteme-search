"""The per-file ingest counters of spec Part 04 §4.13 (REQ-A1-10, REQ-C3-17).

The keys are §4.13's table, by group, and nothing else: there is no candidate counter (Q-51), and ``Counts`` refuses a
key outside the table. A file's counters are ``ingest_files.counters`` (one JSON object a file), added to inside each
batch transaction and never replaced, so a resumed file counts each record once; the same names are exported as
metrics (``es.obs.metrics``) after each batch commits, and the file's totals are logged when it ends.

The ``cost`` group measures CPU time, so two runs of one file agree on every other group and differ there.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from types import MappingProxyType

from es.obs.metrics import METRICS, MetricsRegistry

__all__ = ["COST_KEYS", "GROUPS", "KEYS", "Counts", "declare_metrics"]

GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "reading": ("captures", "payload_too_large", "parse_fail", "extract_error"),
        "pre-filter": ("allowlisted", "denylisted", "crawl_blocked", "unlisted"),
        "admission": ("not_english", "too_short", "stale", "suppressed", "index_no", "admitted"),
        "content": (
            "guard_fail",
            "teaser_wire",
            "teaser_paywall",
            "teaser_metered",
            "teaser_registration",
            "teaser_adapter",
            "teaser_extraction",
        ),
        "rights": (
            "deny_outlet",
            "deny_page_signal",
            "deny_adapter_rights",
            "deny_suppression",
            "deny_operator",
        ),
        "dedup": (
            "rung0_identical",
            "rung0_cosmetic",
            "rung0_material",
            "rung1",
            "rung2",
            "rung3",
            "common_source_overlap",
            "review_pairs",
        ),
        "cost": ("cpu_stream_ms", "cpu_filter_ms", "cpu_extract_ms", "cpu_guard_ms", "cpu_sketch_ms"),
    }
)
KEYS: tuple[str, ...] = tuple(k for keys in GROUPS.values() for k in keys)
COST_KEYS: frozenset[str] = frozenset(GROUPS["cost"])
_KEYS = frozenset(KEYS)


class Counts(Counter[str]):
    """A batch's or a file's counts under §4.13's keys only."""

    def __init__(self, values: Mapping[str, int] | Iterable[str] | None = None) -> None:
        super().__init__()
        if values is not None:
            self.add(values)

    def add(self, values: Mapping[str, int] | Iterable[str]) -> None:
        items = values.items() if isinstance(values, Mapping) else ((k, 1) for k in values)
        for key, n in items:
            if key not in _KEYS:
                raise KeyError(f"{key!r} is not a §4.13 counter")
            if n:
                self[key] += int(n)

    def as_json(self) -> dict[str, int]:
        """The non-zero counts, in §4.13's order."""
        return {k: self[k] for k in KEYS if self[k]}


def declare_metrics(registry: MetricsRegistry = METRICS) -> None:
    registry.declare_all(KEYS, "Part 04 §4.13 ingest counter (also ingest_files.counters)")


declare_metrics()
