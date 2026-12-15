"""The time and concurrency limits of a generation, in one place (spec Part 06 §6.7; Part 09 §9.5; REQ-C4-12,
REQ-C4-13, REQ-D1-13).

``ask_deadline_s`` comes from ``config/edge.toml``, whose loader holds its relation to the proxy's write timeout, and
``claude_slots`` from ``config/llm.toml``. The rest are §6.7's constants. A lease outlives what it guards by
``LAPSE_S``, so only a holder that died loses one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from es.config.edge import load_edge
from es.config.llm import LlmConfigError, load_llm
from es.config.quotas import Quotas, load_quotas

__all__ = ["ASK_CALL", "LAPSE_S", "SUMMARY_CALL", "CallLimits", "GenerationLimits", "load_limits"]

LAPSE_S: Final = 10.0
_ONE_PER_ACCOUNT: Final = ("ask_concurrent", "summary_concurrent")


@dataclass(frozen=True, slots=True)
class CallLimits:
    """One Claude call, its retry included, in seconds."""

    whole_s: float
    least_left_s: float  # of ``whole_s`` when a retry starts; with less there is none
    start_s: float = 10.0  # each attempt, from sending to ``message_start``
    backoff_s: tuple[float, float] = (1.0, 2.0)  # before the retry, drawn evenly


ASK_CALL: Final = CallLimits(60.0, 20.0)
SUMMARY_CALL: Final = CallLimits(30.0, 10.0)


@dataclass(frozen=True, slots=True)
class GenerationLimits:
    ask_deadline_s: float  # an Ask turn, from receipt to the last byte
    claude_slots: int
    ask: CallLimits = ASK_CALL
    summary: CallLimits = SUMMARY_CALL
    margin_s: float = 2.0  # the turn ends this long before its deadline, and its call this long before the turn
    keep_alive_s: float = 10.0  # the longest silence of a stream; §9.5 allows 15 s

    @property
    def ask_lease_s(self) -> float:
        return self.ask_deadline_s + LAPSE_S

    @property
    def summary_lease_s(self) -> float:
        """A summary may generate twice (§6.8), in one lease and one slot."""
        return 2 * self.summary.whole_s + LAPSE_S

    @property
    def slot_lease_s(self) -> float:
        return max(self.ask.whole_s + LAPSE_S, self.summary_lease_s)


def load_limits(quotas: Quotas | None = None) -> GenerationLimits:
    """The shipped limits. ``ask_concurrent`` and ``summary_concurrent`` must be 1 in every plan: an account has one
    lease row of each kind, so another value would be a setting without effect."""
    for name, plan in (quotas or load_quotas()).plans.items():
        for key in _ONE_PER_ACCOUNT:
            if plan[key] != 1:
                raise LlmConfigError(f"[plan.{name}] {key} must be 1: one lease row holds it (§6.7)")
    return GenerationLimits(float(load_edge().deadlines.ask_deadline_s), load_llm().claude_slots)
