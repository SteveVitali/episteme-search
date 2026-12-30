"""The deploy Compose test's scratch host (``tests.support.scratch_host``; M4c.10c deliverable 2; ADR-089): off the
VM the proxy's directory is entered by a non-owner, as root's own is by the proxy's uid 0 on es-vm; as root it is left
as ``install.sh`` made it, and ``install.sh --check`` still finds the host files matching."""

from __future__ import annotations

import stat
import subprocess
from pathlib import Path

import pytest

from tests.support.pins import REPO_ROOT
from tests.support.scratch_host import PROXY_DIR, install_host_files


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_install_sh_still_creates_the_proxy_directory_owner_only() -> None:
    install = (REPO_ROOT / "ops/vm/install.sh").read_text(encoding="utf-8")
    assert f"dir 0700 {PROXY_DIR}  #" in install  # the VM's mode is not what the test changes


def test_off_the_vm_the_proxy_directory_admits_a_non_owner_without_the_dac_capabilities(tmp_path: Path) -> None:
    """The proxy is uid 0 with ``cap_drop: [ALL]``: on a scratch root the test's uid owns, only the "other" bits apply
    to it, and it must be able to enter the directory to open ``Caddyfile`` (nightly 52224716014)."""
    install_host_files(tmp_path, euid=1001)
    proxy = tmp_path / PROXY_DIR
    assert _mode(proxy) & stat.S_IXOTH  # entered by a non-owner
    assert _mode(proxy) == 0o711 and not _mode(proxy) & (stat.S_IROTH | stat.S_IWOTH)  # entered, not listed
    for other in ("var/lib/es/caddy", "var/lib/es/edge", "var/lib/es/ops-check"):  # nothing else is opened
        assert _mode(tmp_path / other) == 0o700, other


def test_as_root_the_proxy_directory_is_left_as_installed(tmp_path: Path) -> None:
    install_host_files(tmp_path, euid=0)
    assert _mode(tmp_path / PROXY_DIR) == 0o700


@pytest.mark.parametrize("euid", [0, 1001])
def test_install_sh_check_still_finds_the_host_files_matching(tmp_path: Path, euid: int) -> None:
    """es-deploy step 8's ``host_files``: ``--check`` compares files, not directories."""
    install_host_files(tmp_path, euid=euid)
    check = ["/bin/bash", str(REPO_ROOT / "ops/vm/install.sh"), "--root", str(tmp_path), "--files-only", "--check",
             str(REPO_ROOT)]  # fmt: skip
    done = subprocess.run(check, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and done.stdout == "", (done.stdout, done.stderr)
