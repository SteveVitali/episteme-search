"""P3: rights resolution (spec Part 02 §2.5, §2.6, Part 04 §4.10; REQ-A2-03, REQ-A2-09, REQ-A3-09, REQ-B2-07,
REQ-B2-09, REQ-B2-12, REQ-B2-13, REQ-C1-09, REQ-C3-13).

A document's rights record is a pure function of its outlet row at a registry version, the rules version
(``rights_vid``), the raw signals with their channels and times, and the active suppressions that cover it. Nothing here
reads a clock, the database or the network, so a stored record can be replayed (``replay``).

The rules (§2.5 "Composition"):

- any deny wins; the stored basis is the first of ``suppression``, ``operator``, ``adapter_rights``, ``outlet``,
  ``page_signal``; no deny is ``allow``/``default``;
- the teaser class and ``ai_input`` are independent; the stored teaser reason is the first of §2.6's order;
- the index axis (``Content-Signal`` ``search=no`` or ``index=no`` on the registry row, the page or a header) is a
  not-ingested decision, not a column;
- over several captures the result is the most restrictive (``merge``), so it does not depend on capture order, and
  nothing loosens automatically. A lift or an audited operator command calls ``resolve`` afresh instead (M1.3, M1.7b).

Everything else (TDMRep, ``ai-train``, ``use=``, ``noimageai``, ``noindex``, ``noarchive``, AI-crawler groups,
``LLM-Policy``) is recorded only: it is kept in ``rights_signals`` and changes no axis (REQ-B2-09, REQ-B2-14).
Embedding is a search use: nothing here stops a denied document from being embedded or reranked (I-4).
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from es.domain.rights import (
    AiInput,
    AiInputBasis,
    Channel,
    ContentClass,
    RightsBlock,
    RightsClass,
    RightsSignal,
    SuppressionEffect,
    TeaserReason,
)
from es.ingest.signals import (
    Axis,
    Flag,
    Kind,
    content_signal_flags,
    most_restrictive,
    rsl_terms_flags,
)

__all__ = [
    "BASIS_ORDER",
    "RIGHTS_COMPONENT",
    "RIGHTS_VERSION",
    "TEASER_REASON_ORDER",
    "ActiveSuppression",
    "Evidence",
    "IngestDecision",
    "OutletRights",
    "RightsRecord",
    "adapter_signals",
    "index_optout",
    "merge",
    "page_index_optout",
    "record_from_columns",
    "replay",
    "resolve",
    "signals_from_json",
    "signals_to_json",
]

# The rules version: ``pipeline_versions`` component and version of these rules (``documents.rights_vid``). A change to
# what any signal does is a new version (§11.11's note on metered false positives).
RIGHTS_COMPONENT = "rights"
RIGHTS_VERSION = "rights/1"

# §2.5: when several denials apply, the stored basis is the first of these.
BASIS_ORDER: tuple[AiInputBasis, ...] = (
    AiInputBasis.SUPPRESSION,
    AiInputBasis.OPERATOR,
    AiInputBasis.ADAPTER_RIGHTS,
    AiInputBasis.OUTLET,
    AiInputBasis.PAGE_SIGNAL,
)
# §2.6: when several teaser reasons apply, the stored reason is the first of these.
TEASER_REASON_ORDER: tuple[TeaserReason, ...] = (
    TeaserReason.WIRE,
    TeaserReason.PAYWALL,
    TeaserReason.METERED,
    TeaserReason.REGISTRATION,
    TeaserReason.EXTRACTION,
    TeaserReason.ADAPTER,
)
_ACCESS_REASON = {
    "hard": TeaserReason.PAYWALL,
    "metered": TeaserReason.METERED,
    "registration": TeaserReason.REGISTRATION,
}


class IngestDecision(enum.StrEnum):
    """Whether the capture may be stored. ``not_ingested`` reasons, in admission's order (Part 04 §4.5)."""

    ADMIT = "admit"
    CRAWL_BLOCKED = "crawl_blocked"  # the outlet blocks Common Crawl's crawler (registry evidence or a request)
    SUPPRESSED = "suppressed"  # an active `remove` suppression covers it
    SIGNAL_OPTOUT = "signal_optout"  # Content-Signal search=no or index=no


@dataclass(frozen=True, slots=True)
class OutletRights:
    """The outlet row the resolver reads: its registry version, its class and flags, and the registry evidence
    (channel ``registry``) it carries. Built by ``es.registry.data.Row.outlet_rights`` from a registry file, or from
    the stored ``outlets`` row, whose flags an audited command may have set."""

    domain: str
    registry_version: int
    rights_class: RightsClass | None  # None: unclassified, which resolves as metadata_only (fail closed)
    in_scope: bool
    crawl_blocked: bool
    summary_disabled: bool
    blurb_off: bool
    signals: tuple[RightsSignal, ...] = ()


