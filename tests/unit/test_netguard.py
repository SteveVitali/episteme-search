"""The socket guard, the marker audit and the loopback-DSN check (spec §11.4.3; REQ-E1-03; I-5).

External targets use TEST-NET addresses (RFC 5737) and `.invalid` names: the guard refuses them before any system
call, so even a broken guard would not reach a real host from here.
"""

from __future__ import annotations

import asyncio
import socket
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support import netguard
from tests.support.netguard import SocketBlockedError, is_loopback_host, require_loopback_dsn
from tests.support.pins import REPO_ROOT

EXTERNAL_V4 = ("192.0.2.1", 80)


@pytest.fixture
def tcp_listener() -> Iterator[socket.socket]:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen()
    try:
        yield server
    finally:
        server.close()


# ---- refusals ------------------------------------------------------------------------------------------------------


def test_external_connect_fails() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock, pytest.raises(SocketBlockedError):
        sock.connect(EXTERNAL_V4)


def test_external_connect_ex_fails() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock, pytest.raises(SocketBlockedError):
        sock.connect_ex(EXTERNAL_V4)


def test_external_sendto_fails() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(SocketBlockedError):
            sock.sendto(b"x", EXTERNAL_V4)
        with pytest.raises(SocketBlockedError):
            sock.sendto(b"x", 0, EXTERNAL_V4)


def test_external_getaddrinfo_fails() -> None:
    with pytest.raises(SocketBlockedError):
        socket.getaddrinfo("example.invalid", 443)


def test_create_connection_to_a_name_fails() -> None:
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("example.invalid", 443), timeout=1)


def test_asyncio_open_connection_to_a_name_fails() -> None:
    async def go() -> None:
        await asyncio.open_connection("example.invalid", 443)

    with pytest.raises(SocketBlockedError):
        asyncio.run(go())


@pytest.mark.parametrize("name", ["new_event_loop", "run", "Loop"])
def test_uvloop_is_refused_outside_network_tests(name: str) -> None:
    """libuv resolves and connects in C, out of the guard's sight, so uvloop's loops are refused."""
    import uvloop

    with pytest.raises(SocketBlockedError, match="uvloop"):
        getattr(uvloop, name)()


def test_the_error_is_not_an_oserror() -> None:
    """Retry loops catch OSError; a blocked call must surface, not be retried."""
    assert not issubclass(SocketBlockedError, OSError)


# ---- what passes ---------------------------------------------------------------------------------------------------


def test_loopback_connect_passes(tcp_listener: socket.socket) -> None:
    with socket.create_connection(tcp_listener.getsockname(), timeout=2) as client:
        peer, _ = tcp_listener.accept()
        with peer:
            client.sendall(b"ping")
            assert peer.recv(4) == b"ping"


def test_localhost_resolution_and_connect_ex_pass(tcp_listener: socket.socket) -> None:
    assert socket.getaddrinfo("localhost", tcp_listener.getsockname()[1])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        assert client.connect_ex(tcp_listener.getsockname()) == 0


def test_loopback_udp_sendto_passes() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
    ):
        receiver.bind(("127.0.0.1", 0))
        sender.sendto(b"x", receiver.getsockname())
        assert receiver.recv(1) == b"x"


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 in this Python build")
def test_ipv6_loopback_passes() -> None:
    try:
        server = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        server.bind(("::1", 0))
    except OSError:
        pytest.skip("no IPv6 loopback on this host")
    with server:
        server.listen()
        with socket.create_connection(server.getsockname()[:2], timeout=2):
            pass


def test_unix_sockets_pass() -> None:
    # A short directory: AF_UNIX paths are limited to about 100 bytes, and macOS temporary paths are long.
    with tempfile.TemporaryDirectory(dir="/tmp" if Path("/tmp").is_dir() else None) as directory:  # noqa: S108
        path = str(Path(directory) / "s.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(path)
            server.listen()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.connect(path)
    left, right = socket.socketpair()
    with left, right:
        left.sendall(b"y")
        assert right.recv(1) == b"y"


def test_asyncio_loopback_passes(tcp_listener: socket.socket) -> None:
    host, port = tcp_listener.getsockname()

    async def go() -> None:
        _, writer = await asyncio.open_connection(host, port)
        writer.close()
        await writer.wait_closed()

    asyncio.run(go())


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        (None, True),
        ("", True),
        ("localhost", True),
        ("LOCALHOST.", True),
        ("127.0.0.1", True),
        ("127.255.0.9", True),
        ("::1", True),
        ("[::1]", True),
        ("::ffff:127.0.0.1", True),
        (b"127.0.0.1", True),
        ("0:0:0:0:0:0:0:1", True),
        ("10.0.0.1", False),
        ("192.0.2.1", False),
        ("::ffff:8.8.8.8", False),
        ("2001:db8::1", False),
        ("localhost.example.com", False),
        ("db", False),
        (12345, False),
    ],
)
def test_is_loopback_host(host: object, loopback: bool) -> None:
    assert is_loopback_host(host) is loopback


# ---- default selection and the marker audit ------------------------------------------------------------------------


def _pyproject_pytest() -> dict[str, object]:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["pytest"]["ini_options"]  # type: ignore[no-any-return]


def test_default_selection_excludes_network() -> None:
    addopts = _pyproject_pytest()["addopts"]
    assert isinstance(addopts, list)
    expression = addopts[addopts.index("-m") + 1]
    assert "not network" in expression


def test_network_dirs_belong_to_the_three_jobs() -> None:
    assert set(netguard.NETWORK_TEST_DIRS) == {"extraction-gate", "eval-replay", "nightly"}
    assert all(d.startswith("tests/network/") for d in netguard.NETWORK_TEST_DIRS.values())


