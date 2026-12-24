"""The fixture CPU benchmark (spec Part 04 §4.14 "Throughput"; REQ-C3-19, whose id M4c.7 stamps; REQ-D2-07; M4c.9,
ADR-081).

§4.14's model is 12.3 CPU-seconds a file plus 47 ms an allowlisted page, measured on a laptop, times 1.5 for an
e2-standard-2 vCPU (``vm_cpu_factor``, assumed 1.0 to 2.5). The fixture benchmark replaces the factor: it reads one
recorded fixture file through the CC-NEWS adapter (S2 the reader, S3 the pre-filter over the test registry, S4 the
extraction and the guard, in this thread) and prints CPU per file and per allowlisted page for the machine it runs
on. Run once on the build machine and once on the deployed VM with the build machine's output as ``--reference``,
it adds the ``vm_cpu_factor`` row: the VM's CPU for the same reads over the reference's.

The fixtures are synthetic (Part 11 §11.4.4), so the absolute figures are a small file's, not a CC-NEWS file's; the
ratio is what the worksheet takes. A difference of more than 2x changes Part 10 §10.3's figures, not Part 04 (§4.14).

**Output.** Rows of ``docs/design/capacity/assumptions.csv`` (``name,value,unit,evidence,source,low,high,note``),
without a header, so a row replaces its line in the worksheet's input as it is, and ``worksheet.py`` loads it:
``fixture_cpu_per_file_s`` and ``fixture_cpu_per_allowlisted_ms`` always, ``vm_cpu_factor`` with ``--reference``.

``es-eval cpu-bench [--fixture <warc>] [--repeat N] [--label <machine>] [--reference <csv>]``; no network beyond a
loopback fixture server in this process, no database, no vendor.
"""

from __future__ import annotations

import argparse
import csv
import io
import random
import sys
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from es.clock import Clock
from es.extract.client import ExtractBatch
from es.sources.ccnews.adapter import CcNewsSource, unit_of
from es.sources.ccnews.client import CcNewsClient, TokenBucket
from es.sources.ccnews.records import RecordInput
from es.sources.port import Checkpoint

__all__ = ["FIELDS", "CpuSample", "add_commands", "factor", "measure", "rows", "to_csv"]

FIELDS = ("name", "value", "unit", "evidence", "source", "low", "high", "note")  # worksheet.py's header
REPO = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = REPO / "tests" / "fixtures" / "warc" / "pipeline.warc.gz"
PER_FILE, PER_PAGE, FACTOR = "fixture_cpu_per_file_s", "fixture_cpu_per_allowlisted_ms", "vm_cpu_factor"


@dataclass(frozen=True)
class CpuSample:
    """CPU of ``passes`` reads of one fixture file in this thread: ``extract_s`` in S4 (the per-page part), the rest
    reading and pre-filtering (the per-file part)."""

    fixture: str
    passes: int
    captures: int  # one pass's
    allowlisted: int  # one pass's
    total_s: float
    extract_s: float

    @property
    def per_file_s(self) -> float:
        return (self.total_s - self.extract_s) / self.passes

    @property
    def per_page_ms(self) -> float:
        return 1000 * self.extract_s / (self.passes * self.allowlisted) if self.allowlisted else 0.0


def measure(fixture: Path = DEFAULT_FIXTURE, passes: int = 20) -> CpuSample:
    """Read ``fixture`` ``passes`` times through the adapter over a loopback fixture server, timing this thread. One
    untimed pass comes first, so the extractor's first-use loading is not counted as a page's CPU."""
    from tests.support.fixture_server import FixtureServer  # noqa: PLC0415 -- the test harness, not the product
    from tests.support.pipeline import in_process_extract  # noqa: PLC0415
    from tests.support.registry import fixture_matcher  # noqa: PLC0415

    spent = [0.0]

    def extract(records: Sequence[RecordInput]) -> ExtractBatch:
        started = time.thread_time()
        try:
            return in_process_extract(records)
        finally:
            spent[0] += time.thread_time() - started

    path = (
        "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131231500-00109.warc.gz"  # a listed name; the bytes are the fixture's
    )
    counts: Counter[str] = Counter()
    with FixtureServer() as server:
        server.put(path, fixture.read_bytes())
        bucket = TokenBucket(rate=1e9)  # no pacing: the loopback server is this process's
        with CcNewsClient.fixture(server.base_url, bucket=bucket, rng=random.Random(0)) as client:  # noqa: S311
            source = CcNewsSource(client, fixture_matcher(), extract)
            for _ in source.read(unit_of(path)):  # the warm-up pass
                pass
            spent[0] = 0.0
            started = time.thread_time()
            for _ in range(passes):
                for item in source.read(unit_of(path)):
                    if isinstance(item, Checkpoint):
                        counts.update(item.counters)
            total = time.thread_time() - started
    return CpuSample(
        fixture.name, passes, counts["captures"] // passes, counts["allowlisted"] // passes, total, spent[0]
    )


