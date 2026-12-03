# ADR-011: M1.1a: the endpoint registry's entry shape, the admission hook points, the problem and notice registries and envelopes, and the build-time API version identifier

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M1.1a
- **Requirement ids:** REQ-A3-20, REQ-B1-01, REQ-B1-04, REQ-B1-05, REQ-B1-06, REQ-B1-09, REQ-B1-11, REQ-B1-12, REQ-B1-13, REQ-C6-22
- **Spec:** Part 01 §1.2.3, §1.3.1, §1.4.1 to §1.4.5, §1.5.1, §1.5.3, §1.6.1 to §1.6.3, §1.7; Part 08 §8.6; Part 11 §11.3, §11.5.1 rows 1 and 5

## Context
M1.1a stands up the `/v1` application that every later endpoint registers on. The contract gives it four decisions:
the registry entry shape and the rule that each endpoint's ticket adds its own entry; the admission chain as §8.6's
ordered hook points; the problem and notice registries and the envelope models; and the API version identifier before
launch. §1.4.4 dates the first version on the public launch day, which is not known, while the build needs a current
version from M1. The spec also leaves some smaller choices open, recorded below so later tickets reuse them rather than
fork them.

## Decision
1. **Registry** (`es/api/registry.py`). `EndpointEntry` holds §1.2.3's members (`endpoint_id`, `operation_id` =
   `ep_NN`, `method`, `path`, `success_status`, `scope`, quota, class and units per `Metering` variant, `mcp_tool`,
   `idempotent_post`, `request_model`, `response_model`). It adds what the application needs to mount and render an
   entry: `handler`, `envelope` (`single`, `list` or `public`), `carries_documents` and `summary`. `REGISTRY` holds
   EP-16 only. Each later endpoint's ticket adds its entry, models and handler there, and the tool map `MCP_TOOLS` is
   M4a.5's. `entry.public` (EP-16 and EP-17) comes from the id, never from a missing scope: EP-18 also has no single
   scope (it resolves one per tool) but runs every authenticated step, and its operation shows
   `x-episteme-scope: per-tool`. `entry_violations` checks §1.2's rules: ids 1 to 18, kebab and snake naming (a
   segment may end in `.json`, for EP-17), deletes answer 204, only EP-16 and EP-17 public and unmetered,
   `idempotent_post` exactly on EP-05, -06, -08 and -14, no `cached_read`, and path parameters equal to the request
   model's. `check_registry` is §11.5.1 row 1 and REQ-C6-22's three-way test: entry ↔ route ↔ OpenAPI operation
   (with the operation's `x-episteme-scope`, `-quota` and `-endpoint-class`) ↔ MCP tool. A mount or websocket route
   under `/v1` counts as a route outside the registry. The operation members come from the registry now, so the
   three-way test has something to compare. A multi-variant entry gives a mapping from variant to value. M1.1b's
   post-processor owns the final form. A handler sets its own headers (`Location` on a 201, later `Episteme-Quota`)
   in `ctx.response_headers`. A streamed (SSE) result is M3.6's extension of the route.
2. **Admission** (`es/shell/admission.py`, where §11.3 puts admission). `Step` names §8.6's 13 steps, and
   `AdmissionChain` holds a hook list per step. Steps 1 (the host firewall) and 12 (the handler) take no hook. Step 2
   runs in the application middleware before routing, because it decides 404 and 405. Its order is URL length, path,
   method, body size, then media type. M1.2b installs its credential-in-URL detection with `install(..., first=True)`,
   ahead of the routing checks, so a leaked key is revoked even on a request they refuse; its plain-HTTP check joins
   the same step. Steps 3 to 11 run in the route, then the handler, then step 13. Steps 4 to 7, 9 to 11 and 13 are
   skipped for a public entry. A `psycopg.Error` in steps 5, 9, 10 or 11 becomes 503 `service-unavailable` with
   `Retry-After: 1`. The spec gives no value; one second is a placeholder the steps' tickets may change. A
   connection-class database error (`psycopg.OperationalError`, a pool timeout included) anywhere, the handler
   included, is also 503, because §1.7 lists "the database unavailable" under `service-unavailable`. Any other
   unexpected error is 500 `internal`. Step 13 also runs when a refusal came after step 2, so M3.1 can refund. It
   fails open, logging `usage-write-failed` with the error's class only.
3. **Problems, notices, envelopes.** `PROBLEMS` is §1.7's 24 slugs with their statuses and extensions. A slug's
   listed members are required unless marked optional (`quota` on `rate-limited`, absent for a per-IP throttle), so
   `invalid_params` is always present, perhaps empty. `ProblemError` refuses any other member. `invalid-request` alone
   may carry 403 (S-116), and `retry_after` sets the member and the header together. `NOTICE_CODES` is §1.6.3's 14
   codes. The reviewed snapshot of both (§11.5.1 row 5) is `tests/fixtures/api/registry_snapshot.json`, not under
   `docs/api/`, which is M1.1b's. A test also checks both registries against Appendix D.2. EP-16's and EP-17's body
   is `{data}` only (§1.4.5). They read no snapshot, so they carry no watermark and are not the "data responses" of
   §1.4.2: `public, max-age=300` on success, with `Vary: Episteme-Api-Version`, because the version headers depend on
   the request's. §1.6.1 says "`notices[]` is always present", so this reading is listed as open in the PR for the
   operator. `Notices` merges every cause of a code into one entry. Lists are joined without repeats, integers are
   added, disagreeing scalars are refused, and when the causes name different parameters the entry omits `path`.
   Optional members (`freshness?`, `path?`, `details?`) are left out, not sent as null. Before sending, every
   response is validated against its model and must come out unchanged: a member the model would drop, or a value it
   would coerce, withholds the response rather than trimming it. It is then checked against the §1.6 rules
   (`freshness` exactly when the entry carries documents; codes unique and registered) and each installed response
   check (`ApiState.response_checks`; M1.3 adds the verbatim-class and rights checks). Any failure withholds the
   response as 500 `contract-violation`.
4. **The version identifier.** `VERSIONS` holds one version, `2026-12-03`. That is the date the table was written, from
   `date -u`, not a launch date. On launch day the launch checklist (M4c.6) re-dates it to the launch date: the
   identifier, its `released_on`, and the wire snapshot M1.1b commits under the version's name. No client exists
   before launch, so re-dating breaks no one. The PR raises the step for M4c.6. In negotiation the current version is
   the table's last entry. The served versions are it and N-1, less any past sunset. Deprecation headers are sent from
   `deprecated_on`, and a version retires at 00:00Z on its `sunset_on`. `Deprecation` is RFC 9745's `@<seconds>`,
   `Sunset` is an RFC 8594 HTTP-date, and `Link` points at EP-16, whose `notes` describe each version.
5. **Paths outside `/v1`** (health, console, legal: Parts 08 and 09) pass through the middleware to their own routes
   with a request id and a default `Cache-Control: no-store`. An unknown one is still a problem document (§1.7 covers
   every application response), without an API version.
6. **Smaller readings of §1.5.3 and §1.3.1.**
   - A `list` query parameter may repeat; its elements join. A scalar may not.
   - Control characters are refused before trimming, anywhere in a value (free-form members included). A JSON member
     repeated in the body is refused rather than letting the last one win.
   - A body sent to an endpoint that takes none is 400 with `name` `body`.
   - A body that is not UTF-8 is 415, as §1.3.1's row says.
   - A query string that is not UTF-8, or a body that is not JSON, is 400.
   - `HEAD` is 405 like any method the catalog does not list.
   - A trailing slash is 404.
   - `invalid_params` reasons are pydantic's message templates, which never quote the input.
   - A client that disconnects before its body arrives gets no answer, and nothing runs.
7. **Request ids and logs.** `secrets.token_hex(16)` mints the id, which has no clock component (`uuid7` would read
   the clock). A log-record factory puts the id being served on every record as `request_id`. The request's log line
   holds the method, the route template (never the client's path, which decoded could forge a line or carry a key,
   and never the query string, I-9), the status and the endpoint id. M1.2b adds redaction. The `api` process logs
   warnings from libraries and INFO from `es` only. The `api` service runs uvicorn with `--no-access-log` (both
   Compose files): uvicorn's own access line holds the query string, so the application's request line replaces it.
8. **Merge map.** `es.db.aliases.survivors_of` reads `document_aliases` with one lookup. A merge repoints older
   aliases to the new survivor, so no alias names another alias. `es.api.merged.resolve_merged` replaces aliases
   in order and adds `document-merged` with the ids as requested. M2.1's EP-02 and EP-03 use it.
9. **Start-up checks.** The application refuses to start on a registry that fails its check, or on a version table
   that breaks §1.4.4's policy on the clock's date.
10. **Size.** About 1,740 product and 1,520 test lines against the contract's 1,300-line budget, not split. The
    registry, chain and envelopes are one design: a split would leave an application with no admission order, or a
    registry with no application to check it against.

## Consequences
A later endpoint is one entry, its models and its handler, and it inherits the header, envelope and fuzz tests that
iterate `REGISTRY`. The chain gives M1.2a, M1.2b, M3.1 and M3.2 fixed places to install their steps, and the order
cannot drift. The withholding hook means no response leaves without passing its own schema. The cost is that
`contract-violation` is the answer to any handler bug in shape, which the error log names by endpoint and failing rule.
The version identifier will change once, on launch day, which the launch checklist must carry.

## Alternatives considered
- **Starlette's router for 404 and 405.** Rejected: its errors are not problems, and it cannot run step 2's size and
  media-type checks before routing in §8.6's order.
- **Every response, EP-16 included, in the single envelope.** Rejected: §1.4.5 gives EP-16's shape as `{data}`, and a
  watermark there would claim a snapshot read that never happened.
- **A guessed launch date as the first version.** Rejected: the contract forbids inventing one, and a wrong guess would
  either ship or force the same re-dating.
- **Writing every catalog row now.** Rejected: the contract assigns each entry to the ticket that builds its endpoint,
  and an entry without a handler would break the registry check.

## Revisit trigger
The public launch day (re-date the version; M4c.6). A second dated version (the policy check then guards N-1). A step's
ticket that needs another failure mapping than §8.6's "database error is 503". M1.1b's post-processor changing the form
of the operation members.
