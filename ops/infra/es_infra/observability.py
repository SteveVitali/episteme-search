"""The log bucket's retention and the uptime check (Part 09 §9.11; REQ-D1-24, REQ-D1-26, REQ-B1-45; M4c.3a).

- ``_Default`` keeps 30 days (Q-28): the request log, with client IP and query text, ages out with it (REQ-B2-29,
  REQ-B2-31). The bucket exists in every project; the program adopts its configuration (it never deletes it). No sink
  is declared: the project's own ``_Default`` and ``_Required`` routes are the only ones, so nothing goes elsewhere.
- The uptime check: ``GET https://<public host>/healthz`` every 60 s from 3 regions, with SSL validation, expecting
  ``"status":"ok"``. If validation cannot follow Let's Encrypt's chain (16_F1 F8), §9.11 turns it off and
  ``cert-days-left`` with probe check 2 carries it: that is a change here, by the operator's ruling.
"""

from __future__ import annotations

import pulumi_gcp as gcp

from es.config.brand import BRAND
from es_infra.base import Ctx

__all__ = ["HEALTH_PATH", "LOG_RETENTION_DAYS", "UPTIME_REGIONS", "observability"]

LOG_RETENTION_DAYS = 30
HEALTH_PATH = "/healthz"  # es.ops.health.HEALTH_PATH (the mock test compares them)
# Three checker regions, the ones nearest us-central1 (A1 alerts when at least 2 fail for 3 min, M4c.3b).
UPTIME_REGIONS = ("USA_IOWA", "USA_OREGON", "USA_VIRGINIA")


def observability(ctx: Ctx) -> gcp.monitoring.UptimeCheckConfig:
    s = ctx.settings
    gcp.logging.ProjectBucketConfig(
        "es-logs-default", project=s.project, location="global", bucket_id="_Default",
        retention_days=LOG_RETENTION_DAYS, opts=ctx.opts(),
    )  # fmt: skip
    return gcp.monitoring.UptimeCheckConfig(
        "es-healthz",
        project=s.project,
        display_name="es /healthz",
        period="60s",
        timeout="10s",
        selected_regions=list(UPTIME_REGIONS),
        monitored_resource=gcp.monitoring.UptimeCheckConfigMonitoredResourceArgs(
            type="uptime_url", labels={"project_id": s.project, "host": BRAND.public_host}
        ),
        http_check=gcp.monitoring.UptimeCheckConfigHttpCheckArgs(
            path=HEALTH_PATH, port=443, use_ssl=True, validate_ssl=True, request_method="GET"
        ),
        content_matchers=[
            gcp.monitoring.UptimeCheckConfigContentMatcherArgs(content='"status":"ok"', matcher="CONTAINS_STRING")
        ],
        opts=ctx.opts(),
    )
