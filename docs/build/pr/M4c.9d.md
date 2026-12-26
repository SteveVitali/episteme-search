# M4c.9d: the probe tells staging from production by the certificate's whole issuer

Implements `docs/tickets/67d_M4c.9d__the-probe-reads-the-whole-issuer.md` (a run-time insert after M4c.9c). Spec: Part 09
§9.3 (the "Issuer" and "Staging CA" rows) and §9.9 "The probe" (check 2 and its note), unchanged. Decision record:
ADR-085, which amends ADR-077 decision 13 by addition.

Base: `main` (PR #83 merged as 597ee3b). The branch also carries the chain tip's docs-only commits after that merge
(the HUMAN-H18 records and the M4c.9d insert).

- **Requirement ids:** none owned. Cited: REQ-D1-16 (the probe's nine checks, each seeded to fail) and REQ-F1-04 (a
  new host passes the probe on the staging CA, then on production).
- **DEFERRALS:** opened D-M4c.9d-1 (V: after the merge, a `deploy.yml` deploy, RB-10 step 2 and `sudo es-probe` pass
  check 2 on the live staging certificate; owner the orchestrator at HUMAN-H18 item 4); closed none.
- **Production:** none. No SSH login, no probe run, no `gcloud` or `pulumi` call, no workflow start, no merge. After
  landing, RB-10 step 2 installs the new `probe.py` on `es-vm` (H18's act).

## Summary

At HUMAN-H18 item 4 (2026-12-26T17:10Z), after `deploy.yml` run 51980005350 on `main` @ 597ee3b applied the first
release, `sudo es-probe` on `es-vm` printed checks 1 and 3–9 `pass` and check 2 `tls` fail:
`issuer "Let's Encrypt", not "(STAGING) Let's Encrypt"`. The certificate was the right one. The proxy runs with the
staging `ES_ACME_DIR`, and the served issuer is `C=US, O=Let's Encrypt, CN=(STAGING) Artificial Amaranth YE1`.
Let's Encrypt's current staging hierarchy puts the `(STAGING)` marker in the common name, not the organisation.

The probe compared the organisation alone. That rejected a correct staging certificate, and its production rule would
have passed one, since that certificate's organisation is "Let's Encrypt" too. Changing the organisation string alone
would have made both expectations accept the same issuer.

Now `parse_x509` keeps every attribute of the issuer block, and `issuer_ca` answers `staging`, `production` or neither:
- **staging:** a `(STAGING)` marker, matched case-insensitively, in any attribute, and the organisation (less a leading
  marker) exactly `Let's Encrypt`;
- **production:** `Let's Encrypt` and no marker anywhere, its root still proved by the verified handshake against the
  system's trust store.

Check 2 passes only the expected CA's issuer. Its line names the issuer's O and CN on a fail and on a pass
(`ok: issuer O="Let's Encrypt", CN="(STAGING) Artificial Amaranth YE1" (staging)`), so the live read records which
certificate it met.

The expectation is still `ES_ACME_DIR` in `/etc/es/host.env` (unset, empty or the staging directory → staging). The
file is now read as `docker compose --env-file` reads it: a key's last line wins, both quote kinds, inline comments,
`export`, `:`. So after RB-11 step 3 ("put the production line back") the probe expects the CA that Compose runs.

## Acceptance criteria → evidence

| AC | layer (required → achieved) | status | evidence |
|---|---|---|---|
| AC-1 parse the whole issuer | engineered → engineered | met | `test_parse_x509_reads_every_issuer_attribute_in_order_the_sans_and_the_end`: recorded OpenSSL output for the current staging, an older staging and a production chain, a multi-valued RDN, and the subject's block before and after the issuer's. `test_parse_x509_refuses_an_output_without_an_issuer_or_an_end`: separate inputs |
| AC-2 each CA passes its own expectation | engineered → engineered | met | `test_check_2_passes_only_the_expected_ca_s_issuer_and_names_it`: 13 issuers × 2 expectations |
| AC-3 the other CA, or another issuer, fails; details name O and CN | engineered → engineered | met | the same table, each detail asserted whole; `test_check_2_s_pass_line_names_the_issuer_and_the_ca_and_the_others_read_ok`; `test_check_2_s_fail_line_is_the_one_h18_item_4_needed` |
| AC-4 conversion commit first; expectation; verify pin | engineered → engineered | met | f3669e6 (35 passed on the old rule); `test_the_expectation_follows_es_acme_dir_as_compose_reads_the_host_env` (5 cases + 11 Compose points); `test_the_host_env_values_are_compose_s`; `test_check_2_verifies_the_handshake_only_on_production` |
| AC-5 mutations | engineered → engineered | met | 10 mutations, each failing named tests (run ledger E6). The old organisation-only rule fails `…[production expected-the current staging chain (marker in CN)]` |
| AC-6 audit; `make lint`, `make pytest`; PR checks | engineered, CI → engineered, CI | met | the audit below; lint clean; `make pytest` 6279 passed, 4 skipped + 22; the `ci:` line in the run ledger |
| AC-7 live read on `es-vm` | live-executed → engineered | met-engineered(D-M4c.9d-1) | tickets never merge; no PR check runs on `es-vm` |

## Audit of every place that tells staging from production (deliverable 5)

The full table, with anchors and sources, is in `docs/build/runs/M4c.9d.md` § Audit.

| # | place | verdict |
|---|---|---|
| 1 | `probe.py` `ISSUER` (gone), `check_2`, `parse_x509`, `issuer_ca`, docstring row 2 | **fixed** |
| 2 | `tests/unit/test_es_probe.py`'s pinned `(STAGING) Let's Encrypt` | **fixed** (converted, then the rule's table) |
| 3 | `probe.py` `main` → `acme_staging`; `verify=not staging` | default **sound** (= `compose.prod.yaml`); the file reading **fixed**; interpolation, multi-line values, an unterminated quote and `\` before a closing `'` **listed** (not in the file; each errs towards the production expectation, which the verified handshake then fails) |
| 3a | `es-stack`, `es_host/deploy.py`: `--env-file release.env`, then `/etc/es/host.env` | **sound** (`release.env` has no `ES_ACME_DIR`) |
| 4 | `deploy.py` `STAGING`, `images.yml`'s adapt step, `test_caddy_adapt.py` | **sound** (a directory URL, no issuer text) |
| 5 | `caddy_lint.py` `ACME_HOSTS`, its tests, `test_client_inventory.py`, `test_compose.py`, `adapt-acme.json` | **sound** |
| 6 | RB-11 step 3 and § Verify | **sound** after this change |
| 7 | launch checklist L-2, L-3, its test, the runbook README | **sound** |
| 8 | `ops_check.py` `VmSources.cert_not_after`: the soonest end over every issuer directory | **listed**: after the production switch, the stale staging certificate would raise `cert-days-left` about ten days before it ends; OPEN FINDINGS, owner M4c.10 or a later insert |
| 9 | §9.11 A6 (Cloud Monitoring's certificate validation) | **listed** (already routed to M4c.10) |
| 10 | `docs/build/readouts/HUMAN-H18.md` line anchors | **sound** (a record; not edited) |
| 11 | Part 09 §9.3, §9.9; ADR-076; ADR-077 decision 13; 16_F1 | **sound** (no issuer string; no erratum) |

## Design decisions

- **The whole issuer, the marker anywhere.** Let's Encrypt has put the marker in O and CN (its X1/X2 staging roots and
  the older intermediates), then in CN only (the Gen Y staging roots and the YE1 staging intermediate the VM got).
  Reading every attribute survives the next move. Requiring `Let's Encrypt` as the organisation on both sides keeps
  §9.3's "Let's Encrypt only".
- **Production's root is the handshake.** Verification against the system's trust store is unchanged and now pinned
  by a test. Let's Encrypt's default chains reach ISRG Root X1 through the cross-signs. No served-chain parsing was
  added (listed in ADR-085 as a later hardening).
- **Compose's reading of the host file.** It follows Docker's ".env file syntax". Two points the page leaves out were
  read on Docker Compose v2.40.3: duplicate keys (the last line wins) and `export`. A fresh-context review then found
  two more, checked the same way: a tab before `#` is no comment, and a byte-order mark is skipped.
  `_env_value` (es-deploy's own `release.env`) is unchanged.

## Verification

- `tests/unit/test_es_probe.py`: 89 passed (35 at the base).
- `make lint` clean (ruff, format, mypy, the lint harness including `public`).
- `make pytest` on a fresh test server: 6279 passed, 4 skipped, then the serial leg 22 passed. After the review's
  fixes, `pytest -n 4 tests/unit`: 4409 passed, 2 skipped.
- The recorded outputs came from throwaway CAs made with the `es-app` image's OpenSSL 3.5.9 (Debian 13.8, the VM's
  OpenSSL 3.5 line), under `--network none`. Every leaf's SAN is the test host. No key or PEM is committed.
- Not run here: `tests/images/test_deploy_compose.py` (nightly's `deploy` job). It runs checks 4–9 only, and the
  change keeps its `Probe(...)` call. AC-7's live read is D-M4c.9d-1.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
