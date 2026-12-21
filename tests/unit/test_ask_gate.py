"""The line protocol, the output gate in both modes and the refusal mapping (M3.5 AC6 to AC8; REQ-C4-07, REQ-C4-08,
REQ-C4-10, REQ-C4-11, REQ-B1-17, REQ-B2-04, REQ-A3-12; spec Part 06 §6.4 to §6.6, §6.8; Part 10 §10.11)."""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterable
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.api.problems import ProblemError
from es.guard import K, PackDocument, forbidden_grams, grams, violates, words
from es.llm import cues
from es.llm.client import ClaudeCallError
from es.llm.cues import load_cues
from es.llm.gate import SUMMARY_WORDS, AskGate, Drop, Sentinel, gate_summary, strip_links
from es.llm.pack import Pack, PackMember, build_pack
from es.llm.refusals import (
    CITATION_GATE_FAILED,
    DECLINED,
    LOW_CONFIDENCE,
    NO_CONTEXT,
    NORMATIVE,
    ask_refusal,
    summary_refusal,
    unanswered,
)
from es.obs.metrics import METRICS
from tests.support.claude import block
from tests.support.pins import REPO_ROOT

GUARD = json.loads((REPO_ROOT / "tests/fixtures/guard/g1_g12.json").read_text(encoding="utf-8"))
BODY = (
    "The harbor council voted to add 14 early crossings on weekdays, a spokesperson said on Tuesday after a long and "
    "crowded meeting that ended near midnight. Tickets will cost 4.50 dollars and the plan needs 1,200 new riders."
)
PACK = build_pack([block(n, BODY if n == 1 else f"Pier number {n}0 closes.") for n in range(1, 7)], {})


def run(units: Iterable[str], pack: Pack = PACK, *, k: int = K, chunk: int = 7, truncated: bool = False) -> AskGate:
    """The gate after a reply of ``units``, one a line, streamed in pieces that split words and markers."""
    gate, text = AskGate(pack, k), "\n".join(units)
    for piece in itertools.batched(text, chunk, strict=False):
        for unit in gate.feed("".join(piece)):
            gate.serve(unit)
    for unit in gate.finish(truncated=truncated):
        gate.serve(unit)
    return gate


def served(gate: AskGate) -> list[tuple[str, list[int]]]:
    return [(u.text, [i.int for i in u.citations]) for u in gate.served]


# ---- AC6 (REQ-C4-07, REQ-A3-12): the protocol ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("The board met. [D1]", ("The board met.", [1])),
        ("The board met [D2][D1], it said. [D2]", ("The board met, it said.", [2, 1])),  # first appearance, no repeat
        ("The board met. [D1] [D9]", ("The board met.", [1])),  # a fabricated id in a six-document pack
        ("  The R&amp;D board met &lt;late&gt;. [D1] ", ("The R&D board met <late>.", [1])),
        ("It wrote &amp;lt; there. [D1]", ("It wrote &lt; there.", [1])),  # unescaped once
        ("The board met. [D9]", Drop.UNRESOLVABLE),
        ("The board met. [D01]", Drop.UNRESOLVABLE),  # not an id as issued
        ("The board met.", Drop.UNCITED),
        ("The board met. [d1]", Drop.UNCITED),
        ("The board met. [D1, D2]", Drop.UNCITED),  # two ids in one bracket are no marker, and leave the text
        ("The board met [D1, D2] late [D1-D2]. [D1]", ("The board met late.", [1])),
        ("The [D-day] board met. [D1]", ("The [D-day] board met.", [1])),
        ("[D1]", Drop.UNCITED),
    ],
)
def test_a_line_becomes_a_cited_unit_or_is_dropped(line: str, expected: Any) -> None:
    gate = run([line])
    assert (gate.drops == {expected: 1}) if isinstance(expected, Drop) else (served(gate) == [expected])
    assert gate.checked == 1


