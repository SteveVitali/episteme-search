# Research and design note conventions

Every note answers one or more ledger rows. Research notes live in `docs/research/`, design notes in
`docs/design/`, named `NN_<ROW>_<slug>.md` (NN is the next free two-digit number). A note is frozen once its row is
done; later rounds amend it with a dated "Amended" line rather than rewriting it.

## File header (required)

```
# <NN>_<ROW> — <title>

**Stream:** <ledger stream letter>
**Ledger rows covered:** <row ids>
**Researched:** <date -u +%F>
**Author:** <agent role, e.g. "row worker">
**Depends on notes:** <note ids, or none>
**Confidence overall:** high | medium | low — <one line why>
```

## Finding format (required for every material claim)

```
### F<n> — <short claim>

**Claim:** <one sentence>
**Status:** VERIFIED | PARTIALLY VERIFIED | UNVERIFIED | CONTRADICTED | INACCESSIBLE
**Evidence:** <URL(s) actually fetched or files actually read, with what they said; measured numbers with method>
**Retrieved:** <date -u +%FT%TZ at the read or measurement>
**Implication for the spec:** <what the design must do about it>
```

Design notes may also use a decision format:

```
### D<n> — <decision>

**Decision:** <what is chosen>
**Alternatives rejected:** <each with the reason>
**Why:** <the requirement, number or finding that decides it>
**Revisit when:** <the measurable trigger>
```

## Required closing sections

- `## Open questions` — numbered; mark operator-level ones `(operator)` so the coordinator can add a §Q row.
- `## Spec requirements emitted` — numbered `REQ-<ROW>-<nn>` (for example `REQ-C2-03`), each with a level (MUST,
  SHOULD or MAY), a build stage (`M0`…`M4`, or `spec`) and an acceptance check.
- `## Register deltas` — only if the note adds glossary terms, sources or risks the synthesis should index.

## Rules

1. Nothing cited that was not read. Every external claim carries the URL actually fetched and the retrieval time;
   every measurement states its sample, method and cost.
2. `UNVERIFIED` and `INACCESSIBLE` are honest outcomes, not gaps to paper over.
3. Under brief K10, never name or link the prior exa-scale design spec or its repository. Cite it only as "prior
   private design input" and restate what you take from it. Episteme-r2 may be cited by repository-relative path.
4. No personal data, no local machine paths, no secrets or API keys, no claude.ai links. Times are UTC.
5. Contracts are designed for Episteme. Do not copy another vendor's API documentation; name other products only as
   market comparisons, with public sources.
6. Numbers that the capacity worksheet will carry are stated with their unit and evidence class (measured,
   documented, derived or assumed).
