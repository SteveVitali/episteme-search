# ADR-008: M0.7: `canonicalize()` as the one identity function, the versioned dedup configuration, and the recapture classifier's interface

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.7
- **Requirement ids:** REQ-A1-04, REQ-A1-06, REQ-A3-01, REQ-A3-02, REQ-A3-08, REQ-C3-11, REQ-C3-12 (and REQ-C1-26's clause "no sketch is written while rung 3 is off")
- **Spec:** Part 04 §4.8, §4.9; Part 03 §3.3, §3.7

## Context
M0.7 ports the canonicalizer and the dedup ladder from Episteme-r2 at the commit HUMAN-H21 pins (`7f69402d`). The
contract assigns this ticket three decisions: `canonicalize()` as the one identity function (M2.1's EP-03 calls it);
the versioned dedup configuration, including `dedup.rung3_enabled`; and the interface of the recapture classifier,
whose effects M0.8 applies. The port is Scala on the JVM. Several of its mechanisms (the URI parser, the IDN library,
the shingle hash, the redirect follower, the band index) have no direct Python counterpart. Where §4.8 or §4.9 is
silent, a choice is needed. Where the spec and the port differ, the spec governs.

## Decision
1. **One identity function** (`es/ingest/canon.py`). `canonicalize(raw)` uses `default_canonicalizer()`, which reads
   the bundled suffix list and `config/url_canon.toml` (its one reader is `es/config/url_canon.py`). It returns a
   `CanonicalUrl`: `url`, `url_key`, `url_key_hash` (through `es.ids`), the registrable domain and the version.
   `UrlCanonicalizer.link` applies the `rel=canonical` rule. `UrlCanonicalizer.identity(fetched_url, canonical_href)`
   is ingest's call: the adopted canonical, else the fetched URL canonicalized, with `fetched_url` kept as captured and
   any `syndicates_from` hint. `register_url_canon_vid` registers the version in `pipeline_versions`
   (component `url_canon`). A test checks that no other module under `es/` defines `canonicalize` or carries the
   deny-list. `config/url_canon.toml` has no `id_params` rule at launch.
2. **Port adaptations of the canonicalizer.**
   - The port's six redirect-chain assertions are not ported. §4.8 "Redirects" says none arise, because CC-NEWS stores
     final responses. The other 38 assertions of `UrlCanonicalizerSpec` are ported case for case.
   - The port refused a URL with no `source_key`. Here the key's registrable domain may be `None`, and nothing is
     refused for that, because §4.8 has no such rule. The ported `source_key` assertion reads the registrable domain
     the key is built from.
   - The port's validity check was `java.net.URI` (RFC 2396 with RFC 2732's brackets). It is emulated by character
     sets: path, query (brackets allowed only in the query), a well-formed escape, and the parser's "other" class
     (non-ASCII, not a control, not a space). A non-numeric port is refused. Java's parser would fall back to a
     registry authority and key it.
   - A bracketed IPv6 host is refused (the host character set has no brackets). CC-NEWS records name hosts, and an
     address literal is no article identity.
   - A relative `href` resolves with `urllib.parse.urljoin` (RFC 3986 §5.2), not `java.net.URI.resolve` (RFC 2396).
     The two can differ on edge references: here an empty `href` resolves to the page itself, and excess `..`
     segments stop at the root.
   - The root rule compares paths across the hosts of one registrable domain, so a section root on a sibling host
     (`www.example.com/politics` for `example.com/politics/…/story`) is refused like one on the page's own host. A host
     with no registrable domain (an address, an unlisted suffix) is the same site only as itself.
   - IDN to ASCII uses Python's IDNA 2003 codec. This is the same standard as `java.net.IDN`, and unassigned code points
     are allowed as `ALLOW_UNASSIGNED` allows them.
   - `identity` has no AMP flag, because S4 does not report one. A page served from an AMP cache
     (`ampproject.org`, `bing-amp.com`) is an AMP page, since a cache serves nothing else. For any other page the flag
     cannot change the outcome. `link` keeps the port's `amp` and `status` parameters so the ported cases run; ingest
     never knows a status.
3. **The versioned dedup configuration** (`config/dedup.toml`, read only by `es/config/dedup.py`). `version`,
   `rung3_enabled = false` and the port's seeds live in it: 5-word shingles, 600-character quotes, 20 prose shingles,
   64 values in 16 bands, distance 3, 7 days, 500 candidates, 0.70, 0.80, 0.50 and 0.85. The version names the values.
   The loader refuses `dedup@1` with any value other than `DEDUP_1`, so switching rung 3 on or retuning a value needs a
   new version. `es.config.dedup.VERSIONS` pins every version's values: the loader refuses a version it does not pin,
   or a file whose values differ from the pinned ones, so a new version is a reviewed code change as well as a file
   change. `dedup_vid` is `pipeline_versions` component `dedup`, and review pairs carry it.
4. **Fingerprint construction.** The spec fixes the construction and "a fixed seed", not the hash function. The port
   hashed shingles with murmur3, from a library this project does not carry. Shingles here are BLAKE2b-64 with a fixed
   personalization. The MinHash family is multiply-shift, `(a·x + b mod 2⁶⁴) >> 32`, with `a` and `b` taken from
   SHA-256 of a fixed seed string. Each band's four values are hashed to a signed 32-bit integer together with the
   band's position, so the GIN overlap lookup can only match a band at the same position. Quote spans are found on the
   normalized text, since every fingerprint is a pure function of it. The port's pattern (no line break inside a
   quote) is kept, but normalized text has no line breaks, so a quote that crosses a paragraph break, up to 600
   characters, is found here. Pinned vectors guard the construction: any change to them needs a new `dedup` version.
