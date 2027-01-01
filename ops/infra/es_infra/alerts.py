"""The alert channel and policies A1 to A10 (Part 09 §9.11; REQ-D1-27, REQ-C6-32, REQ-C1-29; M4c.3b, ADR-075; M4c.7y,
ADR-096).

The channel is e-mail to the role address of HUMAN-H12 (Q-47), from the stack configuration (``es-infra:alertEmail``),
never the repository (I-8); ``es-infra:alertMobileChannel``, when set, names the Cloud Monitoring app's channel the
operator registered from the app, and every policy notifies it too. Each policy notifies every channel.

====  ==========================================================================================================
A1    the uptime check (``es-healthz``) failing from at least 2 regions for 3 min
A2    a log match on ``ops.alert`` for any check not routed to A8 to A10; at most one notification per 5 min
A3    CPU above 90% for 30 min (the hypervisor's metric: the Ops Agent sends no CPU series, §9.11 "Metrics")
A4    memory above 90% for 10 min (the Ops Agent's ``memory/percent_used``)
A5    any disk at 85% or more (the Ops Agent's ``disk/percent_used``; the backstop if the ops check stalls)
A6    ``uptime_check/time_until_ssl_cert_expires`` under 10 days
A7    a log match on ``deploy.failed`` or ``capper.stopped``
A8    a log match on ``ops.alert`` for ``ccnews_stalled`` (the feed)
A9    a log match on ``ops.alert`` for the data and backup checks
A10   a log match on ``ops.alert`` for the renewals
====  ==========================================================================================================

Cloud Monitoring allows each log-match policy 20 alerts and 20 notifications a day, so the log matches are split by
``ROUTES`` (Q-117): one check's lines can no longer spend another group's allowance. A7 to A10 are A2's kind (the
label extractors, the 5-minute limit); any check id not named in ``ROUTES`` falls to A2, so none goes unmatched.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_gcp as gcp

from es_infra.base import Ctx

__all__ = ["A2_EVENTS", "A2_LABELS", "LOG_FILTERS", "ROUTES", "alerts"]

A2_EVENTS = ("ops.alert", "deploy.failed", "capper.stopped")  # es.obs.ops_alert.EVENT; M4c.4b; ops/capper
A2_LABELS = {name: f"EXTRACT(jsonPayload.{name})" for name in ("event", "check", "half")}
# The ops.alert checks with a policy of their own (Q-117; ADR-096); every other check is A2's.
ROUTES: dict[str, tuple[str, tuple[str, ...]]] = {
    "A8": ("the feed", ("ccnews_stalled",)),
    "A9": ("data and backups", ("data-disk", "boot-disk", "hot-set", "hot-set-ticket", "snapshot-age", "snapshot-old",
                                "disk-detached", "userstate-age", "safety-record-unsaved", "disks-unreadable",
                                "snapshots-unreadable", "userstate-unreadable")),
    "A10": ("renewals", ("cert-days-left", "cert-unreadable", "domain-registration", "dmca-designation")),
}  # fmt: skip


def _any(field: str, values: Sequence[str]) -> str:
    return f"jsonPayload.{field}=(" + " OR ".join(f'"{v}"' for v in values) + ")"


_ALERT = f'jsonPayload.event="{A2_EVENTS[0]}"'
_ROUTED = [check for _, checks in ROUTES.values() for check in checks]
LOG_FILTERS: dict[
    str, tuple[str, str]
] = {  # key: (name, filter); disjoint, and together they match every A2_EVENTS line
    "A2": ("log match", f"{_ALERT} AND NOT {_any('check', _ROUTED)}"),  # its name kept: the same resource, updated
    "A7": ("deploy and capper", _any("event", A2_EVENTS[1:])),
    **{key: (name, f"{_ALERT} AND {_any('check', checks)}") for key, (name, checks) in ROUTES.items()},
}
_CONDITIONS = {"A2": "ops.alert, any other check", "A7": "deploy.failed or capper.stopped"} | {
    key: f"ops.alert, {name}" for key, (name, _) in ROUTES.items()
}
_VM = 'resource.type="gce_instance" AND metadata.system_labels.name="es-vm"'
_Policy = gcp.monitoring.AlertPolicyConditionArgs
_Threshold = gcp.monitoring.AlertPolicyConditionConditionThresholdArgs
_Aggregation = gcp.monitoring.AlertPolicyConditionConditionThresholdAggregationArgs


def _threshold(
    name: str,
    metric_filter: pulumi.Input[str],
    value: float,
    duration: str,
    *,
    comparison: str = "COMPARISON_GT",
    aligner: str = "ALIGN_MEAN",
) -> _Policy:
    return _Policy(
        display_name=name,
        condition_threshold=_Threshold(
            filter=metric_filter,
            comparison=comparison,
            threshold_value=value,
            duration=duration,
            aggregations=[_Aggregation(alignment_period="60s", per_series_aligner=aligner)],
        ),
    )


def alerts(ctx: Ctx, uptime: gcp.monitoring.UptimeCheckConfig) -> list[gcp.monitoring.AlertPolicy]:
    s = ctx.settings
    email = gcp.monitoring.NotificationChannel(
        "es-alert-email",
        project=s.project,
        display_name="es alerts (role address)",
        type="email",
        labels={"email_address": s.alert_email},
        opts=ctx.opts(),
    )
    channels: Sequence[pulumi.Input[str]] = [email.name, *([s.alert_mobile_channel] if s.alert_mobile_channel else [])]
    check = uptime.uptime_check_id
    uptime_metric = 'resource.type="uptime_url" AND metric.type="monitoring.googleapis.com/uptime_check/{}"'

    def policy(
        key: str,
        name: str,
        conditions: list[_Policy],
        strategy: gcp.monitoring.AlertPolicyAlertStrategyArgs | None = None,
    ) -> gcp.monitoring.AlertPolicy:
        return gcp.monitoring.AlertPolicy(
            f"es-alert-{key.lower()}",
            project=s.project,
            display_name=f"{key} {name}",
            combiner="OR",
            conditions=conditions,
            notification_channels=channels,
            alert_strategy=strategy,
            opts=ctx.opts(),
        )

    a1 = _Policy(
        display_name="uptime fails from 2 regions",
        condition_threshold=_Threshold(
            filter=check.apply(lambda c: uptime_metric.format("check_passed") + f' AND metric.label.check_id="{c}"'),
            comparison="COMPARISON_GT",
            threshold_value=1,
            duration="180s",
            aggregations=[
                _Aggregation(
                    alignment_period="60s",
                    per_series_aligner="ALIGN_NEXT_OLDER",
                    cross_series_reducer="REDUCE_COUNT_FALSE",
                    group_by_fields=["resource.label.host"],
                )
            ],
        ),
    )
    log_matches = [
        policy(
            key,
            name,
            [
                _Policy(
                    display_name=_CONDITIONS[key],
                    condition_matched_log=gcp.monitoring.AlertPolicyConditionConditionMatchedLogArgs(
                        filter=log_filter,
                        label_extractors=A2_LABELS,  # the incident and its email name the check and its half
                    ),
                )
            ],
            gcp.monitoring.AlertPolicyAlertStrategyArgs(
                notification_rate_limit=gcp.monitoring.AlertPolicyAlertStrategyNotificationRateLimitArgs(period="300s")
            ),
        )
        for key, (name, log_filter) in LOG_FILTERS.items()
    ]
    a6_filter = check.apply(
        lambda c: uptime_metric.format("time_until_ssl_cert_expires") + f' AND metric.label.check_id="{c}"'
    )
    return [
        policy("A1", "uptime", [a1]),
        *log_matches[:1],
        policy(
            "A3",
            "CPU",
            [
                _threshold(
                    "CPU > 90% for 30 min",
                    f'{_VM} AND metric.type="compute.googleapis.com/instance/cpu/utilization"',
                    0.9,
                    "1800s",
                )
            ],
        ),
        policy(
            "A4",
            "memory",
            [
                _threshold(
                    "memory > 90% for 10 min",
                    f'{_VM} AND metric.type="agent.googleapis.com/memory/percent_used" AND metric.label.state="used"',
                    90,
                    "600s",
                )
            ],
        ),
        policy(
            "A5",
            "disk",
            [
                _threshold(
                    "disk >= 85%",
                    f'{_VM} AND metric.type="agent.googleapis.com/disk/percent_used" AND metric.label.state="used"',
                    85,
                    "0s",
                    # Not GE: Monitoring's threshold conditions take only COMPARISON_GT and COMPARISON_LT (the first
                    # `pulumi up` was refused on GE, HUMAN-H18; M4c.9a, ADR-082, D-M4c.9a-1).
                    comparison="COMPARISON_GT",
                )
            ],
        ),
        policy(
            "A6",
            "certificate",
            [
                _threshold(
                    "certificate < 10 days",
                    a6_filter,
                    10,
                    "0s",
                    comparison="COMPARISON_LT",
                    aligner="ALIGN_NEXT_OLDER",
                )
            ],
        ),
        *log_matches[1:],
    ]
