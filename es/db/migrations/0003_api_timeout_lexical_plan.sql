-- 0003: the API role's statement timeout, and no planner statistics on search_text.tsv (spec Part 03 §3.1.1's role
-- table; Part 05 §5.2.3; ticket M1.11a, ADR-026). Additive: it adds no object, and drops, renames and retypes nothing.
-- The runner wraps it in one transaction with its schema_migrations row (no transaction control here).

-- Part 03 §3.1.1: es_api runs with statement_timeout 5 s (es_worker keeps the server default, 0). 0002 set the other
-- three settings of the API role and left this one out.
ALTER ROLE es_api SET statement_timeout = '5s';

-- §5.2.3's level statement orders the matches by published_at and stops at 5,001. With a frequency for a common lexeme
-- (ANALYZE's most-common-elements of tsv), the planner walks search_text_pub newest-first and tests tsv @@ $tq on each
-- row, reading every tested row's tsv from TOAST, which its cost model never prices: a one-keyword query read 350,035
-- buffers at 200,000 documents and up to 112.8 s at 1.06 M (ADR-026). Without statistics on the column, tsmatchsel
-- takes its default selectivity and the level keeps the GIN bitmap, whose cost grows with the matches' inline heap
-- rows and never with TOAST. Statistics already gathered are cleared, so the setting also holds on a loaded database.
ALTER TABLE search_text ALTER COLUMN tsv SET STATISTICS 0;
SELECT pg_clear_attribute_stats('public', 'search_text', 'tsv', false);
