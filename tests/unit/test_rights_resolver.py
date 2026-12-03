"""P3 rights resolution (es.ingest.rights; M0.4 AC 7, 8, 9, 10, 11, 12, 15; REQ-A1-07, REQ-A2-03, REQ-A3-09,
REQ-B2-09, REQ-B2-12, REQ-B2-14, REQ-B2-15, REQ-C1-09, REQ-C3-13).

Table-driven over every row of spec §2.5's signal table and §4.10's table, then the composition rules. Outlets come
from the test registry (reserved names, I-6).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from es.domain.rights import (
    AiInput,
    AiInputBasis,
    Channel,
    ContentClass,
    RightsBlock,
    RightsSignal,
    SuppressionEffect,
    TeaserReason,
)
from es.ingest import rights
from es.ingest.detect import AccessBasis, AccessDecision, WireBasis, WireDecision, access_signal, wire_signal
from es.ingest.rights import ActiveSuppression, IngestDecision, OutletRights, RightsRecord
from es.ingest.signals import Kind, header_signals, meta_signals
from tests.support.registry import fixture_outlet

LOADED = datetime(2026, 1, 1, tzinfo=UTC)  # synthetic
AT = LOADED + timedelta(hours=1)
VID = 7

PLAIN = "gazette.example"


def outlet(domain: str = PLAIN, **flags: bool) -> OutletRights:
    return fixture_outlet(domain, LOADED, **flags)


def resolve(
    signals: list[RightsSignal] | tuple[RightsSignal, ...] = (),
    *,
    domain: str = PLAIN,
    suppressions: tuple[ActiveSuppression, ...] = (),
    **flags: bool,
) -> RightsRecord:
    return rights.resolve(outlet(domain, **flags), list(signals), rights_vid=VID, suppressions=suppressions)


def ai_off(n: int = 1) -> ActiveSuppression:
    return ActiveSuppression(SuppressionEffect.AI_OFF, f"sup-{n}")


def remove() -> ActiveSuppression:
    return ActiveSuppression(SuppressionEffect.REMOVE, "sup-r")


def blurb_off() -> ActiveSuppression:
    return ActiveSuppression(SuppressionEffect.BLURB_OFF, "sup-b")


def wire(agency: str = "AP", basis: WireBasis = WireBasis.DATELINE) -> RightsSignal:
    return wire_signal(WireDecision(agency, basis), AT)


def access(kind: str, basis: AccessBasis = AccessBasis.JSONLD) -> RightsSignal:
    signal = access_signal(AccessDecision(kind, basis), AT)
    assert signal is not None
    return signal


def guard_failed() -> RightsSignal:
    return RightsSignal(Kind.EXTRACTION_GUARD, "failed", Channel.DOM, AT)


def adapter(ai_input: AiInput = AiInput.DENY, *, teaser: bool = False) -> list[RightsSignal]:
    return rights.adapter_signals(RightsBlock(ai_input, teaser, AT))


@dataclass(frozen=True)
class Case:
    name: str
    signals: tuple[RightsSignal, ...] = ()
    domain: str = PLAIN
    flags: tuple[tuple[str, bool], ...] = ()
    suppressions: tuple[ActiveSuppression, ...] = ()
    ai_input: AiInput = AiInput.ALLOW
    basis: AiInputBasis = AiInputBasis.DEFAULT
    content_class: ContentClass = ContentClass.FULLTEXT
    teaser_reason: TeaserReason | None = None
    ingest: IngestDecision = IngestDecision.ADMIT
    blurb_allowed: bool = True


def hdr(*pairs: tuple[str, str]) -> tuple[RightsSignal, ...]:
    return tuple(header_signals(list(pairs), AT))


def meta(*pairs: tuple[str, str]) -> tuple[RightsSignal, ...]:
    return tuple(meta_signals(list(pairs), AT))


DENY_PAGE = {"ai_input": AiInput.DENY, "basis": AiInputBasis.PAGE_SIGNAL}
DENY_OUTLET = {"ai_input": AiInput.DENY, "basis": AiInputBasis.OUTLET}

# Every row of §2.5's signal table (and the §4.10 rows it shares), each on every channel the table names.
SECTION_2_5 = [
    Case("outlet metadata_only (registry)", domain="reserved-signal.example", **DENY_OUTLET),  # type: ignore[arg-type]
    Case("outlet metadata_only by RSL License (registry)", domain="licensed-ledger.test", **DENY_OUTLET),  # type: ignore[arg-type]
    Case("outlet metadata_only, wire outlet (registry)", domain="wire-desk.example", **DENY_OUTLET),  # type: ignore[arg-type]
    Case(
        "outlet crawl_blocked (registry)",
        domain="blocked-courier.test",
        ingest=IngestDecision.CRAWL_BLOCKED,
        **DENY_OUTLET,  # type: ignore[arg-type]
    ),
    Case(
        "outlet crawl_blocked (a publisher request: the flag on the stored row)",
        flags=(("crawl_blocked", True),),
        ingest=IngestDecision.CRAWL_BLOCKED,
        **DENY_OUTLET,  # type: ignore[arg-type]
    ),
    Case("outlet summary_disabled (operator)", flags=(("summary_disabled", True),), ai_input=AiInput.DENY,
         basis=AiInputBasis.OPERATOR),
    Case("noai, meta robots", meta(("robots", "noai")), **DENY_PAGE),  # type: ignore[arg-type]
    Case("noai, named-bot meta", meta(("CCBot", "noai")), **DENY_PAGE),  # type: ignore[arg-type]
    Case("noai, X-Robots-Tag", hdr(("X-Robots-Tag", "noai")), **DENY_PAGE),  # type: ignore[arg-type]
    *[
        Case(f"Content-Signal {token}=no, {where}", sigs, **DENY_PAGE)  # type: ignore[arg-type]
        for token in ("ai-input", "ai-use", "ai", "genai", "inference")
        for where, sigs in (
            ("page", meta(("content-signal", f"search=yes, {token}=no"))),
            ("header", hdr(("Content-Signal", f"search=yes, {token}=no"))),
        )
    ],
    Case("ai_off suppression", suppressions=(ai_off(),), ai_input=AiInput.DENY, basis=AiInputBasis.SUPPRESSION),
    Case("adapter rights block denying AI input", tuple(adapter()), ai_input=AiInput.DENY,
         basis=AiInputBasis.ADAPTER_RIGHTS),
    Case("adapter rights block allowing AI input", tuple(adapter(AiInput.ALLOW))),
    *[
        Case(f"Content-Signal {token}=no, {where}", sigs, ingest=IngestDecision.SIGNAL_OPTOUT)
        for token in ("search", "index")
        for where, sigs in (
            ("page", meta(("content-signal", f"{token}=no"))),
            ("header", hdr(("Content-Signal", f"{token}=no"))),
        )
    ],
    Case("Content-Signal search=no, registry", domain="index-optout.example", ingest=IngestDecision.SIGNAL_OPTOUT),
    *[
        Case(f"wire marker by {basis}", (wire("AP", basis),), content_class=ContentClass.TEASER_ONLY,
             teaser_reason=TeaserReason.WIRE)
        for basis in WireBasis
    ],
    Case("paywall (JSON-LD)", (access("hard"),), content_class=ContentClass.TEASER_ONLY,
         teaser_reason=TeaserReason.PAYWALL),
    Case("metered (DOM)", (access("metered", AccessBasis.DOM),), content_class=ContentClass.TEASER_ONLY,
         teaser_reason=TeaserReason.METERED),
    Case("registration (DOM)", (access("registration", AccessBasis.DOM),), content_class=ContentClass.TEASER_ONLY,
         teaser_reason=TeaserReason.REGISTRATION),
    Case("failed quality guard", (guard_failed(),), content_class=ContentClass.TEASER_ONLY,
         teaser_reason=TeaserReason.EXTRACTION),
    Case("adapter teaser flag", tuple(adapter(AiInput.ALLOW, teaser=True)), content_class=ContentClass.TEASER_ONLY,
         teaser_reason=TeaserReason.ADAPTER),
    Case("nosnippet and max-snippet (blurb_max_chars is M0.6's; recorded here)",
         meta(("robots", "nosnippet, max-snippet:40")) + hdr(("X-Robots-Tag", "max-snippet:0"))),
    # Recorded only: no axis changes.
    Case("TDMRep reservation, meta", meta(("tdm-reservation", "1"))),
    Case("TDMRep reservation, header", hdr(("tdm-reservation", "1"))),
    Case("ai-train=no, page and header",
         (*meta(("content-signal", "ai-train=no")), *hdr(("Content-Signal", "ai-train=no")))),
    Case("use=reference", hdr(("Content-Signal", "search=yes, use=reference"))),
    Case("use=immediate", meta(("content-signal", "use=immediate"))),
    Case("noimageai", meta(("robots", "noimageai")) + hdr(("X-Robots-Tag", "noimageai"))),
    Case("noindex", meta(("robots", "noindex")) + hdr(("X-Robots-Tag", "noindex"))),
    Case("noarchive", meta(("robots", "noarchive")) + hdr(("X-Robots-Tag", "noarchive"))),
    Case("robots groups naming AI crawlers (registry)", domain="gptbot-only.example"),
    Case("LLM-Policy", hdr(("LLM-Policy", "https://gazette.example/llm.txt")) + meta(("llm-policy", "x"))),
    Case("no signal"),
    # §4.10's remaining rows.
    Case("suppression remove: not ingested", suppressions=(remove(),), ingest=IngestDecision.SUPPRESSED),
    Case("suppression blurb_off", suppressions=(blurb_off(),), blurb_allowed=False),
]  # fmt: skip


@pytest.mark.parametrize("case", SECTION_2_5, ids=lambda c: c.name)
def test_section_2_5_and_4_10_signal_tables(case: Case) -> None:
    got = resolve(case.signals, domain=case.domain, suppressions=case.suppressions, **dict(case.flags))
    assert (got.ai_input, got.ai_input_basis) == (case.ai_input, case.basis)
    assert (got.content_class, got.teaser_reason) == (case.content_class, case.teaser_reason)
    assert got.ingest is case.ingest
    assert got.blurb_allowed is case.blurb_allowed
    # Every raw signal is kept with its channel and time (REQ-C3-13), recorded-only ones included.
    assert set(case.signals) <= set(got.rights_signals)
    assert (got.registry_version, got.rights_vid) == (1, VID)


def test_an_unclassified_outlet_resolves_ai_input_to_deny() -> None:
    unclassified = replace(outlet(), rights_class=None)
    got = rights.resolve(unclassified, [], rights_vid=VID)
    assert (got.ai_input, got.ai_input_basis) == (AiInput.DENY, AiInputBasis.OUTLET)
    assert got.evidence[0].note == "outlet unclassified"


# ---- composition (AC 10) -------------------------------------------------------------------------------------------


def test_any_deny_wins_and_the_basis_follows_section_2_5s_order() -> None:
    every = resolve(
        [*meta(("robots", "noai")), *adapter()],
        domain="reserved-signal.example",
        suppressions=(ai_off(),),
        summary_disabled=True,
    )
    assert (every.ai_input, every.ai_input_basis) == (AiInput.DENY, AiInputBasis.SUPPRESSION)
    # Drop the bases from the front one at a time: the next one in §2.5's order is stored.
    noai = list(meta(("robots", "noai")))
    assert resolve([*adapter(), *noai], domain="reserved-signal.example", suppressions=(ai_off(),),
                   summary_disabled=True).ai_input_basis is AiInputBasis.SUPPRESSION  # fmt: skip
    assert resolve([*adapter(), *noai], domain="reserved-signal.example",
                   summary_disabled=True).ai_input_basis is AiInputBasis.OPERATOR  # fmt: skip
    assert resolve([*adapter(), *noai], domain="reserved-signal.example").ai_input_basis is AiInputBasis.ADAPTER_RIGHTS
    assert resolve(noai, domain="reserved-signal.example").ai_input_basis is AiInputBasis.OUTLET
    assert resolve(noai).ai_input_basis is AiInputBasis.PAGE_SIGNAL
    assert resolve().ai_input_basis is AiInputBasis.DEFAULT


def test_the_teaser_reason_follows_section_2_6s_order() -> None:
    teaser_flag = RightsSignal(Kind.ADAPTER_TEASER, "teaser_only", Channel.ADAPTER, AT)
    every = [wire(), access("hard"), access("metered", AccessBasis.DOM), access("registration", AccessBasis.DOM),
             guard_failed(), teaser_flag]  # fmt: skip
    expected = list(rights.TEASER_REASON_ORDER)
    for i in range(len(every)):
        assert resolve(every[i:]).teaser_reason is expected[i]


def test_a_teaser_class_leaves_ai_input_independent() -> None:
    teaser = resolve([wire()])
    assert (teaser.content_class, teaser.ai_input, teaser.ai_input_basis) == (
        ContentClass.TEASER_ONLY,
        AiInput.ALLOW,
        AiInputBasis.DEFAULT,
    )
    both = resolve([wire(), *meta(("robots", "noai"))])
    assert (both.content_class, both.ai_input) == (ContentClass.TEASER_ONLY, AiInput.DENY)


def test_the_registry_row_is_the_authority_for_registry_channel_signals() -> None:
    forged = RightsSignal(Kind.RIGHTS_CLASS, "metadata_only", Channel.REGISTRY, AT)
    got = resolve([forged])
    assert got.ai_input is AiInput.ALLOW
    assert forged not in got.rights_signals


SIGNAL_POOL: list[tuple[RightsSignal, ...]] = [
    (),
    meta(("robots", "noai")),
    hdr(("Content-Signal", "ai-input=no")),
    hdr(("Content-Signal", "search=no")),
    meta(("tdm-reservation", "1")),
    (wire(),),
    (access("metered", AccessBasis.DOM),),
    (guard_failed(),),
    tuple(adapter()),
    tuple(adapter(AiInput.ALLOW, teaser=True)),
]
SUPPRESSION_POOL: list[tuple[ActiveSuppression, ...]] = [(), (ai_off(),), (blurb_off(),), (remove(),)]


def _capture(i: int, j: int, k: int) -> RightsRecord:
    return resolve(
        SIGNAL_POOL[i],
        suppressions=SUPPRESSION_POOL[j],
        domain=["gazette.example", "reserved-signal.example", "blocked-courier.test"][k],
    )


captures = st.lists(
    st.tuples(st.integers(0, len(SIGNAL_POOL) - 1), st.integers(0, len(SUPPRESSION_POOL) - 1), st.integers(0, 2)),
    min_size=1,
    max_size=5,
)


@settings(deadline=None, max_examples=60)
@given(captures, st.randoms(use_true_random=False))
def test_the_result_over_captures_does_not_depend_on_their_order(picks: list[tuple[int, int, int]], rnd) -> None:  # type: ignore[no-untyped-def]
    records = [_capture(*p) for p in picks]
    shuffled = records[:]
    rnd.shuffle(shuffled)

    def fold(rs: list[RightsRecord]) -> RightsRecord:
        out = rs[0]
        for r in rs[1:]:
            out = rights.merge(out, r)
        return out

    a, b = fold(records), fold(shuffled)
    assert a.columns() == b.columns()
    assert a.ingest is b.ingest


@settings(deadline=None, max_examples=60)
@given(captures)
def test_nothing_loosens_a_stored_record(picks: list[tuple[int, int, int]]) -> None:
    stored = _capture(*picks[0])
    for p in picks[1:]:
        new = rights.merge(stored, _capture(*p))
        assert stored.ai_input is AiInput.ALLOW or new.ai_input is AiInput.DENY
        assert stored.content_class is ContentClass.FULLTEXT or new.content_class is ContentClass.TEASER_ONLY
        assert stored.blurb_allowed or not new.blurb_allowed
        assert set(stored.rights_signals) <= set(new.rights_signals)
        stored = new


def test_merge_keeps_the_first_basis_and_reason_of_either_side() -> None:
    page = resolve((*meta(("robots", "noai")), access("metered", AccessBasis.DOM)))
    operator = resolve([wire()], summary_disabled=True)
    for a, b in itertools.permutations([page, operator]):
        merged = rights.merge(a, b)
        assert (merged.ai_input_basis, merged.teaser_reason) == (AiInputBasis.OPERATOR, TeaserReason.WIRE)


def test_merge_keeps_the_smaller_snippet() -> None:
    a = rights.resolve(outlet(), [], rights_vid=VID, blurb_max_chars=40)
    b = rights.resolve(outlet(), [], rights_vid=VID, blurb_max_chars=0)
    c = rights.resolve(outlet(), [], rights_vid=VID, blurb_max_chars=None)
    assert rights.merge(a, b).blurb_max_chars == 0
    assert rights.merge(a, c).blurb_max_chars == 40
    assert rights.merge(c, c).blurb_max_chars is None
    assert rights.merge(c, a).blurb_max_chars == 40


def test_a_negative_snippet_length_is_refused() -> None:
    # max-snippet:-1 is stored as None (§2.3), so a negative value never reaches the resolver.
    with pytest.raises(ValueError, match="max-snippet:-1 is None"):
        rights.resolve(outlet(), [], rights_vid=VID, blurb_max_chars=-1)


# ---- requirement fixtures (AC 7, 11, 12, 15) ------------------------------------------------------------------------


def test_requirement_c1_09_outputs() -> None:
    ap = resolve([wire("AP", WireBasis.DATELINE)])
    assert (ap.content_class, ap.teaser_reason) == (ContentClass.TEASER_ONLY, TeaserReason.WIRE)
    noai = resolve(meta(("robots", "noai")))
    assert (noai.ai_input, noai.ai_input_basis) == (AiInput.DENY, AiInputBasis.PAGE_SIGNAL)
    tdm = resolve(meta(("tdm-reservation", "1")))
    assert (tdm.ai_input, tdm.ai_input_basis) == (AiInput.ALLOW, AiInputBasis.DEFAULT)
    assert any(s.kind == Kind.TDM_RESERVATION and s.value == "1" for s in tdm.rights_signals)
    for record in (ap, noai, tdm):
        columns = record.columns()
        assert set(columns) >= {"content_class", "ai_input", "ai_input_basis", "rights_signals", "registry_version",
                                "rights_vid"}  # fmt: skip
        assert all(columns[k] is not None for k in ("content_class", "ai_input", "ai_input_basis", "rights_signals"))


def test_requirement_a2_03_triggers() -> None:
    assert (resolve(domain="reserved-signal.example").ai_input_basis) is AiInputBasis.OUTLET
    for agency in ("AP", "Reuters", "UPI"):
        for basis in WireBasis:
            got = resolve([wire(agency, basis)])
            assert (got.content_class, got.teaser_reason) == (ContentClass.TEASER_ONLY, TeaserReason.WIRE)
    assert resolve([access("hard")]).teaser_reason is TeaserReason.PAYWALL
    assert resolve(hdr(("Content-Signal", "ai-input=no"))).ai_input_basis is AiInputBasis.PAGE_SIGNAL
    plain = resolve()
    assert (plain.content_class, plain.ai_input, plain.ai_input_basis) == (
        ContentClass.FULLTEXT,
        AiInput.ALLOW,
        AiInputBasis.DEFAULT,
    )
    assert set(plain.rights_signals) == set(outlet().signals)  # only the registry row's evidence


def test_tdm_reservation_meta_over_header_is_recorded_and_allows() -> None:
    got = resolve(meta(("tdm-reservation", "0")) + hdr(("tdm-reservation", "1")))
    assert got.ai_input is AiInput.ALLOW
    kept = {(s.channel, s.value) for s in got.rights_signals if s.kind == Kind.TDM_RESERVATION}
    assert kept == {(Channel.META, "0"), (Channel.HEADER, "1")}


def test_use_immediate_is_recorded_only_and_search_no_is_not_ingested() -> None:
    assert resolve(hdr(("Content-Signal", "use=immediate"))).ingest is IngestDecision.ADMIT
    for where in (meta(("content-signal", "search=no")), hdr(("Content-Signal", "index=no"))):
        got = resolve(where)
        assert got.ingest is IngestDecision.SIGNAL_OPTOUT
        assert got.evidence[-1].signal in where


def test_the_deciding_evidence_names_signal_channel_and_time() -> None:
    got = resolve([wire(), *hdr(("X-Robots-Tag", "noai"))])
    by_axis = {e.axis: e for e in got.evidence}
    assert by_axis["ai_input"].signal == RightsSignal(Kind.ROBOTS, "noai", Channel.HEADER, AT)
    assert by_axis["content_class"].signal == wire()
    stored = got.columns()["rights_signals"]
    decided = {(i["kind"], i["channel"], i["observed_at"]): i.get("decides") for i in stored}
    assert decided[("robots", "header", "2026-01-01T01:00:00Z")] == ["ai_input"]
    assert decided[("wire", "dom", "2026-01-01T01:00:00Z")] == ["content_class"]


def test_rights_signals_round_trip_through_json() -> None:
    got = resolve([wire(), *meta(("robots", "noai")), *adapter()], domain="licensed-ledger.test")
    again = rights.record_from_columns(got.columns())
    assert again.rights_signals == got.rights_signals
    assert (
        rights.replay(outlet("licensed-ledger.test"), again.rights_signals, rights_vid=VID).columns() == got.columns()
    )
    assert rights.signals_to_json([]) == []  # an empty list when there is none (§4.10)


def test_merge_keeps_only_the_newer_versions_registry_evidence() -> None:
    later = LOADED + timedelta(days=1)
    v1 = rights.resolve(outlet(), list(meta(("robots", "noai"))), rights_vid=VID)
    v2_outlet = fixture_outlet("reserved-signal.example", later, version=2)
    v2 = rights.resolve(v2_outlet, list(v1.rights_signals), rights_vid=VID)
    for merged in (rights.merge(v1, v2), rights.merge(v2, v1)):
        assert merged.registry_version == 2
        assert {s for s in merged.rights_signals if s.channel is Channel.REGISTRY} == set(v2_outlet.signals)
        assert {s for s in merged.rights_signals if s.channel is not Channel.REGISTRY} == set(meta(("robots", "noai")))
        # A replay at the merged record's version reproduces it.
        replayed = rights.replay(v2_outlet, merged.rights_signals, rights_vid=VID)
        assert replayed.columns()["rights_signals"] == merged.columns()["rights_signals"]


def _decided(record: RightsRecord) -> dict[str, dict[str, object]]:
    return {axis: item for item in record.columns()["rights_signals"] for axis in item.get("decides", [])}


def test_merge_moves_the_deciding_mark_to_the_newer_versions_registry_evidence() -> None:
    # An outlet with no robots time: its registry evidence carries each version's load time, so version 1's and
    # version 2's evidence differ, and merge keeps only version 2's (§ the replay rule). The decision must stay marked.
    later = LOADED + timedelta(days=1)
    v1 = rights.resolve(fixture_outlet("wire-desk.example", LOADED, version=1), [], rights_vid=VID)
    v2_outlet = fixture_outlet("wire-desk.example", later, version=2, crawl_blocked=True)
    v2 = rights.resolve(v2_outlet, list(v1.rights_signals), rights_vid=VID)
    assert _decided(v1)["ai_input"]["observed_at"] == "2026-01-01T00:00:00Z"
    for merged in (rights.merge(v1, v2), rights.merge(v2, v1)):
        assert (merged.ai_input, merged.ai_input_basis) == (AiInput.DENY, AiInputBasis.OUTLET)
        decided = _decided(merged)
        assert decided["ai_input"]["channel"] == "registry"
        assert decided["ai_input"]["observed_at"] == "2026-01-02T00:00:00Z"
        assert all(e.signal is None or e.signal in merged.rights_signals for e in merged.evidence)


def test_merge_is_order_independent_for_the_ingest_evidence_too() -> None:
    header = resolve(hdr(("Content-Signal", "search=no")))
    page = resolve(meta(("content-signal", "index=no")))
    assert header.ingest is page.ingest is IngestDecision.SIGNAL_OPTOUT
    assert rights.merge(header, page).columns() == rights.merge(page, header).columns()
    assert rights.merge(header, page).evidence == rights.merge(page, header).evidence
