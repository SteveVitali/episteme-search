"""Answer labels settled by the model until the operator settles them (spec §10.10 and §10.7 as amended by Q-113;
REQ-D3-11, REQ-F3-08, REQ-F3-13, REQ-F3-15; M4c.10d, ADR-090). A fake session runner answers; no ``claude`` is started
and no socket is opened. Synthetic text only (I-6)."""

from __future__ import annotations

import itertools
import json
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from es_eval import cli, labels, passtwo, reference, runreport, settlemodel
from es_eval.audit import PayloadRefusedError
from es_eval.golden import BANNER
from es_eval.labels import (
    LABELERS,
    MODEL_SETTLER,
    Disagreement,
    Label,
    ModelRead,
    ModelSettlement,
    Settlement,
    consensus,
    model_settled,
    read_model_settlements,
    read_packets,
    read_settlements,
    settle,
    settled_as,
    write_packets,
)
from es_eval.reference import LabelRefusedError, SessionFailedError

from es.ops.copy_cache import CacheInsideRepositoryError
from tests.lint.evaluation import is_prose
from tests.support.evaluation import CLOCK, answer, label, views
from tests.support.pins import REPO_ROOT

SOL, ASTRA = LABELERS
VIEWS = views(1, 2, 3)
ANSWERS = [
    answer("ga-001", ("The ferry resumes.", (1,)), ("Pier 2 closes.", (2, 3))),
    answer("ga-002", ("Maren Holt spoke.", (3,))),
    answer("ga-003", ("The vote passed.", (1, 2))),
    answer("sum-001", ("The harbor reopens.", (2,)), summary=True),
]
BY_ROLE = {
    SOL: {("ga-001", 1): label("supported"), ("ga-001", 2): label("partial", True, False),
          ("ga-002", 1): label("unsupported", person=True), ("ga-003", 1): label("supported", True, True)},
    ASTRA: {("ga-001", 1): label("supported"), ("ga-001", 2): label("partial", True, True),
            ("ga-002", 1): label("contradicted"), ("ga-003", 1): label("supported", True, True),
            ("sum-001", 1): label("supported")},
}  # fmt: skip
OPEN = [("ga-001", 2), ("ga-002", 1), ("sum-001", 1)]  # the three disagreements
MARKER_TEXT = "- Model-improvement setting: `off`\n- Recorded on: `2026-09-20`\n"


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test of this file starts a process: ``claude`` would be a real session."""

    def refuse(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a test started a process")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


class Sessions:
    """The fake runner: ``answer(item, n)`` is the label of the n-th read of the packet whose sentence is ``item``;
    each call is a fresh session with its own id, unique across runners as a real session's is."""

    made = itertools.count(1)

    def __init__(self, answer: Callable[[str, int], Any], model: str = "claude-opus-5-5") -> None:
        self.answer, self.model = answer, model
        self.calls: list[tuple[list[str], str, dict[str, str]]] = []
        self.reads: dict[str, int] = {}

    def __call__(self, command: Sequence[str], prompt: str, environment: Mapping[str, str]) -> str:
        self.calls.append((list(command), prompt, dict(environment)))
        sentence = prompt.split("[output sentence]\n", 1)[1].split("\n", 1)[0]
        n = self.reads[sentence] = self.reads.get(sentence, 0) + 1
        said = self.answer(sentence, n)
        if isinstance(said, BaseException):
            raise said
        return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                           "session_id": f"session-{next(Sessions.made)}", "modelUsage": {self.model: {}},
                           "structured_output": said if isinstance(said, dict) else {"label": said}})  # fmt: skip


def by_sentence(table: Mapping[str, Sequence[str]]) -> Callable[[str, int], Any]:
    return lambda sentence, n: table[sentence][n - 1]


THREE = {"Pier 2 closes.": ["partial", "supported", "partial"], "Maren Holt spoke.": ["unsupported"] * 3,
         "The harbor reopens.": ["supported", "partial", "contradicted"]}  # fmt: skip


