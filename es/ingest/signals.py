"""Rights-signal parsers (spec Part 02 §2.5, Part 04 §4.10; REQ-A1-07, REQ-A2-05, REQ-A3-09, REQ-B2-09, REQ-B2-14).

Pure functions over pre-parsed inputs: header values, meta ``name``/``content`` pairs and registry evidence fields.
They import neither ``warcio`` nor ``lxml`` and read nothing from the network: no ``robots.txt``, ``tdmrep.json`` or
publisher URL is ever fetched (I-14, Q-42). Each signal keeps its channel and observation time (I-12: the time comes
from the record, never from a clock read here).

The protocol rules are ported from Episteme-r2's ``rights/RightsSignalParser.scala`` at the pinned commit (HUMAN-H21):
the token → axis map, the ``Content-Signal`` value words, most-restrictive composition per axis (deny over allow over
unspecified, each axis from its own signals only) and TDMRep's channel order (a later channel supersedes an earlier
one; one without a value never resets one). What a signal *does* to a document is this service's table (§2.5), applied
in ``es.ingest.rights``: most signals are recorded only.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from es.domain.rights import Channel, RightsClass, RightsSignal

__all__ = [
    "AI_CRAWLER_META_NAMES",
    "Axis",
    "Flag",
    "Kind",
    "RobotsDirectives",
    "axis_of",
    "compose_axes",
    "content_signal_flags",
    "content_signals",
    "header_signals",
    "meta_signals",
    "most_restrictive",
    "registry_evidence_class",
    "registry_signals",
    "robots_directives",
    "rsl_terms_flags",
    "tdm_reservation",
]


class Axis(enum.Enum):
    """A usage axis a ``Content-Signal`` or RSL token governs (ported ``PermissionAxis``)."""

    AI_TRAIN = "ai_train"
    AI_INPUT = "ai_input"
    INDEX = "index"
    CRAWL = "crawl"
    REDISTRIBUTE_VERBATIM = "redistribute_verbatim"


class Flag(enum.IntEnum):
    """A resolved axis value, ordered by restrictiveness (ported ``PermissionFlag``)."""

    UNSPECIFIED = 0
    ALLOW = 1
    DENY = 2


class Kind(enum.StrEnum):
    """The ``kind`` of a stored ``RightsSignal``: the protocol or detector that produced it."""

    CONTENT_SIGNAL = "content_signal"  # value: the raw directive list, e.g. "search=yes, ai-input=no"
    ROBOTS = "robots"  # value: one directive, "noai" or "max-snippet:50"; a named bot's as "gptbot:noai"
    TDM_RESERVATION = "tdm_reservation"  # value: "1" or "0"
    TDM_POLICY = "tdm_policy"  # value: the policy URL as declared (never fetched)
    RSL_LICENSE = "rsl_license"  # value: the License: URL as declared (never fetched, so its terms are unparsed)
    RSL_TERMS = "rsl_terms"  # value: parsed terms, "permits=[a,b] prohibits=[c]"
    LLM_POLICY = "llm_policy"  # value: the LLM-Policy value as declared
    AI_CRAWLER_GROUP = "ai_crawler_group"  # value: a user agent a robots group disallows (registry evidence)
    CCBOT_DISALLOWED = "ccbot_disallowed"  # value: yes, no or unknown (registry evidence)
    RIGHTS_CLASS = "rights_class"  # value: the registry row's explicit class
    WIRE = "wire"  # value: "<agency>:<basis>" (es.ingest.detect)
    ACCESS = "access"  # value: "<access>:<basis>" (es.ingest.detect)
    EXTRACTION_GUARD = "extraction_guard"  # value: "failed" (Part 04 §4.6's quality guard)
    ADAPTER_RIGHTS = "adapter_rights"  # value: "ai_input=allow|deny" (an adapter's rights block)
    ADAPTER_TEASER = "adapter_teaser"  # value: "teaser_only" (an adapter's teaser flag)
    PUBLISHED_PRECISION = "published_precision"  # value: "naive" (Part 04 §4.7: a zone-less date-time read as UTC)


# ---- Content-Signal and RSL tokens (ported) -------------------------------------------------------------------------

_AXIS_TOKENS: dict[str, Axis] = {
    **dict.fromkeys(("ai-train", "aitrain", "tdm", "train"), Axis.AI_TRAIN),
    **dict.fromkeys(("ai-input", "aiinput", "ai-use", "ai", "genai", "inference"), Axis.AI_INPUT),
    **dict.fromkeys(("search", "index", "indexing"), Axis.INDEX),
    **dict.fromkeys(("crawl", "crawling"), Axis.CRAWL),
    **dict.fromkeys(("redistribute", "redistribution", "verbatim"), Axis.REDISTRIBUTE_VERBATIM),
}
_ALLOW_WORDS = frozenset(("yes", "true", "allow", "allowed"))
_DENY_WORDS = frozenset(("no", "false", "deny", "denied"))


def axis_of(token: str) -> Axis | None:
    """The axis a directive token governs; an unknown token (``use``, say) maps to none and is never coerced."""
    return _AXIS_TOKENS.get(token.strip().lower())


def most_restrictive(flags: Iterable[Flag]) -> Flag:
    """Deny dominates allow dominates unspecified (REQ-A3-09)."""
    return max(flags, default=Flag.UNSPECIFIED)


def content_signal_flags(raw: str) -> list[tuple[Axis, Flag]]:
    """Parse one ``Content-Signal`` value (``k=v, k=v``) into per-axis flags; a token without an axis is dropped."""
    out: list[tuple[Axis, Flag]] = []
    for part in raw.split(","):
        key, sep, value = part.partition("=")
        if not sep:
            continue
        axis = axis_of(key)
        if axis is None:
            continue
        word = value.strip().lower()
        flag = Flag.ALLOW if word in _ALLOW_WORDS else Flag.DENY if word in _DENY_WORDS else Flag.UNSPECIFIED
        out.append((axis, flag))
    return out


_RSL_LIST = re.compile(r"(permits|prohibits)=\[([^\]]*)\]")


def rsl_terms_flags(terms: str) -> list[tuple[Axis, Flag]]:
    """Parsed RSL terms (``permits=[...] prohibits=[...]``): prohibits deny, permits allow, on the token's axis."""
    out: list[tuple[Axis, Flag]] = []
    for match in _RSL_LIST.finditer(terms):
        flag = Flag.DENY if match.group(1) == "prohibits" else Flag.ALLOW
        for token in match.group(2).split(","):
            axis = axis_of(token) if token.strip() else None
            if axis is not None:
                out.append((axis, flag))
    return out


