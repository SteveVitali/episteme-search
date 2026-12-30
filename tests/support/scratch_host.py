"""The scratch host of ``tests/images/test_deploy_compose.py``: ``install.sh --files-only`` into a directory, as the
VM's host files (Part 09 §9.9 step 8 compares them), and what root ownership gives the proxy there off the VM
(M4c.10c; ADR-089, amending ADR-077 and ADR-074).

``install.sh`` creates ``var/lib/es/proxy``, the proxy's ``/etc/caddy``, with mode 0700. On es-vm the directory is
root's, and the proxy runs as uid 0 (``compose.prod.yaml`` gives it no ``user:``), so it reads the Caddyfile as the
directory's owner, with no capability. Off the VM the scratch root is the test's uid's: the proxy's uid 0, with
``cap_drop: [ALL]`` (neither ``CAP_DAC_OVERRIDE`` nor ``CAP_DAC_READ_SEARCH``), is then not the owner, only the
"other" bits apply to it, and it cannot enter the directory: nightly 52224716014's proxy restarted in a loop on
``open /etc/caddy/Caddyfile: permission denied``. The test cannot ``chown`` to root, so ``admit_the_proxy`` opens the
directory to be entered (0711, as ``var/lib/es`` is: entered, not listed) when the test is not root, and leaves it as
installed when it is, as ``test_prod_compose.py``'s fixture opens the host files off the VM. ``install.sh --check``
compares files, not directories, so step 8's host files still match.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Final

from tests.support.pins import REPO_ROOT

__all__ = ["PROXY_DIR", "admit_the_proxy", "install_host_files"]

PROXY_DIR: Final = "var/lib/es/proxy"  # install.sh's `dir 0700 var/lib/es/proxy`


def admit_the_proxy(root: Path, *, euid: int | None = None) -> None:
    """Off the VM (``euid`` not 0): the proxy directory under ``root`` entered by a non-owner, as root's own is by the
    proxy's uid 0 on es-vm; as root it is left as installed."""
    if (os.geteuid() if euid is None else euid) == 0:
        return
    path = root / PROXY_DIR
    path.chmod(stat.S_IMODE(path.stat().st_mode) | stat.S_IXGRP | stat.S_IXOTH)


def install_host_files(root: Path, *, euid: int | None = None) -> None:
    """``install.sh --root <root> --files-only`` from this tree, then ``admit_the_proxy``."""
    install = ["/bin/bash", str(REPO_ROOT / "ops/vm/install.sh"), "--root", str(root), "--files-only", str(REPO_ROOT)]
    subprocess.run(install, check=True, capture_output=True)
    admit_the_proxy(root, euid=euid)
