"""The store table's source (spec Part 08 §8.11; REQ-C6-24; M4b.2): §8.11's table word for word, and a loader that
refuses a malformed file. The live-schema half is ``tests/db/test_store_table.py``."""

from __future__ import annotations

import copy
import re
import tomllib
from typing import Any

import pytest

from es.config.store_table import STORE_TABLE_FILE, StoreTableError, load_store_table, parse_store_table
from es.shell.deletion import export_columns
from tests.support.pins import REPO_ROOT

_SPEC = REPO_ROOT / "docs" / "spec_src" / "08_platform-shell.md"


def _section() -> str:
    text = _SPEC.read_text(encoding="utf-8")
    start = text.index("## 8.11 ")
    return text[start : text.index("\n## ", start + 1)]


def _spec_rows() -> list[tuple[str, str, str]]:
    rows = []
    for line in _section().splitlines():
        if line.startswith("| ") and not line.startswith(("| Store |", "|---")):
            cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
            assert len(cells) == 3, line
            rows.append((cells[0], cells[1], cells[2]))
    return rows


def test_the_source_is_section_8_11_word_for_word() -> None:
    table = load_store_table()
    assert [(r.store, r.fields, r.kept) for r in table.rows] == _spec_rows()
    assert len(table.rows) == 19
    never = re.search(r"\*\*Never stored:\*\* (.*?)\n\n", _section(), re.DOTALL)
    assert never is not None
    assert table.never_stored == " ".join(never.group(1).split())


def test_every_table_maps_columns_to_phrases_of_its_own_row() -> None:
    table = load_store_table()
    for row in table.rows:
        for name, columns in row.tables.items():
            assert f"`{name}`" in row.store or name == "ops_journal", name  # ops_journal: the safety-record copies
            for column, phrase in columns.items():
                assert phrase in row.text, (name, column)


def test_the_export_lists_the_rows_columns_less_the_omitted() -> None:
    columns = export_columns()
    assert set(columns) == {"accounts", "api_keys", "monitors", "usage_daily"}
    assert "secret_sha256" not in columns["api_keys"] and "key_id" in columns["api_keys"]
    assert "q" in columns["monitors"] and not {"query_tsq", "query_embedding"} & set(columns["monitors"])
    assert columns["accounts"][0] == "account_id"


def _raw() -> dict[str, Any]:
    with STORE_TABLE_FILE.open("rb") as handle:
        return tomllib.load(handle)


def _break(edit: Any) -> dict[str, Any]:
    raw = copy.deepcopy(_raw())
    edit(raw)
    return raw


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda r: r.update(extra=1), "unknown keys"),
        (lambda r: r.update(never_stored=" "), "never_stored"),
        (lambda r: r.update(store=[]), "non-empty array"),
        (lambda r: r["store"][0].update(kept=""), "kept is a non-empty string"),
        (lambda r: r["store"][0].update(colour="x"), "unknown keys"),
        (lambda r: r["store"][0]["tables"]["accounts"].update(email="email"), "not a phrase of its row's text"),
        (lambda r: r["store"][1].update(tables={"accounts": {"x": "key id"}}), "named by two rows"),
        (lambda r: r["store"][1].update(export_omits=["nope"]), "not its columns"),
        (lambda r: r["store"][0]["tables"].update(accounts={}), "maps its columns"),
    ],
)
def test_a_malformed_file_is_refused(edit: Any, message: str) -> None:
    with pytest.raises(StoreTableError, match=message):
        parse_store_table(_break(edit))