@pytest.fixture
def packets(tmp_path: Path) -> Path:
    directory = tmp_path / "h7"
    write_packets(directory, ANSWERS, BY_ROLE, OPEN, VIEWS)
    return directory


@pytest.fixture
def setup(tmp_path: Path) -> SimpleNamespace:
    marker = tmp_path / "h5.md"
    marker.write_text(MARKER_TEXT, encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    return SimpleNamespace(marker=marker, env={"HOME": str(home), "USER": "tester", "LANG": "C.UTF-8", "PATH": "/x"})


def take(directory: Path, setup: SimpleNamespace, runner: Sessions, **extra: Any) -> settlemodel.SettleRun:
    return settlemodel.run(directory, marker=setup.marker, environment=setup.env, runner=runner, clock=CLOCK,
                           **extra)  # fmt: skip


def packet_of(directory: Path, item_id: str) -> Disagreement:
    return next(p for p in read_packets(directory / "disagreements.jsonl") if p.item_id == item_id)


# ---- the rule (deliverable 11) -------------------------------------------------------------------------------------


def test_the_label_two_of_three_reads_give_settles_and_three_labels_leave_it_open(packets: Path) -> None:
    pier = packet_of(packets, "ga-001")  # Sol: partial [T, F]; Astra: partial [T, T]
    assert model_settled(pier, ["supported", "partial", "partial"]) == Label("partial", (True, True))  # not the first
    assert model_settled(pier, ["unsupported", "unsupported", "unsupported"]) == Label("unsupported", (True, False))
    assert model_settled(pier, ["supported", "partial", "contradicted"]) is None
    with pytest.raises(ValueError, match="takes 3 reads"):
        model_settled(pier, ["partial", "partial"])


@pytest.mark.parametrize(("key", "name"), [("s", "supported"), ("p", "partial"), ("u", "unsupported"),
                                           ("c", "contradicted")])  # fmt: skip
def test_the_citation_rule_is_the_operators_key_reused(packets: Path, key: str, name: str) -> None:
    pier = packet_of(packets, "ga-001")
    assert labels._chosen(key, pier) == settled_as(name, pier) == model_settled(pier, [name, name, "supported"])


def _model_row(packet: Disagreement, settled: Label | None) -> ModelSettlement:
    read = ModelRead("partial", "claude-opus-5-5", "xhigh", "2026-12-30T00:00:00Z", "s", "0" * 64)
    return ModelSettlement(packet.item_id, packet.unit, packet.sentence_sha256, MODEL_SETTLER, "settle-model-1",
                           (read, read, read), settled, "2026-12-30T00:00:00Z")  # fmt: skip


def test_an_operator_row_replaces_the_models_and_the_model_beats_nothing(packets: Path) -> None:
    pier, holt, harbor = (packet_of(packets, i) for i in ("ga-001", "ga-002", "sum-001"))
    model = [_model_row(pier, Label("partial", (True, True))), _model_row(holt, Label("unsupported", (False,))),
             _model_row(harbor, None)]  # fmt: skip
    found, left = consensus(ANSWERS, BY_ROLE, model)
    assert left == []
    assert found[("ga-001", 2)] == labels.Reference(Label("partial", (True, True)), MODEL_SETTLER)
    assert found[("ga-002", 1)] == labels.Reference(Label("unsupported", (False,), True), MODEL_SETTLER)
    assert found[("sum-001", 1)] == labels.Reference(Label("unsupported", (False,)), MODEL_SETTLER, settled=False)
    assert all(r.labeler != "operator" for u, r in found.items() if u in OPEN)  # a model row never yields operator
    # the operator settles later: 's' on the pier and 'x' on Holt; the model's rows are kept, and lose
    path = packets / "settlements.jsonl"
    keys: Iterator[str] = iter("sx")
    settle([pier, holt], path, CLOCK, read_key=lambda: next(keys), show=lambda _t: None)
    operator: list[Settlement | ModelSettlement] = [*read_settlements(path)]
    for rows in ([*model, *operator], [*operator, *model]):  # order does not matter
        found, left = consensus(ANSWERS, BY_ROLE, rows)
        assert found[("ga-001", 2)] == labels.Reference(Label("supported", (True, True)), "operator")
        assert found[("ga-002", 1)] == labels.Reference(Label("unsupported", (False,), True), "operator", False)
        assert found[("sum-001", 1)].labeler == MODEL_SETTLER and left == []


def test_a_changed_sentence_matches_no_model_settlement(packets: Path) -> None:
    row = _model_row(packet_of(packets, "ga-002"), Label("supported", (True,)))
    later = [answer("ga-002", ("Maren Holt resigned.", (3,)))]
    assert consensus(later, BY_ROLE, [row]) == ({}, [("ga-002", 1)])


# ---- the command (deliverable 12) ----------------------------------------------------------------------------------


def test_each_packet_gets_three_fresh_blind_sessions_through_labels_machinery(
    packets: Path, setup: SimpleNamespace
) -> None:
    runner = Sessions(by_sentence(THREE))
    done = take(packets, setup, runner)
    assert (len(done.read), done.failed, done.error) == (9, [], None)
    commands = {json.dumps(c) for c, _p, _e in runner.calls}
    assert commands == {json.dumps(reference.session_command(settlemodel.READ_SCHEMA))}
    command = runner.calls[0][0]
    for flag in ("-p", "--no-session-persistence"):
        assert flag in command
    assert command[command.index("--model") + 1] == "claude-opus-5-5"
    assert command[command.index("--effort") + 1] == "xhigh"
    assert command[command.index("--tools") + 1] == ""
    assert all(e == setup.env for _c, _p, e in runner.calls)
    by_packet: dict[str, set[str]] = {}
    for _c, prompt, _e in runner.calls:
        by_packet.setdefault(prompt.split("[output sentence]\n")[1].split("\n")[0], set()).add(prompt)
    assert {k: len(v) for k, v in by_packet.items()} == dict.fromkeys(THREE, 1)  # one prompt, three reads
    files = sorted(p.name for p in (packets / "model-reads").iterdir())
    assert len(files) == 9 and all(f.endswith(("-r1.json", "-r2.json", "-r3.json")) for f in files)


def test_the_prompt_holds_the_sentence_and_its_passages_and_nothing_of_the_labels(packets: Path) -> None:
    pier = packet_of(packets, "ga-001")
    text, sha = settlemodel.prompt_for(pier, settlemodel.prompt_of(), settlemodel.forbidden_of(pier))
    assert text.startswith(settlemodel.prompt_of().text)
    assert "[output sentence]\nPier 2 closes." in text
    assert "[passage 1]\nExample Gazette" in text and "Headline 2" in text and "Headline 3" in text
    for absent in ("partial", "supports", "does not", "ga-001", SOL, ASTRA, "gpt-", "label-", "faith"):
        assert absent not in text.split("[output sentence]")[1], absent
    assert len(sha) == 64


@pytest.mark.parametrize(
    "word",
    ["label-sol", "label-astra", "faithfulness", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "label-sol-1",
     "label-astra-1", "faith-1", "ga-001", "partial; [1] supports, [2] does not", "partial; [1] supports, [2] supports",
     "claude-opus-5-5", "R1"],
)  # fmt: skip
def test_each_forbidden_string_is_refused_by_the_audit(packets: Path, word: str) -> None:
    pier = packet_of(packets, "ga-001")
    leaked = replace(pier, sentence=f"{pier.sentence} {word}")
    forbidden = settlemodel.forbidden_of(pier, ("claude-opus-5-5", "R1"))
    with pytest.raises(PayloadRefusedError, match="forbidden string"):
        settlemodel.prompt_for(leaked, settlemodel.prompt_of(), forbidden)
    passage = replace(pier, passages=(pier.passages[0], f"{pier.passages[1]} {word}"))
    with pytest.raises(PayloadRefusedError, match="forbidden string"):
        settlemodel.prompt_for(passage, settlemodel.prompt_of(), forbidden)


def test_a_stopped_run_resumes_and_a_non_zero_exit_stops_the_loop(packets: Path, setup: SimpleNamespace) -> None:
    failing = Sessions(lambda s, n: SessionFailedError(2, "usage limit") if s == "Maren Holt spoke." else "partial")
    done = take(packets, setup, failing)
    assert done.error is not None and "exited 2" in done.error and len(done.failed) == 1
    assert len(done.read) == 3 and len(failing.calls) == 4  # the pier's three, then Holt's first: the loop stops
    kept = json.loads((packets / "model-reads" / f"{done.failed[0]}.err").read_text(encoding="utf-8"))
    assert (kept["exit"], kept["stderr"]) == (2, "usage limit")
    again = Sessions(by_sentence(THREE))
    done = take(packets, setup, again)
    assert (len(done.read), done.error) == (6, None) and len(again.calls) == 6  # only the reads still missing
    assert take(packets, setup, Sessions(by_sentence(THREE))).read == []


def test_a_read_outside_the_schema_is_kept_aside_and_runs_again(packets: Path, setup: SimpleNamespace) -> None:
    odd = Sessions(lambda s, n: {"label": "maybe"} if (s, n) == ("Pier 2 closes.", 2) else THREE[s][n - 1])
    done = take(packets, setup, odd)
    assert len(done.read) == 8 and len(done.failed) == 1 and done.error is None
    assert done.failed[0].endswith("-r2") and (packets / "model-reads" / f"{done.failed[0]}.err").exists()
    again = Sessions(lambda s, n: "supported")
    assert take(packets, setup, again).read == [done.failed[0]] and len(again.calls) == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s, _h: s.marker.write_text("nothing recorded\n", encoding="utf-8"), "HUMAN-H5 marker"),
        (lambda s, _h: s.env.update(ANTHROPIC_API_KEY="k"), "holds an Anthropic key"),
        (lambda s, h: (h / ".claude").mkdir() or (h / ".claude" / "settings.json").write_text(
            json.dumps({"apiKeyHelper": "x"}), encoding="utf-8"), "apiKeyHelper"),
    ],
)  # fmt: skip
def test_the_refusals_of_label_are_reused(packets: Path, setup: SimpleNamespace, change: Any, message: str) -> None:
    change(setup, Path(setup.env["HOME"]))
    runner = Sessions(by_sentence(THREE))
    with pytest.raises(LabelRefusedError, match=message):
        take(packets, setup, runner)
    assert runner.calls == []


