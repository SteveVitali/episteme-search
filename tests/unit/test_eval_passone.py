"""M3.9's pass 1: its go, its state, what is labelled and what is reported (§10.10, §10.14; ADR-056). No network."""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from es_eval import (
    answerpass,
    cli,
    floors,
    golden,
    gsmlabel,
    passone,
    passtwo,
    rerankgate,
    rsix,
    runmeasures,
    runreport,
    spend,
)
from es_eval.answerrun import claude_plan
from es_eval.fakes import FakeOpenAI
from es_eval.labels import ANSWER_SCHEMA, LABELERS, Answer, Label, Sentence, prompt_of
from es_eval.passone import Work, _Touched
from es_eval.vendors import load_record

from es.clock import SYSTEM_CLOCK
from es.llm.evaluation import Reply
from es.llm.spend import Usage
from es.ops.copy_cache import CacheInsideRepositoryError
from tests.support.eval_record import write_passing_record

ONE, TWO = UUID(int=1), UUID(int=2)


@pytest.fixture
def prices(tmp_path: Path) -> dict[tuple[str, str], spend.Price]:
    return spend.read_prices(write_passing_record(tmp_path))


def ledger(path: Path, prices: Any, *rows: tuple[str, str]) -> spend.SpendLedger:
    book = spend.SpendLedger(path / "ledger.jsonl")
    for run_id, usd in rows:
        book.record(prices, SYSTEM_CLOCK, run_id=run_id, line="11", provider="openai", model_requested="gpt-6.2-sol",
                    model_returned="gpt-6.2-sol", prompt_version="p", input_tokens=1, output_tokens=1,
                    usd=Decimal(usd))  # fmt: skip
    return book


def work(tmp_path: Path, prices: Any, book: spend.SpendLedger, **more: Any) -> Work:
    args = argparse.Namespace(work=tmp_path / "work", env_file=tmp_path / "none", limit=None, **more)
    return Work(args, SYSTEM_CLOCK, prices=prices, ledger=book)


# ---- the go ----------------------------------------------------------------------------------------------------------


def test_a_step_is_refused_once_the_pass_could_pass_the_operators_go(tmp_path: Path, prices: Any) -> None:
    plan = [claude_plan("6", "ask", 10, batch=False)]
    worst = spend.estimate(plan, prices)
    just = str(answerpass.GO_USD - worst)
    assert answerpass.within(plan, prices, ledger(tmp_path, prices, ("m3.9-p1-a", just)), "m3.9-p1") == \
        answerpass.GO_USD  # fmt: skip
    with pytest.raises(spend.SpendRefusedError, match="ask the operator"):
        answerpass.within(plan, prices, ledger(tmp_path, prices, ("m3.9-p1-b", "0.01")), "m3.9-p1")


def test_what_other_runs_cost_is_not_this_passes(tmp_path: Path, prices: Any) -> None:
    book = ledger(tmp_path, prices, ("m1.9-run", "17.39"))
    assert answerpass.within([], prices, book, "m3.9-p1") == 0


def test_the_go_is_the_estimate_the_operator_saw(prices: Any) -> None:
    worst = spend.estimate([s.worst for s in answerpass.pass_one()], spend.read_prices())
    assert worst.quantize(Decimal("0.01")) == answerpass.GO_USD


def test_a_session_takes_its_steps_line_and_caps_and_asks_the_go_first(
    tmp_path: Path, prices: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[FakeOpenAI] = []

    def transport(_environment: Any) -> FakeOpenAI:
        built.append(FakeOpenAI())
        return built[-1]

    monkeypatch.setattr(passone, "openai_transport", transport)
    monkeypatch.setattr(Work, "environment", {})
    record = load_record(write_passing_record(tmp_path))
    monkeypatch.setattr("es_eval.judges.load_record", lambda: record)
    mine = work(tmp_path, prices, ledger(tmp_path, prices))
    role = "label-astra"
    session = mine.session("label the answers", role, 3, prompt_of(role), schema_name="labels", schema=ANSWER_SCHEMA)
    step = mine.step("label the answers", role).worst
    assert (session.plan.line, session.plan.count, session.plan.max_output_tokens) == ("11", 3, step.max_output_tokens)
    assert session.run_id.startswith("m3.9-p1-label-label-astra-") and session.calibration is None
    spent = work(tmp_path, prices, ledger(tmp_path, prices, ("m3.9-p1-x", "17.38")))
    with pytest.raises(spend.SpendRefusedError, match="past the go"):
        spent.session("label the answers", role, 3, prompt_of(role), schema_name="labels", schema=ANSWER_SCHEMA)
    assert len(built) == 1  # refused before a client is built


def test_the_passes_files_stay_outside_git(prices: Any, tmp_path: Path) -> None:
    inside = argparse.Namespace(work=Path(__file__).parent / "work")
    with pytest.raises(CacheInsideRepositoryError):
        Work(inside, SYSTEM_CLOCK, prices=prices, ledger=ledger(tmp_path, prices))


# ---- the turns -------------------------------------------------------------------------------------------------------


def reply(text: str) -> Reply:
    return Reply(ONE, "m", (text,), "end_turn", None, Usage(1, 1, None, 0, 0, 0))


def test_a_turn_knows_which_replies_it_used_stored_or_new() -> None:
    replies = _Touched({"old": reply("old"), "other": reply("other")})
    assert replies.get("none") is None
    replies.get("old")
    replies["new"] = reply("new")
    assert [r.text for r in replies.taken()] == ["old", "new"] and replies.taken() == []


@pytest.mark.parametrize(
    ("said", "stored", "found"),
    [
        ("One thing happened.\nThen another did.", "One thing happened. Then another did.",
         ["One thing happened.", "Then another did."]),
        ("One thing happened.\n\nThen another did.\nA third.", "One thing happened. Then another did.",
         ["One thing happened.", "Then another did."]),  # cut at the cap
        ("Another text.", "One thing happened.", ["One thing happened."]),  # not this reply: the text stands whole
    ],
)  # fmt: skip
def test_a_summarys_sentences_are_its_replys_lines(said: str, stored: str, found: list[str]) -> None:
    assert passone.sentences_of(said, stored) == found


def test_items_run_in_the_sets_order_until_enough_have_a_sentence() -> None:
    items = [{"item_id": f"i{n}"} for n in range(6)]
    turns = {"i0": {"sentences": [["x", []]]}, "i1": {"sentences": []}}
    due = passone._due(turns, items, 3, answered=True)
    assert [i["item_id"] for i in due] == ["i2", "i3"]  # i1 abstained, so another item takes its place
    assert [i["item_id"] for i in passone._due(turns, items, 3, answered=False)] == ["i2"]


def test_the_run_takes_dev_items_then_test_items_and_never_the_reserve(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"item_id": f"{split}-{n}", "split": split} for n in range(2) for split in ("reserve", "test", "dev")]
    monkeypatch.setattr(golden, "read_golden_file", lambda _path: golden.GoldenFile({}, rows))
    assert [i["item_id"] for i in passone._items("GA")] == ["dev-0", "dev-1", "test-0", "test-1"]


