"""The project budget and its topic, `es-budget-topic` (Part 09 §9.2 "The GCP budget"; Part 10 §10.5).

The amount is `config/quotas.toml`'s `gcp_budget` ($64, the expected GCP line rounded up). The capper that acts on
the topic, and its stop at 120%, are M4c.2's.
"""

from __future__ import annotations

import pulumi_gcp as gcp

from es_infra.base import Ctx

__all__ = ["THRESHOLDS", "budget"]

# Thresholds 0.5, 0.8 and 1.0 of actual spend and 1.0 of forecast.
THRESHOLDS = ((0.5, "CURRENT_SPEND"), (0.8, "CURRENT_SPEND"), (1.0, "CURRENT_SPEND"), (1.0, "FORECASTED_SPEND"))


def budget(ctx: Ctx) -> gcp.pubsub.Topic:
    s = ctx.settings
    topic = gcp.pubsub.Topic("es-budget-topic", name="es-budget-topic", project=s.project, opts=ctx.opts())
    gcp.billing.Budget(
        "es-budget",
        billing_account=s.billing_account,
        display_name="es-budget",
        budget_filter=gcp.billing.BudgetBudgetFilterArgs(
            projects=[ctx.project.number.apply(lambda number: f"projects/{number}")],  # this project only
            credit_types_treatment="INCLUDE_ALL_CREDITS",
            calendar_period="MONTH",
        ),
        amount=gcp.billing.BudgetAmountArgs(
            specified_amount=gcp.billing.BudgetAmountSpecifiedAmountArgs(
                currency_code="USD", units=str(s.gcp_budget_usd)
            )
        ),
        threshold_rules=[
            gcp.billing.BudgetThresholdRuleArgs(threshold_percent=ratio, spend_basis=basis)
            for ratio, basis in THRESHOLDS
        ],
        all_updates_rule=gcp.billing.BudgetAllUpdatesRuleArgs(
            pubsub_topic=topic.id,
            schema_version="1.0",
            disable_default_iam_recipients=False,  # the billing administrators are notified too
        ),
        opts=ctx.opts(),
    )
    return topic
