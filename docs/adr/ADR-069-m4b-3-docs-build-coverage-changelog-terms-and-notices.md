# ADR-069: M4b.3: the docs build, the coverage page, the changelog, terms changes and the API notices

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4b.3
- **Requirement ids:** REQ-A1-09, REQ-B2-43, REQ-C6-25, REQ-C6-26, REQ-C6-29, REQ-C6-30 (and the docs legs of
  REQ-B2-33 and REQ-C4-32)
- **Spec:** Part 08 §8.8, §8.9, §8.12 (`banner set|clear`, `terms publish`); Part 01 §1.6.3, §1.7; Part 02 §2.13,
  §2.14; Part 04 §4.1; Part 11 §11.6

## Context

M4b.3 builds the public pages (the docs, `/`, `/coverage`, `/changelog` and its Atom feed), the Terms-change flow and
the four API notice codes. The spec fixes what each page says, the 30-day rule, the four version members, the notice
codes and their details, and that the docs build joins the `test` job with nothing from a content-delivery network and
nothing rendered in the client. The ticket owns three decisions (`es-admin terms publish` and `banner set|clear`
ahead of M4b.4's command sweep; the docs build and the layout under `docs/site/`; the status line) and had to settle
several details the spec leaves open.

## Decision

1. **The docs build.** `python -m es.console.site build` (`make docs`, in `test`, and a stage of the app image)
   renders `docs/site/*.md` and `CHANGELOG.md` into one file, `build/site/site.json` (page path → title and HTML,
   plus the Atom feed). The api loads it at start and serves each page inside `base.html` per request (so the status
   line is current); without the file the routes answer the 503 page. Only `site.json` enters the image, never
   `docs/`. Page sources are Jinja templates (comment delimiters `{##` `##}`, so `{#anchor}` heading ids stay
   Markdown) whose context is the loaded configuration (quotas, the service values, the problem registry, the brand,
   the API version): no quota or slug is typed.
2. **The endpoint reference** (`/docs/reference`) is generated from the application's own OpenAPI document (EP-17's,
   I-10): one anchor per operation (`op-<operationId>`) and per schema (`schema-<Name>`). The build fails on an
   operation or schema without its anchor, on a link to a page or anchor that does not exist, on a template naming an
   unknown value and on a malformed changelog.
3. **Markdown in-house, no dependency.** A subset renderer (`es/console/markdown.py`: headings with ids, paragraphs,
   lists, fenced code, pipe tables, inline code, strong, emphasis, links) escapes every character of the source; the
   only markup in its output is its own. A link target must be an absolute path, an anchor or an `http(s)` URL (any
   other, `javascript:` included, fails the build). Pages carry no script. A full Markdown library would be a new runtime
   dependency for a handful of operator-written pages.
4. **The Atom feed** is built from `CHANGELOG.md` entries (`## YYYY-MM-DD — Title`, newest first; `updated` is the
   day's midnight UTC) and checked structurally against RFC 4287's required elements in a unit test; no external
   validator runs in CI.
5. **`/coverage`** reads EP-07's own statement (`LIST_SQL`, exported from `es/api/routes/sources.py`) and the
   registry counts through the console's connection, keeps the rendered values 600 s per process and sends
   `Cache-Control: public, max-age=600`. A failed read keeps the last page (or answers the 503 page when there is
   none) and is not retried until the period has passed. The window is read through `search_window()` (the
   window-reader lint).
6. **Terms versions.** `es-admin terms publish <doc> <version> --effective <date> [--editorial]` is the only writer
   of `terms_version`, `aup_version` and `privacy_version` (`policy set` refuses them; the policy-writer lint holds
   both). A material version needs an effective date at least 30 days after today, counted in UTC calendar dates
   (the effective time is that date's midnight UTC, so a version published late in the day gives a notice a few
   hours short of 30 × 24 hours); it becomes `next`; it must
   be later than every published version and replaces a pending one. A first version has no notice to give: in force
   at once when its date has come, otherwise `next`. `--editorial` changes `current` only, takes effect today, is
   refused for a first version and while a version is pending. A material Acceptable Use change needs a Terms `next`
   with the same effective date (§8.8's "ships with a Terms version"); its banner follows acceptance of that Terms
   version, since `tos_version` records the Terms alone. A pending privacy version is announced by a console banner
   to every account (and by the operator's changelog entry) and gates none; it sends no `terms-update`, whose
   condition is "the account has not accepted it" and a privacy version has no acceptance record.
7. **The acceptance page** is `/account/terms`. A session whose account has not accepted the version in force (a
   `tos_version` date before `required`, or `pre-launch`) is sent there first, and every signed-in page but export,
   deletion, the terms page itself and the two sign-out forms redirects to it. During a notice an account that
   accepted the version in force is offered `next` with a "Later" link. Accepting posts the offered version, and only
   that version is written (`tos_version`, `tos_accepted_at = now()`).
8. **The notices hook** runs at admission step 7 (after the scope check), so a refusal carries none and the MCP
   façade, which runs step 7 per tool call, passes them through its notice lines. `terms_version` and
   `console_banner` are read in one statement through `PolicyCache`, kept 60 s per process (assumed: a published
   version or a banner reaches the API within a minute); a failed read keeps the last values and never fails a
   request.
9. **The banner** is `null` or `{"message": text}`, one line of 1 to 280 characters (assumed) with no control
   characters. An unset key reads as `null`; no seed row is added to configuration. `banner clear` on a cleared
   banner is refused ("no banner is set").
10. **The status line** on every console page reads "Status: ingest complete through <time UTC> · Ask
    available|paused · Summaries available|paused", from `ingested_through` and the budget provider EP-15 reads,
    kept 60 s; any failed read says "Status: unavailable." and never fails the page.

## Consequences

- The docs, the reference and the feed are static per release; a docs change ships with an image. The build takes
  under a second, well inside the `test` budget.
- A malformed page fails `make test` before review, not in production.
- The 60 s policy cache means a banner or a published `next` can take up to a minute to reach every API process;
  the console reads the same keys per request.
- Links to `/legal/...` (the notice URL, the coverage page, the terms page) answer 404 until M4b.4 serves them.
- The launch versions' dates remain HUMAN-H14's; tests use fixture versions.
- An API-only user learns of a pending privacy version from the changelog, not from an API notice (decision 6).

## Alternatives considered

- A Markdown library (python-markdown, markdown-it-py): a new dependency and a larger escape surface for a few pages.
- Rendering the docs at request time from `docs/site/`: puts `docs/` in the image and makes a broken link a runtime
  error.
- Reading the policy keys per request: one more statement on every authenticated call.
- An external Atom validator in CI: a network dependency in `test`.
- `terms publish` writing through `policy set`: would let a raw JSON value bypass the 30-day rule.
- A `terms-update` notice for privacy versions: the code's condition is acceptance, which privacy does not take; a
  new code would add to the four §8.8 names, which is a spec amendment, not a build decision.
- Counting the 30 days in hours from the moment of publishing: the command takes a date, and §8.8 speaks of an
  effective date.

## Revisit trigger

- The docs outgrow the Markdown subset (images, nested lists, footnotes).
- An operator needs a banner or a Terms version to reach the API faster than a minute.
- M4b.4's command sweep or legal pages change the version object or the acceptance path.
