"""The alert channel and policies A1 to A10 under Pulumi mocks (Part 09 §9.11; REQ-D1-27, REQ-C6-32, REQ-C1-29; and
REQ-D1-01's "declares §9.1 to §9.11", its §9.11 resources, found later and discharged by M4c.3b). A2 and A7 to A10 are
the log matches split by check (Q-117; M4c.7y, ADR-096)."""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

import pytest
from es_host import ops_check as host_check
from es_infra.alerts import A2_EVENTS, A2_LABELS
from es_infra.settings import SettingsError, settings_from

from es.ingest.freshness import STALL_EVENT
from es.ingest.write import UNSUPPRESSED_EVENT
from es.obs.ops_alert import EVENT, alert_line, check_of
from es.ops.ops_check import BUDGET_LINES
from es.shell import metering, safety
from es.shell.admission import USAGE_WRITE_FAILED
from es.shell.client_ip import CLIENT_IP_LOST
from es.worker import removal, retention
from tests.support.infra import STACK_CONFIG, Resource, recorded, run_program, test_settings
from tests.support.pins import REPO_ROOT
from tests.unit.test_ops_alert import matching_policies

POLICY = "gcp:monitoring/alertPolicy:AlertPolicy"
CHANNEL = "gcp:monitoring/notificationChannel:NotificationChannel"
UPTIME = "gcp:monitoring/uptimeCheckConfig:UptimeCheckConfig"
KEYS = ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10"]
LOG_MATCHES = ["A2", "A7", "A8", "A9", "A10"]


def policies() -> dict[str, Resource]:
    return {r.inputs["displayName"].split()[0]: r for r in recorded().of(POLICY)}


def threshold(policy: Resource) -> dict[str, object]:
    (condition,) = policy.inputs["conditions"]
    return condition["conditionThreshold"]  # type: ignore[no-any-return]


def test_the_channel_is_the_configured_role_address_and_every_policy_notifies_it() -> None:
    (channel,) = recorded().of(CHANNEL)
    assert channel.inputs["type"] == "email"
    assert channel.inputs["labels"] == {"email_address": STACK_CONFIG["alertEmail"]}
    assert sorted(policies(), key=KEYS.index) == KEYS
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


def log_filters() -> dict[str, str]:
    """Each log-match policy's filter as the program rendered it (the mock's recorded input)."""
    found = {}
    for key, policy in policies().items():
        conditions = [c["conditionMatchedLog"] for c in policy.inputs["conditions"] if "conditionMatchedLog" in c]
        if conditions:
            (condition,) = conditions
            found[key] = condition["filter"]
    return found


def check_inventory() -> dict[str, str]:
    """Every check id the code can write in an ``ops.alert`` line, with where it comes from: the ``Breach("…")``,
    ``"ALERT …"`` and ``alert_line("…")`` literals and the named constants under es/ and the host's library, and the ids
    composed at run time, listed here by hand, each with its source line."""
    found: dict[str, str] = {}
    literal = re.compile(r'Breach\("([^"]+)"|"(ALERT (?!%)[^"]+)"|alert_line\("([^"]+)"')  # not "ALERT %s…"
    for root in (REPO_ROOT / "es", REPO_ROOT / "ops" / "vm" / "lib" / "es_host"):
        for path in root.rglob("*.py"):
            if path.name == "ops_alert.py":
                continue
            for match in literal.finditer(path.read_text()):
                breach, message, line = match.groups()
                check = breach or line or check_of(message)
                assert check, (path.name, match.group(0))
                found[check] = path.name
    constants = [STALL_EVENT, UNSUPPRESSED_EVENT, USAGE_WRITE_FAILED, CLIENT_IP_LOST, removal.OVERDUE_EVENT,
                 removal.DRIFT_EVENT, retention.NO_WINDOW_EVENT, retention.OVERDUE_EVENT, metering.DRIFT_EVENT,
                 safety.ALERT]  # fmt: skip
    found |= {check: "a named constant" for check in constants}
    found |= {check: "ops/vm/lib/es_host/ops_check.py HostCheck.disks" for check in ("data-disk", "boot-disk")}
    found |= {check: "es/ops/ops_check.py OpsCheck.hot_set" for check in ("hot-set", "hot-set-ticket")}
    found |= {check: "es/ops/ops_check.py OpsCheck.renewals" for check in ("dmca-designation", "domain-registration")}
    found |= {f"{budget}-{pct}": "es/ops/ops_check.py OpsCheck.budgets" for budget, pcts in BUDGET_LINES.items()
              for pct in pcts}  # fmt: skip
    # OpsCheck.stop_rates: max_tokens-<feature>, over anthropic's features (0001's spend_feature: summary, ask).
    found |= {f"max_tokens-{feature}": "es/ops/ops_check.py OpsCheck.stop_rates" for feature in ("summary", "ask")}
    host = (REPO_ROOT / "ops" / "vm" / "lib" / "es_host" / "ops_check.py").read_text()
    rows = re.findall(r"self\.(\w+)", re.search(r"rows = \(([^)]*)\)", host).group(1))  # type: ignore[union-attr]
    assert rows == ["disks", "snapshots", "userstate", "control_file", "fivexx", "health", "cert", "edge"]
    assert all(callable(getattr(host_check.HostCheck, row)) for row in rows)
    found |= {f"{row}-unreadable": "ops/vm/lib/es_host/ops_check.py HostCheck.run" for row in rows}
    return found


