# Episteme Search — product and systems design specification

- **Status:** canonical · v1.15 · 2027-01-02 · ratified by the operator (Q-94 to Q-96), then amended by Q-97 to Q-114,
  Q-117 to Q-120; every Q row is answered except Q-116, which was reserved and not asked
- **v0 → v1 delta, one paragraph:** initial. This is the first assembled specification of the program.
- **v1 → v1.1 delta (2026-12-03), one paragraph:** four rulings taken after decomposition, recorded under the
  manifest's `## Spec amendments applied`. Q-97 adds the decomposition's late-closing clauses to §11.1. Q-98 states a
  gate's stages, H15 before H18, and H2's two steps (§11.1, §11.8, §11.9). Q-99 adds the HUMAN row H21, the operator's
  confirmation of read access to Episteme-r2 and the commit to port from, before M0.4 (§11.8; REQ-E1-11). Q-100 makes
  one Voyage project serve evaluation and production (§9.2, §9.8, §9.13, §11.8). Q-101 confirms Q-97 with its count
  stated (61 rows, 105 ids). Q-102 makes H21 block M3.5 too and gives production a second key in the one project
  (§9.2, §9.8, §9.13, §11.8). No id is added or withdrawn.
- **v1.1 → v1.2 delta (2026-12-07), one paragraph:** a wording-only amendment for publishing the repository (Q-103),
  recorded under the manifest's `## Spec amendments applied`. §2.15's C-7 default and Appendix B's Q-20, Q-40 and S-33
  lose their legal-review framing and keep their substance; Appendix F's OL-9 names a private input in K10's own
  words; §4.6 says the ported extraction gate keeps its logic and outputs while its header comment is neutralised;
  §11.6 says the public-safety lint still runs on a docs-only change. No requirement is added, withdrawn or changed.
- **v1.2 → v1.3 delta (2026-12-08), one paragraph:** the operator's ruling Q-104, recorded under the manifest's
  `## Spec amendments applied`, takes Google's Gemini API out of evaluation. `gpt-6.2-astra` (OpenAI) becomes the
  second Answer labeler beside `gpt-6.2-sol` and reviews the GA and GA-N drafts (§10.7, §10.8, §10.10); the judge and
  both labelers now share one vendor, so shared-vendor bias is a stated limitation, not a flag (§10.10); §10.14's
  lines 11 to 15 name Astra and the stop figure becomes $19.50 + Δ = $22.52, approved by the operator; `google-genai`
  leaves every dependency set and Google is not called (§10.15, Part 02 §2.10, §11.3, §11.8 H4, §11.14). Requirements
  change: REQ-D3-03, REQ-D3-07, REQ-D3-08, REQ-D3-11, REQ-D3-26, REQ-D3-28, REQ-F3-13, REQ-F3-14, REQ-F3-16,
  REQ-F3-17, REQ-F3-18 and REQ-F3-20 are amended in place. No id is added or withdrawn.
- **v1.3 → v1.4 delta (2026-12-09), one paragraph:** the operator's ruling Q-105, recorded under the manifest's
  `## Spec amendments applied`, adds a fifth labeler kind to §10.7, `construction:<rule>`: a label that follows
  deterministically from how a set was built, never a human's or a model's judgment, never recorded as `operator`, and
  no model label (no banner by itself). GS-K's labeler is exactly `construction:anchor-syndication-group` (the anchor
  and its syndication group). Requirements change: REQ-D3-04 is amended in place. No id is added or withdrawn. Q-105
  also records that S1's size is accepted as built (186,078 documents under §10.6's rule of 21 days and everything the
  pipeline admits); §10.6's rule and its derived range are unchanged.
- **v1.4 → v1.5 delta (2026-12-21), one paragraph:** the operator's ruling Q-106, recorded under the manifest's
  `## Spec amendments applied`, widens §6.5's number check: a digit token may also occur in the outlet name of a cited
  document, the registry name the request carries in each document's `outlet` attribute (§6.2). M3.9 found that 14 of
  the 15 number drops of its runs were digits of a broadcaster's name, such as "FOX 5 Atlanta". §10.10's check 2, the
  second implementation, reads the same fields. The gate rules change, so the `guard` version changes with them
  (§6.5 "Versioning"). Requirements change: REQ-C4-08 is amended in place. No id is added or withdrawn.
