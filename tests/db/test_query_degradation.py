"""Step 2 and 3 of the request path on Postgres (M1.5 AC-4, AC-8; REQ-C2-24, REQ-A3-24, REQ-B1-22, REQ-C2-19; spec
Part 05 §5.1.3, §5.1.4, §5.11.3).

``prepare`` reads the active space, the opt-out date and the budget rows as the API role; the encoder then degrades to
``lexical`` (``retrieval-degraded``) on every first-line fault of §5.11.3, and a preparation the database cannot answer
is the 503 of "no mode possible". A query's text is never persisted: a canary query leaves no trace in any column.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from es.clock import FakeClock
from es.config.prices import load_prices
from es.search.budget import BudgetConfig, SpendLedger
from es.search.query_embedding import (
    Degraded,
    QueryEmbedder,
    Reason,
    RetrievalUnavailableError,
    check_space,
    prepare,
    served_mode,
)
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run
from tests.support.xact import NoOpenTransaction

type Conn = psycopg.Connection[Any]

CONFIG = BudgetConfig.from_quotas()
NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)  # synthetic: the budget periods of the reading
CANARY = "zqxcanary harbor ferry 7781"


def as_api(dsn: str) -> str:
    return make_conninfo(dsn, user="es_api")


def embed(
    db: Database, fake: FakeVoyage, q: str = "harbor ferry", mode: str = "hybrid", encoder: QueryEmbedder | None = None
) -> Any:
    encoder = encoder or QueryEmbedder(lambda: fake, clock=FakeClock(NOW))

    async def body() -> Any:
        async with await connect(as_api(db.dsn)) as conn:
            prep = await prepare(conn, CONFIG, FakeClock(NOW))
        return await encoder.for_mode(mode, q, prep)  # type: ignore[arg-type]

    return run(body())


def test_the_preparation_reads_the_space_the_opt_out_and_the_budget_as_the_api_role(db: Database) -> None:
    async def body() -> Any:
        async with await connect(as_api(db.dsn)) as conn:
            return await prepare(conn, CONFIG, FakeClock(NOW))

    unset = run(body())
    assert unset.space_id == 1 and unset.opt_out_at is None
    run(record_opt_out(db.dsn))
    recorded = run(body())
    assert recorded.opt_out_at == datetime(2026, 1, 1, tzinfo=UTC) and recorded.budget.room() > 0


def test_opt_out_unset_degrades_with_no_call(db: Database) -> None:
    fake = FakeVoyage()
    out = embed(db, fake)
    assert out.degraded == Degraded("opt_out") and fake.calls == [] and served_mode("hybrid", out) == "lexical"


def test_a_recorded_opt_out_embeds_with_no_transaction_open(db: Database) -> None:
    fake = FakeVoyage()
    fake.before_call = probe = NoOpenTransaction(db.dsn)
    run(record_opt_out(db.dsn))
    out = embed(db, fake)
    assert out.vector is not None and probe.calls == 1 and probe.violations == []


@pytest.mark.parametrize(("fault", "reason"), [("timeout", "deadline"), ("5xx", "error"), ("429", "rate_limited")])
def test_a_vendor_fault_serves_lexical_with_retrieval_degraded(db: Database, fault: str, reason: str) -> None:
    fake = FakeVoyage()
    fake.fail_next(fault)
    run(record_opt_out(db.dsn))
    out = embed(db, fake)
    assert out.degraded == Degraded(cast("Reason", reason))
    assert served_mode("semantic", out) == "lexical"
    assert (out.degraded.code, out.degraded.details) == ("retrieval-degraded", {"served": "lexical"})
    assert len(fake.calls_to("embed")) == 1


def test_an_exhausted_budget_serves_lexical_with_no_call(db: Database) -> None:
    fake = FakeVoyage()
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) "
            "VALUES ('voyage_month', %s, 11000000, 11000000 - 1999)",
            [NOW.date().replace(day=1)],
        )
    out = embed(db, fake)
    assert out.degraded == Degraded("budget") and fake.calls == []


def test_a_space_change_degrades_before_and_after_the_call(db: Database) -> None:
    """The active space read in step 2 is not the encoder's: no call. One that changes by the snapshot (step 4): the
    vector is not used (O1)."""
    run(record_opt_out(db.dsn))
    fake = FakeVoyage()
    out = embed(db, fake)
    assert out.vector is not None
    with db.connect() as conn, conn.transaction():
        conn.execute("UPDATE embedding_spaces SET status = 'retired', retired_at = now() WHERE space_id = 1")
        conn.execute(
            "INSERT INTO embedding_spaces (space_id, provider, model, dimension, output_dtype, input_template_version,"
            " digest, status, activated_at) VALUES (2, 'voyage', 'next', 1024, 'float', 'v2', '\\x02', 'active', now())"
        )
        snapshot_space = conn.execute("SELECT space_id FROM embedding_spaces WHERE status = 'active'").fetchone()
    assert snapshot_space is not None
    assert check_space(out, cast("int", snapshot_space[0])).degraded == Degraded("space_changed")
    again = embed(db, fake, "river ferry")
    assert again.degraded == Degraded("space_changed") and len(fake.calls_to("embed")) == 1


def test_lexical_mode_reads_nothing_and_calls_nothing(db: Database) -> None:
    fake = FakeVoyage()
    run(record_opt_out(db.dsn))
    assert embed(db, fake, mode="lexical") is None and fake.calls == []


def test_a_preparation_the_database_cannot_answer_is_503(db: Database) -> None:
    """No mode possible (§5.11.3): the database fails at step 2."""

    async def broken() -> None:
        conn = await connect(as_api(db.dsn))
        async with conn:
            pid = (await (await conn.execute("SELECT pg_backend_pid()")).fetchone())[0]  # type: ignore[index]
            with db.connect() as admin:
                admin.execute("SELECT pg_terminate_backend(%s)", [pid])
            await prepare(conn, CONFIG, FakeClock(NOW))

    with pytest.raises(RetrievalUnavailableError) as raised:
        run(broken())
    problem = raised.value.problem()
    assert (problem.spec.slug, problem.status) == ("service-unavailable", 503)


# ---- AC-4: query text is never persisted (REQ-C2-24) --------------------------------------------------------------

_TEXTUAL = """
SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c
  JOIN information_schema.tables t USING (table_schema, table_name)
 WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
   AND c.data_type IN ('text', 'character varying', 'jsonb', 'json', 'ARRAY', 'tsvector', 'tsquery', 'bytea')
