# Errors

Every error response is an RFC 9457 problem document, `application/problem+json`, with `type`, `title`, `status`,
`detail`, `instance` (the request path), `request_id` and `api_version`, plus the members listed below. `type` is
`{{ brand.problem_type_base }}<slug>`, and a slug is never renamed. `detail` never echoes a secret, document text or
query text. The set is open: handle an unknown slug by its status.

| Slug | Status | Title | Members |
|---|---|---|---|
{% for p in problems %}| `{{ p.slug }}` | {{ p.status }} | {{ p.title }} | {% for e in p.extensions|sort %}`{{ e }}`{% if not loop.last %}, {% endif %}{% endfor %} |
{% endfor %}

## Retrying {#retrying}

`retry_after` equals the `Retry-After` header. Retry the problems that carry it after that many seconds, retry
`similar-not-available` later, and retry `internal` only on a read or with an `Idempotency-Key`. Every response
carries `Episteme-Request-Id`; quote it when you report a problem.

Inside the MCP endpoint a protocol error keeps its JSON-RPC body; see [MCP setup](/docs/mcp).
