"""The rights types of spec Part 03 §3.12 and Part 02 §2.5, in migration 0001's enum names.

Every later ticket imports these and never redefines them (M0.4 owns them; ADR-005). The enum values are 0001's
``CREATE TYPE`` labels; ``tests/unit/test_domain.py`` checks them against the migration file.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

__all__ = [
    "AiInput",
    "AiInputBasis",
    "Channel",
    "ContentClass",
    "RightsBlock",
    "RightsClass",
    "RightsSignal",
    "SuppressionBasis",
    "SuppressionEffect",
    "SuppressionScope",
    "TeaserReason",
]


class ContentClass(enum.StrEnum):
    """0001 ``content_class``."""

    FULLTEXT = "fulltext"
    TEASER_ONLY = "teaser_only"


class TeaserReason(enum.StrEnum):
    """0001 ``teaser_reason``. §2.6's order (wire, paywall, metered, registration, extraction, adapter) is
    ``TEASER_REASON_ORDER`` in ``es.ingest.rights``; this is the type's declaration order."""

    WIRE = "wire"
    PAYWALL = "paywall"
    METERED = "metered"
    REGISTRATION = "registration"
    ADAPTER = "adapter"
    EXTRACTION = "extraction"


class AiInput(enum.StrEnum):
    """0001 ``ai_input_value``."""

    ALLOW = "allow"
    DENY = "deny"


class AiInputBasis(enum.StrEnum):
    """0001 ``ai_input_basis``."""

    DEFAULT = "default"
    OUTLET = "outlet"
    PAGE_SIGNAL = "page_signal"
    ADAPTER_RIGHTS = "adapter_rights"
    SUPPRESSION = "suppression"
    OPERATOR = "operator"


class RightsClass(enum.StrEnum):
    """0001 ``rights_class`` (an outlet's)."""

    LLM_INPUT_OK = "llm_input_ok"
    METADATA_ONLY = "metadata_only"


class SuppressionScope(enum.StrEnum):
    """0001 ``supp_scope`` (M1.7b): ``document`` and ``url_key`` match by ``scope_hash``; ``host`` is the host and its
    subdomains; ``host_prefix`` a host plus a path prefix at a ``/`` boundary (Part 02 §2.8)."""

    DOCUMENT = "document"
    URL_KEY = "url_key"
    HOST = "host"
    HOST_PREFIX = "host_prefix"


class SuppressionEffect(enum.StrEnum):
    """0001 ``supp_effect``."""

    REMOVE = "remove"
    AI_OFF = "ai_off"
    BLURB_OFF = "blurb_off"


class SuppressionBasis(enum.StrEnum):
    """0001 ``supp_basis``."""

    DMCA_NOTICE = "dmca_notice"
    PUBLISHER_REQUEST = "publisher_request"
    LEGAL_ORDER = "legal_order"
    PRIVACY_REQUEST = "privacy_request"
    POLICY = "policy"
    SIGNAL_OPTOUT = "signal_optout"
    CRAWL_BLOCKED = "crawl_blocked"


class Channel(enum.StrEnum):
    """Where a raw signal was observed (§2.5: "registry, header, meta, JSON-LD, DOM, adapter")."""

    REGISTRY = "registry"
    HEADER = "header"
    META = "meta"
    JSONLD = "jsonld"
    DOM = "dom"
    ADAPTER = "adapter"


@dataclass(frozen=True, slots=True)
class RightsSignal:
    """One raw rights signal as observed: what it is (``kind``), its value as read, the channel and the observation
    time. ``kind`` names the protocol or detector (``es.ingest.signals.Kind``); ``value`` is the normalized raw value
    (a directive string, a token, a URL, a marker). Times come from the record or ``es.clock`` (I-12)."""

    kind: str
    value: str
    channel: Channel
    observed_at: datetime

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None:
            raise ValueError("RightsSignal.observed_at must be timezone-aware (UTC)")


@dataclass(frozen=True, slots=True)
class RightsBlock:
    """An adapter's per-document rights block (§3.12 ``supplied_rights``; REQ-B2-41). The two facts §2.5 reads from
    it: whether it denies AI input, and whether the adapter delivered the document teaser-only. Most restrictive of
    the block and this service's own reads wins."""

    ai_input: AiInput
    teaser_only: bool
    observed_at: datetime

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None:
            raise ValueError("RightsBlock.observed_at must be timezone-aware (UTC)")
