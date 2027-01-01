"""The host bootstrap and its units (Part 09 §9.1 host units, §9.13 RB-10; REQ-D1-15, REQ-D1-28; M4c.3a; the edge's
files, sysctls and boot order of §9.4, REQ-F1-06, M4c.4a).

``ops/vm/install.sh --files-only`` into a scratch root: every host file where the units expect it, the release's
``es/__init__.py`` and ``es/clock.py`` beside ``es_host`` (D-M4c.1-1, ADR-071), and each tool importing with its unit's
own command line and environment. The units' order: the secrets before the stack, the stack after Docker.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from es_host import userstate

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
    assert os.access(host / "bin" / "es-images", os.X_OK)  # M4c.10a: es-stack's first call (ADR-087)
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
    # Entered but not listed (M4c.4b): es-deployer@'s login, without sudo, reads deploy/applied.json for deploy.yml's
    # step 2; every other directory under it stays 0700, the proxy's ACME store among them.
    assert (installed / "var/lib/es").stat().st_mode & 0o777 == 0o711
    assert (installed / "var/lib/es/deploy").stat().st_mode & 0o777 == 0o755
    for private in ("ops-check", "edge", "caddy", "proxy"):
        assert (installed / "var/lib/es" / private).stat().st_mode & 0o777 == 0o700, private


def test_the_usage_and_header_name_every_top_level_directory_the_install_reads_from_the_release() -> None:
    """M4c.9a: H18's first install stopped on `config/brand.toml` from a copy holding only es/ and ops/; the release
    directory is the whole tree, and the script says which of its directories it reads."""
    script = (VM / "install.sh").read_text(encoding="utf-8")
    read = set(re.findall(r'\$src"?/([a-z_]+)/', script))
    assert read == {"es", "config", "ops"}
    (usage,) = re.findall(r"<release dir with ([^>]+)>", script)
    header = " ".join(line.lstrip("# ") for line in script.splitlines()[1:5])
    for top in read:
        assert f"{top}/" in usage and f"{top}/" in header, top


def test_a_release_copy_without_config_is_refused_before_any_change(tmp_path: Path) -> None:
    """H18's first copy held es/ and ops/ only; the script stops at its usage line, not partway through the files."""
    partial = tmp_path / "release"
    (partial / "es").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "es" / "clock.py", partial / "es" / "clock.py")
    shutil.copytree(VM, partial / "ops" / "vm")
    root = tmp_path / "root"
    proc = subprocess.run(["bash", str(VM / "install.sh"), "--root", str(root), "--files-only", str(partial)],
                          capture_output=True, text=True, check=False)  # fmt: skip
    assert proc.returncode == 2 and "config/" in proc.stderr
    assert not root.exists()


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


def test_every_python_file_the_host_carries_parses_with_the_vms_python(installed: Path) -> None:
    """The VM runs Debian 13's Python 3.13 (Part 09 §9.1); the tests run on 3.14, whose grammar is wider (PEP 758's
    unparenthesized ``except``, which the formatter writes under a 3.14 target). M4c.7y found it in
    ``es/obs/ops_alert.py`` before it shipped."""
    carried = sorted((installed / "opt" / "es" / "host").rglob("*.py"))
    assert any(p.name == "ops_alert.py" for p in carried), carried  # the release's modules are among them
    for path in carried:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 13))
    for tool in (installed / "opt" / "es" / "host" / "bin").iterdir():
        if tool.read_text(encoding="utf-8").startswith("#!/usr/bin/python3"):
            ast.parse(tool.read_text(encoding="utf-8"), filename=str(tool), feature_version=(3, 13))


def test_the_stack_starts_after_docker_and_the_secrets_and_a_token_failure_does_not_hold_it() -> None:
    stack, secrets, token = unit("es-stack.service"), unit("es-secrets.service"), unit("es-gcp-token.service")
    assert set(stack["Requires"][0].split()) == {"docker.service", "es-secrets.service", "es-edge.service"}  # M4c.4a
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
    timed = {unit(t).get("Unit", [t.replace(".timer", ".service")])[0] for t in timers}  # Unit=, else its own name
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