5. **The exact decision** (rung 3 only, `es.ingest.dedup.decide`). Containment counts only when both sides have 20
   prose shingles. The hint multiplies both thresholds, never the review floor. The order follows the port: link, then
   review (larger prose measure ≥ 0.50), then `common_source_overlap`. The test for `common_source_overlap` is the
   spec's: the raw shingle sets meet the thresholds. The port tested raw sets at or above the review floor.
6. **The hint's direction.** Nothing stores a document's `syndicates_from` hint (0001 has no column for it). So the
   0.85 factor applies when the new document's `rel=canonical` names the candidate's `url_key`. The reverse direction
   (a stored document naming the new one) is not available. Rung 3 is off at launch. DEFERRALS D-M0.7-2 owes the
   reverse direction to the decision to switch rung 3 on.
7. **The ladder's database half** (`es/db/dedup.py`, async, called inside M0.8's batch transaction after the document's
   insert).
   - Candidates are documents not `removed`, sharing a 16-bit block of `simhash64`. The predicates are written as 0001's
     expression indexes.
   - Rung 3, when on, writes the sketch whatever rungs 1 and 2 found, then judges its banded candidates except those
     rung 1 or 2 already matched: a pair is judged once, by its lowest rung. The 500 cap takes candidates in
     `document_id` order.
   - The winner is the lowest rung, then the smallest `(published_at, crawled_at, document_id)`. The new document joins
     the winner's group, under a row lock on the group (when there is one) and then the winner, the order
     `purge_documents` takes them in, re-read until the two agree. The ladder runs after the job fence, the rights lock
     and the clock (§3.4's O2), so it is the only ladder writer at a time. The first link creates a group with id
     `uuidv7()`. The election runs again, the canonical flag and `member_count` are rewritten, and `sync_search_rows`
     runs over the group.
   - The election puts a `removed` member last, as `purge_documents` elects an heir. A document already in a group is
     left where it is.
8. **The recapture classifier's interface.** `classify_recapture` is pure. It takes the capture's fingerprints and
   crawl time, and the reference and stored times that `recapture_reference` reads (`doc_embeddings` when the document
   has a vector, else `documents`). It returns the class, an action and the `first_seen_at` to keep.
   - The actions are `none`, `replace` (a later material capture) and `first_seen_only` (a capture not later than the
     stored one; equal times change nothing).
   - M0.8 applies `replace`'s effects in its batch transaction. P3 runs on every capture, whatever the class.
9. **Sketch text.** A guard-failed capture is sketched on title plus description (§4.9). So is a capture that supplied
   no body at all, because nothing else is available.
10. **Fixtures.** M0.7's pages draw on their own invented syllable lexicon. M0.5's shared vocabulary repeats whole
    sentences across stories, which would make unrelated fixtures near duplicates.

## Consequences
- EP-03 (M2.1) and ingest key URLs through one function. An `id_params` rule changes only that host's version.
- A Python Simhash or MinHash is not bit-compatible with the port's. Fingerprints are computed and compared only
  inside this system, and the pinned vectors make the construction a versioned contract.
- While rung 3 is off, no MinHash is computed and both rung-3 tables stay empty. A test fails if a MinHash is computed.
- The reverse hint direction is lost until a column stores the hint (item 6).
- The size: about 1,210 product and configuration lines and 1,500 test and support lines, excluding the authored
  fixture pages and the manifest. That is over the 1,300 budget; the ticket is not split. The ladder, the
  fingerprints and the canonicalizer are one seam that M0.8 consumes whole.

## Alternatives considered
- **A murmur3 dependency, for bit compatibility with the port.** This would add a dependency, and the port's stored
  fingerprints are never compared with these.
- **Dedup values as policy rows or environment settings.** The spec wants versioned configuration with a version that
  review pairs carry. A reviewed file whose version names its values fits that; a mutable row does not.
- **A `syndicates_from` column now.** That needs a migration, which I-7 rules out for this ticket. Rung 3 is off.
- **Following the port's `common_source_overlap` test** (raw measure ≥ the floor). The spec states its own test.

## Revisit trigger
Before rung 3 is switched on (§10.7; REQ-D3-27): decide whether to store the `syndicates_from` hint, so the 0.85 factor
applies both ways, and validate the seeds on the near-duplicate tuning set. Also when S4 begins to report an AMP flag,
or when a host's `id_params` rule is first needed.