@dataclass(frozen=True, slots=True)
class ActiveSuppression:
    """An active suppression already matched to this document (scope matching is M1.7a's read predicate)."""

    effect: SuppressionEffect
    suppression_id: str


@dataclass(frozen=True, slots=True)
class Evidence:
    """What decided one axis: the deciding raw signal (signal, channel, time), or, for a flag or a suppression that is
    not a raw signal, a note naming it."""

    axis: str  # "ai_input", "content_class" or "ingest"
    basis: str
    signal: RightsSignal | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class RightsRecord:
    """The rights columns of ``documents`` (§2.5), the ingest decision and the deciding evidence."""

    content_class: ContentClass
    teaser_reason: TeaserReason | None
    ai_input: AiInput
    ai_input_basis: AiInputBasis
    blurb_allowed: bool
    blurb_max_chars: int | None
    rights_signals: tuple[RightsSignal, ...]
    registry_version: int
    rights_vid: int
    ingest: IngestDecision = IngestDecision.ADMIT
    evidence: tuple[Evidence, ...] = field(default=())

    def columns(self) -> dict[str, Any]:
        """The ``documents`` columns this record sets, in 0001's names (``rights_signals`` as JSON)."""
        return {
            "content_class": self.content_class.value,
            "teaser_reason": self.teaser_reason.value if self.teaser_reason else None,
            "ai_input": self.ai_input.value,
            "ai_input_basis": self.ai_input_basis.value,
            "blurb_allowed": self.blurb_allowed,
            "blurb_max_chars": self.blurb_max_chars,
            "rights_signals": signals_to_json(self.rights_signals, self.evidence),
            "registry_version": self.registry_version,
            "rights_vid": self.rights_vid,
        }


def _sort_key(s: RightsSignal) -> tuple[datetime, str, str, str]:
    return (s.observed_at, s.channel.value, s.kind, s.value)


def _first(signals: Iterable[RightsSignal]) -> RightsSignal | None:
    return min(signals, key=_sort_key, default=None)


def adapter_signals(block: RightsBlock | None) -> list[RightsSignal]:
    """An adapter's rights block as stored evidence (channel ``adapter``), so a replay sees it (REQ-B2-41)."""
    if block is None:
        return []
    out = [RightsSignal(Kind.ADAPTER_RIGHTS, f"ai_input={block.ai_input.value}", Channel.ADAPTER, block.observed_at)]
    if block.teaser_only:
        out.append(RightsSignal(Kind.ADAPTER_TEASER, "teaser_only", Channel.ADAPTER, block.observed_at))
    return out


def _axis_flags(signal: RightsSignal) -> list[tuple[Axis, Flag]]:
    if signal.kind == Kind.CONTENT_SIGNAL:
        return content_signal_flags(signal.value)
    if signal.kind == Kind.RSL_TERMS:
        return rsl_terms_flags(signal.value)
    return []


def _denies(signal: RightsSignal, axis: Axis) -> bool:
    return most_restrictive(f for a, f in _axis_flags(signal) if a is axis) is Flag.DENY


def _is_noai(signal: RightsSignal) -> bool:
    """A stored robots directive is ``noai`` or ``<bot>:noai`` (``es.ingest.signals``)."""
    return signal.kind == Kind.ROBOTS and signal.value.rpartition(":")[2] == "noai"


def _page_denials(signals: Sequence[RightsSignal]) -> list[RightsSignal]:
    """Over the capture's own (non-registry) signals, §2.5's page rows: ``noai`` (meta robots, a named-bot meta,
    ``X-Robots-Tag``); ``Content-Signal`` with an AI-input token = ``no`` (page or header); an RSL prohibition of AI
    input (REQ-A1-07). Per axis, most restrictive over the page's signals: one ``ai-input=no`` among several
    values denies."""
    return [s for s in signals if _is_noai(s) or _denies(s, Axis.AI_INPUT)]


def _teaser(signals: Sequence[RightsSignal]) -> tuple[TeaserReason | None, RightsSignal | None]:
    found: dict[TeaserReason, list[RightsSignal]] = {}
    for s in signals:
        reason: TeaserReason | None = None
        if s.kind == Kind.WIRE:
            reason = TeaserReason.WIRE
        elif s.kind == Kind.ACCESS:
            reason = _ACCESS_REASON.get(s.value.partition(":")[0])
        elif s.kind == Kind.EXTRACTION_GUARD:
            reason = TeaserReason.EXTRACTION
        elif s.kind == Kind.ADAPTER_TEASER:
            reason = TeaserReason.ADAPTER
        if reason is not None:
            found.setdefault(reason, []).append(s)
    for reason in TEASER_REASON_ORDER:
        if reason in found:
            return reason, _first(found[reason])
    return None, None


