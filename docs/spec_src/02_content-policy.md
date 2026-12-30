# Part 02 — Content, rights and legal policy

This part states what the service may store, show, send to a vendor and keep, and how content is removed. It is an
engineering policy, not legal advice; it rests on operator rulings, Q-40 first (§2.15). "O1" marks a point no note
settles; "O2" one that the review decided.

**Rules owned here:** the tables `outlets`, `outlet_registry_versions`, `suppressions`, `audit_log` and
`legal_requests` (columns in 0001 only, Part 03 §3.2), and the `policy_config` keys of §2.3 and §2.10.

| Term | Meaning |
|---|---|
| body | the extracted article text in `document_texts`; never shown |
| declared description | `documents.publisher_description`: the publisher's own JSON-LD, Open Graph or meta description |
| blurb | the declared description when it is shown, as the response field `publisher_blurb` |
| document text | a body, or a headline or declared description used as model input |
| query text | a caller's `q`, `question` or monitor query |
| teaser-only | `content_class = 'teaser_only'`: metadata and declared description, no body (§2.6) |

## 2.1 The display contract and the one projection

Documents reach the outside world only through **one display projection**: one function and one set of response models
(`DocumentCard` and `Document`, Part 01 §1.9) shared by REST, SSE, MCP, webhook payloads, the console and problem
bodies. The projection reads `listable_documents` and has no field that could carry a body. A field-level check in
each endpoint would fail at the first forgotten path (05_B2 D1).

| Content | Source | Verbatim publisher text | Emitted when |
|---|---|---|---|
| Headline | page metadata (Part 04 §4.7) | yes, a title | the document is listable |
| Outlet name, canonical URL, named dates, section, language | registry, page metadata | labels only | listable |
| Byline names | page metadata | names only, never contact details | listable |
| Blurb | declared description | **yes** | only under §2.3; null otherwise |
| AI summary | Claude, on demand | no (§2.2) | the document is LLM-eligible (§2.5) and a valid cached row exists |
| Answer prose and citations (headline, outlet, URL) | Claude | no (§2.2) | every pack document is LLM-eligible |
| Ids, ranks, scores, counts, clocks, the effective `ai_input`, provenance | computed | no | always |
| Caller's own text (`q`, `question`, monitor name and query) | the caller | no | echoed to that caller only |
| Body, lede, passages, highlights, body snippets, raw HTML | — | — | **never** |
| Image or thumbnail URLs, embedding vectors, raw rights signals | — | — | **never** |

- **Verbatim classes.** Each response field has exactly one class, declared in Part 01 §1.9. Only the `metadata` and
  `publisher_blurb` classes may hold publisher text. `metadata` values equal the stored metadata byte for byte.
- **Generated text.** Class `generated` passes §2.2 before it leaves the server or enters a cache.
- **Server text.** Notices, problem details, log lines and audit rows are server templates. They may name parameters
  and ids, never document text.
- **Failure.** A response that fails its own schema or class check is withheld: `contract-violation` (Part 01 §1.7).
- **Proof.** One canary suite (Part 11 §11.5) plants unique tokens in every class of text and secret and checks every
  endpoint, tool, event, console route and log sink.

## 2.2 The verbatim guard (k = 10)

There are two quantities (05_B2 D2):

- **Deliberate display:** 0 characters of body text, always. Nothing in §2.1 can carry any.
- **Incidental overlap in generated prose:** no generated unit shares a run of **k = 10** or more consecutive
  normalized words with the body or the declared description of **any** document in that call's pack, cited or not. A
  run that lies wholly inside the same document's headline does not count.

The normalizer is one shared function, defined with the fixtures G1 to G12 in Part 10 §10.11.

```text
grams(t, k) = the set of k-word windows of words(normalize(t))      # one word sequence; sentence ends do not split it

violates(text, pack, k) =
    exists d in pack, source in (d.body, d.publisher_description):
        (grams(text, k) ∩ grams(source, k)) − grams(d.title, k)  is not empty
```

- **What is tested** is the served text, so a run that crosses two units counts: for an Ask unit, the last k − 1 words
  already served in that turn followed by the unit (the earlier words passed, so a hit involves the new unit); for a
  summary, its lines joined with one space. Fixture G12 is a copied run split over two short units.

- The set form is normative, so the product and the independent second implementation in evaluation give one verdict
  (O1). A body and a description are tested separately; no window spans the two.
- Names, official titles and lists get no exemption. Fixture G10 records that known cost.
- The guard calls no model. Prompts also tell Claude to paraphrase and never quote, reported speech included, but the
  guard alone decides.

| Output | On a violation |
|---|---|
| Ask unit (JSON or SSE) | the unit is dropped before it is served and counted as `answer_gate_drops{reason="verbatim"}`; the turn-level outcome is Part 06 §6.5 and §6.6 |
| Summary | one regeneration with the stricter instruction "Rephrase every sentence completely; reuse no phrase longer than five words from the document"; a second violation answers 409 `summary-not-available`, reason `quality_gate_failed`; no text is cached (Part 06 §6.8) |

**Versioning.** `guard_version` is the `pipeline_versions` id of component `guard` whose version string names k and
the normalizer version (O1). A change of either writes a new row. A cached summary whose `guard_version` is not
current is invalid at read (Part 06 §6.8).

Measured rates are in Part 10 §10.11; the launch threshold (drops ≤ 2% of Ask units) is Part 06 §6.13's. k stays 10
(Q-53). If prompt revision at M3 cannot meet the threshold, the operator is asked. Ten words is longer than most
titles and names and shorter than a copied sentence; it is an accepted default, not a legal threshold (C-3, §2.15).

## 2.3 Publisher blurb and audited policy configuration

**The blurb is built, guarded and off** (Q-22). It turns on only by a later operator ruling (Q-40).

*Extraction.* The declared description is the first non-empty value among JSON-LD `description`, `og:description` and
`meta[name=description]`, cut to 300 characters at a word boundary (Part 04 §4.7). The first paragraph is never a
fallback. The description is stored, indexed, embedded and, for full-text documents, given to Claude whatever the
switch says; that is why §2.2 covers it. `documents.blurb_max_chars` holds the most restrictive snippet directive over
meta robots and `X-Robots-Tag`: `nosnippet` gives 0, `max-snippet:N` gives N, and `max-snippet:-1` or no directive
gives null.

*Display.*

```text
blurb(doc, outlet, cfg) =
    null   if not cfg.display_publisher_description
    null   if doc.publisher_description is null or outlet.blurb_off or not doc.blurb_allowed
    cap  = min(cfg.blurb_cap_chars, doc.blurb_max_chars, where a null blurb_max_chars sets no limit)
    null   if cap = 0
    doc.publisher_description cut to cap characters at a word boundary, the ellipsis included in the cap
    null   if nothing is left
```

- The field is always present, null while off, and separate from the AI summary. The docs label it the publisher's own
  text, next to the link. With the switch off, no page or legal text mentions a blurb.
- `outlets.blurb_off` and `documents.blurb_allowed` are the per-outlet, per-host and per-URL off switches (§2.8). A
  publisher's request for either needs only §2.9's check.
- Both switch states are tested from M1, and only the audited operator command writes the switch (Part 11 §11.5).
- **Switch-on steps, after a recorded ruling:** a blurb-overlap report over the live corpus; the audited change; the
  canary suite's description row then allows the blurb; new privacy and terms text under §2.14's notice rule; a
  changelog entry. The API version does not change (15_E1 D17).

**Policy configuration.** `policy_config` holds operator policy. It is audited and part of the hourly user-state copy.
Volatile state lives in `instance_state` (Part 03 §3.2).

| Key | Type | Seed | Rule |
|---|---|---|---|
| `display_publisher_description` | boolean | `false` | changes only after a recorded operator ruling |
| `blurb_cap_chars` (O1: name) | integer, 0 to 300 | 300 | a value above 300 would need new extraction; refused |
| `verbatim_guard_k` (O1: name) | integer | 10 | changes only by operator ruling (Q-53) |
| `voyage_training_opt_out_at` | UTC timestamp | unset | §2.10; unset means no Voyage call |
| `window_days` | — | — | Part 03 §3.5 |

