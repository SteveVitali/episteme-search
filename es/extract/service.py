"""The ``extract`` service (spec Part 04 §4.6 "Sandbox"; Part 03 §3.1; REQ-C3-09; ADR-007).

It listens on a Unix socket on the volume it shares with the worker (``/run/extract/extract.sock``), its only link: the
container has no network. For each batch of records it drives one child process (``es.extract.child``), record by
record, and answers with one result per record:

- a record is sent to the child with 10 more CPU-seconds allowed; the child answers with an observation or a skip;
- a child that dies or hangs on a record is replaced and the record is run once more, alone; a second death skips it
  as ``extract_error`` with its offset, and the batch goes on;
- every 5,000 records the child is recycled.

A hang is ended by the child's CPU limit (SIGXCPU) or, failing that, by the service's wall-clock bound on the record.
The service itself parses no HTML and holds no secret; its children get an empty environment.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, BinaryIO

from es.extract import protocol
from es.extract.child import CHILD_TARGET
from es.extract.sandbox import CPU_SECONDS_PER_RECORD, MEMORY_LIMIT_BYTES
from es.sources.ccnews.records import RecordInput

__all__ = ["DEFAULT_SOCKET", "RECYCLE_EVERY", "ChildDied", "ChildProcess", "ExtractService"]

DEFAULT_SOCKET = Path("/run/extract/extract.sock")
RECYCLE_EVERY = 5000
START_TIMEOUT_SECONDS = 120.0
log = logging.getLogger("es.extract")

_APP_ROOT = str(Path(__file__).resolve().parents[2])
# Runs in the child: the app root on the path (the environment is empty), then the target with its configuration.
_BOOT = (
    "import importlib, sys; sys.path.insert(0, sys.argv[1]); m, _, f = sys.argv[2].partition(':'); "
    "sys.exit(getattr(importlib.import_module(m), f)(sys.argv[3]))"
)


class ChildDied(Exception):
    """The child exited, was killed by a limit, or overran the wall-clock bound."""


class _Deadline:
    """A read-only stream over a pipe descriptor that refuses to wait past a deadline."""

    def __init__(self, fd: int, deadline: float) -> None:
        self.fd, self.deadline = fd, deadline

    def read(self, n: int) -> bytes:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
            raise TimeoutError("the child overran its wall-clock bound")
        return os.read(self.fd, n)


class ChildProcess:
    """One extraction child: spawned with an empty environment, fed one record at a time."""

    def __init__(self, *, target: str, cpu_seconds: int, memory_bytes: int, wall_seconds: float) -> None:
        self.target, self.cpu_seconds, self.memory_bytes, self.wall_seconds = (
            target,
            cpu_seconds,
            memory_bytes,
            wall_seconds,
        )
        self.records = 0
        self.ready: dict[str, Any] = {}
        self._proc: subprocess.Popen[bytes] | None = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def start(self) -> None:
        config = json.dumps({"cpu_seconds": self.cpu_seconds, "memory_bytes": self.memory_bytes})
        self._proc = subprocess.Popen(  # noqa: S603 -- a fixed interpreter and argument list, no shell
            [sys.executable, "-I", "-c", _BOOT, _APP_ROOT, self.target, config],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={},
            cwd="/",
            bufsize=0,
        )
        self.records = 0
        try:
            self.ready = protocol.read_json(self._reader(START_TIMEOUT_SECONDS), 4096)
        except (OSError, EOFError, TimeoutError, protocol.ProtocolError) as e:
            self.stop()
            raise ChildDied(f"the child did not start: {e}") from e

    def _reader(self, seconds: float) -> _Deadline:
        if self._proc is None or self._proc.stdout is None:
            raise ChildDied("the child is not running")
        return _Deadline(self._proc.stdout.fileno(), time.monotonic() + seconds)

    def run(self, record: RecordInput) -> dict[str, Any]:
        """The child's result for one record, or ChildDied."""
        if self._proc is None:
            self.start()
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ChildDied("the child is not running")
        try:
            stdin: BinaryIO = proc.stdin  # type: ignore[assignment]
            protocol.write_json(stdin, protocol.record_header(record))
            protocol.write_frame(stdin, record.payload)
            result = protocol.read_json(self._reader(self.wall_seconds))
        except (OSError, EOFError, TimeoutError, protocol.ProtocolError) as e:
            status = self.stop()
            raise ChildDied(f"{type(e).__name__}, exit status {status}") from e
        self.records += 1
        return result

    def stop(self) -> int | None:
        proc, self._proc = self._proc, None
        if proc is None:
            return None
        for stream in (proc.stdin, proc.stdout):
            with contextlib.suppress(OSError):
                if stream is not None:
                    stream.close()
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()


