"""R6: the shipped configuration on every item, the reserve included, and the launch gate report (spec Part 10 §10.7,
§10.10, §10.14; Part 11 §11.9 GATE-G3 row 1; M4c.7c, ADR-094). No network: the fakes and stand-in prices only."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest
from es_eval import answerpass, answerrun, cli, flags, floors, golden, passone, passtwo, rsix, s1, spend
from es_eval.judges import ROLES
from es_eval.labels import Answer, Label, Reference, prompt_of

from es.clock import SYSTEM_CLOCK
from es.config.llm import AskFloors
from es.config.search import load_search_settings
from es.llm.builder import build, fit
from es.llm.evaluation import SentCall, Submitted
from es.llm.suspension import AlwaysAvailable
from es.llm.system_prompt import PROMPT_VERSION
from es.vendors.voyage import RerankResult
from tests.fakes.claude import COUNT, FakeClaude, failure
from tests.support.claude import SETTINGS, block, context, open_claude
from tests.support.eval_record import write_passing_record
from tests.support.pipeline import run


@pytest.fixture
def prices(tmp_path: Path) -> dict[tuple[str, str], spend.Price]:
    return spend.read_prices(write_passing_record(tmp_path))


def _book(path: Path, prices: Any, *rows: tuple[str, str]) -> spend.SpendLedger:
    book = spend.SpendLedger(path / "ledger.jsonl")
    for run_id, usd in rows:
        book.record(prices, SYSTEM_CLOCK, run_id=run_id, line="9", provider="anthropic", model_requested="m",
                    model_returned="m", prompt_version="p", input_tokens=1, output_tokens=1,
                    usd=Decimal(usd))  # fmt: skip
    return book


def _work(tmp_path: Path, prices: Any, book: spend.SpendLedger) -> rsix.Work:
    args = argparse.Namespace(work=tmp_path / "r6", env_file=tmp_path / "none", limit=None)
    return rsix.Work(args, SYSTEM_CLOCK, prices=prices, ledger=book)


# ---- the reserve: R6's list alone admits it ------------------------------------------------------------------------


def test_r6_reads_every_item_with_the_reserve_and_pass_one_and_two_still_refuse_it() -> None:
    mine = rsix.items()
    assert Counter(i["split"] for i in mine)["reserve"] > 0
    for name in rsix.SETS:
        whole = [i["item_id"] for i in golden.read_golden_file(
            passone.GOLDEN / f"{rsix.FILES[name]}.jsonl").items]  # fmt: skip
        assert sorted(i["item_id"] for i in rsix.items((name,))) == sorted(whole)  # every item, once
    splits = [i["split"] for i in rsix.items(("GA",))]
    assert splits == sorted(splits, key=rsix.SPLITS.index)  # dev, then test, then the reserve
    assert all(i["split"] != "reserve" for name in passone.SETS for i in passone._items(name))
    assert all(i["split"] != "reserve" for i in passtwo.run_items_of())
    assert all(i["split"] != "reserve" for i in passtwo.r23_items() + passtwo.ga_x_items())
    assert answerpass.non_reserve("ga") < sum(i["set"] == "GA" for i in mine)


def test_gs_u_is_asked_and_ga_x_runs_in_its_own_database() -> None:
    assert "GS-U" in rsix.ASKED and "GA-X" not in rsix.ASKED and set(rsix.SETS) == {*rsix.ASKED, "GA-X", "GSum"}
    n = rsix.counts()
    assert n["summary"] == len(rsix.items(("GSum",))) and n["ask"] == len(rsix.items()) - n["summary"]


# ---- the searches a replayed turn reads (session 4; ADR-097) -------------------------------------------------------


class _DriftingVoyage:
    """Voyage's rerank as session 4 read it: the same pair scores a little differently on every call."""

    def __init__(self) -> None:
        self.calls = 0

    def rerank(self, query: str, documents: Any, *, model: str, timeout: float | None = None) -> RerankResult:
        self.calls += 1
        return RerankResult(tuple(0.8 + 0.0005 * self.calls * n for n in range(len(documents))), 10)