The audited operator command (Part 08 §8.12) validates the key, its type and its range. In one transaction it updates
the value, `version + 1`, `changed_by` and `changed_at`, and inserts the `audit_log` row with the old and new values
and the reason. A change of `verbatim_guard_k` also inserts the new `guard` version row. A change that restricts what
is shown, the global switch-off (`display_publisher_description` set to false), a lower `blurb_cap_chars` or a lower
`verbatim_guard_k` (a stricter guard, §2.2), also saves a `restrict_policy` safety record from M4c, and a failed
upload fails the command unless the operator repeats it with the audited `--mirror-later` (Part 03 §3.11.1, Part 08
§8.12; Q-90). Switching the blurb on, raising the cap or `verbatim_guard_k`, and a change to any other key wait for the
hourly copy. A lower `window_days` is among them: it is a capacity change (RB-8) that protects no person or publisher
(Q-86, O2). Nothing else writes the table after seeding from `config/policy_defaults.toml` (Part 03 §3.2): the restore
gate applies a `restrict_policy` record by calling this command's write function, without the ruling check and without
a safety record, so that function stays the switch's only writer (REQ-E1-17). The keys are read at request time. The
other periods of §2.12 are reviewed code or infrastructure configuration; a change to one also changes the privacy
text.

## 2.4 Outlet registry, scope, admission policy

**The list is the scope.** A page is US news when its host maps to an in-scope registry row and its language is
English. No rule without a list had both high precision and high recall on the sample (02_A2 F3).

| Registry fact | Value | Evidence |
|---|---|---|
| Rows in version 1 (`docs/research/data/us-outlets.csv`) | 439: 426 in scope, 13 out | measured |
| In-scope rows by scope | 191 local, 155 national, 55 government, 22 state, 3 wire | measured |
| Out of scope | 6 non-English outlets (Q-32), 4 aggregators (Q-31), 3 others (video, content site, newsletter platform) | measured |
| Rows with CCBot disallowed (seed of `crawl_blocked`) | 64, of which 61 in scope, so 365 in-scope rows can contribute; 126 unknown are not blocked | measured |
| `metadata_only` rows | 6: `apnews.com`, `reuters.com`, `upi.com` (wire); `theatlantic.com`, `cookpolitical.com` (`ai-input=no`); `thedailybeast.com` (unparsed RSL license) | measured |
| Robots evidence | read once, 2026-12-01; 82 in-scope hosts were unreachable and keep their row's class | measured |

**Loading.** A registry version is a committed CSV file. `outlet_registry_versions` records its number, SHA-256, row
count and load time. The loader maps CSV columns to the `outlets` columns of the same meaning. `crawl_blocked` is true
exactly when `ccbot_disallowed` is `yes`. Sample-statistics columns stay in the file. The loader:

1. refuses the whole file if a row has no explicit `rights_class`, an unknown `scope`, a duplicate domain, or an
   in-scope domain that version 1 does not have in scope (Q-51: the 426 rows never grow);
2. refuses a row that loosens the current one: `metadata_only` to `llm_input_ok`, or `in_scope` from `no` to `yes`. A
   version may only deny or tighten (S-34);
3. in one transaction, which takes the rights lock (§2.8) exclusively first, inserts the version row, upserts the
   outlets, re-resolves every stored document of a tightened outlet (§2.5), deletes their summaries, writes one audit row
   per changed outlet, and, from M4c, saves one safety record per tightened outlet (Part 03 §3.5.2, §3.11.1).

A load sets `crawl_blocked`, `blurb_off` and `summary_disabled` but never clears them, because an audited operator
command may have set them on a publisher's request (O1). Only the audited `outlet flag` command (Part 08 §8.12) clears
such a flag; setting or clearing one re-resolves the outlet's documents as step 3 does, and setting one saves the same
safety record. Version 2 adds `marketbeat.com` to the denylist (Part 04 §4.5). An outlet that leaves scope stops ingest;
its stored documents stay until they expire or a host suppression removes them (O1).

**The operator's load.** `es-admin registry load <n>` (Part 08 §8.12) runs the loader on version `n`'s committed file
in the release image. A refusal exits and names it; a version already stored with the same SHA-256 changes nothing.
A database starts with no version, so production loads the committed versions in order from version 1, before its
first backfill. While no version is stored, no file is read: an `ingest_file` job fails with `registry_missing` and
leaves its file as it was, and the backfill commands refuse (Part 04 §4.14; Q-110).

**Host match.** A host resolves by exact host, then without a leading `www.`, then by registrable domain under the
Public Suffix List snapshot pinned in the image. No match is "unlisted", and unlisted pages are never admitted.

**Admission policy** (checks, order and counters: Part 04 §4.5): the row is in scope and not `crawl_blocked`; the page
is English; no active `remove` suppression matches its URL, host or path prefix; no `search=no` or `index=no` signal;
its window date lies inside `window_days`. There is no publisher fetch, feed poll, robots read or candidate report
(Q-42, Q-51).

**Scope as metadata.** `outlets.scope` reaches a document through its outlet and reaches the API through the source's
`home_jurisdiction` level (Part 01 §1.9).

## 2.5 Rights resolution and the AI-use gate

The posture is "match Episteme" (Q-34): a document stays searchable, and only an explicit AI-input reservation, a
teaser-only class or an operator or publisher decision keeps it out of Claude. Embedding and reranking are search
uses; every admitted document gets them, whatever its `ai_input` (Q-35, Q-63).

**The rights record** is a set of columns on `documents`: `content_class`, `teaser_reason`, `ai_input`,
`ai_input_basis`, `blurb_allowed`, `blurb_max_chars`, `rights_signals`, `registry_version` and `rights_vid`, joined to
the outlet's `rights_class`, `crawl_blocked`, `summary_disabled` and `blurb_off`. It is a pure function of the
registry version, the rules version (`rights_vid`), the raw signals and the active suppressions, so it can be
replayed. `rights_signals` keeps each raw signal with its channel (registry, header, meta, JSON-LD, DOM, adapter) and
observation time. 0001 makes every column except `rights_signals` NOT NULL, or null by design. Publication refuses a
document whose `rights_signals` is null, and an unpublished document is unreadable.

**Signals** (detection and measured shares: Part 04 §4.10):

| Signal | Where read | Effect |
|---|---|---|
| Outlet `rights_class = metadata_only` | registry | `ai_input = deny`, basis `outlet` |
| Outlet `crawl_blocked` | registry, or a publisher request | no ingest; stored documents stay listable with `ai_input = deny`, basis `outlet`; summaries deleted |
| Outlet `summary_disabled` | operator (§2.9) | `ai_input = deny`, basis `operator`; summaries deleted |
| `noai` | meta robots, a named-bot meta, `X-Robots-Tag` | `ai_input = deny`, basis `page_signal` |
| `Content-Signal` with `ai-input`, `ai-use`, `ai`, `genai` or `inference` = `no` | page or response header | `ai_input = deny`, basis `page_signal` |
| `ai_off` suppression | §2.8 | `ai_input = deny`, basis `suppression` |
| Adapter rights block denying AI input | Episteme adapter | `ai_input = deny`, basis `adapter_rights` |
| `Content-Signal` `search=no` or `index=no` | registry, page or response header | not ingested; a stored document is removed, basis `signal_optout` |
| Wire, paywall, metered or registration markers; failed quality guard; adapter teaser flag | page; Part 04 §4.6; adapter | `teaser_only` (§2.6) |
| `nosnippet`, `max-snippet:N` | meta robots, `X-Robots-Tag` | `blurb_max_chars` (§2.3) |
| TDMRep reservation; `ai-train=no`; the Cloudflare extension `use=reference` or `use=immediate`; `noimageai`; `noindex`; `noarchive`; robots groups naming AI crawlers; `LLM-Policy` | page, header, registry evidence | **recorded only** |
| No signal | — | `ai_input = allow`, basis `default` |

**Registry evidence.** Robots-level signals were read once into the registry. Across conflicting `Content-Signal`
lines the most restrictive wins. An explicit `ai-input=no`, an RSL prohibition or an RSL license that was not parsed
makes the row `metadata_only`. Nothing re-reads `robots.txt` or `tdmrep.json` (Q-42). A host that was never read keeps
its row's explicit class, since a CC-NEWS capture itself shows that CCBot was allowed at fetch time.

**Composition.**

- Any deny wins. When several apply, the stored basis is the first of: `suppression`, `operator`, `adapter_rights`,
  `outlet`, `page_signal` (O1).
