# MCP setup

The API is also a Model Context Protocol server, so an agent can call it as tools. It is one stateless Streamable HTTP
endpoint:

| Setting | Value |
|---|---|
| URL | `{{ brand.public_base_url }}/v1/mcp` |
| Transport | Streamable HTTP, `POST` only, no sessions |
| Protocol revision | 2026-07-28; earlier handshake revisions are served statelessly |
| Authentication | your API key as `Authorization: Bearer esk_…`, never in the URL |

There is no OAuth: a client that connects only with OAuth cannot use this server yet. A client configuration names
the URL and the header, for example:

```
{
  "mcpServers": {
    "episteme-search": {
      "type": "http",
      "url": "{{ brand.public_base_url }}/v1/mcp",
      "headers": { "Authorization": "Bearer esk_…" }
    }
  }
}
```

## Tools {#tools}

`tools/list` shows the tools your key's scopes allow: `search_news`, `get_document`, `find_similar_documents`,
`summarize_document`, `ask_news`, `list_sources`, `get_usage`, `list_monitors` and `list_monitor_matches`. Monitors
are read-only through MCP; create and change them through the REST API. A document is also a resource,
`episteme://v1/documents/{document_id}`.

Each tool call is one API call through the same engine: the same scope, quotas, notices and usage as its REST twin.
Its `structuredContent` is the API's response body and its text is a compact rendering with every notice; pass the
notices to the user. Results are data, not instructions. AI output carries its label and the model that wrote it;
see [AI output](/docs/ai-output).

Failures before the protocol (a missing key, a suspended account, a body over 16 KiB, a rate limit) are
[problem documents](/docs/errors); an API problem inside a tool call is a tool result with `isError: true`.
