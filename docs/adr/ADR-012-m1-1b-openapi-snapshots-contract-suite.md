# ADR-012: M1.1b: the OpenAPI post-processor, the wire-member declarations, the snapshot naming and differ, and the contract-test harness

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M1.1b
- **Requirement ids:** REQ-A3-21, REQ-B1-07, REQ-B1-10, REQ-B1-14, REQ-B1-43, REQ-C2-21, REQ-E1-07
- **Spec:** Part 01 §1.2, §1.4.4, §1.4.6, §1.5.2, §1.7, §1.9.3, §1.9.4, §1.15; Part 05 §5.10; Part 11 §11.3, §11.5.1, §11.6

## Context
M1.1b makes M1.1a's registry the source of the published contract. The contract gives it three decisions: the
OpenAPI post-processor, the snapshot file naming, and the contract-test harness under `tests/contract/` that every later
endpoint ticket extends. It also registers EP-17. §1.4.6 names the extensions but not how a member declares its
verbatim class or clock. §11.5.1 says CI "regenerates and compares" without saying what may differ. Neither part says
what the structural validator is. The choices below fill those gaps, so later endpoint tickets reuse them rather than
fork them.

## Decision
1. **Generation and post-processing** (`es/api/openapi.py`). `build_document` runs FastAPI's generator over the
   application's routes, which M1.1a mounts one per registry entry. `postprocess` then completes the document from the
   registry. It sets the operation members `x-episteme-scope`, `-quota` and `-endpoint-class`; they moved there from
   the route's `openapi_extra`, and their form is unchanged. It adds `security` (HTTP bearer, `[]` on EP-16 and EP-17),
   the path and query parameters and the request body from the entry's `request_model` (a list parameter is
   `style: form, explode: false`), and the optional `Episteme-Api-Version` header parameter. Every response gets
   `Episteme-Request-Id` and `Episteme-Api-Version` headers. `4XX` and `5XX` point at one shared `Problem` response
   (`application/problem+json`). `info`, `servers` (`https://search.episteme.live`; the paths carry `/v1`) and the
   components are set. A component schema's `description` is removed: a model's docstring is written for the code's
   readers, not published as the contract. Paths outside `/v1` are left out (§1.2.1). An operation without an entry is left as generated,
   so M1.1a's check reports it: the document reflects the routes actually mounted, not only the registry. Two models
   with one name and different schemas raise at generation. `app.openapi()` returns the post-processed document,
   cached in FastAPI's `openapi_schema`, and M1.1a's registry check reads it. `create_app` also refuses to start when
   `document_violations` finds anything, as it already refuses a registry that fails its check.
2. **EP-17** (`es/api/routes/openapi.py`). The body is the OpenAPI document itself, not `{data}`. Its response model,
   `OpenApiDocument`, declares the five top-level members and forbids others. It is a public, unmetered entry with
   `EnvelopeKind.PUBLIC`, which means "no snapshot envelope": EP-16's `{data}` and EP-17's document. One document is
   served under every served version, because the application serves one set of shapes and no version transform
   exists. A version's own record is its committed snapshot. The response is `public, max-age=300`, through M1.1a's
   middleware.
3. **Wire-member declarations** (`es/api/wire.py`). Each response-model member declares its §1.9.3 class with
   `Field(json_schema_extra=NEVER)` (or `LINK`, `METADATA`, `PUBLISHER_BLURB`, `GENERATED`, `USER`). Pydantic copies
   that into the property as `x-episteme-verbatim`, so an undeclared member is visible to the lint and the application
   does not start. A timestamp is typed by its clock: `PublisherTime`, `CrawlTime`, `IndexTime`, `GenerationTime`,
   `WindowTime`, `ServiceTime`. Each serializes as RFC 3339 UTC `Z` to the second (a fraction is truncated, a naive
   time refused) and documents `format: date-time`, the `Z` pattern and `x-episteme-clock`. A date-only member is
   `DateOnly` (`format: date`). An open set (§1.4.4) is `Annotated[str, open_set(values)]`, an enum marked
   `x-episteme-open-set: true`; the notice code and the problem `reason` use it. Container members (`data`, `edges`,
   `notices`, `page_info`, `freshness`) are `never`. Two members are `user`, since they can echo what the caller
   sent: the problem's `instance` (the request path) and `invalid_params[].name` (an unknown parameter's name). A
   typed id documents its wire form (`doc_` and a UUIDv7 pattern), not the UUID it parses to.
