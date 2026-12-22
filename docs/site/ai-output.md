# AI output

Summaries (`POST /v1/documents/{document_id}/summary`) and Answers (`POST /v1/ask`) are written by a language model
from the cited documents' metadata and stored text. **Statements in AI output should not be relied on without
checking their accuracy**: read the cited sources before you repeat a claim.

## Labels {#labels}

Every summary and Answer carries a machine-readable label:

| Field | Meaning |
|---|---|
| `ai_generated` | `true` when a model wrote the text. An Ask turn that called no model (a refusal) has `false` |
| `model` | the id of the model that served it, or `null` when no model was called |
| `provenance` | how the text was derived and from which sources |

See the [Summary](/docs/reference#schema-Summary) and [AskData](/docs/reference#schema-AskData) schemas, and
[SummaryProvenance](/docs/reference#schema-SummaryProvenance), in the reference. MCP tool results carry the same label
in their text.

## What AI output does {#limits}

Ask takes a question and filters, never a system prompt or a model parameter. Summaries and Answers attribute
statements to the cited outlets, and an Answer says nothing about a named person that its sources do not say. Keep the
source link when you show AI output, and do not present a summary or an Answer as the publisher's text.
