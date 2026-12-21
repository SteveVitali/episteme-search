"""M3.9's pass 2: its go, R1's rest, prompt version 2's runs, the judge's calibration and what is reported (spec Part
10 §10.9, §10.10, §10.14; Part 06 §6.13; ADR-057, ADR-058). No network."""

from __future__ import annotations

import argparse
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from es_eval import answerpass, cli, passtwo, spend
from es_eval.labels import Answer, Sentence, prompt_of
from es_eval.passtwo import Work, answers_of, prompt_version, r1_split, r23_items

from es.clock import SYSTEM_CLOCK
from es.config.llm import load_llm
from es.llm import ask, builder
from es.llm.builder import DocumentBlock
from es.llm.system_prompt import PROMPT_VERSION
from tests.support.eval_record import write_passing_record

ONE, TWO = UUID(int=1), UUID(int=2)


@pytest.fixture
def prices(tmp_path: Path) -> dict[tuple[str, str], spend.Price]:
    return spend.read_prices(write_passing_record(tmp_path))


def ledger(path: Path, prices: Any, *rows: tuple[str, str, str]) -> spend.SpendLedger:
    book = spend.SpendLedger(path / "ledger.jsonl")
    for run_id, usd, _at in rows:
        book.record(prices, SYSTEM_CLOCK, run_id=run_id, line="7", provider="openai", model_requested="gpt-6.2-sol",
                    model_returned="gpt-6.2-sol", prompt_version="p", input_tokens=1, output_tokens=1,
                    usd=Decimal(usd))  # fmt: skip
    lines = book.path.read_text(encoding="utf-8").splitlines()
    dated = [re.sub(r'"at": "[^"]*"', f'"at": "{row[2]}"', line) for line, row in zip(lines, rows, strict=True)]
    book.path.write_text("\n".join(dated) + "\n", encoding="utf-8")
    return book


# ---- the go ----------------------------------------------------------------------------------------------------------


def test_pass_two_counts_every_row_since_the_go_whatever_its_run(tmp_path: Path, prices: Any) -> None:
    before, after = "2026-12-21T17:14:24Z", "2026-12-21T17:14:25Z"
    book = ledger(tmp_path, prices, ("m3.9-p1-r1", "5.00", before), ("m3.9-p1-r1", "12.00", after))
    plan = [spend.PlannedCall("7", "openai", "gpt-6.2-sol", 1_000, 1_000, 1, batch=True)]
    most = answerpass.within_two(plan, prices, book)
    assert Decimal("12.00") < most <= answerpass.GO_TWO_USD
    (tmp_path / "b").mkdir()
    book = ledger(tmp_path / "b", prices, ("m3.9-p2-x", "12.32", after))
    with pytest.raises(spend.SpendRefusedError, match=r"past the go of \$12\.32"):
        answerpass.within_two(plan, prices, book)


