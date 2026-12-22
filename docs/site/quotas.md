# Quotas

The quotas of a free account. Daily quotas reset at 00:00 UTC; every metered response carries the
`Episteme-Quota` header, and `GET /v1/usage` reports what is left. These values come from the service's configuration
and may change; changes are announced in the [changelog](/changelog).

| Quota | Limit |
|---|---|
| Searches a day | {{ plan.search_daily }} |
| Document reads a day | {{ plan.read_daily }} |
| Summaries a day | {{ plan.summary_daily }} |
| Questions (Ask) a day | {{ plan.ask_daily }} |
| Reranked searches a day (beyond it, results come in fused order) | {{ plan.rerank_daily }} |
| Requests a minute | {{ plan.rate_minute }}, bursts of {{ plan.rate_burst }} |
| Questions at once | {{ plan.ask_concurrent }} |
| Summaries at once | {{ plan.summary_concurrent }} |
| Active monitors | {{ plan.monitors_active }} |
| Monitors in all states | {{ plan.monitors_per_account }} |
| Matches a monitor delivers a day | {{ plan.monitor_matches_daily }} |
| Active keys | {{ plan.keys_active }} |
| Keys made or rotated a day | {{ plan.key_mint_daily }} |

A spent daily quota answers 429 `quota-exceeded` with `retry_after` and `quota_reset`; too many requests at once or
in a minute answer 429 `rate-limited`. See [errors](/docs/errors).
