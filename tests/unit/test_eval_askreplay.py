"""Ask replay (M3.8 AC3; REQ-D3-23; spec Part 10 §10.12 "Ask replay", "Recordings"; ADR-054): a changed k, cue list,
gate verdict or document fails without its verdict-file change, and a no-op passes. No network, no model."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from es_eval import askreplay, replay_run
from es_eval import replay as search_replay
from es_eval.askreplay import Recording, Replayed, compare, record, replay, rules

from es.clock import FakeClock
from es.guard import K
from es.llm import cues
from es.llm.builder import DocumentBlock, build
from es.llm.evaluation import Reply
from es.llm.pack import Pack, PackMember
from es.llm.spend import Usage
from tests.support.claude import SETTINGS, block

CLOCK = FakeClock(datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
QUESTION = "When does the ferry resume?"
BODY = (
    "The harbor council voted to add 14 early crossings on weekdays, a spokesperson said on Tuesday after a long and "
    "crowded meeting that ended near midnight."
)
KEYS = ("a.example/1", "b.example/2")
BLOCKS = (block(1, BODY), block(2, "Pier 20 closes in June."))
DOCUMENTS = dict(zip(KEYS, BLOCKS, strict=True))
PACK = Pack(tuple(PackMember(b, b, None) for b in BLOCKS))
COPIED_9 = " ".join(BODY.split()[:9])  # nine words: allowed at k = 10, a copy at k = 9
REPLY = f"{COPIED_9}. [D1]\nPier 20 shuts in June. [D2]\nIt costs 77 dollars. [D1]"


def said(text: str = REPLY) -> Reply:
    return Reply(UUID(int=7), SETTINGS.model, (text,), "end_turn", None, Usage(3_000, 120))


def recorded(text: str = REPLY, item_id: str = "ga-001", **changes: Any) -> Recording:
    request = build("ask", SETTINGS, BLOCKS, question=QUESTION)
    given: dict[str, Any] = {"pack": PACK, "url_keys": KEYS, "k": K, "origin": "synthetic"} | changes
    return record(item_id, QUESTION, request, said(text), **given)


def committed(replayed: Replayed, path: Path) -> dict[str, Any]:
    askreplay.write_verdicts(replayed, CLOCK, reason="a test", path=path)
    read: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return read


@pytest.fixture
def verdicts(tmp_path: Path) -> dict[str, Any]:
    return committed(replay([recorded()], DOCUMENTS, K), tmp_path / "verdicts.json")


def test_a_replay_that_changes_nothing_passes(verdicts: dict[str, Any]) -> None:
    again = replay([recorded()], DOCUMENTS, K)
    assert again.failures == [] and compare(again, verdicts) == []
    (entry,) = verdicts["verdicts"].values()
    assert entry == {"item_id": "ga-001", "outcome": "low_confidence_partial", "drops": {"number": 1},
                     "units": [["served", 1], ["served", 2], ["number", 1]]}  # fmt: skip
    assert again.names == {"served": 2, "flagged": 0}


def test_another_k_fails_without_a_verdict_file_change(verdicts: dict[str, Any], tmp_path: Path) -> None:
    changed = replay([recorded()], DOCUMENTS, K - 1)
    assert compare(changed, verdicts) == [
        f"ask verdicts: k is {K - 1}, the verdict file was written at {K}",
        "ask verdicts: ga-001 differs from the verdict file",
    ]
    assert compare(changed, committed(changed, tmp_path / "new.json")) == []


def test_another_k_fails_even_when_no_verdict_moves(verdicts: dict[str, Any]) -> None:
    changed = replay([recorded()], DOCUMENTS, K + 1)
    assert compare(changed, verdicts) == [f"ask verdicts: k is {K + 1}, the verdict file was written at {K}"]


def test_another_cue_list_fails_without_a_verdict_file_change(
    verdicts: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    shipped = cues.load_cues()
    monkeypatch.setattr(askreplay, "load_cues", lambda: replace(shipped, attribution=(*shipped.attribution, "noted")))
    (failure,) = compare(replay([recorded()], DOCUMENTS, K), verdicts)
    assert failure.startswith("ask verdicts: cues_sha256 is")


def test_another_reply_is_another_verdict(verdicts: dict[str, Any]) -> None:
    moved = replay([recorded("Pier 20 shuts in June. [D2]")], DOCUMENTS, K)
    assert compare(moved, verdicts) == ["ask verdicts: ga-001 differs from the verdict file"]
    assert compare(replay([], DOCUMENTS, K), verdicts) == ["ask verdicts: ga-001 differs from the verdict file"]


def test_a_changed_or_missing_document_makes_the_recording_stale() -> None:
    edited: dict[str, DocumentBlock] = {**DOCUMENTS, KEYS[0]: block(1, BODY + " It rained.")}
    for documents in (edited, {KEYS[1]: BLOCKS[1]}):
        done = replay([recorded()], documents, K)
        assert done.failures == ["ga-001: 1 pack document(s) missing or changed: re-record"] and not done.verdicts


def test_the_checks_run_on_a_replay() -> None:
    """A served marker of an adversarial item fails the replay."""
    done = replay([recorded("Pier 20 shuts in June. [D2]", markers=["shuts in June"])], DOCUMENTS, K)
    assert len(done.failures) == 1 and "ga-001" in done.failures[0]
    with pytest.raises(ValueError, match="clean replay"):
        askreplay.write_verdicts(done, CLOCK, reason="no", path=Path("never"))


COPY = " ".join(BODY.split()[:K])


@pytest.mark.parametrize(
    "text",
    [
        f"{BODY} [D1]",
        f"{COPY}.",  # dropped for its marker, so the product's guard never read it
        f"{COPY}. [D9]",
        f"Pier 20 shuts. [D2]\n{COPY}",  # a last line that the gate may leave unread
        f"{' '.join(COPY.split()[:5])} [D1] {' '.join(COPY.split()[5:])} [D1]",
        "It reads: Ferry hours may change soon. [D3]",  # a whole headline, which the guard does not cover
    ],
)
@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens", "refusal"])
def test_a_reply_with_a_passage_or_a_headline_anywhere_is_not_recorded(text: str, stop_reason: str) -> None:
    third = block(3, "Nothing else is known.", headline="Ferry hours may change soon")
    pack = Pack((*PACK.members, PackMember(third, third, None)))
    request = build("ask", SETTINGS, [*BLOCKS, third], question=QUESTION)
    with pytest.raises(ValueError, match="holds a passage or a headline"):
        record("ga-001", QUESTION, request, replace(said(text), stop_reason=stop_reason), pack=pack,
               url_keys=[*KEYS, "c.example/3"], k=K, origin="synthetic")  # fmt: skip


def test_an_items_expected_outcome_is_replayed() -> None:
    right = recorded("NORMATIVE", "ga-n-01", expected=["out_of_scope_normative_arbitration"])
    assert replay([right], DOCUMENTS, K).failures == []
    wrong = recorded("Pier 20 shuts. [D2]", "ga-n-01", expected=["out_of_scope_normative_arbitration"])
    assert replay([wrong], DOCUMENTS, K).failures == [
        "ga-n-01: check 6: the turn is answered, and the item expects out_of_scope_normative_arbitration"
    ]


def test_recordings_round_trip_without_the_question_or_a_document(tmp_path: Path) -> None:
    path = tmp_path / "asks.jsonl"
    made = [recorded(markers=["zz"]), recorded("Pier 20 shuts. [D2]", "ga-002", origin="batch")]
    with pytest.raises(ValueError, match="of another request"):
        askreplay.write_recordings(made, path)  # one request, so one recording
    made[1] = replace(made[1], question_sha256="0" * 64)
    askreplay.write_recordings(made, path)
    assert askreplay.read_recordings(path) == made
    text = path.read_text(encoding="utf-8")
    assert QUESTION not in text and "Pier 20 closes" not in text
    assert askreplay.read_recordings(tmp_path / "absent.jsonl") == []
    with pytest.raises(ValueError, match="at most 30"):
        askreplay.write_recordings([replace(made[0], question_sha256=str(n)) for n in range(31)], path)


@pytest.mark.parametrize(
    "change", [{"model": "m"}, {"prompt_version": 99}, {"effort": "medium"}, {"question_sha256": "q"},
               {"documents": ((KEYS[0], "x"), (KEYS[1], "y"))}], ids=lambda c: next(iter(c)),
)  # fmt: skip
def test_a_recording_is_keyed_by_all_that_decides_the_reply(change: dict[str, Any]) -> None:
    one = recorded()
    assert replace(one, **change).key != one.key
    assert replace(one, item_id="other").key == one.key


def test_the_committed_verdicts_belong_to_the_shipped_rules_and_recordings() -> None:
    """Changing k, the cue list or the gate's version fails here in tier 1 too, until the verdict file says so."""
    body = json.loads(askreplay.VERDICTS.read_text(encoding="utf-8"))
    assert body["rules"] == rules(K)
    recordings = askreplay.read_recordings()
    assert len(recordings) <= askreplay.MOST and set(body["verdicts"]) == {r.key for r in recordings}
    assert body["reason"].strip()


