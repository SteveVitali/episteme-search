# Quickstart

Every call goes to `{{ brand.public_base_url }}/v1` over HTTPS with an API key. Create a key on your
[account](/account) page after you [sign in with GitHub](/signin); the key is shown once.

## Search {#search}

```
curl -H "Authorization: Bearer $EPISTEME_KEY" "{{ brand.public_base_url }}/v1/search?q=%22city+council%22+budget"
```

A first page ranks once and keeps at most 100 results for 30 minutes; follow `page_info.end_cursor` with `after` for
the next page. `"quoted phrases"` and `-exclusions` apply to the keyword leg; `sources` and `exclude_sources` take
source ids or domains; `published_after` and `published_before` bound the date.

## Read a document {#document}

`GET /v1/documents/{document_id}` returns a document's metadata, link and rights, never its text. Cite it by its URL.

## Summarize and ask {#ai}

`POST /v1/documents/{document_id}/summary` returns an AI summary, and `POST /v1/ask` answers a question from the
corpus with citations (as JSON, or as a stream with `Accept: text/event-stream`). Both are labeled as AI output; see
[AI output](/docs/ai-output).

## Envelopes and notices {#envelopes}

A single object comes as `{ "data", "read_model_watermark", "freshness", "notices" }` and a list as a connection
with `edges` and `page_info`. `notices` is always present: a notice never changes the status code, and each code
appears at most once. Notices about your account come on every successful response:

| Code | Sent when |
|---|---|
| `credential-rotating` | the key was rotated and is in its 7-day grace; `details` names its end and the successor's prefix |
| `credential-expiring` | the key expires within 7 days |
| `terms-update` | new Terms of Service are announced and you have not accepted them; `details` names the version, its date and its URL |
| `service-notice` | the operator's broadcast |

Errors are problem documents; see [errors](/docs/errors). Pin a dated API version with the `Episteme-Api-Version`
header (the current one is `{{ api_version }}`); versions are additive.
