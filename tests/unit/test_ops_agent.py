"""The Ops Agent configuration (Part 09 §9.11 "Metrics"; REQ-D1-25; M4c.1 AC-6): of the agent's Linux host
metrics, only memory, disk usage and swap leave the VM. Logs (§9.11 "Path"; REQ-D1-24; M4c.3a): journald alone, its
JSON lines parsed, nothing else shipped."""

from __future__ import annotations

import fnmatch

import yaml

from tests.support.pins import REPO_ROOT

CONFIG = REPO_ROOT / "ops" / "vm" / "ops-agent" / "config.yaml"
P = "agent.googleapis.com/"
# The agent's documented Linux host metrics (Ops Agent metrics list: hostmetrics and agent self-metrics).
CATALOG = [
    *(P + m for m in ("memory/bytes_used", "memory/percent_used", "swap/bytes_used", "swap/percent_used", "swap/io",
                      "disk/bytes_used", "disk/percent_used")),
    *(P + "cpu/" + m for m in ("load_1m", "load_5m", "load_15m", "usage_time", "utilization")),
    *(P + "disk/" + m for m in ("io_time", "merged_operations", "operation_count", "operation_time",
                                "pending_operations", "read_bytes_count", "weighted_io_time", "write_bytes_count")),
    *(P + m for m in ("interface/errors", "interface/packets", "interface/traffic", "network/tcp_connections",
                      "processes/count_by_state", "processes/cpu_time", "processes/disk/read_bytes_count",
                      "processes/fork_count", "processes/rss_usage", "processes/vm_usage",
                      "agent/api_request_count", "agent/memory_usage", "agent/uptime", "agent/monitoring/point_count")),
]  # fmt: skip
KEPT = {P + "memory/", P + "swap/", P + "disk/bytes_used", P + "disk/percent_used"}


def test_only_memory_disk_usage_and_swap_are_sent() -> None:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    metrics = config["metrics"]
    assert metrics["receivers"] == {"hostmetrics": {"type": "hostmetrics", "collection_interval": "60s"}}
    flt = metrics["processors"]["metrics_filter"]
    assert flt["type"] == "exclude_metrics"
    patterns = flt["metrics_pattern"]
    assert all(p.startswith(P) and ("*" not in p or p.endswith("/*")) for p in patterns)  # the agent's pattern form
    assert metrics["service"]["pipelines"] == {
        "default_pipeline": {"receivers": ["hostmetrics"], "processors": ["metrics_filter"]}
    }
    sent = [m for m in CATALOG if not any(fnmatch.fnmatchcase(m, p) for p in patterns)]
    assert sent and all(m.startswith(tuple(KEPT)) for m in sent)
    assert {m for m in CATALOG if m.startswith(tuple(KEPT))} == set(sent)
    for excluded in ("processes/*", "interface/*", "network/*", "cpu/*"):
        assert P + excluded in patterns
    assert set(config) == {"logging", "metrics"}


def test_logs_are_journald_alone_with_json_lines_parsed() -> None:
    logging = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["logging"]
    assert logging["receivers"] == {"journald": {"type": "systemd_journald"}}  # no syslog, no file tails
    assert logging["processors"]["parse_message"] == {"type": "parse_json", "field": "MESSAGE"}
    assert logging["processors"]["drop_debug"] == {"type": "exclude_logs", "match_any": ['jsonPayload.PRIORITY = "7"']}
    assert logging["service"]["pipelines"] == {
        "default_pipeline": {"receivers": []},  # the agent's built-in syslog pipeline, emptied
        "journald_pipeline": {"receivers": ["journald"], "processors": ["drop_debug", "parse_message"]},
    }