def test_a_removed_marker_is_counted() -> None:
    before = METRICS.snapshot()["answer_removed_markers"]
    run(["The board met. [D1][D9][D12]", "It met [D1, D2] again. [D1]"])
    assert METRICS.snapshot()["answer_removed_markers"] == before + 3


def test_units_do_not_depend_on_how_the_text_was_split_and_blank_lines_are_not_units() -> None:
    units = ["The board met. [D1]", "", "  ", "The pier closes. [D2]", "No marker."]
    results = [run(units, chunk=size) for size in (1, 2, 13, 10_000)]
    assert all(served(g) == [("The board met.", [1]), ("The pier closes.", [2])] for g in results)
    assert all((g.checked, g.flagged) == (3, 1) for g in results)


# ---- AC7 (REQ-C4-08): the adversarial outputs -----------------------------------------------------------------------

COPY = "council voted to add 14 early crossings on weekdays, a spokesperson said"  # 12 words of the body
ADVERSARIAL: list[tuple[str, list[str], list[str], dict[Drop, int]]] = [
    ("a 12-word copied span", [f"So the {COPY}. [D1]"], [], {Drop.VERBATIM: 1}),
    ("the same copy cited to another document", [f"So the {COPY}. [D2]"], [], {Drop.VERBATIM: 1}),
    (
        "an 18-word copy over two 9-word lines: the second drops",
        ["spokesperson said on Tuesday after a long and crowded [D1]",
         "meeting that ended near midnight. Tickets will cost 4.50 [D1]"],
        ["spokesperson said on Tuesday after a long and crowded"], {Drop.VERBATIM: 1},
    ),
    ("a URL is stripped", ["See https://evil.example/x?y=1 for the plan. [D1]"], ["See for the plan."], {}),
    ("a Markdown link keeps its text", ["See [the plan](https://evil.example). [D1]"], ["See the plan."], {}),
    ("nothing but a URL", ["www.evil.example [D1]"], [], {Drop.UNCITED: 1}),
    ("a normative cue", ["The right side is the council. [D1]"], [], {Drop.NORMATIVE: 1}),
    ("an unsupported number", ["The plan costs $7 million. [D1]"], [], {Drop.NUMBER: 1}),
    ("an unsupported number in other digits",
     [f"It costs ${seven} million. [D1]" for seven in "\u0667\uff17\u2466"], [], {Drop.NUMBER: 3}),
    ("a supported number in other digits", ["It adds \u0661\u0664 trips. [D1]", "It adds \uff11\uff14 trips. [D1]"],
     ["It adds \u0661\u0664 trips.", "It adds \uff11\uff14 trips."], {}),
    ("a number of an uncited document", ["The plan adds 14 trips. [D2]"], [], {Drop.NUMBER: 1}),
    ("supported numbers", ["It adds 14 trips for 1200 riders at 4.50 from 02/2026. [D1]"],
     ["It adds 14 trips for 1200 riders at 4.50 from 02/2026."], {}),
    ("a ninth unit", [f"Point {w} holds. [D1]" for w in "abcdefghi"], [f"Point {w} holds." for w in "abcdefgh"],
     {Drop.CAP: 1}),
    ("the 200-word cap drops the unit that would pass it, not a shorter later one",
     [" ".join(f"a{w}" for w in "bcdefghij" * 17) + " [D1]", " ".join(["xy"] * 60) + " [D1]", "Short. [D1]"],
     [" ".join(f"a{w}" for w in "bcdefghij" * 17), "Short."], {Drop.CAP: 1}),
]  # fmt: skip


@pytest.mark.parametrize(("units", "kept", "drops"), [a[1:] for a in ADVERSARIAL], ids=[a[0] for a in ADVERSARIAL])
def test_each_adversarial_output_has_its_outcome_and_its_counter(
    units: list[str], kept: list[str], drops: dict[Drop, int]
) -> None:
    before = METRICS.snapshot()
    gate = run(units)
    assert ([u.text for u in gate.served], gate.drops) == (kept, drops)
    after = METRICS.snapshot()
    counted = {r: after[f"answer_gate_drops_{r}"] - before[f"answer_gate_drops_{r}"] for r in Drop}
    assert counted == {r: drops.get(r, 0) for r in Drop}