def _check_snippet(blurb_max_chars: int | None) -> None:
    if blurb_max_chars is not None and blurb_max_chars < 0:
        raise ValueError(f"blurb_max_chars is 0, a positive length or None (max-snippet:-1 is None): {blurb_max_chars}")


def _index_optouts(outlet: OutletRights, own: Sequence[RightsSignal]) -> list[RightsSignal]:
    return [s for s in (*outlet.signals, *own) if _denies(s, Axis.INDEX)]


def page_index_optout(signals: Sequence[RightsSignal]) -> RightsSignal | None:
    """The first of the capture's own signals (registry ones left out) denying the index axis, or None: what the batch
    reads before its rights lock to know whether it may write a ``signal_optout`` row (M1.7b)."""
    return _first(s for s in signals if s.channel is not Channel.REGISTRY and _denies(s, Axis.INDEX))


def index_optout(outlet: OutletRights, signals: Sequence[RightsSignal]) -> RightsSignal | None:
    """The first ``Content-Signal`` (or RSL term) denying the index axis (``search=no``, ``index=no``) on the outlet row
    or among the capture's own signals, or None. Admission's check 6 (Part 04 §4.5) and the resolver's
    ``signal_optout`` read the same rule."""
    own = [s for s in signals if s.channel is not Channel.REGISTRY]
    return _first(_index_optouts(outlet, own))


def resolve(
    outlet: OutletRights,
    signals: Sequence[RightsSignal],
    *,
    rights_vid: int,
    suppressions: Sequence[ActiveSuppression] = (),
    blurb_max_chars: int | None = None,
) -> RightsRecord:
    """Resolve one capture. ``signals`` are the page, header, detector and adapter signals; any registry-channel signal
    among them is ignored in favour of ``outlet.signals`` (the row at its registry version is the authority).
    ``blurb_max_chars`` is the snippet value M0.6 derives from ``nosnippet``/``max-snippet`` (Q-22), passed through:
    0 for ``nosnippet``, N for ``max-snippet:N``, None for ``max-snippet:-1`` or no directive (§2.3); never negative."""
    _check_snippet(blurb_max_chars)
    own = tuple(s for s in signals if s.channel is not Channel.REGISTRY)
    registry = outlet.signals
    evidence: list[Evidence] = []

    # ai_input: collect every deny with its basis, then keep the first basis of §2.5's order.
    denials: dict[AiInputBasis, Evidence] = {}
    ai_off = [x for x in suppressions if x.effect is SuppressionEffect.AI_OFF]
    if ai_off:
        first = min(ai_off, key=lambda x: x.suppression_id)
        denials[AiInputBasis.SUPPRESSION] = Evidence(
            "ai_input", "suppression", note=f"ai_off suppression {first.suppression_id}"
        )
    if outlet.summary_disabled:
        denials[AiInputBasis.OPERATOR] = Evidence("ai_input", "operator", note="outlet summary_disabled")
    adapter = [s for s in own if s.kind == Kind.ADAPTER_RIGHTS and s.value == "ai_input=deny"]
    if adapter:
        denials[AiInputBasis.ADAPTER_RIGHTS] = Evidence("ai_input", "adapter_rights", _first(adapter))
    if outlet.rights_class is None:
        denials[AiInputBasis.OUTLET] = Evidence("ai_input", "outlet", note="outlet unclassified")
    elif outlet.rights_class is RightsClass.METADATA_ONLY:
        cls = [s for s in registry if s.kind == Kind.RIGHTS_CLASS]
        denials[AiInputBasis.OUTLET] = Evidence(
            "ai_input", "outlet", _first(cls), None if cls else "outlet rights_class metadata_only"
        )
    elif outlet.crawl_blocked:
        ccbot = [s for s in registry if s.kind == Kind.CCBOT_DISALLOWED and s.value == "yes"]
        denials[AiInputBasis.OUTLET] = Evidence(
            "ai_input", "outlet", _first(ccbot), None if ccbot else "outlet crawl_blocked"
        )
    page = _page_denials(own)
    if page:
        denials[AiInputBasis.PAGE_SIGNAL] = Evidence("ai_input", "page_signal", _first(page))
    basis = next((b for b in BASIS_ORDER if b in denials), AiInputBasis.DEFAULT)
    ai_input = AiInput.ALLOW if basis is AiInputBasis.DEFAULT else AiInput.DENY
    if basis is not AiInputBasis.DEFAULT:
        evidence.append(denials[basis])

    # content class: independent of ai_input.
    reason, reason_signal = _teaser(own)
    if reason is not None:
        evidence.append(Evidence("content_class", reason.value, reason_signal))

    # the index axis and the other not-ingested decisions.
    ingest = IngestDecision.ADMIT
    optout = _index_optouts(outlet, own)
    if outlet.crawl_blocked:
        ingest = IngestDecision.CRAWL_BLOCKED
        ccbot = [s for s in registry if s.kind == Kind.CCBOT_DISALLOWED and s.value == "yes"]
        evidence.append(Evidence("ingest", ingest.value, _first(ccbot), None if ccbot else "outlet crawl_blocked"))
    elif any(x.effect is SuppressionEffect.REMOVE for x in suppressions):
        ingest = IngestDecision.SUPPRESSED
        first_remove = min(
            (x for x in suppressions if x.effect is SuppressionEffect.REMOVE), key=lambda x: x.suppression_id
        )
        evidence.append(Evidence("ingest", ingest.value, note=f"remove suppression {first_remove.suppression_id}"))
    elif optout:
        ingest = IngestDecision.SIGNAL_OPTOUT
        evidence.append(Evidence("ingest", ingest.value, _first(optout)))

    return RightsRecord(
        content_class=ContentClass.TEASER_ONLY if reason else ContentClass.FULLTEXT,
        teaser_reason=reason,
        ai_input=ai_input,
        ai_input_basis=basis,
        blurb_allowed=not any(x.effect is SuppressionEffect.BLURB_OFF for x in suppressions),
        blurb_max_chars=blurb_max_chars,
        rights_signals=tuple(sorted({*registry, *own}, key=_sort_key)),
        registry_version=outlet.registry_version,
        rights_vid=rights_vid,
        ingest=ingest,
        evidence=tuple(evidence),
    )


