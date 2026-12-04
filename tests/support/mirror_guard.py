"""The one-writer check's dynamic half (M1.4 AC 6; REQ-C2-11, REQ-F2-03; spec Part 05 §5.1.2, Part 03 §3.5.4).

A test-only guard, never in a migration (0001 is frozen, I-7): deferred constraint triggers on ``documents``,
``search_docs`` and ``search_text`` that, at every commit, compare each document the transaction inserted or updated,
and each search row it inserted or updated, with 0001's mirror mapping. A writer that changes a mirrored fact of
``documents`` without ``sync_search_rows`` in the same transaction, or writes a search row's mirrored column itself,
fails its own commit.

``tests/conftest.py`` installs it on every test database (the ``db`` fixture's clone), so every writer a later ticket
adds is checked by every test that drives it. A test that must write an inconsistent mirror on purpose opts out with
``@pytest.mark.mirror_unguarded`` (and says why). The static half is the ``mirror-writer`` lint row.
"""

from __future__ import annotations

from typing import Any

import psycopg

__all__ = ["MIRROR_GUARD", "install_mirror_guard"]

type Conn = psycopg.Connection[Any]

MIRROR_GUARD = """
CREATE OR REPLACE FUNCTION test_mirror_guard() RETURNS trigger LANGUAGE plpgsql
  SECURITY DEFINER SET search_path = public AS $$  -- whichever role the test writes as
DECLARE d documents%ROWTYPE;
BEGIN
  SELECT * INTO d FROM documents WHERE document_id = NEW.document_id;
  IF NOT FOUND THEN RETURN NULL; END IF;  -- deleted later in the transaction (purge)
  IF EXISTS (SELECT 1 FROM search_docs s WHERE s.document_id = d.document_id
               AND (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.ai_input,
                    s.teaser_only, s.listable) IS DISTINCT FROM
                   (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.ai_input = 'allow',
                    d.content_class = 'teaser_only', d.status = 'live'))
     OR EXISTS (SELECT 1 FROM search_text s WHERE s.document_id = d.document_id
               AND (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.listable)
                   IS DISTINCT FROM
                   (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.status = 'live')) THEN
    RAISE EXCEPTION 'mirror differs from documents for % at commit (%)', d.document_id, TG_TABLE_NAME
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS test_mirror_documents ON documents;
CREATE CONSTRAINT TRIGGER test_mirror_documents AFTER INSERT OR UPDATE ON documents
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION test_mirror_guard();
DROP TRIGGER IF EXISTS test_mirror_search_docs ON search_docs;
CREATE CONSTRAINT TRIGGER test_mirror_search_docs AFTER INSERT OR UPDATE ON search_docs
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION test_mirror_guard();
DROP TRIGGER IF EXISTS test_mirror_search_text ON search_text;
CREATE CONSTRAINT TRIGGER test_mirror_search_text AFTER INSERT OR UPDATE ON search_text
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION test_mirror_guard();
"""


def install_mirror_guard(conn: Conn) -> None:
    """Install (or reinstall) the guard; idempotent."""
    conn.execute(MIRROR_GUARD)
