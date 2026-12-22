"""The post-provision check (Part 09 §9.1 "VM", "Hardening", disks; REQ-D1-05): does this host match §9.1?

``describe()`` reads the host (as root, after the first boot and the bootstrap of RB-10): the metadata server, the
OS release, the CPU and memory counts, the block devices, the mounts and the firmware's secure-boot state.
``problems(description)`` compares a description with §9.1 and names every deviation; the command prints them and
exits 1 on any. What the guest cannot see (the disks' type, integrity monitoring) is the IaC test's to show.
It runs on the VM at M4c.10; the tests feed it fixture descriptions.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

__all__ = ["DATA_DISK", "EXPECTED", "describe", "problems"]

DATA_DISK = "/dev/disk/by-id/google-es-data"  # the device name ops/infra attaches the data disk under
GIB = 1024**3
SECURE_BOOT_VAR = Path("/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c")
EXPECTED: dict[str, Any] = {
    "machine_type": "e2-standard-2",
    "os": ("debian", "13"),
    "cpus": 2,
    "memory_gib": (7.0, 8.0),  # 8 GB less what the kernel reserves
    "boot_disk_gib": 20,
    "data_disk_gib": 50,
    "metadata": {"enable-oslogin": "TRUE", "block-project-ssh-keys": "TRUE"},
}


def problems(d: dict[str, Any]) -> list[str]:
    """Every way ``d`` differs from §9.1 (empty: the host conforms)."""
    found: list[str] = []

    def expect(ok: bool, message: str) -> None:
        if not ok:
            found.append(message)

    expect(d.get("machine_type") == EXPECTED["machine_type"], "machine type is not e2-standard-2")
    expect((d.get("os_id"), d.get("os_version")) == EXPECTED["os"], "the OS is not Debian 13")
    expect(d.get("cpus") == EXPECTED["cpus"], "not 2 vCPUs")
    low, high = EXPECTED["memory_gib"]
    expect(low <= float(d.get("memory_gib", 0)) <= high, "memory is not 8 GB")
    expect(d.get("secure_boot") is True, "Shielded VM: secure boot is off")
    expect(d.get("vtpm") is True, "Shielded VM: no vTPM")
    metadata = d.get("metadata", {})
    for key, value in EXPECTED["metadata"].items():
        expect(str(metadata.get(key, "")).upper() == value, f"metadata {key} is not {value}")
    expect(str(metadata.get("serial-port-enable", "FALSE")).upper() in {"FALSE", "0"}, "the serial port is enabled")
    expect(d.get("boot_disk_gib") == EXPECTED["boot_disk_gib"], "the boot disk is not 20 GB")
    data = d.get("data_disk") or {}
    expect(data.get("size_gib") == EXPECTED["data_disk_gib"], "the data disk es-data is not 50 GB")
    expect(data.get("mountpoint") == "/srv", "es-data is not mounted at /srv")
    expect(data.get("fstype") == "ext4", "es-data is not ext4")
    expect("noatime" in data.get("options", []), "es-data is not mounted noatime")
    expect(d.get("pgdata") is True, "/srv/pgdata does not exist")
    expect(not d.get("ipv6_global"), "the host has a global IPv6 address")
    return found


def _metadata(path: str) -> str:  # pragma: no cover - the VM's transport (root only, §9.4 chain `out`)
    request = urllib.request.Request(  # the metadata server, a fixed host
        f"http://metadata.google.internal/computeMetadata/v1/{path}", headers={"Metadata-Flavor": "Google"}
    )
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
        return str(response.read().decode("utf-8"))


def _run(*argv: str, required: bool = True) -> str:  # pragma: no cover
    """A command's output. A command that is optional for the check (findmnt on a device that is not mounted) gives
    "" when it fails or is absent, so a deviation is reported rather than raised."""
    try:
        return subprocess.run(argv, check=True, capture_output=True, text=True).stdout  # noqa: S603
    except (OSError, subprocess.CalledProcessError):
        if required:
            raise
        return ""


def _secure_boot() -> bool:  # pragma: no cover
    """The firmware's SecureBoot variable: attributes (4 bytes), then one byte, 1 when on. Absent: off (no EFI)."""
    try:
        return SECURE_BOOT_VAR.read_bytes()[-1:] == b"\x01"
    except OSError:
        return False


def describe() -> dict[str, Any]:  # pragma: no cover - reads the live host; M4c.10 runs it on the VM
    os_release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    attributes = json.loads(_metadata("instance/attributes/?recursive=true"))
    meminfo = {k: v for k, _, v in (line.partition(":") for line in Path("/proc/meminfo").read_text().splitlines())}
    devices = json.loads(_run("lsblk", "--json", "--bytes", "--output", "PATH,SIZE,MOUNTPOINT,FSTYPE"))
    sizes = {b["path"]: int(b["size"]) for b in devices["blockdevices"]}
    root = os.path.realpath(_run("findmnt", "--noheadings", "--output", "SOURCE", "/").strip())
    data_path = os.path.realpath(DATA_DISK)
    data_mount = _run("findmnt", "--noheadings", "--json", "--source", data_path, required=False)
    mount = (json.loads(data_mount)["filesystems"] or [{}])[0] if data_mount.strip() else {}
    return {
        "machine_type": _metadata("instance/machine-type").rsplit("/", 1)[-1],
        "os_id": os_release.get("ID", "").strip('"'),
        "os_version": os_release.get("VERSION_ID", "").strip('"'),
        "cpus": os.cpu_count(),
        "memory_gib": round(int(meminfo["MemTotal"].split()[0]) * 1024 / GIB, 2),
        "secure_boot": _secure_boot(),
        "vtpm": Path("/dev/tpm0").exists(),
        "metadata": attributes,
        "boot_disk_gib": sizes.get(root.rstrip("0123456789").removesuffix("p"), 0) // GIB,
        "data_disk": {
            "size_gib": sizes.get(data_path, 0) // GIB,
            "mountpoint": mount.get("target"),
            "fstype": mount.get("fstype"),
            "options": str(mount.get("options", "")).split(","),
        },
        "pgdata": Path("/srv/pgdata").is_dir(),
        "ipv6_global": "scope global" in _run("ip", "-6", "addr", "show"),
    }


def main() -> int:  # pragma: no cover
    found = problems(describe())
    for line in found:
        print(f"post-provision: {line}")
    print("post-provision: conforms to Part 09 §9.1" if not found else f"post-provision: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
