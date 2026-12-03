# ADR-005: M0.4: the domain types, the test registry, the detector inputs, the shared helpers, and the registry and rights rules left open

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.4
- **Requirement ids:** REQ-A1-07, REQ-A2-01, REQ-A2-02, REQ-A2-03, REQ-A2-05, REQ-A2-07, REQ-A2-09, REQ-A3-09,
  REQ-B2-07, REQ-B2-09, REQ-B2-12, REQ-B2-13, REQ-B2-14, REQ-B2-15, REQ-B2-16, REQ-B2-17, REQ-C1-09, REQ-C1-10,
  REQ-C3-13, REQ-C3-21
- **Spec:** Part 02 §2.4 to §2.8; Part 03 §3.2.1, §3.4, §3.5.2, §3.12; Part 04 §4.5, §4.10; Part 11 §11.3, §11.4.4

## Context
M0.4 lands the outlet registry and the P3 rights resolution. Its contract (Notes) names the decisions it owns: the
`es/domain/` types of §3.12; the test registry; the detector-input boundary with M0.6; the `pipeline_versions`
helper; the rights lock helper; the `audit_log` helper. The spec fixes the rules (§2.4's refusals, §2.5's signal
table and composition, §2.6's reason order, §4.10's table) and the ported sources fix the parser cases, the 14 wire
agencies and the access markers (Episteme-r2 at the commit HUMAN-H21 pins). It leaves open how the types carry what
§3.12 names without fields, how a stored record stays replayable, how a few edge cases resolve, and where the
registry files live in the image.

## Decision
1. **Domain types** (`es/domain/rights.py`, `es/domain/observation.py`). Enums carry 0001's labels in 0001's order
   (a test parses the migration). `Observation`, `Tombstone`, `Origin` and `Fingerprints` have exactly §3.12's fields.
   §3.12 names `RightsSignal` and `RightsBlock` without fields: `RightsSignal` is (`kind`, `value`, `channel`,
   `observed_at`) with `channel` one of §2.5's six (registry, header, meta, jsonld, dom, adapter) and an aware time;
   `RightsBlock` is (`ai_input`, `teaser_only`, `observed_at`), the two facts §2.5 reads from an adapter's block.
   `Origin.origin_ref` is `(str, int)`: path and offset, or id and version.
2. **Everything that decides is a stored signal.** Detector outcomes (wire `<agency>:<basis>`, access
   `<access>:<basis>`), a failed quality guard and an adapter's block are `RightsSignal`s too, so
   `documents.rights_signals` (a JSON list, empty when there is none) is the whole input of a replay. The registry
   row's evidence is stored with channel `registry` (observed at `robots_checked_at`, or at the version's
   `loaded_at` for a row never read); a replay re-derives it from the row at the stored `registry_version`, and a
   merge keeps only the newer version's registry evidence, and its deciding evidence for each axis is the first, by
   signal order, whose signal survives the merge. A signal that decided an axis carries `decides: [axis]`, so the
   deciding evidence (signal, channel, time) is one JSON path query away (REQ-A2-09).
3. **The resolver** (`es/ingest/rights.py`) is pure: `resolve(outlet, signals, rights_vid, suppressions,
   blurb_max_chars)`; `merge` is the most restrictive of two records (commutative, associative, never loosens);
   `replay` is `resolve` from stored signals. The rules version is `pipeline_versions` (`rights`, `rights/1`). An
   unclassified outlet (`rights_class` None) resolves as `metadata_only`. The index axis and a `remove` suppression
   and `crawl_blocked` are an ingest decision (`signal_optout`, `suppressed`, `crawl_blocked`), never a column.
   `blurb_max_chars` is passed through (0, N or None, never negative; §2.3): M0.6 derives it from the
   `nosnippet`/`max-snippet` signals the parsers keep.
4. **Page RSL.** §2.5 makes an RSL prohibition or unparsed terms tighten the *registry row*; REQ-A1-07 lets an RSL
   prohibition exclude a page. A page or header `rsl_terms` prohibition of AI input denies with basis
   `page_signal`; an unparsed RSL licence on a page is recorded only (nothing reads its terms, and §2.5 names the
   row rule only).
5. **Registry evidence tightens the explicit class.** A row's stored class is the most restrictive of its explicit
   `rights_class` and what its robots evidence gives (REQ-A2-05: `ai-input=no` on any line, an RSL prohibition, a
   `License:` URL). For version 1 and 2 this changes no row.
