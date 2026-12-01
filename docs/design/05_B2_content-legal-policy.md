# 05_B2 — Content, rights and legal policy

**Stream:** B
**Ledger rows covered:** B2
**Researched:** 2026-12-01
**Author:** row worker (B2)
**Depends on notes:** none as inputs (wave 1). It refers to rows A1, A2, A3 and B1, which run in parallel, where a
measurement or a field name belongs to them. It answers open question 1 of `03_A3` (TDM reservations).
**Confidence overall:** medium. The vendor terms, the Copyright Office registry facts and the GitHub OAuth facts come
from primary pages read today, and the Episteme-r2 posture comes from its ADRs and code. Every legal reading here is an
engineering working reading for counsel. Q-22 needs an operator ruling.

> **Not legal advice.** This note turns K4 ("match Episteme") and K2 (a public free tier) into engineering
> requirements: what the system stores, displays, refuses, logs and deletes. Wherever a question needs a lawyer, it
> is listed under [Counsel items](#counsel-items) and the design uses a conservative working default until someone
> rules on it.

## Summary

- **What may be shown.** Outputs may carry the headline, the outlet, the canonical URL, dates, byline names, section
  and language. They may also carry an on-demand AI summary and Answer prose with citations. Nothing else in an
  output comes from the article: no body text, no quotations, no passages or highlights, no image URLs and no
  embedding vectors. Every outward path (REST, MCP, webhooks, the web page, error bodies and logs) goes through one
  display projection, which has no field that can hold body text. A canary test proves this.
- **Q-22 (the publisher blurb).** The two readings are set out with their evidence in
  [Q-22](#q-22--is-the-publishers-ogmeta-description-verbatim-text). **Recommendation: Reading A, guarded.** Show the
  publisher's *declared* description (JSON-LD `description`, `og:description` or `<meta name="description">`), and
  only under these conditions:
  - it is attributed and capped at 300 characters;
  - the page's `nosnippet` and `max-snippet` directives are honoured;
  - the blurb is never built from body text;
  - a publisher can switch it off per host.

  Until the operator rules at G1, the switch stays **off**, so the output carries zero verbatim publisher prose.
- **What may feed an LLM.** A document reaches Claude only when its effective `ai_input` is `allow`. An explicit
  machine-readable reservation against AI use denies it. That covers `Content-Signal: ai-input=no`, an RSL
  prohibition, a page-level `noai`, Cloudflare's `use=immediate` or `use=reference`, and (recommended, which departs
  from Episteme in the restrictive direction) a TDMRep reservation. Robots groups that name AI crawlers stay
  signal-only, per Episteme's operator ruling. **A document whose `ai_input` is denied is sent to no third-party
  model API at all**: it is indexed lexically only, because embedding through Voyage is a third-party model call,
  whereas Episteme embeds locally.
- **Matching Episteme on wire copy and paywalls.** Wire copy and paywalled or metered pages keep metadata and the
  publisher's teaser only. No body text is stored for them (Episteme CP-F ruling 5 and CP1-18 (ii)).
- **Removal.** Takedowns, publisher opt-outs and legal or privacy requests become append-only suppression records.
  They are enforced at read time on every path before the top-k cut, and a suppressed document answers exactly like
  an unknown one (never 451). Its body, vectors and summaries are purged within 24 h. A DMCA designated agent is
  registered with the Copyright Office before launch: $6 per designation, valid for three years, renewed by alert.
- **Vendors.** Voyage trains on self-serve API inputs **unless the account opts out**. Opting out needs a payment
  method on file and covers only content sent afterwards. So the opt-out must be on before the first Voyage call,
  including the program's own measured samples. Anthropic does not train on API content and deletes inputs and
  outputs within 30 days (up to 2 years for content flagged under its usage policy).
- **Users.** GitHub OAuth asks for **no scope**. The service keeps only the GitHub user id, the login and timestamps,
  and never stores the GitHub token. Request logs, which include IP and query text, are kept 30 days (Q-28). Query
  text never enters longer-lived aggregates. Documents leave the system 90 days after their window date, and backups
  are kept for at most 14 days.
- **Counts.** 15 counsel items, 9 open questions (7 for the operator) and 44 requirements.

## Method and sources

- **Private inputs** (read-only, targeted reads):
  - **Episteme-r2**: ADR-0008, -0081, -0098, -0110, -0115, -0117, -0456, -0525, -0549, -0600, -0647 and -0777;
    `src/main/scala/com/episteme/news/trust/SnippetCeiling.scala`; `src/main/scala/com/episteme/rights/RightsSignalParser.scala`;
    `src/main/scala/com/episteme/extraction/MetadataExtractor.scala`; `src/main/scala/com/episteme/api/v1/V1Rights.scala`;
    `docs/spec_src/05a_intelligence_source_acquisition_extraction.md` (the rights section);
    `docs/build/planning/2026-10-01_CP-F-decision-packet.md` (the rulings table); and
    `docs/build/reports/RS3.71-vendor-data-handling.md`.
  - **The prior private design input**: its digest, its legal-obligation and privacy decision record, its
    removal-reach decision record, and its legal-bases section.
- **Public sources** were fetched on 2026-12-01 between 17:28:39Z and 17:38:35Z (`date -u` before and after the
  fetches). Pages were read through a fetch tool that extracts quotations with a small model, so the short quotations
  below come from that extractor. The Copyright Office Circular 33 PDF was downloaded to the scratch area and its text
  extracted locally with `pypdf` 5.1.0. One source, the California code, returned HTTP 403 and is recorded as
  INACCESSIBLE.
- **Paid API calls:** none ($0.00).

## Findings

### F1 — Common Crawl's terms leave third-party rights with the user and add an AI-use indemnity

**Claim:** Common Crawl's Terms of Use (last updated 2024-03-07) leave the rights in crawled content with its owners
and leave compliance with the user. Using the data commits the user to "RESPECT THE COPYRIGHTS AND OTHER APPLICABLE
RIGHTS OF THIRD PARTIES", and the user indemnifies Common Crawl for "use of Crawled Content in connection with
artificial intelligence, machine learning, or other similar technologies". The terms ask for no attribution.
**Status:** VERIFIED
**Evidence:** <https://commoncrawl.org/terms-of-use>, fetched twice. The terms say:
- crawled content "may be subject to separate terms of use or terms of service from the owners of such Crawled
  Content" (§2), and is "the sole responsibility of the individual or entity from which such Crawled Content
  originated" (§3);
- the listed prohibited uses (§2) include "(d) violating the rights of another individual or entity, including but
  not limited to such party's intellectual property rights", "(j) forging or intentionally modifying headers or other
  information for the purpose of disguising the origin of any Crawled Content", and "(l) collecting or harvesting any
  personally identifiable information or personal information for use separately from the Crawled Content";
- Common Crawl may "remove any Crawled Content at any time" and "terminate your use";
- liability is capped at $100;
- California law governs;
- the fetched text has no attribution requirement.

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Common Crawl's terms neither license nor clear the articles. Whether episteme-search may use them is the
  publishers' question (counsel items C-2 and C-6).
- Engineering follows from §2(j) and §2(l):
  - keep every document's provenance (WARC file, record offset, crawl id) and never alter or mask its origin
    (REQ-B2-17);
  - extract no personal contact data and build no person profiles; bylines stay document metadata (REQ-B2-16).
- Credit Common Crawl in the docs as a courtesy (REQ-B2-43).
- Common Crawl can withdraw content without telling downstream users. The 90-day window bounds that exposure.

### F2 — The DMCA designated-agent directory: $6, three years, a street address

**Claim:** To use the §512 safe harbors, a service provider designates an agent through the Copyright Office's online
system. Each designation, amendment or resubmission costs $6, and a designation expires three years after
registration unless renewed.
**Status:** VERIFIED
**Evidence:**
- <https://www.copyright.gov/dmca-directory/>: "In order to qualify for safe harbor protection, certain kinds of
  service providers" must designate an agent; "To designate an agent, a service provider must register with and use
  the Office's online system"; "The service provider must also ensure that this information is up to date."
- <https://www.copyright.gov/dmca-directory/faq.html>:
  - "The current fee is $6 per designation, amendment, or resubmission"; "There is no separate fee to renew per se";
  - "A service provider's designation will expire and become invalid three years after it is registered with the
    Office, unless the service provider renews such designation";
  - on lapse, providers "risk losing the safe harbor protections of section 512";
  - the provider must give its "full legal name, physical street address (not a post office box)", plus the agent's
    name, organization, mail address (a P.O. box is allowed for the agent), telephone and email;
  - for alternate names, "the Office considers providing the top level domain (e.g., copyright.gov) sufficient".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Register before public launch and publish the same contact on the site.
- Alert at least 60 days before the three-year expiry (REQ-B2-23). Amending the designation resets the clock.
- The cost is $6 every three years, about $0.17 a month: a documented D2 line, negligible.
- The operator must name the legal entity and a street address (open question 5; C-15).

### F3 — What 17 U.S.C. §512 asks of a search service

**Claim:** For a search service, the relevant §512 provisions are these:
- §512(d) covers "information location tools" (directories, indexes, links) when the provider acts expeditiously on
  notice;
- §512(c)(3)(A) lists six elements of a valid notice;
- §512(i)(1)(A) conditions every safe harbor on a reasonably implemented repeat-infringer policy that subscribers are
  told about;
- §512(g)'s put-back procedure concerns material stored at a subscriber's direction.

**Status:** VERIFIED (statute read through the fetch tool; short quotations only)
**Evidence:** <https://www.law.cornell.edu/uscode/text/17/512>:
- **(d):** no liability for "referring or linking users to an online location" when the provider lacks knowledge, or
  "upon a notification … expeditiously removes or disables access";
- **(c)(2):** the agent's "name, address, phone number, and electronic mail address", made available on the
  provider's website and to the Copyright Office;
- **(c)(3)(A)(i)–(vi):**
  - (i) a signature;
  - (ii) identification of the copyrighted work;
  - (iii) identification of the infringing material and enough information to locate it;
  - (iv) contact information;
  - (v) a good-faith statement;
  - (vi) an accuracy statement "under penalty of perjury" that the complainant is authorized to act;
- **(i)(1)(A):** "a policy that provides for the termination in appropriate circumstances of subscribers and account
  holders" who are repeat infringers;
- **(g)(2):** restoring removed subscriber material after a counter-notice within 10–14 business days.

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- episteme-search hosts no user uploads, so §512(c) and (g) put-back do not fit its content. §512(d) does fit its
  result links.
- Whether any safe harbor covers its **own** stored copies, AI summaries or Answers is doubtful and is a counsel item
  (C-4).
- Engineering follows the prior private design input:
  - validate the six elements, with a `needs_info` state;
  - suppress only the references the notice lists;
  - put no purge hold on crawled content (a "put-back" is a lift plus re-ingest);
  - state a repeat-infringer clause in the terms of service.

### F4 — Titles and short phrases are not protected; one or two sentences are not covered by that exclusion

**Claim:** The Copyright Office treats "names, titles, and slogans" and "brief combinations of words" as
uncopyrightable. Its exclusion does not reach a one- or two-sentence description, which may carry enough original
authorship to be protected.
**Status:** VERIFIED (exclusion); the second sentence is an inference from the exclusion's scope, for counsel (C-1).
**Evidence:** <https://www.copyright.gov/circs/circ33.pdf> ("Circular 33 Works Not Protected by Copyright", PDF
revision 2021-03-26; text extracted locally):
- "Words and short phrases, such as names, titles, and slogans, are uncopyrightable because they contain an
  insufficient amount of authorship. The Office will not register individual words or brief combinations of words";
