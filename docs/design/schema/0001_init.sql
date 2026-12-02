-- episteme-search migration 0001 (row F2; see docs/design/17_F2_migration-0001.md).
-- The only definition of these objects. It supersedes 06_C1 Appendix A, 07_C2 section 5 and the schema deltas in
-- 08_C3, 09_C4, 10_C5, 11_C6, 13_D2, 16_F1 and 18_F3.
-- Target: PostgreSQL 18.7 with pgvector 0.8.7. Run as the schema owner, which must be a superuser here because
-- pg_stat_statements is not a trusted extension. No transaction control: the runner wraps the file in one
-- transaction, holds the advisory lock and records the checksum in schema_migrations.
-- Columns run 8-byte, uuid, 4-, 2- and 1-byte, then variable-length, to limit padding.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- ---------------------------------------------------------------- types
CREATE TYPE doc_status AS ENUM ('pending','live','removed');
CREATE TYPE content_class AS ENUM ('fulltext','teaser_only');
CREATE TYPE teaser_reason AS ENUM ('wire','paywall','metered','registration','adapter','extraction');
CREATE TYPE ai_input_value AS ENUM ('allow','deny');
CREATE TYPE ai_input_basis AS ENUM ('default','outlet','page_signal','adapter_rights','suppression','operator');
CREATE TYPE date_basis AS ENUM ('metadata','url','crawl');
CREATE TYPE outlet_scope AS ENUM ('national','state','local','wire','government');
CREATE TYPE rights_class AS ENUM ('llm_input_ok','metadata_only');
CREATE TYPE supp_scope AS ENUM ('document','url_key','host','host_prefix');
CREATE TYPE supp_effect AS ENUM ('remove','ai_off','blurb_off');
CREATE TYPE supp_basis AS ENUM ('dmca_notice','publisher_request','legal_order','privacy_request','policy',
                                'signal_optout','crawl_blocked');
CREATE TYPE space_status AS ENUM ('building','active','retired');
CREATE TYPE account_status AS ENUM ('active','suspended');
CREATE TYPE key_status AS ENUM ('active','rotating','revoked','expired');
CREATE TYPE quota_class AS ENUM ('rate_minute','search_daily','read_daily','summary_daily','ask_daily','rerank_daily');
CREATE TYPE endpoint_class AS ENUM ('cached_read','live_read','list_page','synthesis','unmetered');
CREATE TYPE api_surface AS ENUM ('rest','mcp');
CREATE TYPE spend_provider AS ENUM ('anthropic','voyage');
CREATE TYPE spend_feature AS ENUM ('summary','ask','embed_documents','embed_query','rerank');
CREATE TYPE spend_state AS ENUM ('reserved','settled','released','orphaned');
CREATE TYPE summary_state AS ENUM ('generating','ready','unsummarizable','failed');
CREATE TYPE monitor_status AS ENUM ('active','paused','suspended');
CREATE TYPE monitor_channel AS ENUM ('webhook','poll');
CREATE TYPE match_basis AS ENUM ('lexical','semantic','both');
CREATE TYPE retrieval_mode AS ENUM ('hybrid','lexical','semantic');
CREATE TYPE delivery_state AS ENUM ('pending','delivering','succeeded','dropped','cancelled');
CREATE TYPE job_state AS ENUM ('queued','running','succeeded','failed','dead','cancelled');
CREATE TYPE file_state AS ENUM ('listed','processing','done','failed','skipped');
CREATE TYPE set_kind AS ENUM ('search','similar');
CREATE TYPE legal_kind AS ENUM ('dmca_notice','publisher_request','ai_output_report','privacy_request','other');
CREATE TYPE legal_state AS ENUM ('received','needs_info','accepted','rejected','closed');

-- ---------------------------------------------------------------- registries and clocks
CREATE TABLE schema_migrations (
  applied_at timestamptz NOT NULL DEFAULT now(), version integer PRIMARY KEY, checksum bytea NOT NULL);
CREATE TABLE pipeline_versions (
  version_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  component text NOT NULL, version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (component, version));
