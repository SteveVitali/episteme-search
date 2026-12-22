# Run ledger — M4a.3 (the SSRF-guarded client and the URL guard)

- **Spec:** `docs/tickets/47_M4a.3__ssrf-guarded-client.md` (+ Part 07 §7.6, §7.3 "Delivery timeouts", §7.4's guard
  rows, §7.15 REQ-C5-13 and REQ-C5-14; Part 01 §1.12.1, §1.12.5 "Headers"; Part 09 §9.7; Part 11 §11.3, §11.4.3,
  §11.4.5)
- **Base:** `build/m4a.2-sweep-match-rule-polling` @ 9f53159 (the chain tip). PR #52 was merged to `main` as 4ac56f3 at
  2026-12-22T08:47:08Z, and 9f53159 is in it, so this PR's base is `main`
- **Branch:** `build/m4a.3-ssrf-guarded-client`, created 2026-12-22T08:47:28Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T08:47:28Z
- **Closed:** 2026-12-22T09:51:25Z
- **ci:** pass #53@f493cba (test 51023934296; extraction-gate 51023934188; images 51023934122)

## Boundary read before the start

- `ci: pass #52@9f53159 (images 51011755615; test 51011755511; eval-replay 51011755491)` (`ci-boundary.sh --ticket
  M4a.2 --stack`).
- External state: expected (`chain-merged(…, M4a.1, M4a.2)`, pre-authorized; `external-state.sh` exit 0). No open PR.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