def _min_snippet(a: int | None, b: int | None) -> int | None:
    """The smaller limit; None sets no limit."""
    values = [v for v in (a, b) if v is not None]
    return min(values) if values else None


def _merged_signals(a: RightsRecord, b: RightsRecord) -> tuple[RightsSignal, ...]:
    """Every page, header, detector and adapter signal of both; the registry evidence of the newer registry version
    only, since it is re-derived from that version's row (a replay at it reproduces the record)."""
    version = max(a.registry_version, b.registry_version)
    out: set[RightsSignal] = set()
    for record in (a, b):
        keep_registry = record.registry_version == version
        out |= {s for s in record.rights_signals if keep_registry or s.channel is not Channel.REGISTRY}
    return tuple(sorted(out, key=_sort_key))


def _evidence_key(e: Evidence) -> tuple[int, tuple[Any, ...], str]:
    return (0, _sort_key(e.signal), "") if e.signal is not None else (1, (), e.note or "")


def merge(stored: RightsRecord, new: RightsRecord) -> RightsRecord:
    """The most restrictive of two resolutions of one document (§2.5 "every capture is resolved"): deny over allow
    (basis by §2.5's order), teaser over full text (reason by §2.6's order), no blurb over a blurb, the smaller snippet,
    the union of the signals (registry evidence: the newer version's). Commutative and associative, so the result
    does not depend on capture order; it never loosens ``stored``."""
    ai_input = AiInput.DENY if AiInput.DENY in (stored.ai_input, new.ai_input) else AiInput.ALLOW
    if ai_input is AiInput.DENY:
        bases = {r.ai_input_basis for r in (stored, new) if r.ai_input is AiInput.DENY}
        basis = next(b for b in BASIS_ORDER if b in bases)
    else:
        basis = AiInputBasis.DEFAULT
    reasons = {r.teaser_reason for r in (stored, new) if r.teaser_reason is not None}
    reason = next((r for r in TEASER_REASON_ORDER if r in reasons), None)
    ingests = [r.ingest for r in (stored, new) if r.ingest is not IngestDecision.ADMIT]
    ingest = min(ingests, key=list(IngestDecision).index, default=IngestDecision.ADMIT)
    signals = _merged_signals(stored, new)
    # Keep one evidence item per decided axis: the first (by signal order) of either side's evidence for the chosen
    # value whose signal is still in the merged signals, so the stored ``decides`` mark always lands on a stored signal
    # and the choice does not depend on which side is ``stored``. Old registry evidence dropped by ``_merged_signals``
    # gives way to the newer version's.
    kept = set(signals)
    evidence: list[Evidence] = []
    for axis, chosen in (
        ("ai_input", None if basis is AiInputBasis.DEFAULT else basis.value),
        ("content_class", reason.value if reason else None),
        ("ingest", None if ingest is IngestDecision.ADMIT else ingest.value),
    ):
        if chosen is None:
            continue
        candidates = {e for r in (stored, new) for e in r.evidence if e.axis == axis and e.basis == chosen}
        surviving = {e for e in candidates if e.signal is None or e.signal in kept}
        evidence += sorted(surviving or candidates, key=_evidence_key)[:1]
    return RightsRecord(
        content_class=ContentClass.TEASER_ONLY if reason else ContentClass.FULLTEXT,
        teaser_reason=reason,
        ai_input=ai_input,
        ai_input_basis=basis,
        blurb_allowed=stored.blurb_allowed and new.blurb_allowed,
        blurb_max_chars=_min_snippet(stored.blurb_max_chars, new.blurb_max_chars),
        rights_signals=signals,
        registry_version=max(stored.registry_version, new.registry_version),
        rights_vid=max(stored.rights_vid, new.rights_vid),
        ingest=ingest,
        evidence=tuple(evidence),
    )


