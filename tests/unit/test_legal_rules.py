"""The intake rules of ``es.shell.legal`` as pure functions (spec Part 02 §2.9; Part 08 §8.10; REQ-B2-21, REQ-B2-22,
REQ-C6-28; M4b.4): the escape of requester text, the DMCA checklist and the one reply (Q-92), its due date in business
days, the domain rule and the citation rule (Q-91). Request ids, hosts and URLs are synthetic (reserved names only)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from itertools import combinations
from typing import Any
from uuid import UUID

import pytest

from es.shell.legal import (
    DMCA_ELEMENTS,
    REPLY_TEMPLATE,
    TRANSITIONS,
    CitedRequest,
    LegalError,
    LegalKind,
    LegalState,
    check_citation,
    dmca_missing,
    escape,
    in_domain,
    missing_lines,
    reply_due,
    reply_due_date,
    reply_text,
)

RID = UUID("01900000-0000-7000-8000-0000000000aa")
ALL = tuple(DMCA_ELEMENTS)


# ---- escape: requester text as the operator reads it (§8.10) --------------------------------------------------------


RAW = "Name\x1b[31mRED\x1b[0m\rtab\there\x00\x07\u202eevil\nsecond line"


@pytest.mark.parametrize("lines", [False, True])
def test_escape_shows_an_ansi_sequence_and_control_characters_escaped(lines: bool) -> None:
    shown = escape(RAW, lines=lines)
    assert "\x1b" not in shown and "\r" not in shown and "\t" not in shown and "\x00" not in shown
    assert "\x07" not in shown and "\u202e" not in shown
    assert "\\x1b[31mRED\\x1b[0m" in shown
    assert "\\r" in shown and "\\t" in shown and "\\x00" in shown and "\\x07" in shown and "\\u202e" in shown
    assert escape("Plain text, é and ü — fine.", lines=lines) == "Plain text, é and ü — fine."
    assert escape(None, lines=lines) == ""


def test_a_one_line_field_shows_its_newline_escaped_so_it_cannot_imitate_another_line() -> None:
    """§8.10: request text escaped wherever the operator reads it; a name, an address or a URL prints on one line."""
    shown = escape(RAW)
    assert "\n" not in shown and shown.endswith("evil\\nsecond line")
    forged = escape('Requester Example\nverification: {"dmarc": "pass"}')
    assert forged == 'Requester Example\\nverification: {"dmarc": "pass"}' and "\n" not in forged


def test_a_free_text_field_keeps_its_newlines() -> None:
    """``lines=True`` (``notes``): newlines kept as newlines, every other control character still escaped."""
    shown = escape(RAW, lines=True)
    assert shown.count("\n") == 1 and shown.endswith("evil\nsecond line")
    assert escape("a\r\nb", lines=True) == "a\\r\nb"


# ---- the DMCA checklist and the one reply (Q-92) --------------------------------------------------------------------


def test_dmca_missing_lists_the_absent_elements_in_order() -> None:
    assert dmca_missing(dict.fromkeys(ALL, True)) == []
    assert dmca_missing({}) == list(ALL)
    assert dmca_missing({"i": True, "iii": True, "vi": False}) == ["ii", "iv", "v", "vi"]


NON_IDENTIFYING = ("i", "v", "vi")
REPLY_CASES = [list(c) for n in (1, 2, 3) for c in combinations(NON_IDENTIFYING, n)]


@pytest.mark.parametrize("missing", REPLY_CASES, ids=["+".join(c) for c in REPLY_CASES])
def test_the_one_reply_is_due_when_only_i_v_or_vi_is_missing(missing: list[str]) -> None:
    """REQ-B2-21: (ii), (iii) and (iv) present (the work, the material, a contact), something else missing."""
    assert reply_due(missing) is True


NO_REPLY = [[], ["ii"], ["iii"], ["iv"], ["i", "ii"], ["v", "iii"], ["vi", "iv"], list(ALL)]


@pytest.mark.parametrize("missing", NO_REPLY, ids=["+".join(c) or "complete" for c in NO_REPLY])
def test_no_reply_is_due_when_ii_iii_or_iv_is_missing_or_nothing_is(missing: list[str]) -> None:
    assert reply_due(missing) is False


@pytest.mark.parametrize(
    ("received", "due"),
    [
        (datetime(2026, 12, 18, 15, 0, tzinfo=UTC), date(2026, 12, 22)),  # Friday -> Tuesday, over the weekend
        (datetime(2026, 12, 19, 9, 0, tzinfo=UTC), date(2026, 12, 22)),  # Saturday -> Tuesday
        (datetime(2026, 12, 20, 9, 0, tzinfo=UTC), date(2026, 12, 22)),  # Sunday -> Tuesday
        (datetime(2026, 12, 14, 9, 0, tzinfo=UTC), date(2026, 12, 16)),  # Monday -> Wednesday
        (datetime(2026, 12, 16, 23, 59, tzinfo=UTC), date(2026, 12, 18)),  # Wednesday -> Friday
        (datetime(2026, 12, 17, 9, 0, tzinfo=UTC), date(2026, 12, 21)),  # Thursday -> Monday
    ],
)
def test_the_reply_is_due_2_business_days_after_the_day_it_arrived(received: datetime, due: date) -> None:
    """§2.9 "Targets": 2 business days, Monday to Friday, counted in UTC."""
    assert reply_due_date(received) == due


def test_the_due_date_counts_from_the_utc_day() -> None:
    late_friday_west = datetime(2026, 12, 18, 20, 0, tzinfo=timezone(timedelta(hours=-5)))  # Saturday 01:00 UTC
    assert reply_due_date(late_friday_west) == date(2026, 12, 22)
    early_monday_east = datetime(2026, 12, 15, 1, 0, tzinfo=timezone(timedelta(hours=+5)))  # Sunday 20:00 UTC
    assert reply_due_date(early_monday_east) == date(2026, 12, 16)


def test_missing_lines_are_the_words_of_the_list() -> None:
    assert missing_lines(["i", "vi"]).split("\n") == [DMCA_ELEMENTS["i"], DMCA_ELEMENTS["vi"]]
    assert missing_lines(list(ALL)).split("\n") == list(DMCA_ELEMENTS.values())
    assert list(DMCA_ELEMENTS.values()) == [
        "(i) a signature",
        "(ii) the copyrighted work",
        "(iii) the material, with enough information to locate it",
        "(iv) contact information",
        "(v) a good-faith statement",
        "(vi) a statement of accuracy under penalty of perjury and of authority to act",
    ]


def test_reply_text_fills_the_id_the_date_and_the_missing_lines_and_leaves_the_signature() -> None:
    received = datetime(2026, 12, 18, 15, 4, 59, tzinfo=timezone(timedelta(hours=2)))
    text = reply_text(RID, received, ["i", "v"])
    assert text.startswith(f"Subject: Your notice {RID}: elements missing\n")
    assert "We received your notice on 2026-12-18 13:04 UTC." in text
    assert f"Missing:\n\n{DMCA_ELEMENTS['i']}\n{DMCA_ELEMENTS['v']}\n\nTo complete it" in text
    assert text.endswith("<the operator's name>, operator of Episteme search")  # §2.9's pre-entity line (Q-112)
    for filled in ("<request id>", "<date received, UTC>", "<one line for each missing element"):
        assert filled not in text
    # Nothing else of the template changes.
    assert (
        text.replace(str(RID), "<request id>")
        .replace("2026-12-18 13:04 UTC", "<date received, UTC>")
        .replace(
            f"{DMCA_ELEMENTS['i']}\n{DMCA_ELEMENTS['v']}",
            "<one line for each missing element, in the words of the list (i) to (vi) on our legal page>",
        )
        == REPLY_TEMPLATE
    )


# ---- the domain rule and the citation rule (Q-91; REQ-B2-22) --------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "domain", "inside"),
    [
        ("gazette.example", "gazette.example", True),
        ("news.gazette.example", "gazette.example", True),
        ("a.b.gazette.example", "gazette.example", True),
        ("Gazette.Example.", "gazette.example", True),
        ("evilgazette.example", "gazette.example", False),
        ("gazette.example.evil.test", "gazette.example", False),
        ("tribune.test", "gazette.example", False),
        ("gazette.example", "news.gazette.example", False),
    ],
)
def test_in_domain_is_the_domain_or_a_subdomain_never_a_suffix_trick(host: str, domain: str, inside: bool) -> None:
    assert in_domain(host, domain) is inside


def _cited(
    kind: LegalKind = LegalKind.PUBLISHER, *, state: LegalState = LegalState.ACCEPTED, dmarc: str = "pass",
    domain: str = "gazette.example", urls: tuple[str, ...] = (), effect: str = "ai_off",
) -> CitedRequest:  # fmt: skip
    """A cited request; a publisher request records its DMARC result and the effect it asked for."""
    publisher = kind is LegalKind.PUBLISHER
    verification: dict[str, Any] = {"method": "dmarc", "domain": domain, "dmarc": dmarc} if publisher else {}
    statements: dict[str, Any] = {"scope": "host", "effect": effect} if publisher else {}
    return CitedRequest(RID, kind, state, urls, verification, statements)


@pytest.mark.parametrize("state", [s for s in LegalState if s is not LegalState.ACCEPTED])
def test_only_an_accepted_request_is_cited(state: LegalState) -> None:
    with pytest.raises(LegalError, match="only an accepted request"):
        check_citation(_cited(state=state), hosts=["gazette.example"], basis="publisher_request")


@pytest.mark.parametrize("dmarc", ["fail", "none", ""])
def test_a_publisher_request_without_a_dmarc_pass_is_refused(dmarc: str) -> None:
    with pytest.raises(LegalError, match="DMARC pass"):
        check_citation(_cited(dmarc=dmarc), hosts=["gazette.example"], basis="publisher_request")
    with pytest.raises(LegalError, match="DMARC pass"):
        check_citation(_cited(dmarc=dmarc, effect="crawl_blocked"), hosts=["gazette.example"], flag="crawl_blocked")


def test_a_publisher_request_acts_only_inside_its_verified_domain() -> None:
    check_citation(_cited(), hosts=["gazette.example"], basis="publisher_request")
    check_citation(_cited(), hosts=["news.gazette.example"], basis="publisher_request", effect="ai_off")
    check_citation(_cited(effect="crawl_blocked"), hosts=["gazette.example"], flag="crawl_blocked")
    for hosts in (["evilgazette.example"], ["tribune.test"], ["gazette.example", "tribune.test"], []):
        with pytest.raises(LegalError, match="outside its verified domain"):
            check_citation(_cited(), hosts=hosts, basis="publisher_request")
    with pytest.raises(LegalError, match="outside its verified domain"):
        check_citation(_cited(domain=""), hosts=["gazette.example"], basis="publisher_request")


@pytest.mark.parametrize(
    ("kind", "wrong", "right", "effect"),
    [
        (LegalKind.PUBLISHER, "dmca_notice", "publisher_request", "remove"),
        (LegalKind.DMCA, "publisher_request", "dmca_notice", "remove"),
        (LegalKind.PRIVACY, "policy", "privacy_request", "remove"),
        (LegalKind.AI_OUTPUT, "publisher_request", "policy", "ai_off"),
        (LegalKind.OTHER, "dmca_notice", "legal_order", "remove"),
    ],
)
def test_the_basis_must_match_the_kind(kind: LegalKind, wrong: str, right: str, effect: str) -> None:
    cited = _cited(kind, urls=("https://gazette.example/a",), effect=effect)
    with pytest.raises(LegalError, match="is cited with basis"):
        check_citation(cited, hosts=["gazette.example"], basis=wrong, effect=effect,
                       url_keys=["gazette.example/a"], target_keys=["gazette.example/a"])  # fmt: skip
    check_citation(cited, hosts=["gazette.example"], basis=right, effect=effect,
                   url_keys=["gazette.example/a"], target_keys=["gazette.example/a"])  # fmt: skip


def test_a_dmca_notice_removes_only_the_urls_it_lists() -> None:
    dmca = _cited(LegalKind.DMCA, urls=("https://gazette.example/a",))
    keys, targets = ["gazette.example/a"], ["gazette.example/a", "gazette.example/b"]
    check_citation(dmca, hosts=["gazette.example"], basis="dmca_notice", effect="remove", url_keys=keys,
                   target_keys=targets)  # fmt: skip
    with pytest.raises(LegalError, match="removes only the URLs it lists"):
        check_citation(dmca, hosts=["gazette.example"], basis="dmca_notice", effect="ai_off", url_keys=keys,
                       target_keys=targets)  # fmt: skip
    with pytest.raises(LegalError, match="removes only the URLs it lists"):
        check_citation(dmca, hosts=["gazette.example"], basis="dmca_notice", effect="remove",
                       url_keys=["gazette.example/c"], target_keys=["gazette.example/a"])  # fmt: skip
    with pytest.raises(LegalError, match="removes only the URLs it lists"):  # a host or prefix scope has no url_key
        check_citation(dmca, hosts=["gazette.example"], basis="dmca_notice", effect="remove", url_keys=[],
                       target_keys=["gazette.example/a"])  # fmt: skip


@pytest.mark.parametrize("kind", [LegalKind.DMCA, LegalKind.PRIVACY])
def test_an_outlet_flag_cannot_cite_a_dmca_notice_or_a_privacy_request(kind: LegalKind) -> None:
    with pytest.raises(LegalError, match="not on an outlet flag"):
        check_citation(_cited(kind), hosts=["gazette.example"], flag="crawl_blocked")


@pytest.mark.parametrize("kind", [LegalKind.AI_OUTPUT, LegalKind.OTHER])
def test_an_outlet_flag_may_cite_an_ai_output_report_or_another_demand(kind: LegalKind) -> None:
    check_citation(_cited(kind), hosts=["gazette.example"], flag="summary_disabled")


# ---- §2.9 "Effects available": a citing action does only what the demand asked for ----------------------------------

GAZETTE = ["gazette.example"]


@pytest.mark.parametrize("recorded", ["remove", "ai_off", "blurb_off", "crawl_blocked"])
def test_a_publisher_request_is_cited_only_for_the_effect_it_recorded(recorded: str) -> None:
    cited = _cited(effect=recorded)
    for effect in ("remove", "ai_off", "blurb_off"):
        if effect == recorded:
            check_citation(cited, hosts=GAZETTE, basis="publisher_request", effect=effect)
        else:
            with pytest.raises(LegalError, match=f"asks for {recorded}, not {effect}"):
                check_citation(cited, hosts=GAZETTE, basis="publisher_request", effect=effect)
    for flag in ("crawl_blocked", "blurb_off", "summary_disabled"):
        if flag == recorded:
            check_citation(cited, hosts=GAZETTE, flag=flag)
        else:
            with pytest.raises(LegalError, match=f"asks for {recorded}, not {flag}"):
                check_citation(cited, hosts=GAZETTE, flag=flag)


def test_a_publisher_request_that_recorded_ai_off_is_not_cited_for_remove_or_crawl_blocked() -> None:
    with pytest.raises(LegalError, match="asks for ai_off, not remove"):
        check_citation(_cited(effect="ai_off"), hosts=GAZETTE, basis="publisher_request", effect="remove")
    with pytest.raises(LegalError, match="asks for ai_off, not crawl_blocked"):
        check_citation(_cited(effect="ai_off"), hosts=GAZETTE, flag="crawl_blocked")


def test_a_publisher_request_without_a_recorded_effect_is_cited_for_nothing() -> None:
    bare = CitedRequest(RID, LegalKind.PUBLISHER, LegalState.ACCEPTED, (),
                        {"method": "dmarc", "domain": "gazette.example", "dmarc": "pass"})  # fmt: skip
    assert bare.statements == {}
    with pytest.raises(LegalError, match="no recorded effect"):
        check_citation(bare, hosts=GAZETTE, basis="publisher_request", effect="ai_off")


def test_a_privacy_request_is_cited_only_to_remove() -> None:
    privacy = _cited(LegalKind.PRIVACY)
    check_citation(privacy, hosts=GAZETTE, basis="privacy_request", effect="remove")
    for effect in ("ai_off", "blurb_off"):
        with pytest.raises(LegalError, match=f"asks for remove, not {effect}"):
            check_citation(privacy, hosts=GAZETTE, basis="privacy_request", effect=effect)


def test_an_ai_output_report_is_cited_only_for_ai_off_or_summary_disabled() -> None:
    report = _cited(LegalKind.AI_OUTPUT)
    check_citation(report, hosts=GAZETTE, basis="policy", effect="ai_off")
    check_citation(report, hosts=GAZETTE, flag="summary_disabled")
    for effect in ("remove", "blurb_off"):
        with pytest.raises(LegalError, match=f"not {effect}"):
            check_citation(report, hosts=GAZETTE, basis="policy", effect=effect)
    for flag in ("crawl_blocked", "blurb_off"):
        with pytest.raises(LegalError, match=f"not {flag}"):
            check_citation(report, hosts=GAZETTE, flag=flag)


def test_another_demand_is_cited_for_any_effect_or_flag() -> None:
    other = _cited(LegalKind.OTHER)
    for effect in ("remove", "ai_off", "blurb_off"):
        check_citation(other, hosts=GAZETTE, basis="legal_order", effect=effect)
    for flag in ("crawl_blocked", "blurb_off", "summary_disabled"):
        check_citation(other, hosts=GAZETTE, flag=flag)


def test_the_transitions_are_section_2_9s() -> None:
    """§2.9 "States": received ⇄ needs_info; either → accepted or rejected; those → closed; closed is final."""
    r, n, a, j, c = (LegalState.RECEIVED, LegalState.NEEDS_INFO, LegalState.ACCEPTED, LegalState.REJECTED,
                     LegalState.CLOSED)  # fmt: skip
    assert dict(TRANSITIONS) == {r: {n, a, j}, n: {r, a, j}, a: {c}, j: {c}, c: set()}
