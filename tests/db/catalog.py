"""The catalog snapshot of REQ-F2-02 (spec Part 03 §3.2): what the migrations create in schema ``public``.

``python -m tests.db.catalog --write`` regenerates ``tests/db/catalog_snapshot.json`` from a fresh database on the
``ES_TEST_DSN`` server (``make schema-snapshot``); ``--check`` compares instead. A migration that changes the catalog
regenerates the file in its own ticket. Objects an extension owns (pgvector's types and functions,
``pg_stat_statements``'s views) are excluded, so the counts are §3.2's.

§3.2 counts checks two ways: ``pg_constraint`` holds 29 in ``public`` and 2 more in ``information_schema``
(``cardinal_number_domain_check``, ``yes_or_no_check``), which come with PostgreSQL itself; a snapshot scoped to
``public`` pins 29.
"""

# ruff: noqa: S608 - the queries below are module constants; the one interpolated fragment (_NOT_EXTENSION) is too.

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path
from typing import Any, cast

import psycopg
from psycopg import sql

SNAPSHOT_FILE = Path(__file__).resolve().parent / "catalog_snapshot.json"

type Conn = psycopg.Connection[tuple[object, ...]]

# Members of an extension, by catalog: excluded from every list below.
_NOT_EXTENSION = """NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = {catalog}::regclass AND d.objid = {oid}
                                   AND d.deptype = 'e')"""

_QUERIES: dict[str, str] = {
    "extensions": "SELECT extname, extversion FROM pg_extension ORDER BY extname",
    "enums": """
        SELECT t.typname, array_agg(e.enumlabel ORDER BY e.enumsortorder)
          FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_enum e ON e.enumtypid = t.oid
         WHERE n.nspname = 'public' GROUP BY t.typname ORDER BY t.typname""",
    "relations": f"""
        SELECT c.relname, c.relkind::text, c.relpersistence::text, coalesce(c.reloptions, '{{}}')
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
           AND {_NOT_EXTENSION.format(catalog="'pg_class'", oid="c.oid")}
         ORDER BY c.relname""",
    "columns": f"""
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), pg_get_expr(ad.adbin, ad.adrelid),
               a.attnotnull, a.attidentity::text, a.attgenerated::text,
               CASE WHEN a.attstorage <> t.typstorage THEN a.attstorage::text END,
               nullif(a.attcompression::text, '')
          FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_type t ON t.oid = a.atttypid
          LEFT JOIN pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
         WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND a.attnum > 0 AND NOT a.attisdropped
           AND {_NOT_EXTENSION.format(catalog="'pg_class'", oid="c.oid")}
         ORDER BY c.relname, a.attnum""",
    "indexes": """
        SELECT i.relname, t.relpersistence::text, pg_get_indexdef(i.oid)
          FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
          JOIN pg_namespace n ON n.oid = i.relnamespace
         WHERE n.nspname = 'public' ORDER BY i.relname""",
    "constraints": """
        SELECT cl.relname || '.' || c.conname, c.contype::text, pg_get_constraintdef(c.oid)
          FROM pg_constraint c JOIN pg_class cl ON cl.oid = c.conrelid JOIN pg_namespace n ON n.oid = c.connamespace
         WHERE n.nspname = 'public' ORDER BY 1""",
    "functions": f"""
        SELECT p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')', pg_get_functiondef(p.oid)
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND {_NOT_EXTENSION.format(catalog="'pg_proc'", oid="p.oid")}
         ORDER BY 1""",
    "triggers": """
        SELECT t.tgname, pg_get_triggerdef(t.oid)
          FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND NOT t.tgisinternal ORDER BY t.tgname""",
    "views": f"""
        SELECT c.relname, pg_get_viewdef(c.oid, true)
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm')
           AND {_NOT_EXTENSION.format(catalog="'pg_class'", oid="c.oid")}
         ORDER BY c.relname""",
}

_KINDS = {"r": "table", "p": "table", "v": "view", "m": "materialized view"}
# pg_attribute's one-letter codes, spelled out (attidentity, attgenerated, attstorage, attcompression).
_SPELLED = {
    "identity": {"a": "always", "d": "by default"},
    "generated": {"s": "stored", "v": "virtual"},
    "storage": {"p": "plain", "e": "external", "m": "main", "x": "extended"},
    "compression": {"p": "pglz", "l": "lz4"},
}
_CONSTRAINT_KINDS = {"p": "primary key", "u": "unique", "f": "foreign key", "c": "check", "x": "exclusion"}


def _rows(conn: Conn, name: str) -> list[tuple[Any, ...]]:
    return conn.execute(cast(Any, _QUERIES[name])).fetchall()


