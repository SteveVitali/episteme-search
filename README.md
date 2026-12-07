# episteme-search

A knowledge-search service over recent news: hybrid lexical and dense retrieval, cited answers, and saved-query
monitors, built to run on one machine for about \$100 a month.

*Episteme* is Greek for knowledge. This project explores how far a small, carefully specified system can go at search
over a fresh, rights-aware corpus: it indexes Common Crawl's CC-NEWS for 426 US outlets, keeps a 90-day window of
about a million articles, ranks them by keyword and meaning together, answers questions with sentences that each cite
their sources, and never shows article text. Everything runs on one virtual machine with Postgres, inside hard
spending caps.

**Status:** under construction. The [specification](docs/episteme-search-spec.md) is canonical (v1.2) and the build
runs as a chain of tickets ([`docs/tickets/00_MANIFEST.md`](docs/tickets/00_MANIFEST.md)); the ingest pipeline, the
retrieval stack and the evaluation tooling exist, the public deployment does not yet.

**Contents:** [What it does](#what-it-does) · [How it is built](#how-it-is-built) · [Running it](#running-it) ·
[Repository layout](#repository-layout) · [Documentation](#documentation) · [Contributing](#contributing) ·
[Security](#security) · [License](#license)

## What it does

| Capability | What a caller gets |
|---|---|
| Search | Hybrid keyword and meaning search, syndicated copies merged, reranked, with a recency boost; stable pages from a frozen result set. `lexical` and `semantic` modes too. |
| Documents | Metadata, the link, provenance and freshness clocks; lookup by URL; similar articles from stored vectors. |
| Summaries | A two-to-three-sentence AI summary, made once per article on request, then cached for everyone. |
| Ask | A short answer, one sentence per line, each citing articles; "insufficient evidence" rather than a guess. |
| Monitors | Saved queries whose new matches are polled or pushed by signed webhook. |
| MCP | Tools for AI agents over the same engine, with the same keys, quotas and rules. |

The API lives under `/v1`, with dated versions, problem documents (RFC 9457) for every error, and an OpenAPI document
generated from one endpoint registry ([`docs/api/`](docs/api/)). Callers sign in with GitHub and use `esk_` API keys
within per-account daily quotas.

**Content rules.** Article text is stored to search and to ground answers, and never shown: outputs carry metadata,
the link and generated prose, and a verbatim guard runs on everything generated. A publisher's AI-use opt-out keeps
its articles away from the language model. Removals apply on every read path. The full policy is Part 02 of the spec.

**Search pipeline.** Two legs run in parallel, then fuse, rerank and freeze. Removals and filters apply inside both
legs, before any limit, so a removed article never appears; if the embedding vendor fails, search degrades to keyword
results and says so.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview/search-dark.svg">
  <img alt="Search pipeline: a query runs a keyword leg in Postgres and a vector leg in parallel; results are collapsed, fused by reciprocal rank, reranked, boosted for recency and frozen into a stable set." src="docs/overview/search-light.svg">
</picture>

## How it is built

One VM holds every service and all the state, as one Docker Compose project. Postgres (with pgvector) stores
everything: article text, vectors, jobs, accounts and the usage ledger.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview/architecture-dark.svg">
  <img alt="Architecture: callers reach a Caddy proxy on port 443 of one VM. Inside, the API and the worker share one Postgres with pgvector, and a sandboxed extract service parses HTML for the worker over a Unix socket. Backups, a budget capper and an image registry sit outside the VM." src="docs/overview/architecture-light.svg">
</picture>

| Service | What it does |
|---|---|
| `proxy` | Caddy: TLS, request limits and deadlines, streaming, the request log. |
| `api` | FastAPI on uvicorn: the endpoints, MCP, sign-in and the console, all driven by one endpoint registry. |
| `worker` | One asyncio process: CC-NEWS polling, the ingest pipeline and embedding, monitors, webhooks, retention and a Postgres job queue. |
| `extract` | Parses untrusted HTML into text and metadata, with no network, a read-only filesystem and no secrets. |
| `db` | Postgres 18 with pgvector: full-text indexes and vectors side by side. |
| `migrate` | Applies numbered SQL migrations once per release. |

**Stack.** Python 3.14, FastAPI, psycopg 3 with raw SQL (no ORM), httpx, trafilatura for extraction; Voyage for
embeddings and reranking; Claude for answers and summaries. Every dependency is pinned and hash-locked in `uv.lock`.

**Money.** The \$100 monthly cap is split before any money is spent; each line has its own budget, enforced in software
before a call goes out, with vendor limits and a cloud budget capper behind it. The arithmetic is in
[`docs/design/capacity/`](docs/design/capacity/).

**Configuration.** Settings live under [`config/`](config/), each file with one reader in `es/config/`. The live
deployment's public host, API title and problem-type base are set in [`config/brand.toml`](config/brand.toml); the
spec reserves those values (Appendix D.2), so changing them is a spec amendment.

## Running it

You need [uv](https://docs.astral.sh/uv/), Docker and GNU Make.

```sh
make sync     # create the virtual environment from uv.lock
make lint     # ruff, mypy and the lint harness (layout, imports, reads, public safety)
make test     # lint, migrations, the unit, database and pipeline suites, the contract suite and the canary
make up       # the local stack in Docker Compose; `make down` stops it
```

`make test` starts a throwaway Postgres container for the database tests. No test touches the network.

## Repository layout

| Path | What it is |
|---|---|
| `es/` | The service: `api`, `ingest`, `search`, `llm`, `monitors`, `mcp`, `worker`, `db` (migrations), `config` and the rest. |
| `eval/` | The offline evaluation package (`es_eval`), golden sets, manifests and committed results. |
| `tests/` | Unit, database, pipeline, contract and canary suites, and the lint harness (`tests/lint/`). |
| `config/` | Versioned configuration: quotas, policy defaults, retrieval settings, prices, the public names. |
| `data/` | Committed data inputs: the outlet registry and the embedding tokenizer (with its own license). |
| `docker/`, `ops/` | The database image, the Postgres configuration and the CI helpers. |
| `docs/` | The specification, its research and design record, the build record and decision records. |

## Documentation

- [`docs/episteme-search-spec.md`](docs/episteme-search-spec.md): the canonical specification, assembled from
  `docs/spec_src/`. Part 0 is the place to start; decisions are in Appendix B.
- [`docs/overview/`](docs/overview/): a one-page visual summary of the spec.
- [`docs/README.md`](docs/README.md): the map of the documentation tree, and how each part may change.
- [`docs/tickets/00_MANIFEST.md`](docs/tickets/00_MANIFEST.md) and [`docs/build/`](docs/build/): the build chain and
  the record of what happened; [`docs/adr/`](docs/adr/): decision records.

## Contributing

Issues are welcome; outside pull requests are not accepted for now. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

Please report vulnerabilities privately, never in a public issue. See [SECURITY.md](SECURITY.md).

## License

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party files keep their own licenses (the
tokenizer under `data/tokenizers/`).