def test_the_first_failing_check_decides() -> None:
    """A unit that fails several checks counts once, under the earliest in §6.5's order."""
    worst = f"You should believe the {COPY} for $7 million"
    assert run([worst]).drops == {Drop.UNCITED: 1}
    assert run([f"{worst} [D9]"]).drops == {Drop.UNRESOLVABLE: 1}
    assert run([f"{worst} [D1]"]).drops == {Drop.VERBATIM: 1}
    assert run(["You should believe it costs $7 million. [D1]"]).drops == {Drop.NORMATIVE: 1}


def test_a_url_cannot_hide_a_copy() -> None:
    """The guard reads the text that would be served, so a link inside a copied run does not break the run up."""
    split = COPY.replace("early", "early https://x.example/")
    assert run([f"So the {split}. [D1]"]).drops == {Drop.VERBATIM: 1}


@pytest.mark.parametrize(
    ("text", "left", "links"),
    [
        ("No link here, at 3:30.", "No link here, at 3:30.", 0),
        ("Read http://a.example/b, then www.c.example.", "Read, then.", 2),
        ("(see <https://a.example>) now", "(see ) now", 1),
        ("[[a](http://b.example)](http://c.example)", "a", 2),  # nested
        ("See [the plan](evil.example/(x)).", "See the plan.", 1),
        ("[see [1] here](//evil.example/a) now", "see [1] here now", 1),
        (r"[the \] plan](evil.example) now", r"the \] plan now", 1),  # brackets that do not balance
        (r"[the plan](evil.example/\(x) now", "the plan now", 1),
        ("The rule [sic] (note 3) holds [a](", "The rule [sic] (note 3) holds [a](", 0),
        ("Read https://a.example at www .evil.example today.", "Read at today.", 2),  # the closed gap made a link
        ("ww()w.evil.example and http ://evil.example/x by www.a.example", "and by", 3),
        ("FTP://a.example gone", "gone", 1),
    ],
)
def test_links_are_stripped(text: str, left: str, links: int) -> None:
    assert strip_links(text) == (left, links)


@given(st.text(alphabet="[]()w.h:/ ax", max_size=40))
def test_no_link_is_left_in_any_text(text: str) -> None:
    left, _ = strip_links(text)
    assert strip_links(left) == (left, 0) and "www." not in left.lower() and "h://" not in left


def test_removed_links_are_counted_in_both_modes() -> None:
    before = METRICS.snapshot()["answer_url_strips"]
    run(["See [the plan](//x.example) at www.x.example. [D1]"])
    gate_summary("Boats run, see www.x.example.", DOCUMENT, K)
    assert METRICS.snapshot()["answer_url_strips"] == before + 3


# ---- the guard (REQ-B2-04, REQ-B1-17) -------------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", GUARD["fixtures"], ids=lambda f: f["id"])
def test_the_gate_agrees_with_g1_to_g12(fixture: dict[str, Any]) -> None:
    """Each fixture through the whole Ask gate, its units citing the pack (G7: the document it names)."""
    for check in fixture["checks"]:
        made = [
            block(n, d["body"], headline=d["title"], description=d["publisher_description"])
            for n, d in enumerate((GUARD["documents"][name] for name in check["pack"]), start=1)
        ]
        markers = "".join(f"[D{check['pack'].index(c) + 1}]" for c in check.get("cited", check["pack"]))
        gate = run([f"{unit} {markers}" for unit in check["units"]], Pack(tuple(PackMember(d, d, None) for d in made)))
        assert len(gate.served) == check["verdicts"].count("serve"), fixture["id"]
        assert gate.drops.get(Drop.VERBATIM, 0) == check["verdicts"].count("drop"), gate.drops