def test_every_check_the_code_can_write_is_matched_by_exactly_one_log_match_policy() -> None:
    """Q-117: one check's lines cannot spend another group's daily allowance, and no check goes unmatched."""
    filters = log_filters()
    assert sorted(filters, key=KEYS.index) == LOG_MATCHES
    inventory = check_inventory()
    assert len(inventory) >= 60, sorted(inventory)  # the scan sees the code
    routed: dict[str, list[str]] = {}
    for check, where in sorted(inventory.items()):
        matched = matching_policies(alert_line(check, "worker"), filters)
        assert len(matched) == 1, (check, where, matched)
        routed.setdefault(matched[0], []).append(check)
    assert matching_policies(alert_line("a-check-added-later", "api"), filters) == ["A2"]  # nothing goes unmatched
    assert routed["A8"] == [STALL_EVENT]
    assert "cert-days-left" in routed["A10"] and "snapshot-age" in routed["A9"] and "jobs-failed" in routed["A2"]
    assert inventory["anthropic-key-refused"] == "key_check.py" and "anthropic-key-refused" in routed["A2"]  # Q-120
    # Every id A8 to A10 name is one the code writes, so a typo cannot route nothing.
    for key in ("A8", "A9", "A10"):
        named = re.findall(r'"([^"]+)"', filters[key].split(" AND ", 1)[1])
        assert named and set(named) <= set(inventory), (key, set(named) - set(inventory))
        assert sorted(named) == sorted(routed[key])


def test_a_deploy_failure_or_a_capper_stop_is_matched_by_a7_alone() -> None:
    filters = log_filters()
    for event in A2_EVENTS[1:]:
        for body in ({"event": event}, {"event": event, "check": "alert-test", "half": "test"}):
            assert matching_policies(json.dumps(body), filters) == ["A7"], body
    assert A2_EVENTS[0] == EVENT and matching_policies(json.dumps({"event": "ops.metrics"}), filters) == []


def test_the_log_matches_keep_a2s_labels_and_its_5_minute_limit() -> None:
    for key in LOG_MATCHES:
        policy = policies()[key]
        (condition,) = policy.inputs["conditions"]
        assert condition["conditionMatchedLog"]["labelExtractors"] == A2_LABELS, key
        assert condition["conditionMatchedLog"]["labelExtractors"]["check"] == "EXTRACT(jsonPayload.check)"
        assert policy.inputs["alertStrategy"] == {"notificationRateLimit": {"period": "300s"}}, key
    a2 = [r for r in recorded().of(POLICY) if r.inputs["displayName"] == "A2 log match"]
    assert [r.name for r in a2] == ["es-alert-a2"]  # the same resource and name: updated in place, not replaced
    assert {key: "alertStrategy" in policies()[key].inputs for key in ("A1", "A3", "A4", "A5", "A6")} == dict.fromkeys(
        ("A1", "A3", "A4", "A5", "A6"), False
    )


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
    the channel and A1 to A10, which M4c.3a, M4c.3b and M4c.7y add."""
    run = recorded()
    assert len(run.of(UPTIME)) == 1
    assert [r.inputs["bucketId"] for r in run.of("gcp:logging/projectBucketConfig:ProjectBucketConfig")] == ["_Default"]
    assert len(run.of(CHANNEL)) == 1 and len(run.of(POLICY)) == 10
