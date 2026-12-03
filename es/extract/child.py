"""The extraction child (spec Part 04 §4.6 "Sandbox"; REQ-C3-09).

Spawned by the service with an empty environment (``python -I``, no ``PYTHON*`` variable, no database address, no key).
It loads the parser first, then caps its address space, adds the audit hook, says it is ready, and serves records over
its stdin and stdout pipes one at a time (``es.extract.protocol``), each with 10 more CPU-seconds allowed. File
descriptor 1 is moved aside before anything else runs, so a library that prints cannot corrupt the result stream.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import warnings
from collections.abc import Callable
from typing import Any, BinaryIO

from es.extract import protocol, sandbox
from es.sources.ccnews.records import Extracted, RecordInput, Skipped

__all__ = ["CHILD_TARGET", "enter_sandbox", "main", "serve_records"]

CHILD_TARGET = "es.extract.child:main"
log = logging.getLogger("es.extract.child")

type Handler = Callable[[RecordInput], Extracted | Skipped]


def enter_sandbox(config: dict[str, Any]) -> tuple[BinaryIO, BinaryIO, bool]:
    """Move the result stream off descriptor 1, cap memory, add the audit hook. Returns the result stream, the input
    stream and whether the memory limit holds on this platform."""
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    memory_limited = sandbox.limit_memory(int(config["memory_bytes"]))
    sandbox.install_audit_hook()
    return out, sys.stdin.buffer, memory_limited


def serve_records(handler: Handler, config: dict[str, Any], extraction_vid: str) -> int:
    """The child's loop. ``handler`` turns one record into its result; a Python exception in it (a refused operation
    included) is an ``extract_error`` for that record and the child goes on. Returns at end of input."""
    out, inp, memory_limited = enter_sandbox(config)
    ready = {"ready": True, "extraction_vid": extraction_vid, "memory_limited": memory_limited, "pid": os.getpid()}
    protocol.write_json(out, ready)
    out.flush()
    cpu_seconds = int(config["cpu_seconds"])
    while True:
        try:
            header = protocol.read_json(inp, protocol.MAX_JSON_FRAME)
        except EOFError:
            return 0
        record = protocol.record_input(header, protocol.read_frame(inp, protocol.MAX_PAYLOAD_BYTES))
        sandbox.allow_cpu(cpu_seconds)
        try:  # the result is encoded here too: a value no encoder accepts is this record's error, not the child's death
            frame = protocol.json_bytes(protocol.encode_result(handler(record)))
        except Exception as e:
            log.warning("extract_error at offset %d: %s", record.offset, type(e).__name__)
            frame = protocol.json_bytes(protocol.encode_result(Skipped("extract_error", record.offset)))
        protocol.write_frame(out, frame)
        out.flush()


def main(config_json: str) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s", stream=sys.stderr)
    # trafilatura's import of its unused fetch helpers warns that urllib3 lacks SOCKS support; nothing here fetches.
    warnings.filterwarnings("ignore", message="SOCKS support in urllib3")
    from es.sources.ccnews.extraction import EXTRACTION_VID, check_installed  # noqa: PLC0415 -- the child alone parses
    from es.sources.ccnews.observe import observe  # noqa: PLC0415

    check_installed()
    return serve_records(observe, json.loads(config_json), EXTRACTION_VID)