CREATE TABLE ingest_clock (id boolean PRIMARY KEY DEFAULT true CHECK (id), seq bigint NOT NULL DEFAULT 0);
INSERT INTO ingest_clock DEFAULT VALUES;
-- Volatile service state: not audited, not in the user-state copy. Keys: serving_gate, ingested_through,
-- monitor_eval_through, monitor_eval_at, voyage_free_tokens_remaining, llm_vendor_block, userstate_copy, restored.
CREATE TABLE instance_state (
  key text PRIMARY KEY, value jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO instance_state (key, value) VALUES ('monitor_eval_through', '0'), ('monitor_eval_at', 'null');
-- Operator policy: every change is audited. window_days is the searchable window in days (Q-43); its
-- CHECK is the permitted range, whose top plus the 7-day deletion delay is the 97-day bound.
CREATE TABLE policy_config (
  key text PRIMARY KEY, value jsonb NOT NULL, version integer NOT NULL DEFAULT 1,
  changed_by text NOT NULL, changed_at timestamptz NOT NULL DEFAULT now(),
  CHECK (key <> 'window_days' OR value BETWEEN '30' AND '90'));
-- The only reader of window_days (REQ-F3-03). NULL when the key is missing: reads then show nothing and retention
-- deletes nothing. Hours, so the length does not depend on the session time zone. In a filter, call it as a scalar
-- subquery: the planner runs that once per query, a bare call once per row. The body is bound at creation, because a
-- matview refresh has no search path. Readers need SELECT on policy_config.
CREATE FUNCTION search_window() RETURNS interval LANGUAGE sql STABLE PARALLEL SAFE
  RETURN (SELECT make_interval(hours => 24 * value::integer) FROM policy_config WHERE key = 'window_days');

-- ---------------------------------------------------------------- outlets
CREATE TABLE outlet_registry_versions (
  registry_version integer PRIMARY KEY, loaded_at timestamptz NOT NULL DEFAULT now(),
  file_sha256 bytea NOT NULL, row_count integer NOT NULL, note text);
CREATE TABLE outlets (
  robots_checked_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  outlet_id uuid PRIMARY KEY, episteme_source_id uuid UNIQUE,
  registry_version integer NOT NULL REFERENCES outlet_registry_versions,
  scope outlet_scope NOT NULL, rights_class rights_class NOT NULL,        -- explicit, no default
  in_scope boolean NOT NULL, crawl_blocked boolean NOT NULL DEFAULT false,
  blurb_off boolean NOT NULL DEFAULT false, summary_disabled boolean NOT NULL DEFAULT false,
  domain text NOT NULL UNIQUE, source_key text NOT NULL UNIQUE, name text NOT NULL, language text NOT NULL,
  exclusion_reason text, entry_source text NOT NULL, rights_evidence text NOT NULL, robots_state text,
  ccbot_disallowed text, ai_crawlers_disallowed text[] NOT NULL DEFAULT '{}', content_signal text, rsl_license text,
  CHECK (source_key = 'domain:' || domain));

-- ---------------------------------------------------------------- ingest bookkeeping
CREATE TABLE ingest_files (
  listed_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
  size_bytes bigint, resume_offset bigint NOT NULL DEFAULT 0,
  file_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, adapter_id smallint NOT NULL DEFAULT 1,
  state file_state NOT NULL DEFAULT 'listed', path text NOT NULL UNIQUE, etag text, state_reason text,
  counters jsonb NOT NULL DEFAULT '{}');
CREATE TABLE source_cursors (
  updated_at timestamptz NOT NULL DEFAULT now(), adapter_id smallint NOT NULL,
  scope text NOT NULL DEFAULT '', cursor jsonb NOT NULL, PRIMARY KEY (adapter_id, scope));

-- ---------------------------------------------------------------- documents
CREATE TABLE syndication_groups (
  created_at timestamptz NOT NULL DEFAULT now(), group_id uuid PRIMARY KEY,
  canonical_document_id uuid NOT NULL, member_count integer NOT NULL DEFAULT 1);
CREATE TABLE documents (
  published_at timestamptz NOT NULL,            -- the window date; admission rejects a stale one. No expiry is stored
  crawled_at timestamptz NOT NULL, first_seen_at timestamptz NOT NULL,
  indexed_at timestamptz, modified_at timestamptz, removed_at timestamptz, embed_failed_at timestamptz,
  ingest_seq bigint, simhash64 bigint NOT NULL, origin_offset bigint,
  document_id uuid PRIMARY KEY,
  outlet_id uuid NOT NULL REFERENCES outlets, syndication_group_id uuid REFERENCES syndication_groups,
  origin_record_id uuid,                        -- the WARC-Record-ID
  origin_file_id integer REFERENCES ingest_files, origin_length integer, origin_version integer,
  registry_version integer NOT NULL REFERENCES outlet_registry_versions, word_count integer NOT NULL,
  status doc_status NOT NULL DEFAULT 'pending',
  content_class content_class NOT NULL, teaser_reason teaser_reason,              -- Q-33
  ai_input ai_input_value NOT NULL, ai_input_basis ai_input_basis NOT NULL,       -- Q-34
  published_at_basis date_basis NOT NULL, adapter_id smallint NOT NULL,           -- 1 CC-NEWS, 2 Episteme
  url_canon_vid smallint NOT NULL REFERENCES pipeline_versions,
  extraction_vid smallint NOT NULL REFERENCES pipeline_versions,
  rights_vid smallint NOT NULL REFERENCES pipeline_versions,
  blurb_max_chars smallint,                     -- max-snippet; 0 = nosnippet; NULL = none (Q-22 guard)
  blurb_allowed boolean NOT NULL DEFAULT true, is_group_canonical boolean NOT NULL DEFAULT true,
  body_sha256 bytea NOT NULL, url_key_hash bytea NOT NULL,                        -- SHA-256(url_key)[0:16]
  url_key text NOT NULL, url text NOT NULL, fetched_url text,
  title text NOT NULL, authors text[] NOT NULL DEFAULT '{}', section text, language text NOT NULL DEFAULT 'en',
  publisher_description text,                   -- declared, <= 300 chars: the blurb and the teaser
  rights_signals jsonb,                         -- raw signals with channel and observed_at
  CHECK (content_class = 'fulltext' OR teaser_reason IS NOT NULL),
  CHECK (status <> 'live' OR ingest_seq IS NOT NULL));
ALTER TABLE syndication_groups ADD FOREIGN KEY (canonical_document_id) REFERENCES documents
  DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX syndication_groups_canonical ON syndication_groups (canonical_document_id);
CREATE UNIQUE INDEX documents_url_key_hash ON documents (url_key_hash);
CREATE UNIQUE INDEX documents_ingest_seq ON documents (ingest_seq);
CREATE INDEX documents_published ON documents (published_at);  -- every status: retention reads it
CREATE INDEX documents_outlet_published ON documents (outlet_id, published_at) WHERE status = 'live';
CREATE INDEX documents_syndication ON documents (syndication_group_id) WHERE syndication_group_id IS NOT NULL;
CREATE INDEX documents_origin_file ON documents (origin_file_id);
CREATE INDEX documents_pending ON documents (first_seen_at) WHERE status = 'pending';
CREATE INDEX documents_removed ON documents (removed_at) WHERE status = 'removed';
CREATE INDEX documents_simhash_b0 ON documents (((simhash64 >> 48) & 65535));
CREATE INDEX documents_simhash_b1 ON documents (((simhash64 >> 32) & 65535));
CREATE INDEX documents_simhash_b2 ON documents (((simhash64 >> 16) & 65535));
CREATE INDEX documents_simhash_b3 ON documents ((simhash64 & 65535));
CREATE TABLE document_texts (
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
  body text NOT NULL);                          -- absent for teaser-only documents (Q-33)
CREATE TABLE document_aliases (
  merged_at timestamptz NOT NULL DEFAULT now(), alias_id uuid PRIMARY KEY,
  survivor_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE, reason text NOT NULL);
CREATE INDEX document_aliases_survivor ON document_aliases (survivor_id);
CREATE TABLE dedup_sketches (
  created_at timestamptz NOT NULL DEFAULT now(),
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE, minhash_bands integer[] NOT NULL);
CREATE INDEX dedup_sketches_bands ON dedup_sketches USING gin (minhash_bands);
CREATE INDEX dedup_sketches_created ON dedup_sketches (created_at);
CREATE TABLE dedup_review_pairs (               -- near-duplicates recorded, never linked; kept 30 days
  created_at timestamptz NOT NULL DEFAULT now(),
  document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
  other_document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
  resemblance real NOT NULL, containment real NOT NULL,
  dedup_vid smallint NOT NULL REFERENCES pipeline_versions,
  PRIMARY KEY (document_id, other_document_id), CHECK (document_id <> other_document_id));
CREATE INDEX dedup_review_pairs_other ON dedup_review_pairs (other_document_id);

-- ---------------------------------------------------------------- retrieval
CREATE TABLE embedding_spaces (
  created_at timestamptz NOT NULL DEFAULT now(), activated_at timestamptz, retired_at timestamptz,
  dimension integer NOT NULL, monitor_theta real,   -- cosine threshold of monitors; NULL = semantic leg off
  space_id smallint PRIMARY KEY, status space_status NOT NULL DEFAULT 'building',
  provider text NOT NULL, model text NOT NULL, output_dtype text NOT NULL,
  input_template_version text NOT NULL,         -- 'title\n\ndescription\n\nbody|cap=512|v1'
  digest bytea NOT NULL UNIQUE);
CREATE UNIQUE INDEX embedding_spaces_one_active ON embedding_spaces ((true)) WHERE status = 'active';
-- Narrow scan table: filters plus the binary code. Unfiltered dense queries read all of it. The filter columns of
-- both search tables mirror documents and are written only by sync_search_rows after the first insert. listable says
-- only that the document is live: the window is the request's published_at bound (see "read predicates").
CREATE TABLE search_docs (
  published_at timestamptz NOT NULL,
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
  outlet_id uuid NOT NULL, syndication_group_id uuid,                             -- NULL = single
  space_id smallint REFERENCES embedding_spaces,                                  -- NULL until embedded
  listable boolean NOT NULL DEFAULT false,
  ai_input boolean NOT NULL DEFAULT false,                                        -- documents.ai_input = 'allow'
  teaser_only boolean NOT NULL DEFAULT false,
  is_group_canonical boolean NOT NULL DEFAULT true,
  code bit(1024),                                                                 -- binary_quantize(emb)::bit(1024)
  CHECK ((space_id IS NULL) = (code IS NULL))
) WITH (fillfactor = 90);
CREATE INDEX search_docs_pub ON search_docs (published_at);
CREATE INDEX search_docs_outlet_pub ON search_docs (outlet_id, published_at);
CREATE INDEX search_docs_group ON search_docs (syndication_group_id) WHERE syndication_group_id IS NOT NULL;
CREATE INDEX search_docs_unembedded ON search_docs (published_at) WHERE space_id IS NULL;
-- Lexical: the full vector matches (TOAST, cold); the inline head vector ranks.
CREATE TABLE search_text (
  published_at timestamptz NOT NULL,
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
  outlet_id uuid NOT NULL, syndication_group_id uuid,
  listable boolean NOT NULL DEFAULT false, is_group_canonical boolean NOT NULL DEFAULT true,
  tsv_head tsvector NOT NULL,                   -- title A || description B || first 120 body words D
  tsv tsvector NOT NULL                         -- title A || description B || body D
) WITH (fillfactor = 90);
ALTER TABLE search_text ALTER COLUMN tsv SET COMPRESSION lz4;
CREATE INDEX search_text_tsv ON search_text USING gin (tsv);
CREATE INDEX search_text_pub ON search_text (published_at);
CREATE INDEX search_text_outlet_pub ON search_text (outlet_id, published_at);
-- Stored truth for rescoring and similar documents.
CREATE TABLE doc_embeddings (
  embedded_at timestamptz NOT NULL DEFAULT now(), source_simhash64 bigint NOT NULL,
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
  input_tokens integer NOT NULL, space_id smallint NOT NULL REFERENCES embedding_spaces,
  source_sha256 bytea NOT NULL, emb halfvec(1024) NOT NULL);
ALTER TABLE doc_embeddings ALTER COLUMN emb SET STORAGE PLAIN;
CREATE TABLE lexeme_df (word text PRIMARY KEY, ndoc integer NOT NULL, built_at timestamptz NOT NULL);

-- ---------------------------------------------------------------- removals and audit
CREATE TABLE suppressions (
  received_at timestamptz NOT NULL, effective_at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  suppression_id uuid PRIMARY KEY, scope_document_id uuid,
  scope supp_scope NOT NULL, effect supp_effect NOT NULL, basis supp_basis NOT NULL,
  is_lift boolean NOT NULL DEFAULT false,
  scope_hash bytea,                             -- SHA-256(url_key)[0:16]; survives the purge and blocks re-ingest
  scope_host text, scope_path_prefix text, lifts uuid[] NOT NULL DEFAULT '{}',
  request_ref text, actor text NOT NULL, reason text,
  -- Put-back (REQ-B2-17): the WARC location of a removed document, which its own row cannot keep past the purge. A
  -- pointer into the public archive, never content; never kept for a privacy request or a legal order.
  origin_path text, origin_offset bigint, origin_length integer,
  CHECK ((origin_path IS NULL) = (origin_offset IS NULL) AND (origin_length IS NULL OR origin_path IS NOT NULL)),
  CHECK (origin_path IS NULL OR scope IN ('document','url_key')),
  CHECK (origin_path IS NULL OR basis NOT IN ('privacy_request','legal_order')),  -- Q-69
  CHECK (CASE WHEN scope IN ('document','url_key') THEN scope_hash IS NOT NULL ELSE scope_host IS NOT NULL END),
  CHECK (scope <> 'host_prefix' OR scope_path_prefix IS NOT NULL),
  CHECK (is_lift = (cardinality(lifts) > 0)));
CREATE INDEX suppressions_hash ON suppressions (scope_hash) WHERE scope_hash IS NOT NULL;
CREATE INDEX suppressions_host ON suppressions (scope_host) WHERE scope_host IS NOT NULL;
CREATE TABLE audit_log (
  at timestamptz NOT NULL DEFAULT now(), audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  actor text NOT NULL, action text NOT NULL, object_kind text NOT NULL, object_id text NOT NULL,
  old_value jsonb, new_value jsonb);
-- Append-only, with two exceptions: the retention purge deletes; and (Q-73) the pointer columns of a suppression may
-- turn NULL, and nothing else may change, while a privacy request or a legal order holds the same scope_hash.
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('app.retention_purge', true) = 'on' AND TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  IF TG_TABLE_NAME = 'suppressions' AND TG_OP = 'UPDATE' THEN
    IF to_jsonb(NEW) = to_jsonb(OLD) || '{"origin_path":null,"origin_offset":null,"origin_length":null}'
       AND EXISTS (SELECT FROM suppressions s WHERE s.scope_hash = OLD.scope_hash AND NOT s.is_lift
                     AND s.basis IN ('privacy_request','legal_order')) THEN
      RETURN NEW;
    END IF;
  END IF;
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER suppressions_append_only BEFORE UPDATE OR DELETE ON suppressions
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE legal_requests (
  received_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz, request_id uuid PRIMARY KEY,
  kind legal_kind NOT NULL, state legal_state NOT NULL DEFAULT 'received',
  requester_name text, requester_email text, requester_org text,
  target_urls text[] NOT NULL DEFAULT '{}', statements jsonb NOT NULL DEFAULT '{}',
  verification jsonb NOT NULL DEFAULT '{}', suppression_ids uuid[] NOT NULL DEFAULT '{}', notes text,
  CHECK ((state = 'closed') = (closed_at IS NOT NULL)));

-- ---------------------------------------------------------------- accounts, keys, sessions, idempotency
CREATE TABLE accounts (
  created_at timestamptz NOT NULL DEFAULT now(), last_sign_in_at timestamptz NOT NULL DEFAULT now(),
  tos_accepted_at timestamptz NOT NULL, eligibility_affirmed_at timestamptz NOT NULL, suspended_at timestamptz,
  github_user_id bigint NOT NULL UNIQUE, account_id uuid PRIMARY KEY,
  status account_status NOT NULL DEFAULT 'active', github_login text NOT NULL, plan text NOT NULL DEFAULT 'free',
  tos_version text NOT NULL, suspended_reason text);
CREATE TABLE banned_identities (
  banned_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  github_id_hash bytea PRIMARY KEY,             -- HMAC under identity_key
  reason text NOT NULL CHECK (reason IN ('abuse','deletion_cooldown')));
CREATE TABLE api_keys (
  created_at timestamptz NOT NULL DEFAULT now(), last_used_at timestamptz, expires_at timestamptz,
  revoked_at timestamptz, grace_until timestamptz,
  key_id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  replaced_by uuid REFERENCES api_keys, status key_status NOT NULL DEFAULT 'active',
  secret_sha256 bytea NOT NULL UNIQUE CHECK (octet_length(secret_sha256) = 32),
  display_prefix text NOT NULL CHECK (display_prefix ~ '^esk_[0-9A-Za-z]{8}$'),
  name text NOT NULL, scopes text[] NOT NULL, revoked_reason text,
  CHECK (scopes <@ ARRAY['read:documents','summarize:documents','ask:query','read:monitors','write:monitors',
                         'read:usage']),
  CHECK (revoked_reason IN ('user','operator','leak_github','leak_reported','leak_url','leak_http',
                            'account_deleted','rotation_end')));
CREATE INDEX api_keys_account ON api_keys (account_id);
CREATE TABLE console_sessions (
  created_at timestamptz NOT NULL DEFAULT now(), last_seen_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE, session_hash bytea PRIMARY KEY);
CREATE INDEX console_sessions_account ON console_sessions (account_id);
-- Q-65: 24 hours, purged. status_code and response are NULL while the claim is in flight (expires_at = claim + 2 min);
-- completion sets expires_at = created_at + 24 h. The response never holds a webhook secret: a replay re-derives it.
CREATE TABLE idempotency_records (
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE, status_code smallint,
  scope_hash bytea NOT NULL, fingerprint bytea NOT NULL, response bytea,
  PRIMARY KEY (account_id, scope_hash),
  CHECK (expires_at - created_at <= interval '24 hours'),
  CHECK ((status_code IS NULL) = (response IS NULL)));
CREATE INDEX idempotency_records_expires ON idempotency_records (expires_at);

-- ---------------------------------------------------------------- limits, usage, quotas, spend
CREATE UNLOGGED TABLE rate_limits (
  tat timestamptz NOT NULL, subject bytea NOT NULL, limit_class smallint NOT NULL, PRIMARY KEY (subject, limit_class));
CREATE UNLOGGED TABLE inflight_leases (
  expires_at timestamptz NOT NULL, subject uuid NOT NULL, holder_turn_id uuid NOT NULL, kind text NOT NULL,
  PRIMARY KEY (subject, kind));
CREATE TABLE usage_events (
  called_at timestamptz NOT NULL, call_id uuid PRIMARY KEY,                       -- = Episteme-Request-Id
  account_id uuid NOT NULL, key_id uuid NOT NULL,             -- no FK: outlives a deleted account until aged out
  units integer NOT NULL, latency_ms integer NOT NULL, api_version date NOT NULL,
  endpoint_class endpoint_class NOT NULL, endpoint_id smallint NOT NULL, status smallint NOT NULL,
  surface api_surface NOT NULL, quota quota_class);
CREATE INDEX usage_events_account_time ON usage_events (account_id, called_at);
CREATE INDEX usage_events_time ON usage_events (called_at);
CREATE TABLE usage_daily (
  day date NOT NULL, account_id uuid NOT NULL, key_id uuid NOT NULL, calls integer NOT NULL,
  units bigint NOT NULL, endpoint_class endpoint_class NOT NULL,
  PRIMARY KEY (day, account_id, key_id, endpoint_class));
CREATE TABLE quota_counters (
  window_start timestamptz NOT NULL, account_id uuid NOT NULL, used integer NOT NULL DEFAULT 0 CHECK (used >= 0),
  quota quota_class NOT NULL CHECK (quota <> 'rate_minute'),  -- rate_minute lives in rate_limits
  PRIMARY KEY (account_id, quota, window_start));
CREATE TABLE spend_budgets (
  period_start date NOT NULL, cap_micro_usd bigint NOT NULL,
  committed_micro_usd bigint NOT NULL DEFAULT 0, reserved_micro_usd bigint NOT NULL DEFAULT 0,
  budget text NOT NULL CHECK (budget IN ('llm_month','llm_day','voyage_month','voyage_day','variable_month')),
  PRIMARY KEY (budget, period_start), CHECK (reserved_micro_usd >= 0 AND committed_micro_usd >= 0));
CREATE TABLE spend_calls (
  created_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz,
  reserved_micro_usd bigint NOT NULL, settled_micro_usd bigint,
  call_id uuid PRIMARY KEY, request_id uuid, turn_id uuid, account_id uuid, key_id uuid,
  input_tokens integer, output_tokens integer, thinking_tokens integer, cache_read_tokens integer,
  cache_write_tokens integer, prompt_version smallint,
  provider spend_provider NOT NULL, feature spend_feature NOT NULL,               -- feature is C4's "route"
  state spend_state NOT NULL DEFAULT 'reserved',
  budgets text[] NOT NULL, model text NOT NULL, effort text, stop_reason text, refusal_category text,
  document_ids uuid[] NOT NULL DEFAULT '{}', document_ai_input ai_input_value[] NOT NULL DEFAULT '{}',
  provider_request_id text, error text);
CREATE INDEX spend_calls_open ON spend_calls (created_at) WHERE state = 'reserved';

-- ---------------------------------------------------------------- summaries
CREATE TABLE summaries (
  lease_expires_at timestamptz, generated_at timestamptz,
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE, spend_call_id uuid, owner_request_id uuid,
  prompt_version smallint NOT NULL, guard_version smallint NOT NULL, state summary_state NOT NULL,
  source_sha256 bytea NOT NULL, model text NOT NULL, text text,
  CHECK ((state = 'ready') = (text IS NOT NULL)));

-- ---------------------------------------------------------------- monitors
CREATE TABLE monitors (
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  last_evaluated_at timestamptz,                -- frozen on pause; derived from the sweep cursor while evaluated
  last_match_at timestamptz, prev_secret_valid_until timestamptz,
  last_success_at timestamptz, failing_since timestamptz,
  watch_from bigint NOT NULL, outbox_through bigint NOT NULL DEFAULT 0,
  monitor_id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  secret_version integer,                       -- secret = HMAC(master, monitor_id, version); never stored
  consecutive_failures integer NOT NULL DEFAULT 0, day_match_date date,
  day_match_count integer NOT NULL DEFAULT 0, day_matches_dropped integer NOT NULL DEFAULT 0,
  query_space_id smallint REFERENCES embedding_spaces,
  status monitor_status NOT NULL DEFAULT 'active', channel monitor_channel NOT NULL,
  retrieval retrieval_mode NOT NULL DEFAULT 'hybrid', collapse_syndicated boolean NOT NULL DEFAULT true,
  name text NOT NULL, q text NOT NULL, query_tsq tsquery NOT NULL,
  sources uuid[] NOT NULL DEFAULT '{}', exclude_sources uuid[] NOT NULL DEFAULT '{}',
  webhook_url text, secret_prefix text, status_reason text, last_failure_reason text, query_embedding halfvec(1024),
  CHECK ((channel = 'webhook') = (webhook_url IS NOT NULL)),
  CHECK ((query_space_id IS NULL) = (query_embedding IS NULL)));
CREATE INDEX monitors_account ON monitors (account_id);
CREATE INDEX monitors_status ON monitors (status);
CREATE TABLE monitor_matches (                  -- also the seen-set
  matched_at timestamptz NOT NULL DEFAULT now(),
  match_seq bigint NOT NULL,                    -- the document's ingest_seq
  match_id uuid NOT NULL UNIQUE,
  monitor_id uuid NOT NULL REFERENCES monitors ON DELETE CASCADE,
  document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE, syndication_group_id uuid,
  score real, match_basis match_basis NOT NULL,
  PRIMARY KEY (monitor_id, match_seq),
  UNIQUE (document_id, monitor_id));            -- document first, so a document delete cascades by index
CREATE INDEX monitor_matches_group ON monitor_matches (monitor_id, syndication_group_id)
  WHERE syndication_group_id IS NOT NULL;
CREATE TABLE webhook_deliveries (
  created_at timestamptz NOT NULL DEFAULT now(),
  next_attempt_at timestamptz,                  -- the lease while delivering
  last_attempt_at timestamptz, first_match_seq bigint NOT NULL, last_match_seq bigint NOT NULL,
  delivery_id uuid PRIMARY KEY, monitor_id uuid NOT NULL REFERENCES monitors ON DELETE CASCADE,
  attempts integer NOT NULL DEFAULT 0, last_status smallint, state delivery_state NOT NULL DEFAULT 'pending',
  last_error text);
CREATE INDEX webhook_deliveries_due ON webhook_deliveries (next_attempt_at) WHERE state = 'pending';
CREATE INDEX webhook_deliveries_open ON webhook_deliveries (monitor_id, first_match_seq)
  WHERE state IN ('pending','delivering');

-- ---------------------------------------------------------------- frozen search sets
CREATE UNLOGGED TABLE search_sets (
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, watermark bigint NOT NULL,
  set_id uuid PRIMARY KEY, account_id uuid NOT NULL, anchor_id uuid, kind set_kind NOT NULL,
  retrieval retrieval_mode NOT NULL,            -- the mode actually served
  params_hash bytea NOT NULL,
  document_ids uuid[] NOT NULL, scores real[] NOT NULL, notices jsonb NOT NULL DEFAULT '[]',
  CHECK (cardinality(document_ids) = cardinality(scores)));
CREATE INDEX search_sets_expires ON search_sets (expires_at);

-- ---------------------------------------------------------------- job queue and restore journal
CREATE TABLE jobs (
  run_after timestamptz NOT NULL DEFAULT now(), lease_expires_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz, job_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  generation integer NOT NULL DEFAULT 0, attempts integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL DEFAULT 8,
  priority smallint NOT NULL DEFAULT 100, state job_state NOT NULL DEFAULT 'queued',
  kind text NOT NULL, natural_key text NOT NULL, lease_owner text, payload jsonb NOT NULL DEFAULT '{}',
  last_error text, UNIQUE (kind, natural_key));
CREATE INDEX jobs_ready ON jobs (priority, run_after) WHERE state = 'queued';
CREATE INDEX jobs_leases ON jobs (lease_expires_at) WHERE state = 'running';
CREATE INDEX jobs_finished ON jobs (finished_at) WHERE finished_at IS NOT NULL;
CREATE TABLE schedules (
  next_run_at timestamptz NOT NULL, last_run_at timestamptz, every interval NOT NULL,
  name text PRIMARY KEY, kind text NOT NULL, payload jsonb NOT NULL DEFAULT '{}', enabled boolean NOT NULL DEFAULT true);
CREATE TABLE ops_journal (
  at timestamptz NOT NULL DEFAULT now(), mirrored_at timestamptz,
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, op text NOT NULL, table_name text NOT NULL,
  pk jsonb NOT NULL, row_image jsonb);
CREATE INDEX ops_journal_unmirrored ON ops_journal (seq) WHERE mirrored_at IS NULL;

-- ---------------------------------------------------------------- read predicates
-- A request reads now() - search_window() once, with the ingest clock, and bounds published_at with it in every query
-- on search_docs and search_text, beside listable. Hydration and reads by id re-check here. window_expires_at is the
-- API field, computed and never stored.
CREATE VIEW listable_documents AS
  SELECT d.*, d.published_at + (SELECT search_window()) AS window_expires_at FROM documents d
  WHERE d.status = 'live' AND d.published_at > now() - (SELECT search_window());
CREATE VIEW llm_eligible_documents AS
  SELECT d.*, t.body FROM documents d JOIN outlets o USING (outlet_id) JOIN document_texts t USING (document_id)
  WHERE d.status = 'live' AND d.published_at > now() - (SELECT search_window()) AND d.content_class = 'fulltext'
    AND d.ai_input = 'allow' AND o.rights_class = 'llm_input_ok' AND NOT o.summary_disabled AND NOT o.crawl_blocked;
CREATE MATERIALIZED VIEW outlet_window_stats AS
  SELECT outlet_id, count(*)::integer AS document_count, max(published_at) AS newest_published_at
  FROM listable_documents GROUP BY outlet_id;
CREATE UNIQUE INDEX outlet_window_stats_pk ON outlet_window_stats (outlet_id);

-- ---------------------------------------------------------------- the one writer of listable (REQ-C2-11)
-- Call it in the transaction that changes a document's status, rights, publication date, outlet or group. The window
-- is not mirrored: a change of window_days writes no row here.
CREATE FUNCTION sync_search_rows(ids uuid[]) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  UPDATE search_docs s
     SET outlet_id = d.outlet_id, published_at = d.published_at, syndication_group_id = d.syndication_group_id,
         is_group_canonical = d.is_group_canonical, ai_input = (d.ai_input = 'allow'),
         teaser_only = (d.content_class = 'teaser_only'),
         listable = (d.status = 'live')
    FROM documents d
   WHERE d.document_id = ANY (ids) AND s.document_id = d.document_id
     AND (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.ai_input, s.teaser_only,
          s.listable) IS DISTINCT FROM
         (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.ai_input = 'allow',
          d.content_class = 'teaser_only', d.status = 'live');
  GET DIAGNOSTICS n = ROW_COUNT;
  UPDATE search_text s
     SET outlet_id = d.outlet_id, published_at = d.published_at, syndication_group_id = d.syndication_group_id,
         is_group_canonical = d.is_group_canonical,
         listable = (d.status = 'live')
    FROM documents d
   WHERE d.document_id = ANY (ids) AND s.document_id = d.document_id
     AND (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.listable) IS DISTINCT FROM
         (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.status = 'live');
  RETURN n;
END $$;

-- The one deleter of documents, for retention and for the removal purge. Dependent rows cascade. A group whose
-- canonical document leaves gets the earliest surviving member, one inside the window first; an empty group is deleted.
CREATE FUNCTION purge_documents(ids uuid[]) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer; groups uuid[]; heirs uuid[];
BEGIN
  SELECT array_agg(DISTINCT syndication_group_id) INTO groups
    FROM documents WHERE document_id = ANY (ids) AND syndication_group_id IS NOT NULL;
  WITH heir AS (
    SELECT DISTINCT ON (d.syndication_group_id) d.syndication_group_id AS gid, d.document_id
      FROM documents d JOIN syndication_groups g ON g.group_id = d.syndication_group_id
     WHERE g.group_id = ANY (groups) AND g.canonical_document_id = ANY (ids) AND d.document_id <> ALL (ids)
     ORDER BY d.syndication_group_id, (d.status = 'removed'), d.published_at <= now() - (SELECT search_window()),
              d.published_at, d.crawled_at, d.document_id
  ), g AS (
    UPDATE syndication_groups s SET canonical_document_id = heir.document_id FROM heir WHERE s.group_id = heir.gid)
  SELECT array_agg(document_id) INTO heirs FROM heir;
  UPDATE documents SET is_group_canonical = true WHERE document_id = ANY (heirs);
  DELETE FROM documents WHERE document_id = ANY (ids);
  GET DIAGNOSTICS n = ROW_COUNT;
  UPDATE syndication_groups s SET member_count = m.c
    FROM (SELECT syndication_group_id AS gid, count(*)::integer AS c FROM documents
           WHERE syndication_group_id = ANY (groups) GROUP BY 1) m
   WHERE s.group_id = m.gid;
  DELETE FROM syndication_groups s WHERE s.group_id = ANY (groups)
    AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.syndication_group_id = s.group_id);
  PERFORM sync_search_rows(heirs);
  RETURN n;
END $$;