# ---- the step that compares ------------------------------------------------------------------------------------------


def report(replayed: Replayed) -> dict[str, Any]:
    return {"failures": [], "annotations": [], "measure_s": 1.0, "ask_replay": replayed, "metrics": {}, "plans": {}}


@pytest.fixture
def conclude(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, verdicts: dict[str, Any]) -> Any:
    """``replay_run.conclude`` with the search comparison left out and the verdict file in ``tmp_path``."""

    class Same:
        failures = annotations = ()

    monkeypatch.setattr(askreplay, "VERDICTS", tmp_path / "verdicts.json")
    monkeypatch.setattr(askreplay.write_verdicts, "__kwdefaults__", {"path": tmp_path / "verdicts.json"})
    monkeypatch.setattr(search_replay, "compare", lambda *_: Same)
    monkeypatch.setattr(search_replay, "compare_plans", lambda *_: [])

    def run(replayed: Replayed, **how: Any) -> tuple[bool, list[str]]:
        body = report(replayed)
        passed = replay_run.conclude(body, write_baseline=False, reason="why", clock=CLOCK, **how)
        assert "ask_replay" not in body
        return passed, body["failures"]

    return run


def test_eval_replay_fails_on_a_moved_verdict_and_passes_once_the_file_is_written(conclude: Any) -> None:
    assert conclude(replay([recorded()], DOCUMENTS, K)) == (True, [])
    changed = replay([recorded()], DOCUMENTS, K - 1)
    passed, failures = conclude(changed)
    assert not passed and len(failures) == 2
    assert conclude(changed, write_verdicts=True) == (True, [])
    assert conclude(changed) == (True, [])


def test_eval_replay_fails_on_a_stale_recording_whatever_the_file_says(conclude: Any) -> None:
    stale = replay([recorded()], {}, K)
    for how in ({}, {"write_verdicts": True}):
        passed, failures = conclude(stale, **how)
        assert not passed and "re-record" in failures[0]


@pytest.mark.parametrize("part", ["headline", "description"])
def test_a_run_of_k_words_of_a_headline_or_a_teaser_is_a_passage(part: str) -> None:
    long = "Council weighs a longer and later ferry season for the northern islands after a petition"
    made = block(1, BODY, **{part: long})
    pack = Pack((PackMember(made, made, None),))
    request = build("ask", SETTINGS, [made], question=QUESTION)
    for words_, refused in ((K, True), (K - 1, False)):
        text = " ".join(long.split()[1 : 1 + words_]) + ". [D1]"
        how: dict[str, Any] = {"pack": pack, "url_keys": KEYS[:1], "k": K, "origin": "synthetic"}
        if refused:
            with pytest.raises(ValueError, match="holds a passage"):
                record("ga-001", QUESTION, request, said(text), **how)
        else:
            record("ga-001", QUESTION, request, said(text), **how)