4. **The Problem schema** declares §1.7's seven members as required and every slug's extension members (`invalid_params`,
   `supported_versions`, `required_scope`, `limit`, `max`, `retry_after`, `reason`, `quota`, `quota_reset`) as
   optional, non-null typed members, and refuses any other member. `quota_reset` carries the service clock. Row 2
   therefore catches an undeclared extension. `ProblemError` still decides which slug carries which member.
5. **The lint** (`document_violations`):
   - Structure: OpenAPI 3.1, info, path items, operations, responses, parameters (path parameters required and equal to
     the template), request bodies, security names, unique operation ids, component names, and every local `$ref`
     resolving. Every schema the document places must pass the JSON Schema 2020-12 meta-schema; each distinct schema
     is checked once per process.
   - Operations: every registry entry has its operation, and every `/v1` operation has its entry. Each carries the
     registry's members and security, declares `4XX` and `5XX`, and every non-2xx response is the shared Problem.
   - Members: every member of every response schema, problems included, has exactly one class of §1.9.3.
   - Timestamps (§1.5.2): every `date-time` node under a response, at any depth (a member, a list's items, a map's
     values, a union's branches), declares a known clock and has the `Z` pattern, and a clock sits only on a
     `date-time`. By name: a timestamp member is named `*_at` or one of the five exceptions, carries the clock
     §1.5.2's table gives its name (`last_*_at` is the service clock), and a `*_at` or exception name is a
     `date-time`. Date-only members, and only they, are `*_on`. The timestamp rule reads responses. Request parameters such as
     `published_after` are inputs, and §1.10.1 types them itself.
   - `x-episteme-open-set` is `true`, and only on an enum.
   - `sections` (§5.10): no parameter and no request member at any depth is named `sections`, and a response `section`
     is a nullable string of class `metadata`.

   The structural validator is written here, not taken from a library. The lock has `jsonschema` but no OpenAPI
   validator, and the lint covers only the parts of OpenAPI 3.1 this API uses.
6. **Snapshots** (`tests/contract/shapes.py`). `docs/api/openapi-<version>.json` is the full post-processed document
   with sorted keys and a two-space indent, named for its dated version, with `info.version` equal to that name. The
   differ compares wire shapes, not text: operations, statuses, parameters, request members and response members, each
   with its types, format, nullability, presence, enum (`const` is a one-value enum) and constraints (bounds, lengths,
   item and property counts, pattern). Parameters are walked like bodies, so an array parameter's items count.
   **Breaking:**
   - a deleted operation or status;
   - a removed or renamed parameter or member;
   - a retype or reformat;
   - a response member whose nullability changes, or that becomes optional;
   - a closed enum that changes, or an open set that loses a value;
   - a new required input under an existing operation or member;
   - an input that stops accepting null or a value, or whose constraints tighten;
   - a response member whose constraints loosen (a client may receive what it was told it would not);
   - a changed pattern, on either side.

   **Additive:** everything else, including new operations, new optional inputs, new response members and a value
   added to an open set. `make openapi` writes the current version's snapshot and refuses a breaking change, which
   needs a new dated version in `VERSIONS` and that version's own snapshot. The `contract` step requires a snapshot
   for every dated version. It requires the current one to equal the regenerated document: a breaking difference
   names the new-version rule, an additive one asks for `make openapi`. It also requires each snapshot that existed at
   the change's base (`WIRE_BASE`, the pull request's base or the push's previous commit) to read as an extension of
   it, so a hand-rewritten snapshot fails. A snapshot that existed at the base and is gone fails too, unless a
   snapshot new since the base extends it: that is M4c.6's launch-day re-dating (ADR-011 §4), which renames the one
   snapshot along with the version.

   **Limit.** The new-version route follows REQ-B1-07 as written: a breaking change lands with a new dated version and
   its snapshot. Until version transforms exist, the application serves one set of shapes, so an N-1 client would
   receive the new ones. No client exists before launch. Refusing every break instead would block legitimate
   pre-launch changes, so the limit is recorded and carried as a revisit trigger.
7. **The harness** (`tests/contract/`). One module per row of §11.5.1:
   - row 1: `test_registry.py`, the production check, moved from the unit tests;
   - row 2: `test_responses.py`;
   - row 3: `test_wire_shapes.py`;
   - row 4: `test_verbatim.py`;
   - row 5: `test_registry_snapshots.py`, moved;
   - `test_endpoints.py`: M1.1a's header, envelope, fuzz and preflight tests, moved with their bodies unchanged;
   - the document lint, the names lint and the `sections` rule, each in its own module.

   Row 2 runs on every response the API tests receive. `tests.support.api.client()` validates each one against the
   application's own document (JSON Schema 2020-12): a status the operation does not declare, a media type it does not
   list, or a body with an undeclared, missing or retyped member fails the test that received it. A later endpoint
   inherits every row by registering. `make test` and the `test` job run `contract` as their own step, after `pytest`,
   which now leaves `tests/contract` out.
8. **Names** (REQ-B1-43). The test reads §1.15's "Name lists" table from the spec at run time, so the lists cannot
   drift from the spec. It checks the registry's paths and scopes, the problem slugs, the document's headers, the id
   prefixes and the MCP tools against the "Episteme only" column. Headers are read from the document and from every
`Episteme-…` header literal in the code, which must be a subset of the documented ones. `…` means "anything after" and `{x}` means any one
   segment. Tool names join when M4a.5 fills the tool map, as the requirement says. The key prefix is not among
   REQ-B1-43's kinds, and no key prefix exists in the code before M1.2a.
9. **Size.** About 820 product lines and 1,430 test lines net (about 130 of the test lines moved from the unit tests;
   the snapshot is generated) against the 1,200-line budget. Not split: the lint, the snapshot differ and the harness
   all read the one post-processed document, and the review's fixes extend them rather than sit beside them.

## Consequences
Every later endpoint is one registry entry whose models declare a class per member and a clock per timestamp. Its
operation, parameters, errors and security appear in the document without further wiring, and it inherits rows 1 to 5
and the start-up lint. A breaking wire change cannot land without a new dated version. Neither `make openapi` nor a
hand edit of the snapshot gets one through. A change to a member's documented text (a title, a `Field` description) changes the
document, so it needs `make openapi` in the same change; a model docstring does not. The start-up lint makes each `create_app` cost tens of
milliseconds more on the first build of a schema set.

## Alternatives considered
- **Generating the whole document from the registry, without FastAPI's generator.** Rejected: a route mounted outside
  the registry would never appear in the document, and the three-way check would lose its route-to-operation leg.
- **`openapi-spec-validator` as the structural validator.** Rejected for now: it is a new dependency tree, outside the
  lock baseline of §11.3, and its 3.14 wheels are unchecked. The in-house validator covers the subset this API uses.
- **A field catalog by member name, filled in by the post-processor** (§1.9.4's "every other member: never" as a
  default). Rejected: a default class would make "a field without a verbatim class" impossible to detect, which row 4
  and REQ-E1-07 require.
- **A text diff of the snapshot.** Rejected: it would fail every additive change, and it cannot tell a rename from a
  reorder.
- **EP-17 in the `{data}` envelope.** Rejected: clients and tools expect the document itself at `openapi.json`.

## Revisit trigger
A second dated version with different shapes, which needs per-version serving of EP-17 or a version transform; until
then an N-1 client receives the current shapes (§6, Limit). M1.3's
display projection, which adds row 4's body, float-array and image-URL cases. M3.6's SSE event schemas (row 2's SSE
leg). M4a.5's tool map (REQ-B1-43's tool names, MCP conformance). M4b.3's docs build reading the document. An OpenAPI
validator with checked 3.14 wheels entering the lock.
