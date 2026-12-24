"""The fixture CPU benchmark (M4c.9; spec Part 04 §4.14 "Throughput"; the code of REQ-C3-19, which M4c.7 stamps on
the VM; REQ-D2-07's ``vm_cpu_factor``): it reads a recorded fixture through the adapter over the loopback fixture
server, prints CPU per file and per allowlisted page, and its rows parse into the worksheet's input as they are."""

from __future__ import annotations

import csv
import importlib.util
import io
from pathlib import Path
from types import ModuleType

import pytest
from es_eval import cpubench

ROOT = Path(__file__).resolve().parents[2]
WORKSHEET = ROOT / "docs" / "design" / "capacity" / "worksheet.py"


def _worksheet() -> ModuleType:
    spec = importlib.util.spec_from_file_location("capacity_worksheet", WORKSHEET)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sample() -> cpubench.CpuSample:
    return cpubench.measure(cpubench.DEFAULT_FIXTURE, passes=3)


def test_it_prints_cpu_per_file_and_per_page_for_the_fixture(sample: cpubench.CpuSample) -> None:
    assert sample.passes == 3 and sample.captures > sample.allowlisted > 0
    assert sample.total_s > sample.extract_s > 0
    assert sample.per_file_s > 0 and sample.per_page_ms > 0
    found = list(csv.DictReader(io.StringIO(cpubench.to_csv(cpubench.rows(sample, label="ci", day="2026-12-24"))),
                                fieldnames=cpubench.FIELDS))  # fmt: skip
    assert [r["name"] for r in found] == [cpubench.PER_FILE, cpubench.PER_PAGE]
    assert float(found[0]["value"]) == pytest.approx(sample.per_file_s, rel=1e-5)
    assert float(found[1]["value"]) == pytest.approx(sample.per_page_ms, rel=1e-5)


def test_its_rows_parse_into_the_worksheets_input_without_editing_the_csv(
    sample: cpubench.CpuSample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The VM's rows, with the build machine's as the reference: the ``vm_cpu_factor`` row replaces its line as it
    is, the other two join, and ``worksheet.py`` loads the file."""
    worksheet = _worksheet()
    assert tuple(worksheet.FIELDS) == cpubench.FIELDS
    reference = cpubench.read_reference(cpubench.to_csv(cpubench.rows(sample, label="build machine", day="2026-12-24")))
    vm = cpubench.CpuSample(sample.fixture, sample.passes, sample.captures, sample.allowlisted,
                            sample.total_s * 1.5, sample.extract_s * 1.5)  # fmt: skip
    printed = cpubench.to_csv(cpubench.rows(vm, label="es-vm", day="2026-12-24", reference=reference))
    by_name = {line.split(",", 1)[0]: line for line in printed.splitlines()}
    assert set(by_name) == {cpubench.PER_FILE, cpubench.PER_PAGE, cpubench.FACTOR}
    original = (ROOT / "docs" / "design" / "capacity" / "assumptions.csv").read_text(encoding="utf-8").splitlines()
    replaced = [by_name["vm_cpu_factor"] if line.startswith("vm_cpu_factor,") else line for line in original]
    assert replaced != original
    edited = tmp_path / "assumptions.csv"
    edited.write_text("\n".join([*replaced, by_name[cpubench.PER_FILE], by_name[cpubench.PER_PAGE]]) + "\n")
    monkeypatch.setattr(worksheet, "CSV_PATH", edited)
    loaded = worksheet.load()
    assert loaded["vm_cpu_factor"]["value"] == pytest.approx(1.5, rel=1e-3)
    assert loaded["vm_cpu_factor"]["evidence"] == "measured" and "es-vm" in loaded["vm_cpu_factor"]["source"]
    assert loaded[cpubench.PER_PAGE]["unit"] == "CPU-ms/page"


def test_the_reference_round_trips_and_must_be_the_same_fixture(sample: cpubench.CpuSample) -> None:
    back = cpubench.read_reference(cpubench.to_csv(cpubench.rows(sample, label="x", day="2026-12-24")))
    assert (back.fixture, back.passes, back.captures, back.allowlisted) == (
        sample.fixture, sample.passes, sample.captures, sample.allowlisted,
    )  # fmt: skip
    assert back.total_s == pytest.approx(sample.total_s, rel=1e-4)
    other = cpubench.CpuSample("other.warc.gz", 3, 1, 1, 1.0, 0.5)
    with pytest.raises(ValueError, match="another fixture"):
        cpubench.factor(other, sample)
