# ADR-085: M4c.9d: the probe tells staging from production by the certificate's whole issuer

- **Status:** Accepted
- **Date:** 2026-12-26
- **Ticket:** M4c.9d
- **Requirement ids:** none owned; cited REQ-D1-16 (the probe's nine checks, each seeded to fail) and REQ-F1-04 (a new
  host passes the probe on the staging CA, then on production)
- **Spec:** Part 09 §9.3 (the "Issuer" and "Staging CA" rows), §9.9 "The probe" (check 2 and the note "While
  `ES_ACME_DIR` names the staging CA, check 2 expects that CA's chain (O1)"); amends ADR-077 decision 13 by addition
  (ADR-077 is not edited)

## Context

At HUMAN-H18 item 4 (2026-12-26T17:10Z), `deploy.yml` run 51980005350 on `main` @ 597ee3b had applied the first
release. `sudo es-probe` on `es-vm` then printed checks 1 and 3–9 `pass` and check 2 `tls` fail:
`issuer "Let's Encrypt", not "(STAGING) Let's Encrypt"`. The certificate was the right one. The proxy ran with the
staging `ES_ACME_DIR`, Caddy logged "certificate obtained successfully" from
`acme-staging-v02.api.letsencrypt.org-directory`, and the served issuer was
`C=US, O=Let's Encrypt, CN=(STAGING) Artificial Amaranth YE1`.

Let's Encrypt's staging page (`https://letsencrypt.org/docs/staging-environment/`, last updated 2026-12-16, read
2026-12-26) lists "(STAGING) Artificial Amaranth YE1" among the staging intermediates. Its Gen Y staging roots are
`O = ISRG, CN = (STAGING) Yearning Yucca Root YE` and `O = ISRG, CN = (STAGING) Yonder Yam Root YR`. Its older roots
carry the marker in both names (`O = (STAGING) Internet Security Research Group`). The four staging roots "are **not
present** in browser/client trust stores", and the intermediates "are subject to change at any time". The
certificates page (`https://letsencrypt.org/certificates/`, last updated 2026-11-11, read 2026-12-26) names the
production intermediates `C=US, O=Let's Encrypt, CN=YE1` (and YE2, YR1, YR2, the backups YE3 and YR3, and the retired
E5–E9 and R10–R14, all with that organisation).

ADR-077 decision 13's probe decided by the organisation alone (`ISSUER = {False: "Let's Encrypt", True: "(STAGING)
Let's Encrypt"}` against the first `organizationName`). That gave two defects:
- **a false fail:** a correct staging certificate of the current hierarchy fails check 2 (what H18 item 4 saw);
- **a false pass in the rule:** that certificate's organisation is "Let's Encrypt", so the production expectation's
  issuer rule passed it. On the VM a production probe would most likely have failed at the verified handshake first,
  but the rule could not prove the switch on its own, and the unit tests, which fake the handshake, passed a staging
  certificate as production.

Swapping `ISSUER[True]` for "Let's Encrypt" would have fixed the first and made the second total: both expectations
would accept the same issuer.

## Decision

1. **The issuer is read whole.** `parse_x509` keeps every attribute of the issuer block that `openssl x509 … -issuer
   -nameopt multiline` prints: the indented `name = value` lines under the unindented `issuer=` header, up to the next
   unindented line or the end, in order, values stripped. A multi-valued RDN prints as one line joined by ` + `; it is
   one attribute under its first name, its value the rest of the line. Indented lines under any other header (the
   subject's block, the SAN's `DNS:` line) are never the issuer's. No `issuer=` header raises `ValueError("openssl
   printed no issuer")`; an empty block `ValueError("openssl printed an issuer with no attribute")`; a missing
   `notAfter` keeps its own error. Check 2 fails with the error's text, as before.
2. **`CertInfo.issuer`** is a `tuple[tuple[str, str], ...]`, with read-only `organization` and `common_name` (the
   first of each, empty when absent). `CertInfo` has no user outside `probe.py` and its unit tests.
3. **One rule, `issuer_ca(cert)`**, answers `"staging"`, `"production"` or `None`:
   - the marker is `(STAGING)`, matched case-insensitively, in the value of *any* issuer attribute;
   - **staging:** the marker is present, and the organisation, less a leading marker (case-insensitive) and the space
     after it, is exactly `Let's Encrypt` (`O=Let's Encrypt, CN=(STAGING) …` now, `O=(STAGING) Let's Encrypt` before);
   - **production:** the organisation is exactly `Let's Encrypt` and no attribute carries the marker;
   - anything else (Caddy's local CA, another CA, a staging root's `ISRG`, no organisation) is `None`.
   `ISSUER` is gone. Check 2 passes the issuer only when the answer equals the expectation (`staging` while
   `Probe.staging`, else `production`). Reading the marker from any attribute survives the next move between names:
   Let's Encrypt has put it in O and CN, then in CN only. Requiring `Let's Encrypt` as the organisation on both sides
   keeps §9.3's "Let's Encrypt only".
4. **Production's root is the verified handshake.** `net.tls(…, verify=not staging)` is unchanged: production verifies
   against the system's trust store, staging does not (its roots are in none). A test pins both. That is sound for
   production because Let's Encrypt's default chains reach a root the store holds through the cross-signs
   (`EE ← YE1 ← Root YE ← ISRG Root X2 ← ISRG Root X1 (Default)`, `EE ← YR1 ← Root YR ← ISRG Root X1 (Default)`),
   though Root YE and YR themselves "are not yet widely trusted".
5. **Check 2's detail names the issuer.** A fail reads `issuer O="<organisation>", CN="<common name>" is <the staging
   CA's | the production CA's | another CA's>, not the <expected> CA's`; a pass reads
   `ok: issuer O="…", CN="…" (<staging|production>)`, so the live read records which certificate passed. The names
   are JSON-quoted (in the JSON line they come escaped). Every other check's pass detail stays `ok` (`Probe.passed`
   holds a check's own passing detail; only check 2 sets it). Only issuer names reach the line, never a key (I-8).
6. **The expectation stays `ES_ACME_DIR`'s, read as Compose reads `/etc/es/host.env`.** `acme_staging(path)` is staging
   when the value is unset, empty or the staging directory, as `compose.prod.yaml`'s `${ES_ACME_DIR:-<staging>}`
   (a test holds the default equal to `probe.STAGING`). `es-stack` and `es_host.deploy` hand the file to
   `docker compose --env-file`, and RB-11 step 3 ("put the production line back") makes a duplicate line plausible, so
   `read_env_file` follows Docker's ".env file syntax" (`https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/`,
   read 2026-12-26): `#` lines and blank lines skipped; `=` or `:` between key and value; spaces around the value
   ignored; an unquoted value ends at an inline comment preceded by a space (`VAL# not a comment` keeps the `#`); a
   quoted value ends at its closing quote, a comment may follow; single quotes literal but for `\'`; double quotes
   take `\n`, `\r`, `\t`, `\\` and `\"`. Points the page does not state were read on Docker Compose
   v2.40.3-desktop.1 (`docker compose config` on a scratch file): a key's **last** line wins; an `export` prefix is
   accepted; a tab before `#` is no comment (the value keeps it); a leading byte-order mark is skipped. Not followed,
   because `/etc/es/host.env` holds none of them, and each reading differs only towards the production expectation,
   whose verified handshake then fails a staging certificate: interpolation of `$` (Compose reads `${UNSET}` as empty,
   so staging), multi-line single-quoted values, an unterminated quote (Compose refuses the file), and a backslash
   before a closing single quote. `_env_value`, which reads es-deploy's own `release.env` (`ES_APP_DIGEST`), is
   unchanged.

This amends ADR-077 decision 13 by addition: "Check 2 expects the staging CA's issuer while `ES_ACME_DIR` in
`/etc/es/host.env` names staging" now means decision 3's rule on the whole issuer, with that expectation read as
decision 6 says, and check 2's line naming the issuer.

### The audit, in short

Every place that tells staging from production (the full table, with each row's anchor and source, is in
`docs/build/runs/M4c.9d.md` § Audit).

| # | place | verdict |
|---|---|---|
| 1 | `probe.py` `ISSUER`, `check_2`, `parse_x509`, docstring row 2 | **fixed** (decisions 1–5) |
| 2 | `tests/unit/test_es_probe.py`'s pinned organisation | **fixed** (converted, then the rule's table) |
| 3 | `probe.py` `main`'s expectation and `SystemNet(verify=not staging)` | default **sound**; the file reading **fixed** (decision 6); interpolation, multi-line values, an unterminated quote and `\` before a closing `'` **listed** (not in the file) |
| 3a | `es-stack`, `es_host/deploy.py`: `--env-file /etc/es/host.env` | **sound** (the source decision 6 follows) |
| 4 | `es_host/deploy.py` `STAGING`, `images.yml`'s adapt step, `tests/images/test_caddy_adapt.py` | **sound** (a directory URL for `caddy validate`/`adapt`; no issuer text) |
| 5 | `caddy_lint.py` `ACME_HOSTS` and its tests, `test_client_inventory.py`, `test_compose.py`, `adapt-acme.json` | **sound** (directory hosts; no issuer text) |
| 6 | RB-11 step 3 and § Verify | **sound** after this change (staging by removing the line; check 2 then expects staging) |
| 7 | the launch checklist L-2, L-3, its test, the runbook README's probe line | **sound** (by `ES_ACME_DIR`; no issuer text) |
| 8 | `ops_check.py` `VmSources.cert_not_after`: the soonest end over every issuer directory of the store | **listed** (OPEN FINDINGS, owner M4c.10 or a later insert) |
| 9 | §9.11's A6 (Cloud Monitoring's certificate validation) | **listed** (already routed to M4c.10: "16_F1 F8, UNVERIFIED") |
| 10 | `docs/build/readouts/HUMAN-H18.md` items 4–5 (line anchors into `probe.py`) | **sound** (a record; anchors drift; not edited) |
| 11 | Part 09 §9.3, §9.9; ADR-076; ADR-077 decision 13; design note 16_F1 | **sound** (no issuer string; amended here by addition) |

## Consequences

- A staging certificate of either hierarchy passes check 2 while `ES_ACME_DIR` names staging, and fails it under the
  production expectation whichever name carries the marker. A production certificate passes only without a marker
  anywhere and over a verified handshake.
- The probe's check-2 line now names the issuer on a pass too. A reader of the JSON line sees escaped quotes.
- A Let's Encrypt renaming that drops the `(STAGING)` marker from every name, or changes the issuing organisation,
  makes check 2 fail on that CA: a visible fail, never a silent pass.
- What stays live-unverified: the probe on `es-vm`'s current staging certificate after this lands (AC-7,
  D-M4c.9d-1), and on the production certificate at H18 item 5.

## Alternatives considered

- **Swap the staging organisation to "Let's Encrypt".** Rejected: both expectations would accept the same issuer.
- **Match the common name's marker only** (where the current hierarchy puts it). Rejected: the older hierarchy, still
  documented, carries it in the organisation, and the next may move it again.
- **Check the served chain** (`SSLSocket.get_unverified_chain`, Python 3.13+; the VM's `debian-13` ships 3.13), so
  that staging also reads its intermediate and root. Left out for scope only: the leaf's issuer is the intermediate,
  and production's root is already proved by the verified handshake. A later hardening.
- **Keep `_env_value` for `/etc/es/host.env`.** Rejected: it takes the first of two lines and strips only `"`, so after
  RB-11 step 3 the probe could expect one CA while Compose runs the other.

## Revisit trigger

- Let's Encrypt changes its issuing organisation, drops the `(STAGING)` marker, or retires the cross-signs that make
  the production default chains verify.
- HUMAN-H18 item 4's or item 5's probe fails check 2 on a certificate the CA's pages say is the expected CA's.
- `/etc/es/host.env` gains a value with `$` or spanning lines, or Compose changes its duplicate-key reading.