def compose_axes(signals: Iterable[RightsSignal]) -> dict[Axis, Flag]:
    """The ported cross-protocol composition: per axis, the most restrictive of the ``Content-Signal`` values, the RSL
    terms and the TDMRep reservation (resolved meta over header first; a reservation is a deny on ``ai_train`` only).
    Named AI-crawler groups, ``LLM-Policy`` and ``use=`` map to no axis. Each axis is composed from its own signals:
    ``ai_input`` is never derived from ``ai_train``. Which axes then act on a document is §2.5's table
    (``es.ingest.rights``); this composition is what the record shows."""
    pairs: list[tuple[Axis, Flag]] = []
    tdm: dict[Channel, bool] = {}
    for s in signals:
        if s.kind == Kind.CONTENT_SIGNAL:
            pairs += content_signal_flags(s.value)
        elif s.kind == Kind.RSL_TERMS:
            pairs += rsl_terms_flags(s.value)
        elif (
            s.kind == Kind.TDM_RESERVATION
            and s.channel in (Channel.HEADER, Channel.META)
            and (value := _tdm_value(s.value)) is not None
        ):
            tdm[s.channel] = tdm.get(s.channel, False) or value
    if tdm_reservation(header=tdm.get(Channel.HEADER), meta=tdm.get(Channel.META)):
        pairs.append((Axis.AI_TRAIN, Flag.DENY))
    return {axis: most_restrictive(f for a, f in pairs if a is axis) for axis in Axis}


# ---- TDMRep (ported channel order) ----------------------------------------------------------------------------------


def tdm_reservation(*, header: bool | None = None, meta: bool | None = None) -> bool | None:
    """TDMRep's own order over the channels this service reads (§4.10: "meta, then header"): the meta tag supersedes
    the header; a channel without a value never resets one. The ``tdmrep.json`` channel is never read (Q-42)."""
    return meta if meta is not None else header


