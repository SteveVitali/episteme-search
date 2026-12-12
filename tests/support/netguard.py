"""The socket guard, the `network` marker audit and the loopback-DSN check (spec §11.4.3; REQ-E1-03; I-5).

Loaded as a pytest plugin by ``tests/conftest.py``.

- A session fixture replaces ``socket.socket.connect``, ``connect_ex``, ``sendto`` and ``socket.getaddrinfo``.
  Loopback addresses and Unix sockets pass (event loops use them); anything else raises ``SocketBlockedError``.
- Tests that need the network carry ``@pytest.mark.network``. The default selection excludes them
  (``pyproject.toml`` addopts); the guard is lifted only for a test that carries the mark.
- The marker audit fails the session when a ``network`` test lives outside ``NETWORK_TEST_DIRS``, the
  directories of the three jobs that select the mark (``extraction-gate``, ``eval-replay``, ``nightly``).
- libpq opens Postgres connections in C, where the guard cannot see them, so the database fixture (M0.2)
  calls ``require_loopback_dsn`` and refuses a DSN whose host is not loopback.
- uvloop (a product dependency) resolves and connects inside libuv, which the guard cannot see either, so its
  loop constructors (``uvloop.new_event_loop``, ``uvloop.run``, ``uvloop.Loop``) refuse outside ``network``
  tests: tests run on the standard-library event loop.
"""

from __future__ import annotations

import importlib
import ipaddress
import os
import socket
from collections.abc import Iterator
from typing import Any

import pytest

__all__ = [
    "NETWORK_TEST_DIRS",
    "SocketBlockedError",
    "block_process_egress",
    "is_loopback_host",
    "require_loopback_dsn",
]

# The only homes of `network` tests, one per job of spec §11.6 that selects the mark (ADR-002).
NETWORK_TEST_DIRS: dict[str, str] = {
    "extraction-gate": "tests/network/extraction_gate",
    "eval-replay": "tests/network/eval_replay",
    "nightly": "tests/network/nightly",
}


class SocketBlockedError(RuntimeError):
    """A test tried to reach the network. Not an ``OSError``, so no retry loop swallows it."""


def is_loopback_host(host: object) -> bool:
    """True for ``localhost``, a loopback IPv4 or IPv6 literal (bracketed, scoped or IPv4-mapped), or ``None``/empty
    (which resolve to the local host)."""
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    name = host.strip().strip("[]").split("%", 1)[0].rstrip(".").lower()
    if name in {"", "localhost"}:
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def _address_allowed(sock: socket.socket, address: Any) -> bool:
    if getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX:
        return True
    if isinstance(address, tuple) and address:
        return is_loopback_host(address[0])
    return False


class _Guard:
    """Holds the originals and whether the guard is lifted for the running test."""

    def __init__(self) -> None:
        self.lifted = False
        self.connect = socket.socket.connect
        self.connect_ex = socket.socket.connect_ex
        self.sendto = socket.socket.sendto
        self.getaddrinfo = socket.getaddrinfo

    def refuse(self, what: str, target: object) -> SocketBlockedError:
        return SocketBlockedError(
            f"{what} to {target!r} blocked: tests make no network call (spec §11.4.3). "
            "Mark the test `network` and put it under one of " + ", ".join(NETWORK_TEST_DIRS.values())
        )

    def install(self, mp: pytest.MonkeyPatch) -> None:
        guard = self

        def connect(sock: socket.socket, address: Any) -> None:
            if not guard.lifted and not _address_allowed(sock, address):
                raise guard.refuse("connect", address)
            return guard.connect(sock, address)

        def connect_ex(sock: socket.socket, address: Any) -> int:
            if not guard.lifted and not _address_allowed(sock, address):
                raise guard.refuse("connect_ex", address)
            return guard.connect_ex(sock, address)

        def sendto(sock: socket.socket, *args: Any) -> int:
            if not guard.lifted and not _address_allowed(sock, args[-1] if args else None):
                raise guard.refuse("sendto", args[-1] if args else None)
            return guard.sendto(sock, *args)

        def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
            if not guard.lifted and not is_loopback_host(host):
                raise guard.refuse("getaddrinfo", host)
            return guard.getaddrinfo(host, *args, **kwargs)

        mp.setattr(socket.socket, "connect", connect)
        mp.setattr(socket.socket, "connect_ex", connect_ex)
        mp.setattr(socket.socket, "sendto", sendto)
        mp.setattr(socket, "getaddrinfo", getaddrinfo)
        self._install_uvloop(mp)

    def _install_uvloop(self, mp: pytest.MonkeyPatch) -> None:
        try:
            uvloop = importlib.import_module("uvloop")
        except ImportError:
            return
        guard = self
        for name in ("new_event_loop", "run", "Loop"):
            original = getattr(uvloop, name, None)
            if original is None:
                continue

            def refuse(*args: Any, _original: Any = original, _name: str = name, **kwargs: Any) -> Any:
                if not guard.lifted:
                    raise SocketBlockedError(
                        f"uvloop.{_name} blocked: libuv networking is invisible to the socket guard (spec §11.4.3); "
                        "tests use the standard-library event loop"
                    )
                return _original(*args, **kwargs)

            mp.setattr(uvloop, name, refuse)