# ---- the edge (Part 09 §9.4 "Boot order", sysctls; REQ-F1-06; M4c.4a) ----------------------------------------------


def test_the_stack_requires_and_follows_the_edge_so_a_failed_edge_keeps_it_down() -> None:
    """systemd semantics: ``Requires=`` + ``After=`` means es-stack starts only once es-edge's start succeeded, and a
    failed es-edge fails es-stack's start job (``es-edge reload`` raises on a missing or invalid firewall file)."""
    stack, edge = unit("es-stack.service"), unit("es-edge.service")
    assert "es-edge.service" in stack["Requires"][0].split() and "es-edge.service" in stack["After"][0].split()
    assert edge["Before"] == ["es-stack.service"]
    assert edge["Type"] == ["oneshot"] and edge["RemainAfterExit"] == ["yes"]  # "completes before"
    assert edge["ExecStart"] == ["/usr/bin/python3 -P /opt/es/host/bin/es-edge reload"]
    assert edge["ExecReload"] == edge["ExecStart"]  # a reload of the files without restarting the stack
    assert {"docker.service", "systemd-sysctl.service", "systemd-modules-load.service"} <= set(edge["After"][0].split())
    tick, timer = unit("es-edge-tick.service"), unit("es-edge.timer")  # §9.1's unit table names the timer
    assert timer["Unit"] == ["es-edge-tick.service"]  # not es-edge.service, the boot-time load
    # the operator runs it by hand (`sudo es-edge block …`, §9.6), where no unit sets PYTHONPATH
    assert 'sys.path.insert(0, "/opt/es/host/lib")' in (VM / "bin" / "es-edge").read_text()
    assert tick["Requisite"] == ["es-edge.service"] and tick["ExecStart"] == [
        "/usr/bin/python3 -P /opt/es/host/bin/es-edge tick"
    ]
    assert timer["OnUnitActiveSec"] == ["15s"] and timer["AccuracySec"] == ["1s"]  # §9.7: every 15 s


def test_the_edge_s_files_install_where_es_edge_and_the_kernel_read_them(installed: Path) -> None:
    from es_host import edge

    for name in ("es-edge.nft", "es-docker-user.nft"):
        assert (installed / "etc/nftables.d" / name).read_bytes() == (VM / "nftables" / name).read_bytes()
    link = installed / "usr/local/sbin/es-edge"  # on sudo's secure_path, for `sudo es-edge …`
    assert link.is_symlink() and os.readlink(link) == "/opt/es/host/bin/es-edge"
    assert {p.relative_to(installed).as_posix() for p in (installed / "etc/nftables.d").iterdir()} == {
        edge.NFT_FILE.as_posix().lstrip("/"),
        edge.DOCKER_USER_FILE.as_posix().lstrip("/"),
    }
    lib_config = installed / "opt/es/host/lib/config/edge.toml"  # where the installed es/config/edge.py looks
    assert lib_config.read_bytes() == (REPO_ROOT / "config/edge.toml").read_bytes()
    assert (installed / "etc/sysctl.d/60-es-edge.conf").is_file()
    assert (installed / "etc/modules-load.d/es-edge.conf").read_text().split("\n")[-2] == "nf_conntrack"
    for state in ("var/lib/es/edge", "var/lib/es/caddy"):  # es-edge's state; the proxy's ACME store (§9.3)
        assert (installed / state).stat().st_mode & 0o777 == 0o700
    made = {line.split()[1]: line.split()[2] for line in (VM / "tmpfiles" / "es.conf").read_text().splitlines()
            if line.startswith("d ")}  # fmt: skip
    assert made["/var/lib/es/edge"] == made["/var/lib/es/caddy"] == "0700"


def test_the_sysctls_are_section_9_4s() -> None:
    values = {}
    for line in (VM / "sysctl" / "60-es-edge.conf").read_text().splitlines():
        if line and not line.startswith("#"):
            key, value = (part.strip() for part in line.split("=", 1))
            values[key] = value
    assert values == {
        "net.ipv4.tcp_syncookies": "1",
        "net.netfilter.nf_conntrack_max": "131072",
        "net.netfilter.nf_conntrack_tcp_timeout_established": "7440",
        "net.core.somaxconn": "4096",
        "net.netfilter.nf_conntrack_acct": "1",
    }


