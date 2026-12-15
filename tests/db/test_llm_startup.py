"""The price table's audit row at the ``api`` start, as ``es_api`` (M3.3 AC6; REQ-C4-18; spec Part 06 §6.1)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any

import psycopg
import pytest
import uvicorn

from es.api import __main__ as api_main
from es.config.prices import ClaudePrice, Prices, load_prices
from es.llm.startup import PRICES_ACTION, record_prices
from tests.support.database import Database
from tests.support.search import as_api
from tests.support.shell import owner


def _record(db: Database, prices: Prices) -> bool:
    with psycopg.connect(as_api(db.dsn)) as conn:
        return record_prices(conn, prices)


def _rows(db: Database) -> list[tuple[Any, ...]]:
    return owner(
        db,
        "SELECT actor, object_kind, object_id, old_value, new_value FROM audit_log WHERE action = %s ORDER BY audit_id",
        [PRICES_ACTION],
    )


def _dearer(prices: Prices) -> Prices:
    models = {n: replace(p, output=p.output * 2) if isinstance(p, ClaudePrice) else p for n, p in prices.models.items()}
    return replace(prices, models=models)


def test_a_changed_price_table_writes_one_audit_row(db: Database) -> None:
    """The first start records the table, a start with the same table nothing, a changed price one row old to new, and a
    change back one more."""
    shipped = load_prices()
    dearer = _dearer(shipped)
    assert [_record(db, p) for p in (shipped, shipped, dearer, dearer, shipped)] == [True, False, True, False, True]
    head = ("es-api-start", "configuration", "prices")
    old, new = shipped.table(), dearer.table()
    assert old != new
    assert _rows(db) == [(*head, None, old), (*head, old, new), (*head, new, old)]


def test_two_starts_at_once_write_one_row(db: Database) -> None:
    with ThreadPoolExecutor(8) as pool:
        wrote = list(pool.map(lambda _: _record(db, load_prices()), range(8)))
    assert wrote.count(True) == 1 and len(_rows(db)) == 1


def test_the_start_command_records_the_prices_before_it_serves(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ES_DATABASE_URL", as_api(db.dsn))
    monkeypatch.setenv("ES_MODE", "test")
    at_serve: list[int] = []
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **_k: at_serve.append(len(_rows(db))))
    assert [api_main.main(), api_main.main()] == [0, 0]
    assert at_serve == [1, 1]