- **v1.5 → v1.6 delta (2026-12-22), one paragraph:** a wording-only amendment, the operator's ruling Q-107, recorded
  under the manifest's `## Spec amendments applied`. §3.5.1's 6-hour age does not restart when a document's `embed`
  job ends without a vector and a new one follows, from the sweep or from a recapture: it runs from the `created_at` of
  the first job of the document's run, and only the operator's cancel of a job starts a new run. So a `pending`
  document caught in an embedding outage or behind a refused key is published lexical-only 6 hours after its first
  job, as §4.12's "Voyage down or over budget" row already says. No requirement is added, withdrawn or changed.
- **v1.6 → v1.7 delta (2026-12-24), one paragraph:** a wording-only amendment, Q-108, recorded under the manifest's
  `## Spec amendments applied`. HUMAN-H18's first `pulumi preview` found that GCP refuses the account ids `es-vm` and
  `es-ci`, which are shorter than its 6 to 30 characters. §9.1 now says that its identities table names each account
  by its role, and that the accounts of `es-vm@` and `es-ci@` are `es-vm-sa@` and `es-ci-sa@`; §9.9's image push
  names its account. No other name changes, and no grant, claim or requirement is added, withdrawn or changed.
- **v1.7 → v1.8 delta (2026-12-28), one paragraph:** an amendment, Q-109, recorded under the manifest's
  `## Spec amendments applied`. §9.13's RB-5 row held a quarterly "one-day CC-NEWS re-ingest" in the cold-path drill,
  which drill mode cannot run: it starts no worker and builds no vendor client (§9.10, REQ-D1-23). The quarterly
  cold-path drill now loads the newest `userstate/` copy into an empty, migrated database and counts it, with no
  re-ingest; drill mode is unchanged, and a real cold path keeps its re-ingest (Part 03 §3.11.3). No requirement id is
  added, withdrawn or changed.
