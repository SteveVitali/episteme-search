"""The host bootstrap and its units (Part 09 §9.1 host units, §9.13 RB-10; REQ-D1-15, REQ-D1-28; M4c.3a).

``ops/vm/install.sh --files-only`` into a scratch root: every host file where the units expect it, the release's
``es/__init__.py`` and ``es/clock.py`` beside ``es_host`` (D-M4c.1-1, ADR-071), and each tool importing with its unit's
own command line and environment. The units' order: the secrets before the stack, the stack after Docker.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.pins import REPO_ROOT

VM = REPO_ROOT / "ops" / "vm"
UNITS = VM / "systemd"


def unit(name: str) -> dict[str, list[str]]:
    """A unit file's ``Key=value`` lines, each key's values in order (systemd allows a key more than once)."""
    keys: dict[str, list[str]] = {}
    for line in (UNITS / name).read_text().splitlines():
        if "=" in line and not line.startswith(("#", "[")):
            key, value = line.split("=", 1)
            keys.setdefault(key, []).append(value)
    return keys


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("root")
    subprocess.run(["bash", str(VM / "install.sh"), "--root", str(root), "--files-only", str(REPO_ROOT)], check=True,
                   capture_output=True)  # fmt: skip
    return root


def test_the_install_places_every_host_file(installed: Path) -> None:
    host = installed / "opt" / "es" / "host"
    for tool in (VM / "bin").iterdir():
        assert os.access(host / "bin" / tool.name, os.X_OK), tool.name
    for module in (VM / "lib" / "es_host").glob("*.py"):
        assert (host / "lib" / "es_host" / module.name).read_bytes() == module.read_bytes()
    for name in ("__init__.py", "clock.py"):  # D-M4c.1-1: from the release, beside es_host
        assert (host / "lib" / "es" / name).read_bytes() == (REPO_ROOT / "es" / name).read_bytes()
    assert sorted(p.name for p in (installed / "etc/systemd/system").iterdir()) == sorted(
        p.name for p in UNITS.iterdir()
    )
    assert (installed / "etc/google-cloud-ops-agent/config.yaml").read_bytes() == (
        VM / "ops-agent/config.yaml"
    ).read_bytes()
    assert (installed / "etc/systemd/journald.conf.d/es.conf").is_file()
    assert (installed / "etc/tmpfiles.d/es.conf").read_bytes() == (VM / "tmpfiles/es.conf").read_bytes()
    assert {p.name for p in (installed / "etc/apt/apt.conf.d").iterdir()} == {
        "20auto-upgrades",
        "52es-unattended-upgrades",
    }
    assert (installed / "var/lib/es").stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("name", sorted(p.name for p in UNITS.glob("*.service")))
def test_each_python_unit_imports_its_tool_with_the_units_own_environment(installed: Path, name: str) -> None:
    """D-M4c.1-1: ``/usr/bin/python3 -P <tool>`` with ``PYTHONPATH=/opt/es/host/lib`` finds ``es.clock`` and
    ``es_host`` there and nothing else of ``es`` (site-packages off: the VM has none of the project's)."""
    keys = unit(name)
    commands = [shlex.split(c) for c in keys.get("ExecStart", []) + keys.get("ExecReload", [])]
    python = [c for c in commands if c[0] == "/usr/bin/python3"]
    if not python:
        pytest.skip(f"{name} runs no Python tool")
    assert keys["Environment"] == ["PYTHONPATH=/opt/es/host/lib"]
    lib = installed / "opt" / "es" / "host" / "lib"
    for command in python:
        assert command[1] == "-P" and command[2].startswith("/opt/es/host/bin/")
        tool = (installed / command[2].lstrip("/")).read_text()
        module = re.search(r"^from (es_host\.\w+) import main$", tool, re.M)
        assert module, command[2]
        # every module of es the tool's module imports, its entry's deferred imports included (es.config.brand
        # reads its file at import: a file installed at the wrong place fails here, not on the VM)
        source = (lib / (module[1].replace(".", "/") + ".py")).read_text()
        deferred = sorted(set(re.findall(r"^\s*from (es\.[\w.]+) import", source, re.M)))
        probe = (
            f"import es.clock, {module[1]} as m; assert es.clock.__file__.startswith({str(lib)!r}); "
            f"import importlib; [importlib.import_module(n) for n in {deferred!r}]; print(m.__file__)"
        )
        out = subprocess.run([sys.executable, "-P", "-S", "-c", probe], env={"PYTHONPATH": str(lib)}, cwd=installed,
                             capture_output=True, text=True, check=True)  # fmt: skip
        assert out.stdout.startswith(str(lib))


def test_the_stack_starts_after_docker_and_the_secrets_and_a_token_failure_does_not_hold_it() -> None:
    stack, secrets, token = unit("es-stack.service"), unit("es-secrets.service"), unit("es-gcp-token.service")
    assert set(stack["Requires"][0].split()) == {"docker.service", "es-secrets.service"}
    assert "es-gcp-token.service" in stack["Wants"][0].split()  # soft: an upload fails and alerts instead (§9.1)
    assert {"docker.service", "es-secrets.service", "es-gcp-token.service"} <= set(stack["After"][0].split())
    assert stack["ExecStart"] == ["/opt/es/host/bin/es-stack start"] and stack["ExecStop"] == [
        "/opt/es/host/bin/es-stack stop"
    ]
    assert secrets["Before"] == ["es-stack.service"] and token["Before"] == ["es-stack.service"]
    assert secrets["ExecReload"] == secrets["ExecStart"]  # RB-6: `systemctl reload es-secrets` after a new version
    assert secrets["UMask"] == ["0077"] and secrets["ReadWritePaths"] == ["/run/es"]
    timer = unit("es-gcp-token.timer")
    assert timer["OnBootSec"] == ["0"] and timer["OnUnitActiveSec"] == ["20min"]  # well inside the token's hour


def test_the_install_enables_each_unit_that_starts_on_its_own() -> None:
    script = (VM / "install.sh").read_text()
    enabled = set(re.search(r"^UNITS=\(([^)]*)\)$", script, re.M)[1].split())  # type: ignore[index]
    services = {p.name for p in UNITS.glob("*.service")}
    timers = {p.name for p in UNITS.glob("*.timer")}
    assert timers <= enabled  # every timer
    timed = {t.replace(".timer", ".service") for t in timers}
    assert enabled - timers == services - timed  # every service a timer does not start


def test_the_runtime_directories_the_units_write_exist_at_boot() -> None:
    """/run is a fresh tmpfs at each boot, and a unit's ReadWritePaths= must exist when it starts (226/NAMESPACE):
    systemd-tmpfiles makes each from ops/vm/tmpfiles/es.conf first."""
    made = {line.split()[1]: line.split()[2] for line in (VM / "tmpfiles" / "es.conf").read_text().splitlines()
            if line.startswith("d ")}  # fmt: skip
    for name in sorted(p.name for p in UNITS.glob("*.service")):
        for path in " ".join(unit(name).get("ReadWritePaths", [])).split():
            assert path in made, (name, path)
    assert made["/run/es/secrets"] == "0700" and made["/run/es/gcp"] == "0755"  # gcp/ is mounted as a directory
    assert "systemd-tmpfiles --create /etc/tmpfiles.d/es.conf" in (VM / "install.sh").read_text()


def test_the_stack_needs_es_data_mounted_and_the_timers_run_from_the_install() -> None:
    assert unit("es-stack.service")["RequiresMountsFor"] == ["/srv"]  # never an empty cluster on the boot disk
    script = (VM / "install.sh").read_text()
    timers = set(re.search(r"^TIMERS=\((.*)\)$", script, re.M)[1].split())  # type: ignore[index]
    assert timers == {p.name for p in UNITS.glob("*.timer")} and 'systemctl start "${TIMERS[@]}"' in script
    assert 'install -d -m 0700 -o "$POSTGRES_UID" -g "$POSTGRES_UID" /srv/pgdata' in script
    assert re.search(r"^POSTGRES_UID=999 ", script, re.M)  # the db image's postgres (es_host.secrets.CONSUMER_UID)
