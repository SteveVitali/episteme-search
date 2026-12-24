"""The alert channel and policies A1 to A6 under Pulumi mocks (Part 09 §9.11; REQ-D1-27, REQ-C6-32, REQ-C1-29; and
REQ-D1-01's "declares §9.1 to §9.11", its §9.11 resources, found later and discharged by M4c.3b)."""

from __future__ import annotations

import dataclasses
import re
from typing import Any

import pytest
from es_infra.alerts import A2_EVENTS
from es_infra.settings import SettingsError, settings_from

from es.obs.ops_alert import EVENT
from tests.support.infra import STACK_CONFIG, Resource, recorded, run_program, test_settings

POLICY = "gcp:monitoring/alertPolicy:AlertPolicy"
CHANNEL = "gcp:monitoring/notificationChannel:NotificationChannel"
UPTIME = "gcp:monitoring/uptimeCheckConfig:UptimeCheckConfig"


def policies() -> dict[str, Resource]:
    return {r.inputs["displayName"].split()[0]: r for r in recorded().of(POLICY)}


def threshold(policy: Resource) -> dict[str, object]:
    (condition,) = policy.inputs["conditions"]
    return condition["conditionThreshold"]  # type: ignore[no-any-return]


def test_the_channel_is_the_configured_role_address_and_every_policy_notifies_it() -> None:
    (channel,) = recorded().of(CHANNEL)
    assert channel.inputs["type"] == "email"
    assert channel.inputs["labels"] == {"email_address": STACK_CONFIG["alertEmail"]}
    assert sorted(policies()) == ["A1", "A2", "A3", "A4", "A5", "A6"]
    for policy in policies().values():
        assert policy.inputs["notificationChannels"] == [channel.name]


def test_the_address_comes_only_from_the_stack_configuration() -> None:
    """I-8: no address in the program; a missing or malformed one refuses to build, naming the key only."""
    without = {k: v for k, v in STACK_CONFIG.items() if k != "alertEmail"}
    with pytest.raises(SettingsError, match="alertEmail is not set"):
        settings_from(without.get)
    with pytest.raises(SettingsError, match="alertEmail is malformed") as refused:
        settings_from({**STACK_CONFIG, "alertEmail": "not an address"}.get)
    assert "not an address" not in str(refused.value)
    from tests.support.pins import REPO_ROOT

    program = "".join(p.read_text() for p in (REPO_ROOT / "ops" / "infra").rglob("*.py"))
    assert not re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", program)  # no address literal


def test_the_mobile_app_channel_is_notified_when_configured() -> None:
    mobile = "projects/es-mock-project/notificationChannels/123"
    run = run_program(dataclasses.replace(test_settings(), alert_mobile_channel=mobile))
    for policy in run.of(POLICY):
        assert policy.inputs["notificationChannels"][1:] == [mobile]
    with pytest.raises(SettingsError, match="alertMobileChannel"):
        settings_from({**STACK_CONFIG, "alertMobileChannel": "my phone"}.get)


def test_a1_uptime_fails_from_two_regions_for_three_minutes() -> None:
    (check,) = recorded().of(UPTIME)
    t = threshold(policies()["A1"])
    assert 'metric.type="monitoring.googleapis.com/uptime_check/check_passed"' in str(t["filter"])
    assert f'metric.label.check_id="{check.name}-check"' in str(t["filter"])
    assert (t["comparison"], t["thresholdValue"], t["duration"]) == ("COMPARISON_GT", 1, "180s")
    aggregations: list[dict[str, Any]] = t["aggregations"]  # type: ignore[assignment]
    (aggregation,) = aggregations
    assert aggregation["crossSeriesReducer"] == "REDUCE_COUNT_FALSE"  # failing regions counted: more than 1


def test_a2_matches_the_three_events_and_notifies_at_most_once_in_5_minutes() -> None:
    a2 = policies()["A2"]
    (condition,) = a2.inputs["conditions"]
    assert condition["conditionMatchedLog"]["filter"] == (
        'jsonPayload.event=("ops.alert" OR "deploy.failed" OR "capper.stopped")'
    )
    assert EVENT in A2_EVENTS and a2.inputs["alertStrategy"] == {"notificationRateLimit": {"period": "300s"}}
    assert condition["conditionMatchedLog"]["labelExtractors"]["check"] == "EXTRACT(jsonPayload.check)"


@pytest.mark.parametrize(
    ("key", "metric", "comparison", "value", "duration"),
    [
        ("A3", "compute.googleapis.com/instance/cpu/utilization", "COMPARISON_GT", 0.9, "1800s"),
        ("A4", "agent.googleapis.com/memory/percent_used", "COMPARISON_GT", 90, "600s"),
        ("A5", "agent.googleapis.com/disk/percent_used", "COMPARISON_GT", 85, "0s"),  # Monitoring has no GE
        ("A6", "monitoring.googleapis.com/uptime_check/time_until_ssl_cert_expires", "COMPARISON_LT", 10, "0s"),
    ],
)
def test_a3_to_a6_conditions(key: str, metric: str, comparison: str, value: float, duration: str) -> None:
    t = threshold(policies()[key])
    assert f'metric.type="{metric}"' in str(t["filter"])
    assert (t["comparison"], t["thresholdValue"], t["duration"]) == (comparison, value, duration)


def test_every_threshold_compares_by_gt_or_lt_the_only_two_monitoring_takes() -> None:
    """Monitoring refuses COMPARISON_GE and COMPARISON_LE on a threshold condition (the first `pulumi up` was refused on
    A5's GE, HUMAN-H18; M4c.9a, ADR-082); the mocks accept either, so this test is the guard."""
    comparisons = [
        (key, c["conditionThreshold"]["comparison"])
        for key, policy in policies().items()
        for c in policy.inputs["conditions"]
        if "conditionThreshold" in c
    ]
    assert comparisons and {c for _, c in comparisons} <= {"COMPARISON_GT", "COMPARISON_LT"}, comparisons


def test_req_d1_01_the_program_declares_the_s9_11_resources() -> None:
    """REQ-D1-01 (found later; M4c.1's id): the mock program declares §9.11's uptime check, the `_Default` retention,
    the channel and A1 to A6, which M4c.3a and M4c.3b add."""
    run = recorded()
    assert len(run.of(UPTIME)) == 1
    assert [r.inputs["bucketId"] for r in run.of("gcp:logging/projectBucketConfig:ProjectBucketConfig")] == ["_Default"]
    assert len(run.of(CHANNEL)) == 1 and len(run.of(POLICY)) == 6