- **v1.8 → v1.9 delta (2026-12-29), one paragraph:** an amendment, Q-110, recorded under the manifest's
  `## Spec amendments applied`. HUMAN-H19 found that production had no outlet registry: nothing outside evaluation called §2.4's
  loader and §8.12 listed no command for it, so every capture was `unlisted` and the backfill marked files done with no
  document. §8.12 now lists `es-admin registry load <n>` and `registry show`, and `backfill reset`, which re-queues a
  file read before the registry or left without a live job (and serves §3.11.3's cold-path step 4). §2.4 says production
  loads the committed versions in order before its first backfill, and that while no version is stored no file is read
  and the backfill commands refuse; §4.13 and §4.14 add the `registry_missing` row, the reset row and the seed's
  refusal; §9.13's checklist adds the load. No requirement id is added, withdrawn or changed.
- **v1.9 → v1.10 delta (2026-12-30), one paragraph:** an amendment, Q-111, recorded under the manifest's
  `## Spec amendments applied`. §10.13's benchmark runs on the operator's account at plan `bench` and returns it to
  `free`, but §8.3 set a plan only at `account create` and §8.12 listed no command that changes one. §8.12 now lists
  `es-admin account plan <login or acc_id> <plan> --reason`, which sets `accounts.plan` to a plan of
  `config/quotas.toml` and writes its audit row. And the drill VM (`/etc/es/drill`) ran the snapshot sweep and the
  reboot window as `es-vm@`: §9.10 now says neither timer starts there, beside the dump and ops-check timers. No
  requirement id is added, withdrawn or changed.
- **v1.10 → v1.11 delta (2026-12-30), one paragraph:** two amendments, Q-112 and Q-113, recorded under the manifest's
  `## Spec amendments applied`. Q-112: the service launches before Episteme's legal entity exists. The pages name the
  operator, a person, and claim no company; no DMCA agent is registered, and `/legal` says so and gives the address for
  notices; one contact address serves legal, privacy and abuse mail; the Terms carry no governing-law clause; the
  evaluation rows say that production and evaluation share one Anthropic key; a version is named by the date its file
  was written and takes effect on the date its publish gives it (§2.9, §2.10, §2.14, §8.8, §8.10, §9.11, §9.13,
  §10.15, §11.8, §11.9 rows 11, 12 and 15). Q-113: until the operator settles them, answer-label disagreements are
  settled by three blind Claude Opus 5.5 reads at `xhigh`, by majority, under their own labeler value, and every report
  resting on them says so (§2.10, §10.7, §10.10, §11.8). Requirements change: REQ-B2-23 is waived until the entity exists,
  and it, REQ-C6-27, REQ-D1-32, REQ-D3-04, REQ-D3-11, REQ-F3-08, REQ-F3-13 and REQ-F3-15 are amended in place. No id
  is added or withdrawn.
- **v1.11 → v1.12 delta (2026-12-30), one paragraph:** the operator's ruling Q-114, recorded under the manifest's
  `## Spec amendments applied`: §11.12's Episteme switch-on and adapter 2 are withdrawn by operator ruling 2026-12-30.
  episteme-search continues on CC-NEWS. Episteme rebuilds retrieval independently. The switch-on of §11.12, E-1 to
  E-5 (§3.12), the merge's E-6 and E-7 (§8.13, §11.11), the catalog diff of §1.15 and the read of §11.10's tail line
  are marked withdrawn and kept as ratified, and §8.9's coverage text no longer promises the missing outlets; the port
  of §3.12 and its fake feed stay, and so does the refusal of `sources.episteme.enabled`. Requirements change: REQ-E1-16 is withdrawn (void); REQ-C1-21, REQ-E1-15 and
  REQ-C6-33 are amended in place, and the code and tests that satisfy them are unchanged. No id is added.
- **v1.12 → v1.13 delta (2027-01-01), one paragraph:** the operator's ruling Q-117, recorded under the manifest's
  `## Spec amendments applied`: §9.11's one log-match policy A2, which Cloud Monitoring caps at 20 alerts and 20
  notifications a day, is split into five with disjoint filters, so one noisy check can no longer spend the others'
  allowance: A2 keeps every `ops.alert` check not routed elsewhere, A7 takes `deploy.failed` and `capper.stopped`, A8
  `ccnews_stalled`, A9 the data and backup checks and A10 the renewals. The charge from 2027-09-01 rises by $1.40 a
  month. Q-115 (answered, not applied) and Q-116 (reserved, not asked) get their Appendix B rows so the register
  stays whole. Requirements change: REQ-D1-27 is amended in place. No id is added or withdrawn.
- **v1.13 → v1.14 delta (2027-01-01), one paragraph:** the operator's ruling Q-118, recorded under the manifest's
  `## Spec amendments applied`: §5.2.4 step 3's relaxed query, "at least k of the n′ rarest lexemes", is written by
  halves instead of as the OR of every k-lexeme combination. It matches the same documents with the same `ts_rank`
  (the same distinct lexemes and top operator) in 48 operands at n′ = 8 instead of 280; the combinations form's GIN
  scan caused every `unavailable` answer of M4c.7's VM benchmark (ADR-093). No requirement changes.
- **v1.14 → v1.15 delta (2027-01-02), one paragraph:** the operator's rulings Q-119 and Q-120, recorded under the
  manifest's `## Spec amendments applied`. Q-119: a statement timeout in the lexical leg of a `hybrid` request is
  served `semantic` from the dense leg of the same snapshot, with `retrieval-degraded` and `served: "semantic"`,
  instead of 503 (§5.11.3, §1.6.3's template; §5.9 inherits it); every other timeout or database error in a leg is
  still 503. Q-120: §9.11's ops check gains `anthropic-key-refused`, an hourly `count_tokens` call from one api
  process, free at the vendor, alerting on 401 or 403 (A2); §9.8 and REQ-D1-15 are unchanged, so the worker still
  holds no Anthropic key (ADR-098). No requirement changes.
- **Synthesized from:** the founding brief [brief.md](brief.md) (D1 to D21, K1 to K13), the operator rulings Q-1 to Q-96
  of [research-ledger.md](research-ledger.md) and Q-97 to Q-120 taken after ratification (Appendix B), and the eighteen research and design notes under `docs/research/` and
  `docs/design/` (Appendix C). The brief and the rulings are binding; a later ruling beats an earlier one.
- **Supersedes:** every research and design note on any point where they disagree.

## 0. Front matter

### 0.1 How to read this document

This is one self-contained specification in eleven parts and seven appendices. It says what the service is and how it is
built and run; the notes say why. A part states what holds. Only Appendix B says what changed and who decided it.

**Contracts adopted by reference, as normative:**

| Contract | Content | Read with |
|---|---|---|
| [design/schema/0001_init.sql](design/schema/0001_init.sql) | the whole database schema; migration 0001 is this file, byte for byte. Its SHA-256 is in §3.2. No other DDL stands in this specification | Part 03 |
| [design/capacity/](design/capacity/) | `assumptions.csv`, `worksheet.py` and the generated `output.md`: all capacity and cost arithmetic | Part 10 |

The outlet registry is data, not a contract: version 1 is seeded from `docs/research/data/us-outlets.csv` (§2.4, §11.3).
The files of `docs/spec_src/` are the sources of this document; `docs/spec_src/BUILD.sh` assembles it and
`docs/spec_src/check_spec.py` checks it. Edit a part file, never this assembly.

**Conventions:**

- **One home per fact.** A value, list or rule is stated once, in the part that owns it; other parts cite the section.
- **Requirement tables.** Each part ends with its requirement table: id, level, stage, requirement, acceptance, source.
  MUST, SHOULD and MAY carry force only there. The prose before the table is the design the rows point at, and it binds
  too.
- **Stages** are M0, M1, M2, M3, M4a, M4b and M4c (§11.1). `spec` marks a requirement that this document discharges by
  itself; `void` marks a withdrawn one.
- **Evidence classes.** A number is measured, documented, derived or assumed, with the note that holds it. `UNVERIFIED`
  and `INACCESSIBLE` findings stay marked.
- **Reference marks.** `Q-n` is an operator ruling and `S-n` a synthesis ruling (both in Appendix B); `16_F1` and its
  like are notes (Appendix C); `K1` to `K13` and `D1` to `D21` are the brief's; `D4` beside a note id is that note's own
  decision. "O1" marks a point no note settles that the synthesis decided, "O2" one that the review
  (rows O2 and O3) decided. Reviewers check those first.
- **The window** is written `window_days` (default 90, range 30 to 90); one function reads it (§3.5).
- **Labels made by models** are reported as "model-labelled, not human-validated" (Q-56).
- Dates are UTC. Section numbers are unique across the document: §6.9 is in Part 06. Flows are tables or plain text.

### 0.2 Requirement-ID convention

Every requirement has a stable id, **`REQ-<FAMILY>-<nn>`**, emitted by a note and **append-only**: an id is never
renumbered, split or reused. A withdrawn id stays as `void`, with its replacement. A later change adds a new id at the
end of its family. Numbers above each family's last id are free for that; none is reserved.

```text
req_id_pattern: REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}
```

| Family | Emitted by | Ids | Void | Part |
|---|---|---|---|---|
| A1 | 01_A1 CC-NEWS ground truth | 10 | — | 04 |
| A2 | 02_A2 US outlet scope | 10 | 2 | 02 |
| A3 | 03_A3 harvested rules | 30 | — | 04 |
| B1 | 04_B1 API contract | 45 | — | 01 |
| B2 | 05_B2 content and legal policy | 44 | 2 | 02 |
| C1 | 06_C1 architecture and data model | 30 | 1 | 03 |
| C2 | 07_C2 retrieval and ranking | 29 | — | 05 |
| C3 | 08_C3 ingest | 24 | 1 | 04 |
| C4 | 09_C4 LLM features | 32 | — | 06 |
| C5 | 10_C5 monitors and MCP | 31 | — | 07 |
| C6 | 11_C6 platform shell | 34 | 1 | 08 |
| D1 | 12_D1 deployment and operations | 34 | 3 | 09 |
| D2 | 13_D2 capacity and cost | 14 | 1 | 10 |
| D3 | 14_D3 quality and evaluation | 30 | — | 10 |
| E1 | 15_E1 build ladder | 22 | — | 11 |
| F1 | 16_F1 public edge | 26 | 3 | 09 |
| F2 | 17_F2 migration 0001 | 17 | — | 03 |
| F3 | 18_F3 cost and evaluation delta | 21 | — | 10 |
| **All** | | **483** | **14** | |

Levels: 422 MUST, 58 SHOULD, 3 MAY; a void id keeps its emitted level. Of the 483, 226 stand without an amending note or
ruling (wording adapted; O1 points marked in the source column), 243 are amended by a ruling, a later note or the
review, and 14 are void (15 since Q-114 withdrew REQ-E1-16; the table above is the fold's). The stage counts are §11.1's. The index is Appendix A; its
machine-readable form is `docs/spec_src/requirements.csv`.

### 0.3 Decision register summary

Appendix B holds every ruling. These shape the whole document:

| # | Conflict or question | Ruling |
|---|---|---|
| Q-22, Q-40 | May results show the publisher's own description? | Built and guarded, ships off; turned on only by a later operator ruling |
| Q-30, Q-42, Q-51 | Where does the corpus come from? | CC-NEWS only; the registry is frozen at 426 in-scope outlets; no feed polling or publisher fetching |
| Q-34, Q-35, Q-63 | What does an AI-use opt-out stop? | Claude and evaluation vendors. Every admitted document is embedded and may be reranked |
| Q-26, Q-43, Q-54 | What grows when the corpus outgrows the VM? | Nothing: no larger VM and no committed use; `window_days` shortens, to no less than 30 without a ruling |
| Q-44, Q-61, Q-68 | What stands in front of the VM? | Nothing: Caddy, Let's Encrypt, host limits and the app's own limits; port 80 is refused |
| Q-46, Q-66, Q-67, Q-79 | How is the $100 kept? | Software budgets first, a cut of `variable_month` at 100% of the GCP budget, a VM stop at 120%, a closed port at 60 GiB; the residual of §10.5 is accepted |
| Q-50, Q-78 | Search latency | 1.2 s at p95 for a reranked first page, rerank on by default if its gate passes; the two legs run in parallel and are measured early on a throwaway VM; keyword-only search may miss 450 ms |
| Q-54, Q-55 | LLM money and quotas | `llm_month` $20; 3 Asks and 10 summaries an account a day |
| Q-56, Q-70, Q-71, Q-104, Q-105, Q-113 | Who labels evaluation data? | Opus 5.5 sessions for relevance, two non-Claude OpenAI models for answers; the operator settles disagreements only, and until the operator does, three blind Opus 5.5 reads settle them (Q-113); GS-K's known-item labels follow from how the set is built (`construction:<rule>`) |
| Q-60, Q-76, Q-114 | What happens at the Episteme switch-on? | Withdrawn (Q-114): episteme-search continues on CC-NEWS. As ruled before it: Episteme replaces CC-NEWS at once, with no shadow run; stored CC-NEWS documents are removed |
| Q-69, Q-73 | May a suppression keep the archive location? | Yes, for put-back; never for a privacy request or legal order, which also erases it from earlier rows |
| Q-74 | How many monitors may an account store? | 20 in every state together |
| Q-77 | Who deploys? | The operator starts every deploy and rollback; credentials are bound to that workflow on `main` |
| Q-80, Q-87, Q-88 | What do the finest gates count? | Confirmed sentences that the operator reads; a failed last funded run, or ρ under 0.97 after tuning, goes to the operator |
| Q-81, Q-86, Q-89, Q-90 | What does the launch leave out? | Zero-downtime deploys, web forms for legal notices, dedup step 3, and the real-time copy of user state with the extra edge tools, kept although they save no ticket. What protects a person or a publisher, every change that restricts content included, is still saved at once |
| Q-82, Q-83 | Ticket size; evaluation programme | Balanced tickets with the full tail; the programme is not shrunk |
| Q-84, Q-85 | Further cuts offered | Unanswered: nothing is applied |
| Q-91, Q-92 | How are legal demands proved and answered? | By email: an email from the outlet's own domain that passes DMARC proves a publisher request of any scope; the one outbound mail is a fixed reply to an incomplete DMCA notice |
| Q-62, S-36 to S-54 | Schema conflicts | 0001 as 17_F2 wrote and amended it |
| S-43 | Stored expiry or a query-time window | No stored expiry; `search_window()` reads `window_days` |
| S-75, S-76 | Refusal fallback; Ask deadline | Off (Q-52); 90 s |
| S-111 to S-274 | Conflicts met while the parts were written | Appendix B, B.9 to B.17 |
| S-275 to S-308 | Decided in review | Appendix B, B.18 |
| S-309 to S-329 | Decided while folding Q-77 to Q-88; some rows amended by Q-89 to Q-93 and the coordinator's throttle restore | Appendix B, B.19 |

### 0.4 The product in short

Episteme Search is a public, Episteme-branded search API over recent US news for developers and agents, at
`search.episteme.live`. It offers eighteen endpoints under `/v1` (§1.2) and signed webhooks:

| Capability | What a caller gets | Parts |
|---|---|---|
| Search | hybrid lexical and dense retrieval, syndicated copies collapsed, reranked, with a recency factor; frozen result sets | 01, 05 |
| Documents | metadata, the link, provenance, named clocks, a cached AI summary if one exists; lookup by URL; similar documents | 01, 05 |
| Summaries | an AI summary made on request, once per document, cached | 06 |
| Ask | an answer in short sentences, each citing documents, as JSON or a stream; it refuses rather than guess | 06 |
| Monitors | a saved query whose new matches are polled or pushed by signed webhook | 07 |
| MCP | nine read and generate tools over the same quotas | 07 |

- **Content.** Article text is stored to index and to ground answers. No output carries it: results hold metadata, a
  link and generated prose that passes a ten-word verbatim guard (Part 02).
- **Corpus.** About 11,800 English articles a day from CC-NEWS, 426 admitted outlets, about 1.06 M documents at the
  default window (derived, Part 10). Most national papers are absent; the move to the Episteme corpus is withdrawn
  (§11.12; Q-114), and a public coverage page says what is covered.
- **Users.** A free tier with GitHub sign-in, API keys and per-account quotas (Part 08).
- **Machine and money.** One e2-standard-2 VM with Postgres 18 and pgvector, Voyage AI for embeddings and rerank, Claude
  Opus 5.5 for generation, under a cap of $100 a month. Every software cap reached costs $94.77 (§10.5).
- **Build.** Seven stages from M0 to M4c, 50 ticket seams, three gates and seventeen steps only the operator can take
  (Part 11). §11.10 lists what is not built.

### 0.5 Map of parts and table of contents

| Part | Title | Sections | Read it for |
|---|---|---|---|
| 01 | Product and API contract | §1.1–1.16 | endpoints, objects, problems, idempotency, usage, MCP on the wire |
| 02 | Content, rights and legal policy | §2.1–2.16 | the projection, the verbatim guard, the AI-use gate, removal, retention, legal texts |
| 03 | Architecture and data model | §3.1–3.14 | processes, 0001 by reference, ids, snapshots, the window, jobs, safety records, restore, the source port |
| 04 | Ingest | §4.1–4.16 | CC-NEWS poller to publication: extraction, clocks, URL identity, dedup, rights, embedding, backfill |
| 05 | Retrieval and ranking | §5.1–5.13 | the legs, fusion, rerank, recency, frozen sets, similar, degradation, latency |
| 06 | LLM features | §6.1–6.16 | the context pack, citations, the gate, refusals, summaries, reserve and settle, the prompt |
| 07 | Monitors and MCP | §7.1–7.15 | the match rule, the sweep, webhooks, the outbound guard, MCP tools |
| 08 | Platform shell | §8.1–8.14 | sign-in, sessions, keys, leaks, throttles, admission, console, legal pages, deletion |
| 09 | Edge, deployment and operations | §9.1–9.15 | the VM, spend-cap layers, DNS, firewalls, proxy, deploy, backups, alerts, runbooks |
| 10 | Capacity, cost and evaluation | §10.1–10.17 | the worksheet, the $100 split, every budget and quota, golden sets, gates, evaluation spend |
| 11 | Build ladder | §11.1–11.14 | stages, seams, layout, tests, CI, human steps, gates, hand-off, graduation, the Episteme switch-on (withdrawn) |

| Appendix | Content |
|---|---|
| Appendix A | requirement index: every id with its level, stage, section and notes |
| Appendix B | decision register: Q-1 to Q-120, the synthesis rulings, the review decisions and those of the fold |
| Appendix C | research index: every note |
| Appendix D | glossary and reserved strings |
| Appendix E | review dispositions: 116 findings (80 of O2, 28 of O3, 8 of its second delta round) |
| Appendix F | superset proof against the outline trace |
| Appendix G | open measurements, and assumptions the build verifies |
