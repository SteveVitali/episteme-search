"""The search-speed diagnosis (M4c.7b; spec Part 05 §5.12, Part 10 §10.13; ADR-093): the product's own statements,
rendered from ``es.search.lexical`` and ``es.search.dense``, timed one at a time in read-only psql sessions on es-vm
(R-1's path, ``es.eval.rhoprod``) or on a drill copy, and explained.

Each statement runs alone in ``BEGIN READ ONLY`` between markers and is followed by a pause as long as it took
(``pg_sleep`` of the measured time, which holds no CPU), under the session's statement limit. Query texts and vectors
are bind parameters only (``\\bind``), streamed over the session's stdin: nothing of them is written on the host, and a
cancelled statement logs only its template (``log_parameter_max_length_on_error = 0``). The outputs (tsquery texts,
ids, timings) stay outside git; the committed report holds numbers only (I-9).

Steps, each its own run of sessions (:func:`run_steps`): the first error or cancel ends a session, the runner pauses
as long as the statement limit and resumes after the failed step in a new one, and two failed steps in a row, or the
site read unhealthy, stop the run (R-1's stop rule):

- ``parse``: §5.2.2's ``websearch_to_tsquery`` of every query, once, and the window start.
- ``lexical``: §5.2.3's level-1 statement for every usable query; then ``lexeme_df`` for the free lexemes of those
  that §5.2.4 relaxes, and the relaxed level-2 statement (``relaxed_tsquery`` locally, the product's code).
- ``explain``: ``EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON)`` of chosen statements.
- ``dense``: §5.3.5's scan for given vectors, once by an unnamed statement (a custom plan: the bind value is a
  constant to the planner) and once as psycopg runs it on a pooled connection from its sixth execution on: a named
  prepared statement (``prepare_threshold`` 5), whose plan the server may make generic.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from es.config.search import LexicalSettings
from es.search.dense import scan_sql
from es.search.lexical import LexicalFilters, level_sql, parse_tsquery, relaxed_tsquery

__all__ = [
    "RunRecord",
    "SessionOutput",
    "Step",
    "bind_arg",
    "check_settings",
    "dense_statement",
    "explain_json",
    "level_statement",
    "needs_relaxation",
    "parse_output",
    "plan_summary",
    "positional",
    "relaxed_for",
    "run_steps",
    "script",
]

PAUSE_SHARE = 0.9  # an in-session pause stays under the statement limit; run_steps sleeps the rest after the session
_MARK = "es_speed"  # in every statement of the tool's own, so the role's statement means can leave them out


def positional(sql: str, names: Sequence[str]) -> str:
    """psycopg's named placeholders as psql's ``$n``, numbered in ``names``' order; any other is refused."""
    out = sql
    for n, name in enumerate(names, start=1):
        out = out.replace(f"%({name})s", f"${n}")
    if re.search(r"%\(\w+\)s", out):
        raise ValueError(f"an unbound placeholder is left: {re.findall(r'%[(](\w+)[)]s', out)}")
    return out


def bind_arg(value: str) -> str:
    """One ``\\bind`` argument: psql's single-quoted form (a quote doubled, a backslash escaped). A newline would end
    the backslash command, so it is refused."""
    if "\n" in value or "\r" in value:
        raise ValueError("a bind parameter holds a line break")
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def _uuid_array(ids: Iterable[str]) -> str:
    return "{" + ",".join(ids) + "}"


# ---- the product's statements ------------------------------------------------------------------------------------

_LEVEL_NAMES = {1: ("tq", "lo"), 2: ("tq", "lo", "level1")}
_ANY = datetime(2000, 1, 1, tzinfo=UTC)  # a filter's window start: only which predicates are in use is read here


def level_statement(level: int) -> str:
    """§5.2.3's statement as the product sends it with no request filter (the benchmark's searches): level 1, or
    level 2 with level 1's ids excluded. ``$1`` the tsquery text, ``$2`` the window start, ``$3`` level 1's ids."""
    filters = LexicalFilters(window_start=_ANY)  # only which predicates are in use matters here
    return positional(level_sql(filters, exclude_level1=level == 2), _LEVEL_NAMES[level])


