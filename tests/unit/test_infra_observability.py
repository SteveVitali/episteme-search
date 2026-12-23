"""The ``_Default`` bucket's retention and the uptime check under Pulumi mocks (Part 09 §9.11; REQ-D1-24, REQ-D1-26;
REQ-B2-29's and REQ-B2-31's "logs age out within 30 days", discharged by M4c.3a)."""

from __future__ import annotations

from es.config.brand import BRAND
from es.ops.health import HEALTH_PATH
from tests.support.infra import recorded, test_settings


def test_the_default_log_bucket_keeps_30_days_and_no_sink_sends_logs_elsewhere() -> None:
    """REQ-D1-24; REQ-B2-29 (logs age out within 30 days) and REQ-B2-31 (the request log's 30 days): the request log
    with client IP and query text lives only in `_Default`, kept 30 days, with no sink to anywhere else."""
    run = recorded()
    (bucket,) = run.of("gcp:logging/projectBucketConfig:ProjectBucketConfig")
    assert bucket.inputs["bucketId"] == "_Default" and bucket.inputs["location"] == "global"
    assert bucket.inputs["retentionDays"] == 30
    assert not [r for r in run if "Sink" in r.type or (r.type.startswith("gcp:logging/") and r is not bucket)]


def test_the_uptime_check_reads_healthz_by_the_public_name_every_minute_from_three_regions_with_ssl() -> None:
    """REQ-D1-26: `GET https://<public host>/healthz` every 60 s from 3 regions, SSL validated, `"status":"ok"`."""
    (check,) = recorded().of("gcp:monitoring/uptimeCheckConfig:UptimeCheckConfig")
    c = check.inputs
    assert c["period"] == "60s"
    assert len(set(c["selectedRegions"])) == 3
    assert c["monitoredResource"] == {"type": "uptime_url", "labels": {"project_id": test_settings().project,
                                                                       "host": BRAND.public_host}}  # fmt: skip
    http = c["httpCheck"]
    assert (http["path"], http["port"], http["useSsl"], http["validateSsl"]) == (HEALTH_PATH, 443, True, True)
    assert http.get("requestMethod", "GET") == "GET"
    assert c["contentMatchers"] == [{"content": '"status":"ok"', "matcher": "CONTAINS_STRING"}]
