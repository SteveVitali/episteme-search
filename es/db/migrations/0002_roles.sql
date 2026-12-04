-- 0002: roles, grants and role settings (spec Part 03 §3.2.3, Part 05 §5.1.1, Part 11 §11.7; 17_F2 D3 and the Q-73
-- addendum; REQ-C1-22, REQ-F2-15). Additive: it creates two roles and grants rights; it drops, renames and retypes
-- nothing. The runner wraps it in one transaction with its schema_migrations row (no transaction control here).
--
-- es_owner (the superuser that ran 0001) owns every object and runs migrations and the gate. From M1:
--   es_api     SELECT, INSERT, UPDATE, DELETE on tables, no DDL; on suppressions and audit_log SELECT and INSERT
--              only, plus UPDATE of suppressions' three pointer columns (Q-73's erase); MAINTAIN on
--              outlet_window_stats, which the window_days command refreshes (§3.5.3). Role settings of §5.1.1.
--   es_worker  SELECT, INSERT, UPDATE, DELETE on tables, no DDL; MAINTAIN on outlet_window_stats.
--   Both read schema_migrations and write nothing to it: it is the runner's, and es_owner alone migrates.
-- "Tables" includes the views and the materialized view: a function inside a view runs with the caller's rights, so
-- every reader also needs SELECT on policy_config (17_F2 A4), which the table grant gives. forbid_mutation() still
-- refuses UPDATE and DELETE of append-only rows for both roles, whatever the grants say; es_worker deletes them only
-- with SET LOCAL app.retention_purge = 'on' (§3.6).
--
-- Roles belong to the cluster, not to the database, so they are created only when absent (a second database on the
-- same server, a test template, finds them). Neither is a superuser, owns an object or can create one: PostgreSQL 15+
-- gives PUBLIC no CREATE on schema public. Passwords are not set here (no secret in the repository, I-8): production
-- sets them from es-db on the host (M4c.3a); the local stack's database trusts its private network.

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'es_api') THEN
    CREATE ROLE es_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'es_worker') THEN
    CREATE ROLE es_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO es_api, es_worker;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO es_api, es_worker;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO es_api, es_worker;

-- Tables and sequences a later migration creates get the same rights (Part 11 §11.7: later migrations are additive);
-- a later migration that narrows a role's rights on its own table says so in its own file.
ALTER DEFAULT PRIVILEGES FOR ROLE es_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO es_api, es_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE es_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO es_api, es_worker;

-- schema_migrations is the runner's record, and es_owner alone runs migrations (§3.2.3): the roles may read it, never
-- write it (a role that could would make the next migrate re-run or refuse a file).
REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM es_api, es_worker;

-- es_api: suppressions and audit_log are SELECT and INSERT, plus the Q-73 pointer erase.
REVOKE UPDATE, DELETE ON suppressions, audit_log FROM es_api;
GRANT UPDATE (origin_path, origin_offset, origin_length) ON suppressions TO es_api;

-- REFRESH MATERIALIZED VIEW outlet_window_stats (PostgreSQL 17's MAINTAIN privilege).
GRANT MAINTAIN ON outlet_window_stats TO es_api, es_worker;

-- Part 05 §5.1.1: the API role's planner settings; every other role keeps the server defaults of Part 03 §3.2.
ALTER ROLE es_api SET work_mem = '64MB';
ALTER ROLE es_api SET max_parallel_workers_per_gather = 1;
ALTER ROLE es_api SET jit = off;
