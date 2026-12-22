# {{ brand.api_title }}

Search recent US news and cite documents by URL. Results carry metadata, links and AI summaries, never article text.
The corpus is US English-language news from Common Crawl's CC-NEWS over a rolling window; see
[coverage](/coverage) for what is in it and what is not.

- **Search** recent articles by keyword and meaning, filtered by source and date.
- **Summaries** and **Ask**: AI answers that cite the documents they rest on, labeled as AI output.
- **Monitors**: a saved query that delivers new matches by webhook or by polling.
- **MCP**: the same API as tools for an agent.

## Quickstart {#quickstart}

1. [Sign in with GitHub](/signin) and create an API key on your [account](/account) page.
2. Call the API with the key in the `Authorization` header:

```
curl -H "Authorization: Bearer $EPISTEME_KEY" "{{ brand.public_base_url }}/v1/search?q=wildfire"
```

3. Read the [quickstart](/docs/quickstart), the [API reference](/docs/reference) and the [quotas](/docs/quotas).

The service is free, as is, with no service level. Statements in AI output should not be relied on without checking
their accuracy ([AI output](/docs/ai-output)).