def test_the_go_is_the_estimate_the_operator_saw(prices: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Printed with the perturbations' cap at 4,000; the operator raised it to 5,000 under the same go (LEDGER GATE
    DECISIONS 2026-12-21T19:50:20Z), which ``within_two`` still holds every session to."""
    worst = spend.estimate([s.worst for s in answerpass.pass_two()], spend.read_prices())
    assert answerpass.PERTURBED_CAP == (5_000, 1_000) and worst > answerpass.GO_TWO_USD
    monkeypatch.setattr(answerpass, "PERTURBED_CAP", (4_000, 1_000))
    worst = spend.estimate([s.worst for s in answerpass.pass_two()], spend.read_prices())
    assert worst.quantize(Decimal("0.01")) == answerpass.GO_TWO_USD


def test_a_session_takes_pass_twos_step_and_asks_its_go_first(tmp_path: Path, prices: Any) -> None:
    after = "2026-12-21T17:14:26Z"
    book = ledger(tmp_path, prices, ("m3.9-p2-x", "12.30", after))
    args = argparse.Namespace(work=tmp_path / "work", env_file=tmp_path / "none", limit=None)
    work = Work(args, SYSTEM_CLOCK, prices=prices, ledger=book)
    assert work.step("calibrate the judge: perturbed", "faithfulness").worst.count == answerpass.PERTURBATIONS
    with pytest.raises(spend.SpendRefusedError):
        work.session("calibrate the judge: perturbed", "faithfulness", 200, prompt_of("faithfulness"),
                     schema_name="labels", schema={}, calibrating=True)  # fmt: skip


def test_every_session_pass_two_opens_is_a_step_of_its_plan(tmp_path: Path, prices: Any) -> None:
    """A session named after no step of ``pass_two`` cannot open (M3.9 pass 2: the flags step once asked for "confirm
    the judge's flags"); every name the steps pass is the plan's."""
    source = Path(passtwo.__file__).read_text(encoding="utf-8")
    named = set(re.findall(r'"((?:calibrate the judge|judge R)[^"]*)"', source))
    whats = {s.what for s in answerpass.pass_two()}
    assert named and named <= whats and "work.session(answerpass.FLAGS_STEP" in source
    work = Work(argparse.Namespace(work=tmp_path, env_file=tmp_path / "none", limit=None), SYSTEM_CLOCK,
                prices=prices, ledger=spend.SpendLedger(tmp_path / "ledger.jsonl"))  # fmt: skip
    for role in ("label-sol", "label-astra"):
        assert work.step(answerpass.FLAGS_STEP, role).worst.count == answerpass.FLAGGED[1]


# ---- R1, R2 and R3 ---------------------------------------------------------------------------------------------------


def item(item_id: str, set_name: str = "GA", split: str = "dev") -> dict[str, Any]:
    return {"item_id": item_id, "set": set_name, "split": split}


def test_r1_streams_ten_of_what_pass_one_left_and_the_same_ten_when_started_again() -> None:
    asks = [item(f"ga-{n:02d}") for n in range(14)]
    done: dict[str, Any] = {"ga-00": {}, "ga-01": {}}
    streamed, rest, ids = r1_split(asks, done, None)
    assert ids == [f"ga-{n:02d}" for n in range(2, 12)] and [i["item_id"] for i in rest] == ["ga-12", "ga-13"]
    assert streamed == asks[2:12]
    done |= {i: {} for i in ids[:4]}
    again, rest_again, same = r1_split(asks, done, ids)
    assert same == ids and [i["item_id"] for i in again] == ids[4:] and rest_again == rest


def test_r2_and_r3_run_gas_thirty_dev_items() -> None:
    found = r23_items()
    assert len(found) == 30 and {i["split"] for i in found} == {"dev"} and {i["set"] for i in found} == {"GA"}


def test_prompt_two_builds_the_products_asks_inside_the_run_only() -> None:
    document = DocumentBlock(ONE, "allow", "Outlet", date(2026, 11, 10), "Headline", None, "Body.")
    built = vars(ask)  # what the Ask turn calls
    with prompt_version(2):
        inside = built["build"]("ask", load_llm(), [document], question="q")
    outside = built["build"]("ask", load_llm(), [document], question="q")
    assert (inside.prompt.version, outside.prompt.version) == (2, PROMPT_VERSION)
    with pytest.raises(RuntimeError, match="stop"), prompt_version(2):
        raise RuntimeError("stop")
    assert built["build"] is builder.build


def test_a_served_turn_is_an_answer_and_a_gsum_item_a_summary() -> None:
    turns: dict[str, Any] = {
        "ga-1": {"question": "q", "sentences": [["One.", [str(ONE)]], ["Two.", [str(ONE), str(TWO)]]]},
        "ga-2": {"question": "q", "sentences": []},
        "gsum-1": {"question": "Summarize the document.", "sentences": [["S.", [str(TWO)]]]},
    }
    items = [item("ga-1"), item("ga-2"), item("gsum-1", "GSum"), item("ga-3")]
    assert answers_of(turns, items) == [
        Answer("ga-1", "q", (Sentence("One.", (ONE,)), Sentence("Two.", (ONE, TWO)))),
        Answer("gsum-1", "Summarize the document.", (Sentence("S.", (TWO,)),), summary=True),
    ]


def test_every_step_of_pass_two_is_a_command() -> None:
    files = ["--work", "w", "--dsn", "d", "--dsn-api", "a", "--post-dsn", "p", "--env-file", "e"]
    for name in passtwo.RUN_STEPS:
        more = ["--role", "label-sol"] if name == "flags" else []
        assert cli._parser().parse_args(["answers", name, *files, *more]).step == name


def test_ga_x_ids_are_the_publishing_codes_uuid7s() -> None:
    from es import ids

    rows = passtwo.ga_x_rows(date(2026, 11, 10), 186458)
    assert [r["ingest_seq"] for r in rows] == list(range(186459, 186459 + len(rows)))
    for row in rows:
        assert row["document_id"] == ids.document_id(row["url_key"], row["crawled_at"])
        assert row["document_id"].version == 7 and row["outlet_id"].version == 7
        ids.format_id(ids.IdPrefix.SOURCE, row["outlet_id"])  # the wire form a card needs


def test_a_labeler_labels_whole_the_answers_the_judge_flagged_and_no_other() -> None:
    from es_eval.labels import Label

    def answer(item: str) -> Answer:
        return Answer(item, "Q?", (Sentence("One.", ()), Sentence("Two.", ())), summary=False)

    answers = [answer("a"), answer("b"), answer("c")]
    judge = {("a", 2): Label("contradicted", ()), ("b", 1): Label("supported", ()), ("c", 1): Label("unsupported", ())}
    assert [x.item_id for x in passtwo.flagged(answers, judge, complete={})] == ["a", "c"]
    assert [x.item_id for x in passtwo.flagged(answers, judge, complete={"c": 1})] == ["a"]
    assert passtwo.FLAGS_MOST == 30