- the examples include "The title or subtitle of a work" and "The name of an individual";
- copyright excludes "any idea, procedure, process, system, method of operation, concept, principle, or discovery",
  and protection "will extend only to the original expression".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Headlines, outlet names and byline names may be displayed verbatim.
- Facts restated in Episteme's own words are not the publisher's expression.
- The publisher's description is a sentence or two, so the circular does not settle Q-22.

### F5 — The og/meta description is published for third-party display, and search engines show it

**Claim:** The Open Graph protocol defines `og:description` as "A one to two sentence description of your object",
for the purpose of letting "any web page … become a rich object in a social graph". Google documents that it
"sometimes uses the meta description HTML element" for its snippets. Publishers control snippet display with
`nosnippet`, `max-snippet:[number]` and `data-nosnippet`.
**Status:** VERIFIED
**Evidence:**
- <https://ogp.me/> (the definitions of `og:description` and `og:title`).
- <https://developers.google.com/search/docs/appearance/snippet>: "To prevent Google from displaying a snippet for
  your page in search results, use the nosnippet meta tag"; "To specify the maximum length for your snippets, use the
  max-snippet:[number] meta tag"; "You can also prevent certain parts of the page from being shown in a snippet by
  using the data-nosnippet attribute".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:** This is the main evidence for Reading A of Q-22. If the blurb is shown, the publisher's
own snippet controls bind it (REQ-B2-06).

### F6 — Content Signals: what counts as search and what counts as AI input; the `use` extension; Cloudflare's default blocks CCBot

**Claim:** Cloudflare's Content Signals Policy defines the three uses:
- "search: building a search index and providing search results (e.g., returning hyperlinks and short excerpts from
  your website's contents)";
- "ai-input: inputting content into one or more AI models (e.g., retrieval augmented generation, grounding, or other
  real-time taking of content for generative AI search answers)";
- "ai-train: training or fine-tuning AI models".

An absent signal "does not mean they have no preference". Cloudflare's current docs add an optional `use` field:
- `use=immediate`: "Interact, but store and reuse nothing";
- `use=reference`: "Index, excerpt, and link back";
- `use=full`: "Summarize and reproduce".

Cloudflare's managed robots.txt inserts `Content-signal: search=yes, ai-train=no, use=reference` and disallows CCBot
among other AI crawlers.
**Status:** VERIFIED
**Evidence:**
- <https://blog.cloudflare.com/content-signals-policy/> (published 2025-09-24; the definitions and the example
  `Content-Signal: search=yes, ai-train=no`).
- <https://developers.cloudflare.com/bots/additional-configurations/managed-robots-txt/> (the `use` extension, the
  managed default and the disallow list: Amazonbot, Applebot-Extended, Bytespider, CCBot, ClaudeBot,
  Google-Extended, GPTBot, meta-externalagent).
- <https://contentsignals.org/> answered with a JavaScript shell whose description points to the IETF AI Preferences
  work. Its definitions were not readable, so the Cloudflare pages are the source used.

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- **Uses that count as search.** Building the index and serving results (lexical search, dense retrieval and
  reranking used for ranking) are *search*.
- **Uses that count as AI input.** Summaries and Answer are *ai-input*.
- **`use`.** The `use` field is newer than Episteme-r2's parser, which ignores unknown keys. `use=reference` permits
  excerpts and links but not summaries, so this note maps it to `ai_input = deny`, and `use=immediate` to exclusion
  (D5).
- **CCBot.** Because the managed default blocks CCBot, many hosts that reserve AI use will be missing from CC-NEWS in
  the first place. A1 and A2 measure what remains.

### F7 — GitHub OAuth: no scope is enough for identity; the token is long-lived and should not be kept

**Claim:**
- An OAuth app that requests no scope gets "read-only access to public information (including user profile info …)".
- `GET /user` then returns the public profile (`id`, `login`, `name`, `avatar_url`, `email`, which is null when the
  user has set no public email, `company`, `location`, `bio` and others).
- `read:user` and `user:email` widen this.
- OAuth app tokens do not expire by default.
- `state` protects against CSRF, and PKCE `S256` is supported and "Strongly recommended".

**Status:** VERIFIED
**Evidence:**
- <https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps>: "(no scope)"; `read:user`
  "Grants access to read a user's profile data"; `user:email` "Grants read access to a user's email addresses";
  "users can edit their scopes, effectively granting your application less access than you originally requested".
- <https://docs.github.com/en/rest/users/users?apiVersion=2022-11-28#get-the-authenticated-user>: "Tokens without
  these scopes receive the public user response"; "If you do not set a public email address for email, then it will
  have a value of null".
- <https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps>: the code "will expire
  after 10 minutes"; tokens are long-lived unless expiry is enabled; `code_challenge_method` "Must be `S256`"; "a
  limit of ten tokens that are issued per user/application/scope combination".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Request no scope.
- Use the token once to read `/user`, then discard it.
- Store only the numeric id (the stable key), the login and timestamps (REQ-B2-28). Whether to collect an email is
  open question 4.

### F8 — Anthropic: no training on API content, 30-day deletion, a duty to tell users, and a rights warranty

**Claim:** Under Anthropic's Commercial Terms:
- "Anthropic may not train models on Customer Content from Services" (§B);
- the customer owns its Outputs (§B);
- the customer "must notify its Users, that factual assertions in Outputs should not be relied upon without
  independently checking their accuracy" (§D.3);
- the customer may not "resell the Services except as expressly approved" (§D.4), but may use them "to power products
  and services Customer makes available to its own customers and end users" (§A.1);
- the customer "represents and warrants that it has all rights and permissions required to submit Inputs" (§L.1).

Anthropic deletes API inputs and outputs "within 30 days of receipt or generation", with exceptions: usage-policy
flags (up to 2 years), legal requirements, zero-data-retention agreements and feedback (5 years). The Usage Policy
(effective 2026-11-12) requires AI-interaction disclosure for chatbots and agents and forbids infringing third-party
intellectual property.
**Status:** VERIFIED
**Evidence:**
- <https://www.anthropic.com/legal/commercial-terms> (metadata effective date 2025-06-17).
- <https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data> (redirected from the
  privacy.anthropic.com URL; article dated 2026-07-01).
- <https://www.anthropic.com/legal/aup>: the service "must disclose to users that they are interacting with AI rather
  than a human"; "Infringe, misappropriate, or violate the intellectual property rights of a third party".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Answer and summaries carry an AI label and an accuracy notice (REQ-B2-33).
- Answer takes a question, not an arbitrary prompt (REQ-B2-34). This keeps the service a product built on Claude
  rather than resale, and bounds cost.
