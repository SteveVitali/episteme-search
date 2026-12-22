"""Project, APIs, network and address of Part 09 §9.1 under Pulumi mocks (REQ-D1-01; M4c.1 AC-1)."""

from __future__ import annotations

import json

import pytest
from es_infra.base import APIS
from es_infra.settings import LABELS, SettingsError, settings_from

from tests.support.infra import STACK_CONFIG, recorded


def test_the_project_carries_its_labels_and_is_never_deleted() -> None:
    project = recorded().one("gcp:organizations/project:Project", "es-project")
    assert project.inputs["labels"] == {"app": "episteme-search", "cost-line": "search"} == LABELS
    assert project.inputs["projectId"] == STACK_CONFIG["project"]
    assert project.inputs["billingAccount"] == STACK_CONFIG["billingAccount"]
    assert project.inputs["deletionPolicy"] == "PREVENT"


def test_the_provider_labels_every_resource_and_reads_the_stack_values() -> None:
    (provider,) = recorded().of("pulumi:providers:gcp")
    assert json.loads(provider.inputs["defaultLabels"]) == LABELS  # providers take JSON-encoded inputs
    assert (provider.inputs["project"], provider.inputs["region"], provider.inputs["zone"]) == (
        "es-mock-project", "us-central1", "us-central1-a",
    )  # fmt: skip
    # The budget is created with the operator's user credentials: Billing Budgets needs a quota project for those.
    assert provider.inputs["billingProject"] == "es-mock-project"
    assert json.loads(provider.inputs["userProjectOverride"]) is True


def test_a_region_other_than_us_central1_is_refused() -> None:
    with pytest.raises(SettingsError, match="es-infra:region is not us-central1"):
        settings_from({**STACK_CONFIG, "region": "us-east1", "zone": "us-east1-b"}.get)


def test_exactly_the_eighteen_apis_are_enabled() -> None:
    services = recorded().of("gcp:projects/service:Service")
    assert sorted(s.inputs["service"] for s in services) == sorted(f"{api}.googleapis.com" for api in APIS)
    assert len(APIS) == 18
    assert all(s.inputs["disableOnDestroy"] is False for s in services)


def test_the_network_subnet_and_address() -> None:
    run = recorded()
    (vpc,) = run.of("gcp:compute/network:Network")
    assert (vpc.inputs["name"], vpc.inputs["autoCreateSubnetworks"]) == ("es-vpc", False)
    (subnet,) = run.of("gcp:compute/subnetwork:Subnetwork")
    assert subnet.inputs["ipCidrRange"] == "10.10.0.0/24"
    assert subnet.inputs["privateIpGoogleAccess"] is True
    assert (subnet.inputs["region"], subnet.inputs["stackType"]) == ("us-central1", "IPV4_ONLY")
    (address,) = run.of("gcp:compute/address:Address")
    assert (address.inputs["addressType"], address.inputs["ipVersion"], address.inputs["networkTier"]) == (
        "EXTERNAL", "IPV4", "STANDARD",
    )  # fmt: skip
    # No NAT, no router, no IPv6 anywhere (§9.1 "Network").
    assert not [r for r in run if r.type.startswith(("gcp:compute/router", "gcp:compute/routerNat"))]
    assert "IPV6" not in repr([r.inputs for r in run])


@pytest.mark.parametrize("key", ["project", "zone", "billingAccount", "githubRepositoryId", "operatorGithubId"])
def test_a_missing_or_malformed_stack_value_is_refused_by_name_without_the_value(key: str) -> None:
    with pytest.raises(SettingsError, match=f"es-infra:{key}"):
        settings_from({**STACK_CONFIG, key: ""}.get)
    bad = {**STACK_CONFIG, key: "europe-west1-b" if key == "zone" else "x y"}
    with pytest.raises(SettingsError, match=f"es-infra:{key}") as caught:
        settings_from(bad.get)
    assert "x y" not in str(caught.value)