def catalog_snapshot(conn: Conn) -> dict[str, Any]:
    """The applied catalog of schema ``public`` as a JSON-ready mapping, every list in a fixed order."""
    relations: dict[str, dict[str, Any]] = {}
    for name, kind, persistence, options in _rows(conn, "relations"):
        relations[name] = {
            "kind": _KINDS[kind],
            "persistence": "unlogged" if persistence == "u" else "logged",
            "options": list(options),
            "columns": [],
        }
    for rel, column, type_, default, not_null, identity, generated, storage, compression in _rows(conn, "columns"):
        entry: dict[str, Any] = {"name": column, "type": type_, "default": default, "not_null": not_null}
        extras = {"identity": identity, "generated": generated, "storage": storage, "compression": compression}
        for key, value in extras.items():
            if value:
                entry[key] = _SPELLED[key].get(value, value)
        relations[rel]["columns"].append(entry)
    for rel, definition in _rows(conn, "views"):
        relations[rel]["definition"] = definition
    tables = {k: v for k, v in relations.items() if v["kind"] == "table"}
    views = {k: v for k, v in relations.items() if v["kind"] != "table"}
    indexes = {
        name: {"on": "unlogged" if p == "u" else "logged", "definition": d} for name, p, d in _rows(conn, "indexes")
    }
    constraints = {
        name: {"kind": _CONSTRAINT_KINDS.get(k, k), "definition": d} for name, k, d in _rows(conn, "constraints")
    }
    snapshot: dict[str, Any] = {
        "extensions": {name: version for name, version in _rows(conn, "extensions")},
        "enums": {name: list(labels) for name, labels in _rows(conn, "enums")},
        "tables": tables,
        "views": views,
        "indexes": indexes,
        "constraints": constraints,
        "functions": {name: definition for name, definition in _rows(conn, "functions")},
        "triggers": {name: definition for name, definition in _rows(conn, "triggers")},
    }
    snapshot["counts"] = counts(snapshot)
    return snapshot


def counts(snapshot: dict[str, Any]) -> dict[str, int]:
    """The numbers §3.2 and REQ-F2-02 state, derived from a snapshot."""
    tables = snapshot["tables"].values()
    views = snapshot["views"].values()
    indexes = snapshot["indexes"].values()
    kinds = [c["kind"] for c in snapshot["constraints"].values()]
    return {
        "tables": len(snapshot["tables"]),
        "tables_logged": sum(t["persistence"] == "logged" for t in tables),
        "tables_unlogged": sum(t["persistence"] == "unlogged" for t in tables),
        "indexes": len(snapshot["indexes"]),
        "indexes_logged": sum(i["on"] == "logged" for i in indexes),
        "indexes_unlogged": sum(i["on"] == "unlogged" for i in indexes),
        "views": sum(v["kind"] == "view" for v in views),
        "materialized_views": sum(v["kind"] == "materialized view" for v in views),
        "enums": len(snapshot["enums"]),
        "foreign_keys": kinds.count("foreign key"),
        "checks": kinds.count("check"),
        "functions": len(snapshot["functions"]),
        "triggers": len(snapshot["triggers"]),
    }


def _dump(value: Any, depth: int) -> str:
    """JSON with one line per object that fits in 120 columns, so a column, an index or an enum is one diff line."""
    flat = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, dict | list) or not value or len(flat) + depth <= 120:
        return flat
    pad = " " * (depth + 1)
    if isinstance(value, list):
        items = [pad + _dump(item, depth + 1) for item in value]
        return "[\n" + ",\n".join(items) + "\n" + " " * depth + "]"
    pairs = [f"{pad}{json.dumps(key)}: {_dump(item, depth + 1)}" for key, item in value.items()]
    return "{\n" + ",\n".join(pairs) + "\n" + " " * depth + "}"


def render(snapshot: dict[str, Any]) -> str:
    """The committed file's exact text."""
    return _dump(snapshot, 0) + "\n"


def diff(expected: str, actual: str) -> str:
    lines = difflib.unified_diff(
        expected.splitlines(keepends=True), actual.splitlines(keepends=True), "committed", "applied", n=2
    )
    return "".join(lines)


def _fresh_snapshot() -> dict[str, Any]:
    from es.db.migrate import migrate
    from tests.support.database import server_from_env

    server = server_from_env()
    name = "es_catalog_snapshot"
    with server.connect() as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            with server.connect(name) as conn:
                migrate(conn)
                return catalog_snapshot(conn)
        finally:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.db.catalog", description=__doc__.split("\n", 1)[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="regenerate the committed snapshot")
    mode.add_argument("--check", action="store_true", help="compare the applied catalog with the snapshot")
    args = parser.parse_args(argv)
    text = render(_fresh_snapshot())
    if args.write:
        SNAPSHOT_FILE.write_text(text, encoding="utf-8")
        print(f"wrote {SNAPSHOT_FILE.name}: {json.dumps(json.loads(text)['counts'])}")
        return 0
    committed = SNAPSHOT_FILE.read_text(encoding="utf-8")
    if committed != text:
        sys.stdout.write(diff(committed, text))
        return 1
    print(f"{SNAPSHOT_FILE.name} is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
