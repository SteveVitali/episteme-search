"""The rights-signal parsers (es.ingest.signals; M0.4 AC 6, 7, 8; REQ-A1-07, REQ-A2-05, REQ-A3-09, REQ-B2-14).

The "ported" tests are the cases of Episteme-r2's ``RightsSpec`` ("RightsSignalParser" and "TdmChannels" blocks) at the
commit HUMAN-H21 pins, restated over this module's names. The file channel of TDMRep (``tdmrep.json``) is never read
here (Q-42), so the channel-order cases are the header/meta pairs.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from es.domain.rights import Channel, RightsClass, RightsSignal
from es.ingest import signals as sig
from es.ingest.signals import Axis, Flag, Kind

AT = datetime(2026, 1, 1, tzinfo=UTC)  # a synthetic instant (not an observation date of any real page)


def cs(value: str, channel: Channel = Channel.HEADER) -> RightsSignal:
    return RightsSignal(Kind.CONTENT_SIGNAL, value, channel, AT)


def rsl(terms: str, channel: Channel = Channel.HEADER) -> RightsSignal:
    return RightsSignal(Kind.RSL_TERMS, terms, channel, AT)


def tdm(value: str, channel: Channel) -> RightsSignal:
    return RightsSignal(Kind.TDM_RESERVATION, value, channel, AT)


AI_GROUPS = ("gptbot", "claudebot", "ccbot", "google-extended")


# ---- ported: RightsSignalParser ------------------------------------------------------------------------------------


def test_ported_cross_protocol_most_restrictive_and_named_crawler_maps_no_axis() -> None:
    axes = sig.compose_axes([cs("ai-input=yes, ai-train=no")])
    assert axes[Axis.AI_INPUT] is Flag.ALLOW
    assert axes[Axis.AI_TRAIN] is Flag.DENY
    assert axes[Axis.CRAWL] is Flag.UNSPECIFIED  # a named-crawler group maps to no axis
    registry = sig.registry_signals(
        rights_class=RightsClass.LLM_INPUT_OK,
        ccbot_disallowed="no",
        ai_crawlers_disallowed=["gptbot"],
        content_signal="ai-input=yes, ai-train=no",
        rsl_license=None,
        at=AT,
    )
    assert [s.value for s in registry if s.kind == Kind.AI_CRAWLER_GROUP] == ["gptbot"]
    assert sig.compose_axes(registry) == axes


def test_ported_a_deny_on_any_protocol_wins_for_an_axis() -> None:
    assert sig.compose_axes([cs("ai-input=yes"), rsl("permits=[] prohibits=[ai-input]")])[Axis.AI_INPUT] is Flag.DENY


def test_ported_a_tdm_reservation_denies_ai_train_only() -> None:
    axes = sig.compose_axes([tdm("1", Channel.META)])
    assert axes[Axis.AI_TRAIN] is Flag.DENY
    assert axes[Axis.AI_INPUT] is Flag.UNSPECIFIED  # never derived from ai_train


@pytest.mark.parametrize(
    ("header", "meta", "expected"),
    [
        (True, False, False),  # the meta tag over the header
        (False, True, True),
        (True, None, True),  # a channel without a value never resets one
        (None, True, True),
        (None, None, None),
    ],
)
def test_ported_tdm_channels_resolve_meta_over_header(header: bool | None, meta: bool | None, expected: bool) -> None:
    assert sig.tdm_reservation(header=header, meta=meta) is expected


def test_ported_a_lifted_reservation_feeds_the_resolved_value_alone() -> None:
    assert sig.compose_axes([tdm("1", Channel.HEADER), tdm("0", Channel.META)])[Axis.AI_TRAIN] is Flag.UNSPECIFIED
    assert sig.compose_axes([tdm("0", Channel.HEADER), tdm("1", Channel.META)])[Axis.AI_TRAIN] is Flag.DENY


def test_ported_another_protocols_deny_wins_over_a_lifted_reservation() -> None:
    lifted = [tdm("1", Channel.HEADER), tdm("0", Channel.META)]
    assert sig.compose_axes([cs("ai-train=no"), *lifted])[Axis.AI_TRAIN] is Flag.DENY
    held = [tdm("0", Channel.HEADER), tdm("1", Channel.META)]
    assert sig.compose_axes([rsl("permits=[ai-train] prohibits=[]"), *held])[Axis.AI_TRAIN] is Flag.DENY


def test_ported_ai_crawler_groups_leave_every_axis_unspecified() -> None:
    groups = [RightsSignal(Kind.AI_CRAWLER_GROUP, ua, Channel.REGISTRY, AT) for ua in AI_GROUPS]
    assert set(sig.compose_axes(groups).values()) == {Flag.UNSPECIFIED}


def test_ported_ai_input_no_still_denies_beside_ai_crawler_groups() -> None:
    groups = [RightsSignal(Kind.AI_CRAWLER_GROUP, ua, Channel.REGISTRY, AT) for ua in AI_GROUPS]
    alone = sig.compose_axes([cs("ai-input=no")])
    assert sig.compose_axes([cs("ai-input=no"), *groups]) == alone
    assert alone[Axis.AI_INPUT] is Flag.DENY


def test_ported_an_explicit_crawl_reservation_composes_on_the_crawl_axis() -> None:
    # Episteme's classifier turns this into a class; here it is recorded only (§2.5 has no crawl row), but the
    # composition still shows it.
    assert sig.compose_axes([cs("crawl=no")])[Axis.CRAWL] is Flag.DENY
    assert sig.compose_axes([rsl("prohibits=[crawl]")])[Axis.CRAWL] is Flag.DENY


@pytest.mark.parametrize(
    ("token", "axis"),
    [
        ("ai-train", Axis.AI_TRAIN), ("aitrain", Axis.AI_TRAIN), ("tdm", Axis.AI_TRAIN), ("train", Axis.AI_TRAIN),
        ("ai-input", Axis.AI_INPUT), ("aiinput", Axis.AI_INPUT), ("ai-use", Axis.AI_INPUT), ("ai", Axis.AI_INPUT),
        ("genai", Axis.AI_INPUT), ("inference", Axis.AI_INPUT), ("search", Axis.INDEX), ("index", Axis.INDEX),
        ("indexing", Axis.INDEX), ("crawl", Axis.CRAWL), ("crawling", Axis.CRAWL),
        ("redistribute", Axis.REDISTRIBUTE_VERBATIM), ("redistribution", Axis.REDISTRIBUTE_VERBATIM),
        ("verbatim", Axis.REDISTRIBUTE_VERBATIM), (" AI-Input ", Axis.AI_INPUT),
        ("use", None), ("ai-inputs", None), ("", None),
    ],
)  # fmt: skip
def test_ported_token_axis_map(token: str, axis: Axis | None) -> None:
    assert sig.axis_of(token) is axis


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ai-input=no", [(Axis.AI_INPUT, Flag.DENY)]),
        ("ai-input=false, search=YES", [(Axis.AI_INPUT, Flag.DENY), (Axis.INDEX, Flag.ALLOW)]),
        ("ai=denied,genai=allowed", [(Axis.AI_INPUT, Flag.DENY), (Axis.AI_INPUT, Flag.ALLOW)]),
        ("ai-train=maybe", [(Axis.AI_TRAIN, Flag.UNSPECIFIED)]),
        ("use=reference, use=immediate", []),  # the Cloudflare extension: no axis, recorded only
        ("garbage, =no, ai-input", []),
    ],
)
def test_content_signal_values(raw: str, expected: list[tuple[Axis, Flag]]) -> None:
    assert sig.content_signal_flags(raw) == expected


# ---- registry evidence (REQ-A2-05; AC 6) ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content_signal", "rsl_license", "ai_groups", "expected"),
    [
        (None, None, "gptbot", RightsClass.LLM_INPUT_OK),  # a GPTBot disallow alone is recorded only
        ("search=yes, ai-input=no", None, "", RightsClass.METADATA_ONLY),
        ("search=yes, ai-input=no, ai-train=no / search=yes, ai-input=yes, ai-train=no", None, "",
         RightsClass.METADATA_ONLY),  # two conflicting lines: the most restrictive wins
        (None, "https://licensed-ledger.test/license.xml", "", RightsClass.METADATA_ONLY),  # an unparsed License:
        ("search=yes, ai-input=yes, ai-train=no", None, "", RightsClass.LLM_INPUT_OK),
        ("search=yes,ai-train=no,use=reference", None, "", RightsClass.LLM_INPUT_OK),
    ],
)  # fmt: skip
def test_registry_evidence_gives_requirement_a2_05s_outcomes(
    content_signal: str | None, rsl_license: str | None, ai_groups: str, expected: RightsClass
) -> None:
    assert sig.registry_evidence_class(content_signal, rsl_license) is expected
    recorded = sig.registry_signals(
        rights_class=expected,
        ccbot_disallowed="no",
        ai_crawlers_disallowed=ai_groups.split(";") if ai_groups else [],
        content_signal=content_signal,
        rsl_license=rsl_license,
        at=AT,
    )
    assert all(s.channel is Channel.REGISTRY and s.observed_at == AT for s in recorded)
    assert [s.value for s in recorded if s.kind == Kind.CONTENT_SIGNAL] == (
        content_signal.split(" / ") if content_signal else []
    )


# ---- page and header readers (REQ-A1-07, REQ-B2-14; AC 7) ----------------------------------------------------------


def test_header_reader_keeps_each_signal_with_its_channel_and_time() -> None:
    got = sig.header_signals(
        [
            ("Content-Signal", " search=yes, ai-input=no "),
            ("X-Robots-Tag", "noai, noimageai, max-snippet:50"),
            ("x-robots-tag", "otherbot: noindex"),
            ("TDM-Reservation", "1"),
            ("tdm-policy", "https://gazette.example/tdm-policy.json"),
            ("LLM-Policy", "https://gazette.example/llm.txt"),
            ("Content-Type", "text/html"),
            ("tdm-reservation", "yes"),  # not TDMRep's 0 or 1: dropped
        ],
        AT,
    )
    assert [(s.kind, s.value) for s in got] == [
        (Kind.CONTENT_SIGNAL, "search=yes, ai-input=no"),
        (Kind.ROBOTS, "noai"),
        (Kind.ROBOTS, "noimageai"),
        (Kind.ROBOTS, "max-snippet:50"),
        (Kind.ROBOTS, "otherbot:noindex"),
        (Kind.TDM_RESERVATION, "1"),
        (Kind.TDM_POLICY, "https://gazette.example/tdm-policy.json"),
        (Kind.LLM_POLICY, "https://gazette.example/llm.txt"),
    ]
    assert {(s.channel, s.observed_at) for s in got} == {(Channel.HEADER, AT)}


def test_meta_reader_reads_robots_named_bot_and_tdm_metas() -> None:
    got = sig.meta_signals(
        [
            ("robots", "index, follow, noarchive, nosnippet"),
            ("GPTBot", "noai"),
            ("Google-Extended", "noai"),
            ("description", "noai is a word here"),  # not a robots meta
            ("tdm-reservation", "0"),
            ("Content-Signal", "ai-train=no"),
        ],
        AT,
    )
    assert [(s.kind, s.value) for s in got] == [
        (Kind.ROBOTS, "noarchive"),
        (Kind.ROBOTS, "nosnippet"),
        (Kind.ROBOTS, "gptbot:noai"),
        (Kind.ROBOTS, "google-extended:noai"),
        (Kind.TDM_RESERVATION, "0"),
        (Kind.CONTENT_SIGNAL, "ai-train=no"),
    ]
    assert {s.channel for s in got} == {Channel.META}


@pytest.mark.parametrize(
    ("value", "bot", "tokens", "snippet"),
    [
        ("noai", None, ("noai",), None),
        ("NOAI,NOIMAGEAI", None, ("noai", "noimageai"), None),
        ("noaitest, nosnippetx", None, (), None),  # whole tokens only
        ("max-snippet:0", None, (), 0),
        ("max-snippet: -1, noarchive", None, ("noarchive",), -1),
        ("googlebot: noindex, max-snippet:20", "googlebot", ("noindex",), 20),
        ("unavailable_after: 2026-01-01", None, (), None),
    ],
)
def test_robots_directives(value: str, bot: str | None, tokens: tuple[str, ...], snippet: int | None) -> None:
    got = sig.robots_directives(value)
    assert (got.bot, got.tokens, got.max_snippet) == (bot, tokens, snippet)


def test_signals_require_an_aware_observation_time() -> None:
    with pytest.raises(ValueError, match="timezone"):
        RightsSignal(Kind.ROBOTS, "noai", Channel.META, datetime(2026, 1, 1))  # noqa: DTZ001