def dense_statement() -> str:
    """§5.3.5's scan with no request filter: ``$1`` the query vector, ``$2`` the space, ``$3`` the window start,
    ``$4`` C."""
    return positional(scan_sql(LexicalFilters(window_start=_ANY)), ("qv", "space", "lo", "c"))


def needs_relaxation(rows: int, parsed_text: str, settings: LexicalSettings) -> bool:
    """§5.2.4's trigger, as ``SqlLexicalRetriever.retrieve`` reads it: fewer level-1 rows than ``relax_min_hits``
    and at least three free lexemes."""
    from es.search.lexical import RELAX_MIN_LEXEMES  # noqa: PLC0415

    parsed = parse_tsquery(parsed_text)
    return rows < settings.relax_min_hits and len(parsed.free) >= RELAX_MIN_LEXEMES


def relaxed_for(parsed_text: str, ndoc: Mapping[str, int], settings: LexicalSettings) -> str | None:
    """Level 2's tsquery, by the product's own ``relaxed_tsquery``."""
    return relaxed_tsquery(parse_tsquery(parsed_text), dict(ndoc), settings)


# ---- the session --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """One timed statement: its tag, text and bind values; ``prelude`` runs inside its transaction first (D-3's
    ``SET LOCAL`` experiments); ``named`` executes a prepared statement of that name instead of ``sql``."""

    tag: str
    sql: str = ""
    params: tuple[str, ...] = ()
    prelude: tuple[str, ...] = ()
    named: str | None = None


_TAG = re.compile(r"[A-Za-z0-9_.:-]+(?: [A-Za-z0-9_.:-]+)*")


def _check_tags(steps: Sequence[Step]) -> None:
    """A tag is a marker line of its own and a key of the output: printable words, unique, never ``end`` or
    ``settings``."""
    tags = [st.tag for st in steps]
    bad = [t for t in tags if not _TAG.fullmatch(t) or t in ("end", "settings")]
    if bad or len(set(tags)) != len(tags):
        raise ValueError(f"step tags must be unique words: {bad or 'a repeated tag'}")


def script(
    steps: Sequence[Step],
    *,
    limit_s: float,
    app: str = "es-speed",
    parse: Mapping[str, str] | None = None,
    parallel: int | None = 0,
    pause: bool = True,
) -> str:
    """One psql session. The settings are read back first (``@@settings``); ``parse`` names statements to prepare
    (``\\parse``) before the steps. Each step: the start time, ``BEGIN READ ONLY``, its prelude, the marked statement,
    ``COMMIT``, then a pause as long as the transaction took, held under the statement limit. The first error or
    cancel ends the session (``ON_ERROR_STOP``): :func:`run_steps` then pauses, applies the stop rule and goes on in a
    new session. ``parallel`` sets ``max_parallel_workers_per_gather`` (0 on es-vm, R-1's value); None keeps the
    role's (a drill copy measuring production's settings). ``pause`` False drops the pauses: a drill copy only."""
    lines = [
        "\\set ON_ERROR_STOP 1", "\\pset format csv", "\\pset tuples_only on", "\\pset footer off",
        "SET default_transaction_read_only = on;",
        *([] if parallel is None else [f"SET max_parallel_workers_per_gather = {int(parallel)};"]),
        f"SET statement_timeout = '{int(limit_s * 1000)}ms';", f"SET application_name = {bind_arg(app)};",
        "\\echo @@settings",
        "SELECT current_user, current_setting('default_transaction_read_only'), "
        f"current_setting('max_parallel_workers_per_gather'), current_setting('statement_timeout') AS {_MARK};",
        "\\echo @@end",
    ]  # fmt: skip
    for name, sql in (parse or {}).items():
        lines += [sql.strip(), f"\\parse {name}"]
    lines.append("\\timing on")
    _check_tags(steps)
    for st in steps:
        lines.append(f"SELECT clock_timestamp() AS {_MARK}_t0 \\gset")
        lines.append(f"\\echo @@{st.tag}")  # before BEGIN: a failing prelude is this step's failure
        lines.append("BEGIN READ ONLY;")
        lines += [f"{p.rstrip(';')};" for p in st.prelude]
        args = "".join(" " + bind_arg(p) for p in st.params)
        if st.named is not None:
            lines.append(f"\\bind_named {st.named}{args} \\g")
        else:
            lines.append(st.sql.strip())
            lines.append(f"\\bind{args} \\g")
        lines += ["\\echo !!status ok", "\\echo @@end", "COMMIT;"]
        if pause:  # a constant of the tool's own and a number: no value reaches this text
            cap = f"{PAUSE_SHARE * limit_s:.1f}"
            lines.append(
                f"SELECT pg_sleep(least(extract(epoch FROM clock_timestamp() - :'{_MARK}_t0'::timestamptz), "  # noqa: S608
                f"{cap})) AS {_MARK};"
            )
    return "\n".join(lines) + "\n"


@dataclass
class SessionOutput:
    settings: list[str] = field(default_factory=list)
    rows: dict[str, list[list[str]]] = field(default_factory=dict)  # tag -> CSV rows
    ms: dict[str, float] = field(default_factory=dict)  # tag -> the statement's time (psql's \timing)
    failed: dict[str, str] = field(default_factory=dict)  # the tag the session stopped in (an error or a cancel)


_TIME = re.compile(r"^Time: ([0-9.]+) ms")


def parse_output(stdout: str) -> SessionOutput:
    """The markers, rows, status and ``Time:`` lines of :func:`script`'s output. A cell may span lines (an EXPLAIN's
    JSON). A statement whose marker never closes is the one the session stopped in: failed, with no time."""
    out = SessionOutput()
    tag: str | None = None
    pending: list[str] = []
    for line in stdout.splitlines():
        if line.startswith("@@"):
            name = line[2:].strip()
            if name == "end" and tag is not None:
                rows = list(csv.reader("\n".join(pending).splitlines(keepends=True))) if pending else []
                if tag == "settings":
                    out.settings = rows[0] if rows else []
                else:
                    out.rows[tag] = rows
                tag, pending = None, []
            elif name != "end":
                tag, pending = name, []
            continue
        if line.startswith("!!status"):  # the statement ended well (an error stops the session before this line)
            continue
        if line.startswith(("ERROR:", "STATEMENT:", "DETAIL:", "HINT:", "LINE ")):
            continue  # stderr merged in
        timed = _TIME.match(line)
        if timed:
            if tag is not None and tag != "settings":
                out.ms[tag] = float(timed.group(1))
            continue
        if tag is not None:
            pending.append(line)
    if tag is not None and tag != "settings":  # the session stopped inside this statement: an error or a cancel
        out.failed[tag] = "stopped"
        out.ms.pop(tag, None)
    return out


_UNIT_MS = {"ms": 1, "s": 1000, "min": 60_000, "h": 3_600_000}


def _setting_ms(text: str) -> float | None:
    """A time setting as PostgreSQL prints it (``30s``, ``1min``, ``500ms``), in milliseconds."""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ms|s|min|h)", text.strip())
    return float(found.group(1)) * _UNIT_MS[found.group(2)] if found else None


def check_settings(settings: Sequence[str], parallel: int | None = 0, limit_s: float | None = None) -> None:
    """Every session reads its settings back: one that is not read only, whose parallel workers are not the asked
    value, or whose statement limit is not ``limit_s``, is refused."""
    if (
        len(settings) < 4
        or settings[1] != "on"
        or (parallel is not None and settings[2] != str(parallel))
        or (limit_s is not None and _setting_ms(settings[3]) != int(limit_s * 1000))
    ):
        raise SystemExit(
            f"speed: the session is not read only with {parallel} parallel workers and a {limit_s} s limit ({settings})"
        )


def explain_json(rows: Sequence[Sequence[str]]) -> Any:
    """The one JSON cell of an ``EXPLAIN (FORMAT JSON)``."""
    return json.loads(rows[0][0]) if rows and rows[0] else None


def plan_summary(plan: Any) -> dict[str, Any]:
    """An EXPLAIN's headline numbers: execution time, the top node's shared buffers, and every node type with its
    actual time and rows, in plan order (no query text: node names and numbers only)."""
    top = plan[0]
    nodes: list[dict[str, Any]] = []

    def walk(node: Mapping[str, Any], depth: int) -> None:
        nodes.append({
            "depth": depth, "node": node.get("Node Type"), "index": node.get("Index Name"),
            "relation": node.get("Relation Name"), "ms": node.get("Actual Total Time"),
            "rows": node.get("Actual Rows"), "loops": node.get("Actual Loops"),
            "hit": node.get("Shared Hit Blocks"), "read": node.get("Shared Read Blocks"),
            "lossy": node.get("Lossy Heap Blocks"), "exact": node.get("Exact Heap Blocks"),
        })  # fmt: skip
        for child in node.get("Plans", []):
            walk(child, depth + 1)

    walk(top["Plan"], 0)
    return {
        "execution_ms": top.get("Execution Time"),
        "planning_ms": top.get("Planning Time"),
        "hit": top["Plan"].get("Shared Hit Blocks"),
        "read": top["Plan"].get("Shared Read Blocks"),
        "nodes": nodes,
    }


# ---- the runner and its stop rule ------------------------------------------------------------------------------


@dataclass
class RunRecord:
    """What :func:`run_steps` did: every session's steps and time, every failed step, and why it stopped."""

    sessions: list[dict[str, Any]] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    stop: str = "done"