_GUARD = _Guard()


def block_process_egress() -> None:
    """The same guard for a whole process outside pytest, installed for good: ``eval-replay``'s measure steps run with
    egress blocked (Part 10 §10.12; REQ-D3-22), so only loopback and Unix sockets connect."""
    _Guard().install(pytest.MonkeyPatch())


@pytest.fixture(scope="session", autouse=True)
def socket_guard() -> Iterator[_Guard]:
    """Session fixture: install the guard for the whole run."""
    with pytest.MonkeyPatch.context() as mp:
        _GUARD.install(mp)
        yield _GUARD


@pytest.fixture(autouse=True)
def _lift_guard_for_network_tests(request: pytest.FixtureRequest, socket_guard: _Guard) -> Iterator[None]:
    marked = request.node.get_closest_marker("network") is not None
    socket_guard.lifted = marked
    try:
        yield
    finally:
        socket_guard.lifted = False


def network_test_outside_allowed_dirs(rootpath: os.PathLike[str] | str, item_path: os.PathLike[str] | str) -> bool:
    rel = os.path.relpath(os.fspath(item_path), os.fspath(rootpath)).replace(os.sep, "/")
    return not any(rel == d or rel.startswith(d + "/") for d in NETWORK_TEST_DIRS.values())


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """The marker audit. Runs before `-m` deselects anything, so it sees every collected test."""
    misplaced = sorted(
        {
            item.nodeid
            for item in items
            if item.get_closest_marker("network") is not None
            and network_test_outside_allowed_dirs(config.rootpath, item.path)
        }
    )
    if misplaced:
        raise pytest.UsageError(
            "marker audit: `network` tests outside "
            + ", ".join(NETWORK_TEST_DIRS.values())
            + " (spec §11.4.3):\n  "
            + "\n  ".join(misplaced)
        )


def require_loopback_dsn(dsn: str) -> str:
    """Return ``dsn`` if every host it names is loopback or a Unix socket; raise ``ValueError`` otherwise.

    Accepts URL and keyword DSNs. A DSN without a host falls back to ``PGHOST`` (as libpq does), and without
    either it means the default Unix socket, which is local.
    """
    from psycopg.conninfo import conninfo_to_dict

    try:
        params = conninfo_to_dict(dsn)
    except Exception as exc:  # psycopg raises ProgrammingError on a malformed DSN
        raise ValueError(f"unparseable DSN: {exc}") from exc
    if params.get("service") or (os.environ.get("PGSERVICE") and not params.get("host")):
        raise ValueError("refusing a service DSN: its host comes from pg_service.conf, which this check cannot see")
    hosts: list[str] = []
    # libpq falls back to PGHOST and PGHOSTADDR for whichever the DSN leaves out; hostaddr wins when both are set.
    for key, env in (("host", "PGHOST"), ("hostaddr", "PGHOSTADDR")):
        value = params.get(key) or os.environ.get(env)
        if value:
            hosts.extend(str(value).split(","))
    for raw in hosts:
        host = raw.strip()
        if host.startswith(("/", "@")):
            continue  # a Unix-domain socket directory, or an abstract socket
        if not is_loopback_host(host):
            raise ValueError(f"refusing a non-loopback database host {host!r}: tests reach only loopback (§11.4.3)")
    return dsn