def test_a_packet_already_settled_by_the_operator_or_the_model_takes_no_read(
    packets: Path, setup: SimpleNamespace
) -> None:
    keys: Iterator[str] = iter("s")
    settle([packet_of(packets, "ga-001")], packets / "settlements.jsonl", CLOCK, read_key=lambda: next(keys),
           show=lambda _t: None)  # fmt: skip
    labels.append_model_settlement(packets / "model-settlements.jsonl", _model_row(packet_of(packets, "ga-002"), None))
    runner = Sessions(by_sentence(THREE))
    done = take(packets, setup, runner)
    assert len(done.skipped) == 2 and len(runner.calls) == 3


def test_import_applies_the_rule_and_appends_one_row_a_packet(packets: Path, setup: SimpleNamespace) -> None:
    take(packets, setup, Sessions(by_sentence(THREE)))
    written = settlemodel.import_reads(packets, clock=CLOCK)
    rows = read_model_settlements(packets / "model-settlements.jsonl")
    assert rows == written and len(rows) == 3
    by_item = {r.item_id: r for r in rows}
    assert by_item["ga-001"].settled == Label("partial", (True, True))
    assert by_item["ga-002"].settled == Label("unsupported", (False,))
    assert by_item["sum-001"].settled is None
    for row in rows:
        assert (row.labeler, row.prompt_version, len(row.reads)) == (MODEL_SETTLER, "settle-model-1", 3)
        assert {(r.model, r.effort) for r in row.reads} == {("claude-opus-5-5", "xhigh")}
        assert len({r.session_id for r in row.reads}) == 3
        packet = packet_of(packets, row.item_id)
        assert {r.prompt_sha256 for r in row.reads} == {
            settlemodel.prompt_for(packet, settlemodel.prompt_of(), settlemodel.forbidden_of(packet))[1]
        }
    assert [r.label for r in by_item["ga-001"].reads] == THREE["Pier 2 closes."]
    before = (packets / "model-settlements.jsonl").read_bytes()
    assert settlemodel.import_reads(packets, clock=CLOCK) == []  # a row is never rewritten
    assert (packets / "model-settlements.jsonl").read_bytes() == before