def run_steps(
    steps: Sequence[Step],
    session: Callable[[str], str],
    *,
    limit_s: float,
    sleep: Callable[[float], None],
    healthy: Callable[[], bool],
    parse: Mapping[str, str] | None = None,
    app: str = "es-speed",
    parallel: int | None = 0,
    pause: bool = True,
) -> tuple[SessionOutput, RunRecord]:
    """Every step, one session after another (``session`` runs a script and returns its output). A failed step ends
    its session; the runner then sleeps ``limit_s`` (the pause after a statement that may have run that long) and
    resumes after it in a new session. After a session it also sleeps what its in-session pauses left short of each
    statement's time (they are held under the limit), so every statement is followed by a pause as long as it took.
    It stops, reporting what it has, when two steps in a row fail, or when the site reads unhealthy before a session.
    That is the part of R-1's stop rule (``es_eval.rhoprod``) this runner applies; ``healthy`` is where a caller adds
    the rest (the role's statement means, the run's cap)."""
    merged, record = SessionOutput(), RunRecord()
    position, failed_in_a_row = 0, 0
    while position < len(steps):
        if not healthy():
            record.stop = "unhealthy"
            break
        batch = steps[position:]
        text = script(batch, limit_s=limit_s, app=app, parse=parse, parallel=parallel, pause=pause)
        out = parse_output(session(text))
        check_settings(out.settings, parallel, limit_s)
        merged.rows.update(out.rows)
        merged.ms.update(out.ms)
        merged.settings = out.settings
        done = [st.tag for st in batch if st.tag in out.ms]
        record.sessions.append({"from": batch[0].tag, "timed": len(done), "failed": list(out.failed)})
        if pause:
            short = sum(max(0.0, out.ms[t] / 1000 - PAUSE_SHARE * limit_s) for t in done)
            if short > 0:
                sleep(short)
        if not out.failed:
            if len(done) < len(batch):
                record.stop = f"incomplete after {done[-1] if done else batch[0].tag}"
                break
            position = len(steps)
            break
        tag = next(iter(out.failed))
        merged.failed[tag] = out.failed[tag]
        record.failed.append(tag)
        index = next(i for i, st in enumerate(batch) if st.tag == tag)
        failed_in_a_row = failed_in_a_row + 1 if index == 0 else 1
        position += index + 1
        if failed_in_a_row >= 2:
            record.stop = f"two failed in a row ({', '.join(record.failed[-2:])})"
            break
        if pause and position < len(steps):
            sleep(limit_s)
    return merged, record
