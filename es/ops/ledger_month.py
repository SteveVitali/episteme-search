"""``python -m es.ops.ledger_month [YYYY-MM]``: one UTC month of the spend ledger, for RB-7's monthly reconciliation and
cost review and RB-4's check after a restore (spec Part 06 §6.13 "Reconciliation", REQ-C4-29; Part 10 §10.5 "Monthly
cost review", REQ-D2-11; Part 09 §9.13; M4c.6, ADR-080).

It prints, per provider and route, the settled calls of the month and their settled amount in USD, then each
provider's total, and the month rows of ``spend_budgets`` (cap and committed). A call is the month's by its
``created_at`` in UTC, as ``es.llm.spend`` charges it to that month's rows (§3.9.2), so the totals and the budget rows
beside them agree; a call settled across the turn stays in the month it reserved in. The ledger's ``claude`` total is
the ``anthropic`` line, which RB-7 compares with the Anthropic workspace's Console spend; the ``voyage`` line is
compared with the Voyage dashboard after evaluation spend is set apart (Part 09 §9.2). A month defaults to the last
closed one.

It runs where ``es-admin`` runs, in the ``api`` container as ``es_api`` (ADR-075 decision 6's pattern), in one
REPEATABLE READ READ ONLY transaction, and writes nothing. Amounts and counts only: no account, key, request or
document id (I-1, I-9).
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg

from es.clock import SYSTEM_CLOCK
from es.config.secrets import SecretFiles, database_conninfo
from es.config.settings import Settings

__all__ = ["LedgerLine", "LedgerMonth", "last_closed_month", "main", "parse_month", "read_month", "render"]

_MONTH = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")
_MICRO = Decimal(1_000_000)

_LINES = """
SELECT provider::text, feature::text, count(*), coalesce(sum(settled_micro_usd), 0)
FROM spend_calls
WHERE date_trunc('month', created_at AT TIME ZONE 'UTC')::date = %(start)s::date AND settled_micro_usd IS NOT NULL
GROUP BY provider, feature ORDER BY provider, feature
"""
_BUDGETS = """
SELECT budget, cap_micro_usd, committed_micro_usd FROM spend_budgets
WHERE period_start = %(start)s::date AND budget IN ('llm_month', 'voyage_month', 'variable_month') ORDER BY budget
"""


@dataclass(frozen=True)
class LedgerLine:
    provider: str
    route: str
    calls: int
    settled_micro_usd: int


@dataclass(frozen=True)
class LedgerMonth:
    month: date  # the first of the month
    lines: tuple[LedgerLine, ...]
    budgets: tuple[tuple[str, int, int], ...]  # (budget, cap, committed), micro-USD

    def total(self, provider: str) -> int:
        return sum(line.settled_micro_usd for line in self.lines if line.provider == provider)


def parse_month(text: str) -> date:
    match = _MONTH.fullmatch(text)
    if match is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not a month (YYYY-MM)")
    return date(int(match[1]), int(match[2]), 1)


def last_closed_month(today: date) -> date:
    first = today.replace(day=1)
    return date(first.year - 1, 12, 1) if first.month == 1 else date(first.year, first.month - 1, 1)


async def read_month(conn: Any, month: date) -> LedgerMonth:
    """The month's settled calls and its budget rows, read in one snapshot."""
    params = {"start": month}
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        lines = tuple(LedgerLine(*row) for row in await (await conn.execute(_LINES, params)).fetchall())
        budgets = tuple((r[0], int(r[1]), int(r[2])) for r in await (await conn.execute(_BUDGETS, params)).fetchall())
    return LedgerMonth(month, lines, budgets)


def _usd(micro: int) -> str:
    return f"{Decimal(micro) / _MICRO:.2f}"


def render(ledger: LedgerMonth) -> str:
    month = f"{ledger.month:%Y-%m}"
    out = [f"ledger {month}: {line.provider} {line.route} calls={line.calls} settled_usd={_usd(line.settled_micro_usd)}"
           for line in ledger.lines]  # fmt: skip
    out += [f"ledger {month}: {p} total settled_usd={_usd(ledger.total(p))}" for p in ("anthropic", "voyage")]
    out += [f"ledger {month}: {b} cap_usd={_usd(cap)} committed_usd={_usd(c)}" for b, cap, c in ledger.budgets]
    return "\n".join(out) + "\n"


async def _run(conninfo: str, month: date) -> str:
    async with await psycopg.AsyncConnection.connect(conninfo, application_name="es-ledger-month") as conn:
        return render(await read_month(conn, month))


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - the operator's entry; tests call the above
    parser = argparse.ArgumentParser(prog="python -m es.ops.ledger_month", description="one month of the spend ledger")
    parser.add_argument("month", nargs="?", type=parse_month, help="YYYY-MM (default: the last closed month)")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    conninfo = database_conninfo(settings, SecretFiles.from_settings(settings))
    month = args.month or last_closed_month(SYSTEM_CLOCK.now().date())
    sys.stdout.write(asyncio.run(_run(conninfo, month)))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
