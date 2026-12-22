"""The project budget and `es-budget-topic` under Pulumi mocks (Part 09 §9.2; Part 10 §10.5; REQ-D1-02, the budget
amount of REQ-D2-06 and REQ-F3-07)."""

from __future__ import annotations

from es.config.quotas import load_quotas
from tests.support.infra import PROJECT_NUMBER, recorded


def test_the_budget_amount_scope_credits_thresholds_and_topic() -> None:
    run = recorded()
    (topic,) = run.of("gcp:pubsub/topic:Topic")
    assert topic.inputs["name"] == "es-budget-topic"
    (budget,) = run.of("gcp:billing/budget:Budget")
    b = budget.inputs
    assert b["amount"] == {"specifiedAmount": {"currencyCode": "USD", "units": "64"}}
    assert int(b["amount"]["specifiedAmount"]["units"]) == load_quotas().budgets["gcp_budget"] == 64
    assert b["budgetFilter"]["projects"] == [f"projects/{PROJECT_NUMBER}"]  # this project only
    assert b["budgetFilter"]["creditTypesTreatment"] == "INCLUDE_ALL_CREDITS"
    assert sorted((t["thresholdPercent"], t["spendBasis"]) for t in b["thresholdRules"]) == [
        (0.5, "CURRENT_SPEND"), (0.8, "CURRENT_SPEND"), (1.0, "CURRENT_SPEND"), (1.0, "FORECASTED_SPEND"),
    ]  # fmt: skip
    assert b["allUpdatesRule"]["pubsubTopic"] == "es-budget-topic-id"
    assert b["allUpdatesRule"]["disableDefaultIamRecipients"] is False  # the billing administrators too
    assert b["billingAccount"] == "000000-AAAAAA-000000"