"""
# The only columns that hold a query are a monitor's own definition (Part 07: the saved query it evaluates).
_QUERY_COLUMNS = {("monitors", "q"), ("monitors", "query_tsq")}


def test_no_column_holds_a_search_query_and_a_canary_query_leaves_no_trace(db: Database) -> None:
    fake = FakeVoyage()
    encoder = QueryEmbedder(lambda: fake, clock=FakeClock(NOW))
    run(record_opt_out(db.dsn))
    out = embed(db, fake, CANARY, encoder=encoder)
    assert out.vector is not None

    @asynccontextmanager
    async def api() -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        async with await connect(as_api(db.dsn)) as conn:
            yield conn

    async def meter() -> None:
        ledger = SpendLedger(CONFIG, load_prices())
        assert await ledger.record(api, out.calls)
        await ledger.aclose()

    run(meter())
    hit = embed(db, fake, f"  {CANARY.replace(' ', '   ')} ", encoder=encoder)  # the same normalized query
    assert hit.cache_hit and hit.calls == () and len(fake.calls_to("embed")) == 1  # a hit makes no call
    with db.connect() as conn:
        columns = [(str(t), str(c), str(k)) for t, c, k in conn.execute(_TEXTUAL).fetchall()]
        named = {(t, c) for t, c, _ in columns if c in {"q", "query", "query_text", "normalized_query"} or "query" in c}
        assert named <= _QUERY_COLUMNS | {("monitors", "query_space_id")}
        assert conn.execute("SELECT count(*) FROM spend_calls WHERE feature = 'embed_query'").fetchone() == (1,)
        found = []
        for table, column, _ in columns:
            row = conn.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE position(%s IN {}::text) > 0").format(
                    sql.Identifier(table), sql.Identifier(column)
                ),
                ["zqxcanary"],
            ).fetchone()
            if row and row[0]:
                found.append((table, column))
        assert found == []
