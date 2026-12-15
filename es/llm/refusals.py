"""What a generation's end means to its caller (spec Part 06 §6.6, §6.8; REQ-C4-10, REQ-C4-11).

One pure mapping for each route, so that REST and MCP give a reason the same branch and redirect. A refusal is an
answer about the evidence (a 200); a provider failure is a problem (``unanswered``). ``stop_reason`` is read before the
gate's result, and its category never leaves ``spend_calls``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from es.api.problems import ProblemError
from es.llm.gate import Sentinel, SummaryVerdict

if TYPE_CHECKING:  # the worker's registry imports this module, and not the Claude SDK
    from es.llm.client import ClaudeCallError

__all__ = [
    "ASK_REFUSALS",
    "CITATION_GATE_FAILED",
    "DECLINED",
    "LOW_CONFIDENCE",
    "NORMATIVE",
    "NO_CONTEXT",
    "RETRY_AFTER_S",
    "TRUNCATED",
    "Refusal",
    "ask_refusal",
    "summary_refusal",
    "unanswered",
]

RETRY_AFTER_S: Final = 5  # where the provider names none
TRUNCATED: Final = frozenset({"max_tokens", "model_context_window_exceeded"})  # the reply's last line is unfinished
_REFUSED: Final = "refusal"


@dataclass(frozen=True, slots=True)
class Refusal:
    reason: str
    branch: Literal["epistemic", "policy"]
    redirect: str | None = None


NO_CONTEXT: Final = Refusal("ungrounded_no_context", "epistemic")
NORMATIVE: Final = Refusal(
    "out_of_scope_normative_arbitration",
    "policy",
    "episteme-search does not judge which side is right; see how each outlet reports it",
)
LOW_CONFIDENCE: Final = Refusal("low_confidence_partial", "epistemic")
CITATION_GATE_FAILED: Final = Refusal("citation_gate_failed", "epistemic")
DECLINED: Final = Refusal("model_declined", "policy")
ASK_REFUSALS: Final = (NO_CONTEXT, NORMATIVE, LOW_CONFIDENCE, CITATION_GATE_FAILED, DECLINED)


def ask_refusal(
    *, stop_reason: str | None, sentinel: Sentinel | None, served: int, dropped: int, broken: ClaudeCallError | None
) -> Refusal | None:
    """§6.6's row for a turn that called Claude; None for a whole answer. ``broken`` is the failure that ended the
    stream: with nothing served the turn has no answer, which is a problem and not a refusal."""
    if stop_reason == _REFUSED:
        return DECLINED
    if broken is not None:
        if not served:
            raise unanswered(broken)
        return LOW_CONFIDENCE
    if sentinel is Sentinel.NO_ANSWER:
        return NO_CONTEXT
    if sentinel is Sentinel.NORMATIVE:
        return NORMATIVE
    if not served:
        return CITATION_GATE_FAILED
    return LOW_CONFIDENCE if dropped else None


def summary_refusal(
    stop_reason: str | None, verdict: SummaryVerdict
) -> Literal["not_summarizable", "quality_gate_failed"] | None:
    """§6.8's 409 reason for a summary reply; None when its text may be stored. A reply that was cut off fails, whatever
    its whole lines say."""
    if stop_reason == _REFUSED or verdict.sentinel is Sentinel.NO_SUMMARY:
        return "not_summarizable"
    return "quality_gate_failed" if verdict.text is None or stop_reason in TRUNCATED else None


def unanswered(exc: ClaudeCallError) -> ProblemError:
    """503 ``service-unavailable`` for a provider error without an answer, with the provider's ``retry-after`` where it
    gave one in seconds."""
    named = (exc.retry_after or "").strip()
    seconds = int(named) if named.isdecimal() and named.isascii() else RETRY_AFTER_S
    return ProblemError("service-unavailable", "The service is briefly unavailable.", retry_after=seconds)
