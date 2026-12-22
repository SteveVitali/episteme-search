"""§6.13's measures again from a run's kept replies (M3.9 deliverable 7): the number drops by cause, the ones an
outlet's name explains apart (a pack document's outlet that the unit does not cite; a cited one's supports, Q-106)."""

from __future__ import annotations

from es_eval import answerchecks, runmeasures

from es.llm.pack import build_pack
from tests.support.claude import block

PACK = build_pack([block(1, "The ferry resumes on Monday.", outlet="FOX 5 Atlanta"), block(2, "It runs 12 times.")], {})


def test_a_number_drop_from_an_outlets_name_is_told_apart_from_another() -> None:
    """A cited document's outlet name supports its digits (Q-106); another document's does not, and is told apart."""
    reply = (
        "FOX 5 Atlanta said the ferry resumes on Monday. [D1]\nFOX 5 Atlanta said it runs 12 times. [D2]\n"
        "It runs 40 times a day. [D2]\nIt runs 12 times. [D2]\n"
    )
    judged = answerchecks.judge_ask(reply, PACK, 8)
    causes = runmeasures.number_drop_causes("q1", judged, PACK)
    assert causes == [{"item_id": "q1", "outlet_name": True}, {"item_id": "q1", "outlet_name": False}]
    found = runmeasures.measures([judged], [], causes)
    assert found["drops"]["number"] == 2 and found["units"] == 4
    assert found["number_drops_by_cause"]["outlet_name"] == 1
    assert found["number_drops_without_outlet_names"] == 1 / 4


def test_only_turns_that_reached_claude_are_counted() -> None:
    turns = {
        "b": {"item_id": "b", "pack": ["x"], "question": "Who?"},
        "a": {"item_id": "a", "pack": [], "question": "What?"},  # abstained before the call
        "s": {"item_id": "s", "pack": ["y"], "question": runmeasures.SUMMARY},
    }
    assert [r["item_id"] for r in runmeasures.ask_rows(turns)] == ["b"]
    assert runmeasures.ask_rows(turns, ["a", "zz"]) == []