- The privacy policy states the 30-day vendor retention.
- The §L.1 warranty over third-party articles is counsel item C-7.

### F9 — Voyage AI (MongoDB) trains on self-serve inputs unless the account opts out

**Claim:** Voyage AI's Terms of Service (last updated 2026-10-29) license customer content for training, as follows:
- "Unless you 'opt out' … you grant Voyage AI" a licence to use customer content "to train, improve, and otherwise
  further develop the Service" (§3);
- the opt-out works only prospectively: "it will apply only to Customer Content you submit after the time at which
  you opt out", and earlier data "may continue to be subject to Section 3(iii)";
- after opting out, "your Customer Content provided after such opt out will be immediately deleted";
- "You will need to have a payment method on file to opt-out";
- the customer warrants that "no Customer Content infringes or otherwise violates any third party intellectual
  property rights" (§8).

MongoDB's Atlas docs agree. For self-serve API requests the customer "can opt out from your prompts and generations
being used to train Voyage models", which requires "a valid payment method on file", by setting *Help Improve Voyage
AI Models* to Off under Organization Settings. Sales-sold customers' data is never used for training.
**Status:** VERIFIED for the terms. The **default toggle state** is not stated on the pages read, so the design
assumes "on".
**Evidence:**
- <https://www.voyageai.com/tos>.
- <https://www.mongodb.com/docs/voyageai/management/model-training-data/>.
- <https://www.mongodb.com/docs/atlas/tutorial/manage-organization-settings/>, section "Manage Data Collection for
  Voyage AI Model Training".

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z
**Implication for the spec:**
- Without the opt-out, every embedded article and every user query would become Voyage training data. That conflicts
  with publishers' `ai-train=no`, with Episteme's "trains no models" posture, and with user privacy.
- The opt-out must be on, with its date recorded, **before the first Voyage call of any kind**, including the
  program's own measured samples in wave 2 (REQ-B2-26; open question 6).
- The §8 warranty is counsel item C-7.

### F10 — Episteme-r2's posture, which K4 tells this service to match

**Claim:** Episteme stores full text and displays conservatively:
- **Two boundaries.** Rights are enforced at two places: display, and the prompt-construction gate.
- **Zero verbatim today.** The verbatim ceiling ships clamped to zero characters for every publisher class while the
  counsel or operator sign-off is pending.
- **Explicit signals.** An explicit `ai-input=no` blocks LLM input only. A TDMRep reservation maps to `aiTrain` only.
- **AI-crawler groups.** Robots groups that name AI crawlers are recorded, under "full use" by operator ruling.
- **Wire copy.** Wire copy gets "link, headline, teaser" with no stored full text, and paywalled or metered pages
  "metadata and teaser only".
- **The teaser is the publisher's description.** Episteme's `dek` (the teaser) is exactly the publisher's JSON-LD,
  `og:description` or meta description.
- **Third parties.** Today no body text reaches a third-party processing service, because Episteme embeds locally.

**Status:** VERIFIED (read)
**Evidence (Episteme-r2, repository-relative):**
- `docs/adr/ADR-0008-rights-store-aggressively-display-conservatively.md`: "summary + deep-link to the publisher, no
  substantial verbatim reproduction".
- `docs/adr/ADR-0081-rights-enforcement-boundary.md`: display, plus the gateway's `aiInput` gate, "never storage
  alone".
- `docs/adr/ADR-0110-rights-crawl-permission-gate.md`: the ceiling rider, truthful crawler identity, and a
  `crawl_blocked` source stops "serving new full-text-derived content".
- `docs/adr/ADR-0456-n13-snippet-ceiling-gate-and-h2-conservative-default.md`, decisions 3 and 6: the zero default
  governs `headline_teaser`, `rss_summary` and every other publisher class. `SnippetCeiling.scala` ships
  `ConservativeDefaultVerbatimChars = 0` and status `Pending`.
- `docs/adr/ADR-0525-acquisition-access-floor.md`:
  - decision 4 (a)–(c): AI-crawler groups are a signal only; explicit Content-Signal, TDMRep and RSL use
    most-restrictive composition; `LLM-Policy` is recorded only;
  - decision 9: the display is unchanged, and the operator's signed cap is accepted in place of counsel (CP-2 A8);
  - "Episteme trains no models".
- `src/main/scala/com/episteme/rights/RightsSignalParser.scala`: "TDMRep reservation is a TDM (training) opt-out →
  aiTrain=deny (its own axis only)".
- `docs/build/planning/2026-10-01_CP-F-decision-packet.md`, rulings 5 and 11: "`syndicated_wire` default |
  Accepted default: link/headline/teaser, no stored full text, until a licence exists"; "Operator accepts
  conservative defaults; no counsel gate requested. Display ceiling (ADR-0110) still honoured".
- `docs/adr/ADR-0600-jvm-extraction-tier-routing-guard-paywall-language.md`: a paywalled, metered or wire page
  "keeps metadata and the teaser only".
- `src/main/scala/com/episteme/extraction/MetadataExtractor.scala`: `dek` = JSON-LD `description`, then
  `meta[property=og:description]`, then `meta[name=description]`.
- `docs/adr/ADR-0647-rights-events-fan-out-dispatcher-mode-tombstone-crawl-blocked-event-operator-write.md`: a tombstone keeps "URL, headline, teaser (`dek`), metadata".
  `docs/adr/ADR-0777-the-inspector-surface-l-pipeline-requests-and-their-test-lane-and-processor-consumers-a31-as-a-suppression-only-rights-event-and-a32-as-a-grace-held-purge-event.md`: a version diff "names a body-text field (`lede`, `segments`, `body_ref`, `dek`) … but never
  shows its value".
- `docs/adr/ADR-0098-embedding-rights-exposure.md`: no API serializes a raw embedding vector.
- `docs/adr/ADR-0115-legal-defamation-private-individual-bar.md`: "Section 230 provides no immunity for Episteme's own
  AI-generated content" (Episteme's reading).
- `docs/adr/ADR-0117-legal-transparency-reporting.md`: the CCPA thresholds as recorded there.
- `docs/build/reports/RS3.71-vendor-data-handling.md`: "No body text or page HTML reaches a third-party processing
  service on the corpus path today"; the BGE embedder runs in process.

**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z (repository files)
**Implication for the spec:** This is the content of "match Episteme". Episteme is **ambivalent about the `dek`**: it
keeps the dek as metadata (tombstones, the wire teaser) yet hides it as body text (console diffs, the zero clamp).
That is why Q-22 has two readings. Two differences need deliberate handling:
- **Third-party embedding.** episteme-search embeds through a third-party API where Episteme embeds locally (D4).
- **Where wire and paywall rules apply.** episteme-search acquires through Common Crawl rather than its own crawler,
  so Episteme's wire and paywall rules apply at ingest, not at fetch (D6).

### F11 — What the prior private design input contributes

**Claim:** The prior private design input settled removal mechanics that carry over unchanged at micro scale:
- removal dominates every read path, enforced at read time against current state, never served from a cache;
- a suppressed item is reported exactly like an unavailable one, never with HTTP 451 and never disclosed item by
  item;
- the legal-takedown channel validates the §512(c)(3)(A) elements, holds incomplete notices in `needs_info`,
  publishes a designated-agent contact, and suppresses only the references listed;
- crawled content carries no purge hold (put-back is a lift followed by a re-fetch);
- an AI-use reservation excludes generative inputs but keeps search indexing;
- backups are never a hold mechanism, and restores apply the deny set first;
- erasure of crawled public pages is product policy;
- telemetry carries no query text.