def test_the_host_firewall_is_section_9_4s_table_verbatim() -> None:
    """The file's body is the spec's block byte for byte (comments above it aside); ``nft -c`` runs in images."""
    spec = (REPO_ROOT / "docs/episteme-search-spec.md").read_text(encoding="utf-8")
    section = spec.split("## 9.4 Firewalls, container network, port 80", 1)[1].split("## 9.5 ", 1)[0]
    block = section.split("```nft\n", 1)[1].split("```", 1)[0]
    text = (VM / "nftables" / "es-edge.nft").read_text(encoding="utf-8")
    assert text.endswith(block) and all(line.startswith("#") for line in text[: -len(block)].splitlines())
    rule = (VM / "nftables" / "es-docker-user.nft").read_text(encoding="utf-8")
    assert "flush chain ip filter DOCKER-USER" in rule
    body = rule.rsplit("chain DOCKER-USER {", 1)[1]
    assert [line.strip() for line in body.splitlines() if line.strip().startswith("ip ")] == [
        "ip daddr 169.254.169.254 udp dport 53 return",
        "ip daddr 169.254.169.254 tcp dport 53 return",
        "ip daddr 169.254.169.254 counter drop",
    ]  # the metadata server dropped for containers, its resolver port kept (§9.4)


def _install(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(VM / "install.sh"), "--root", str(root), "--files-only", *extra, str(REPO_ROOT)],
                          capture_output=True, text=True, check=False)  # fmt: skip


def test_the_deployer_s_one_sudo_rule_is_es_deploy_for_its_os_login_name(tmp_path: Path) -> None:
    """ADR-077 decision 8 (§9.9 deploy.yml step 3): `/etc/es/deployer` holds `deployerLogin`; the rule lets that name
    run `/opt/es/host/bin/es-deploy` as root and nothing else. No file, no rule; a name that is not `sa_<id>` stops."""
    bare = tmp_path / "bare"
    proc = _install(bare)
    assert proc.returncode == 0, proc.stderr
    assert not (bare / "etc/sudoers.d/es-deploy").exists()
    assert "no /etc/es/deployer" in proc.stderr

    root = tmp_path / "root"
    (root / "etc/es").mkdir(parents=True)
    (root / "etc/es/deployer").write_text("sa_104857600000000000001\n")
    proc = _install(root)
    assert proc.returncode == 0, proc.stderr
    rule = root / "etc/sudoers.d/es-deploy"
    assert rule.stat().st_mode & 0o777 == 0o440
    lines = [line for line in rule.read_text().splitlines() if line and not line.startswith("#")]
    assert lines == ["sa_104857600000000000001 ALL=(root) NOPASSWD: /opt/es/host/bin/es-deploy"]
    assert _install(root, "--check").stdout == ""  # the installed rule matches the release

    rule.chmod(0o640)
    rule.write_text("sa_104857600000000000001 ALL=(ALL) NOPASSWD: ALL\n")
    rule.chmod(0o440)
    assert "/etc/sudoers.d/es-deploy" in _install(root, "--check").stdout.split()

    for bad in ("root", "sa_1 ALL=(ALL) ALL", "sa_", "ubuntu"):
        wrong = tmp_path / f"wrong-{len(bad)}"
        (wrong / "etc/es").mkdir(parents=True)
        (wrong / "etc/es/deployer").write_text(bad)
        proc = _install(wrong)
        assert proc.returncode == 1, bad
        assert not (wrong / "etc/sudoers.d/es-deploy").exists(), bad


# ---- the drill VM's data disk (RB-5, Part 09 §9.10; M4c.6, ADR-080 decision 9) ---------------------------------------


@pytest.mark.parametrize("extra", [["--files-only"], ["--files-only", "--check"], ["--root", "elsewhere"]])
def test_mount_data_takes_no_other_option(extra: list[str]) -> None:
    proc = subprocess.run(["bash", str(VM / "install.sh"), *extra, "--mount-data", str(REPO_ROOT)],
                          capture_output=True, text=True, check=False)  # fmt: skip
    assert proc.returncode == 2 and "install.sh: --mount-data takes no other option" in proc.stderr, proc.stderr


