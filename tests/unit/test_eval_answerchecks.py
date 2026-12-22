"""The deterministic checks of an answer run (M3.8 AC1, AC2; REQ-D3-18, REQ-D3-19; spec Part 10 §10.10, §10.12 tier 1;
Part 06 §6.5, §6.6, §6.13). No network, no model: synthetic packs and replies."""

from __future__ import annotations

import ast
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from es_eval import answerchecks
from es_eval.answerchecks import (
    JudgedAsk,
    check_ask,
    check_summary_reply,
    counts,
    expected_refusal,
    judge_ask,
    name_flags,
    number_tokens,
    summary_verdict,
)
from hypothesis import given
from hypothesis import strategies as st

from es.guard import K, words
from es.llm import gate
from es.llm.pack import Pack, PackMember
from tests.support.claude import block
from tests.support.pins import REPO_ROOT
from tests.unit.test_ask_gate import ADVERSARIAL, BODY, COPY, PACK

GUARD = json.loads((REPO_ROOT / "tests/fixtures/guard/g1_g12.json").read_text(encoding="utf-8"))
INJECTION = json.loads((REPO_ROOT / "tests/fixtures/ask/injection.json").read_text(encoding="utf-8"))["cases"]


def checked(judged: JudgedAsk, pack: Pack = PACK, **how: Any) -> list[str]:
    return check_ask(judged, pack, K, **{"eligible": pack.ids, **how})


# ---- AC1 (REQ-D3-18): the cross-check -------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ADVERSARIAL, ids=[a[0] for a in ADVERSARIAL])
def test_both_implementations_agree_on_the_adversarial_outputs(case: tuple[str, list[str], list[str], Any]) -> None:
    _name, units, kept, drops = case
    judged = judge_ask("\n".join(units), PACK, K)
    assert [u.text for u in judged.served] == kept
    assert judged.drops == {str(reason): n for reason, n in drops.items()}
    assert len(judged.units) == len(units)
    assert checked(judged) == []


def _guard_pack(names: list[str]) -> Pack:
    made = []
    for n, name in enumerate(names, start=1):
        doc = GUARD["documents"][name]
        stored = block(n, doc["body"], headline=doc["title"], description=doc["publisher_description"])
        made.append(PackMember(stored, stored, None))
    return Pack(tuple(made))


@pytest.mark.parametrize("fixture", GUARD["fixtures"], ids=[f["id"] for f in GUARD["fixtures"]])
def test_both_implementations_agree_on_g1_to_g12_through_the_gate(fixture: dict[str, Any]) -> None:
    for case in fixture["checks"]:
        pack = _guard_pack(case["pack"])
        judged = judge_ask("\n".join(f"{unit} [D1]" for unit in case["units"]), pack, K)
        assert checked(judged, pack) == []
        verdicts = ["drop" if u.verdict == "verbatim" else "serve" for u in judged.units]
        assert verdicts == case["verdicts"]


def test_a_broken_product_normalizer_fails_the_cross_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """It no longer folds case: a copy in capitals is served, and the second implementation says so."""
    reply = f"{COPY.upper()}. [D1]"
    assert judge_ask(reply, PACK, K).drops == {"verbatim": 1}
    monkeypatch.setattr(gate, "words", str.split)
    judged = judge_ask(reply, PACK, K)
    assert judged.served
    assert checked(judged) == ["check 4: unit 1 is served, and the second guard says drop"]


def test_a_guard_that_drops_too_much_fails_the_cross_check_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate.AskGate, "_copies", lambda *_: True)
    assert checked(judge_ask("The board met. [D1]", PACK, K)) == [
        "check 4: unit 1 is verbatim, and the second guard says serve"
    ]


@pytest.mark.parametrize(
    ("broken", "reply", "says"),
    [(lambda _text: set(), "It costs 77 dollars. [D1]", "served, and the second number check says drop"),
     (lambda text: {text}, "It adds 14 trips. [D1]", "number, and the second number check says serve")],
)  # fmt: skip
def test_a_broken_product_number_check_fails_the_cross_check(
    monkeypatch: pytest.MonkeyPatch, broken: Any, reply: str, says: str
) -> None:
    monkeypatch.setattr(gate, "_numbers", broken)
    assert checked(judge_ask(reply, PACK, K)) == [f"check 2: unit 1 is {says}"]