def rows(sample: CpuSample, *, label: str, day: str, reference: CpuSample | None = None) -> list[dict[str, str]]:
    """The worksheet rows of ``sample`` (and the factor over ``reference``, the build machine's)."""
    source = f"M4c.9 fixture CPU benchmark ({sample.fixture}; {label}; {day})"
    shape = f"passes={sample.passes} captures={sample.captures} allowlisted={sample.allowlisted} (a pass)"
    out = [
        _row(PER_FILE, sample.per_file_s, "CPU-s/file", source, f"reading and pre-filter of the fixture file; {shape}"),
        _row(
            PER_PAGE, sample.per_page_ms, "CPU-ms/page", source, f"extraction and guard per allowlisted page; {shape}"
        ),
    ]
    if reference is not None:
        note = (
            f"{label} over the reference's CPU for the same reads ({reference.total_s / reference.passes:.4f} s a pass)"
        )
        out.append(_row(FACTOR, factor(sample, reference), "ratio", source, note))
    return out


def factor(sample: CpuSample, reference: CpuSample) -> float:
    """This machine's CPU a pass over the reference's, for the same fixture."""
    if (sample.fixture, sample.captures, sample.allowlisted) != (reference.fixture, reference.captures,
                                                                 reference.allowlisted):  # fmt: skip
        raise ValueError("the reference measured another fixture")
    return (sample.total_s / sample.passes) / (reference.total_s / reference.passes)


def _row(name: str, value: float, unit: str, source: str, note: str) -> dict[str, str]:
    return {"name": name, "value": f"{value:.6g}", "unit": unit, "evidence": "measured", "source": source,
            "low": "", "high": "", "note": note}  # fmt: skip


def to_csv(found: Iterable[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writerows(found)
    return buffer.getvalue()


def read_reference(text: str) -> CpuSample:
    """A reference machine's sample back from its printed rows (their notes carry the shape)."""
    found = {r["name"]: r for r in csv.DictReader(io.StringIO(text), fieldnames=FIELDS)}
    per_file, per_page = found[PER_FILE], found[PER_PAGE]
    fixture = per_file["source"].split("(", 1)[1].split(";", 1)[0]
    shape = dict(w.split("=", 1) for w in per_file["note"].split() if "=" in w)
    passes, captures, allowlisted = int(shape["passes"]), int(shape["captures"]), int(shape["allowlisted"])
    extract = float(per_page["value"]) * passes * allowlisted / 1000
    return CpuSample(fixture, passes, captures, allowlisted, float(per_file["value"]) * passes + extract, extract)


def add_commands(commands: Any) -> None:
    cpu = commands.add_parser("cpu-bench", help="the fixture CPU benchmark (§4.14; REQ-C3-19): worksheet rows")
    cpu.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    cpu.add_argument("--repeat", type=int, default=20, help="passes over the file (default 20)")
    cpu.add_argument("--label", default="this machine", help="names the machine in the rows' source")
    cpu.add_argument("--reference", type=Path, default=None, help="the build machine's rows: adds vm_cpu_factor")


def command(args: argparse.Namespace, clock: Clock) -> int:
    reference = read_reference(args.reference.read_text(encoding="utf-8")) if args.reference else None
    sample = measure(args.fixture, max(1, args.repeat))
    sys.stdout.write(to_csv(rows(sample, label=args.label, day=f"{clock.now():%Y-%m-%d}", reference=reference)))
    return 0