class ExtractService:
    """The record-by-record supervisor and the socket server around it."""

    def __init__(
        self,
        socket_path: Path = DEFAULT_SOCKET,
        *,
        target: str = CHILD_TARGET,
        cpu_seconds: int = CPU_SECONDS_PER_RECORD,
        memory_bytes: int = MEMORY_LIMIT_BYTES,
        recycle_every: int = RECYCLE_EVERY,
        wall_seconds: float | None = None,
    ) -> None:
        self.socket_path = socket_path
        self.recycle_every = recycle_every
        self.child = ChildProcess(
            target=target,
            cpu_seconds=cpu_seconds,
            memory_bytes=memory_bytes,
            wall_seconds=wall_seconds if wall_seconds is not None else 3.0 * cpu_seconds + 10.0,
        )
        self.restarts = 0
        self._stop = threading.Event()

    # ---- the batch ---------------------------------------------------------------------------------------------------

    def _retire(self) -> None:
        """Stop the child; the next record starts a fresh one (``ChildProcess.run``), so a child that cannot start is
        that record's death, never the batch's or the service's."""
        self.restarts += 1
        self.child.stop()

    def run_record(self, record: RecordInput) -> dict[str, Any]:
        """One record's result; a record the child dies on twice is skipped as ``extract_error`` with its offset."""
        for attempt in (1, 2):
            try:
                result = self.child.run(record)
            except ChildDied as e:
                log.warning(
                    "extract child died at %s offset %d (attempt %d): %s", record.path, record.offset, attempt, e
                )
                self._retire()
                continue
            if self.child.records >= self.recycle_every:
                self._retire()
            return result
        log.warning("extract_error: skipped %s offset %d", record.path, record.offset)
        return {"skipped": "extract_error", "offset": record.offset}

    def run_batch(self, records: Sequence[RecordInput]) -> list[dict[str, Any]]:
        return [self.run_record(r) for r in records]

    # ---- the socket ------------------------------------------------------------------------------------------------

    def _read_batch(self, stream: BinaryIO) -> list[RecordInput]:
        request = protocol.read_json(stream)
        headers = request.get("records")
        if request.get("v") != protocol.PROTOCOL_VERSION or not isinstance(headers, list):
            raise protocol.ProtocolError("an unknown request")
        if len(headers) > protocol.MAX_BATCH_RECORDS:
            raise protocol.ProtocolError(f"more than {protocol.MAX_BATCH_RECORDS} records in one batch")
        records, total = [], 0
        for header in headers:
            payload = protocol.read_frame(stream, protocol.MAX_PAYLOAD_BYTES)
            total += len(payload)
            if total > protocol.MAX_BATCH_PAYLOAD_BYTES or not isinstance(header, dict):
                raise protocol.ProtocolError("a batch over its payload bound")
            records.append(protocol.record_input(header, payload))
        return records

    def _serve_connection(self, conn: socket.socket) -> None:
        with conn, conn.makefile("rb") as rfile, conn.makefile("wb") as wfile:
            while not self._stop.is_set():
                try:
                    records = self._read_batch(rfile)
                except EOFError:
                    return
                except protocol.ProtocolError as e:
                    log.warning("refused a request: %s", e)
                    protocol.write_json(wfile, {"v": protocol.PROTOCOL_VERSION, "error": str(e)})
                    wfile.flush()
                    return
                results = self.run_batch(records)
                response = {"v": protocol.PROTOCOL_VERSION, "extraction_vid": self.extraction_vid, "results": results}
                protocol.write_json(wfile, response)
                wfile.flush()

    def serve(self, ready: threading.Event | None = None) -> None:
        """Serve until ``stop``. One connection at a time: one child, so one batch at a time."""
        with contextlib.suppress(FileNotFoundError):
            self.socket_path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(self.socket_path))
            os.chmod(self.socket_path, 0o666)  # noqa: S103 - the worker runs as another uid; only the two share the volume
            server.listen(16)
            server.settimeout(0.5)
            self.child.start()
            log.info(
                "extract: serving %s on %s (child %s, memory limit %s)",
                self.extraction_vid,
                self.socket_path,
                self.child.pid,
                "on" if self.child.ready.get("memory_limited") else "refused by the platform",
            )
            if ready is not None:
                ready.set()
            while not self._stop.is_set():
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    continue
                conn.settimeout(None)
                try:
                    self._serve_connection(conn)
                except Exception as e:  # one bad connection never ends the service
                    log.warning("connection dropped: %s", type(e).__name__)
        finally:
            server.close()
            self.child.stop()
            with contextlib.suppress(FileNotFoundError):
                self.socket_path.unlink()

    @property
    def extraction_vid(self) -> str:
        """The vid the running child extracts with (it reports it when it starts)."""
        return str(self.child.ready.get("extraction_vid", ""))

    def stop(self, *_: object) -> None:
        self._stop.set()


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
    args = list(sys.argv[1:] if argv is None else argv)
    service = ExtractService(Path(args[0]) if args else DEFAULT_SOCKET)
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, service.stop)
    service.serve()
    return 0