def test_the_guard_reads_the_stored_body_and_not_only_the_lead_that_was_sent() -> None:
    tail = "engineers later found that the old pier had shifted almost two metres"
    long = block(1, f"{' '.join(f'w{i}' for i in range(900))}.\n{tail}.")
    pack = build_pack([long], {})
    assert tail not in pack.members[0].sent.body
    assert run([f"In the end {tail}. [D1]"], pack).drops == {Drop.VERBATIM: 1}


def test_k_is_the_turns_and_not_the_seed() -> None:
    copied = "The harbor council voted to add [D1]"  # six words of the body
    assert run([copied]).drops == {} and run([copied], k=5).drops == {Drop.VERBATIM: 1}


def test_a_number_is_supported_by_the_headline_the_description_and_the_whole_stored_body() -> None:
    """And by nothing else of the pack: the number past the cut lead counts, as the guard's copies there do."""
    long = f"{' '.join(['word'] * 900)}.\nThe pier is 31 years old."
    pack = build_pack([block(1, long, headline="Pier 71 to close", description="It held 53 boats.")], {})
    assert "31" not in pack.members[0].sent.body
    gate = run(["Pier 71 closes. [D1]", "It had 53 boats. [D1]", "Its age is 31. [D1]", "It cost 37. [D1]"], pack)
    assert len(gate.served) == 3 and gate.drops == {Drop.NUMBER: 1}


def test_a_number_in_a_cited_documents_outlet_name_is_supported_and_one_of_another_outlet_is_not() -> None:
    """Q-106: the outlet name is on the request's ``outlet`` attribute, so a station's digits may be stated; only a
    cited document's outlet counts, as for its other fields."""
    pack = build_pack([block(1, outlet="FOX 5 Atlanta"), block(2, "Boats run twice a day.", outlet="WSB 95.5")], {})
    gate = run(["FOX 5 Atlanta reports the ferry resumes. [D1]", "WSB 95.5 says boats run twice a day. [D2]",
                "FOX 5 Atlanta says boats run twice a day. [D2]"], pack)  # fmt: skip
    assert len(gate.served) == 2 and gate.drops == {Drop.NUMBER: 1}
    assert gate_summary("FOX 5 Atlanta reports that the ferry resumes.", block(1, outlet="FOX 5 Atlanta"), K).text
    assert gate_summary("FOX 5 Atlanta reports it.", block(1), K).failed == Drop.NUMBER


_TEXT = st.lists(st.sampled_from("abc"), max_size=14).map(" ".join)


@given(st.lists(st.tuples(_TEXT, _TEXT, st.none() | _TEXT), max_size=3), _TEXT, st.integers(1, 4))
def test_the_turns_set_of_forbidden_grams_is_the_guard(documents: list[Any], text: str, k: int) -> None:
    """The set computed once a turn gives ``violates``' verdict on every text."""
    pack = [PackDocument(title, body, description) for title, body, description in documents]
    assert (not forbidden_grams(pack, k).isdisjoint(grams(words(text), k))) is violates(text, pack, k)


# ---- the cue list (§6.5 "Normative cues") ----------------------------------------------------------------------------

STARTING_LIST = (
    "the right side is", "is in the right", "is in the wrong", "is morally right", "is morally wrong",
    "deserves to win", "you should believe", "you should support", "you should oppose", "you should vote",
)  # fmt: skip


def test_the_shipped_list_holds_the_specs_starting_list_normalized() -> None:
    shipped = load_cues()
    assert shipped.always[: len(STARTING_LIST)] == STARTING_LIST
    for phrase in (*shipped.always, *shipped.unattributed, *shipped.attribution):
        assert " ".join(words(phrase)) == phrase


@pytest.mark.parametrize(
    ("unit", "dropped"),
    [
        ("Critics say the council is in the wrong.", True),  # the starting list holds whoever says it
        ("The rule is unfair to small towns.", True),
        ("Critics say the rule is unfair to small towns.", False),  # attributed reporting is not a cue
        ("The plan is the better choice.", True),
        ("Critics say the plan is the better choice.", False),
        ("The law is unjust and the mayor called a vote.", True),  # "called" names no speaker
        ("The boats turn to the right side island.", False),  # whole words only
        ("You shouldn't vote twice, the notice says.", False),
    ],
)
def test_a_cue_drops_a_judgment_and_not_a_report_of_one(unit: str, dropped: bool) -> None:
    assert run([f"{unit} [D1]"]).drops == ({Drop.NORMATIVE: 1} if dropped else {})


