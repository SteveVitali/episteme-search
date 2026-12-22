"""The three GCP firewall rules of Part 09 §9.4 under Pulumi mocks (REQ-D1-06; M4c.1 AC-1)."""

from __future__ import annotations

import ipaddress

from es_infra.network import INCIDENT_PLACEHOLDER

from tests.support.infra import recorded


def _rules() -> dict[str, dict[str, object]]:
    return {r.name: r.inputs for r in recorded().of("gcp:compute/firewall:Firewall")}


def test_exactly_three_ingress_rules_on_the_vm_tag_in_es_vpc() -> None:
    rules = _rules()
    assert set(rules) == {"es-allow-web", "es-allow-iap-22", "es-deny-incident"}
    for rule in rules.values():
        assert (rule["network"], rule["direction"], rule["targetTags"]) == ("es-vpc-id", "INGRESS", ["es-vm"])
        assert "logConfig" not in rule  # rule logging off


def test_sources_ports_and_priorities() -> None:
    rules = _rules()
    assert rules["es-allow-web"]["priority"] == 1000
    assert rules["es-allow-web"]["sourceRanges"] == ["0.0.0.0/0"]
    assert rules["es-allow-web"]["allows"] == [{"protocol": "tcp", "ports": ["443", "80"]}]
    assert rules["es-allow-iap-22"]["priority"] == 1000
    assert rules["es-allow-iap-22"]["sourceRanges"] == ["35.235.240.0/20"]
    assert rules["es-allow-iap-22"]["allows"] == [{"protocol": "tcp", "ports": ["22"]}]
    # udp 443 stays closed: no rule names udp at all.
    assert "udp" not in repr(rules)


def test_the_incident_rule_is_a_disabled_deny_at_500_that_blocks_no_one_while_empty() -> None:
    rule = _rules()["es-deny-incident"]
    assert rule["priority"] == 500
    assert rule["denies"] == [{"protocol": "tcp", "ports": ["443", "80"]}]
    assert rule["disabled"] is True
    assert rule["sourceRanges"] == [INCIDENT_PLACEHOLDER]
    # TEST-NET-1: reserved for documentation, never a client (RFC 5737); never 0.0.0.0/0.
    assert ipaddress.IPv4Network(INCIDENT_PLACEHOLDER).subnet_of(ipaddress.IPv4Network("192.0.2.0/24"))
    assert "allows" not in rule
