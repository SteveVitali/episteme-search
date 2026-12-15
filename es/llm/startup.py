"""What the ``api`` checks about its Claude configuration before it starts (spec Part 06 §6.1 "Price table", §6.6;
REQ-C4-18, REQ-C4-26, REQ-B2-05).

``checked_config`` refuses a configured model without a complete price row and any fallback model. ``record_prices``
compares the price table with the last one ``audit_log`` holds and appends one row when it differs, through the one
audited writer. ``register_guard`` writes the output gate's ``guard`` row of ``pipeline_versions`` for the k in force
and the shipped gate rules, so a release that changes a rule is a new version (§6.5 "Versioning"; ``es-admin`` writes
the row of a changed k). ``python -m es.api`` runs them before uvicorn forks, so a release records a change once.
"""

from __future__ import annotations

from typing import Any

import psycopg

from es.config.llm import LlmSettings, load_llm
from es.config.prices import Prices, load_prices
from es.db.audit import write_audit_sync
from es.db.versions import ensure_version_sync
from es.guard import GUARD_COMPONENT, K, guard_version_string

__all__ = ["PRICES_ACTION", "checked_config", "record_prices", "register_guard"]

PRICES_ACTION = "prices.change"
_ACTOR = "es-api-start"
_OBJECT = ("configuration", "prices")
_LAST = """
SELECT new_value FROM audit_log WHERE action = %s AND object_kind = %s AND object_id = %s
 ORDER BY audit_id DESC LIMIT 1
"""


def checked_config() -> tuple[LlmSettings, Prices]:
    """The shipped settings and prices, or ``LlmConfigError`` or ``PricesError``."""
    settings, prices = load_llm(), load_prices()
    prices.claude(settings.model)
    return settings, prices


def record_prices(conn: psycopg.Connection[Any], prices: Prices) -> bool:
    """Append the price table to ``audit_log`` when it is not the last one recorded; True when a row was written. An
    advisory lock makes two processes that start together write one row."""
    table = prices.table()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [PRICES_ACTION])
        row = conn.execute(_LAST, [PRICES_ACTION, *_OBJECT]).fetchone()
        last = None if row is None else row[0]
        if last == table:
            return False
        write_audit_sync(
            conn, actor=_ACTOR, action=PRICES_ACTION, object_kind=_OBJECT[0], object_id=_OBJECT[1], old=last, new=table
        )
    return True


def register_guard(conn: psycopg.Connection[Any]) -> int:
    """The id of the ``guard`` version in force; its row is written once."""
    row = conn.execute("SELECT value FROM policy_config WHERE key = 'verbatim_guard_k'").fetchone()
    return ensure_version_sync(conn, GUARD_COMPONENT, guard_version_string(K if row is None else int(row[0])))