@pytest.fixture
def inner(pytester: pytest.Pytester) -> pytest.Pytester:
    """A throwaway test tree that loads this repository's guard plugin, with this repository's pytest options."""
    options = _pyproject_pytest()
    addopts = " ".join(f'"{a}"' if " " in str(a) else str(a) for a in options["addopts"])  # type: ignore[attr-defined]
    markers = "\n    ".join(options["markers"])  # type: ignore[arg-type]
    pytester.makeini(f"[pytest]\naddopts = {addopts}\nmarkers =\n    {markers}\n")
    pytester.makeconftest('pytest_plugins = ["tests.support.netguard"]\n')
    return pytester


NETWORK_TEST = """
import socket
import pytest
from tests.support import netguard

@pytest.mark.network
def test_needs_network():
    assert netguard._GUARD.lifted

def test_offline():
    assert not netguard._GUARD.lifted
    with pytest.raises(netguard.SocketBlockedError):
        socket.getaddrinfo("example.invalid", 443)
"""


def test_marker_audit_fails_a_network_test_outside_the_allowed_dirs(inner: pytest.Pytester) -> None:
    inner.makepyfile(**{"tests/unit/test_misplaced.py": NETWORK_TEST})
    result = inner.runpytest_inprocess()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*marker audit*", "*tests/unit/test_misplaced.py::test_needs_network*"])


@pytest.mark.parametrize("directory", sorted(netguard.NETWORK_TEST_DIRS.values()))
def test_network_tests_in_allowed_dirs_are_deselected_by_default(inner: pytest.Pytester, directory: str) -> None:
    inner.makepyfile(**{f"{directory}/test_ok.py": NETWORK_TEST})
    result = inner.runpytest_inprocess()
    result.assert_outcomes(passed=1, deselected=1)


def test_selecting_network_lifts_the_guard_for_marked_tests_only(inner: pytest.Pytester) -> None:
    inner.makepyfile(**{"tests/network/nightly/test_ok.py": NETWORK_TEST})
    result = inner.runpytest_inprocess("-m", "network")
    result.assert_outcomes(passed=1, deselected=1)
    result = inner.runpytest_inprocess("-m", "network or not network")
    result.assert_outcomes(passed=2)


def test_the_audit_sees_module_level_marks(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        **{"tests/db/test_mod.py": "import pytest\npytestmark = pytest.mark.network\ndef test_a(): pass\n"}
    )
    assert inner.runpytest_inprocess().ret == pytest.ExitCode.USAGE_ERROR


# ---- the loopback-DSN check ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://postgres@127.0.0.1:5432/postgres",
        "postgresql://u@localhost/db",
        "postgresql://u@[::1]:5432/db",
        "host=127.0.0.1 port=55432 dbname=x user=postgres",
        "host=/var/run/postgresql dbname=x",
        "host=127.0.0.1,localhost dbname=x",
        "hostaddr=127.0.0.1 dbname=x",
        "dbname=x",
    ],
)
def test_loopback_dsns_pass(dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("PGHOST", "PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(env, raising=False)
    assert require_loopback_dsn(dsn) == dsn


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://u@db.example.com/x",
        "postgresql://u@10.0.0.5:5432/x",
        "host=db dbname=x",
        "hostaddr=192.0.2.7 dbname=x",
        "host=localhost,db.example.com dbname=x",
        "host=127.0.0.1 hostaddr=192.0.2.7 dbname=x",
    ],
)
def test_non_loopback_dsns_are_refused(dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("PGHOST", "PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(env, raising=False)
    with pytest.raises(ValueError, match="non-loopback"):
        require_loopback_dsn(dsn)


def test_pghostaddr_is_checked_even_with_a_loopback_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PGSERVICE", raising=False)
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.7")
    with pytest.raises(ValueError, match="non-loopback"):
        require_loopback_dsn("host=localhost dbname=x")


def test_service_dsns_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("PGHOST", "PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(env, raising=False)
    with pytest.raises(ValueError, match="service"):
        require_loopback_dsn("service=es dbname=x")
    monkeypatch.setenv("PGSERVICE", "es")
    with pytest.raises(ValueError, match="service"):
        require_loopback_dsn("dbname=x")


def test_dsn_without_host_falls_back_to_pghost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PGHOSTADDR", raising=False)
    monkeypatch.delenv("PGSERVICE", raising=False)
    monkeypatch.setenv("PGHOST", "db.example.com")
    with pytest.raises(ValueError, match="non-loopback"):
        require_loopback_dsn("dbname=x")
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    assert require_loopback_dsn("dbname=x") == "dbname=x"


def test_malformed_dsn_is_refused() -> None:
    with pytest.raises(ValueError, match="unparseable"):
        require_loopback_dsn("host='unterminated")


@pytest.mark.parametrize("host", ["acme-v02.api.letsencrypt.org", "acme-staging-v02.api.letsencrypt.org"])
def test_a_test_that_reaches_a_ca_fails(host: str) -> None:
    """REQ-F1-04: tests use ``tls internal``; a test (and so the CI job running it) that tried to reach Let's Encrypt
    fails at the name lookup, before any packet leaves (the proxy's own Compose test runs Caddy with ``tls internal``,
    whose adapt output holds no ACME issuer: tests/unit/test_client_inventory.py)."""
    with pytest.raises(SocketBlockedError):
        socket.getaddrinfo(host, 443)
    with pytest.raises(SocketBlockedError):
        socket.create_connection((host, 443), timeout=1)
