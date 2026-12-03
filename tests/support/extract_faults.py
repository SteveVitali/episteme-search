"""Test children for the ``extract`` service (REQ-C3-09; M0.6).

The service spawns a child by a ``module:function`` target; production names ``es.extract.child:main`` and nothing on
its command line can change that. These targets run in the same sandbox (empty environment, audit hook, limits):

- ``faulty``: the product's child, except that a record carrying the fixture fault marker loops forever (``loop``),
  dies of SIGSEGV (``crash``) as a native bug in ``lxml`` would, sleeps without using CPU (``sleep``: only the
  service's wall-clock bound ends it), or returns a title no encoder accepts (``unencodable``). The fixture pages
  are ``fault-loop`` and ``fault-crash`` (``tests/support/s4pages.py``); the other two markers are added by tests.
- ``probe``: enters the sandbox and reports, in its ready frame, its environment, its limits and what each refused
  operation did, then exits.
"""

from __future__ import annotations

import _posixsubprocess
import ctypes  # loaded before the hook, as the product child's parser imports load it
import dataclasses
import json
import os
import resource
import signal
import socket
import subprocess
import sys
import time
from typing import Any

from es.extract import protocol
from es.extract.child import enter_sandbox, serve_records
from es.sources.ccnews.records import Extracted, RecordInput, Skipped

FAULTY = "tests.support.extract_faults:faulty"
PROBE = "tests.support.extract_faults:probe"
_MARKER = b"es-fixture-fault: "


def faulty(config_json: str) -> int:
    from es.sources.ccnews.extraction import EXTRACTION_VID
    from es.sources.ccnews.observe import observe

    def handler(record: RecordInput) -> Extracted | Skipped:
        if _MARKER + b"loop" in record.payload:
            while True:  # a hang that burns CPU until RLIMIT_CPU ends the child
                pass
        if _MARKER + b"crash" in record.payload:
            os.kill(os.getpid(), signal.SIGSEGV)
        if _MARKER + b"sleep" in record.payload:
            time.sleep(3600)  # a hang that uses no CPU: RLIMIT_CPU never fires
        result = observe(record)
        if _MARKER + b"unencodable" in record.payload and isinstance(result, Extracted):
            title = "Title \ud800"  # a lone surrogate: UTF-8 refuses it when the result is written
            return dataclasses.replace(result, observation=dataclasses.replace(result.observation, title=title))
        return result

    return serve_records(handler, json.loads(config_json), EXTRACTION_VID)


def _attempt(action: object) -> str:
    try:
        action()  # type: ignore[operator]
    except Exception as e:
        return f"{type(e).__name__}: {e}"
    return "allowed"


def _fork_exec() -> None:
    """The primitive under ``subprocess`` (Python 3.14's signature), called directly to step around ``Popen``."""
    r, w = os.pipe()
    true = b"/usr/bin/true"
    fork_exec: Any = _posixsubprocess.fork_exec  # its stub types none of the "unset" arguments
    fork_exec(
        [true],
        [true],
        True,
        (r, w),
        None,
        None,
        -1,
        -1,
        -1,
        -1,
        -1,
        -1,
        r,
        w,
        False,
        False,
        -1,
        None,
        None,
        -1,
        -1,
        None,
    )


def probe(config_json: str) -> int:
    out, _inp, memory_limited = enter_sandbox(json.loads(config_json))
    unix_path = os.environ.get("ES_PROBE_UNIX", "/nonexistent.sock")  # the environment is empty: always the default
    report = {
        "environ": dict(os.environ),
        "memory_limited": memory_limited,
        "rlimit_as": resource.getrlimit(resource.RLIMIT_AS)[0],
        "connect_tcp": _attempt(lambda: socket.create_connection(("192.0.2.1", 9), timeout=1)),
        "connect_unix": _attempt(lambda: socket.socket(socket.AF_UNIX).connect(unix_path)),
        "subprocess": _attempt(lambda: subprocess.run(["true"], check=False)),
        "os_system": _attempt(lambda: os.system("true")),  # noqa: S605
        "os_exec": _attempt(lambda: os.execv(sys.executable, [sys.executable, "-c", "pass"])),  # noqa: S606
        "posix_spawn": _attempt(lambda: os.posix_spawn(sys.executable, [sys.executable, "-c", "pass"], {})),
        "ctypes": _attempt(lambda: ctypes.CDLL(None)),
        "ctypes_loaded": _attempt(lambda: ctypes.pythonapi.Py_GetVersion),
        "ctypes_memory": _attempt(lambda: ctypes.c_char.from_address(id(unix_path))),
        "fork_exec": _attempt(_fork_exec),
    }
    protocol.write_json(out, {"ready": True, "report": report})
    out.flush()
    return 0
