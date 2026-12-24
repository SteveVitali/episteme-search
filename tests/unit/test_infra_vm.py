"""`es-vm` and its disks under Pulumi mocks (Part 09 §9.1 "VM", "Hardening", disks; REQ-D1-05, REQ-D1-01)."""

from __future__ import annotations

from es_infra.compute import DATA_DEVICE

from tests.support.infra import recorded


def test_the_vm_is_section_9_1s() -> None:
    vm = recorded().one("gcp:compute/instance:Instance", "es-vm").inputs
    assert vm["machineType"] == "e2-standard-2"
    assert vm["zone"] == "us-central1-a"
    assert vm["bootDisk"]["initializeParams"] == {"image": "debian-cloud/debian-13", "size": 20, "type": "pd-balanced"}
    assert vm["shieldedInstanceConfig"] == {
        "enableSecureBoot": True, "enableVtpm": True, "enableIntegrityMonitoring": True,
    }  # fmt: skip
    assert vm["metadata"] == {"enable-oslogin": "TRUE", "block-project-ssh-keys": "TRUE", "serial-port-enable": "FALSE"}
    # On demand, never committed or preemptible (Q-26, Q-54).
    assert vm["scheduling"]["provisioningModel"] == "STANDARD"
    assert vm["scheduling"]["preemptible"] is False
    assert "reservationAffinity" not in vm
    assert vm["serviceAccount"]["email"].startswith("es-vm-sa@")  # the role es-vm@'s id (§9.1, Q-108)
    assert vm["tags"] == ["es-vm"]
    assert vm["deletionProtection"] is True
    assert vm["bootDisk"]["autoDelete"] is True  # a rebuild from IaC finds no stale `es-vm` disk (§9.10)


def test_the_data_disk_is_attached_and_its_address_is_the_static_one() -> None:
    run = recorded()
    disk = run.one("gcp:compute/disk:Disk", DATA_DEVICE).inputs
    assert (disk["name"], disk["size"], disk["type"], disk["zone"]) == ("es-data", 50, "pd-balanced", "us-central1-a")
    vm = run.one("gcp:compute/instance:Instance", "es-vm").inputs
    assert vm["attachedDisks"] == [{"source": "mock://gcp:compute/disk:Disk/es-data", "deviceName": "es-data",
                                    "mode": "READ_WRITE"}]  # fmt: skip
    (nic,) = vm["networkInterfaces"]
    assert nic["subnetwork"] == "es-subnet-id"
    assert nic["accessConfigs"] == [{"natIp": "192.0.2.10", "networkTier": "STANDARD"}]
    assert nic["stackType"] == "IPV4_ONLY"
    assert len(run.of("gcp:compute/instance:Instance")) == 1  # one VM, no second (decomposition: Out of scope)
