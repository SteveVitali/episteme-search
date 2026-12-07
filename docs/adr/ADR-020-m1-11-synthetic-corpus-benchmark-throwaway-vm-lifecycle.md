# ADR-020: M1.11: the synthetic corpus, its load path, the benchmark's order and the throwaway VM's lifecycle

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.11
- **Requirement ids:** REQ-C2-29
- **Spec:** Part 05 §5.12.1, §5.12.2, §5.12.3; Part 10 §10.2; Part 09 §9.1, §9.2; Part 11 §11.8 (HUMAN-H20)

## Context
§5.12.2 asks for one early measurement on a synthetic corpus at the design point, run on a throwaway VM, with the
corpus's statistics taken from 07_C2 F5, F8 and F11 and no outside text. It leaves open how the text is made, how it
is loaded so the search tables look like production's, in which order the warm and cold readings are taken, and how
the VM is created, fed and deleted. Two facts bound the choices: the one-writer guard (only `sync_search_rows` lists a
row) holds on every database the tests use, and §10.2's size model assumes `tsv_head` stays inline (no TOAST).

## Decision
1. **Text.** A vocabulary of 100,000 pseudo-words of two to four consonant-vowel syllables (13 consonants, 3 vowels,
   seed 11), Zipf-distributed (s = 1.0, q = 2.7); the english configuration keeps every one unchanged (tested over the
   whole list). 46 english stop words make 42% of the tokens, so the stored lexemes per document, and with them
   `tsv_head`'s size, are those of news text (without them a head was about 2.4 KB and would be TOASTed; with them
   about 1.1 KB). Titles, descriptions (94.9% present) and log-normal bodies follow F11.
2. **Queries.** Each class draws distinct words from a band of corpus word shares, calibrated on a 40,000-document
   sample so the matched counts at 1.06 M land near F5's (two-keyword p50 3,472 against 3,007; three-keyword p50 689
   against 629; one-keyword capped at 5,001 as in F5). The run prints the achieved counts beside F5's.
3. **Vectors.** Per document: 30% a shared mean direction, 45% a story direction (5,000 stories a million documents,
   1 to 7 days long), 25% noise, normalised and stored as float16, giving F8's same-story and unrelated cosines.
4. **Determinism.** The corpus is cut into 10,000-document chunks, each with its own RNG stream (`[seed, 100 + c]`);
   the corpus hash is SHA-256 over the chunk digests in order, so the number of staging processes cannot change it.
5. **Load path.** COPY into staging tables, then set-based inserts into `documents` (live), `document_texts`,
   `doc_embeddings`; the corpus is split into one part a loader connection (document number modulo the count), and
   each part's search rows are inserted unlisted and listed by `sync_search_rows` (in 50,000-row batches) in the same
   transaction, so the guard holds and production's single writer decides
   `listable`. Then `VACUUM FULL` of the two search tables (the listing update leaves a dead tuple a row, which a
   production table built row by row does not have), the GIN index built once with 0001's definition, `VACUUM
   ANALYZE`, and `lexeme_df` rebuilt by the worker's own job. The loader refuses a database that already has
   documents.
6. **Benchmark order.** The cold reading first: the eviction command (container restart and the OS page cache dropped
   on the VM), then `pg_prewarm` of §10.2's hot tier only (`search_docs`, `search_text`, their indexes and the
   indexes of `documents`; not `doc_embeddings`), then the dense leg at C = 200 with the block reads recorded. Then two
   full passes over every row; pass 2 is the reading, pass 1 is reported beside it. The dense, two-leg and pipeline rows
   use the queries of all three classes; the parallel row's time includes the second connection's snapshot import. The pipeline rows run the product's `SearchPipeline` with
   FakeVoyage in replay mode (`tests/fakes`, copied in the bundle) and rerank off, once with a free second connection
   and once with a pool that never yields one (§5.1.3's fallback, counted by `search_dense_serial`). The opt-out the
   pipeline needs is set through `es.ops.policy.set_policy`.
7. **Lifecycle.** `es-eval early-vm run --project <p>` checks the gate (the ticket's two Gate status items and H20's
   items 1 and 2 ticked) before any command, then reads whether the Compute Engine API is enabled and refuses if not;
   it never enables an API, creates a network or touches IAM. The VM: e2-standard-2, Debian 13, Shielded VM, project SSH
   keys blocked, no service account and no scopes, a 60 GB pd-balanced boot disk deleted with it. The bundle is
   `git archive HEAD` of an allow-list of paths, refused if any path matches a secret or text pattern. The delete runs
   in `finally` with `--delete-disks=all`, also when the create command failed but the instance exists, and is retried;
   the instance and disk lists are taken before and after, and an instance of the run's name refuses the run. The run
   on the VM is detached from the SSH session (`setsid`); polling retries SSH and stops at a 6-hour deadline, which
   deletes the VM like any other failure. The committed record keeps file names, never a local path.
8. **Report.** JSON carries codes and numbers only (the eval-text lint); the order of fixes is written as sentences in
   the Markdown from a fixed table that cites §5.12.1's rule order (W = 30, then GATE-G3) and §5.12.3's triggers (the lexical
   trigger on the leg's p95 over all classes, the two-keyword case reported beside it; the cold-cache options only for a
   reading taken after the eviction). It always says it passes no gate.

## Consequences
- The corpus has the statistics the spec names but none of news text's phrase structure; lexical timings depend on
  posting-list lengths, which the word shares set, so this is the right lever; a ranking measurement would not be.
- The search tables are denser than a production table after months of updates; the reading carries none of the
  cost of bloat, and is not corrected for it.
- `eval/` imports `tests.fakes.voyage`; the bundle copies `tests/__init__.py` and `tests/fakes` for that reason.
- The live stage waits on an operator act (D-M1.11-1); everything up to the first mutating cloud command is engineered
  and tested offline.

## Alternatives considered
- *Real news text or a public corpus:* refused by the contract (deliverable 1: "No article text"; AC-1: "no text
  from any outside source").
- *Pseudo-words only:* heads of about 2.4 KB, over Postgres's 2 KB TOAST threshold, so `tsv_head` would leave the
  heap, unlike §10.2's inline head.
- *Loading through the ingest pipeline:* hours at 1.06 M on an e2-standard-2 and it would call the embedding provider;
  the set-based path reproduces the stored rows (tested against `TSVECTOR_SQL` and the publishing builders).
- *Enabling the Compute Engine API from the script:* creates a default network, firewall rules and a default service
  account with a project role, outside the leave; left to the operator.
- *A Terraform module for the VM:* a persistent state file for a resource meant to live two hours; `ops/infra/` is
  M4c's.

## Revisit trigger
The live run's matched counts fall outside half to twice F5's p50 for the two- or three-keyword class, or `tsv_head`
averages over 2 KB on the VM; or M4c's IaC enables Compute Engine, at which point the preflight's refusal path is no
longer the expected one.