- A teaser class and `ai_input` are independent. A teaser-only document of an ordinary outlet has `ai_input = allow`
  and still never reaches Claude, because the gate also requires `fulltext`.
- Every capture is resolved, including one whose text is unchanged. The stored document keeps the most restrictive
  result over all its captures, so the outcome does not depend on capture order. A tightening applies in the same
  transaction as the rest of that capture, through `sync_search_rows`, and deletes the document's summary (O1).
- Nothing loosens a document automatically. A lift (§2.8) or an audited operator command re-resolves its scope.
- The Episteme adapter carries Episteme's per-document rights block. The effective rights are the most restrictive of
  that block and this service's own reads.

**The AI-use gate.** Two mechanisms, both fail closed:

1. One module builds prompts and calls Claude. It reads document text only through the view `llm_eligible_documents`:
   live, inside the window, `fulltext`, `ai_input = allow`, and an outlet that is `llm_input_ok` and neither
   `summary_disabled` nor `crawl_blocked`. Summaries, Ask and the MCP tools that call them all pass through it.
2. The call function requires an attribution, the document ids with their `ai_input`, or an explicit declaration that
   the request carries no document content. It refuses a request with neither, before any budget reservation (Part 06
   §6.1).

A denied document is excluded from an Ask pack and reported as `ai-input-excluded`; a summary request for one answers
409 `summary-not-available`, reason `ai_input_denied` (Part 06). The gate covers Claude and, under §2.10, every
evaluation vendor. It does not cover Voyage.

## 2.6 Wire and paywalled pages: teaser only

Wire copy and paywalled, metered or registration pages keep metadata and the declared description only (Q-33). So do
pages whose extracted body fails the quality guard.

`teaser_reason` is one of `wire`, `paywall`, `metered`, `registration`, `extraction` (a failed quality guard, Part 04
§4.6) or `adapter` (delivered teaser-only by the Episteme adapter). Detection is Episteme's, ported in Part 04 §4.10:
declared metadata, bylines and datelines for 14 wire agencies; declared access, then DOM markers, for the rest. When
several apply, the stored reason is the first in the order listed. For every teaser-only document:

- no `document_texts` row exists. The transient body serves only the dedup sketches and `word_count` and is discarded
  with its record;
- search and similar documents use the headline and declared description, which are indexed and embedded;
- no summary and no Ask pack ever includes it, not even its headline or description (Part 06 §6.2). Ask reports
  `teaser-only-excluded`; a summary request answers 409 `summary-not-available`, reason `text_unavailable`.

## 2.7 Personal data in articles; provenance for put-back

- **No extraction of personal data.** No code extracts an email address, telephone number or postal address from
  article text into any field, and no profile of a person is built. Bylines are stored as document metadata only:
  values that contain `@` or `http`, or only digits, are dropped (Part 04 §4.7). Common Crawl's terms forbid
  harvesting personal information for use apart from the crawled content (05_B2 F1).
- **Provenance.** Every document records its WARC path, record offset, length and record id, and its adapter. No code
  rewrites or masks a document's origin URL.
- **Put-back pointer.** A `remove` of one document or URL copies the WARC path, offset and length into the suppression
  row, so a lift can re-read that single public-archive record (Part 04 §4.11). It is never stored for a
  `privacy_request` or a `legal_order`; a CHECK enforces that (Q-69).
- **The one erase (Q-73).** The command that records a `privacy_request` or `legal_order` suppression sets the three
  pointer columns of every other row with the same `scope_hash` to NULL, in the same transaction, with one
  `suppression.erase_pointer` audit row each. A trigger lets nothing else on those rows change and refuses the erase
  when no such suppression holds that `scope_hash`. While one is active, a later row for the same `scope_hash` stores
  no pointer. A demand with host scope has no `scope_hash` and erases nothing.

## 2.8 Suppression, removal, purge

One append-only log, one read-time predicate and one purge job do all removal. CHECKs, trigger and purge function:
Part 03 §3.6.

**A suppression** has a scope, an effect and a basis.

| Field | Values and rules |
|---|---|
| `scope` | `document`, `url_key`: matched by `scope_hash`, the first 16 bytes of SHA-256 of the `url_key`. `host`: the host and its subdomains. `host_prefix`: a host plus a path prefix that matches at a `/` boundary (O1 for both host rules) |
| `effect` | `remove`: not listable, then purged. `ai_off`: `ai_input = deny`. `blurb_off`: `blurb_allowed = false` |
| `basis` | `dmca_notice`, `publisher_request`, `legal_order`, `privacy_request`, `policy`, `signal_optout`, `crawl_blocked` |
| `actor`, `request_ref`, `reason` | who, the `legal_requests` id if any, and a short reason. They hold no URL, headline, article text or personal data, because the row outlives the content (O1) |
| `received_at`, `effective_at` | when the demand arrived; when the effect applies (the commit time) |
| `is_lift`, `lifts` | a lift is a new row that names the rows it lifts |

A row is **active** when it is not a lift, its `effective_at` has passed, and no lift row names it. UPDATE and DELETE
are refused by trigger, except DELETE by the retention job of §2.12 and the erase of §2.7.

**The rights lock.** One transaction-level advisory lock joins removal to ingest. A transaction that applies or lifts a
suppression, sets an outlet flag or loads a registry version takes it exclusively, first. A transaction that inserts
documents or rewrites their rights columns (the ingest batch, the single-record re-ingest, the merge) takes it shared,
right after its job fence, and then, in a new statement, re-reads the active suppressions and the outlets' flags and
applies them. Either the batch sees the committed row, or the suppression sees the committed document.

**Apply**, in one transaction that holds the rights lock:

1. insert the row, with the put-back pointer where §2.7 allows it, and run §2.7's erase where it applies;
2. find the stored documents in scope and apply the effect: `remove` sets `status = 'removed'` and `removed_at`;
   `ai_off` and `blurb_off` set their columns. Then call `sync_search_rows`, so `listable` changes in the same commit;
3. delete the summaries in scope (`remove` and `ai_off`). Under `blurb_off` the declared description stays stored as
   an index input, and is never shown: a stated departure from 05_B2 D7.3, which deleted it (Q-88);
4. write the `audit_log` row and, unless the row is a lift, its safety record. If the record cannot be uploaded, the
   transaction fails and the command reports it (Part 03 §3.11); the operator may then repeat the command with the
   audited `--mirror-later` (Part 08 §8.12, RB-12).

**Read.** Every candidate query filters on `listable` before its top-k cut. Hydration, later pages of a frozen set,
monitor matches, queued webhooks, polls, MCP, similar documents, summary-cache reads and the citations of each Ask
unit at the moment it is served re-check `listable_documents`. Three consequences:

- a unit that cites a document removed while the turn was running is dropped, and the final document list omits it
  (O1);
- no Answer cache exists. The only stored Answers are the 24-hour idempotency records (Part 01 §1.8). Before a replay
  the document ids in the stored response are re-checked; if one is no longer listable, the record is deleted and the
  request is handled as a first use (O1);
- a suppressed document answers exactly like an unknown id: 404, or an id in `ids-not-found`. HTTP 451 is never used,
  and no per-item notice reaches API users.

**Ingest** refuses a suppressed `url_key_hash` or host before storing anything, and counts the refusal; the check
repeats under the rights lock. An active `ai_off` or `blurb_off` applies to each newly admitted document in its scope.

**Purge.** Every 15 minutes `purge_documents` deletes removed documents: row, body, vectors, search rows, declared
description, summary and monitor matches, always within 24 h of `effective_at`. What remains is the suppression row:
hashed key or host, effect, basis and, where allowed, the put-back pointer. A `legal_requests` row separately keeps
what the requester sent (§2.12).

**Lift and put-back.** A lift recomputes its scope from the remaining active rows, the outlet and the stored signals.
A document removed less than 24 h ago and not yet purged returns. A purged one returns only by the single-record
re-ingest of Part 04 §4.11, under the same id, when the pointer exists. Without a pointer it returns only if CC-NEWS
captures it again. There is no purge hold and no §512(g) counter-notice procedure, because users host nothing here.

**Automatic rows.** `search=no` or `index=no` seen on a capture of a stored document writes a `remove` with basis
`signal_optout` and actor `system:ingest`. It stays until an operator lifts it (O1).