def _tdm_value(raw: str) -> bool | None:
    word = raw.strip()
    return True if word == "1" else False if word == "0" else None


# ---- robots directives ----------------------------------------------------------------------------------------------

# The directives §2.5 and §4.10 name: noai denies AI input; nosnippet and max-snippet feed blurb_max_chars (M0.6);
# the rest are recorded only.
_ROBOTS_TOKENS = frozenset(("noai", "noimageai", "noindex", "noarchive", "nosnippet"))
_MAX_SNIPPET = re.compile(r"max-snippet\s*:\s*(-?\d+)")
# An X-Robots-Tag value may target one crawler: "<user-agent>: <directives>". These directives carry a colon of their
# own and are never a user agent.
_BOT_PREFIX = re.compile(r"\s*([a-z0-9._-]+)\s*:(.*)", re.DOTALL)
_COLON_DIRECTIVES = frozenset(("max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"))

# A meta element named for a crawler, whose content is read as robots directives ("named-bot meta", §2.5). The names
# are robots user-agent tokens: "robots" itself, any token ending in "bot", and the AI crawlers without that ending that
# the registry's robots evidence names (docs/research/data/us-outlets.csv, ai_crawlers_disallowed).
AI_CRAWLER_META_NAMES = frozenset(
    (
        "anthropic-ai",
        "applebot-extended",
        "chatgpt-user",
        "claude-searchbot",
        "claude-user",
        "claude-web",
        "cohere-ai",
        "google-extended",
        "meta-externalagent",
        "perplexity-user",
    )
)


def _is_robots_meta_name(name: str) -> bool:
    n = name.strip().lower()
    return n == "robots" or n.endswith("bot") or n in AI_CRAWLER_META_NAMES


@dataclass(frozen=True, slots=True)
class RobotsDirectives:
    """The directives of one meta robots, named-bot meta or ``X-Robots-Tag`` value. ``bot`` is the user agent a
    named-bot meta or a prefixed ``X-Robots-Tag`` targets (None: every crawler)."""

    bot: str | None
    tokens: tuple[str, ...]
    max_snippet: int | None


def robots_directives(value: str, *, bot: str | None = None) -> RobotsDirectives:
    """Parse a robots directive list. An ``X-Robots-Tag`` value may start with ``<bot>:``; a directive is matched as a
    whole token, case-insensitively, so ``noai`` never matches inside ``noaitest``."""
    text = value.strip().lower()
    prefixed = _BOT_PREFIX.match(text)
    if bot is None and prefixed and prefixed.group(1) not in _COLON_DIRECTIVES:
        bot, text = prefixed.group(1), prefixed.group(2)
    snippet = _MAX_SNIPPET.search(text)
    tokens = tuple(t for t in re.split(r"[\s,]+", _MAX_SNIPPET.sub(" ", text)) if t in _ROBOTS_TOKENS)
    return RobotsDirectives(bot, tokens, int(snippet.group(1)) if snippet else None)


def _robots_signals(directives: RobotsDirectives, channel: Channel, at: datetime) -> list[RightsSignal]:
    prefix = f"{directives.bot}:" if directives.bot else ""
    out = [RightsSignal(Kind.ROBOTS, prefix + token, channel, at) for token in directives.tokens]
    if directives.max_snippet is not None:
        out.append(RightsSignal(Kind.ROBOTS, f"{prefix}max-snippet:{directives.max_snippet}", channel, at))
    return out


# ---- page and header readers ----------------------------------------------------------------------------------------


def content_signals(values: Iterable[str], channel: Channel, at: datetime) -> list[RightsSignal]:
    """One ``Content-Signal`` signal per non-empty value, kept raw (stripped)."""
    return [RightsSignal(Kind.CONTENT_SIGNAL, v.strip(), channel, at) for v in values if v.strip()]