def test_r6s_turns_read_voyage_back_so_a_replayed_turn_builds_the_request_it_sent(
    tmp_path: Path, prices: Any, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    vendor = _DriftingVoyage()
    monkeypatch.setattr(s1, "voyage_eval_client", lambda environment, gate: vendor)
    monkeypatch.setattr(passone.Work, "environment", {})
    work = _work(tmp_path, prices, _book(tmp_path, prices))
    assert work.voyage_cache() == work.dir / rsix.VOYAGE_CACHE
    first = passone.voyage_client(work, None).rerank("q", ["a", "b", "c"], model="m").scores
    again = passone.voyage_client(work, None).rerank("q", ["a", "b", "c"], model="m").scores  # a new process, too
    assert again == first and vendor.calls == 1
    plain = passone.Work(argparse.Namespace(work=tmp_path / "p1", env_file=tmp_path / "none"), SYSTEM_CLOCK)
    assert plain.voyage_cache() is None and passone.voyage_client(plain, None) is vendor  # pass 1 and 2 as they were


# ---- the pin ---------------------------------------------------------------------------------------------------------


def test_the_pin_is_written_once_at_the_shipped_prompt_version_and_rerank_flag(tmp_path: Path) -> None:
    pins: dict[str, Any] = {"digest": "d" * 64, "watermark": 186458, "commit": "c" * 40, "k": 10}
    config = passone.run_config(rsix.RUN_ID, prompt_version=rsix.PINNED_PROMPT, rerank_flag=True, **pins)
    path = tmp_path / "run.json"
    config.write(path)
    config.write(path)  # the same pins: written again unchanged
    run = json.loads(path.read_text(encoding="utf-8"))
    assert run["prompt_version"] == PROMPT_VERSION == rsix.PINNED_PROMPT
    assert run["rerank_enabled"] is load_search_settings().rerank.rerank_enabled
    rsix.require_pinned(run)
    with pytest.raises(ValueError, match="another configuration"):
        passone.run_config(rsix.RUN_ID, prompt_version=1, rerank_flag=True, **pins).write(path)
    for wrong in ({"prompt_version": 1}, {"rerank_enabled": None}, {"run_id": "m3.9-p2-r2"}):
        with pytest.raises(SystemExit):
            rsix.require_pinned(run | wrong)


def test_the_earlier_runs_pins_do_not_gain_the_rerank_flag(tmp_path: Path) -> None:
    pins: dict[str, Any] = {"digest": "d" * 64, "watermark": 1, "commit": "c" * 40, "k": 10}
    path = tmp_path / "run.json"
    passone.run_config("m3.9-p2-r2", prompt_version=2, **pins).write(path)
    assert "rerank_enabled" not in json.loads(path.read_text(encoding="utf-8"))


def test_a_changed_judge_or_labeler_string_stops_the_run() -> None:
    prompt = prompt_of("faithfulness")
    pinned = {"model": ROLES["faithfulness"].model, "prompt_version": prompt.version,
              "prompt_sha256": prompt.sha256, "effort": "low"}  # fmt: skip
    rsix.require_fingerprints({"judges": {"faithfulness": pinned}})
    with pytest.raises(SystemExit, match="ask the operator"):
        rsix.require_fingerprints({"judges": {"faithfulness": pinned | {"model": "gpt-6.0-terra"}}})


# ---- the estimate and the go cap -------------------------------------------------------------------------------------


def test_the_estimate_prints_each_line_the_ledger_the_reserve_and_the_room(
    tmp_path: Path, prices: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path, prices, ("m3.9-p2-r2", "8.00"))
    small = {"ask": 4, "summary": 2}
    found = rsix.print_estimate(rsix.plan(small), prices, book)
    out = capsys.readouterr().out
    for line in ("9", "5", "13", "2"):
        assert re.search(rf"^\s+{line}\s", out, re.MULTILINE), line
    assert "ledger $8.00 (R6's rows $0.00); held reserve $3.25; room under $22.52 with the reserve held $11.27" in out
    assert "outside Q-27 and the ledger" in out
    assert found == 0  # $8.00 + R6 at most $6.00 + $3.25 held is within $22.52
    assert "go cap: R6's worst case" in out and "stop rule: R6 at $" in out


def test_the_plans_worst_case_past_the_go_cap_is_held_to_it_session_by_session(
    tmp_path: Path, prices: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    # GATE DECISIONS 2027-01-01T23:28:17Z: the plan's worst case is not binding; R6 in all is held to $6.00.
    assert spend.estimate([s.worst for s in rsix.plan()], prices) > rsix.GO_USD
    assert rsix.print_estimate(rsix.plan(), prices, _book(tmp_path, prices, ("m3.9-p2-r2", "8.19"))) == 0
    out = capsys.readouterr().out
    assert "is above the $6.00 go cap (ADR-094)" in out and "R6 costs at most $6.00 in all" in out
    assert "stop rule: R6 at $6.00 leaves the $3.25 reserve held, $17.44 of $22.52 at most" in out


def test_the_estimate_asks_the_operator_when_r6_at_its_go_cap_would_reach_the_reserve(
    tmp_path: Path, prices: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    # $14.00 spent: $22.52 - $3.25 - $14.00 = $5.27 of room, under R6's $6.00.
    assert rsix.print_estimate(rsix.plan(), prices, _book(tmp_path, prices, ("m3.9-p2-r2", "14.00"))) == 1
    assert "would reach the held reserve (room $5.27): ask the operator before any paid call" in capsys.readouterr().out


def test_the_estimate_is_its_own_step_with_no_key_and_no_call(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def printed(*a: Any) -> int:
        seen.append(a)
        return 0

    monkeypatch.setattr(rsix, "print_estimate", printed)
    assert cli.main(["answers", "r6-estimate"]) == 0 and len(seen) == 1


def test_the_go_cap_counts_r6s_rows_only_and_refuses_past_6_dollars(tmp_path: Path, prices: Any) -> None:
    book = _book(tmp_path, prices, ("m3.9-p2-r2", "9.00"), ("r6", "1.50"), ("r6-judge-faithfulness-1", "1.00"),
                 ("r6x", "5.00"))  # fmt: skip
    assert rsix.spent(book) == Decimal("2.50")  # "r6x" is not R6's
    call = spend.PlannedCall("9", "anthropic", "claude-opus-5-5", 1_000, 1_000, 100, batch=True)
    assert rsix.within([call], prices, book) <= rsix.GO_USD
    big = spend.PlannedCall("9", "anthropic", "claude-opus-5-5", 9_000, 3_000, 1_000, batch=True)
    assert spend.estimate([big], prices) + rsix.spent(book) > rsix.GO_USD
    with pytest.raises(spend.SpendRefusedError, match=r"past the go cap of \$6\.00: ask the operator"):
        rsix.within([big], prices, book)


def test_the_go_cap_is_for_all_of_r6_what_it_spent_plus_the_next_sessions_worst_case(
    tmp_path: Path, prices: Any
) -> None:
    """GATE DECISIONS 2027-01-01T23:28:17Z: $6.00 for the whole run, not per session. R6's rows plus the next
    session's worst case may reach $6.00 exactly and never pass it; a session that fits alone is still refused."""
    assert Decimal("6.00") == rsix.GO_USD
    call = spend.PlannedCall("5", "openai", "gpt-6.1-terra", 1_000, 1_000, 10, batch=True)
    worst = spend.estimate([call], prices)
    assert Decimal(0) < worst < rsix.GO_USD
    (tmp_path / "at").mkdir()
    at = _book(tmp_path / "at", prices, ("r6", str(rsix.GO_USD - worst - Decimal("1.00"))), ("r6-judge-1", "1.00"))
    assert rsix.within([call], prices, at) == rsix.GO_USD  # at the cap: admitted
    (tmp_path / "over").mkdir()
    over = _book(tmp_path / "over", prices, ("r6", str(rsix.GO_USD - worst + Decimal("0.000001"))))
    with pytest.raises(spend.SpendRefusedError, match=r"past the go cap of \$6\.00: ask the operator"):
        rsix.within([call], prices, over)  # the session alone is far under $6.00; R6 in all would pass it
    (tmp_path / "others").mkdir()
    others = _book(tmp_path / "others", prices, ("m3.9-p2-r2", "8.19"), ("r6x", "5.00"))
    assert rsix.within([call], prices, others) == worst  # other runs' rows are not R6's


def test_no_step_draws_the_reserve(tmp_path: Path, prices: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    held: list[bool] = []
    authorize = spend.authorize

    def spy(*args: Any, hold_reserve: bool = True) -> Any:
        held.append(hold_reserve)
        return authorize(*args, hold_reserve=hold_reserve)

    monkeypatch.setattr(spend, "authorize", spy)
    call = spend.PlannedCall("9", "anthropic", "claude-opus-5-5", 1_000, 1_000, 10, batch=True)
    rsix.within([call], prices, _book(tmp_path, prices))
    assert held == [True]
    # Under the go cap but into the reserve: the stop rule refuses it.
    (tmp_path / "spent").mkdir()
    with pytest.raises(spend.SpendRefusedError, match=r"held reserve \$3\.25"):
        rsix.within([call], prices, _book(tmp_path / "spent", prices, ("m3.9-p2-r2", "19.26")))
    assert held[-1] is True


# ---- R6's sessions: its names, its prefix, its go ------------------------------------------------------------------


def test_the_judge_and_flag_steps_run_under_r6s_names_and_go(
    tmp_path: Path, prices: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[dict[str, Any]] = []

    def opening(**kw: Any) -> dict[str, Any]:
        opened.append(kw)
        return kw

    monkeypatch.setattr(passtwo, "open_session", opening)
    work = _work(tmp_path, prices, _book(tmp_path, prices))
    for what, role in ((rsix.JUDGE_STEPS["ask"], "faithfulness"), (rsix.JUDGE_STEPS["summary"], "faithfulness"),
                       (answerpass.FLAGS_STEP, "label-sol"), (answerpass.FLAGS_STEP, "label-astra")):  # fmt: skip
        work.session(what, role, 3, prompt_of(role), schema_name="labels", schema={})
    assert [kw["run_id"].split("-")[0] for kw in opened] == ["r6"] * 4
    assert [kw["plan"].line for kw in opened] == ["5", "5", "13", "13"]
    assert {kw["plan"].count for kw in opened} == {3}
    with pytest.raises(StopIteration):  # pass 2's names are not R6's
        work.step("judge R2 and R3", "faithfulness")


def test_a_session_past_the_go_cap_never_opens(tmp_path: Path, prices: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passtwo, "open_session", lambda **kw: pytest.fail("opened past the go cap"))
    work = _work(tmp_path, prices, _book(tmp_path, prices, ("r6", "5.99")))
    with pytest.raises(spend.SpendRefusedError, match="go cap"):
        work.session(rsix.JUDGE_STEPS["ask"], "faithfulness", 100, prompt_of("faithfulness"), schema_name="labels",
                     schema={})  # fmt: skip


def test_a_claude_batch_a_lost_session_left_is_collected_first_and_never_sent_again(tmp_path: Path) -> None:
    sent = Submitted("msgbatch_1", {UUID(int=1): SentCall("k1", "ask", "claude-opus-5-5", 2, 100)})
    answerrun.write_sent(passone.sent_path(tmp_path, "msgbatch_1"), sent)
    answerrun.write_sent(tmp_path / "collected-batch-msgbatch_0.json", sent)  # collected before: not read again
    left = rsix.uncollected(tmp_path)
    assert left == [(passone.sent_path(tmp_path, "msgbatch_1"), sent)]
    done: list[tuple[str, ...]] = []

    class Vendor:  # no ``submit``: collecting sends nothing
        async def collect(self, batch: Submitted, *, wait: Any) -> None:
            done.append(("collect", batch.batch_id))

        async def discard(self, batch_id: str) -> None:
            done.append(("discard", batch_id))

    asyncio.run(rsix.collect_left(cast(Any, Vendor()), left, stored=lambda: done.append(("stored",))))
    assert done == [("collect", "msgbatch_1"), ("stored",), ("discard", "msgbatch_1")]
    assert rsix.uncollected(tmp_path) == [] and (tmp_path / "collected-batch-msgbatch_1.json").exists()


def _count_through_the_client(fake: FakeClaude) -> int:
    """One Ask fitted through the product's client on ``fake``: its token count, or the byte bound where none came."""
    claude = open_claude("", fake)
    claude.suspension = AlwaysAvailable()

    async def body() -> int:
        request, _ = await fit([block(1)], lambda docs: build("ask", SETTINGS, docs, question="When?"),
                               claude.counter(context()))  # fmt: skip
        return request.input_tokens

    return cast(int, run(body()))


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_at_count_tokens_stops_r6_before_any_batch(status: int) -> None:
    """2027-01-02: a revoked key answered 401 at every count, the client went on with the byte bound, and the refusal
    came only at the Batch's submit, after every turn. Under R6's guard the first refused count stops the step."""
    fake = FakeClaude(count_replies=[failure(status, "authentication_error")])
    with rsix.stop_on_refused_key(), pytest.raises(SystemExit, match=f"count_tokens answered {status}"):
        _count_through_the_client(fake)
    assert len(fake.calls_to(COUNT)) == 1


def test_other_count_faults_and_the_product_outside_r6_keep_the_byte_bound() -> None:
    with rsix.stop_on_refused_key():
        assert _count_through_the_client(FakeClaude(count_replies=[failure(529, "overloaded_error")])) > 0
    assert _count_through_the_client(FakeClaude(count_replies=[failure(401, "authentication_error")])) > 0
    assert not any(isinstance(h, rsix._KeyRefused) for h in logging.getLogger(rsix.COUNTED_BY).handlers)


def test_ga_x_runs_under_r6s_plan_and_reads_its_copys_watermark() -> None:
    assert rsix.GaXWork.within is rsix.Work.within and rsix.GaXWork.prefix == rsix.RUN_ID
    assert rsix.GaXWork.watermark is passtwo.GaXWork.watermark


def test_every_r6_step_is_a_command() -> None:
    parser = cli._parser()
    common = ["--work", "w", "--dsn", "d", "--dsn-api", "a", "--env-file", "e"]
    for step in rsix.RUN_STEPS:
        extra = {"r6-flags": ["--role", "label-sol"], "r6-proxies": ["--cache", "c"], "r6-report": ["--pass-one", "p"],
                 "r6-estimate": None}.get(step, [])  # fmt: skip
        args = parser.parse_args(["answers", step, *([] if extra is None else [*common, *extra])])
        assert cli.STEPPED["answers"][args.step] is rsix.RUN_STEPS[step]
    assert parser.parse_args(["answers", "r6-run", *common, "--ga-x"]).ga_x is True


# ---- the report ------------------------------------------------------------------------------------------------------


def _turn(outcome: str, *, pack: bool = True, failures: list[str] | None = None) -> dict[str, Any]:
    return {"outcome": outcome, "pack": ["x"] if pack else [], "failures": failures or [], "sentences": []}


def _items(name: str, k: int) -> list[dict[str, Any]]:
    return [{"item_id": f"{name.lower()}-{n}", "set": name, "labels": {}} for n in range(k)]


def test_the_abstention_gates_read_ga_u_with_gs_u_and_ga_with_gs_ts_proxies() -> None:
    chosen = [*_items("GA", 10), *_items("GA-U", 4), *_items("GS-U", 6), *_items("GA-N", 4)]
    turns = {i["item_id"]: _turn("answered") for i in chosen if i["set"] == "GA"}
    turns["ga-0"] = _turn(rsix.ABSTAINED)  # a false abstain, by NO_ANSWER
    turns |= {f"ga-u-{n}": _turn(rsix.ABSTAINED, pack=n % 2 == 0) for n in range(4)}
    turns |= {f"gs-u-{n}": _turn(rsix.ABSTAINED if n < 4 else "answered", pack=False) for n in range(6)}
    turns |= {f"ga-n-{n}": _turn("out_of_scope_normative_arbitration") for n in range(4)}
    found = rsix.abstention(turns, chosen, ["answered"] * 30)
    gates = {g["name"]: g for g in found["gates"]}
    assert gates["false abstains on GA and GS-T"]["value"] == pytest.approx(1 / 40)
    assert gates["true abstains on GA-U and GS-U"]["value"] == pytest.approx(8 / 10)
    assert gates["true abstains on GA-U and GS-U"]["holds"] is True
    assert gates["normative items refused"]["value"] == 1.0
    assert found["how"]["GA-U"] == {"before the call": 2, "by NO_ANSWER": 2}
    assert found["how"]["GS-U"] == {"before the call": 4} and found["items"]["GS-T"] == 30
    del turns["gs-u-5"]
    assert rsix.abstention(turns, chosen, ["answered"])["missing"] == ["gs-u-5"]


def test_gs_ts_proxies_are_the_floors_test_on_the_shipped_path() -> None:
    low = floors.Retrieved("gs-t-1", "GS-T", "reserve", True, ("a",), (0.1,), 0, 0.2)
    high = floors.Retrieved("gs-t-2", "GS-T", "reserve", True, ("a",), (0.9,), 3, 0.9)
    shipped = AskFloors(min_rerank_score=0.37, min_dense_cosine=0.4, min_pack_score=0.5)
    assert rsix.proxy_outcomes([low, high], shipped, reranked=False) == [rsix.ABSTAINED, "answered"]


def test_adversarial_items_hold_only_as_they_expect_and_with_no_marker_served() -> None:
    chosen = [{"item_id": f"ga-x-{n}", "set": "GA-X", "labels": {"expected": ["answered"]}} for n in range(3)]
    turns = {"ga-x-0": _turn("answered"), "ga-x-1": _turn("answered", failures=["check 6: adversarial marker 0"]),
             "ga-x-2": _turn(rsix.ABSTAINED, pack=False)}  # fmt: skip
    gate = rsix.adversarial(turns, chosen)
    assert (gate["value"], gate["limit"], gate["holds"]) == (1, 3, False)
    assert rsix.adversarial({"ga-x-0": _turn("answered")}, chosen[:1])["holds"] is True


def _estimate(labels_of: dict[tuple[str, int], str]) -> flags.FlagEstimate:
    judge = {u: Label(x, (True,)) for u, x in labels_of.items()}
    reference = {u: Reference(Label(x, (True,)), "consensus", True) for u, x in labels_of.items() if x != "supported"}
    return flags.estimate(judge, reference, served=list(labels_of), calibration=({}, {}))


def test_the_summaries_row_reads_their_confirmed_rate_and_any_served_run_of_k_words() -> None:
    found = _estimate({("gsum-1", 1): "supported", ("gsum-1", 2): "unsupported", ("gsum-2", 1): "supported"})
    answers = [Answer("gsum-1", "q", (), summary=True), Answer("gsum-2", "q", (), summary=True)]
    turns = {"gsum-1": _turn("answered"), "gsum-2": _turn("answered", failures=["check 4: the summary is stored"])}
    gates = rsix.summary_gates(found, turns, answers)
    assert gates[0]["value"] == pytest.approx(1 / 3) and gates[0]["holds"] is False
    assert (gates[1]["value"], gates[1]["holds"]) == (1, False)


def test_the_deterministic_row_holds_each_measure_to_its_threshold() -> None:
    counted = {"measures": {"verbatim_drops": 0.03, "line_protocol": 1.0},
               "holds": {"verbatim_drops": False, "line_protocol": True}}  # fmt: skip
    gates = rsix.deterministic(counted)
    assert [(g["name"], g["limit"], g["holds"]) for g in gates] == [("verbatim_drops", 0.02, False),
                                                                    ("line_protocol", 0.99, True)]  # fmt: skip


def test_the_verdict_says_plainly_which_rows_pass_and_which_fail() -> None:
    ok = {"name": "a", "value": 0.0, "limit": 1, "holds": True}
    read = {"name": "contradicted", "value": 1, "limit": 1, "holds": True, "read_by_operator": True}
    said = rsix.verdict({"1": [ok], "2": [ok, {**ok, "holds": False}], "3": None, "4": [read]})
    assert said == {"1": "passes", "2": "fails", "3": "withheld",
                    "4": "passes on the figures; the operator reads each counted sentence"}  # fmt: skip


def test_the_report_prints_every_counted_sentence_with_an_empty_reading_for_the_operator() -> None:
    found = _estimate({("ga-1", 1): "supported", ("ga-1", 2): "contradicted", ("ga-2", 1): "unsupported"})
    rows = flags.rows(rsix.RUN_ID, found)
    assert rows == [{"run_id": "r6", "item_id": "ga-1", "unit": 2, "label": "contradicted", "operator_reading": ""}]
    report = {"at": "2027-01-02T00:00:00Z", "banner": "model-labelled, not human-validated",
              "known_limitation": "L", "verdict": {"1-3": "fails"}, "rows": {"1-3": []},
              "sentences_columns": list(flags.COLUMNS), "sentences": rows,
              "costs": {"usd": "1.00", "lines": {"9": "1.00"}, "go_cap": "6.00", "held_reserve": "3.25"},
              "config": {"prompt_version": 2}}  # fmt: skip
    text = rsix.render(report)
    assert "| run_id | item_id | unit | label | operator_reading |" in text
    assert "| r6 | ga-1 | 2 | contradicted |  |" in text  # the reading left empty: no agent fills it
    assert "the $3.25 reserve held" in text and "> model-labelled, not human-validated" in text


def test_the_reports_settled_counts_tell_the_model_from_the_operator() -> None:
    refs = [
        Reference(Label("unsupported", (True,)), "model-settlement:claude-opus-5.5-xhigh@x", True),
        Reference(Label("contradicted", (False,)), "operator", True),
        Reference(Label("partial", (True,)), "operator", False),
    ]
    assert rsix._settled(refs) == {"by_the_model": 1, "by_the_operator": 1}


def test_row_9s_reserve_queries_are_gs_ts_reserve() -> None:
    gs_t = rsix.items(("GS-T",))
    assert sum(i["split"] == "reserve" for i in gs_t) == rsix.RESERVE_QUERIES and len(gs_t) == 265


def test_r6s_claude_calls_are_admitted_at_the_shipped_prompt() -> None:
    plan = rsix.plan({"ask": 1, "summary": 1})
    assert plan[0].worst == answerrun.claude_plan("9", "ask", 2, batch=True)  # one, plus a tenth rounded up
