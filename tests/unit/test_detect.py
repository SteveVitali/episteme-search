"""Wire and access detection (es.ingest.detect; M0.4 AC 11; REQ-A2-03, REQ-B2-15).

The cases follow Episteme-r2's ``AccessRouting`` at the commit HUMAN-H21 pins: the 14 agencies, the byline split,
the dateline pattern, the marker token rule and the decision order. All text is synthetic (I-6).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from es.domain.rights import Channel, TeaserReason
from es.ingest import detect
from es.ingest.detect import AccessBasis, AccessInputs, WireBasis, WireInputs
from es.ingest.signals import Kind

AT = datetime(2026, 1, 1, tzinfo=UTC)


def test_the_port_keeps_the_fourteen_agencies() -> None:
    assert sorted(detect.WIRE_AGENCIES) == sorted(
        ["AP", "Reuters", "AFP", "UPI", "dpa", "PTI", "IANS", "ANI", "Xinhua", "Kyodo", "EFE", "ANSA", "CP", "PA"]
    )


@pytest.mark.parametrize(
    ("name", "agency"),
    [
        ("By The Associated Press", "AP"),
        ("Jane Roe, Reuters", "Reuters"),
        ("AP", "AP"),
        ("Staff / AFP", "AFP"),
        ("United Press International", "UPI"),
        ("Deutsche Presse-Agentur", "dpa"),
        ("Press Trust of India", "PTI"),
        ("Indo-Asian News Service", "IANS"),
        ("Asian News International", "ANI"),
        ("Xinhua News Agency", "Xinhua"),
        ("Kyodo News", "Kyodo"),
        ("Agencia EFE", "EFE"),
        ("ANSA", "ANSA"),
        ("The Canadian Press", "CP"),
        ("PA Media", "PA"),
        ("Thomson Reuters", "Reuters"),
        ("Jane Roe", None),
        ("Apple Daily Staff", None),  # whole names only, never a substring
        ("Snapshot", None),
    ],
)
def test_wire_of_names(name: str, agency: str | None) -> None:
    assert detect.wire_of(name) == agency


@pytest.mark.parametrize(
    ("lead", "agency"),
    [
        ("WASHINGTON (AP) — The committee met on Tuesday.", "AP"),
        ("NEW YORK (Reuters) - Markets rose.", "Reuters"),
        ("Springfield, Ill. (UPI) \u2013 A synthetic report.", "UPI"),  # an en dash
        ("  SAN JUAN (AFP) —text", "AFP"),
        ("washington (AP) — lower-case place", None),  # the place starts with an upper-case letter
        ("WASHINGTON (Staff) — not an agency", None),
        ("WASHINGTON (AP) the dash is missing", None),
        ("The (AP) — a sentence, not a dateline, that runs on for more than sixty characters first", "AP"),
        ("(AP) — no place", None),
    ],
)
def test_dateline(lead: str, agency: str | None) -> None:
    got = detect.detect_wire(WireInputs(lead=lead))
    assert (got.agency if got else None) == agency
    if got:
        assert got.basis is WireBasis.DATELINE


def test_wire_order_jsonld_then_byline_then_dateline_then_footer() -> None:
    every = WireInputs(
        providers=("Reuters",),
        bylines=("By The Associated Press",),
        lead="LONDON (AFP) — text",
        footer="Copyright 2026 The Associated Press. All rights reserved.",
    )
    assert detect.detect_wire(every) == detect.WireDecision("Reuters", WireBasis.JSONLD)
    no_jsonld = WireInputs(bylines=every.bylines, lead=every.lead, footer=every.footer)
    assert detect.detect_wire(no_jsonld) == detect.WireDecision("AP", WireBasis.BYLINE)
    no_byline = WireInputs(lead=every.lead, footer=every.footer)
    assert detect.detect_wire(no_byline) == detect.WireDecision("AFP", WireBasis.DATELINE)
    footer_only = WireInputs(footer=every.footer)
    assert detect.detect_wire(footer_only) == detect.WireDecision("AP", WireBasis.FOOTER)
    assert detect.detect_wire(WireInputs(providers=("Example Gazette",), bylines=("Jane Roe",))) is None


@pytest.mark.parametrize(
    "footer",
    ["© 2026 The Associated Press", "(c) Associated Press", "COPYRIGHT 2025 ASSOCIATED PRESS. ALL RIGHTS RESERVED."],
)
def test_ap_footer_forms(footer: str) -> None:
    assert detect.detect_wire(WireInputs(footer=footer)) == detect.WireDecision("AP", WireBasis.FOOTER)


def test_a_footer_that_only_mentions_the_ap_is_not_wire() -> None:
    assert detect.detect_wire(WireInputs(footer="Copyright 2026 Example Gazette. Photo: Associated Press")) is None


@pytest.mark.parametrize(
    ("inputs", "access", "basis"),
    [
        (AccessInputs(accessible_for_free=False), "hard", AccessBasis.JSONLD),
        (AccessInputs(paywalled_part=True), "hard", AccessBasis.JSONLD),
        (AccessInputs(accessible_for_free=False, dom_attributes=("tp-modal",)), "metered", AccessBasis.JSONLD),
        (AccessInputs(accessible_for_free=True, dom_attributes=("paywall",)), "free", AccessBasis.JSONLD),
        (AccessInputs(dom_attributes=("article paywall-banner",)), "hard", AccessBasis.DOM),
        (AccessInputs(dom_attributes=("subscriber-only",)), "hard", AccessBasis.DOM),
        (AccessInputs(dom_attributes=("no-paywall",)), "free", AccessBasis.NO_MARKER),
        (AccessInputs(dom_attributes=("paywalled",)), "free", AccessBasis.NO_MARKER),  # not a "-"/"_" suffix
        (AccessInputs(dom_attributes=("Metered_Counter",)), "metered", AccessBasis.DOM),
        (AccessInputs(dom_attributes=("regwall",)), "registration", AccessBasis.DOM),
        (AccessInputs(visible_text="You have 2 free articles remaining"), "metered", AccessBasis.DOM),
        (AccessInputs(visible_text="Register to continue reading"), "registration", AccessBasis.DOM),
        (AccessInputs(visible_text="Subscribe to continue"), "hard", AccessBasis.DOM),
        (AccessInputs(dom_attributes=("paywall",), visible_text="article limit"), "metered", AccessBasis.DOM),
        (AccessInputs(), "free", AccessBasis.NO_MARKER),
    ],
)
def test_access(inputs: AccessInputs, access: str, basis: AccessBasis) -> None:
    assert detect.detect_access(inputs) == detect.AccessDecision(access, basis)


def test_signals_carry_the_reason_channel_and_time() -> None:
    wire = detect.wire_signal(detect.WireDecision("AP", WireBasis.DATELINE), AT)
    assert (wire.kind, wire.value, wire.channel, wire.observed_at) == (Kind.WIRE, "AP:dateline", Channel.DOM, AT)
    assert detect.wire_signal(detect.WireDecision("UPI", WireBasis.JSONLD), AT).channel is Channel.JSONLD
    assert detect.wire_signal(detect.WireDecision("UPI", WireBasis.BYLINE), AT).channel is Channel.META
    paywall = detect.access_signal(detect.AccessDecision("hard", AccessBasis.JSONLD), AT)
    assert paywall is not None
    assert (paywall.value, paywall.channel) == ("hard:jsonld", Channel.JSONLD)
    assert detect.access_signal(detect.AccessDecision("free", AccessBasis.NO_MARKER), AT) is None
    assert detect.AccessDecision("registration", AccessBasis.DOM).teaser_reason is TeaserReason.REGISTRATION
