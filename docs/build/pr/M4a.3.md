# M4a.3: the SSRF-guarded client and the URL guard at EP-08 and EP-11

Implements `docs/tickets/47_M4a.3__ssrf-guarded-client.md`. Spec: Part 07 §7.3 "Delivery timeouts", §7.4, §7.5, §7.6,
§7.15; Part 01 §1.12.1, §1.12.5; Part 09 §9.7; Part 11 §11.3, §11.4.3, §11.4.5. Decision record: ADR-063. Base:
`main` @ 4ac56f3 (PR #52 merged); the branch forks from the chain tip 9f53159, which is in it.

**Requirement ids:** REQ-C5-13, REQ-C5-14.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B2-27, REQ-D1-09** (M3.3's, the webhook row): the client inventory lists the guarded webhook client, and the
  canary test runs the monitor workload through the real guard with a recording resolver, which sees only the hook's
  hostname and never a `QUERY` or `BODY` canary or a secret. M3.3 recorded this as a clause that closes later (its run
  ledger, AC10); no `DEFERRALS.md` row was opened for it.

## Summary

Webhook URLs are now checked as §7.6 states, and the client M4a.4 sends deliveries and pings through exists:
- The static URL rules run in the table's order; the first failure wins and gives its reason code.
- The host is resolved once (A and AAAA, 2 s). The URL is refused if the answer has no IPv4 address or any address
  fails `allowed`.
- Each send connects to the first IPv4 address of that answer. SNI, the certificate check and `Host` all use the
  hostname.

EP-08 and EP-11 call the guard at every point §7.4 orders it. A refusal is a 400 on `webhook_url` that names the
reason code and never an address. M4a.1's interim strict-input-only step is gone.

## What changed

- `es/monitors/ssrf.py`, the pure rules:
  - `parse_target` and `static_check`, from one hand-written parse;
  - `allowed` and `REFUSED_V6`, exactly as §7.6 gives them;
  - the `Resolver` protocol;
  - `SystemResolver`: one `getaddrinfo` on its own pool of 8 threads; a full pool is a refusal;
  - `pin`: the one resolution, which returns the first IPv4 address or a refusal.
- `es/monitors/guarded.py`, `GuardedClient`:
  - `check(url)` is the EP-08/EP-11 guard. It returns a code, never an address.
  - `send(url, body, headers)` makes one POST over a bare `httpx.AsyncHTTPTransport` built for that send. The
    transport uses the pinned IPv4 address with `sni_hostname` and `Host` on the hostname, `trust_env=False`,
    HTTP/1.1 and no keep-alive, and builds no client. The body read is capped at 64 KiB, and only §1.12.5's header
    names are accepted.
  - `SendResult` carries §7.5's code, the status and `Retry-After`.
  - `LoopbackSeam` is the test seam. The client refuses it outside `ES_MODE=test`.
- `es/monitors/ports.py`, `es/api/app.py`, `es/api/routes/monitors.py`: `StrictInputOnly` is removed. The ports default
  to `GuardedClient()`, and the app wires it by name.
- `pyproject.toml`, `uv.lock`: `idna==3.20` is now pinned directly, at the version already locked; the lock resolves
  the same. Python's own codec implements IDNA 2003, which would turn `faß.example` into `fass.example`.
- The lint and test guards:
  - the `host-binding` row lets the guarded module build `httpx.AsyncHTTPTransport` and nothing else, and `httpcore`
    is now a forbidden second stack;
  - the egress test admits the same one call;
  - the client inventory's `WEBHOOK` row holds that call to §7.6's settings.
- Fakes (`tests/fakes/receiver.py`):
  - `FakeResolver` and `RebindingResolver`;
  - `Receiver`, a loopback TLS server with trustme certificates. It records SNI and connections and answers from a
    script: statuses, `Retry-After`, a redirect to the metadata address, an endless body, a held answer.
- Tests:
  - new: `tests/unit/test_ssrf.py`, `tests/unit/test_guarded_client.py`, `tests/db/test_monitor_url_guard.py`;
  - the canary's monitor leg, `test_metering.py` and the ask support now use a guard with a faked resolver.

## Design decisions (ADR-063)

- **Module and call shape:** `check`, `send` and `static_check`. M4a.4 builds a `GuardedClient()` in the worker.
- **One parse, done by hand,** so what is checked is what is connected to. Host A-labels are IDNA 2008 with UTS #46
  mapping.
- **A failed, slow or empty lookup is `ssrf_refused`.** The 2 s counts within the 10 s.
- **A bare transport for each send:** no default headers, cookies, request logging or redirects, and no connection
  outlives a send.
- **One address policy.** `LoopbackSeam` is the only override. It is refused outside test mode, and a static test
  shows no product module builds one.
- **Size:** about 420 product lines and 730 test lines against a budget of 800, with fixtures and generated files
  excluded. The excess is tests; no scope was added.

## Verification

- Local runs on the `make testdb` server:
  - `make lint` clean, with the `host-binding` and `public` rows;
  - `make lock-check` current;
  - `make pytest` 4,648 passed, 2 skipped, then 22 passed;
  - `make contract` 391 passed, `shapes: ok`;
  - `make canary` 10 passed.
- An independent fresh-context review found no SSRF bypass. It raised nine smaller items, all applied:
  - the stdlib IDNA 2003 codec gave the wrong host for `faß.example`;
  - a hung lookup could hold threads of the loop's shared pool;
  - the connect limit and the first-IPv4 pick had no client-level test;
  - a weak rebinding assertion and the receiver's teardown;
  - the read cap was undocumented;
  - the lint exception checked the call's name only;
  - the seam was not refused outside test mode;
  - the ADR was not yet written.
- 14 of 14 mutants were caught (`docs/build/runs/M4a.3.md`, Evidence log).

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C5-13 table at EP-08, EP-11 and the pre-attempt check | fixture-verified | `test_ssrf.py::test_the_static_table` (49 rows, order cases included); `test_monitor_url_guard.py` (EP-08, the EP-11 points of §7.4); `test_send_runs_the_static_rules_first_and_sends_nothing` |
| REQ-C5-14 address table, one resolution | fixture-verified | `test_the_address_table` (NAT64, IPv4-compatible, mapped, multicast, 6to4, Teredo), `test_the_one_resolution`, the system-resolver tests |
| REQ-C5-14 client | fixture-verified | `test_guarded_client.py`: rebinding (check then send; one lookup, none by the HTTP layer), trustme pinning (SNI, `Host`, wrong name, unknown CA), `HTTPS_PROXY`, 3xx, 64 KiB, no reuse, header set, §7.5 codes, connect and total timeouts, first IPv4 address |
| Refusal bodies; the interim step replaced | fixture-verified | `test_monitor_url_guard.py` (no address in any refusal), re-activation refused then admitted |
| I-5; one address policy | engineered | `test_the_socket_guard_stops_a_connect_to_a_public_address`; `test_production_holds_one_address_policy_and_no_call_site_passes_the_seam`; `test_the_seam_is_refused_outside_test_mode` |
| REQ-B2-27, REQ-D1-09 webhook row | engineered | `test_client_inventory.py` (`WEBHOOK`, one transport with exactly §7.6's settings); the canary monitor leg |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