**Reconcile.** A nightly job compares the documents' flags with the active rows. It repairs drift in the restrictive
direction and raises `ops.alert`. A restore re-applies every suppression before the service opens (Part 03 §3.11).

## 2.9 Notices, publisher requests, AI-output reports, audit, transparency

**Intake is email** (Q-81, Q-86). `/legal` publishes the designated agent (while none is registered, that none is;
Q-112), the address for each kind and what a demand must contain (Part 08 §8.10). There is no web form and no machine check of domain control. The operator reads each demand against the
checklist of its kind, below, and enters it with `es-admin legal add`, as one `legal_requests` row. The checklists and
the reply template below are a written page of the runbook (Part 09 §9.13, RB-12); `statements` and `verification`
record the answers. Nothing in the service sends mail (Q-91, Q-92).

| `kind` | Accepted from | Checklist | Effects available |
|---|---|---|---|
| `dmca_notice` | anyone | the six elements below | `remove`, only for the URLs the notice lists |
| `publisher_request` | an email from the outlet's own domain that passes DMARC, for every scope (Q-91) | `verification` records method, domain, time and the DMARC result | `remove`, `ai_off` or `blurb_off` by URL, path prefix or host, and `crawl_blocked` for the outlet, inside that domain |
| `privacy_request` | a person named in an article, or their representative | case by case: personal contact data, minors, sealed records and similar; product policy | `remove` |
| `ai_output_report` | anyone | the operator reads the output and its sources | purge the summary; `ai_off` on the document; `summary_disabled` on the outlet |
| `other` | anyone (a legal order included) | operator | any |

A DMCA notice needs all six elements of §512(c)(3)(A), kept in `statements`: (i) a signature; (ii) the copyrighted
work; (iii) the material, with enough information to locate it; (iv) contact information; (v) a good-faith statement;
(vi) a statement of accuracy under penalty of perjury and of authority to act.

**The one reply** (Q-92). A DMCA notice that lacks an element but carries (ii), (iii) and (iv) gets one reply, sent
promptly by the operator by hand from the intake mailbox: without that attempt to contact the sender, §512(c)(3)(B)(ii),
as §512(d) applies it, would let the incomplete notice count toward knowledge of the material. The reply is this fixed
text, with only the bracketed parts filled in; RB-12 carries the same text. `es-admin legal add` prints when it is due,
and `legal replied` records when it was sent (Part 08 §8.10). It is the only outbound mail: no demand is acknowledged,
no decision is announced, and a publisher request gets no reply (Q-91).

```text
Subject: Your notice <request id>: elements missing

We received your notice on <date received, UTC>. It does not contain every element that 17 U.S.C. §512(c)(3)(A)
requires. Missing:

<one line for each missing element, in the words of the list (i) to (vi) on our legal page>

To complete it, reply to this message with the missing elements. We take no action on the notice until then.

<the designated agent's name>, designated agent for <the legal entity>
```

While no designated agent is registered (Q-112), the reply's last line is this one instead, and RB-12 and the
command carry it; the line above returns with the registration:

```text
<the operator's name>, operator of Episteme search
```

**States** (`closed_at` is set exactly in `closed`; transitions O1):

| From | To | When |
|---|---|---|
| — | `received` | intake |
| `received` | `needs_info` | any element or proof is missing; a DMCA notice with (ii) to (iv) present gets the one reply above, and nothing else is sent |
| `needs_info` | `received` | the missing part arrives |
| `received`, `needs_info` | `accepted` or `rejected` | an operator decision; nothing is automatic, because false notices are an abuse channel |
| `accepted` | `closed` | the suppressions are applied and their ids stored in `suppression_ids` |
| `rejected` | `closed` | the decision is recorded; the sender is not told (Q-92) |

Targets (policy): enter a demand, and send its reply if it gets one, within 2 business days; apply a valid notice within
1 business day; effective on every path within 60 s of the operator's command. A suppression covers only what the
demand lists.

**No agent is registered until Episteme's legal entity exists** (Q-112). The operator launches without the designation,
with the risk stated and taken. Until then `/legal` says that no designated agent is registered yet and gives the
address for notices, and no page names an agent or a registration date or implies a registration or a safe harbor.
The notice procedure of this section is unchanged. `[renewals] dmca_registered` stays empty, which means that no
designation exists, and its alert is quiet (Part 09 §9.11). The next paragraph applies from the registration.

**The designated agent** is Episteme's, under Episteme's legal entity (Q-39), with the alternate names
`episteme-search`, `search.episteme.live` and `episteme.live`. The Copyright Office charges $6 per designation and it
lasts three years (documented, 05_B2 F2). Registration is a human prerequisite (H13, Part 11 §11.8). The registration
date is configuration; an ops check alerts 60 days before expiry (Part 09 §9.11). The street address stays outside the
repository. Repeat infringers are covered by a terms clause (§2.14) and account termination (Part 08 §8.12).

**AI-output reports.** The operator command that purges an output deletes the `summaries` row and, in the same
transaction from M4c, saves a `purge_output` safety record, so that a restore does not bring the summary back; a failed
upload fails the command unless the operator repeats it with `--mirror-later` (Part 03 §3.11.1, Part 08 §8.12; Q-90).
It can add a document-scope `ai_off` suppression with basis `policy`, or set `outlets.summary_disabled`, which
re-resolves the outlet's documents (§2.5). 0001 has no document-level `summary_disabled`; the suppression is that
switch. A report on an Ask answer leads to the same switches on its sources.

**Audit.** `audit_log` is append-only, like `suppressions`. `new_value` carries the reason. Rows hold ids and hashes,
never URLs of suppressed documents or article text.

| Event (`action` names O1) | Object |
|---|---|
| `policy.set` | a `policy_config` key |
| `registry.load`; `outlet.rights` | a registry version; an outlet whose `in_scope`, `rights_class` or a flag changed |
| `suppression.apply`; `suppression.lift`; `suppression.erase_pointer` | a suppression id |
| `legal.decide` | a `legal_requests` id with the old and new state |
| `ai_output.purge` | a document id |
| account, key and edge operations | Part 08 §8.12, Part 09 §9.6 |

**Transparency (optional).** A page counts suppressions per basis per quarter. Cells below 10 are merged into one
"fewer than 10" cell. It names no document, outlet or requester.

## 2.10 Vendors and text flows, evaluation vendors included

**The running service** sends document text or query text to exactly two vendors.

| Vendor | Receives | Terms, as read | Condition |
|---|---|---|---|
| Voyage (MongoDB): embeddings, reranking | text of every admitted document as embedding or rerank input; query text of search, similar, monitors and Ask | self-serve inputs may train models unless the account opts out; the opt-out needs a payment method and covers only content sent after it; such content is deleted on receipt (05_B2 F9). The default toggle state is UNVERIFIED and assumed on | the opt-out gate below |
| Anthropic: summaries, Ask | Ask packs and summary inputs, LLM-eligible documents only; the question | no training on API content; inputs and outputs deleted within 30 days, up to 2 years if flagged for a usage-policy violation (05_B2 F8) | the AI-use gate (§2.5) |

**The opt-out gate.** `policy_config.voyage_training_opt_out_at` is unset until the operator confirms that the
training opt-out is on and a payment method is on file, and records the time (H3). Every Voyage client (document and
query embedding, reranking) checks the key before each request and refuses while it is unset. Documents then wait and
publish lexical-only (Part 04 §4.12); queries run lexical with `retrieval-degraded`. The deploy checklist re-confirms
the setting at each release.

**Other recipients** are hosts, or receive no document or query text.

| Recipient | Receives |
|---|---|
| Google Cloud Platform | hosts the service: disks, snapshots, backups, logs |
| GitHub | the sign-in exchange (§2.11); source code and CI. The CI cache holds evaluation copies of article text (§2.12), never user data |
| Let's Encrypt | the hostname only; certificates are public |
| the provider of the intake mailboxes (`{{MAIL_PROVIDER}}`, Part 08 §8.10; named on the privacy page, Q-93) | the intake mail of §2.9 and the operator's template replies |
| Common Crawl | anonymous ranged reads |
| a monitor's webhook URL | match payloads of `DocumentCard` objects, for the account that asked; never the monitor's query or name |

