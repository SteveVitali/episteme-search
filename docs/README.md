# `docs/` — map of the documentation tree

Each entry has a **mode** that fixes how it may change. Editing a generated or historical file
by hand falsifies the record; only *living* docs are edited in place.

| Mode | Meaning | How it changes |
|---|---|---|
| generated | derived by a script | regenerate; never hand-edit |
| frozen | written once | immutable |
| append-only | rows/entries added | never removed or rewritten |
| historical | a record of what happened | corrected by a new entry, not an edit |
| living | edited in place until frozen | direct edits |

## Top-level entries

| Entry | Mode | What it is / how to change it |
|---|---|---|
| `brief.md` | frozen | the founding brief |
| `research-ledger.md` | frozen | S1–S3 work list + Q register; frozen at ratification |
| `research/` `design/` | frozen | numbered notes; `research/CONVENTIONS.md` is the finding format |
| `design/schema/0001_init.sql` | frozen | migration 0001, copied byte for byte by its owning ticket; a change is a spec amendment (spec Part 11 §11.7) |
| `design/capacity/` | living | the capacity worksheet; an input changes only by a dated, measured CSV edit (spec Part 10 §10.1) |
| `spec_src/` | frozen | the ratified spec's sources; amend only through the manifest's spec amendment protocol + an ADR |
| `episteme-search-spec.md` | generated | the canonical spec, assembled from `spec_src/` by `spec_src/BUILD.sh`; never hand-edit |
| `OUTLINE_TRACE.md` | generated | outline coverage, written by the spec assembler |
| `decomposition-prompt.md` | frozen | the committed hand-off to `decompose-spec` |
| `adr/` | append-only | decision records; `adr/README.md` is **generated** (`build-memory adr-index`) |
| `tickets/` | historical | the contracts (what was owed); `DEFERRALS.md` is append-only |
| `build/` | historical | the record of what happened (ledger, run ledgers, PR bodies, index, readouts) |
| `overview/` | living | a one-page visual summary of the spec (open the HTML in a browser); updated by hand when the spec is amended; where it and the spec differ, the spec governs. Its `*.svg` files are **generated** from the page by `build_svgs.py` (`--check` reports drift), and the root `README.md` carries the same summary in Markdown, so a change to one is made to both |

## Where to start
- New to the project? The root `README.md` (or `overview/episteme-search-overview.html`), then the spec's Part 0.
- Building a ticket? `build/LEDGER.md` → `tickets/00_MANIFEST.md` → `tickets/DEFERRALS.md`.
- Reviewing decisions? `adr/README.md`.