def test_import_takes_a_reads_file_in_the_same_schema(packets: Path, setup: SimpleNamespace, tmp_path: Path) -> None:
    take(packets, setup, Sessions(by_sentence(THREE)))
    results = sorted((packets / "model-reads").glob("*.json"))
    reads_file = tmp_path / "reads.jsonl"
    reads_file.write_text("".join(p.read_text(encoding="utf-8") + "\n" for p in results), encoding="utf-8")
    for path in results:
        path.unlink()
    assert len(settlemodel.import_reads(packets, reads_file, CLOCK)) == 3


def test_two_valid_reads_are_not_a_settlement(packets: Path, setup: SimpleNamespace) -> None:
    take(packets, setup, Sessions(by_sentence(THREE)))
    for path in (packets / "model-reads").glob("*-r3.json"):
        path.unlink()
    assert settlemodel.import_reads(packets, clock=CLOCK) == []
    assert consensus(ANSWERS, BY_ROLE, read_model_settlements(packets / "model-settlements.jsonl"))[1] == OPEN


def _edit_one_read(packets: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = sorted((packets / "model-reads").glob("*-r2.json"))[0]
    row = json.loads(path.read_text(encoding="utf-8"))
    first = json.loads(path.with_name(path.name.replace("-r2", "-r1")).read_text(encoding="utf-8"))
    row["first_session"] = first["session"]["session_id"]  # what a reused session would carry
    change(row)
    row.pop("first_session")
    path.write_text(json.dumps(row), encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r["session"].update(modelUsage={"claude-sonnet-5-6": {}}), "not Claude Opus 5.5"),
        (lambda r: r.update(effort="high"), "at the effort xhigh"),
        (lambda r: r.update(prompt_sha256="0" * 64), "not the one the command builds"),
        (lambda r: r.update(prompt_version="settle-model-0"), "of the prompt settle-model-1"),
        (lambda r: r["session"].pop("session_id"), "a fresh session"),
        (lambda r: r["session"].update(session_id=r["first_session"]), "one fresh session a read"),
        (lambda r: r.update(read=1), "one read of each number"),
        (lambda r: r.update(sentence_sha256="f" * 64), "no packet"),
        (lambda r: r["session"].update(structured_output={"label": "maybe"}), "read schema"),
        (lambda r: r["session"].update(is_error=True), "ended in an error"),
        (lambda r: r.update(schema="es-reference-packet/1"), "es-model-read/1"),
    ],
)  # fmt: skip
def test_import_refuses_a_read_that_may_not_count(
    packets: Path, setup: SimpleNamespace, change: Any, message: str
) -> None:
    take(packets, setup, Sessions(by_sentence(THREE)))
    _edit_one_read(packets, change)
    with pytest.raises(LabelRefusedError, match=message):
        settlemodel.import_reads(packets, clock=CLOCK)
    assert not (packets / "model-settlements.jsonl").exists()


