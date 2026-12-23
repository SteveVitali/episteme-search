"""Upgrades (Part 09 §9.12; REQ-D1-28 offline part, REQ-D1-29; M4c.3a): Debian security updates unattended, the reboot
they need on Sunday at 09:00 UTC, Docker and containerd held; Dependabot for `app`, `db` and the `proxy` digest; the
`db` image's own OS upgrade with PostgreSQL held (its test build is ``tests/images/test_db_image.py``'s). The drill
reboot is M4c.10's (§11.1)."""

from __future__ import annotations

import re

import yaml

from tests.support.pins import REPO_ROOT

VM = REPO_ROOT / "ops" / "vm"


def apt_list(text: str, name: str) -> list[str]:
    block = re.search(rf"^{re.escape(name)} \{{(.*?)\}};", text, re.S | re.M)
    assert block, name
    return re.findall(r'"([^"]*)";', block[1])


def test_security_updates_only_with_docker_held_and_no_unattended_reboot() -> None:
    periodic = (VM / "apt" / "20auto-upgrades").read_text()
    assert (
        'APT::Periodic::Update-Package-Lists "1";' in periodic and 'APT::Periodic::Unattended-Upgrade "1";' in periodic
    )
    config = (VM / "apt" / "52es-unattended-upgrades").read_text()
    assert "#clear Unattended-Upgrade::Origins-Pattern;" in config  # Debian's default list replaced, not extended
    (origin,) = apt_list(config, "Unattended-Upgrade::Origins-Pattern")
    assert "-security" in origin and "label=Debian-Security" in origin
    held = re.search(r"^DOCKER_PACKAGES=\((.*)\)$", (VM / "install.sh").read_text(), re.M)
    assert held and 'apt-mark hold "${DOCKER_PACKAGES[@]}"' in (VM / "install.sh").read_text()
    assert {p.rstrip("$") for p in apt_list(config, "Unattended-Upgrade::Package-Blacklist")} == set(held[1].split())
    assert {"docker-ce", "containerd.io"} <= set(held[1].split())
    assert 'Unattended-Upgrade::Automatic-Reboot "false";' in config  # the window below reboots, never apt


def test_the_reboot_waits_for_sunday_0900_utc_and_only_when_an_upgrade_asks() -> None:
    timer = (VM / "systemd" / "es-reboot-window.timer").read_text()
    assert re.search(r"^OnCalendar=Sun \*-\*-\* 09:00:00 UTC$", timer, re.M)
    assert "Persistent=" not in timer  # a window missed while stopped is not made up at boot
    service = (VM / "systemd" / "es-reboot-window.service").read_text()
    assert "ConditionPathExists=/run/reboot-required" in service
    assert re.search(r"^ExecStart=/usr/bin/systemctl reboot$", service, re.M)


def test_dependabot_covers_app_db_and_the_proxy_digest() -> None:
    config = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text())
    updates = {(u["package-ecosystem"], u["directory"]): u for u in config["updates"]}
    assert set(updates) == {("docker", "/"), ("uv", "/"), ("docker", "/docker/db"), ("docker-compose", "/")}
    assert all(u["schedule"]["interval"] == "weekly" for u in updates.values())
    assert (REPO_ROOT / "Dockerfile").is_file() and (REPO_ROOT / "docker" / "db" / "Dockerfile").is_file()
    (caddy,) = updates[("docker-compose", "/")]["ignore"]
    assert caddy == {"dependency-name": "caddy", "versions": ["< 2.11.9"]}  # §9.12's minimum
    assert "image: caddy:" in (REPO_ROOT / "compose.prod.yaml").read_text()


def test_the_db_build_upgrades_the_os_with_postgresql_held() -> None:
    dockerfile = (REPO_ROOT / "docker" / "db" / "Dockerfile").read_text()
    run = re.search(r"^RUN apt-mark hold (\S+) .*?upgrade --yes", dockerfile, re.S | re.M)
    assert run and run[1] == "postgresql-18"
