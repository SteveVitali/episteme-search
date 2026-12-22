"""``es-vm``, its two disks, the snapshot schedule and the snapshot recycle bin (Part 09 §9.1, §9.10)."""

from __future__ import annotations

from dataclasses import dataclass

import pulumi_gcp as gcp

from es_infra.base import Ctx
from es_infra.network import VM_TAG, Network

__all__ = ["DATA_DEVICE", "SNAPSHOT_RECYCLE_DAYS", "SNAPSHOT_RETENTION_DAYS", "Vm", "vm"]

DATA_DEVICE = "es-data"  # the guest sees /dev/disk/by-id/google-es-data (the post-provision check reads it)
SNAPSHOT_RETENTION_DAYS = 11  # §9.10: --max-retention-days 11 ...
SNAPSHOT_RECYCLE_DAYS = 3  # ... then a 3-day recycle bin, so at most 14 days (REQ-D1-21, REQ-B2-29)


@dataclass(frozen=True)
class Vm:
    instance: gcp.compute.Instance
    data_disk: gcp.compute.Disk


def vm(ctx: Ctx, net: Network, vm_account: gcp.serviceaccount.Account) -> Vm:
    s = ctx.settings
    data = gcp.compute.Disk(
        DATA_DEVICE, name=DATA_DEVICE, project=s.project, zone=s.zone, type="pd-balanced", size=50,
        opts=ctx.opts(protect=True),  # the only snapshot target: /srv/pgdata holds the whole cluster
    )  # fmt: skip
    instance = gcp.compute.Instance(
        "es-vm",
        name="es-vm",
        project=s.project,
        zone=s.zone,
        machine_type="e2-standard-2",  # on demand, never committed (Q-26, Q-54)
        tags=[VM_TAG],
        boot_disk=gcp.compute.InstanceBootDiskArgs(
            auto_delete=True,  # a rebuild (§9.10) recreates it; the VM's deletion protection guards it
            initialize_params=gcp.compute.InstanceBootDiskInitializeParamsArgs(
                image="debian-cloud/debian-13", size=20, type="pd-balanced"
            ),
        ),
        attached_disks=[
            gcp.compute.InstanceAttachedDiskArgs(source=data.self_link, device_name=DATA_DEVICE, mode="READ_WRITE")
        ],
        network_interfaces=[
            gcp.compute.InstanceNetworkInterfaceArgs(
                subnetwork=net.subnet.id,
                stack_type="IPV4_ONLY",
                access_configs=[
                    gcp.compute.InstanceNetworkInterfaceAccessConfigArgs(
                        nat_ip=net.address.address, network_tier="STANDARD"
                    )
                ],
            )
        ],
        shielded_instance_config=gcp.compute.InstanceShieldedInstanceConfigArgs(
            enable_secure_boot=True, enable_vtpm=True, enable_integrity_monitoring=True
        ),
        metadata={"enable-oslogin": "TRUE", "block-project-ssh-keys": "TRUE", "serial-port-enable": "FALSE"},
        scheduling=gcp.compute.InstanceSchedulingArgs(
            provisioning_model="STANDARD", preemptible=False, automatic_restart=True, on_host_maintenance="MIGRATE"
        ),
        service_account=gcp.compute.InstanceServiceAccountArgs(email=vm_account.email, scopes=["cloud-platform"]),
        can_ip_forward=False,
        deletion_protection=True,
        allow_stopping_for_update=True,
        opts=ctx.opts(),
    )
    schedule = gcp.compute.ResourcePolicy(
        "es-data-4h",
        name="es-data-4h",
        project=s.project,
        region=s.region,
        snapshot_schedule_policy=gcp.compute.ResourcePolicySnapshotSchedulePolicyArgs(
            schedule=gcp.compute.ResourcePolicySnapshotSchedulePolicyScheduleArgs(
                hourly_schedule=gcp.compute.ResourcePolicySnapshotSchedulePolicyScheduleHourlyScheduleArgs(
                    hours_in_cycle=4,
                    start_time="00:00",  # every 4 h from 00:00 UTC
                )
            ),
            retention_policy=gcp.compute.ResourcePolicySnapshotSchedulePolicyRetentionPolicyArgs(
                max_retention_days=SNAPSHOT_RETENTION_DAYS, on_source_disk_delete="APPLY_RETENTION_POLICY"
            ),
            snapshot_properties=gcp.compute.ResourcePolicySnapshotSchedulePolicySnapshotPropertiesArgs(
                storage_locations=s.region, guest_flush=False
            ),
        ),
        opts=ctx.opts(),
    )
    gcp.compute.DiskResourcePolicyAttachment(
        "es-data-4h-attachment", project=s.project, zone=s.zone, disk=data.name, name=schedule.name,
        opts=ctx.opts(),
    )  # fmt: skip
    gcp.compute.SnapshotRecycleBinPolicy(
        "es-snapshot-recycle-bin",
        project=s.project,
        rules=[
            gcp.compute.SnapshotRecycleBinPolicyRuleArgs(
                name="default",
                standard_snapshots=gcp.compute.SnapshotRecycleBinPolicyRuleStandardSnapshotsArgs(
                    retention_duration_days=SNAPSHOT_RECYCLE_DAYS
                ),
            )
        ],
        opts=ctx.opts(),
    )
    return Vm(instance, data)