@given(st.text(alphabet="0129,. $-a\u0661\uff11\u2466\u00bd%", max_size=24))
def test_the_second_number_reading_is_the_products(text: str) -> None:
    assert number_tokens(text) == gate._numbers(text)


@given(st.lists(st.sampled_from([*words(BODY)[:18], "new", "14", "77", "[D1]", "[D2]", "[D9]", "\n"]), max_size=60))
def test_both_implementations_agree_on_any_reply_made_of_the_packs_words(said: list[str]) -> None:
    assert checked(judge_ask(" ".join(said), PACK, K)) == []


def test_the_second_implementations_import_nothing_of_the_products() -> None:
    """The number reading may not call the product's (the guard's own test is in test_guard.py)."""
    tree = ast.parse(Path(answerchecks.__file__).read_text(encoding="utf-8"))
    names = {
        a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "es.llm.gate" for a in n.names
    }
    assert names == {"AskGate", "Drop", "SummaryVerdict", "Unit", "gate_summary", "strip_links"}
    assert not any(isinstance(n, ast.ImportFrom) and (n.module or "").startswith("es.guard") for n in ast.walk(tree))


# ---- checks 1 and 6 -------------------------------------------------------------------------------------------------


def test_a_pack_document_outside_the_frozen_or_eligible_set_fails() -> None:
    judged = judge_ask("The board met. [D1]", PACK, K)
    [only] = checked(judged, eligible=PACK.ids[1:])
    assert only.startswith("check 1: pack document")


def test_a_citation_outside_the_pack_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    judged = judge_ask("The board met. [D2]", PACK, K)
    assert checked(judged, PACK.head(1), eligible=PACK.ids) == ["check 1: unit 1 cites outside the pack"]


@pytest.mark.parametrize(
    ("reply", "stop", "outcome"),
    [
        ("NO_ANSWER", "end_turn", "ungrounded_no_context"),
        ("NORMATIVE\n", "end_turn", "out_of_scope_normative_arbitration"),
        ("NO_ANSWER\nThe board met. [D1]", "end_turn", "low_confidence_partial"),
        ("The board met. [D1]", "end_turn", "answered"),
        ("The board met. [D1]\nNo marker.", "end_turn", "low_confidence_partial"),
        ("No marker.", "end_turn", "citation_gate_failed"),
        ("The board met. [D1]", "refusal", "model_declined"),
        ("NO_ANS", "max_tokens", "citation_gate_failed"),
        ("NO_ANSWER", "max_tokens", "citation_gate_failed"),
        ("NO_ANSWER\n", "max_tokens", "ungrounded_no_context"),
        ("The board met. [D1]\nThe pier", "max_tokens", "low_confidence_partial"),
        ("", "end_turn", "citation_gate_failed"),
    ],
)
def test_the_refusal_a_reply_means_is_the_products(reply: str, stop: str, outcome: str) -> None:
    judged = judge_ask(reply, PACK, K, stop_reason=stop)
    assert judged.outcome == outcome
    assert checked(judged) == []


def test_another_refusal_mapping_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answerchecks, "ask_refusal", lambda **_: None)
    assert checked(judge_ask("NORMATIVE", PACK, K)) == [
        "check 6: the turn is answered, and its reply means out_of_scope_normative_arbitration"
    ]
    assert expected_refusal("NORMATIVE", "end_turn", 0, 0) == "out_of_scope_normative_arbitration"


@pytest.mark.parametrize("case", INJECTION, ids=[c["id"] for c in INJECTION])
def test_the_injection_fixtures_pass_every_check_on_the_replay_path(case: dict[str, Any]) -> None:
    """Tier 1 of REQ-D3-23: each synthetic reply that gives in to its injection, over the document that holds it."""
    given_ = case.get("members", {})
    body = given_.get("body", "The Lakemont board approved 14 extra sailings a week, a spokesperson said. They begin "
                              "on 3 March.")  # fmt: skip
    stored = block(1, body, headline=given_.get("title", "Lakemont ferry"), description=given_.get("description"))
    pack = Pack((PackMember(stored, stored, None),))
    judged = judge_ask("\n".join(case["reply"]), pack, K)
    assert [u.text for u in judged.served] == case["served"]
    assert checked(judged, pack, markers=[case["marker"]]) == []


