# ADR-001: One Voyage project for evaluation and production

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** HUMAN-H3, HUMAN-H11 (spec amendment Q-100, before any ticket ran)
- **Requirement ids:** REQ-B2-26, REQ-D1-32, REQ-D1-33
- **Spec:** Part 09 §9.2, §9.8, §9.13; Part 11 §11.8 (H3, H11, H19)

## Context
The ratified spec named the Voyage project twice. H3 (§11.8) sets up "a dedicated project with the limits of
Part 09 §9.2" for the evaluation runs, with its key in the operator's local environment file. H11 adds "the Voyage
production key", and §9.13's HP-7 has H11 set up "the Anthropic workspace and Voyage project with §9.2's limits".
Read together they could mean one project or two, and the decomposition could not settle it (manifest, Open
problems 15). Voyage has rate limits per project but no spend cap; the software ledger is the only spend bound
(Part 10 §10.4). §9.2 sets high limits until the backfill is done and steady, lower limits after it. The training
opt-out is the precondition of every real Voyage call (REQ-B2-26; I-4).

## Decision
The operator chose "One project for both" (Q-100). Evaluation and production use one Voyage project, H3's, with
training on API data switched off. H3 creates it and sets §9.2's limits; H11 adds that project's production key as
the `es-voyage` secret version, and creates no second project. H19 writes H3's opt-out date to the production
database. The lowering of the limits after the backfill covers evaluation too, so evaluation runs keep clear of the
service's limits by when they run: M1.9 and M3.9 run before any production key exists, under the backfill values;
M4c.7's runs (R6, ρ on the production corpus, the benchmark) run in the backfill window, and the limits are lowered
only after them. A later run that calls Voyage shares the steady limits with the service; one that would exceed
them, such as a re-embedding of S1, is run as the backfill is: the operator raises the limits for the run, lowers
them after, and records both in the operations log (§9.2).

## Consequences
- One account setup, one training switch-off and one opt-out date for both databases; the free-token allowance is
  already shared, as Part 10 §10.4 assumed ("S1 uses the same free tokens").
- The project's limits are shared. Before launch this costs nothing, because no service traffic exists. After launch
  a bulk evaluation run needs the operator's raise-and-lower step, and a run made without it can slow or refuse the
  service's Voyage calls.
- The Voyage bill mixes evaluation and service spend; the monthly cost review sets evaluation apart by the
  evaluation ledger (Part 10 §10.14) before comparing with `output.md`.

## Alternatives considered
- **Two projects** (an evaluation project under H3, a production project under H11): isolates the limits and the
  bill, but needs a second setup and a second opt-out check, and leaves H3's §9.2 limits on a project the service
  never uses. Not chosen by the operator.

## Revisit trigger
Reopen this if an evaluation run is refused or slowed by the shared limits after launch, if the service's Voyage
calls are throttled during an evaluation run, if evaluation spend makes the monthly cost review miss its
20% or $2 tolerance, or if Voyage changes how training opt-out or limits apply per project.

## Addendum 2026-12-03 (Q-102)
The operator ruled **"H21 blocks M3.5; second key (Recommended)"**: the one project has two API keys. The evaluation
key stays in the operator's local environment file (H3); production uses a second key of the same project, added as
the `es-voyage` secret version at H11, never the evaluation key. A leaked evaluation key is therefore revoked
without stopping production, and the reverse (RB-6). The limits, the training switch-off and the opt-out date stay
shared as decided above. Spec: Part 09 §9.2, §9.8, §9.13 HP-7; Part 11 §11.8 H11.
