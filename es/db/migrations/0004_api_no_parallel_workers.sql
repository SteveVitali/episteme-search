-- 0004: the API role runs its statements with no parallel worker (spec Part 03 §3.1.1's role table: "every value is a
-- design value; Part 09 §9.1 tunes them on the VM at M4c"; ticket M4c.7b, ADR-093). Additive: it adds no object, and
-- drops, renames and retypes nothing. The runner wraps it in one transaction with its schema_migrations row (no
-- transaction control here).

-- 0002 set max_parallel_workers_per_gather = 1 for es_api so the dense leg's scan could use a second core. On es-vm
-- (e2-standard-2: two vCPUs, one physical core) the worker buys no speed and costs a process: on a copy of production
-- (M4c.7b's drill, 2027-01-01) the dense scan alone ran p50 449 ms with the worker and 417 ms without, and beside a
-- lexical leg (one hybrid search) the dense p50 fell from 496 to 336 ms and the lexical p95 from 139 to 42 ms without
-- it. The results do not change: every order the legs use ends in document_id. es_worker keeps the server default.
ALTER ROLE es_api SET max_parallel_workers_per_gather = 0;
