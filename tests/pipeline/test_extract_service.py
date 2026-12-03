"""The ``extract`` service and its children (spec Part 04 §4.6 "Sandbox"; REQ-C3-09; M0.6 AC 1 and 2).

Real child processes, spawned the way production spawns them (``python -I`` with an empty environment), serve the
synthetic records of ``extract.warc.gz`` over a real Unix socket. The fault and probe children are test targets
(``tests/support/extract_faults.py``) running in the same sandbox; production's command line cannot name them.
The container half of AC 1 is ``tests/images/test_extract_container.py``.
"""

from __future__ import annotations

import dataclasses
import shutil
import socket
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from es.extract import protocol
from es.extract.client import ExtractClient, ExtractUnavailable
from es.extract.sandbox import CPU_SECONDS_PER_RECORD, MEMORY_LIMIT_BYTES
from es.extract.service import RECYCLE_EVERY, ChildDied, ChildProcess, ExtractService
from es.sources.ccnews.extraction import EXTRACTION_VID
from es.sources.ccnews.observe import observe
from es.sources.ccnews.records import Extracted, RecordInput, Skipped
from tests.support.extract_faults import FAULTY, PROBE
from tests.support.s4records import s4_records

# What the interpreter and the platform put in an empty environment: PEP 538's locale coercion sets LC_CTYPE, and
# macOS's runtime adds its text encoding. Nothing else may appear.
INTERPRETER_ENV = {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@contextmanager
def running(**options: Any) -> Iterator[tuple[ExtractService, ExtractClient]]:
    directory = Path(tempfile.mkdtemp(prefix="es-extract-", dir="/tmp"))  # AF_UNIX paths are short on macOS
    service = ExtractService(directory / "extract.sock", **options)
    ready = threading.Event()
    thread = threading.Thread(target=service.serve, args=(ready,), daemon=True)
    thread.start()
    try:
        assert ready.wait(120), "the extract service did not start"
        yield service, ExtractClient(directory / "extract.sock", timeout_seconds=120)
    finally:
        service.stop()
        thread.join(30)
        shutil.rmtree(directory, ignore_errors=True)


def records(*keys: str) -> list[RecordInput]:
    return [s4_records()[k] for k in keys]


def faulted(record: RecordInput, fault: str) -> RecordInput:
    """``record`` with a fault marker the ``faulty`` child acts on (``tests/support/extract_faults.py``)."""
    payload = record.payload + f"<!-- es-fixture-fault: {fault} -->".encode()
    return dataclasses.replace(record, payload=payload, length=len(payload))


def test_the_sandbox_bounds_are_the_specs() -> None:
    """§4.6: 1 GiB of address space, 10 CPU-seconds a record, a child recycled every 5,000 records."""
    assert (MEMORY_LIMIT_BYTES, CPU_SECONDS_PER_RECORD, RECYCLE_EVERY) == (2**30, 10, 5000)
    service = ExtractService(Path(tempfile.gettempdir(), "es-extract-unused.sock"))
    child = service.child
    assert (child.memory_bytes, child.cpu_seconds, service.recycle_every) == (2**30, 10, 5000)
    assert child.wall_seconds > child.cpu_seconds  # the wall bound backs the CPU limit, never pre-empts it


# ---- AC 1: the child's sandbox ---------------------------------------------------------------------------------------


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    # A secret in the parent's environment must not reach the child.
    monkeypatch.setenv("ES_DATABASE_URL", "postgresql://es_owner@db:5432/es")
    monkeypatch.setenv("ES_PROBE_UNIX", "/run/extract/extract.sock")
    child = ChildProcess(target=PROBE, cpu_seconds=2, memory_bytes=MEMORY_LIMIT_BYTES, wall_seconds=30)
    child.start()
    child.stop()
    report: dict[str, Any] = child.ready["report"]
    return report


def test_socket_connect_in_the_child_is_refused_by_the_hook(probe: dict[str, Any]) -> None:
    assert probe["connect_tcp"] == "SandboxViolation: socket.connect is refused in the extraction child"
    assert probe["connect_unix"] == "SandboxViolation: socket.connect is refused in the extraction child"


@pytest.mark.parametrize(
    ("operation", "event"),
    [
        ("subprocess", "subprocess.Popen"),
        ("os_system", "os.system"),
        ("os_exec", "os.exec"),
        ("posix_spawn", "os.posix_spawn"),
        ("ctypes", "ctypes.dlopen"),
        ("ctypes_loaded", "ctypes.dlsym"),  # a symbol of a library loaded before the hook
        ("ctypes_memory", "ctypes.cdata"),
        ("fork_exec", "_posixsubprocess.fork_exec"),
    ],
)
def test_the_hook_refuses_each_listed_operation(probe: dict[str, Any], operation: str, event: str) -> None:
    assert probe[operation] == f"SandboxViolation: {event} is refused in the extraction child"


def test_the_childs_environment_holds_no_secret(probe: dict[str, Any]) -> None:
    assert set(probe["environ"]) <= INTERPRETER_ENV, probe["environ"]


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS holds on Linux (the container, CI); macOS refuses it")
def test_the_childs_address_space_is_capped_at_1_gib(probe: dict[str, Any]) -> None:
    assert probe["memory_limited"] is True
    assert probe["rlimit_as"] == MEMORY_LIMIT_BYTES == 2**30


# ---- AC 1 and 2: a looping record and a poison record ---------------------------------------------------------------


def test_a_looping_record_is_killed_and_counted_and_the_batch_completes() -> None:
    batch = records("guard-article", "fault-loop", "date-jsonld")
    with running(target=FAULTY, cpu_seconds=1) as (service, client):
        result = client.extract(batch)
        assert service.restarts == 2  # the first death, then the second on the run alone
    assert result.results[1] == Skipped("extract_error", batch[1].offset)
    assert [type(r) for r in result.results] == [Extracted, Skipped, Extracted]
    assert result.counters["extract_error"] == 1


def test_a_poison_record_is_skipped_with_its_offset_and_the_rest_of_the_batch_completes() -> None:
    batch = records("date-og", "fault-crash", "guard-menu-video", "wire-dateline")
    with running(target=FAULTY, cpu_seconds=5) as (_service, client):
        result = client.extract(batch)
        healthy = client.extract(records("date-only"))  # the service serves on with a fresh child
    assert result.results[1] == Skipped("extract_error", batch[1].offset)
    for got, record in zip(result.results, batch, strict=True):
        if record is not batch[1]:
            assert isinstance(got, Extracted) and got.observation == _in_process(record).observation
    assert (result.counters["extract_error"], result.counters["guard_fail"]) == (1, 1)
    assert isinstance(healthy.results[0], Extracted)


def test_a_record_that_hangs_without_using_cpu_is_ended_by_the_wall_clock_bound() -> None:
    batch = [*records("date-og"), faulted(s4_records()["date-only"], "sleep")]
    with running(target=FAULTY, cpu_seconds=1, wall_seconds=2) as (service, client):
        result = client.extract(batch)
        assert service.restarts == 2
    assert isinstance(result.results[0], Extracted)
    assert result.results[1] == Skipped("extract_error", batch[1].offset)


def test_a_result_no_encoder_accepts_is_that_records_error_and_the_child_lives() -> None:
    batch = [faulted(s4_records()["date-og"], "unencodable"), *records("date-only")]
    with running(target=FAULTY) as (service, client):
        result = client.extract(batch)
        assert service.restarts == 0
    assert result.results[0] == Skipped("extract_error", batch[0].offset)
    assert isinstance(result.results[1], Extracted)


def test_a_child_that_cannot_be_started_again_skips_the_record_and_never_raises() -> None:
    service = ExtractService(
        Path(tempfile.gettempdir(), "es-extract-unused.sock"), target="es.extract.no_such_module:main", wall_seconds=5
    )
    record = s4_records()["date-og"]
    assert service.run_record(record) == {"skipped": "extract_error", "offset": record.offset}
    assert service.restarts == 2


def test_a_request_outside_the_protocol_drops_its_connection_and_the_service_serves_on() -> None:
    with running() as (_service, client):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(30)
            conn.connect(str(client.socket_path))
            with conn.makefile("wb") as wfile:
                protocol.write_frame(wfile, b"[" * 100_000 + b"]" * 100_000)  # deeper than the JSON parser goes
            conn.shutdown(socket.SHUT_WR)
            while conn.recv(65536):
                pass
        assert isinstance(client.extract(records("date-og")).results[0], Extracted)


def test_the_client_waits_for_a_slow_batch_by_its_records_not_a_fixed_timeout() -> None:
    batch = [faulted(s4_records()["date-og"], "sleep")]  # about 2 x 2 s of wall-clock bound, plus two child starts
    with running(target=FAULTY, cpu_seconds=1, wall_seconds=2) as (_service, client):
        patient = ExtractClient(client.socket_path, timeout_seconds=0.5, per_record_seconds=60)
        assert patient.extract(batch).results == [Skipped("extract_error", batch[0].offset)]


def test_a_batchs_wait_scales_with_its_records() -> None:
    client = ExtractClient(timeout_seconds=60)
    assert client.batch_timeout(1) == 60 + client.per_record_seconds
    assert client.batch_timeout(256) == 60 + 256 * client.per_record_seconds
    # a record's worst case: two children each ended by the wall-clock bound
    assert client.per_record_seconds >= 2 * (3 * CPU_SECONDS_PER_RECORD + 10)


# ---- the product child ----------------------------------------------------------------------------------------------


def _in_process(record: RecordInput) -> Extracted:
    result = observe(record)
    assert isinstance(result, Extracted)
    return result


def test_every_fixture_record_extracts_in_the_sandbox_as_it_does_in_process() -> None:
    """The product child under its hook gives the in-process observation for every S4 fixture: no parse path trips
    the hook, and the client's checks accept what the child returns."""
    everything = list(s4_records().values())
    with running() as (_service, client):
        batch = client.extract(everything)
    assert batch.extraction_vid == EXTRACTION_VID
    for got, record in zip(batch.results, everything, strict=True):
        want = observe(record)
        if isinstance(want, Skipped):
            assert got == want
        else:
            assert isinstance(got, Extracted) and (got.observation, got.guard_failed, got.extraction_vid) == (
                want.observation,
                want.guard_failed,
                want.extraction_vid,
            )
    assert batch.counters["parse_fail"] == 1  # the page without a title
    assert batch.counters["guard_fail"] == 1  # the menu-only video page
    assert batch.counters["extract_error"] == 0


def test_the_child_is_recycled_every_n_records() -> None:
    with running(recycle_every=2) as (service, client):
        first = service.child.pid
        client.extract(records("date-og", "date-pubdate", "date-only"))
        assert service.child.pid != first and service.restarts == 1 and service.child.records == 1


def test_an_unreachable_socket_fails_the_batch() -> None:
    client = ExtractClient(Path(tempfile.gettempdir(), "es-extract-nowhere", "extract.sock"), timeout_seconds=2)
    with pytest.raises(ExtractUnavailable):
        client.extract(records("date-og"))


def test_a_child_that_cannot_start_is_reported() -> None:
    child = ChildProcess(target="es.extract.no_such_module:main", cpu_seconds=1, memory_bytes=2**30, wall_seconds=5)
    with pytest.raises(ChildDied, match="did not start"):
        child.start()
