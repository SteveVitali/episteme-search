# ADR-016: M1.4: the lexical leg's seam and statement, the read lints, the one-writer check, the shape-test pattern, the `lexeme_df` job and the known-item fixture

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.4
- **Requirement ids:** REQ-A3-04, REQ-C2-02, REQ-C2-03, REQ-C2-04, REQ-C2-05, REQ-C2-06, REQ-C2-11, REQ-F2-03, REQ-F2-13 (and the read lints of REQ-C1-08 and REQ-F2-16, whose ids M1.7a keeps)
- **Spec:** Part 05 §5.1.1, §5.1.2, §5.1.4, §5.2, §5.4; Part 03 §3.5, §3.10; Part 11 §11.2, §11.4.1, §11.4.4

## Context
M1.4 builds the lexical leg and the rules that keep every later reader of the search tables honest. The contract names
the decisions it owns:
- the read lints (built here so M1.4, M1.5, M1.6a and M1.6b are written under them);
- `LexicalRetriever` as the seam for the lexical graduation spike (§5.12.3);
- the shape-test pattern M4a.2 extends;
- the one-writer check every later writer must pass.

The spec leaves some points open:
- the hour of the daily `lexeme_df` job;
- the names and file of the `search.` settings (O1 in §5.1.4);
- how the request's `published_before` reaches the statement when absent;
- how the read lints recognize a statement in Python source;
- where the real-text sample for REQ-C2-04 comes from inside 01_A1's sample;
- how `nightly` gets the archive's contact URL.

## Decision
1. **The seam.** `LexicalRetriever` is a protocol with one method, `retrieve(conn, q, filters) -> LexicalResult`. It
   runs on the caller's connection, inside the caller's snapshot (§5.1.3 step 4), and opens no transaction. It never
   reads `window_days`. The filters carry the window start the request read in its snapshot and the request's
   `published_after` apart, and `lo` is their later, taken inside `LexicalFilters`, so no caller can pass an earlier
   bound (I-2). A test runs both levels in a caller's `REPEATABLE READ` snapshot: a row committed after the snapshot is
   in neither level, and the caller's transaction stays open.
   `LexicalResult` carries the hits (≤ 200, level-1 rows first, each with its level and `ts_rank`), the parsed query,
   and per level the matched count (≤ 5,001) and the rows it added. That is what Ask's hand-over (§5.9 step 3) and the
   metrics read. `SqlLexicalRetriever` is the launch implementation; the graduation spike swaps the class.
2. **The statement.** §5.2.3's text is one constant (`_LEVEL`), and the predicates are constant fragments appended
   only when in use (§5.2.3, "only the predicates in use"). Values are always bind parameters.
   - Without `published_before` there is no `published_at < $hi`. §5.4's table reads `$hi = infinity`, which selects
     the same rows; omitting it follows §5.2.3.
   - `sources` present but empty (nothing resolved) matches nothing (§5.4, O1: never widens). The retriever returns
     the empty list without a match query; `level_sql` still keeps the predicate with an empty array, so the statement
     alone never widens either.
   - Ask's re-run adds §5.9's `EXISTS` on `search_docs` inside `m`.
   - Level 2 adds `document_id <> ALL ($level1_ids)`.
   Counters: `search_lexical_rank_cap_reached` (a level whose `matched` reached 5,001), `search_lexical_relaxations`
   and `search_lexical_relaxed_rows`.
3. **The parser.** It reads the canonical text with tsquery's precedence (`!`, `<N>`, `&`, `|`) into a small tree. It
   refuses text `websearch_to_tsquery` never prints (a weight or prefix suffix, a stray token).
   - `usable`: every branch has a conjunct holding a lexeme that is not under a negation.
   - `free`: the distinct bare lexemes of a single-branch query, in query order.
   - `hard`: its other conjuncts (phrases, negations).
   The relaxed query quotes each lexeme (already stemmed) and keeps `hard` as rendered tsquery text.
4. **Settings.** `config/search.toml`, `[lexical]`: `relax_min_hits = 20` and `relax_fraction = "3/5"`. The one reader
   is `es/config/search.py` (a `config-readers` row). It refuses a missing, unknown or out-of-range key.
   `SqlLexicalRetriever()` reads the file when it is built; a test may pass its own `LexicalSettings`. k is
   `(p·n' + q − 1) // q`, which for 3/5 is §5.2.4's `(3·n' + 4) // 5`. Later tickets add their tables (dense, fusion,
   rerank, recency) to the same file.
