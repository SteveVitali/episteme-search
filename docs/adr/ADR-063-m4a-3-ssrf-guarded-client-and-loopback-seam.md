# ADR-063: M4a.3: the SSRF-guarded client, its call shape, the fakes and the loopback test seam

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.3
- **Requirement ids:** REQ-C5-13, REQ-C5-14 (and the late REQ-B2-27, REQ-D1-09 webhook row, M3.3's)
- **Spec:** Part 07 §7.3 "Delivery timeouts", §7.4, §7.5, §7.6, §7.15; Part 01 §1.12.5; Part 09 §9.7; Part 11 §11.3,
  §11.4.5

## Context

§7.6 defines the SSRF guard as rules: the static URL table, `allowed(ip)`, one resolution, and a connection pinned to
the address that resolution admitted. It does not say where the client lives, what it looks like to its two callers
(the API's EP-08 and EP-11 check, and M4a.4's delivery and ping worker), or how a test can reach a loopback receiver
when production refuses every loopback address. The contract's Notes list three decisions owned here: the module and
call shape, the receiver and resolver fakes, and the loopback test seam. This record also notes the points the spec
leaves open (O1) and how this ticket reads them.

## Decision

1. **Two modules under `es/monitors/`.** `ssrf.py` holds the pure rules: `parse_target`, `static_check`, `allowed`,
   `REFUSED_V6`, the `Resolver` protocol, `SystemResolver` and `pin`. `guarded.py` holds the client. Both sit next to
   their only callers. `es/vendors/` is for host-pinned vendor clients, and this client has no pin.
2. **The call shape.** `GuardedClient(resolver=None, *, timeouts=None, seam=None)`:
   - `check(url) -> str | None` is M4a.1's `UrlGuard`. It runs the static rules, then the resolution, and returns
     None or the reason code, never an address.
   - `send(url, body, headers) -> SendResult(code, status, retry_after, read_bytes)` runs the static rules and the
     resolution again, then makes one POST. `code` is None on a 2xx, otherwise one of §7.5's codes.
   - `static_check(url)` is the function M4a.4 calls "before every attempt" to get a code without a lookup.

   `MonitorPorts.url_guard` defaults to `GuardedClient()` and `production_app` names that explicitly. M4a.1's interim
   `StrictInputOnly` is gone. M4a.4 builds its own `GuardedClient()` in the worker and sends every delivery and ping
   through `send`. `send` raises `ValueError` for any header name outside §1.12.5's set, before anything resolves.
3. **One parse, done by hand.** The authority ends at the first `/`, `?` or `#`. The rules run in §7.6's order, and the
   client connects from the parsed `Target(host, port, target)`, so what is checked is what is used. O1 readings:
   - a fragment, a space or a control character anywhere in the URL is `host_syntax`;
   - any `[...]` authority is `ip_literal` once its port passes;
   - a trailing dot is removed, not refused;
   - the path and query must also build an `httpx.URL`, or the URL is `host_syntax`.

   The host's A-label form is IDNA 2008 with UTS #46 mapping, non-transitional (`idna.encode(host, uts46=True)`).
   Python's own `idna` codec implements IDNA 2003, which would turn `faß.example` into `fass.example`, a different
   host. `idna` is already in the lock (httpx needs it), so this ticket pins it as a direct dependency at the locked
   3.20 without changing the lock's resolution. A name with no A-label form is still checked against the refused
   names in ASCII first, so `a_b.internal` is `host_not_allowed`, not `host_syntax`.
4. **The resolution.**
   - A failed lookup, a slow lookup or an empty answer is `ssrf_refused`, like an answer with no IPv4 address or one
     refused address.
   - The 2 s resolution counts within a send's 10 s.
   - `SystemResolver` runs one `getaddrinfo(host, port, type=SOCK_STREAM)` on a pool of its own (8 threads, a
     non-blocking semaphore). The timeout ends the wait but not a lookup already in a thread, so a hung name holds
     one of those threads and never the event loop's default pool, which psycopg shares. When all 8 threads are busy,
     the next lookup fails at once, which is a refusal.
5. **The pinned connect.**
   - The request URL names the pinned IPv4 address and port.
   - `Host` is the hostname, with the port when it is not 443.
   - httpx's `sni_hostname` request extension puts SNI and the certificate's name check on the hostname, so nothing
     resolves the name a second time.
   - Trust comes from the system CA bundle through `ssl.create_default_context()`, not certifi. OpenSSL's
     `SSL_CERT_FILE` and `SSL_CERT_DIR` can still point it elsewhere; they are set only by whoever controls the
     process environment, which is the operator.
6. **A bare transport for each send.** Each send builds an `httpx.AsyncHTTPTransport` and closes it:
   - `trust_env=False`, HTTP/1.1 only, `retries=0`, one connection and no keep-alive, so no connection outlives a
     send;
   - no `Client`, so the transport adds no default header, cookie jar or request log line, and never follows a
     redirect;
   - the request carries only `Host`, `Content-Length` and the caller's headers.

   The body is read best-effort after the status and capped at 64 KiB counted. The transport reads in blocks of up to
   64 KiB, so the block that crosses the cap can take the rest of itself off the socket before the connection closes.
7. **The code mapping (§7.5).**

   | Outcome | Code |
   |---|---|
   | 2xx | none |
   | 3xx | `redirect` (never followed) |
   | any other status | `http_<status>`, with `Retry-After` passed back unparsed for M4a.4 |
   | over the total deadline, or over the connect limit (which covers the TLS handshake) | `timeout` |
   | a transport error caused by an `ssl.SSLError` | `tls` |
   | any other transport error | `connect` |
   | a static or resolution refusal | `ssrf_refused` |

   A body that is slow or cut off changes nothing: the status is the answer.
8. **The loopback test seam.**
   - `LoopbackSeam(trust)` is the only way to change the address policy. With it the policy admits loopback addresses
     only and the trust store is the test CA.
   - The resolver can be injected, but its answers still pass through the policy, so a fake resolver cannot make a
     production-policy client connect to a refused address.
   - The client refuses a seam unless `ES_MODE=test`.
   - `tests/unit/test_guarded_client.py` checks statically that no module under `es/` builds a `LoopbackSeam`, that
     the only product call of `GuardedClient` is `es/api/app.py`'s with no arguments, and that `MonitorPorts`'s
     default guard uses `allowed`.
9. **The lint and inventory exception.**
   - The `host-binding` lint row lets `es/monitors/guarded.py` call `httpx.AsyncHTTPTransport` and nothing else on
     its list. `httpcore` joins the forbidden second stacks.
   - The egress test lets the same module make the same one call.
   - The client inventory gains the `WEBHOOK` row. It holds that module to one transport call with exactly the
     settings in item 6 (no proxy, mount, socket option or local address), and checks that `send` calls `parse_target`
     and `pin`.

   This discharges M3.3's late clause: the webhook client is in the inventory, and the canary test runs the real guard
   with a recording resolver. That resolver sees only the hook's hostname, never a `QUERY` or `BODY` canary or a secret.
10. **The fakes (`tests/fakes/receiver.py`).** All of them record their inputs.
    - `FakeResolver` has a table and a default, and raises `gaierror` for an unknown name.
    - `RebindingResolver` gives one answer per lookup, then repeats the last.
    - `Receiver` is a loopback TLS server with a trustme certificate for the names it is given. It records SNI and
      connections and answers from a script: a status, headers, a redirect to the metadata address, an endless body,
      or a held answer. Its handlers have a 5 s socket timeout and do not hold up teardown.
11. **Size.** The budget is 800 changed lines, not counting generated files and fixtures. The diff changes about 420
    product lines (the two modules about 390, the wiring about 35, the dependency pin 1) and about 730 test lines
    (three new test modules about 600; the lint, egress, inventory, canary and support changes about 130). The
    receiver fake adds about 170 more lines and is counted as a fixture. The excess is tests: the static table and
    address table row by row, and the live loopback TLS tests. No scope was added.

## Consequences

- M4a.4 builds a `GuardedClient()` in the worker and calls `static_check` before every attempt and `send` for each
  attempt. It gets §7.5's code, the status and `Retry-After` back and never sees an address.
- Every delivery opens a new TLS connection. That costs one handshake per attempt. §7.6 forbids reuse, so the cost
  is accepted.
- A future second client that reaches caller-chosen hosts cannot copy this module silently. The lint, egress and
  inventory tests name this one module only.
- A hung DNS server can hold at most 8 resolver threads. Lookups refused while all of them are busy show up as
  `ssrf_refused`.

## Alternatives considered

- **An httpcore network backend that dials the pinned address**: more code at a lower layer, and it would make
  httpcore a second stack that product code imports directly.
- **An `httpx.AsyncClient`**: it adds default headers, redirect handling, cookies and a request log line that would
  have to be turned off one by one. A bare transport has none of them.
- **A policy callback passed by callers**: it would let any call site widen the address policy. The seam is one type,
  allowed only in test mode and checked statically.
- **`urllib.parse.urlsplit` for the static rules**: its leniency (backslashes, stray `@`, ports it does not validate)
  would let the check and the connection disagree about the host.
- **Placing the client in `es/vendors/`**: that directory means "host-pinned", and this client is the opposite.
- **The event loop's default executor for `getaddrinfo`**: a hung lookup outlives its 2 s timeout there and takes
  threads that psycopg needs.

## Revisit trigger

- A second client needs to reach hosts the caller chooses (it would share this guard rather than copy it).
- httpx changes or removes the `sni_hostname` request extension, or its transport starts adding headers.
- The VM gets IPv6 egress, so §7.6's "first IPv4 address" rule should be reconsidered.
- Deliveries pass about 100,000 a day, so the per-send handshake or the 8-thread resolver pool shows up in latency or
  in `ssrf_refused` counts.