**Status:** VERIFIED (read)
**Evidence:** prior private design input: the digest's cross-cutting part; its legal-obligation and privacy-defaults
decision record (items 1, 6, 8 and 9); its removal-reach decision record; and its legal-bases section ("an
engineering design, not legal advice; each statutory reading below is the design's working reading, for counsel to
confirm").
**Retrieved:** 2026-12-01T17:28:39Z–17:38:35Z (repository files)
**Implication for the spec:** D7's removal flow is that design reduced to one Postgres: one suppression table, one
read-time predicate and one purge job. No quorum, no regions and no epochs.

### F12 — California's privacy-policy statute could not be read

**Claim:** California's Online Privacy Protection Act (Bus. & Prof. Code §22575) is commonly cited as requiring a
posted privacy policy from websites that collect personal information from California residents. Its text could not
be read here.
**Status:** INACCESSIBLE. leginfo.legislature.ca.gov, law.justia.com and oag.ca.gov all answered HTTP 403, to the
fetch tool and to a plain HTTPS download.
**Evidence:** the attempts at 2026-12-01T17:33:38Z.
**Retrieved:** INACCESSIBLE
**Implication for the spec:** A privacy policy is required here as **product policy** regardless (REQ-B2-25; Episteme's
CP-F ruling 12 treats a privacy notice as an operator action). The statutory duty and its contents, including the
do-not-track disclosure, are counsel item C-11.

## Q-22 — Is the publisher's og/meta description verbatim text?

**The question (ledger Q-22):** under "match Episteme" (zero verbatim text), may results show the publisher's own
og/meta description, the "publisher blurb" of D13?

**What the blurb is.** It is the first non-empty value among JSON-LD `description`, `og:description` and
`<meta name="description">`. That is the field Episteme-r2 calls `dek` (F10). It is a sentence or two, written by the
publisher, often a promotional dek and sometimes the article's first sentence. A1 measures how often it is present
and how often it repeats the lede.

### Reading A — the blurb is publisher metadata, not article text

Arguments:
1. The publisher wrote it **for display by others**. OGP defines it as a description for rich previews (F5), and
   search engines show it as a snippet (F5).
2. The publisher has a **standard off-switch** (`nosnippet`, `max-snippet`) that a well-behaved service can honour
   (F5).
3. Episteme itself treats it as **holdable metadata**:
   - its operator's wire ruling keeps "link/headline/teaser", and the teaser *is* the dek (F10);
   - its rights table gives `headline_teaser` and `rss_summary` "as given / allow" by default
     (`docs/spec_src/05a_intelligence_source_acquisition_extraction.md`);
   - its tombstones keep the dek beside the headline (F10).
4. K4 already lists "the publisher's own blurb" among the permitted outputs. Only its status as "verbatim" is open.
5. It costs **$0**. Under K6, the alternative is an Opus summary per result, which the budget cannot buy for every
   result.

### Reading B — the blurb is verbatim publisher prose, so zero means zero

Arguments:
1. One or two sentences can be original expression. Circular 33's exclusion covers titles and short phrases, not
   descriptions (F4).
2. Episteme's shipped display clamps verbatim text to **0 characters for every publisher class, `headline_teaser` and
   `rss_summary` included**, while sign-off is pending. It also treats the `dek` as a body-text field whose value is
   never shown in diffs (F10). D9's bracket says "zero verbatim text until counsel signs off".
3. Some blurbs *are* the article's opening sentence, so Reading A would sometimes display article text.

### Recommendation: Reading A, guarded (for the operator to rule at G1)

Show the blurb, with guards that answer Reading B's strongest points:

| Guard | Answers |
|---|---|
| **Declared only.** Show the publisher-declared description and nothing derived from the body. Never fall back to the first paragraph, unlike Episteme's 300-character teaser fallback. | B3, in part |
| **Snippet directives honoured** (meta robots and `X-Robots-Tag`): `nosnippet` means not shown; `max-snippet:N` truncates to N characters, 0 means not shown, and -1 means no limit. | publisher control |
| **Capped at 300 characters**, cut at a word boundary with an ellipsis. Versioned config. | a long "description" that is really the article |
| **Attributed and labelled.** A distinct field (B1 names it, for example `publisher_description`) states that it is the publisher's text and where it came from, next to the link. Never merged with the AI summary. | attribution |
| **Per-host and per-URL off switch** on a publisher's request (D7). | publisher control |
| **Never shown for a host or URL with `search=no` or `use=immediate`** (such documents are not listed at all). | publisher control |
| **Off by default until the ruling.** Until G1 records a ruling, `display_publisher_description = false`, so the shipped default is zero verbatim prose, as in Episteme. | B2 |

**Stricter variant A′.** Also hide a blurb that repeats the body: one sharing a run of at least k normalized words
(D2's k) with the first two sentences of the body. A1's measured lede-overlap rate tells the operator what A′ costs.

**Why A over B.**
- It matches what search engines do with the same field, and it honours the publisher's standard controls.
- Episteme's own operator rulings already let the teaser travel with the link (wire rule 5).
- Reading B leaves free-tier results as title plus outlet, unless the LLM budget pays for summaries.

**Why not unconditional A.** Episteme's display boundary today shows zero characters, so showing anything is a
departure that someone must own. Episteme's precedent lets that owner be the operator: the operator's signed cap was
accepted in place of counsel (ADR-0525 decision 9; CP-F ruling 11). Counsel confirmation stays listed (C-1).

**What each ruling changes downstream.**
- **A or A′:** B1 adds the field (nullable); C3 extracts the three tags and the snippet directives; the projection
  applies the guards.
- **B:** the field is absent from every contract, and the "summary slot" is only the on-demand AI summary (C4 sizes
  its quota).

## Decisions

### D1 — The display contract: what may leave the system

**Decision:** Documents reach the outside world only through one **display projection**, a single function and response
model shared by REST, MCP, webhook payloads, the web page and error bodies. The projection may emit only the fields
below. B1 names them; this table fixes what each may contain.

| Content | Source | Verbatim publisher text? | Emitted when |
|---|---|---|---|
| Headline | JSON-LD `headline` / `og:title` / `<title>` | yes, a title (F4) | the document is listable |
| Outlet name, canonical URL, published and first-seen dates, language, section, topics | outlet registry, metadata, derived | no | listable |
| Byline names | document metadata | names only (F4) | listable; never contact details |
| Publisher description | the declared blurb | **yes; Q-22** | only if the Q-22 ruling and its guards allow |
| AI summary | Claude, on demand | no (the D2 guard) | `ai_input = allow`; the body is stored (not teaser-only); not `summary_disabled` |
| Answer prose and citations (headline, outlet, URL) | Claude | no (the D2 guard) | sources with `ai_input = allow` only |
| Scores, ranks, ids, counts | computed | no | always |
| **Never:** body text, lede, passages, highlights, snippets cut from the body, raw HTML, image or thumbnail URLs, embedding vectors, the rights signals' raw text | — | — | never |

**Alternatives rejected:**
- *Field-level checks in each endpoint*: one forgotten path leaks, which is why Episteme made its ceiling structural.
- *Short body snippets* ("highlights"): this is the verbatim display that K4 forbids.
- *Image URLs as "just links"*: clients render them, which is in-line display of a copyrighted image (C-13).

**Why:** K4 and ADR-0008. A single projection plus a canary test (REQ-B2-01 to -03) gives Episteme's structural
guarantee without its rights-class machinery.

**Revisit when:** a licence or partner agreement allows more for a named outlet. That becomes a per-outlet allowance in
the projection, never a field opened globally.

### D2 — Zero verbatim, made operational

**Decision:** There are two quantities.
- **Deliberate display:** 0 characters of body text, always. Nothing in D1 can carry it.
- **Incidental overlap in generated prose** (summaries, Answer):
  - prompts instruct the model to paraphrase, never to quote sources, including reported speech;
  - a deterministic **overlap guard** rejects any output sentence that shares a run of at least **k = 10**
    consecutive normalized words with any source body in that call's context. Normalization is case-folding,
    stripping punctuation and collapsing whitespace. Runs that lie wholly inside the source's headline do not count.
  - For a summary, the guard regenerates once, then fails closed: no summary, and the response says so.
  - For streamed Answer, the guard checks each sentence before flushing it and drops a failing sentence, counting the
    drop. C4 sets the user-visible behaviour.
  - k is versioned config. Changes are logged.

**Alternatives rejected:**
- *k = 0 or 1*: names, numbers and common phrases always overlap, so every output would fail.
- *No guard, prompt only*: unverifiable.
- *An LLM judge*: costs Opus tokens per call (K6) and is not deterministic.

**Why:** Episteme's zero is a display ceiling on quotes. Generated prose needs a measurable test of "no verbatim". Ten
words is longer than titles, names and most proper nouns (F4) and shorter than a copied sentence. The number is
PROPOSED, an assumed value for counsel (C-3) and for D3 to measure (the hit rate on the golden set).

**Revisit when:** D3 measures a hit rate above 2% of calls, which means the prompt needs work, or counsel sets a
number.

### D3 — Q-22: Reading A, guarded, off until G1 rules

This is the recommendation in [Q-22](#q-22--is-the-publishers-ogmeta-description-verbatim-text) above.
**Alternatives rejected:** unconditional A, and B, with the reasons given there. **Revisit when:** counsel rules (C-1),
or a publisher objects at scale (more than 5 host-level blurb opt-outs a quarter).

### D4 — The LLM-input gate and what counts as "AI input"

**Decision:** Every document carries a resolved `ai_input` value (`allow` or `deny`), computed most-restrictive over
the document's page-level signals and its host's current signals (D5 lists them).

| Signal (where read) | Effect |
|---|---|
| `Content-Signal: ai-input=no` in the host's robots.txt, in the `*` group or a group naming CCBot or episteme-search's token, matched to the path | `ai_input = deny` |
| An RSL `License:` directive that prohibits ai-input or ai-use | `ai_input = deny` |
| A page `noai` token in `<meta name="robots">` or `X-Robots-Tag` (from the WARC record) | `ai_input = deny` (adds a non-standard but explicit signal that Episteme does not parse; restrictive direction) |
| `use=reference` or `use=immediate` (Cloudflare extension) | `ai_input = deny` (`use=immediate` also excludes, D5) |
| TDMRep `tdm-reservation: 1` (file, header or meta) | **Recommended:** `ai_input = deny` as well as `ai_train = deny`. Episteme maps it to `ai_train` only. Operator question 2. |
| Host `crawl_blocked` (D5) | `ai_input = deny` |
| Publisher request (D7) or operator `summary_disabled` | `ai_input = deny` for that scope |
| A robots group naming an AI crawler (GPTBot, ClaudeBot, Google-Extended, …), or `LLM-Policy` | recorded only (Episteme operator ruling, "full use") |
| `ai-train=no`, alone | recorded. The service trains nothing; the vendor rule (D9) keeps text out of vendor training. |
| No signal, or a host robots.txt answering 4xx | `allow` (Episteme's conservative default for crawled text: `aiInput: allow`) |
| A host whose robots.txt has **never** been read successfully | `deny` until the first good read |

Three rules follow:
- **The single gate.** One prompt builder is the only code that puts document text into a Claude request. It refuses
  documents with `ai_input = deny`.
- **No third-party model calls for denied documents.** A document with `ai_input = deny` is **never sent to a
  third-party model API**: not for embedding, not for reranking, not to Claude. It is indexed lexically on the VM
  only and fused into results by C2's rule, so it remains findable.
- **Search uses stay search.** For every other document, embedding and reranking are *search* uses (F6), not AI
  input.

**Alternatives rejected:**
- *Embed `ai_input = deny` documents through Voyage, as Episteme does locally.* episteme-search's embedder is a third
  party's model, so this would put reserved text into "one or more AI models" (F6's ai-input wording) and onto a
  vendor's servers. Episteme's ruling relied on local embedding (F10).
- *Exclude reserved documents from search.* This drops pages the publisher allowed for search, and both inputs keep
  search (F11).
- *Per-call-site checks.* Episteme rejected them as forgettable (ADR-0081).

**Why:**
- K4: "Explicit AI-use opt-out signals exclude a document from LLM input".
- The restrictive extensions (`noai`, `use=`, TDMRep) cost little: A1 and A2 measure their prevalence among US outlets
  and the cost is expected to be small. They are what an unlicensed free demo can most easily defend.

**Revisit when:**
- A1 or A2 measures more than 10% of admitted documents denied by one signal; the operator then weighs that signal's
  cost.
- A standard (the IETF AI preferences vocabulary) replaces these signals.
- Counsel rules on C-9.

### D5 — Listing exclusion and the `crawl_blocked` state

**Decision:**
- **`search=no` or `use=immediate`.** A document under `Content-Signal: search=no` (Episteme's `index` axis) or
  `use=immediate` is **not ingested**. A stored one is removed within 24 h of the signal being observed (the D7 purge
  path, basis `signal_optout`).
- **`crawl_blocked`.** A host whose current robots.txt disallows the document's path to **CCBot** (the crawler
  episteme-search relies on) or to `*` is marked `crawl_blocked`:
  - no further documents are ingested from it;
  - `ai_input = deny` for all its documents, and their cached summaries are invalidated;
  - stored documents stay listable as metadata until they age out.

  This follows Episteme's rule that a move into `crawl_blocked` stops "serving new full-text-derived content", with
  nothing deleted on that path.
- **Signal reads.** Hosts are read by an identified episteme-search fetcher (user agent plus a bot information page;
  robots.txt and `/.well-known/tdmrep.json` only) at least weekly. RFC 9309 status rules apply:
  - a 4xx means no signals;
  - a 5xx or a timeout keeps the last known value;
  - a never-read host is treated as denied, per D4.

**Alternatives rejected:**
- *Ignore robots.txt, because Common Crawl already obeyed it at crawl time.* A later disallow is the publisher's
  current wish.
- *Delete on a CCBot disallow.* Stricter than Episteme, which keeps stored text and stops deriving from it.

**Why:** "Match Episteme". Truthful identity (ADR-0110). The cost of these reads is small: about 150 hosts, twice a
week.

**Revisit when:** the Episteme adapter (K3) supplies Episteme's own per-source rights block. episteme-search then uses
the most restrictive of that block and its own reads (REQ-B2-41).

### D6 — Wire copy and paywalled pages: teaser only

**Decision:** At ingest, a document recognised as **wire copy**, or as **paywalled or metered**, keeps metadata and
the publisher-declared teaser only, with no stored body:
- wire is recognised by Episteme's markers: JSON-LD `sourceOrganization`, `provider` or `copyrightHolder`, a byline,
  or a dateline such as `PLACE (AP) —`;
- paywalled or metered pages are recognised by JSON-LD `isAccessibleForFree: false` or DOM paywall markers.

Such documents:
- are embedded on headline plus teaser;
- get no AI summary;
- may enter an Answer context only through headline and teaser, and only if `ai_input = allow`.

**Alternatives rejected:**
- *Store the wire body for LLM grounding without displaying it.* This contradicts Episteme's operator ruling ("no
  stored full text, until a licence exists").
- *Drop wire copy entirely.* That loses the event and the outlet's link.

**Why:** CP-F ruling 5 and CP1-18 (ii), carried by ADR-0600. Paywalled full text may appear in CC-NEWS HTML because
metered sites often serve it to crawlers. Episteme does not keep it, and neither does this service.

**Revisit when:** A1 measures a wire-plus-paywall share large enough to make Answer weak (C4 and D3 judge), or a wire
licence exists. This is operator question 3, because the corpus cost is the operator's.

### D7 — Removal and takedown

**Decision:** Removal works through one suppression table and one read-time predicate.

1. **Record.** A suppression is an append-only record with these fields:
   - `scope`: a document id, a canonical-URL key, a host, or a host plus path prefix;
   - `effect`: `remove` (not listable), `ai_off` (`ai_input = deny`) or `blurb_off`;
   - `basis`: `dmca_notice`, `publisher_request`, `legal_order`, `privacy_request`, `policy`, `signal_optout` or
     `crawl_blocked`;
   - `request_ref`, `actor`, `received_at`, `effective_at`;
   - an optional `reason`.

   A lift is a new record that names the ids it lifts.
2. **Enforcement.** Suppressions are applied inside every candidate query before its top-k cut, and re-checked at
   hydration and on every cache read: the summary cache, any Answer cache, Monitor matching, MCP and similar
   documents. A suppressed document answers exactly like an unknown id. There is no HTTP 451 and no per-item notice
   to API users.
3. **Purge.** Within 24 h of `effective_at` for `remove`, the job deletes:
   - the body, the vectors, the publisher description and the AI summary;
   - any cached Answer that cites the document;
   - the document row.

   Only the suppression record remains (a hashed URL key, the scope and the basis), and it blocks re-ingest. `ai_off`
   and `blurb_off` purge only the summary or the description.
4. **Intake.** A `/legal` page publishes the designated agent and email and offers a web form. A DMCA notice is
   checked for §512(c)(3)(A)(i)–(vi) (F3), and a notice missing elements other than (ii)–(iv) moves to `needs_info`.
   The operator applies valid notices with an admin command. Targets:
   - acknowledge within 2 business days;
   - apply within 1 business day of a valid notice;
   - the system applies within 60 s of the command.
5. **Publisher opt-outs (no DMCA formalities).** These are accepted from a requester who proves control of the
   domain, by email from the domain or a DNS TXT token. The effects are `remove`, `ai_off` or `blurb_off`, by host or
   URL.
6. **Privacy requests about people named in articles** are product policy, decided case by case on documented
   criteria (for example personal contact data, minors, sealed records). The 90-day window limits every exposure
   anyway.
7. **Put-back.** Crawled content has no purge hold. A justified restore (for example a notice from a non-owner) is a
   lift followed by re-ingest from the recorded WARC location (REQ-B2-17).
8. **Repeat infringers.** The terms of service state a policy that terminates accounts that repeatedly use the
   service to infringe, for example by republishing outputs as the publisher's text (§512(i)).

**Alternatives rejected:**
- *Index-time deletion only*: a cached or in-flight path serves the item.
- *HTTP 451*: discloses a demand.
- *A §512(g) put-back hold*: concerns subscriber-hosted material (F3, F11).
- *Automated takedown without operator review*: abuse by false notices, at no real cost saving at this volume.

**Why:** F3, F11, and Episteme's rights events (ADR-0647) reduced to one store.

**Revisit when:** more than about 20 requests a month (automate intake), or a hosted-content feature appears (then
§512(c) and (g) apply).

### D8 — The DMCA designated agent

**Decision:** Register the agent with the Copyright Office before public launch, with these details:
- the service provider's full legal name and a physical street address;
- alternate names `episteme-search`, `search.episteme.live` and `episteme.live`;
- the agent's name, address (a P.O. box is allowed), telephone and email.

Publish the same details on `/legal`. Record the registration date in the operations log, and alert 60 days before
expiry. Renew or amend for $6.
**Alternatives rejected:**
- *Not registering*: forfeits §512 protection for links, where it most plausibly applies, to save $6.
- *Reusing Episteme's designation*: it would need `search.episteme.live` as an alternate name and the same legal
  entity (operator question 5).

**Why:** F2 and F3. **Revisit when:** the legal entity or the address changes (the designation must be amended).

### D9 — Vendors: who sees article text and query text

**Decision:** Exactly two third parties receive document text or user query text.
- **Voyage**, for embeddings and reranking. It receives document text (`ai_input = allow` only) and query text. Its
  training opt-out is on, with a payment method on file, **before the first call**.
- **Anthropic**, for summaries and Answer. It receives context packs (`ai_input = allow` only) and query text, does
  not train on them, and deletes them within 30 days.

Everything else follows from that rule:
- **Edge.** Cloudflare (Q-24) sees request traffic, including query text in URLs and bodies, as an edge processor. It
  receives no article text beyond what responses already contain.
- **GCP.** GCP hosts everything.
- **No other processors.** No logging, APM or analytics vendor receives body or query text.

These four are the processors listed in the privacy policy.
**Alternatives rejected:**
- *Use Voyage without opting out*: publishers' text and users' queries become training data (F9).
- *Rely on Voyage's free allowance without a payment method*: the opt-out is not available then (F9).

**Why:** F8, F9, Episteme's RS3.71 inventory, and K5.

**Revisit when:** a vendor changes its terms (check at each deploy-checklist run), or a zero-data-retention agreement
becomes available.

### D10 — Accounts and GitHub OAuth data

**Decision:**
- **The flow.** The OAuth flow requests **no scope**, with `state` and PKCE `S256`.
- **The token.** It is used once, in memory, to read `GET /user`, then dropped. It is never written to the database,
  logs or session.
- **Stored.** `github_user_id`, `login` (refreshed at each sign-in), `created_at`, `last_sign_in_at`, the accepted
  terms-of-service version and time, the API keys (as hashes, C6) and the Monitors.
- **Not stored.** Name, email, avatar, bio, location, company and follower counts.
- **Self-serve deletion.** Deleting an account revokes its keys and deletes its monitors and the account row at once.
  Request logs that name its key id age out within 30 days, and backups within 14.
- **Abuse exception.** An account terminated for abuse leaves a salted hash of its GitHub id, kept 12 months to block
  re-registration.

**Alternatives rejected:**
- *`user:email` scope with stored email*: more personal data, kept for notices the service can make on the dashboard
  and docs changelog instead (operator question 4).
- *Storing the token to re-check the profile*: a long-lived credential for nothing (F7).

**Why:** K2, K13, F7, and data minimization.

**Revisit when:** the service needs to reach users directly, for example for key-leak notices or terms changes; then
ask for consent to an email.

### D11 — Retention schedule

**Decision:**

| Data | Kept | Deleted by |
|---|---|---|
| Document body, teaser and publisher description | until window date + 90 days (window date = the publication date if plausible, else the first-seen date); deletion job daily; hard bound 97 days | retention job; suppression purge (24 h); `search=no` (24 h) |
| Document embeddings, lexical index entries, metadata row | same as the body | same |
| AI summary cache | until the document is deleted; invalidated on a rights change, a suppression or a model change | same |
| Answer cache, if C4 adds one (contains query text) | at most 30 days | expiry |
| Suppression records | while active; lifted ones 3 years (audit; PROPOSED) | job |
| Takedown and request records, including the requester's contact details | 3 years after close (PROPOSED; C-12) | job |
| Account row, key hashes, Monitors (query, filters, webhook URL, signing secret) | while they exist | user action; account deletion |
| API request log (time, key id, endpoint, status, latency, cost units, client IP, query text) | **30 days** (Q-28) | TTL job |
| Usage aggregates per key per day (no query text) | 13 months (PROPOSED) | job |
| Global aggregates (no key, no query text) | indefinitely | — |
| LLM call ledger (call id, document ids with `ai_input` at call time, tokens, cost; **no prompt text**) | 13 months (cost audit; PROPOSED) | job |
| Application logs (never body text, query text or keys) | 30 days | log retention |
| Database backups | **at most 14 days** (PROPOSED; D1 may shorten) | lifecycle rule |
| Rights-signal observations per host | 13 months (PROPOSED) | job |
| At Anthropic | at most 30 days; up to 2 years if flagged (F8) | vendor |
| At Voyage | deleted on receipt once opted out (F9) | vendor |
| GitHub OAuth token | never stored | — |

Under this schedule no article text lives anywhere longer than 97 days plus 14 days of backup.

**Alternatives rejected:**
- *Keep metadata forever for an archive*: outside K3's 90-day window, and a growing liability.
- *Query text in long-term analytics*: Q-28 rules it out.

**Why:** D14, Q-28 and K13. Restores re-apply the suppressions and the retention cut before serving (F11).

**Revisit when:** the window changes, or Episteme's adapter brings its own retention classes.

### D12 — Terms of service, acceptable use and privacy policy: the clauses the system depends on

**Decision:** Before the public tier opens (M4), three documents are published. Counsel drafts or reviews them (C-10,
C-11). Each clause listed here is one the engineering relies on.

**Terms of service:**
- a free, as-is service with no SLA;
- quotas and rate limits that may change;
- key secrecy, one account per person and no key sharing or resale;
- **eligibility**: at least 18 or the age of majority (working default; C-10);
- terms acceptance recorded at sign-up;
- material changes announced at least 30 days ahead on the dashboard and in the changelog;
- the DMCA notice procedure and the agent;
- the repeat-infringer policy;
- AI outputs labelled as AI, with the Anthropic §D.3 accuracy notice;
- **outputs:** users must keep the source link and must not present summaries or Answers as the publisher's text;
- the right to suspend or terminate;
- disclaimers and a liability cap;
- governing law (counsel).

**Acceptable use:**
- no unlawful use;
- no use that violates Anthropic's Usage Policy (Answer runs on Claude; F8 §D.2);
- no attempt to reconstruct or bulk-export article text or the corpus;
- no use of the service or its outputs to train machine-learning models;
- no quota evasion through multiple accounts;
- no automated sign-ups;
- no probing or attacking the service;
- no harassment, or targeting of private individuals, through Monitors.

**Privacy policy:**
- **What is collected:** the GitHub id and login, key hashes, Monitors, request logs (including IP and query text,
  30 days) and usage aggregates.
- **Why:** service operation, quotas, abuse prevention and debugging.
- **Where it goes:**
  - query text goes to Voyage and Anthropic;
  - the processors are GCP, Cloudflare, Anthropic, Voyage (MongoDB) and GitHub (sign-in);
  - each processor's retention is stated.
- **Retention:** the D11 schedule.
- **No sale, no advertising, no cross-site tracking.** Cookies are the session cookie and whatever the edge provider
  sets.
- **Rights:** self-serve deletion and a contact address for requests.
- **Statutory items:** a do-not-track statement and any other statutory items (C-11).

**Bot information page** (D5): the user agent, what it reads (robots.txt and `tdmrep.json` only) and a contact
address.

**Alternatives rejected:** *launch without terms or a privacy policy*. A public sign-up flow, OAuth and vendor
processing need all three; Episteme counts its privacy notice as an operator action (CP-F ruling 12).

**Why:** K2, F1, F3, F8, F9 and F12. **Revisit when:** a paid tier, a non-US launch, or a feature that hosts user
content.

### D13 — AI output: labelling, attribution and corrections

**Decision:**
- **Labelling.** Every summary and Answer carries a machine-readable marker that it is AI-generated, with the model id
  (B1 names the field). The docs, the MCP tool descriptions and the terms of service carry the §D.3 accuracy notice.
- **Attribution.** Prompts make summaries and Answers attribute statements to their cited outlets ("according to
  …"). Answer states nothing about a named person that its cited sources do not state (C4 builds it; D3 measures
  citation faithfulness).
- **Corrections.** A report path (form and email) lets anyone flag an AI output. The operator can purge it and set
  `summary_disabled` on a document or host.

**Alternatives rejected:** *unlabelled prose*. It breaks Anthropic's usage policy for agents and chatbots, and Episteme
defaults AI-disclosure to true (ADR-0113).

**Why:**
- F8.
- Episteme's reading that its own AI content has no Section 230 immunity (ADR-0115). episteme-search's summaries are
  its own content, so they get Episteme's caution (C-5).

**Revisit when:** counsel rules on C-5, or D3 shows a faithfulness rate below its gate.

## The policy as engineering: what the system stores, displays, refuses, logs and deletes

| Verb | Rule (requirement) |
|---|---|
| **Stores** | For each document: metadata, the declared publisher description and snippet directives, the body (except wire and paywalled pages: teaser only), lexical index entries, Voyage vectors (only if `ai_input = allow`), a resolved rights record with the raw signals and their observation times, and provenance (WARC file, offset, crawl id) (REQ-B2-07, -15, -17). For each user: GitHub id, login, timestamps, terms version, key hashes and Monitors (REQ-B2-28). Never stored: the GitHub token, personal contact data extracted from articles, or prompt text beyond the summary cache (REQ-B2-16, -38). |
| **Displays** | Only D1's fields, through one projection (REQ-B2-01 to -03). The publisher description only under the Q-22 ruling and its guards (REQ-B2-06). AI text is labelled (REQ-B2-33). |
| **Refuses** | Body text in any output. LLM input from `ai_input = deny` documents, and any third-party model call on them (REQ-B2-10, -11). Ingest under `search=no` or `use=immediate`, or from `crawl_blocked` hosts (REQ-B2-12, -13). Suppressed documents on every path, answered as unknown (REQ-B2-19). Free-form prompts to Answer (REQ-B2-34). Raw vectors (REQ-B2-37). Image URLs (REQ-B2-42). Any Voyage call before the opt-out is recorded (REQ-B2-26). |
| **Logs** | Request logs for 30 days, the only place query text lives (REQ-B2-31). The LLM call ledger with document ids and their `ai_input` at call time, without prompt text (REQ-B2-38). An append-only audit of rights-signal changes, suppressions, lifts and policy-config changes (REQ-B2-39). Never: body text, keys or tokens. |
| **Deletes** | Documents within 97 days of their window date (REQ-B2-30). Suppressed content within 24 h (REQ-B2-20). Request logs at 30 days. Backups at 14 days, with restores re-applying suppressions first (REQ-B2-32). Accounts on request (REQ-B2-29). |

## Counsel items

The design runs on the working default shown until counsel, or the operator by an explicit ruling as Episteme's CP-F
ruling 11 allows, decides otherwise.

| id | Question for counsel | Working default in this design |
|---|---|---|
| C-1 | Is displaying the publisher's declared og/meta description (at most 300 characters, attributed, linked, snippet directives honoured) a lawful use? (Q-22) | off until the G1 ruling; Reading A recommended |
| C-2 | Storing the full text of CC-NEWS articles for 90 days, and generating AI summaries and Answers from it: fair use, and the derivative-work or abridgement risk. Episteme-r2 records the live cases (CNN v. Perplexity, NYT v. OpenAI, Thomson Reuters v. ROSS, in ADR-0110); they were not read here. | Episteme's posture: store internally, summary plus link, zero verbatim |
| C-3 | The incidental-overlap threshold k for generated prose (D2): Episteme's counsel-set ceiling in another form | k = 10 normalized words (PROPOSED) |
| C-4 | Does §512 protect anything beyond the result links (stored copies, AI summaries, Answers)? Is a repeat-infringer policy meaningful for a service with no user-hosted content? | register the agent anyway; validate notices; state the policy |
| C-5 | Defamation, and Section 230's reach, for AI summaries and Answers about named people | Episteme's reading: no immunity; attribution framing, labelling and a corrections path |
| C-6 | Common Crawl's terms: the AI-use indemnity, the PII clause, and whether publishers' own website terms bind a downstream user of crawled copies | accepted, matching Episteme's ruling that ToS signals are recorded, not blocking (ADR-0525 decision 3) |
| C-7 | The vendor warranties that episteme-search has the rights to submit third-party articles (Anthropic §L.1, Voyage §8) | accepted risk; only `ai_input = allow` text is sent |
| C-8 | Anthropic §D.4 "resell the Services": is a free public Answer API or MCP tool resale? | Answer is a retrieval product, not a prompt proxy (REQ-B2-34) |
| C-9 | The readings of AI-use signals: does a TDMRep reservation, a named-AI-crawler group (for example Google-Extended) or the `use` extension exclude LLM input? Is embedding through a third-party API "AI input"? | D4: TDMRep, `noai` and `use=` deny; AI-crawler groups are signal-only; denied documents are never sent to a vendor |
| C-10 | Terms of service: the contracting entity, governing law, liability cap, disclaimers, minimum age | at least 18; disclaimers as is; entity per operator question 5 |
| C-11 | Privacy law: CalOPPA's posting and do-not-track duties (F12, INACCESSIBLE here), CCPA applicability (Episteme ADR-0117 records the thresholds), GDPR for non-US sign-ups, children's privacy | publish a privacy policy covering D12's list; the same deletion rights for everyone; no users under 18 |
| C-12 | Retention of takedown notices and the requester's personal data | 3 years after close (PROPOSED) |
| C-13 | Returning publisher image or thumbnail URLs (in-line linking) | never at launch |
| C-14 | Privacy-based removal requests about people named in public news | product policy, case by case (D7.6) |
| C-15 | The DMCA designation's service-provider street address when the operator is an individual or small entity (a P.O. box needs a Copyright Office waiver) | operator question 5 |

## Open questions

1. **(operator)** Q-22: rule Reading **A guarded** (recommended), **A′** (also hide blurbs that repeat the body), or
   **B** (never show the blurb). Until ruled, the blurb stays off.
2. **(operator)** A TDMRep reservation, a page `noai` or `use=reference|immediate`: exclude the document from LLM input,
   as recommended in D4, a restrictive departure from Episteme's TDM-as-training-only mapping, or match Episteme
   exactly? This answers `03_A3` open question 1. A1 and A2 supply the prevalence.
3. **(operator)** Wire copy and paywalled pages teaser-only (D6, matching Episteme's CP-F ruling 5 and CP1-18 (ii)).
   Accept the effect on Answer quality, which A1 measures, or carve out an exception?
4. **(operator)** Collect a verified email (`user:email` scope) for key-leak and terms notices, or stay at no scope and
   reach users through the dashboard and changelog only (recommended)?
5. **(operator)** Which legal entity operates `search.episteme.live` (the terms of service, the privacy policy and the
   DMCA designation all need it), which street address, and who is the designated agent? Reuse Episteme's entity and
   agent with added alternate names?
6. **(operator, time-critical)** Before **any** Voyage call, including wave-2 measured samples (C2, C4) and the eval
   runs under Q-27: put a payment method on the account and switch *Help Improve Voyage AI Models* to Off. The opt-out
   does not reach content sent before it (F9). Who records the date?
7. **(operator)** Engage counsel before public launch (M4) on C-1 to C-15, or accept the working defaults by ruling,
   as Episteme's CP-F ruling 11 did?
8. A1 to measure on its sample:
   - how often the blurb is present, its length distribution and how often it overlaps the lede;
   - the prevalence of `nosnippet`, `max-snippet` and page `noai`;
   - the prevalence of `ai-input=no`, `search=no`, `use=` and TDMRep among admitted hosts;
   - the shares of wire and paywalled documents.

   These set the cost of D3 to D6.
9. D3 to measure the overlap guard's hit rate (k = 10) on the golden set, and a sample of D2's normalizer on reported
   speech.

## Spec requirements emitted

| id | level | stage | requirement | acceptance check |
|---|---|---|---|---|
| REQ-B2-01 | MUST | M1 | Every outward path (REST, MCP, webhook payloads, the web page, error bodies) serializes document content through one display projection whose response models have no field able to carry body text. | A schema test enumerates every response model and fails on any field fed from the body, lede, passages or raw HTML. |
| REQ-B2-02 | MUST | M1 | No output or log ever contains body text. | A fixture document's body holds a unique canary token. An integration test calls every endpoint, MCP tool and webhook delivery, and scans the application and request logs; the canary never appears. |
| REQ-B2-03 | MUST | M1 | The projection emits only D1's permitted content. | A contract test against the OpenAPI document: no field outside D1's list. |
| REQ-B2-04 | MUST | M3 | No summary or Answer sentence shares a run of at least k normalized words with any source body in its context, except runs inside that source's headline. A summary regenerates once, then fails closed; a streamed Answer drops the failing sentence and counts it. | An adversarial fixture whose fake model copies a 12-word span: the summary is refused, and the Answer drops the sentence and increments the counter. |
| REQ-B2-05 | MUST | M3 | k (default 10), the blurb switch, the blurb cap (300) and the retention days are versioned config. Every change is logged with who, when and the old and new values. | A config change without the audit row fails the test. |
| REQ-B2-06 | MUST | M1 | The publisher description is emitted only when `display_publisher_description` is true (default false until Q-22 is ruled). It is taken only from JSON-LD `description`, `og:description` or `meta[name=description]`, never from the body. It is truncated to the cap. It is omitted under `nosnippet`, `max-snippet:0` or a `blurb_off` suppression, and truncated to N under `max-snippet:N`. | Fixture pages covering each directive and source, with the switch on and off. |
| REQ-B2-07 | MUST | M0 | Every ingested document has a resolved rights record (listable, `ai_input`, blurb display, the raw signals with observation times, the classification method). A document without one is treated as not listable at read time. | An ingest test asserts a non-null record. A read test with the record deleted returns "not found". |
| REQ-B2-08 | MUST | M0 | Each admitted outlet host's robots.txt and `/.well-known/tdmrep.json` are read at least weekly by an identified fetcher (a user agent naming a public bot page), applying RFC 9309 status semantics. A never-read host has `ai_input = deny`. | A scheduler test, and fixtures for 2xx, 4xx, 5xx, timeout and never-read. |
| REQ-B2-09 | MUST | M0 | `ai_input` resolves most-restrictive over D4's signal table. AI-crawler groups and `LLM-Policy` are recorded only. TDMRep, `noai` and `use=` deny per the Q ruling on open question 2. | A table-driven test over D4's rows. |
| REQ-B2-10 | MUST | M3 | One prompt-builder module is the only code that sends document text to Claude, and it refuses `ai_input = deny` documents. | An import lint: no other module imports the Anthropic client together with document text. A fixture with a denied document in the candidates never reaches the fake client. |
| REQ-B2-11 | MUST | M0 | A document with `ai_input = deny` is never sent to any third-party model API (no Voyage embedding or rerank, no Claude). It is indexed lexically only. | A fake Voyage client records its inputs; no denied document's text appears. Search still finds it by lexical match. |
| REQ-B2-12 | MUST | M0 | A document under `search=no` or `use=immediate` is not ingested. A stored one is purged within 24 h of the signal being observed. | Fixtures; a purge-lag check. |
| REQ-B2-13 | MUST | M0 | A host whose robots.txt disallows the document path to CCBot or `*` becomes `crawl_blocked`: no new ingest, `ai_input = deny`, summaries invalidated, metadata still listable. | A fixture host flips; the next read shows no summary, and ingest skips the host. |
| REQ-B2-14 | MUST | M0 | `ai-train=no` and AI-crawler robots groups are recorded with timestamps and change no axis except as D4 states. | Parser fixtures. |
| REQ-B2-15 | MUST | M0 | Wire copy and paywalled or metered pages store metadata and the declared teaser only: no body, no summary, embedding over headline plus teaser. | Fixtures with an AP dateline and with `isAccessibleForFree:false`: the stored body is empty. |
| REQ-B2-16 | MUST | M0 | No personal email, phone or address is extracted from article text into any field, and no person profile is built. Bylines are stored as document metadata only. | A schema review, and a regex scan of the stored metadata fixture. |
| REQ-B2-17 | SHOULD | M0 | Every document records its WARC filename, record offset and crawl id, and no code rewrites a document's origin URL. | An ingest test asserts the fields. |
| REQ-B2-18 | MUST | M1 | Suppressions are append-only records with D7's scope, effect, basis and audit fields. A lift is a new record naming the ids it lifts. | A schema test; an update or delete of a suppression row is refused. |
| REQ-B2-19 | MUST | M1 | Suppressions are applied inside every candidate query before its top-k cut, and re-checked at hydration and on every cache read, on every path (search, documents, similar, Answer, summaries, Monitors, MCP). A suppressed document answers exactly like an unknown id, and HTTP 451 is never used. | A property test with random suppressions across all paths. A response-shape diff between suppressed and unknown shows nothing. |
| REQ-B2-20 | MUST | M1 | Within 24 h of a `remove` suppression taking effect, the document's body, vectors, description, summary, cached Answers citing it, and its row are deleted. Only the hashed scope key, effect and basis remain, and they block re-ingest. | A purge drill: content is absent after the job, and re-ingesting the same WARC record is refused. |
| REQ-B2-21 | MUST | M4 | `/legal` publishes the designated agent and a notice form. Intake records a request, checks §512(c)(3)(A)(i)–(vi), holds incomplete notices in `needs_info`, and requires an operator decision. A decided suppression applies on every path within 60 s of the command. | A form fixture with and without elements; a timing test. |
| REQ-B2-22 | MUST | M4 | A publisher who proves domain control (email from the domain or a DNS TXT token) can request `remove`, `ai_off` or `blurb_off` by host or URL, without DMCA formalities. | A verification fixture for each method. |
| REQ-B2-23 | MUST | spec | The DMCA designated agent is registered with the Copyright Office before public launch, and its registration date is recorded. An alert fires 60 days before the three-year expiry. | A launch checklist item, and an alert test with a clock fixture. |
| REQ-B2-24 | MUST | M4 | The terms of service (D12) are published, and sign-up records the version and acceptance time. They include the repeat-infringer, outputs, eligibility and AI-notice clauses, and the acceptable-use list. | A sign-up test asserts the acceptance row; a content checklist on the published page. |
| REQ-B2-25 | MUST | M4 | The privacy policy (D12) is published, naming every processor and the query-text flows to Voyage and Anthropic, with D11's retention periods. | A content checklist; a link from sign-in and from the docs. |
| REQ-B2-26 | MUST | spec | No Voyage request of any kind is sent before the account's training opt-out is on with a payment method on file, and the date is recorded in the operations log. The deploy checklist re-confirms it each release. | A launch and release checklist item. The program's sample rows cite the recorded date. |
| REQ-B2-27 | MUST | M3 | Only Voyage and Anthropic receive document or query text. An egress allow-list on the VM permits only the named endpoints, and no logging or analytics vendor is configured. | An egress-list test; a configuration review. |
| REQ-B2-28 | MUST | M4 | GitHub OAuth requests no scope and uses `state` and PKCE `S256`. It stores only the GitHub id, login, timestamps and terms acceptance, and never persists the access token. | An OAuth fixture: after the callback, no table, log or session holds the token. A schema test on the user table. |
| REQ-B2-29 | MUST | M4 | Self-serve account deletion revokes keys and deletes Monitors and the account row at once. Logs and backups age out within 30 and 14 days. Abuse-terminated accounts leave only a salted id hash for 12 months. | A deletion test; a TTL check. |
| REQ-B2-30 | MUST | M0 | A daily job deletes every document (body, vectors, summary, row) whose window date is older than 90 days; no document survives past 97 days. | A clock-fixture test at 89, 91 and 98 days. |
| REQ-B2-31 | MUST | M1 | Request logs, the only store of query text, expire at 30 days. Aggregates and analytics carry no query text. | A TTL test; a canary query string is absent from aggregates. |
| REQ-B2-32 | MUST | M1 | Backups are kept at most 14 days (D1 may shorten). A restore applies suppressions and the retention cut before serving. | A restore drill with a suppression made after the backup. |
| REQ-B2-33 | MUST | M3 | Every summary and Answer carries a machine-readable AI-generated marker and the model id. The docs, MCP tool descriptions and terms of service carry the accuracy notice. | A contract test on the fields; a docs checklist. |
| REQ-B2-34 | MUST | M3 | Answer accepts a question and filters only. It accepts no system prompt, free-form instructions or raw model parameters, and Claude is reachable only through the product's own prompts. | A contract test refuses extra fields; a prompt-injection fixture leaves the system prompt unchanged. |
| REQ-B2-35 | SHOULD | M3 | Summaries and Answers attribute statements to cited outlets, and Answer makes no claim about a named person that its cited sources do not support. | D3's faithfulness and citation-precision gates. |
| REQ-B2-36 | MUST | M4 | A report path (form and email) flags an AI output. The operator can purge it and set `summary_disabled` on a document or host, which applies `ai_input = deny`. | An admin-command test. |
| REQ-B2-37 | MUST | M1 | No response serializes a raw embedding vector. | A schema test: no float-array field in any response model. |
| REQ-B2-38 | MUST | M3 | Each LLM call writes a ledger row with the document ids included and their `ai_input` at call time, plus tokens and cost, and no prompt text. Prompt text is never persisted apart from the cached summary output. | A ledger test; a scan for the canary in the ledger. |
| REQ-B2-39 | SHOULD | M4 | An append-only audit log records rights-signal changes per host, suppressions, lifts and policy-config changes, kept 3 years. | An audit-row test for each event type. |
| REQ-B2-40 | MAY | M4 | A transparency page publishes aggregate suppression counts per basis per quarter, merging cells below 10. | A rendering test with small cells. |
| REQ-B2-41 | MUST | spec | The Episteme document-source adapter (K3) carries Episteme's per-document rights block. The effective rights are the most restrictive of that block and this service's own reads. | An adapter contract test: an Episteme `aiInput: deny` is never loosened. |
| REQ-B2-42 | MUST | M1 | No publisher image, thumbnail or `og:image` URL is emitted. | A schema test. |
| REQ-B2-43 | SHOULD | M4 | The docs credit Common Crawl's CC-NEWS as the seed corpus. | A docs checklist. |
| REQ-B2-44 | MUST | M4 | Sign-up requires affirming eligibility (at least 18, the working default) and terms acceptance before a key is issued. | A sign-up flow test. |

## Register deltas

- **Glossary:**
  - *display projection*: the single serializer through which all outward content passes;
  - *window date*;
  - *publisher description* (the blurb: the declared JSON-LD, og or meta description);
  - *teaser-only document*;
  - *`ai_input`*;
  - *`crawl_blocked`*;
  - *suppression*, with its effects `remove`, `ai_off` and `blurb_off`;
  - *overlap guard* and k.
- **Sources:** Common Crawl Terms of Use (2024-03-07); Copyright Office DMCA directory and FAQ; 17 U.S.C. §512
  (LII); Copyright Office Circular 33 (2021-03-26 PDF); the OGP specification; Google's snippet documentation;
  Cloudflare's Content Signals Policy blog (2025-09-24) and its managed robots.txt docs; the GitHub OAuth scopes,
  authorization and `/user` docs; Anthropic's Commercial Terms, data-retention article and Usage Policy (2026-11-12);
  Voyage AI's terms (2026-10-29); MongoDB's Voyage model-training docs. Inaccessible: Cal. Bus. & Prof. Code §22575.
- **Risks:**
  - *R-B2-1*: Voyage receives article text or queries before the opt-out, so the data may be used for training
    permanently (F9).
  - *R-B2-2*: a public Answer is read as resale of Claude (C-8).
  - *R-B2-3*: an AI summary defames a named person, with no §230 cover (C-5).
  - *R-B2-4*: the DMCA designation lapses after three years without an alert (REQ-B2-23).
  - *R-B2-5*: a later display path bypasses the projection; the canary test is the guard (REQ-B2-02).
- **Program-level cost line for D2:** DMCA designation, $6 per 3 years (documented).