6. **The loader** (`es/registry/loader.py`). A loosening row refuses the **whole load**, not just the row, so a stored
   registry version is always exactly its committed file (replay purity). Loading a stored version with the same
   SHA-256 is a no-op; a different file under a stored number, or a number below the newest, is refused. Every row of
   the file is upserted with the new `registry_version`; a domain missing from the file keeps its row. One
   `audit_log` row per inserted (`registry.load`) or changed (`registry.update`) outlet, holding the changed columns
   only. `crawl_blocked` is OR-ed with the stored flag; `blurb_off` and `summary_disabled` are never columns of a
   registry file and are carried over. A tightened outlet's documents are re-resolved from their stored signals and
   the outlet row now, merged with what they had, then `sync_search_rows` and the summary delete run; `status` is
   untouched. `reresolve_outlet` is public so M1.3's audited `outlet flag` command reuses it. A domain must be lower
   case without a trailing dot (one spelling per host, so the duplicate refusal matches the database's key). A version
   that newly gives a stored outlet `search=no`/`index=no` removes nothing here: the removal is a `signal_optout`
   suppression, M1.7b's (D-M0.4-1).
7. **Pre-filter order.** No row → `unlisted`; not in scope → `denylisted`; in scope and `crawl_blocked` →
   `crawl_blocked`; else `allowlisted`. Three out-of-scope rows of version 1 also disallow CCBot; they count as
   `denylisted`.
8. **Host match and the suffix list.** `tldextract` with `suffix_list_urls=()` and `cache_dir=None` (nothing fetched
   or written); the snapshot identity `tldextract-<release>/sha256:<file digest>` is registered as component
   `public_suffix_list` at every load.
9. **The test registry** (`tests/fixtures/registry/test-outlets.csv`, `tests/support/registry.py`): twelve synthetic
   outlets over reserved names (`*.example`, `*.test`) covering every outcome and class, with no observation dates.
   Its matcher adds the reserved TLDs as suffixes so the registrable-domain step works on reserved names; the
   production matcher never does.
10. **Detector inputs** (the boundary with M0.6, `es/ingest/detect.py`): `WireInputs(providers, bylines, lead,
    footer)` and `AccessInputs(accessible_for_free, paywalled_part, dom_attributes, visible_text)`; M0.6 fills them
    from its head and DOM parse. The marker rule matches `class`/`id` values as Episteme's `classTokens` does. The
    **AP footer** is the one rule not in `AccessRouting.scala` at the pin (§4.10 and REQ-A2-03 add it): a copyright
    notice naming the Associated Press (`copyright|©|(c)`, an optional year, "Associated Press"), checked after JSON-LD,
    byline and dateline.
11. **Named-bot meta.** A meta element is read as robots directives when its name is `robots`, ends in `bot`, or is one
    of the AI-crawler user agents the registry's robots evidence names that lack that ending (`google-extended` …).
12. **Shared helpers.** `es/db/versions.py` (`ensure_version`: look up, insert a missing pair, never update; it
    looks up first because a conflicting insert still draws a `smallint` identity value); `es/db/rights_lock.py`
    (key = ASCII "es.right"; exclusive or shared `pg_advisory_xact_lock`; inside a fenced step it records
    `LockStage.RIGHTS`, so it refuses after the clock; outside one it refuses an autocommit call outside a transaction);
    `es/db/audit.py` (`write_audit`, in the caller's transaction, no empty field). Each has a sync twin for `es-admin`.
13. **Registry files in the image.** `data/registry/us-outlets-v<n>.csv`; the app image copies `data/` (`.dockerignore`
    allow-list and one `COPY`), and an image test parses version 2 offline inside it.
14. **Personal-data scanner** (`es/ingest/personal_data.py`): broad patterns for email, North American telephone and
    US postal address; a finding names the field and kind, never the value.

## Consequences
- Later tickets import one set of types and one resolver; M0.6 supplies inputs and owns no rights rule; M0.8 stores
  `RightsRecord.columns()` and takes the rights lock shared through the helper; M1.3 and M1.7b take it exclusively.
- A replay needs the committed registry file of the stored version; files are never edited (a new version is a new file).
- The loader writes rows one statement at a time (439 upserts and audit rows): about a second locally, fine for an
  operator command run a few times a year.
- The scanner over-reports by design; M0.8's fixture scan expects zero findings on synthetic metadata.

## Alternatives considered
- Refusing only the loosening row: leaves a stored version that differs from its file, so a replay at that version
  could disagree with the stored outlet row. Rejected.
- Treating the reserved TLDs as suffixes in production too: harmless for real hosts, but a deviation from "the bundled
  list"; the test registry carries it instead.
- Storing the deciding evidence in a separate column: 0001 has none and the ticket forbids new fields; the `decides`
  mark inside `rights_signals` keeps it in the stored record.
- Re-deriving the AP footer from nothing: refused by the contract; the rule is the narrowest form of the notice the
  research counted, and a realism test at M0.6 (locator fixtures) can widen it as a new `rights_vid`.

## Revisit trigger
A registry file gains operator-flag columns (`summary_disabled`, `blurb_off`); §3.12 gains fields for `RightsSignal` or
`RightsBlock`; M0.6's realism tests show the AP footer rule or the named-bot list missing or mis-firing; a page-level
RSL licence is seen in the corpus; or the loader's row-at-a-time writes become a measured problem.
