"""``es-eval plan``, ``label`` and ``import`` through the command line (spec Part 10 §10.7, §10.8 "Reference
labeling"; REQ-A3-26; M1.8b AC-2, AC-4). Tier 1: no database, no network, no ``claude`` process."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from es_eval import cli, golden, reference

from es.clock import FakeClock

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "golden"


def _write(path: Path, source: golden.GoldenFile) -> Path:
    path.write_text("".join(json.dumps(line) + "\n" for line in [source.header, *source.items]), encoding="utf-8")
    return path


def test_plan_prints_split_fields_and_fails_on_a_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    valid = golden.read_golden_file(FIXTURES / "valid_gs_t.jsonl")
    assert cli.main(["plan", str(FIXTURES / "valid_gs_t.jsonl")]) == 0
    printed = json.loads(capsys.readouterr().out)
    [entry] = printed.values()
    assert entry["items"] == len(valid.items) and entry["problems"] == []
    assert {f["item_id"]: f["split"] for f in entry["split_fields"]} == {i["item_id"]: i["split"] for i in valid.items}
    broken = copy.deepcopy(valid)
    broken.items[0]["split"] = "test"  # a day-1 anchor in test: the chronological rule refuses it
    assert cli.main(["plan", str(_write(tmp_path / "broken.jsonl", broken))]) == 1
    assert json.loads(capsys.readouterr().out)[str(tmp_path / "broken.jsonl")]["problems"]


def test_label_and_import_on_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = "00000000-0000-7000-8000-000000000001"
    packets, results = tmp_path / "packets", tmp_path / "results"
    packets.mkdir()
    packet = {
        "schema": reference.PACKET_SCHEMA, "packet_id": "gst-001-01", "query_ids": ["gst-001"],
        "prompt_version": "ref-1",
        "prompt_sha256": "0" * 64, "instructions": "Grade.", "input": "Query: synthetic",
        "documents": [{"document_id": doc, "url_key": "river.example/1", "query_id": "gst-001"}],
        "json_schema": reference.grade_schema([doc]),
    }  # fmt: skip
    (packets / "gst-001-01.json").write_text(json.dumps(packet), encoding="utf-8")
    marker = tmp_path / "h5.md"
    marker.write_text("- Model-improvement setting: `off`\n- Recorded on: `2026-09-20`\n", encoding="utf-8")
    answer = {"type": "result", "subtype": "success", "is_error": False, "modelUsage": {"claude-opus-5-5": {}},
              "structured_output": {"grades": [{"document_id": doc, "grade": 3}]}}  # fmt: skip
    monkeypatch.setattr(reference, "run_session", lambda *_a: json.dumps(answer))
    clock = FakeClock(datetime(2026, 9, 25, tzinfo=UTC))
    assert cli.main(["label", "--packets", str(packets), "--results", str(results), "--marker", str(marker)],
                    clock) == 0  # fmt: skip
    assert "label: 1 labelled, 0 already done, 0 kept aside" in capsys.readouterr().out
    labels, record = tmp_path / "out" / "labels.jsonl", tmp_path / "out" / "record.jsonl"
    command = ["import", "--packets", str(packets), "--results", str(results), "--labels", str(labels),
               "--record", str(record)]  # fmt: skip
    assert cli.main(command) == 0
    assert "import: 1 label(s) from 1 packet(s)" in capsys.readouterr().out
    assert json.loads(labels.read_text(encoding="utf-8")) == {
        "query_id": "gst-001", "url_key": "river.example/1", "grade": 3,
        "labeler": "reference:claude-opus-5.5-xhigh@ref-1",
    }  # fmt: skip
    line = json.loads(record.read_text(encoding="utf-8"))
    assert (line["model"], line["effort"], line["labelled_at"]) == ("claude-opus-5-5", "xhigh", "2026-09-25T00:00:00Z")


def test_an_eval_command_saves_its_safety_records_in_a_scratch_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Part 03 §3.11.1 (M4c.5a): an evaluation database is throwaway, so a restriction an eval command writes (the
    replay's injected suppressions) saves its record to a scratch directory, never the bucket and never a refusal."""
    from es.shell import safety

    monkeypatch.delenv("ES_SAFETY_DIR", raising=False)
    monkeypatch.setenv("ES_BACKUP_BUCKET", "p-es-backup")
    seen: list[safety.SafetyStore] = []

    def command(argv: object, clock: object) -> int:
        seen.append(safety.process_store())
        return 0

    monkeypatch.setattr(cli, "_main", command)
    assert cli.main(["spend"]) == 0
    [store] = seen
    assert isinstance(store, safety.DirectoryStore)
    assert not store.root.exists()  # removed with the command
