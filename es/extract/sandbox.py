"""The extraction child's second line of defence (spec Part 04 §4.6 "Sandbox"; REQ-C3-09).

The first line is the container: ``network_mode: none``, read-only, every capability dropped, its own uid, no
``/run/es`` mount and no secret (Part 03 §3.1). Inside it, each child is spawned with an empty environment and runs
under an audit hook (PEP 578) that refuses ``socket.connect``, ``subprocess``, ``os.system``, ``os.exec*``,
``os.posix_spawn`` (and the other spawn and fork events) and ``ctypes.dlopen``, with ``RLIMIT_AS`` at 1 GiB and
``RLIMIT_CPU`` at 10 CPU-seconds a record. An audit hook cannot be removed once added, and native code in ``lxml`` or
``libxml2`` is outside it: that is what the container is for.
"""

from __future__ import annotations

import math
import resource
import sys
from collections.abc import Sequence

__all__ = [
    "CPU_SECONDS_PER_RECORD",
    "MEMORY_LIMIT_BYTES",
    "REFUSED_EVENTS",
    "SandboxViolation",
    "allow_cpu",
    "install_audit_hook",
    "limit_memory",
]

MEMORY_LIMIT_BYTES = 2**30
CPU_SECONDS_PER_RECORD = 10

# §4.6's list, by the CPython audit event that each operation raises. Process creation is refused at every entry,
# the low-level ``_posixsubprocess.fork_exec`` included. ctypes is refused past loading as well: a library already
# loaded before the hook (``ctypes.pythonapi``) still needs ``dlsym`` to find a function and ``call_function`` to call
# it, and raw memory access is refused with them (ADR-007).
REFUSED_EVENTS = frozenset(
    (
        "socket.connect",
        "subprocess.Popen",
        "_posixsubprocess.fork_exec",
        "os.system",
        "os.exec",
        "os.posix_spawn",
        "os.spawn",
        "os.fork",
        "os.forkpty",
        "ctypes.dlopen",
        "ctypes.dlsym",
        "ctypes.dlsym/handle",
        "ctypes.call_function",
        "ctypes.cdata",
        "ctypes.cdata/buffer",
        "ctypes.string_at",
        "ctypes.wstring_at",
        "ctypes.PyObj_FromPtr",
    )
)


class SandboxViolation(RuntimeError):
    """An operation the extraction child is never allowed (§4.6)."""


def _hook(event: str, args: Sequence[object]) -> None:
    if event in REFUSED_EVENTS:
        raise SandboxViolation(f"{event} is refused in the extraction child")


def install_audit_hook() -> None:
    """Add the hook for the rest of the process's life (``sys.addaudithook`` cannot be undone)."""
    sys.addaudithook(_hook)


def limit_memory(limit: int = MEMORY_LIMIT_BYTES) -> bool:
    """Cap the address space. True when the limit holds; False where the platform refuses ``RLIMIT_AS`` (macOS does;
    the container and CI run Linux, where it holds)."""
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except ValueError, OSError:
        return False
    return resource.getrlimit(resource.RLIMIT_AS)[0] == limit


def allow_cpu(seconds: int) -> None:
    """Let the next record use ``seconds`` more CPU-seconds; past them the kernel sends SIGXCPU, which ends the child.
    The hard limit stays where it is, so the soft limit can be raised again for the next record."""
    usage = resource.getrusage(resource.RUSAGE_SELF)
    used = math.ceil(usage.ru_utime + usage.ru_stime)
    _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    soft = used + seconds
    if hard != resource.RLIM_INFINITY:
        soft = min(soft, hard)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