5. **The read lints** (`tests/lint/reads.py`, five rows of the one harness):
   - **The request side.** All product code except the writer side that §3.5.4's last row names ("Ingest, embedding,
     dedup, retention, gate"). The writer side is a named list with a reason for each entry (`ARTICLE_WRITERS`):
     - `es/ingest/` (P1 to P6 and the embed stage);
     - `es/registry/`;
     - `es/db/dedup.py`;
     - `es/db/migrations/`;
     - `es/worker/` (retention, the `lexeme_df` rebuild);
     - `es/ops/` (the gate, the operator's commands);
     - `es/shell/purge.py`.

     A new package is on the request side until it is added to that list.
   - **What is scanned.** The string literals of Python files: docstrings are left out, an f-string is read whole with
     `{}` for its fields, and `sql.Identifier` is read from source. SQL files are scanned with comments blanked.
     - A literal is read when it is a statement (`SELECT`, `WITH`, `INSERT` …) or a fragment (`AND`, `OR`, `FROM`,
       `JOIN`, `WHERE` …); prose is not.
     - A relation is read after `JOIN` and in each item of a `FROM` list, so a comma join counts too.
     - A fragment beginning with `AND` or `OR` is a predicate of a statement that carries the bound.
     - A statement is read one literal at a time. Each statement is kept in one literal or one f-string, never
       `HEAD + " WHERE …"`; M1.5 and later follow this.
   - **`read-relations`** refuses `documents` and `document_texts` on the request side. The one exception is
     `es/search/rerank.py` (M1.6a), and only for `document_texts` in a statement that names `listable_documents`. The
     prompt modules (`es/llm/`) read article rows only from `llm_eligible_documents` (§3.5.4's prompt-builder row).
   - **`bounded-search`** applies on the request side to every statement that reads a search table, `INSERT … SELECT`
     included. Each branch of a `UNION`, `INTERSECT` or `EXCEPT` that reads one must carry a `listable` that is not
     negated and a `published_at` lower bound other than `'-infinity'`, or read one of the two views.
   - **`window-reader`** refuses `window_days` named in SQL, or passed alone as a value, outside `es/ops/policy.py`,
     `es/config/policy.py` and 0001. It refuses a bare `search_window()` after `WHERE`/`ON`/`HAVING`; a select list
     runs the call once.
   - **`mirror-writer`** scans all product code and SQL but 0001. It refuses:
     - an `UPDATE` of a mirrored column of either search table (the `SET` list ends only at a top-level `FROM`,
       `WHERE` or `RETURNING`, so a subquery does not hide a later column);
     - an insert into either table without a column list, or with `listable` in it;
     - a mirrored column in an `ON CONFLICT` update;
     - `COPY` or `MERGE` into either table;
     - `Identifier` over either table, and an f-string `UPDATE {}` that assigns a mirrored column.
   - **`lexical-rank`** refuses `ts_rank_cd(` and `ts_rank(` on `tsv`, with or without a leading weights array,
     anywhere in product SQL.
6. **The one-writer check.**
   - **Static half:** the `mirror-writer` row.
   - **Dynamic half: a test-only guard, never a migration** (`tests/support/mirror_guard.py`). Deferred constraint
     triggers on `documents`, `search_docs` and `search_text` compare, at each commit, every touched document with its
     search rows. So the guard proves "in the same transaction" as well as "eventually equal".
   - **On every test database.** An autouse fixture (`tests/conftest.py`) installs it on each clone the `db` fixture
     makes. Every test that drives a writer therefore checks it, including every writer a later ticket adds.
     `@pytest.mark.mirror_unguarded` opts a test out and says why; only the catalog snapshot uses it.
     - Turning it on found three test helpers that wrote the mirror without the call, or across autocommit statements:
       the dedup fixture's row builder, the embed race's simulated writer and a removal in the dedup tests. They now
       write as the product does. No product writer failed.
   - `tests/db/test_one_writer.py` drives every M0 writer of a mirrored fact under it:
     - P5's insert;
     - the dedup join and election;
     - publication;
     - a material recapture that moves the date;
     - a rights-tightening recapture;
     - the merge and `purge_documents`' heir;
     - the registry load's tightening;
     - `outlet flag` on and off.

     Removing the `sync_search_rows` call from the dedup join, the flag, the loader, publication or the rights path
     fails it (checked by mutation). The merge's own call on the survivor is redundant: `purge_documents` syncs heirs
     and publication syncs the survivor. Removing it changes nothing.
   - **Audit result:** no M0 writer lacked the call, so no writer was changed.
7. **The shape-test pattern** (`tests/db/test_query_shapes.py`). A `SHAPES` table of name, statement, parameters and
   check. Each shape plans (`EXPLAIN`) and runs inside a `REPEATABLE READ READ ONLY` snapshot, with `lo` and the clock
   read in that snapshot, over a corpus that holds a document just outside the window, which no shape may return.
   - The lexical shapes run the shipped statement, and the rebuild runs the job's.
   - A4's four window shapes are the clock and window start, the similar anchor, the copies and the retention batch.
     The retention select returns exactly the document outside the window, `purge_documents` removes it, and the
     repeat returns no row.
   - The dense, similar and frozen-set shapes run §5.3.5's, §5.8's and §5.7's text until M1.5, M1.6a and M2 ship
     their modules and point the rows at them.
   - M4a.2 adds the monitor shapes as rows.
8. **`lexeme_df`.** The kind is `lexeme_df`, in the maintenance slot, daily at 01:00 UTC. That hour is clear of the
   00:00 budget pacing and the 02:00 to 04:00 maintenance jobs (§3.8.1 gives no hour). One fenced step deletes, then
   inserts §5.2.5's `ts_stat` over `TABLESAMPLE SYSTEM (10)`. The percentage is a parameter: tests pass 100, so a small
   fixture is deterministic.
9. **The known-item fixture** (`tests/fixtures/locators/known_item_headlines.json`, 293 locators, no text).
   - **Source:** drawn from 01_A1's sample, the first 90 MB of `CC-NEWS-20261130063645-00126.warc.gz`; 01_A1 read
     that file's first 120 MB.
   - **Rule:** in file order, every response record that S4 turns into an English article (P2's rule) of ≥ 100 words
     with a headline of ≥ 4 words, guard passed, headline not seen before. `python -m tests.support.known_item select`
     reproduces the file. `tests/unit/test_known_item_fixture.py` checks in `test` that it holds locators only.
   - **The test** (`tests/network/nightly/`) indexes the articles with the publishing builders and queries each
     headline. It reports MRR@10 against 0.80 and writes `build/known_item/report.json`.
   - **`nightly`** now starts the test database (`make testdb`) and reads the contact URL from the repository variable
     `ES_CCNEWS_CONTACT_URL` (configuration, never in the repository, §4.3).

## Consequences
- **Later readers:** M1.5's dense leg, M1.6a's rerank builder and pipeline, and M4a's monitors are written under the
  lints. A read of `documents` in a read module, or a search-table read without the bound, fails `make lint` at once.
- **A new package is held by default:** it is on the request side, so a reader there is held at once. A new writer
  package must be added to `ARTICLE_WRITERS` with its reason.
- **The guard is test-only.** Production has no trigger. A future writer is held by the lint, and by the guard in
  every test that drives it.
- **`nightly`** fails until the operator sets `ES_CCNEWS_CONTACT_URL` (DEFERRALS D-M1.4-1). The step re-fetches 293
  records (about 100 s at the archive's 3 requests a second) because each runner's cache is new.

## Alternatives considered
- **A production trigger that enforces the mirror.** Rejected: 0001 is frozen (I-7); a migration adding a deferred
  trigger to every document write costs the ingest path; the spec asks for a lint.
- **Parsing SQL with a real parser for the lints.** Rejected for now: statements live in Python literals, often
  assembled from constant fragments. A regex over the literal, with the fragment rule, finds every planted case the
  tests carry, and the rows stay readable.
- **An allow-list of read modules** (the first version, `es/search`, `api`, `mcp`, `llm`, `monitors`, `console`).
  Replaced after review: `es/db/` (§11.3's raw-SQL repositories) and `es/shell/` also serve requests, and a new
  package would have escaped. The writer side is the shorter, stabler list.
- **The guard as an opt-in fixture.** Replaced after review: a later writer that forgets `sync_search_rows` would be
  caught only if its author asked for the guard.
- **A synthetic or hand-written known-item corpus.** Rejected: REQ-C2-04 names a locator fixture from 01_A1's sample.
- **A smaller corpus (60 MB, 218 articles).** Rejected in favour of 293 from 90 MB, which is still inside 01_A1's read.

## Revisit trigger
Reopen when:
- a module joins the writer side (`ARTICLE_WRITERS`), or a request-side statement must span two literals;
- the graduation spike (§5.12.3, REQ-C2-26's lexical trigger) replaces `SqlLexicalRetriever`;
- a writer of a mirrored fact cannot be driven under the guard;
- `relax_min_hits`, `relax_fraction` or the hour of `lexeme_df` is tuned (M1.9, M3.9);
- the known-item MRR on the fixture falls under 0.80, or S4 stops extracting more than 43 of its 293 records.