# ---- labels and the report -------------------------------------------------------------------------------------------


def answer(item_id: str, n: int) -> Answer:
    return Answer(item_id, "Who?", tuple(Sentence(f"Sentence {k}.", (ONE, TWO)) for k in range(n)))


def test_only_a_sentence_both_labelers_support_in_every_citation_is_perturbed() -> None:
    good, half, bad = (
        Label("supported", (True, True)),
        Label("supported", (True, False)),
        Label("partial", (True, True)),
    )
    a = answer("a", 4)
    sol = {("a", 1): good, ("a", 2): good, ("a", 3): half, ("a", 4): good}
    astra = {("a", 1): good, ("a", 2): bad, ("a", 3): good}
    made = passone.supported([a], {"label-sol": sol, "label-astra": astra}, {"a": {}})
    assert [x.sentence.text for x in made] == ["Sentence 0."]


def test_the_spread_gives_standard_deviations_and_no_mean() -> None:
    answers = [answer("a", 2), answer("b", 2)]
    yes, no = Label("supported", (True, True)), Label("unsupported", (False, False))
    by_role = {
        "label-sol": {("a", 1): yes, ("a", 2): yes, ("b", 1): yes, ("b", 2): no},  # 1.0 and 0.5
        "label-astra": {("a", 1): yes, ("a", 2): yes, ("b", 1): no, ("b", 2): no},  # 1.0 and 0.0
    }
    found = passone.spread(answers, by_role, {role: {"a": 2, "b": 1} for role in LABELERS})
    share = found["supported_share"]
    assert share["sigma"] == {"label-sol": 0.3536, "label-astra": 0.7071, "both": 0.5303}
    assert share["items_needed"] == {"0.05": 696, "0.10": 174}  # ((1.645 + 0.842) * sigma / delta)^2
    assert found["completeness"]["sigma"]["both"] == 0.3536
    assert set(found) == {"n", "supported_share", "completeness"}
    assert all(set(found[x]) == {"sigma", "items_needed"} for x in ("supported_share", "completeness"))


def test_the_pilots_report_does_not_say_which_items_had_no_answer() -> None:
    """Counted, the outcomes are the abstention figures that a gate reads in pass 2 (contract AC2)."""
    turns = {"b": {"outcome": "answered", "sentences": ["One."], "failures": []},
             "a": {"outcome": "abstained", "sentences": [], "failures": ["1"]}}  # fmt: skip
    assert passone.withheld(turns) == [
        {"item_id": "a", "outcome": "withheld", "checks_failed": 1},
        {"item_id": "b", "outcome": "withheld", "checks_failed": 0},
    ]


def test_a_later_round_is_named_by_kind_and_split() -> None:
    assert passone._more(["near:dev=2,reserve=1"]) == {"near": {"dev": 2, "reserve": 1}}
    assert passone._more([]) is None
    with pytest.raises(ValueError, match="one of"):
        passone._more(["nearly:dev=1"])


def test_every_step_is_a_command_beside_the_estimate() -> None:
    steps = cli.STEPPED["answers"]
    others = {
        *floors.RUN_STEPS,
        *rerankgate.RUN_STEPS,
        *runmeasures.RUN_STEPS,
        *gsmlabel.RUN_STEPS,
        *runreport.RUN_STEPS,
        *rsix.RUN_STEPS,
    }
    assert set(steps) == {"estimate", *passone.RUN_STEPS, *passtwo.RUN_STEPS, *others}
    files = ["--work", "w", "--dsn", "d", "--dsn-api", "a", "--post-dsn", "p", "--env-file", "e"]
    for name in passone.RUN_STEPS:
        more = ["--role", "label-sol"] if name in ("confirm", "label", "competence") else []
        assert cli._parser().parse_args(["answers", name, *files, *more]).step == name


def test_the_item_of_a_draft_names_its_draft() -> None:
    for draft_id in ("ga-d0d1d2d3d4d", "ga-n-d0d1d2d3d4d", "ga-u-dd00000000d"):
        item_id = draft_id.replace("-d", "-", 1)
        assert passone._draft_id({"item_id": item_id}) == draft_id and golden._ITEM_ID.fullmatch(item_id)