- **Enforcement.** The application's outbound clients are pinned to named hosts, and only the Anthropic and Voyage
  clients accept document or query text. The webhook client is the only one that may reach other hosts (Part 09 §9.7,
  Part 07 §7.6). A VM firewall cannot hold this list, because webhooks go to customer hosts.
- **No other processor.** No logging, tracing, analytics or error-reporting vendor is configured.
- **The model ledger** (`spend_calls`) records document ids with their `ai_input` at call time, tokens and cost.
  Prompt text is never persisted. The cached summary output is the only stored model text besides idempotency records.

**Evaluation-only recipients** (offline, never in the running service; Q-37, Q-64, Q-70, Q-71, Q-104):

| Recipient | Use | Terms, as read (18_F3) | Conditions |
|---|---|---|---|
| OpenAI API: `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6-luna` | judge, Answer labels, draft review, bulk relevance | no training unless opted in; abuse logs up to 30 days | `store: false`; Batch files deleted after download |
| Anthropic, operator sessions (Claude Opus 5.5) | reference relevance labels; settling answer-label disagreements until the operator does (Q-113) | with the model-improvement setting off: no training, 30 days | setting off before labeling, date recorded (H5); transcripts deleted; no API key in the environment |
| Anthropic API, an evaluation key (Q-112: its separation from the product's key is waived by the operator; until a product key exists, production and evaluation share one key) | the product's own Claude calls in evaluation runs | as in the table above | LLM-eligible documents only |

- **Input rule.** These recipients get authored items, Claude outputs, `llm_eligible_documents` text at the watermark,
  and for relevance only, the headline and declared description of teaser-only documents with `ai_input = allow`. They
  never get text of a denied document, query logs, account data or keys.
- **Vendor rule.** A vendor is called only with a recorded pass: its training statement and prices re-read before each
  evaluation release. xAI is not used; its terms were INACCESSIBLE.
- **Google is not an evaluation recipient** (Q-104): no Gemini call is made, and the vendor gate refuses one.
- **Isolation and packet rules:** Part 10 §10.15 and §10.8. Reports say "model-labelled, not human-validated".

## 2.11 Account data, deletion, eligibility

- **Minimum data.** GitHub sign-in requests **no scope** (Q-38), with `state` and PKCE `S256`. The token is used once,
  in memory, to read `GET /user`, then dropped (flow: Part 08 §8.1). The complete store table, which the privacy
  policy reproduces, is Part 08 §8.11.
- **Stored from GitHub:** numeric id and login. **Never stored:** token, email, name, avatar, biography, followers,
  the GitHub account's creation date, any raw IP address in Postgres, or a key's secret.
- **Eligibility.** Before an account row exists, the person affirms two unticked statements: at least 18 years old
  (C-10), and acceptance of the terms and acceptable-use policy with the privacy policy read. The row stores both
  times and the terms version.
- **Deletion** is self-serve and immediate: keys revoked, then monitors, sessions, idempotency records and the account
  row deleted in one transaction. In the live database only usage events and audit rows keep the account id, which no
  row there links to a person; the request log holds it with the client IP and query text for up to 30 days, and
  backups for up to 14 (§2.12). A deletion leaves a keyed hash of the GitHub id until 00:00 UTC, so that deleting and
  re-creating an account cannot reset quotas.
- **Abuse.** An account that the operator terminates leaves only a keyed hash of its GitHub id for 12 months. A
  suspended account that deletes itself gets no such ban, only the cooldown until 00:00 UTC (Q-88).
- **Same rights for everyone,** whatever their residence. No email is collected; notices are Part 08 §8.8.

## 2.12 Retention schedule

Every period below is the upper bound. Values marked † are accepted defaults, not legal findings (Q-40). `window_days`
is defined in Part 03 §3.5.

| Data | Kept | Removed by |
|---|---|---|
| Document row, body, declared description, vectors, search rows, aliases, summary | unreadable at `window_days` after the window date; deleted within 7 days of that, and never later than 97 days after the window date | daily retention job; purge within 24 h for a `remove` |
| Article text in any backup | 14 days more, so 111 days at most (derived) | snapshot lifecycle |
| Dedup sketches; dedup review pairs | 7 days; 30 days | daily |
| Frozen search sets | 30 minutes | 5-minute purge |
| Ingest file ledger | 104 days, only when no document references the file | daily |
| Suppressions | while active; a lifted row 3 years † | monthly job under the retention flag |
| `audit_log` | 3 years † | same |
| `legal_requests` with requester contact details | 3 years † after close | monthly |
| Intake mail (§2.9), in the operator's mailbox | 3 years † after the request closes (Q-93) | the operator, monthly (RB-5) |
| Account, keys (hashes), monitors | while they exist | user action, account deletion |
| Console sessions; rate-limit rows | 8 h; 48 h idle | every 15 minutes; hourly |
| `banned_identities` (keyed hash) | 12 months † for abuse; until 00:00 UTC for a deletion | hourly |
| `usage_events`; `quota_counters`; `usage_daily` (no query text) | 35 days; 35 days; 13 months † | daily |
| `spend_calls`, `spend_budgets` (no prompt text) | 13 months † | daily |
| `idempotency_records` (a summary or an Ask question and answer) | 24 h (Q-65) | 5-minute purge |
| `monitor_matches`; `webhook_deliveries`; finished jobs | 30 days; 30 days; 7 days | daily |
| Request log, with client IP and, on search and Ask, query text | 30 days (Q-28) | log retention |
| Application logs; proxy error log (address and status, no URI) | 30 days; 30 days | log retention |
| Blocked addresses (edge) | 30 days | Part 09 §9.14 |
| Disk snapshots, pre-deploy ones included; a replaced data disk | 14 days | schedule lifecycle, recycle bin and the daily snapshot sweep, Part 09 §9.10 |
| Safety records; user-state copies | 13 days; hourly copies 2 days, daily ones 13 days | bucket lifecycle |
| Outlet registry versions; global aggregates with no key and no query text | indefinitely | — |
| Evaluation and test copies of article text, labeling text included | 97 days from fetch, **per copy** (Q-57); never committed or backed up | cache and bucket rules, Part 10 §10.6 |
| Evaluation assets without article text: manifests, labels, vectors, scores, reports | the golden set's life | — |
| Recorded Claude streams for CI (at most 30) | in git; may hold the few dropped sentences that tripped the guard (runs of 10 to 11 words, 14_D3) | — |
| At vendors | §2.10 | vendor |
| GitHub token | never stored | — |

- **Query text** lives in the request log, in `idempotency_records`, and in a monitor while that monitor exists. It is
  in no usage row, spend row, audit row, metric or analytics store.
- **Snapshots** are whole-disk images, so they hold idempotency records for up to 14 days: accepted and disclosed
  (Q-72).
- **Restores** run suppressions and the retention cut before serving (Part 03 §3.11). A backup is never a way to hold
  removed content.

## 2.13 AI output: labels, limits on input, attribution

- **Label.** Every summary and Ask response carries a machine-readable AI-generated marker and, when Claude was called,
  the id of the model that served it; with no call the marker is false and the model null (Part 06 §6.12, Part 01 §1.9,
  S-112). The docs, the MCP tool descriptions and the terms say that statements
  in AI output should not be relied on without checking their accuracy. Anthropic's commercial terms require that
  notice (05_B2 F8).
- **Input.** Ask accepts a question and the filters of Part 01 §1.11. There is no system prompt, free-form instruction
  or model parameter. Claude is reachable only through the product's own prompts, which keeps this a retrieval product
  rather than resale of a model (C-8) and bounds cost.
- **Attribution.** Prompts make summaries and Answers attribute statements to the cited outlets. An Answer says
  nothing about a named person that its cited sources do not say. Part 10 §10.10 measures both.

## 2.14 Terms, acceptable use, privacy, credits

Three texts are published before the public tier opens, as versioned files (Part 08 §8.10). The operator approves the
rendered texts (H14). Until Episteme's legal entity exists (Q-112), the texts name the operator, a person, where they
would name the entity, and no text claims a company. Each clause below is one the engineering relies on. A material change is announced at least 30
days ahead, on the dashboard and in the changelog. Window lengths render `window_days`.

| Terms of service |
|---|
| A free service, as is, with no service level; quotas and limits may change |
| Key secrecy; one account per person; no sharing or resale of keys; at least 18 years old; acceptance recorded at sign-up |
| The DMCA procedure, and the designated agent once one is registered (until then, that none is; Q-112); a policy that terminates accounts of repeat infringers |
| AI output is labeled as AI; the accuracy notice of §2.13 |
| Outputs: keep the source link; do not present summaries or Answers as the publisher's text |
| Monitor receivers drop a delivered match whose document later answers 404; no recall event is sent (S-32) |
| Accounts may move to Episteme's identity system, with notice (Part 08 §8.13); "under the same entity" only once the entity exists (Q-112) |
| Suspension and termination; disclaimers; a liability cap; governing law, once the entity exists (Q-112: no clause before); 30-day change notice |

| Acceptable use |
|---|
| No unlawful use, and none that violates Anthropic's Usage Policy |
| No attempt to reconstruct or bulk-export article text or the corpus |
| No use of the service or its outputs to train machine-learning models |
| No quota evasion, circumvention of limits, multiple accounts or automated sign-ups |
| No probing or attack; no harassment or targeting of private individuals through monitors |

| Privacy policy |
|---|
| What is collected and why: Part 08 §8.11's store table, for operation, quotas, abuse prevention and debugging |
| Flows: query text to Voyage and Anthropic; text of every document to Voyage, of LLM-eligible documents to Anthropic |
| Processors: Google Cloud Platform, Anthropic, Voyage (MongoDB), GitHub (sign-in) and the mail provider of §2.10, with each one's retention |
| Evaluation vendors in their own section (§2.10): document text only, never user data; their retention |
| Retention: §2.12's schedule, naming the 24-hour idempotency store of an Ask's question and answer, snapshots up to 14 days, and blocked addresses up to 30 days |
| Cookies: only the `__Host-` cookies of Part 08 §8.1 and §8.2; no advertising, sale or cross-site tracking; a do-not-track statement |
| Rights: self-serve deletion and export, and a contact address |

The privacy policy is product policy: the California statute commonly cited for it (Bus. & Prof. Code §22575) was
INACCESSIBLE (C-11). **Credits:** the docs and the coverage page credit Common Crawl's CC-NEWS as the seed corpus, as
a courtesy (05_B2 F1), and explain how a publisher blocks CCBot. This service has no crawler of its own.

## 2.15 Defaults C-1 to C-15, accepted by operator ruling (Q-40)

| Id | Question | Operating default |
|---|---|---|
| C-1 | Displaying the declared description | built, guarded, off; on only by a later operator ruling (Q-22; §2.3) |
| C-2 | Storing CC-NEWS text and generating text from it | Episteme's posture: store internally; emit link, metadata and generated prose only |
| C-3 | Overlap threshold for generated prose | k = 10 (Q-53; §2.2) |
| C-4 | Reach of §512 beyond result links | register the agent, validate notices, state the repeat-infringer policy |
| C-5 | Defamation and Section 230 for AI text | assume no immunity: attribution, labels, corrections (§2.13) |
| C-6 | Common Crawl's terms; publishers' website terms | accepted, as in Episteme: terms signals are recorded, not blocking |
| C-7 | Vendor warranties of rights in submitted text | denied text never goes to Claude; Voyage receives every admitted document (Q-35) |
| C-8 | Is Ask resale of a model? | no: question-only retrieval product (§2.13) |
| C-9 | AI-use signals | Q-34, Q-35, Q-63: §2.5 |
| C-10 | Terms: entity, age, disclaimers | Episteme's entity (Q-39); at least 18; as is |
| C-11 | Privacy law | a privacy policy with §2.14's contents; the same deletion rights for everyone; no users under 18 |
| C-12 | Retention of requests with requester data | 3 years after close |
| C-13 | Image and thumbnail URLs | never |
| C-14 | Privacy requests about people in news | case by case, as product policy (§2.9) |
| C-15 | Street address in the designation | Episteme's designation, address outside the repository (Q-39) |

## 2.16 Requirements

| id | level | stage | requirement | acceptance | source |
|---|---|---|---|---|---|
| REQ-A2-01 | MUST | M0 | An outlet registry, loaded from a versioned data file seeded by `docs/research/data/us-outlets.csv`, maps each registrable domain or host to `scope`, `in_scope`, `language` and `rights_class` with evidence. | A load test round-trips every CSV row; an unknown host resolves to "unlisted". | 02_A2; §2.4 |
| REQ-A2-02 | MUST | M0 | The CC-NEWS ingest admits a page only when its host maps to an `in_scope = yes` registry row, it is not on the denylist, and its language is English. Rejections are counted by reason. | A WARC fixture with one listed English page, one listed Spanish page, one unlisted page and one denylisted aggregator page indexes only the first; the counters show 1, 1, 1 and 1. | 02_A2; Q-31; Q-32; §2.4 |
| REQ-A2-03 | MUST | M0 | Every stored document carries its effective rights class, held as `content_class`, `teaser_reason`, `ai_input` and `ai_input_basis`: the most restrictive of its outlet row, per-document wire detection (AP, Reuters and UPI at least, by JSON-LD author, provider or sourceOrganization; byline; dateline; the AP copyright footer), per-document access detection (`isAccessibleForFree = false`, a paywalled `hasPart`, metered, registration or hard-paywall markers), a page-level `Content-Signal` `ai-input=no` and a page `noai`. | Fixtures for each trigger: outlet gives `deny`/`outlet`; wire and access give `teaser_only` with their reason; page signals give `deny`/`page_signal`. A plain local-news fixture gives `fulltext` and `allow`/`default`. | 02_A2; Q-33; Q-34; §2.5, §2.6 |
| REQ-A2-04 | MUST | M3 | Every LLM call (Answer, on-demand summary, any MCP tool that calls the model) builds its context only from documents that pass the AI-use gate, an outlet class of `llm_input_ok` included. The call path refuses a request that does not attribute its document content or declare that it carries none. | Passing a `metadata_only` document to Answer gives a refusal or exclusion and no model call; a request with no attribution is refused. | 02_A2; §2.5 |
| REQ-A2-05 | MUST | M0 | The registry loader and the page and header readers record named AI-crawler groups, `Content-Signal`, `License:` (RSL) and `LLM-Policy`; `robots.txt` is never fetched. Registry evidence with an explicit `ai-input=no` (most restrictive across lines), an RSL prohibition or an unparsed RSL license makes the outlet `metadata_only`. The rest is recorded only. | Registry fixtures: GPTBot disallow only gives `llm_input_ok`; `search=yes, ai-input=no` gives `metadata_only`; two conflicting `Content-Signal` lines give `metadata_only`; a `License:` URL gives `metadata_only`. The socket guard sees no robots request. | 02_A2; Q-42; 08_C3 D9; §2.5 |
| REQ-A2-07 | SHOULD | M0 | CC-NEWS pages from an outlet whose registry evidence disallows CCBot at root (`crawl_blocked`) are not ingested. | A fixture outlet with `ccbot_disallowed = yes` ingests 0 pages. | 02_A2; Q-42; 08_C3 D9; §2.4 |
| REQ-A2-09 | MUST | M0 | Each document records the registry version, the rules version and the rights evidence (signal, channel and time) that decided its class, so the decision can be audited and replayed. | A stored-document query returns the version and evidence fields; replaying with the same registry version reproduces the class. | 02_A2; 08_C3 D9; §2.5 |
| REQ-A2-10 | SHOULD | M0 | `scope` (national, state, local, wire, government) is carried as document metadata, through the document's outlet, so contracts can expose it. | Every stored document resolves to a non-null scope equal to its registry row's. | 02_A2; 15_E1 D2; §2.4 |
| REQ-B2-01 | MUST | M1 | Every outward path (REST, SSE, MCP, webhook payloads, web pages, error bodies) serializes document content through one display projection whose response models have no field able to carry body text. | A schema test enumerates every response model and fails on any field fed from the body, lede, passages or raw HTML. | 05_B2 D1; §2.1 |
| REQ-B2-02 | MUST | M1 | No output or log ever contains body text. | A fixture document's body holds a unique canary token. An integration test calls every endpoint, MCP tool and webhook delivery that exists at the stage, and scans the application and request logs; the canary never appears. | 05_B2 D1; S-20; §2.1 |
| REQ-B2-03 | MUST | M1 | The projection emits only the content of §2.1's table. | A contract test against the OpenAPI document: no field outside that table. | 05_B2 D1; §2.1 |
| REQ-B2-04 | MUST | M3 | No summary or Answer unit shares a run of at least k normalized words with the body or the declared description of any document in its pack, except runs wholly inside that document's headline. A summary regenerates once, then fails closed; a streamed Answer drops the failing unit and counts it. | Part 10 §10.11's fixtures. An adversarial fake model that copies a 12-word span, once from a body and once from a description, and once split over two units: the summary is refused, and the Answer drops the unit and increments the counter. | 05_B2 D2; 09_C4 D6; Q-53; §2.2 |
| REQ-B2-05 | MUST | M3 | k (default 10), the blurb switch, the blurb cap (300) and the retention days (`window_days`) are versioned configuration. Every change is logged with who, when, and the old and new values. | A configuration change without the audit row fails the test. | 05_B2 D2; §2.3 |
| REQ-B2-06 | MUST | M1 | The publisher description is emitted only when `display_publisher_description` is true. It is built, guarded and off by default, and is turned on only by a later operator ruling. It is taken only from JSON-LD `description`, `og:description` or `meta[name=description]`, never from the body. It is truncated to the cap. It is omitted under `nosnippet`, `max-snippet:0` or a blurb-off switch (outlet or suppression), and truncated to N under `max-snippet:N`. | Fixture pages covering each directive and source, with the switch on and off; the shipped default is off. | 05_B2 D3; Q-22; Q-40; §2.3 |
| REQ-B2-07 | MUST | M0 | Every ingested document has a resolved rights record (listable state, `ai_input` and basis, blurb display, the raw signals with observation times, the rules and registry versions). A document without one is not readable on any path. | The rights columns refuse null where 0001 says so; an insert that omits one fails. Publication refuses a document with null `rights_signals`. A pending document answers like an unknown id. | 05_B2 D4; 0001; §2.5 |
| REQ-B2-09 | MUST | M0 | `ai_input` resolves most-restrictive over §2.5's signal table. AI-crawler groups, `LLM-Policy`, TDMRep reservations, `use=` values and `ai-train` are recorded only. | A table-driven test over §2.5's rows. | 05_B2 D4; Q-34; 08_C3 D9; §2.5 |
| REQ-B2-10 | MUST | M3 | One prompt-builder module is the only code that sends document text to Claude, and it refuses `ai_input = deny` documents. | An import lint: no other module imports the Anthropic client together with document text. A fixture with a denied document among the candidates never reaches the fake client. | 05_B2 D4; §2.5 |
| REQ-B2-12 | MUST | M0 | A document under `Content-Signal` `search=no` or `index=no` is not ingested. A stored one is purged within 24 h of the signal being observed. `use=immediate` is recorded only. | Fixtures for each value; a purge-lag check. | 05_B2 D5; Q-34; 08_C3 D9; §2.5, §2.8 |
| REQ-B2-13 | MUST | M0 | A host becomes `crawl_blocked` from registry evidence (CCBot disallowed) or a publisher request, never from a robots read: no new ingest, `ai_input = deny`, summaries invalidated, metadata still listable. | A fixture outlet flips in a registry load and by the operator command; the next read shows no summary, its documents stay listable, and ingest skips the host. | 05_B2 D5; Q-42; 08_C3 D9; §2.4, §2.5 |
| REQ-B2-14 | MUST | M0 | `ai-train=no` and AI-crawler robots groups are recorded with timestamps and change no axis, except as §2.5 states. | Parser fixtures. | 05_B2 D4; Q-34; §2.5 |
| REQ-B2-15 | MUST | M0 | Wire copy and paywalled, metered or registration pages store metadata and the declared teaser only: no body, no summary, embedding over headline plus teaser. | Fixtures with an AP dateline and with `isAccessibleForFree: false`: no `document_texts` row exists. | 05_B2 D6; Q-33; §2.6 |
| REQ-B2-16 | MUST | M0 | No personal email, phone or address is extracted from article text into any field, and no person profile is built. Bylines are stored as document metadata only. | A schema review, and a regex scan of the stored metadata fixture. | 05_B2 F1; §2.7 |
| REQ-B2-17 | SHOULD | M0 | Every document records its WARC filename, record offset and record id, no code rewrites a document's origin URL, and a suppression of a document records its WARC location, except for privacy requests and legal orders, which also erase the location from earlier rows with the same `scope_hash` (§2.7). | An ingest test asserts the fields; from M1, suppression fixtures per basis assert the pointer present, absent or erased. | 05_B2 F1, D7; 17_F2 X23; Q-69; Q-73; §2.7 |
| REQ-B2-18 | MUST | M1 | Suppressions are append-only records with §2.8's scope, effect, basis and audit fields. A lift is a new record naming the ids it lifts. The only change to a stored row is §2.7's audited pointer erase. | A schema test; an update or delete of a suppression row is refused outside the retention job and the erase; 17_F2 section 8's erase cases. | 05_B2 D7; Q-73; §2.7, §2.8 |
| REQ-B2-19 | MUST | M1 | Suppressions are applied inside every candidate query before its top-k cut, and re-checked at hydration and on every cache read, on every path (search, documents, similar, Answer, summaries, Monitors, MCP). A suppressed document answers exactly like an unknown id, and HTTP 451 is never used. | A property test with random suppressions across all paths that exist at the stage. A response-shape diff between suppressed and unknown shows nothing. A suppression committed while an ingest batch is open leaves no listable document in its scope. | 05_B2 D7; S-20; §2.8 |
| REQ-B2-20 | MUST | M1 | Within 24 h of a `remove` suppression taking effect, the document's body, vectors, description, summary and its row are deleted, and an idempotency record that cites it is refused on replay and lapses (§2.8). Only the hashed scope key, effect, basis and, except for `privacy_request` and `legal_order`, the WARC location remain, and they block re-ingest. | A purge drill: content is absent after the job, the remaining fields match the basis, and re-ingesting the same WARC record is refused. | 05_B2 D7; 17_F2; Q-69; §2.8 |
| REQ-B2-21 | MUST | M4b | Notices arrive by email and are entered with `es-admin legal add` against the written checklist of §2.9: the command records the request and the six elements of §512(c)(3)(A), holds an incomplete notice in `needs_info`, and requires an operator decision. For a notice that lacks an element but carries (ii) to (iv), `legal add` prints that the one reply of §2.9 is due and its date, and `legal replied <id>` records in `statements` when it was sent, once. A decided suppression applies on every path within 60 s of the command. | A command test with and without each element: the due reply is printed when only (i), (v) or (vi) is missing and not when (ii), (iii) or (iv) is; `legal replied` is refused a second time and on a request that is not due one. A documentation test that RB-12 holds §2.9's template byte for byte. A timing test. | 05_B2 D7, D8; Q-81, Q-86, Q-92; §2.9 |
| REQ-B2-22 | MUST | M4b | A publisher can request `remove`, `ai_off` or `blurb_off` by URL, path prefix or host, and `crawl_blocked`, by email without DMCA formalities. For every scope an email from the outlet's own domain that passes DMARC suffices, recorded in `verification`; nothing else is asked for and no mail is sent. `legal add` holds a request without a DMARC pass in `needs_info`; a suppression command or `outlet flag --request` that cites it, or that names a scope outside the domain `verification` records, is refused. | A command test per scope with only the DMARC result recorded; a request whose DMARC result fails stays in `needs_info`; a suppression or flag outside the recorded domain is refused. | 05_B2 D7; Q-81, Q-86, Q-91; §2.9 |
| REQ-B2-23 | MUST | M4c | The DMCA designated agent is registered with the Copyright Office before public launch, and its registration date is recorded. An alert fires 60 days before the three-year expiry. Waived by the operator until Episteme's legal entity exists (Q-112): the service launches with no agent registered, `/legal` says so and gives the address for notices, and with no date configured the alert is quiet; the registration and its date are owed once the entity exists. | A launch checklist item (H13), shown waived, never done, while the entity does not exist; an alert test with a clock fixture (a set date alerts 60 days before its end; no date, no alert). | 05_B2 D8; 15_E1 D2; Q-39; Q-112; §2.9 |
| REQ-B2-24 | MUST | M4b | The terms of service of §2.14 are published, and sign-up records the version and acceptance time. They include the repeat-infringer, outputs, eligibility and AI-notice clauses; the acceptable-use list is published with them. | A sign-up test asserts the acceptance row; a content checklist on the published pages. | 05_B2 D12; §2.14 |
| REQ-B2-25 | MUST | M4b | The privacy policy of §2.14 is published, naming every processor (GCP, Anthropic, Voyage, GitHub, the mail provider) and the query-text flows to Voyage and Anthropic, with §2.12's retention periods. It discloses the 24-hour idempotency store, snapshots up to 14 days and the block list up to 30 days, names only the `__Host-` cookies, and states the evaluation-only vendors separately. | A content checklist; a link from sign-in and from the docs. | 05_B2 D12; 16_F1 D12; 18_F3; Q-65; Q-72; §2.14 |
| REQ-B2-26 | MUST | M1 | No Voyage request of any kind is sent before the account's training opt-out is on with a payment method on file and the date is recorded in `policy_config.voyage_training_opt_out_at`. The deploy checklist re-confirms it each release. | Each real Voyage client refuses to send while the key is unset; a launch and release checklist item. Sample runs cite the recorded date. | 05_B2 D9; Q-41; 08_C3 D10; 15_E1 D2; §2.10 |
| REQ-B2-27 | MUST | M3 | Only Voyage and Anthropic receive document or query text from the running service. An allow-list in the pinned outbound clients permits only the named hosts, and no logging or analytics vendor is configured. | A test lists the clients and their hosts; a body canary and a query canary never reach another client; a configuration review. | 05_B2 D9; 12_D1 D5; §2.10 |
| REQ-B2-28 | MUST | M4b | GitHub OAuth requests no scope and uses `state` and PKCE `S256`. It stores only the GitHub id, login, timestamps, terms acceptance and eligibility time, and never persists the access token. | An OAuth fixture: after the callback, no table, log or session holds the token. A schema test on the account table. | 05_B2 D10; §2.11 |
| REQ-B2-29 | MUST | M4b | Self-serve account deletion revokes keys and deletes Monitors and the account row at once. Logs and backups age out within 30 and 14 days. Accounts that the operator terminates for abuse leave only a keyed id hash for 12 months; a suspended account that deletes itself leaves only the cooldown hash. | A deletion test, for an active and a suspended account; a TTL check. | 05_B2 D10; Q-88; §2.11 |
| REQ-B2-30 | MUST | M1 | The window is configuration (`window_days`). A daily job deletes every document (body, vectors, summary, row) whose window date is older than `window_days`, within 7 days of expiry; no document survives past 97 days. A document at `window_days` + 1 day is unreadable on every path. | Clock fixtures at 89, 91 and 98 days with `window_days` 90, and at 59, 61 and 89 days with 60. | 05_B2 D11; 15_E1 D2; 17_F2; 18_F3; S-109; §2.12 |
| REQ-B2-31 | MUST | M1 | Query text is kept only in request logs, which expire at 30 days, in idempotency records, which are purged at 24 h and disclosed, and in a Monitor while it exists. Aggregates and analytics carry no query text. | A TTL test per store; a canary query string is absent from usage, spend, audit and metric stores. | 05_B2 D11; Q-28; Q-65; Q-72; §2.12 |
| REQ-B2-32 | MUST | M4c | Backups are kept at most 14 days. A restore applies suppressions and the retention cut before serving. | A restore drill with a suppression made after the backup. | 05_B2 D11; 15_E1 D2; §2.12 |
| REQ-B2-33 | MUST | M3 | Every summary and Answer carries a machine-readable AI-generated marker and, when Claude was called, the model id; otherwise `ai_generated` is false and `model` null. The docs, MCP tool descriptions and terms of service carry the accuracy notice. | A contract test on the fields, a turn without a call included; a docs checklist. | 05_B2 D13; S-112; §2.13 |
| REQ-B2-34 | MUST | M3 | Answer accepts a question and filters only. It accepts no system prompt, free-form instructions or raw model parameters, and Claude is reachable only through the product's own prompts. | A contract test refuses extra fields; a prompt-injection fixture leaves the system prompt unchanged. | 05_B2 D13; §2.13 |
| REQ-B2-35 | SHOULD | M3 | Summaries and Answers attribute statements to cited outlets, and Answer makes no claim about a named person that its cited sources do not support. | Part 10 §10.10's faithfulness, citation-precision and named-person gates. | 05_B2 D13; §2.13 |
| REQ-B2-36 | MUST | M4b | A report path (email) flags an AI output. The operator can purge it and set `summary_disabled` on a document (a document-scope `ai_off` suppression) or a host (the outlet flag), which applies `ai_input = deny`. | An admin-command test for the purge and for both scopes. | 05_B2 D13; 0001; Q-81; §2.9 |
| REQ-B2-37 | MUST | M1 | No response serializes a raw embedding vector. | A schema test: no float-array field in any response model. | 05_B2 D1; §2.1 |
| REQ-B2-38 | MUST | M3 | Each LLM call writes a ledger row with the document ids included and their `ai_input` at call time, plus tokens and cost, and no prompt text. Prompt text is never persisted apart from the cached summary output and the bounded idempotency records. | A ledger test; a scan for the canary in the ledger. | 05_B2 D9; Q-65; §2.10 |
| REQ-B2-39 | SHOULD | M4b | An append-only audit log records rights changes per outlet (a registry version or an operator command), suppressions, lifts, pointer erases and policy-configuration changes, kept 3 years. | An audit-row test for each event type. | 05_B2 D11; Q-42; §2.9 |
| REQ-B2-40 | MAY | M4b | A transparency page publishes aggregate suppression counts per basis per quarter, merging cells below 10. | A rendering test with small cells. | 05_B2 F11; §2.9 |
| REQ-B2-41 | MUST | M0 | The Episteme document-source adapter carries Episteme's per-document rights block. The effective rights are the most restrictive of that block and this service's own reads. | An adapter contract test with the fake adapter: an Episteme `aiInput: deny` is never loosened. | 05_B2 D5; 15_E1 D2; §2.5 |
| REQ-B2-42 | MUST | M1 | No publisher image, thumbnail or `og:image` URL is emitted. | A schema test. | 05_B2 D1; §2.1 |
| REQ-B2-43 | SHOULD | M4b | The docs credit Common Crawl's CC-NEWS as the seed corpus. | A docs checklist. | 05_B2 F1; §2.14 |
| REQ-B2-44 | MUST | M4b | Sign-up requires affirming eligibility (at least 18) and terms acceptance before a key is issued. | A sign-up flow test. | 05_B2 D12; Q-40; §2.11 |

### Withdrawn

| Requirement | Level |
|---|---|
| REQ-A2-06 — void: no robots fetcher in this product (Q-42, 08_C3, 15_E1 D2) → robots evidence is frozen in the registry, §2.4 | SHOULD |
| REQ-A2-08 — void: no candidate-outlet report (Q-51, 18_F3) → the registry is frozen, §2.4 | SHOULD |
| REQ-B2-08 — void: no robots or `tdmrep.json` fetcher (Q-42, 08_C3, 15_E1 D2) → the explicit registry class governs, §2.5 and Part 03 §3.5 | MUST |
| REQ-B2-11 — void: denied documents are embedded and reranked (Q-35, Q-63, 15_E1 D2, 18_F3) → the gate covers Claude and evaluation vendors, §2.5 and §2.10 | MUST |

### Open items

| Item | Resolved at |
|---|---|
| Voyage's default training toggle is UNVERIFIED; H3 records the observed state and the opt-out time | H3, before the first Voyage call at M1 |
| Metered-page false positives (2.2% of documents measured, cause unproven). An exception list would be a new `rights_vid` (08_C3 open question 4) | not before launch |
| Verbatim drops of Ask units against the 2% threshold; the operator is asked only if tuning fails (Q-53) | M3, GATE-G2 |
| Whether wire and paywalled pages weaken Answer; 14_D3 D8 sets the report and its 20% trigger | M3 |
| The operator's name, the one contact address and its mail provider (Q-112); approval of the rendered texts | H13 and H14, before GATE-G3; the entity, the agent's registration and governing law once the entity exists (Q-112) |
| Overlap of declared descriptions with article openings is unmeasured; the report runs only if a switch-on ruling is sought | not scheduled |