def header_signals(headers: Sequence[tuple[str, str]], at: datetime) -> list[RightsSignal]:
    """The rights signals of an HTTP response's headers (name, value pairs, as the WARC record preserved them)."""
    out: list[RightsSignal] = []
    for name, value in headers:
        key = name.strip().lower()
        if key == "content-signal":
            out += content_signals([value], Channel.HEADER, at)
        elif key == "x-robots-tag":
            out += _robots_signals(robots_directives(value), Channel.HEADER, at)
        elif key == "tdm-reservation" and _tdm_value(value) is not None:
            out.append(RightsSignal(Kind.TDM_RESERVATION, value.strip(), Channel.HEADER, at))
        elif key == "tdm-policy" and value.strip():
            out.append(RightsSignal(Kind.TDM_POLICY, value.strip(), Channel.HEADER, at))
        elif key == "llm-policy" and value.strip():
            out.append(RightsSignal(Kind.LLM_POLICY, value.strip(), Channel.HEADER, at))
    return out


def meta_signals(metas: Sequence[tuple[str, str]], at: datetime) -> list[RightsSignal]:
    """The rights signals of a page's ``<meta name content>`` pairs (the head parser of M0.6 supplies them)."""
    out: list[RightsSignal] = []
    for name, content in metas:
        key = name.strip().lower()
        if key == "content-signal":
            out += content_signals([content], Channel.META, at)
        elif key == "tdm-reservation" and _tdm_value(content) is not None:
            out.append(RightsSignal(Kind.TDM_RESERVATION, content.strip(), Channel.META, at))
        elif key == "tdm-policy" and content.strip():
            out.append(RightsSignal(Kind.TDM_POLICY, content.strip(), Channel.META, at))
        elif key == "llm-policy" and content.strip():
            out.append(RightsSignal(Kind.LLM_POLICY, content.strip(), Channel.META, at))
        elif _is_robots_meta_name(key):
            bot = None if key == "robots" else key
            out += _robots_signals(robots_directives(content, bot=bot), Channel.META, at)
    return out


# ---- registry evidence ----------------------------------------------------------------------------------------------

# The registry file joins several robots.txt Content-Signal lines of one host with " / " (us-outlets.csv).
_LINE_SEPARATOR = " / "


def registry_signals(
    *,
    rights_class: RightsClass,
    ccbot_disallowed: str | None,
    ai_crawlers_disallowed: Sequence[str],
    content_signal: str | None,
    rsl_license: str | None,
    at: datetime,
) -> list[RightsSignal]:
    """The signals a registry row carries, read once from robots evidence into the registry (§2.5 "Registry evidence";
    REQ-A2-05). ``at`` is the row's ``robots_checked_at`` (or, for a row whose robots file was never read, the time
    the registry version was loaded)."""
    out = [RightsSignal(Kind.RIGHTS_CLASS, rights_class.value, Channel.REGISTRY, at)]
    if ccbot_disallowed:
        out.append(RightsSignal(Kind.CCBOT_DISALLOWED, ccbot_disallowed, Channel.REGISTRY, at))
    out += [RightsSignal(Kind.AI_CRAWLER_GROUP, ua, Channel.REGISTRY, at) for ua in ai_crawlers_disallowed if ua]
    if content_signal:
        out += content_signals(content_signal.split(_LINE_SEPARATOR), Channel.REGISTRY, at)
    if rsl_license:
        out.append(RightsSignal(Kind.RSL_LICENSE, rsl_license.strip(), Channel.REGISTRY, at))
    return out


def registry_evidence_class(content_signal: str | None, rsl_license: str | None) -> RightsClass:
    """The class robots evidence alone gives a row (REQ-A2-05): an explicit ``ai-input=no`` (most restrictive across
    conflicting ``Content-Signal`` lines), an RSL prohibition, or an RSL license whose terms were not parsed makes it
    ``metadata_only``; named AI-crawler groups and everything else are recorded only. No RSL file is ever fetched, so a
    declared ``License:`` URL is always unparsed."""
    flags: list[tuple[Axis, Flag]] = []
    for line in (content_signal or "").split(_LINE_SEPARATOR):
        flags += content_signal_flags(line)
    ai_input = most_restrictive(f for a, f in flags if a is Axis.AI_INPUT)
    if ai_input is Flag.DENY or (rsl_license or "").strip():
        return RightsClass.METADATA_ONLY
    return RightsClass.LLM_INPUT_OK