def test_reads_and_settlements_stay_outside_git(setup: SimpleNamespace) -> None:
    inside = REPO_ROOT / "eval" / "h7"
    with pytest.raises(CacheInsideRepositoryError):
        take(inside, setup, Sessions(by_sentence(THREE)))
    with pytest.raises(CacheInsideRepositoryError):
        settlemodel.import_reads(inside)
    assert not inside.exists()


def test_the_command_runs_and_imports(
    packets: Path, setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = Sessions(by_sentence(THREE))
    monkeypatch.setattr(reference, "run_session", runner)
    monkeypatch.setattr(reference, "session_environment", lambda: dict(setup.env))
    run = ["settle-model", "run", "--dir", str(packets), "--marker", str(setup.marker), "--forbid", "R-77"]
    assert cli.main(run, CLOCK) == 0
    assert "9 read(s) taken, 0 packet(s) already settled, 0 kept aside" in capsys.readouterr().out
    assert cli.main(["settle-model", "import", "--dir", str(packets)], CLOCK) == 0
    assert f"3 packet(s) recorded as {MODEL_SETTLER}: 2 settled, 1 left unsettled" in capsys.readouterr().out
    pier = packet_of(packets, "ga-001")
    with pytest.raises(PayloadRefusedError):  # --forbid reached the audit
        settlemodel.prompt_for(replace(pier, sentence="R-77"), settlemodel.prompt_of(),
                               settlemodel.forbidden_of(pier, ("R-77",)))  # fmt: skip


# ---- the reports (deliverable 13) ----------------------------------------------------------------------------------

DISCLOSED = "Claude Opus 5.5 settled 1 of the labelers' disagreements; Claude also wrote the answers being judged."


def _references(packets: Path, *, operator: str = "", model: Sequence[str] = ()) -> dict[Any, labels.Reference]:
    rows: list[Settlement | ModelSettlement] = []
    if operator:
        keys: Iterator[str] = iter(operator)
        settle([packet_of(packets, "ga-001")], packets / "settlements.jsonl", CLOCK, read_key=lambda: next(keys),
               show=lambda _t: None)  # fmt: skip
        rows += read_settlements(packets / "settlements.jsonl")
    for item_id in model:
        rows.append(_model_row(packet_of(packets, item_id), Label("supported", (True,))))
    return consensus(ANSWERS, BY_ROLE, rows)[0]


def test_a_report_over_a_model_settled_unit_prints_the_banner_the_value_the_counts_and_the_disclosure(
    packets: Path,
) -> None:
    references = _references(packets, operator="s", model=["ga-002"])
    given = {"judge:gpt-6.2-sol@label-sol-1": 4, "judge:gpt-6.2-astra@label-astra-1": 5}
    named, banner = runreport.labelled_by(given, references.values())
    assert named == given | {MODEL_SETTLER: 1}
    assert banner is not None and banner.startswith(f"{BANNER}. Labelers and versions: ")
    assert f"{MODEL_SETTLER} (1)" in banner
    assert f"Settlements: 1 by the operator, 1 by the model ({MODEL_SETTLER})." in banner and banner.endswith(DISCLOSED)
    told = labels.disclosure(references.values())
    assert told is not None and passtwo.banner_with(BANNER, references.values()) == f"{BANNER}. {told}"


def test_a_model_read_that_left_a_unit_open_is_counted_apart(packets: Path) -> None:
    rows = [_model_row(packet_of(packets, "ga-002"), None), _model_row(packet_of(packets, "sum-001"), Label(
        "supported", (True,)))]  # fmt: skip
    told = labels.disclosure(consensus(ANSWERS, BY_ROLE, rows)[0].values())
    assert told is not None and "0 by the operator, 1 by the model" in told
    assert "1 left unsettled, no two of the model's 3 reads alike" in told and told.endswith(DISCLOSED)


def test_a_report_with_operator_settlements_only_prints_neither_line(packets: Path) -> None:
    references = _references(packets, operator="s")
    given = {"judge:gpt-6.2-sol@label-sol-1": 4}
    named, banner = runreport.labelled_by(given, references.values())
    assert named == given and banner == f"{BANNER}. Labelers and versions: judge:gpt-6.2-sol@label-sol-1 (4)"
    assert labels.disclosure(references.values()) is None
    assert passtwo.banner_with(BANNER, references.values()) == BANNER


def _calibration(reference_: Mapping[Any, labels.Reference]) -> dict[str, Any]:
    found = SimpleNamespace(figures={}, passes=True)
    record = SimpleNamespace(role="faithfulness", model_requested="m", model_returned="m", prompt_version="faith-1",
                             prompt_sha256="0" * 64, effort="low", verdict="pass")  # fmt: skip
    return passtwo.calibration_report(found, [], reference_, [], sessions={}, record=record, at="2026-12-30")  # type: ignore[arg-type]


def test_the_judges_calibration_report_carries_the_disclosure_and_says_why_units_left(packets: Path) -> None:
    report = _calibration(_references(packets, operator="s", model=["ga-002"]))
    assert report["banner"].startswith(f"{BANNER}. Settlements: 1 by the operator, 1 by the model")
    assert report["banner"].endswith(DISCLOSED) and MODEL_SETTLER in report["natural"]["labeler"]
    assert report["natural"]["left_out_why"] == passtwo.LEFT_OUT_MODEL and "deferred" not in passtwo.LEFT_OUT_MODEL
    plain = _calibration(_references(packets, operator="s"))
    assert plain["banner"] == BANNER and plain["natural"]["left_out_why"] == passtwo.LEFT_OUT_DEFERRED


def test_the_judges_calibration_report_holds_no_prose_for_the_eval_text_scan(packets: Path) -> None:
    # The report is committed under eval/, whose eval-text scan refuses a run of prose (REQ-D3-02): M3.9's return pass
    # found LEFT_OUT_MODEL at 27 words, 22 of them plain.
    for report in (_calibration(_references(packets, operator="s", model=["ga-002"])),
                   _calibration(_references(packets, operator="s"))):  # fmt: skip
        assert [value for value in _strings(report) if is_prose(value)] == []


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _strings(child)


def test_pass_two_reads_both_settlement_files(packets: Path) -> None:
    keys: Iterator[str] = iter("s")
    settle([packet_of(packets, "ga-001")], packets / "settlements.jsonl", CLOCK, read_key=lambda: next(keys),
           show=lambda _t: None)  # fmt: skip
    labels.append_model_settlement(packets / "model-settlements.jsonl", _model_row(packet_of(packets, "ga-002"), None))
    found = passtwo.settlements_in(packets)
    assert [type(r) for r in found] == [Settlement, ModelSettlement]
    assert passtwo.settlements_in(packets / "absent") == []


def test_a_run_report_writes_the_unsettled_flags_as_packets_and_none_once_they_are_settled(tmp_path: Path) -> None:
    directory = tmp_path / "run" / "h7"
    _, left = consensus(ANSWERS, BY_ROLE, only=[("ga-001", 1), ("ga-001", 2), ("ga-002", 1)])
    path = runreport.write_open_flags(directory, ANSWERS, BY_ROLE, left, VIEWS)
    assert path == directory / "disagreements.jsonl"
    assert [(p.item_id, p.unit) for p in read_packets(path)] == [("ga-001", 2), ("ga-002", 1)]  # unsettled flags only
    first = read_packets(path)[0]
    labels.append_model_settlement(
        directory / "model-settlements.jsonl", _model_row(first, Label("partial", (True, True)))
    )
    _, left = consensus(ANSWERS, BY_ROLE, passtwo.settlements_in(directory), only=[("ga-001", 2), ("ga-002", 1)])
    assert left == [("ga-002", 1)]
    before = path.read_bytes()
    assert runreport.write_open_flags(directory, ANSWERS, BY_ROLE, left, VIEWS) is None  # no flag is new
    assert path.read_bytes() == before  # the settled packet stays reachable by settle and by import
    _, more = consensus(ANSWERS, BY_ROLE, passtwo.settlements_in(directory), only=[("ga-002", 1), ("sum-001", 1)])
    assert runreport.write_open_flags(directory, ANSWERS, BY_ROLE, more, VIEWS) == path
    assert [(p.item_id, p.unit) for p in read_packets(path)] == [("ga-001", 2), ("ga-002", 1), ("sum-001", 1)]
    keys: Iterator[str] = iter("uuu")
    settle(read_packets(path), directory / "settlements.jsonl", CLOCK, read_key=lambda: next(keys),
           show=lambda _t: None)  # fmt: skip
    before = path.read_bytes()
    _, left = consensus(ANSWERS, BY_ROLE, passtwo.settlements_in(directory),
                        only=[("ga-001", 2), ("ga-002", 1), ("sum-001", 1)])  # fmt: skip
    assert left == [] and runreport.write_open_flags(directory, ANSWERS, BY_ROLE, left, VIEWS) is None
    assert path.read_bytes() == before  # nothing written
    assert "settle-model" in runreport.SETTLE
    with pytest.raises(CacheInsideRepositoryError):
        runreport.write_open_flags(REPO_ROOT / "eval" / "h7", ANSWERS, BY_ROLE, [("ga-002", 1)], VIEWS)


def test_a_later_run_report_keeps_the_packets_import_and_the_operator_need(
    tmp_path: Path, setup: SimpleNamespace
) -> None:
    """A report run again after some flags were settled adds packets and drops none: the earlier reads still import,
    and the operator can still settle a unit the model settled."""
    directory = tmp_path / "run" / "h7"
    flagged = [("ga-001", 2), ("ga-002", 1)]
    runreport.write_open_flags(directory, ANSWERS, BY_ROLE, consensus(ANSWERS, BY_ROLE, only=flagged)[1], VIEWS)
    take(directory, setup, Sessions(by_sentence(THREE)))
    assert len(settlemodel.import_reads(directory, clock=CLOCK)) == 2
    widened = [*flagged, ("sum-001", 1)]
    _, left = consensus(ANSWERS, BY_ROLE, passtwo.settlements_in(directory), only=widened)
    assert left == [("sum-001", 1)]
    runreport.write_open_flags(directory, ANSWERS, BY_ROLE, left, VIEWS)
    take(directory, setup, Sessions(by_sentence(THREE)))
    assert [r.item_id for r in settlemodel.import_reads(directory, clock=CLOCK)] == ["sum-001"]
    keys: Iterator[str] = iter("c")
    pier = packet_of(directory, "ga-001")
    settle([pier], directory / "settlements.jsonl", CLOCK, read_key=lambda: next(keys), show=lambda _t: None)
    found, _ = consensus(ANSWERS, BY_ROLE, passtwo.settlements_in(directory), only=widened)
    assert found[("ga-001", 2)].labeler == "operator" and found[("ga-001", 2)].label.label == "contradicted"


def test_the_work_directorys_run_id_is_forbidden_without_being_named(packets: Path, setup: SimpleNamespace) -> None:
    (packets.parent / "run.json").write_text(json.dumps({"run_id": "R-2026-12-30"}), encoding="utf-8")
    pier = packet_of(packets, "ga-001")
    leaked = replace(pier, sentence=f"{pier.sentence} R-2026-12-30")
    (packets / "disagreements.jsonl").write_text(json.dumps(asdict(leaked)) + "\n", encoding="utf-8")
    runner = Sessions(by_sentence(THREE))
    with pytest.raises(PayloadRefusedError, match="forbidden string"):
        take(packets, setup, runner)
    assert runner.calls == []


def test_an_operators_x_counts_as_no_settlement(packets: Path) -> None:
    references = _references(packets, operator="x", model=["ga-002"])
    told = labels.disclosure(references.values())
    assert told is not None and "Settlements: 0 by the operator, 1 by the model" in told
    open_model = [_model_row(packet_of(packets, "sum-001"), None)]
    named, _ = runreport.labelled_by({}, consensus(ANSWERS, BY_ROLE, open_model)[0].values())
    assert named == {}  # an unsettled model reference gave no label
