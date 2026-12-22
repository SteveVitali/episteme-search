"""``es-vpc``, its subnet, the static address and the three GCP firewall rules (Part 09 §9.1 "Network", §9.4)."""

from __future__ import annotations

from dataclasses import dataclass

import pulumi_gcp as gcp

from es_infra.base import Ctx

__all__ = ["IAP_RANGE", "INCIDENT_PLACEHOLDER", "VM_TAG", "Network", "network"]

VM_TAG = "es-vm"  # every rule targets the VM's tag (§9.4)
IAP_RANGE = "35.235.240.0/20"  # IAP's TCP forwarding range: SSH through IAP only
# `es-deny-incident` is disabled while it holds no entry. GCP reads a rule with no source as 0.0.0.0/0, so the empty
# rule holds TEST-NET-1's one documentation address instead (RFC 5737): enabling it by mistake blocks no one.
INCIDENT_PLACEHOLDER = "192.0.2.1/32"


@dataclass(frozen=True)
class Network:
    vpc: gcp.compute.Network
    subnet: gcp.compute.Subnetwork
    address: gcp.compute.Address


def network(ctx: Ctx) -> Network:
    s = ctx.settings
    vpc = gcp.compute.Network(
        "es-vpc", name="es-vpc", project=s.project, auto_create_subnetworks=False, routing_mode="REGIONAL",
        opts=ctx.opts(),
    )  # fmt: skip
    subnet = gcp.compute.Subnetwork(
        "es-subnet",
        name="es-subnet",
        project=s.project,
        region=s.region,
        network=vpc.id,
        ip_cidr_range="10.10.0.0/24",
        private_ip_google_access=True,
        stack_type="IPV4_ONLY",  # no IPv6
        opts=ctx.opts(),
    )
    address = gcp.compute.Address(
        "es-ip", name="es-ip", project=s.project, region=s.region, address_type="EXTERNAL", ip_version="IPV4",
        network_tier="STANDARD", opts=ctx.opts(),
    )  # fmt: skip
    tcp_web = ["443", "80"]  # no udp 443: no HTTP/3
    _rule(ctx, vpc, "es-allow-web", 1000, ["0.0.0.0/0"], allow=tcp_web)
    _rule(ctx, vpc, "es-allow-iap-22", 1000, [IAP_RANGE], allow=["22"])
    _rule(ctx, vpc, "es-deny-incident", 500, [INCIDENT_PLACEHOLDER], deny=tcp_web)
    return Network(vpc, subnet, address)


def _rule(
    ctx: Ctx, vpc: gcp.compute.Network, name: str, priority: int, sources: list[str], *,
    allow: list[str] | None = None, deny: list[str] | None = None,
) -> gcp.compute.Firewall:  # fmt: skip
    """One ingress rule on the VM's tag; rule logging stays off (§9.4)."""
    incident = deny is not None
    return gcp.compute.Firewall(
        name,
        name=name,
        project=ctx.settings.project,
        network=vpc.id,
        direction="INGRESS",
        priority=priority,
        source_ranges=sources,
        target_tags=[VM_TAG],
        allows=[gcp.compute.FirewallAllowArgs(protocol="tcp", ports=allow)] if allow else None,
        denies=[gcp.compute.FirewallDenyArgs(protocol="tcp", ports=deny)] if deny else None,
        disabled=incident,
        # The incident controls own the deny rule's entries and switch (RB-3, RB-13; up to 5,000 CIDRs, each reviewed
        # at 30 days): the operator changes them during an incident, and a later `pulumi up` must not undo that.
        opts=ctx.opts(ignore_changes=["sourceRanges", "disabled"]) if incident else ctx.opts(),
    )