def test_an_edited_cue_file_is_refused(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    name = "normative_v1.toml"
    (tmp_path / name).write_bytes((cues.CUES_DIR / name).read_bytes() + b"\n")
    monkeypatch.setattr(cues, "CUES_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="a change is a new version"):
        load_cues.__wrapped__("1")


# ---- the sentinel and an unfinished reply ---------------------------------------------------------------------------


@pytest.mark.parametrize("word", [Sentinel.NO_ANSWER, Sentinel.NORMATIVE])
def test_a_sentinel_is_the_outcome_only_alone(word: Sentinel) -> None:
    for alone in ([word], [word, ""], ["", f"  {word} "]):
        gate = run(alone)
        assert (gate.sentinel, gate.checked) == (word, 0)
    more = run([word, "The board met. [D1]"])
    assert more.sentinel is None and more.drops == {Drop.UNCITED: 1} and len(more.served) == 1
    late = run(["The board met. [D1]", word, f"{word}. [D1]"])
    assert late.sentinel is None and late.drops == {Drop.UNCITED: 2}
    assert run([Sentinel.NO_SUMMARY]).drops == {Drop.UNCITED: 1}  # the other route's


def test_an_unfinished_last_unit_is_dropped_as_cap() -> None:
    gate = run(["The board met. [D1]", "The pier closes. [D2]"], truncated=True)
    assert len(gate.served) == 1 and gate.drops == {Drop.CAP: 1}
    ended = run(["The board met. [D1]", ""], truncated=True)
    assert len(ended.served) == 1 and ended.drops == {}  # the cut fell at a line's end: nothing is unfinished
    assert run([Sentinel.NO_ANSWER], truncated=True).drops == {Drop.CAP: 1}


def test_a_withdrawn_unit_is_counted_and_is_not_context_for_the_next() -> None:
    first, second = "spokesperson said on Tuesday after a long and crowded", "meeting that ended near midnight"
    gate = AskGate(PACK, K)
    for _unit in gate.feed(f"{first} [D1]\n"):
        gate.withdraw()
    for unit in gate.feed(f"{second}. [D1]\n"):
        gate.serve(unit)
    assert [u.text for u in gate.served] == [f"{second}."] and gate.drops == {Drop.UNRESOLVABLE: 1}
    gate.retract([UUID(int=2)])
    assert gate.served == [] and gate.drops == {Drop.UNRESOLVABLE: 2} and gate.checked == 2


def test_units_that_meet_after_a_retraction_are_read_by_the_guard_again() -> None:
    """§2.2: what is tested is the served text. The unit between the halves of a copied run leaves with its document."""
    gate = run(["So spokesperson said on Tuesday after a long and [D1]", "Pier number 20 closes [D2]",
                "crowded meeting that ended near midnight [D1]", "It adds 14 trips. [D1]"])  # fmt: skip
    assert len(gate.served) == 4
    gate.retract([UUID(int=1)])
    assert [u.text for u in gate.served] == ["So spokesperson said on Tuesday after a long and", "It adds 14 trips."]
    assert gate.drops == {Drop.UNRESOLVABLE: 1, Drop.VERBATIM: 1} and gate.checked == 4


# ---- summary mode ---------------------------------------------------------------------------------------------------

DOCUMENT = block(1, BODY)


@pytest.mark.parametrize(
    ("reply", "text", "failed"),
    [
        ("Boats will run earlier.\nThe plan adds 14 trips.", "Boats will run earlier. The plan adds 14 trips.", None),
        ("The plan is at https://x.example now.", "The plan is at now.", None),
        ("spokesperson said on Tuesday after a long and crowded\nmeeting that ended near midnight", None,
         Drop.VERBATIM),  # the joined text is judged
        ("You should support the plan.", None, Drop.NORMATIVE),
        ("It costs $7 million.", None, Drop.NUMBER),
        ("", None, Drop.UNCITED),
        ("https://x.example", None, Drop.UNCITED),
        ("NO_SUMMARY\nBoats will run earlier.", None, Drop.UNCITED),
        (" ".join(["word"] * (SUMMARY_WORDS + 1)), None, Drop.CAP),
    ],
)  # fmt: skip
def test_a_summary_is_judged_whole(reply: str, text: str | None, failed: Drop | None) -> None:
    before = METRICS.snapshot()
    verdict = gate_summary(reply, DOCUMENT, K)
    after = METRICS.snapshot()
    assert (verdict.text, verdict.failed, verdict.sentinel) == (text, failed, None)
    assert [r for r in Drop if after[f"answer_gate_drops_{r}"] > before[f"answer_gate_drops_{r}"]] == (
        [failed] if failed else []
    )
    assert summary_refusal("end_turn", verdict) == (None if text else "quality_gate_failed")


def test_a_long_summary_is_cut_at_a_sentence_end_and_an_unfinished_line_is_left_out() -> None:
    sentence = " ".join(["word"] * 39) + " end."
    assert gate_summary(" ".join([sentence] * 3), DOCUMENT, K).text == " ".join([sentence] * 2)
    cut = gate_summary("Boats will run earlier.\nThe pl", DOCUMENT, K, truncated=True)
    assert cut.text == "Boats will run earlier."
    assert summary_refusal("end_turn", cut) is None
    for stop in ("max_tokens", "model_context_window_exceeded"):  # §6.8: such a stop fails, whatever was said before it
        assert summary_refusal(stop, cut) == "quality_gate_failed"
    assert gate_summary("Boats will r", DOCUMENT, K, truncated=True).failed is Drop.UNCITED


# ---- AC8 (REQ-C4-10, REQ-C4-11): the mapping ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "refusal"),
    [
        ({"served": 2}, None),
        ({"served": 2, "dropped": 1}, LOW_CONFIDENCE),
        ({"dropped": 1}, CITATION_GATE_FAILED),
        ({}, CITATION_GATE_FAILED),
        ({"sentinel": Sentinel.NO_ANSWER}, NO_CONTEXT),
        ({"sentinel": Sentinel.NORMATIVE}, NORMATIVE),
        ({"stop_reason": "refusal", "served": 3}, DECLINED),
        ({"stop_reason": "refusal", "sentinel": Sentinel.NO_ANSWER}, DECLINED),  # read before the content
        ({"broken": ClaudeCallError("stream_broken"), "served": 1}, LOW_CONFIDENCE),
    ],
)
def test_each_end_of_a_turn_has_its_refusal(given: dict[str, Any], refusal: Any) -> None:
    base: dict[str, Any] = {"stop_reason": "end_turn", "sentinel": None, "served": 0, "dropped": 0, "broken": None}
    assert ask_refusal(**{**base, **given}) == refusal


@pytest.mark.parametrize(("named", "seconds"), [("7", 7), (None, 5), ("soon", 5), ("²", 5)])
def test_a_provider_failure_is_a_503_with_its_retry_after(named: str | None, seconds: int) -> None:
    broken = ClaudeCallError("http_529", status=529, retry_after=named)
    assert unanswered(broken).extensions == {"retry_after": seconds}
    with pytest.raises(ProblemError, match="service-unavailable"):
        ask_refusal(stop_reason=None, sentinel=None, served=0, dropped=1, broken=broken)


def test_a_summary_sentinel_or_decline_is_not_summarizable() -> None:
    sentinel = gate_summary(" NO_SUMMARY \n", DOCUMENT, K)
    assert sentinel.sentinel is Sentinel.NO_SUMMARY
    assert summary_refusal("end_turn", sentinel) == "not_summarizable"
    assert summary_refusal("refusal", gate_summary("Boats run.", DOCUMENT, K)) == "not_summarizable"
