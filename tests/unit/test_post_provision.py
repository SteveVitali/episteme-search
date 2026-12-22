"""The post-provision check on fixture descriptions of a host (Part 09 §9.1; REQ-D1-05; M4c.1 AC-8): a conforming
host passes, each seeded deviation of §9.1 fails with its own message. On the VM it runs at M4c.10."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from es_host.post_provision import problems

CONFORMING: dict[str, Any] = {
    "machine_type": "e2-standard-2",
    "os_id": "debian",
    "os_version": "13",
    "cpus": 2,
    "memory_gib": 7.76,
    "secure_boot": True,
    "vtpm": True,
    "metadata": {"enable-oslogin": "TRUE", "block-project-ssh-keys": "TRUE", "serial-port-enable": "FALSE"},
    "boot_disk_gib": 20,
    "data_disk": {"size_gib": 50, "mountpoint": "/srv", "fstype": "ext4", "options": ["rw", "noatime"]},
    "pgdata": True,
    "ipv6_global": False,
}


def test_a_conforming_host_passes() -> None:
    assert problems(CONFORMING) == []
    lenient = copy.deepcopy(CONFORMING)
    del lenient["metadata"]["serial-port-enable"]  # absent means off
    assert problems(lenient) == []


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("machine_type",), "e2-standard-4", "machine type"),
        (("os_version",), "12", "Debian 13"),
        (("os_id",), "ubuntu", "Debian 13"),
        (("cpus",), 4, "2 vCPUs"),
        (("memory_gib",), 15.6, "memory"),
        (("secure_boot",), False, "secure boot"),
        (("vtpm",), False, "vTPM"),
        (("metadata", "enable-oslogin"), "FALSE", "enable-oslogin"),
        (("metadata", "block-project-ssh-keys"), "FALSE", "block-project-ssh-keys"),
        (("metadata", "serial-port-enable"), "TRUE", "serial port"),
        (("boot_disk_gib",), 10, "boot disk"),
        (("data_disk", "size_gib"), 100, "50 GB"),
        (("data_disk", "mountpoint"), "/mnt/data", "/srv"),
        (("data_disk", "fstype"), "xfs", "ext4"),
        (("data_disk", "options"), ["rw", "relatime"], "noatime"),
        (("pgdata",), False, "/srv/pgdata"),
        (("ipv6_global",), True, "IPv6"),
    ],
)
def test_each_deviation_of_section_9_1_fails(path: tuple[str, ...], value: object, message: str) -> None:
    host = copy.deepcopy(CONFORMING)
    target = host
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    found = problems(host)
    assert len(found) == 1 and message in found[0], found


def test_a_host_without_the_data_disk_fails_every_disk_check() -> None:
    host = {**CONFORMING, "data_disk": None}
    assert len(problems(host)) == 4
