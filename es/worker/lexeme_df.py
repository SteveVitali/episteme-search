"""The daily ``lexeme_df`` job (spec Part 05 §5.2.5; Part 03 §3.8.1; REQ-C2-06).

One fenced step rebuilds the table in one transaction: every row deleted, then ``ts_stat`` over a 10% page sample of
``search_text.tsv`` (a full pass over a million rows took 141.5 s, 07_C2 F5). The table only orders the lexical leg's
relaxation (§5.2.4): with an empty table every lexeme counts 0 and the order falls back to the lexeme text, so a failed
or never-run job degrades nothing. This rebuild is one of the two unbounded queries on the search tables, and it serves
no request (Part 03 §3.5.4).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg

    from es.worker.worker import JobContext

__all__ = ["SAMPLE_PERCENT", "lexeme_df", "make_lexeme_df_handler", "rebuild"]

SAMPLE_PERCENT = 10  # §5.2.5: the 10% sample is the default

_DELETE = "DELETE FROM lexeme_df"
# The sample percent is an integer the job passes, never request text; ts_stat takes its query as text.
_INSERT = (
    "INSERT INTO lexeme_df (word, ndoc, built_at) "
    "SELECT word, ndoc, now() FROM ts_stat(format('SELECT tsv FROM search_text TABLESAMPLE SYSTEM (%%s)', %s::integer))"
)


async def rebuild(conn: psycopg.AsyncConnection[Any], sample_percent: int = SAMPLE_PERCENT) -> int:
    """Delete every row, then insert ``ts_stat``'s lexemes over a ``sample_percent`` page sample; returns the rows
    written. The caller's transaction makes the two one change."""
    if not 0 < sample_percent <= 100:
        raise ValueError("the sample is a percentage from 1 to 100")
    await conn.execute(_DELETE)
    cur = await conn.execute(_INSERT, [sample_percent])
    return cur.rowcount


def make_lexeme_df_handler(
    sample_percent: int = SAMPLE_PERCENT,
) -> Callable[[JobContext], Coroutine[Any, Any, None]]:
    """The job's handler (a ``Handler`` of ``es.worker.kinds``) over a ``sample_percent`` sample."""

    async def handler(job: JobContext) -> None:
        async with job.step() as step:
            await rebuild(step.conn, sample_percent)
            await step.finish()

    return handler


lexeme_df = make_lexeme_df_handler()