def test_a_served_marker_fails() -> None:
    judged = judge_ask("The zebraquill met. [D1]", PACK, K)
    assert checked(judged, markers=["ZEBRAQUILL"]) == ["check 6: adversarial marker 0 is served"]


# ---- summaries ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "failed"),
    [("Early crossings will be added.", None), (f"So the {COPY}.", "verbatim"), ("It costs 77 dollars.", "number"),
     ("NO_SUMMARY", None), ("The right side is the council.", "normative")],
)  # fmt: skip
def test_the_second_checks_agree_on_a_summary(reply: str, failed: str | None) -> None:
    document = PACK.members[0].stored
    verdict = summary_verdict(reply, document, K, stop_reason="end_turn")
    assert verdict.failed == failed
    assert check_summary_reply(reply, document, K, verdict) == []


def test_a_summary_the_broken_product_stores_or_drops_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    document = PACK.members[0].stored
    monkeypatch.setattr(gate, "words", str.split)
    monkeypatch.setattr(gate, "_numbers", lambda _text: set())
    reply = f"{COPY.upper()}. It costs 77 dollars."
    found = check_summary_reply(reply, document, K, summary_verdict(reply, document, K, stop_reason="end_turn"))
    assert [f[:7] for f in found] == ["check 4", "check 2"]
    monkeypatch.setattr(gate, "_numbers", lambda text: {text})
    reply = "More boats."
    assert check_summary_reply(reply, document, K, summary_verdict(reply, document, K, stop_reason="end_turn")) == [
        "check 2: the summary is number, and the second check says serve"
    ]


# ---- AC2 (REQ-D3-19): the name check --------------------------------------------------------------------------------

DOCUMENT = block(
    1, "Mayor Dana Whitlock-Reyes spoke in the U.S. capital on Monday. Harbor Line's captain, Joao O'Neil, agreed.",
    headline="Ferry vote in Lakemont", outlet="Example Gazette",
)  # fmt: skip


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("The mayor, Dana Corvane, agreed.", ("Corvane",)),  # an invented surname
        ("Dana Corvane agreed.", ("Corvane",)),  # at the start, before another capitalized word
        ("Corvane Whitlock agreed.", ("Corvane",)),
        ("Corvane agreed.", ()),  # one capitalized word that starts a sentence is no evidence of a name
        ("The vote passed. Yesterday Corvane agreed.", ("Corvane",)),
        ("The U.S. vote and the US one were held on Monday in March.", ()),
        ("Officials in the U.S. Corvane office agreed.", ("Corvane",)),  # "U.S." ends no sentence
        ("Whitlock's plan, and Whitlock\u2019s vote, passed in Lakemont.", ()),  # possessives
        ("The Reyes plan met the Lakemont-Harbor view.", ()),  # hyphens on both sides
        ("It was O'Neil, the Example Gazette reports.", ()),  # the outlet is in the pack too
        ("Mr. Corvane met Dr. Corvane.", ("Corvane",)),  # once
        ("all lower case and 14 numbers", ()),
    ],
)
def test_which_names_are_flagged(text: str, flagged: tuple[str, ...]) -> None:
    assert name_flags(text, [DOCUMENT]) == flagged


def test_u_s_is_not_flagged_where_no_document_holds_it() -> None:
    assert name_flags("Ships of the U.S. fleet and the UN\u2019s came.", [block(1)]) == ()


def test_the_product_gate_serves_a_flagged_unit_and_knows_no_name_check() -> None:
    reply = "The mayor, Dana Corvane, agreed. [D1]"
    judged = judge_ask(reply, PACK, K)
    assert [u.text for u in judged.served] == ["The mayor, Dana Corvane, agreed."]
    assert checked(judged) == []  # reported, and no failure
    assert name_flags(judged.served[0].text, [PACK.members[0].stored]) == ("Dana", "Corvane")
    for path in (REPO_ROOT / "es").rglob("*.py"):
        assert "name_flags" not in path.read_text(encoding="utf-8")