def test_the_drill_vm_installs_without_es_data_and_mounts_it_once_attached() -> None:
    """§9.10 removes the drill VM's external address before es-drill-data is attached, and the install needs that
    address: on the drill VM (its marker, the one the host units read) a full install without es-data skips the mount
    and names the next step; ``--mount-data`` then mounts it and does nothing else. Other hosts mount as before."""
    script = (VM / "install.sh").read_text(encoding="utf-8")
    marker = re.search(r"^DRILL_MARKER=(\S+)", script, re.MULTILINE)
    assert marker is not None and marker[1] == str(userstate.DRILL_MARKER)
    calls = [line.strip() for line in script.splitlines() if re.fullmatch(r"\s*mount_data", line)]
    assert len(calls) == 2  # the --mount-data branch and the guarded full install, nowhere else
    drill = r"if \[\[ -e \$DRILL_MARKER && ! -e \$DATA_DEVICE \]\]; then\n(.*?)\n  else\n    mount_data\n  fi"
    guarded = re.search(drill, script, re.DOTALL)
    assert guarded is not None and "install.sh --mount-data (RB-5)" in guarded[1]
    only = re.search(r"if \[\[ \$mount_only -eq 1 \]\]; then\n(.*?)\nfi\n", script, re.DOTALL)
    assert only is not None and only[1].rstrip().endswith("exit 0") and "mount_data" in only[1]
    assert "install_files" not in only[1] and "install_packages" not in only[1]


# ---- the drill VM's timers (Part 09 §9.10 as Q-111 amends it; M4c.10c deliverable 5, ADR-089) ------------------------

DRILL_GATE = "!/etc/es/drill"
GATED = ("es-userstate-dump.timer", "es-ops-check.timer", "es-snapshot-sweep.timer", "es-reboot-window.timer")


def _timers() -> list[str]:
    script = (VM / "install.sh").read_text(encoding="utf-8")
    return re.search(r"^TIMERS=\((.*)\)$", script, re.M)[1].split()  # type: ignore[index]


@pytest.mark.parametrize("timer", GATED)
def test_the_four_gated_timers_and_their_services_never_run_on_the_drill_vm(timer: str) -> None:
    """§9.10: the dump, ops-check, snapshot-sweep and reboot-window timers do not run on the drill VM; each timer and
    the service it starts carry ``ConditionPathExists=!/etc/es/drill`` (``unit()`` keeps a repeated key, so the reboot
    service's ``/run/reboot-required`` stays beside it, ANDed)."""
    service = unit(timer)["Unit"][0]
    assert service == timer.replace(".timer", ".service")
    for name in (timer, service):
        assert DRILL_GATE in unit(name).get("ConditionPathExists", []), name
    assert timer in _timers()  # install.sh still enables and starts it (a no-op on the drill VM)


def test_the_reboot_service_keeps_its_reboot_required_condition_beside_the_drill_gate() -> None:
    assert unit("es-reboot-window.service")["ConditionPathExists"] == ["/run/reboot-required", DRILL_GATE]


def test_no_other_timer_is_gated_the_drill_vm_needs_its_token_and_its_edge() -> None:
    others = [t for t in _timers() if t not in GATED]
    assert sorted(others) == ["es-edge.timer", "es-gcp-token.timer"]
    for timer in others:
        for name in (timer, unit(timer)["Unit"][0]):
            assert DRILL_GATE not in unit(name).get("ConditionPathExists", []), name


def test_install_sh_names_the_four_timers_that_never_run_on_the_drill_vm() -> None:
    comments = (VM / "install.sh").read_text(encoding="utf-8").split("\nset -euo")[0].splitlines()
    header = " ".join(" ".join(line.lstrip("#") for line in comments).split())
    assert "(the last four, and the proxy and worker, never run on the drill VM" in header, header
    listed = header[header.index("units enabled:") : header.index("(the last four")]
    assert listed.rstrip(" ,").split(", ")[-4:] == ["es-snapshot-sweep.timer", "es-reboot-window.timer",
                                                     "es-ops-check.timer", "es-userstate-dump.timer"]  # fmt: skip
