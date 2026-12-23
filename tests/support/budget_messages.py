"""Sample GCP budget notifications (spec Part 11 §11.4.5 "Clock; GCP": sample budget messages; Part 09 §9.2).

A notification is base64 JSON in a Pub/Sub CloudEvent's ``message.data``, with ``costAmount``, ``budgetAmount`` and
``costIntervalStart``; ``alertThresholdExceeded`` and ``forecastThresholdExceeded`` appear only once crossed. March's
start, ``2027-03-01T08:00:00Z``, follows Google's example of an interval eight hours into the UTC month (the page names
no time zone). Amounts and instants are synthetic; the budget is ``[budgets] gcp_budget`` and the stop ratio
``capper_stop_ratio``.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from es_capper.core import Target

from es.config.quotas import load_quotas

__all__ = ["BUDGET", "MARCH", "NOW", "STOP", "TARGET", "message"]

_BUDGETS = load_quotas().budgets
BUDGET = Decimal(str(_BUDGETS["gcp_budget"]))  # $64
STOP = Decimal(str(_BUDGETS["capper_stop_ratio"]))  # 1.2
TARGET = Target("es-mock-project", "us-central1-a", "es-vm", "es-mock-project-es-control", STOP)
NOW = datetime(2027, 3, 14, 9, 30, tzinfo=UTC)
MARCH = "2027-03-01T08:00:00Z"


def message(cost: Decimal | float, *, start: str = MARCH, budget: Decimal = BUDGET, **extra: Any) -> dict[str, Any]:
    body = {
        "budgetDisplayName": "es-budget", "costAmount": float(cost), "costIntervalStart": start,
        "budgetAmount": float(budget), "budgetAmountType": "SPECIFIED_AMOUNT", "currencyCode": "USD", **extra,
    }  # fmt: skip
    data = base64.b64encode(json.dumps(body).encode()).decode()
    return {"message": {"data": data, "attributes": {"schemaVersion": "1.0"}, "messageId": "1"}, "subscription": "s"}