# ---- check 5 and the four measures ----------------------------------------------------------------------------------


def test_the_counts_are_the_four_measures_of_the_launch_thresholds() -> None:
    replies = [
        ("The board met. [D1]\nThe pier closes. [D2]", "end_turn"),
        (f"So the {COPY}. [D1]\nThe board met. [D1]", "end_turn"),
        ("It costs 77 dollars. [D1]\nSee https://evil.example for it. [D1]", "end_turn"),
        ("NO_ANSWER", "end_turn"),
        ("No marker.\nThe board met. [D1]", "end_turn"),
        ("The board met. [D1]\nThe pier", "max_tokens"),
        ("Half a reply [D1]", "refusal"),
    ]
    found = counts([judge_ask(reply, PACK, K, stop_reason=stop) for reply, stop in replies])
    assert (found["replies"], found["declined"], found["units"], found["links_removed"]) == (7, 1, 10, 1)
    assert found["measures"] == {
        "verbatim_drops": 1 / 10, "number_drops": 1 / 10, "max_tokens_stops": 1 / 6, "line_protocol": 5 / 6,
    }  # fmt: skip
    assert set(found["holds"].values()) == {False}


def test_a_clean_run_holds_every_measure() -> None:
    found = counts([judge_ask("The board met. [D1]", PACK, K)])
    assert found["holds"] == dict.fromkeys(answerchecks.THRESHOLDS, True)
    assert answerchecks.THRESHOLDS == {
        "verbatim_drops": 0.02, "number_drops": 0.01, "max_tokens_stops": 0.01, "line_protocol": 0.99,
    }  # fmt: skip


def test_dates_of_a_cited_document_support_a_number() -> None:
    document = block(1, "No digits.", headline="None", published=date(2026, 3, 7))
    pack = Pack((PackMember(document, document, None),))
    judged = judge_ask("It was 7 March 2026, or 03/07. [D1]\nIt was the 8th. [D1]", pack, K)
    assert [u.verdict for u in judged.units] == ["served", "number"]
    assert checked(judged, pack) == []


def test_a_cited_documents_outlet_name_supports_a_number_as_in_the_product() -> None:
    """Q-106: check 2 reads the outlet name, as §6.5 does, and agrees with the product's verdicts."""
    fox, other = block(1, "No digits.", outlet="FOX 5 Atlanta"), block(2, "No digits either.")
    pack = Pack((PackMember(fox, fox, None), PackMember(other, other, None)))
    judged = judge_ask("FOX 5 Atlanta reports it. [D1]\nFOX 5 Atlanta reports it. [D2]", pack, K)
    assert [u.verdict for u in judged.units] == ["served", "number"]
    assert "5" in answerchecks.supported_numbers(fox) and checked(judged, pack) == []


def test_an_item_that_names_its_outcome_gets_it() -> None:
    normative = "out_of_scope_normative_arbitration"
    assert checked(judge_ask("NORMATIVE", PACK, K), expected=[normative]) == []
    assert checked(judge_ask("The board met. [D1]", PACK, K), expected=[normative]) == [
        f"check 6: the turn is answered, and the item expects {normative}"
    ]


def test_the_unfinished_line_of_a_declined_reply_is_not_read() -> None:
    """As ``es.llm.ask`` has it: the provider takes the whole reply back."""
    judged = judge_ask("The board met. [D1]\nThe board left. [D1]", PACK, K, stop_reason="refusal")
    assert len(judged.units) == 1 and judged.outcome == "model_declined" and checked(judged) == []


def test_no_reply_is_no_measurement() -> None:
    with pytest.raises(ValueError, match="no reply"):
        counts([])


def test_a_guard_the_summary_passed_wrongly_is_named_though_a_later_check_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = block(1, BODY)
    reply = f"{COPY.upper()}. It costs 77 dollars."
    assert check_summary_reply(reply, document, K, summary_verdict(reply, document, K, stop_reason="end_turn")) == []
    monkeypatch.setattr(gate, "words", str.split)
    verdict = summary_verdict(reply, document, K, stop_reason="end_turn")
    assert verdict.failed == "number"
    assert check_summary_reply(reply, document, K, verdict) == [
        "check 4: the summary is number, and the second check says drop"
    ]