def replay(
    outlet: OutletRights,
    stored_signals: Sequence[RightsSignal],
    *,
    rights_vid: int,
    suppressions: Sequence[ActiveSuppression] = (),
    blurb_max_chars: int | None = None,
) -> RightsRecord:
    """Re-run the resolution of a stored document from its stored signals and its outlet row at the stored registry
    version (REQ-A2-09). The registry-channel signals are re-derived from that row, not read back."""
    return resolve(
        outlet, stored_signals, rights_vid=rights_vid, suppressions=suppressions, blurb_max_chars=blurb_max_chars
    )


# ---- rights_signals as stored ---------------------------------------------------------------------------------------


def _iso(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def signals_to_json(signals: Sequence[RightsSignal], evidence: Sequence[Evidence] = ()) -> list[dict[str, Any]]:
    """``documents.rights_signals``: a list (empty when there is none), one object per raw signal with its kind,
    value, channel and observation time; a signal that decided an axis lists that axis under ``decides``."""
    decides: dict[RightsSignal, list[str]] = {}
    for e in evidence:
        if e.signal is not None:
            decides.setdefault(e.signal, []).append(e.axis)
    out: list[dict[str, Any]] = []
    for s in signals:
        item: dict[str, Any] = {
            "kind": s.kind,
            "value": s.value,
            "channel": s.channel.value,
            "observed_at": _iso(s.observed_at),
        }
        if s in decides:
            item["decides"] = sorted(decides[s])
        out.append(item)
    return out


def record_from_columns(columns: Mapping[str, Any]) -> RightsRecord:
    """A stored document's rights record, read back from its ``documents`` columns (the ``decides`` marks of
    ``rights_signals`` become its evidence). A null ``rights_signals`` reads as no signals."""
    items: Sequence[Mapping[str, Any]] = columns.get("rights_signals") or []
    signals = signals_from_json(items)
    basis = AiInputBasis(columns["ai_input_basis"])
    reason = TeaserReason(columns["teaser_reason"]) if columns.get("teaser_reason") else None
    evidence: list[Evidence] = []
    for signal, item in zip(signals, items, strict=True):
        for axis in item.get("decides", ()):
            label = {"ai_input": basis.value, "content_class": reason.value if reason else ""}.get(axis, "")
            evidence.append(Evidence(axis, label, signal))
    return RightsRecord(
        content_class=ContentClass(columns["content_class"]),
        teaser_reason=reason,
        ai_input=AiInput(columns["ai_input"]),
        ai_input_basis=basis,
        blurb_allowed=bool(columns["blurb_allowed"]),
        blurb_max_chars=columns.get("blurb_max_chars"),
        rights_signals=tuple(sorted(set(signals), key=_sort_key)),
        registry_version=int(columns["registry_version"]),
        rights_vid=int(columns["rights_vid"]),
        evidence=tuple(evidence),
    )


def signals_from_json(items: Sequence[Mapping[str, Any]]) -> list[RightsSignal]:
    """The inverse of ``signals_to_json`` (the ``decides`` marks are evidence, not signals, and are dropped)."""
    return [
        RightsSignal(
            str(i["kind"]),
            str(i["value"]),
            Channel(i["channel"]),
            datetime.fromisoformat(str(i["observed_at"])),
        )
        for i in items
    ]
