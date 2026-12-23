"""The retention lint (REQ-B1-45; Part 02 §2.12, Part 09 §9.11 "Path"; M4c.3a deliverable 4).

The request line, with the client IP and, on search and Ask, query text, is kept at most 30 days anywhere. Its one
path: the containers' journald driver (every service, ``tests/unit/test_compose.py``) → journald on the VM, at most
7 days → the Ops Agent, journald alone (``tests/unit/test_ops_agent.py``) → ``_Default``, 30 days, no sink
(``tests/unit/test_infra_observability.py``). This file reads each limit back and checks the chain's longest hold.
REQ-B2-31's TTL test of the request log and REQ-B2-29's "logs age out within 30 days" (D-M1.7a-3, D-M4b.2-2).
"""

from __future__ import annotations

import re
from datetime import timedelta

import yaml

from tests.support.infra import recorded
from tests.support.pins import REPO_ROOT

LIMIT = timedelta(days=30)  # §2.12: request log, 30 days (Q-28)
UNIT = {"s": 1, "min": 60, "h": 3600, "day": 86400, "week": 604800}


def journald() -> dict[str, str]:
    text = (REPO_ROOT / "ops" / "vm" / "journald" / "es.conf").read_text()
    return dict(re.findall(r"^(\w+)=(\S+)$", text, re.M))


def test_no_store_on_the_request_lines_path_keeps_it_past_30_days() -> None:
    conf = journald()
    amount, unit = re.fullmatch(r"(\d+)(\w+)", conf["MaxRetentionSec"]).groups()  # type: ignore[union-attr]
    on_host = timedelta(seconds=int(amount) * UNIT[unit])
    assert on_host == timedelta(days=7) and conf["SystemMaxUse"] == "2G"  # §9.11: 2 GB or 7 days
    assert conf["Storage"] == "persistent"
    (bucket,) = recorded().of("gcp:logging/projectBucketConfig:ProjectBucketConfig")
    in_logging = timedelta(days=bucket.inputs["retentionDays"])
    assert in_logging == LIMIT
    # The agent ships journald and nothing else, so the bucket is the only store after the host.
    agent = yaml.safe_load((REPO_ROOT / "ops" / "vm" / "ops-agent" / "config.yaml").read_text())["logging"]
    assert [p["receivers"] for p in agent["service"]["pipelines"].values() if p["receivers"]] == [["journald"]]
    assert max(on_host, in_logging) <= LIMIT