The contract's one item, the landing barrier (§11.1 "Landing on `main`"): the chain through M3.9 is on `main` before
this ticket starts. Read live at 2026-12-22T08:56Z: PR #49 (M3.9) merged 2026-12-22T02:29:45Z as a8f3f1e, and the
chain since (PR #50 to PR #52) is merged too; `git merge-base --is-ancestor 9f53159 origin/main` is true. **Met.** The
contract file is an executed record and is not edited (as M4a.1 did).

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row is unblocked by this ticket. The late clause
this contract discharges (REQ-B2-27, REQ-D1-09: the webhook client's row in the client inventory test) has no D-row:
M3.3 recorded the later clients' rows as clauses that close later (`docs/build/runs/M3.3.md`, AC10: "Later clients add
their rows at M4a.3, M4b.1, M4c and M4c.4a"), so it is discharged here and named in the PR, as M4a.1 did with M3.2's.

## Requirements

Stamped: REQ-C5-13, REQ-C5-14. Discharged here (owned by M3.3, named in the PR): REQ-B2-27, REQ-D1-09 (the webhook
client's row).

1. §7.6's static rules in table order, first failure wins, each with its reason code (REQ-C5-13).
2. `allowed(ip)` and `REFUSED_V6` exactly as §7.6; one resolution (A and AAAA, 2 s), refused when no IPv4 address or
   any address fails `allowed` (REQ-C5-14).
3. The guarded client: pinned connect to the first IPv4 address with SNI, certificate verification and `Host` on the
   hostname; `trust_env=False`, no redirect, HTTP/1.1, no reuse; a read capped at 64 KiB; exactly the headers the
   caller names from §1.12.5's set; §7.3's timeouts as parameters. No other code path builds an unpinned client.
4. Wiring at EP-08 and EP-11 (static rules, then resolution; 400 `invalid-request` on `webhook_url` with the code,
   `ssrf_refused` for resolution, never an address); the static check exposed for M4a.4's "before every attempt".
5. Fakes of §11.4.5: a rebinding resolver, trustme certificates, a loopback TLS receiver with a redirect to the metadata
   address. One address policy in production; the loopback seam in an ADR, and a test that no production call site
   overrides it.

## Acceptance criteria

- AC1 REQ-C5-13 table (user info, port 22, IP literals decimal/hex/octal/IPv6, `localhost`, `*.internal`, a trailing
  dot, the brand domain, 2,049 characters), at EP-08 and EP-11 (400) and on the function M4a.4 calls before every
  attempt. *(deterministic · fixture-verified)*
- AC2 REQ-C5-14: §7.6's address table row by row; a rebinding resolver cannot make the client connect to a refused
  address; trustme pinning (SNI and certificate on the hostname, connect to the pinned address); `HTTPS_PROXY` has no
  effect; a 3xx is returned, never followed; a response over 64 KiB is cut; no connection is reused; a name with no
  IPv4 address is refused. *(deterministic · fixture-verified)*
- AC3 EP-08 and EP-11 refusal bodies name the code and never an address; the interim strict-input-only step is
  replaced everywhere §7.4 orders the guard. *(deterministic · fixture-verified)*
- AC4 I-5: no test reaches a non-loopback address; production holds one address policy. *(deterministic · engineered)*
- AC5 REQ-B2-27, REQ-D1-09 (late, M3.3's): the inventory lists the guarded webhook client; a `BODY` or `QUERY` canary
  never reaches it. *(deterministic · engineered)*
- AC6 the universal phase-gate AC. *(agentic)*

## Plan

1. `es/monitors/ssrf.py` (pure): the reason codes, `parse_target` (a hand-written authority parser, so the check and the
   connection read one parse), `static_check`, `allowed`, `REFUSED_V6`, the `Resolver` protocol and `SystemResolver`
   (`loop.getaddrinfo`, A and AAAA in one call), and `pin` (one resolution under 2 s → the first IPv4 address or None).
2. `es/monitors/guarded.py`: `GuardedClient` with `check(url)` (the `UrlGuard` of EP-08 and EP-11) and
   `send(url, body, headers)` (static rules, one resolution, then a POST over a fresh `httpx.AsyncHTTPTransport` to
   `https://<pinned IPv4>:<port>` with `Host` and the `sni_hostname` extension on the hostname, the system CA bundle,
   `trust_env=False`, HTTP/1.1, no keep-alive, 64 KiB read). `SendResult(code, status, retry_after, read_bytes)`,
   §7.5's codes. `LoopbackSeam(trust)`: the test seam (loopback only, the trustme CA).
3. `es/monitors/ports.py`: `StrictInputOnly` removed; `MonitorPorts.url_guard` defaults to `GuardedClient()`;
   `es/api/app.py` names it explicitly.
4. The host-binding lint (`tests/lint/vendors.py`): the guarded module is the second module allowed to build an
   `httpx.AsyncHTTPTransport`, and nothing else; the inventory test gets the webhook row.
5. Fakes `tests/fakes/receiver.py`: `FakeResolver`, `RebindingResolver`, the loopback TLS `Receiver` (trustme, SNI and
   connection counts, scripted answers: status, headers, a redirect to the metadata address, an endless body, a held
   answer), all recording their inputs.
6. Tests: `tests/unit/test_ssrf.py`, `tests/unit/test_guarded_client.py`, `tests/db/test_monitor_url_guard.py`; the
   canary leg in `tests/canary/test_canaries.py`; `test_metering.py`'s world gets a faked resolver.
7. ADR-063.

## Test matrix

| AC | Test |
|---|---|
| AC1 | `test_ssrf.py::test_the_static_table` (every row, its code, first failure wins); `test_monitor_url_guard.py` EP-08 and EP-11 (new URL, poll → webhook, re-activation) over the table; `test_guarded_client.py::test_send_refuses_statically_and_sends_nothing` |
| AC2 | `test_ssrf.py::test_the_address_table`, resolution rows (no IPv4, one bad address, timeout, error); `test_guarded_client.py`: rebinding (check then send; one lookup a send, none by the HTTP layer), trustme pinning (SNI, `Host`, wrong name, unknown CA), `HTTPS_PROXY`, 3xx, 64 KiB, two sends two connections, header set |
| AC3 | `test_monitor_url_guard.py`: bodies name the code and contain no address; `grep StrictInputOnly` empty; the default port is the guard |
| AC4 | `test_guarded_client.py::test_the_socket_guard_stops_a_public_connect`, the AST test of production call sites |
| AC5 | `test_client_inventory.py` webhook row; the canary monitor workload through the real guard with a recording resolver |

## Progress

- 2026-12-22T08:56Z — orient, boundary read, gate met, plan written.
- 2026-12-22T09:33Z — implemented and tested; an independent fresh-context review found no bypass and nine smaller
  items, all applied (below); ADR-063 written; full verification green; 14 of 14 mutants caught.

## Gap table

Phase 4: each deliverable, AC, invariant and operating clause against the diff. MET-DIFFERENTLY rows have their record
in ADR-063.

| Item | Verdict | Where |
|---|---|---|
| D1 static rules in table order, first failure wins, reason codes (REQ-C5-13) | MET | `es/monitors/ssrf.py` `parse_target`, `static_check`; `test_ssrf.py::test_the_static_table` (49 rows, order cases included) |
| D2 `allowed`, `REFUSED_V6`, one resolution (A and AAAA, 2 s; refused when no IPv4 address or any address fails) (REQ-C5-14) | MET | `allowed`, `pin`, `SystemResolver` (one `getaddrinfo`, own bounded pool); `test_the_address_table`, `test_the_one_resolution`, `test_the_system_resolver_asks_once_for_a_and_aaaa`, `test_a_slow_lookup_holds_one_resolver_thread…` |
| D3 the guarded client: pinned connect, SNI, certificate and `Host` on the hostname; `trust_env=False`, no redirect, HTTP/1.1, no reuse; 64 KiB; header discipline; §7.3 timeouts as parameters | MET | `es/monitors/guarded.py`; `test_guarded_client.py` (pinning, TLS failures, headers, redirect, 64 KiB, reuse, proxy, connect and total timeouts, first IPv4 address) |
| D3 no other code path builds an unpinned client | MET | `host-binding` lint row (`tests/lint/vendors.py`, one exception by name), `test_egress.py`, `test_client_inventory.py` (one transport with exactly §7.6's settings) |
| D4 wiring at EP-08 and EP-11, 400 `invalid-request` on `webhook_url` with the code, never an address; the static check for M4a.4 | MET | `es/monitors/ports.py` default, `es/api/app.py`; `tests/db/test_monitor_url_guard.py`; `static_check` |
| D5 fakes: rebinding resolver, trustme, loopback TLS receiver with a metadata redirect; one address policy; seam in an ADR; no production call site overrides it | MET | `tests/fakes/receiver.py`; ADR-063 §8; `test_production_holds_one_address_policy_and_no_call_site_passes_the_seam`, `test_the_seam_is_refused_outside_test_mode` |
| AC1 REQ-C5-13 table at EP-08, EP-11 and the pre-attempt function | MET | `test_the_static_table`, `test_monitor_url_guard.py` EP-08/EP-11 over `STATIC`, `test_send_runs_the_static_rules_first_and_sends_nothing` |
| AC2 REQ-C5-14 acceptance column (address table with NAT64, IPv4-compatible, mapped, multicast, 6to4, Teredo; rebinding; trustme pinning; `HTTPS_PROXY`; 3xx; 64 KiB; no reuse; no IPv4 address refused) | MET | `test_ssrf.py`, `test_guarded_client.py` |
| AC3 refusal bodies name the code, never an address; interim step replaced at every §7.4 point | MET | `test_monitor_url_guard.py::refused` (no address in the text); `StrictInputOnly` removed (`grep` empty under `es/` and `tests/`) |
| AC4 I-5 (no test reaches a non-loopback address); one address policy in production | MET | `test_the_socket_guard_stops_a_connect_to_a_public_address`; the AST test; seam refused outside `ES_MODE=test` |
| AC5 REQ-B2-27, REQ-D1-09 webhook row (M3.3's late clause) | MET | `test_client_inventory.py` `WEBHOOK`; `tests/canary/test_canaries.py` monitor leg through the real guard with a recording resolver |
| AC6 universal phase-gate AC | MET at closeout | evidence log below; PR, CI line, BUILD_INDEX and LEDGER at closeout |
| Host A-label form (O1: IDNA 2008/UTS #46, not 2003) | MET-DIFFERENTLY → ADR-063 §3 | the stdlib codec maps `faß` to `fass`; `idna` pinned at the locked 3.20 (lock resolution unchanged) |
| Resolver threads (O1: §7.6's 2 s ends the wait, not the lookup) | MET-DIFFERENTLY → ADR-063 §4 | own pool of 8; busy is a refusal |
| Size budget ≤ 800 changed lines | NOT MET → ADR-063 §11 | about 420 product and 730 test lines (fixtures and generated excluded); the excess is tests |
| I-16 webhooks only through the guard; other clients stay pinned | MET | as D3 |
| I-8 no secret in requests, logs or refusal bodies | MET | canary leg (the resolver sees no secret or canary word); refusal bodies carry codes only |
| I-11 problem documents for refusals | MET | EP-08/EP-11 400 `invalid-request` with `invalid_params` (M4a.1's handler, unchanged) |
| Public safety (`config/brand.toml`, no host literal) | MET | §7.6's brand rule from `BRAND.registrable_domain`; `make lint` `public` clean |
| Clock (BM-CLOCK-01) | MET | every timestamp here and in the ADR from `date -u` |
| CI (BM-CI-01) | at closeout | `ci-boundary.sh` line recorded in BUILD_INDEX and the PHASE LOG |
| Status layers (BM-STATUS-01) | MET | ACs carry their layers; the closeout names `fixture-verified` |
| Gate records (BM-GATE-05…09) | MET | landing barrier read live and recorded above; no gate row run |
| Production (BM-PROD-01) | MET | no production mutation; nothing sent to a real host |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; the egress and inventory tests fail if the exception widens |
| Harness (BM-HARNESS-01) | MET | header names claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | contract not edited; protected records only appended at closeout |
| Reporting (BM-DIGEST-01) | n/a unless stopping on a block or gate | a green close of a non-terminal row |

## Evidence log

Local runs on the `make testdb` server (PostgreSQL 18.7, port 55441), Python 3.14.10, finished by 2026-12-22T09:33Z:

- `make lint`: ruff, ruff format (611 files), mypy (569 source files) and the lint harness (27 rows, `host-binding`
  and `public` included): clean.
- `make lock-check`: the lock is current (146 packages; `idna` 3.20 pinned directly, resolution unchanged).
- `make pytest`: 4,648 passed, 2 skipped (369 s), then 22 passed.
- `make contract`: 391 passed; `shapes check --base 4ac56f3`: ok (0 problems).
- `make canary`: 10 passed.
- The first full run, before the review fixes, failed one test: `test_egress.py::test_only_the_pinned_primitive_builds_
  an_outbound_client` did not yet admit the guarded module's transport. The egress test now admits exactly that one
  call in that one module.

Independent review (a fresh-context subagent given the diff and §7.6, not this ledger's conclusions): no SSRF bypass.
Applied:
1. The stdlib IDNA 2003 codec mapped `faß.example` to `fass.example`, a different host; now IDNA 2008/UTS #46
   (`idna`), with a row each for `faß` and the ideographic full stop.
2. A lookup that outlives its 2 s kept a thread of the loop's shared pool; now the resolver has its own pool of 8 and
   a full pool is a refusal (two tests).
3. The connect limit was never exercised; now a silent listener with `connect_s=0.2` gives `timeout`. A client-level
   first-IPv4 test was added.
4. The rebinding test's "no lookup by the HTTP layer" now asserts that no name was resolved at all.
5. The receiver's handlers have a 5 s socket timeout and do not hold up teardown.
6. The 64 KiB read's block behaviour is documented.
7. The inventory test holds the one transport call to exactly §7.6's settings; `httpcore` joined the forbidden stacks
   in the lint and the egress test.
8. The client refuses the seam outside `ES_MODE=test`.
9. ADR-063 written.

Mutation pass (a script outside the repository: each mutant applied, its tests run with `-x`, the file restored; the
first failing test is named): 14 of 14 caught.

| Mutant | Caught by |
|---|---|
| M1 an IPv4-mapped IPv6 address admitted | `test_ssrf.py::test_the_address_table[::ffff:8.8.8.8-False]` |
| M2 `*.internal` not refused | `test_ssrf.py::test_the_static_table[…metadata.google.internal…]` |
| M3 the stdlib IDNA 2003 codec | `test_ssrf.py::test_urls_that_pass_and_what_the_client_connects_from[…faß…]` |
| M4 the first address of any family pinned | `test_ssrf.py::test_the_one_resolution[answer2-ssrf_refused]` (no IPv4 address) |
| M5 one refused address tolerated | `test_ssrf.py::test_the_one_resolution[answer4-ssrf_refused]` |
| M6 lookups on the loop's default pool | `test_ssrf.py::test_the_system_resolver_asks_once_for_a_and_aaaa` |
| M7 no `sni_hostname` | `test_guarded_client.py::test_the_pinned_connect_checks_sni_and_the_certificate_on_the_hostname` |
| M8 `trust_env=True` | `test_client_inventory.py::test_the_webhook_client_is_the_guarded_client_and_builds_only_its_transport` |
| M9 the read not capped | `test_guarded_client.py::test_a_response_over_64_kib_is_cut` |
| M10 any header name accepted | `test_guarded_client.py::test_exactly_the_named_headers_are_sent_and_no_other_name_is_accepted` |
| M11 the seam allowed outside test mode | `test_guarded_client.py::test_the_seam_is_refused_outside_test_mode` |
| M12 `send` takes the resolver's first answer without `pin`'s policy | `test_guarded_client.py::test_a_rebinding_name_cannot_make_the_client_connect_to_a_refused_address` |
| M13 a 3xx counted as success | `test_guarded_client.py::test_a_redirect_to_the_metadata_address_is_returned_and_never_followed` |
| M14 the ports' default built with an argument | `test_guarded_client.py::test_production_holds_one_address_policy_and_no_call_site_passes_the_seam` |

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/53 (body: `docs/build/pr/M4a.3.md`), base `main` @ 4ac56f3.
- **Met:** AC1, AC2 and AC3 (fixture-verified), AC4 and AC5 (engineered). AC6 is met at closeout with the PR, its CI
  line, the BUILD_INDEX row and the LEDGER advance.
- **Met differently (ADR-063):** host A-labels are IDNA 2008/UTS #46 (§3); the resolver has its own bounded pool and a
  full pool is a refusal (§4).
- **Not met:** the size budget (about 1,150 changed lines against 800, fixtures and generated files excluded; ADR-063
  §11). The excess is tests.
- **Deferred:** nothing. No `DEFERRALS.md` row is opened or closed. M3.3's late webhook-row clause had no row and is
  discharged here, named in the PR.
- **Live:** none. Offline-only ticket; nothing was sent to any real host.
- **For M4a.4:** build `GuardedClient()` in the worker; call `static_check` before every attempt and `send` for each
  attempt; record `ssrf_refused` as a failed attempt; add 410 and other statuses to the receiver's scripts as
  needed.
- **ci:** pass #53@f493cba (test 51023934296; extraction-gate 51023934188; images 51023934122)
