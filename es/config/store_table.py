"""The one loader of ``config/store_table.toml``: what is stored about users (spec Part 08 §8.11; REQ-C6-24; M4b.2).

The file is §8.11's table as one committed, machine-readable source. M4b.4's privacy page renders each row's ``store``,
``fields`` and ``kept`` verbatim, then ``never_stored``. Each row that names database tables maps every column of
those tables to the phrase of the row's text that discloses it; the export reads the same map (``export_columns``).
The loader refuses an unknown key, an empty text, a phrase that is not in its row's text, a table named by two rows,
and an ``export_omits`` entry that is not one of the row's columns, so a typo fails loudly rather than shrinking the
policy.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

__all__ = ["STORE_TABLE_FILE", "StoreRow", "StoreTable", "StoreTableError", "load_store_table", "parse_store_table"]

STORE_TABLE_FILE = Path(__file__).resolve().parents[2] / "config" / "store_table.toml"
_ROW_KEYS = frozenset({"store", "fields", "kept", "tables", "export_omits"})


class StoreTableError(ValueError):
    """A malformed store table."""


@dataclass(frozen=True, slots=True)
class StoreRow:
    """One row of §8.11's table: its three cells, verbatim, and the columns of the tables it names."""

    store: str
    fields: str
    kept: str
    tables: Mapping[str, Mapping[str, str]]  # table -> column -> the phrase that discloses it
    export_omits: frozenset[str]

    @property
    def text(self) -> str:
        return f"{self.store} | {self.fields} | {self.kept}"


@dataclass(frozen=True, slots=True)
class StoreTable:
    rows: tuple[StoreRow, ...]
    never_stored: str

    def row_of(self, table: str) -> StoreRow:
        for row in self.rows:
            if table in row.tables:
                return row
        raise KeyError(f"{table} is not in the store table")

    @property
    def tables(self) -> Mapping[str, Mapping[str, str]]:
        """Every database table the policy names, with its columns."""
        return {name: columns for row in self.rows for name, columns in row.tables.items()}

    def export_columns(self, table: str) -> tuple[str, ...]:
        """The table's listed columns, in the file's order, less the row's ``export_omits``."""
        row = self.row_of(table)
        return tuple(c for c in row.tables[table] if c not in row.export_omits)


def _text(row: Mapping[str, Any], key: str, number: int) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StoreTableError(f"store row {number}: {key} is a non-empty string")
    return value


def _row(raw: Any, number: int, seen: set[str]) -> StoreRow:
    if not isinstance(raw, dict):
        raise StoreTableError(f"store row {number} is a table")
    unknown = sorted(set(raw) - _ROW_KEYS)
    if unknown:
        raise StoreTableError(f"store row {number}: unknown keys {unknown}")
    store, fields, kept = (_text(raw, k, number) for k in ("store", "fields", "kept"))
    text = f"{store} | {fields} | {kept}"
    tables: dict[str, Mapping[str, str]] = {}
    for table, columns in (raw.get("tables") or {}).items():
        if table in seen:
            raise StoreTableError(f"{table} is named by two rows")
        seen.add(table)
        if not isinstance(columns, dict) or not columns:
            raise StoreTableError(f"store row {number}: {table} maps its columns to phrases")
        for column, phrase in columns.items():
            if not isinstance(phrase, str) or not phrase or phrase not in text:
                raise StoreTableError(f"{table}.{column}: {phrase!r} is not a phrase of its row's text")
        tables[table] = MappingProxyType(dict(columns))
    omits = raw.get("export_omits") or []
    if not isinstance(omits, list) or not all(isinstance(o, str) for o in omits):
        raise StoreTableError(f"store row {number}: export_omits is a list of column names")
    listed = {c for columns in tables.values() for c in columns}
    if set(omits) - listed:
        raise StoreTableError(f"store row {number}: export_omits names {sorted(set(omits) - listed)}, not its columns")
    return StoreRow(store, fields, kept, MappingProxyType(tables), frozenset(omits))


def parse_store_table(data: Mapping[str, Any]) -> StoreTable:
    unknown = sorted(set(data) - {"store", "never_stored"})
    if unknown:
        raise StoreTableError(f"unknown keys {unknown}")
    never = data.get("never_stored")
    if not isinstance(never, str) or not never.strip():
        raise StoreTableError("never_stored is a non-empty string")
    raw_rows = data.get("store")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise StoreTableError("store is a non-empty array of rows")
    seen: set[str] = set()
    return StoreTable(tuple(_row(raw, n, seen) for n, raw in enumerate(raw_rows, 1)), never)


@cache
def load_store_table(path: Path = STORE_TABLE_FILE) -> StoreTable:
    with path.open("rb") as handle:
        return parse_store_table(tomllib.load(handle))
