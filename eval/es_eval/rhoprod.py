"""rho on the production corpus (spec Part 05 §5.3.5, REQ-C2-09; Part 10 §10.9's rho row, REQ-D3-14's late clause;
Part 11 §11.9 GATE-G3 row 5, §11.11.1 "Rescoring"; M4c.7a, ADR-092).

``es-eval rho-prod`` measures rho at the shipped C on production's corpus with S1's grades carried over by ``url_key``,
in three steps:

- ``prepare`` (the build machine): GS-T's and GS-K's dev and test items (never the reserve, §10.7), their query texts
  built as M1.9 built them (GS-T from the golden file; GS-K from S1 by ``gaterun.known_item_queries``), and each vector
  from M1.9's query-vector cache only: a miss refuses, no Voyage call is made. It writes the vectors, S1's space digest
  and the relevant documents' ``url_key_hash`` values to a 0600 file outside git. No text leaves the build machine.
- ``run`` (R-1, read only): psql on es-vm as ``es_api`` over the operator's IAP SSH. Per batch of queries, one session
  runs the shipped leg, rendered from ``es.search.dense`` (``scan_sql``), once per query; a second runs the exact float
  scan for the whole batch in one pass over ``doc_embeddings`` (:func:`exact_statement`: ``searchruns._EXACT``'s
  predicates, each query's candidates bounded by the distance of its shipped 200th row, which no document of its exact
  top 200 can exceed, so the result is ``_EXACT``'s). Both carry the space, ``listable`` and the window; vectors are
  bind parameters (``\\bind``). R-1's bounds (the contract, ADR-092): one statement at a time on one core, every one in
  ``BEGIN READ ONLY``; the limit from three calibration passes capped at 60 s (four times the slowest); a pause after
  each pass as long as the pass; a 3-hour cap; a stop on ``/healthz``, two cancels in a row, or the role's new
  statements' mean time doubling. The ranked ``url_key`` lists stay outside git (I-6).
- ``rescore`` (the build machine): ``searchgates.rho_values`` and ``metrics.rho`` as M1.9 scored S1 (GS-T by the gate's
  labels on the condensed list, GS-K by its known items on the served list), the carry-over coverage and the labelled
  fallback, into ``eval/reports/rho-prod-<date>.json`` and ``.md``. It reproduces the figures from the recorded lists.

The lists are the two legs' own rows (the statement's 200), not the pipeline's collapsed list M1.9 scored on S1: rho
is the candidate stage's property, and both legs are read the same way (ADR-092).
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from es.clock import Clock
from es.ids import url_key_hash
from es.search.dense import scan_sql
from es.search.lexical import LIST_LENGTH, LexicalFilters
from es.search.query_embedding import normalize_query
from es.vendors.voyage import DIMENSION, INPUT_TYPE_QUERY, MODEL
from es_eval import golden, metrics, pools, searchgates, searchruns
from es_eval.variants import embed_key

__all__ = [
    "COVERAGE_BAR",
    "Batch",
    "CacheMissError",
    "Refused",
    "exact_statement",
    "found_statement",
    "lists_from_rows",
    "parse_session",
    "positional",
    "score",
    "session_script",
    "shipped_statement",
    "window_end",
]

COVERAGE_BAR = 0.90  # the planner's: below it in either set, the covered-queries figure is reported (ADR-092)
SPLITS = ("dev", "test")  # never the reserve (§10.7): it stays unread until R6
CALIBRATION_PASSES = 3
CALIBRATION_CAP_S = 60.0
LIMIT_FACTOR = 4
CAP_S = 3 * 3600.0
READ_EVERY_S = 600.0
MEAN_FACTOR = 2.0
MIN_CALLS = 20
HEALTH_S = 1.0
MARK = "es_rho"  # in every statement R-1 sends, so the stop rule leaves R-1's own statements out
_EPS = 1e-9  # the shipped row's cosine is 1 - distance in float8: the bound is widened by an ulp's worth


class Refused(SystemExit):
    """A precondition of the measurement does not hold: nothing further runs."""


class CacheMissError(Refused):
    """A query vector is not in M1.9's cache: the step stops and asks (no Voyage call, ever)."""


def window_end(first_day: date, days: int) -> date:
    """The day S1's first day leaves production's window: after it the carry-over is no longer S1's corpus."""
    return first_day + timedelta(days=days)


def refuse_after_window(today: date, first_day: date, days: int) -> None:
    end = window_end(first_day, days)
    if today >= end:
        raise Refused(f"rho-prod: S1's first day {first_day} left production's window on {end}; the carry-over is void")


# ---- statements ---------------------------------------------------------------------------------------------------


def positional(sql: str, names: Sequence[str]) -> str:
    """psycopg's named placeholders as the ``$n`` of psql's ``\\bind``, in ``names``' order; any other is refused."""
    out = sql
    for n, name in enumerate(names, start=1):
        out = out.replace(f"%({name})s", f"${n}")
    if re.search(r"%\(\w+\)s", out):
        raise ValueError(f"an unbound placeholder is left: {re.findall(r'%[(](\w+)[)]s', out)}")
    return out


def _filters(lo: datetime, hi: datetime) -> LexicalFilters:
    return LexicalFilters(window_start=lo, published_before=hi)


_SHIPPED_NAMES = ("qv", "space", "lo", "hi", "c")


def shipped_statement(qi: int, lo: datetime, hi: datetime) -> tuple[str, str]:
    """The shipped leg (``es.search.dense.scan_sql`` rendered for the window ``[lo, hi)``), numbered in its own order
    and mapped to ``url_key`` through ``listable_documents`` (a row that has just left the view's window keeps its rank
    as ``id:<document_id>``, which no grade names). ``$1`` to ``$5`` are the vector, the space, lo, hi and C. Returns
    (the statement, the shipped text it wraps)."""
    inner = scan_sql(_filters(lo, hi))
    wrapped = (
        f"SELECT {int(qi)} AS qi, x.rk, x.document_id, coalesce(d.url_key, 'id:' || x.document_id), x.cos\n"  # noqa: S608
        f"FROM (SELECT row_number() OVER () AS rk, {MARK}.* FROM ({inner}) {MARK}) x\n"
        "LEFT JOIN listable_documents d USING (document_id)"
    )
    return positional(wrapped, _SHIPPED_NAMES), inner


def exact_where(lo: datetime, hi: datetime) -> str:
    """``searchruns._EXACT``'s WHERE rendered for the window, taken from the statement so the filters are its own."""
    f = _filters(lo, hi)
    rendered = searchruns._EXACT.format(predicates=searchruns._qualified(f), length=LIST_LENGTH)
    found = re.search(r"^WHERE (.*)$", rendered, flags=re.MULTILINE)
    if found is None:
        raise ValueError("searchruns._EXACT has no WHERE line")
    return found.group(1)


_EXACT_NAMES = ("qi", "qv", "t", "space", "lo", "hi")


def exact_statement(lo: datetime, hi: datetime) -> str:
    """The exact float scan of a batch in one pass: ``_EXACT``'s predicates; per query, every document within the
    bound ``t`` (its shipped 200th row's distance, or infinity), ordered by cosine distance then ``document_id``, the
    first ``LIST_LENGTH``. ``$1`` query numbers, ``$2`` vectors, ``$3`` bounds, ``$4`` to ``$6`` space, lo, hi."""
    where = exact_where(lo, hi).replace("%(qv)s", "q.v")
    sql = f"""
WITH {MARK}_q AS MATERIALIZED (
  SELECT * FROM unnest(%(qi)s::int[], %(qv)s::halfvec(1024)[], %(t)s::float8[]) AS q(qi, v, t))
SELECT y.qi, y.rk, y.document_id, coalesce(d.url_key, 'id:' || y.document_id), y.cos
FROM (SELECT x.qi, s.document_id, 1 - x.dist AS cos,
             row_number() OVER (PARTITION BY x.qi ORDER BY x.dist, s.document_id) AS rk
      FROM search_docs s JOIN doc_embeddings e USING (document_id)
      CROSS JOIN LATERAL (SELECT q.qi, e.emb <=> q.v AS dist FROM {MARK}_q q WHERE (e.emb <=> q.v) <= q.t) x
      WHERE {where}) y
LEFT JOIN listable_documents d USING (document_id)
WHERE y.rk <= {LIST_LENGTH}"""  # noqa: S608 -- constant fragments and _EXACT's own predicates; values are binds
    return positional(sql, _EXACT_NAMES)


def found_statement(lo: datetime, hi: datetime) -> str:
    """Which of the given ``url_key_hash`` values (hex) is a document of the measured corpus: the legs' own predicates,
    so coverage counts only what either leg could return. ``$1`` the hashes, ``$2`` to ``$4`` space, lo, hi."""
    where = exact_where(lo, hi)
    sql = f"""
SELECT {MARK}.h FROM unnest(%(h)s::text[]) AS {MARK}(h)
WHERE EXISTS (SELECT 1 FROM listable_documents d JOIN search_docs s USING (document_id)
              WHERE d.url_key_hash = decode({MARK}.h, 'hex') AND {where})"""  # noqa: S608 -- as above
    return positional(sql, ("h", "space", "lo", "hi"))


def statement_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def halfvec_literal(vector: Sequence[float]) -> str:
    """The vector as the product sends it: float16, then a ``halfvec`` literal (``QueryVector.literal``)."""
    v = np.asarray(vector, dtype=np.float16)
    if v.shape != (DIMENSION,):
        raise ValueError(f"a query vector has {v.shape[0]} dimensions, not {DIMENSION}")
    return "[" + ",".join(repr(float(x)) for x in v) + "]"


def _array(items: Iterable[str]) -> str:
    return "{" + ",".join(f'"{i}"' for i in items) + "}"


# ---- the psql session ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Statement:
    tag: str  # "s <qi>", "e <batch>", "f", "state"
    sql: str
    params: tuple[str, ...] = ()


def _quote(param: str) -> str:
    if "'" in param or "\\" in param:
        raise ValueError("a bind parameter holds a quote or a backslash")
    return f"'{param}'"


def session_script(statements: Sequence[Statement], limit_s: float) -> str:
    """One psql session: the session's settings (read only, no parallel workers, the statement limit, R-1's
    application name), read back; then each statement alone in ``BEGIN READ ONLY``, between markers, timed. psql stops
    at the first error (``ON_ERROR_STOP``), so a cancelled statement ends the session."""
    lines = [
        "\\set ON_ERROR_STOP 1", "\\pset format csv", "\\pset tuples_only on", "\\pset footer off",
        "SET default_transaction_read_only = on;", "SET max_parallel_workers_per_gather = 0;",
        f"SET statement_timeout = '{int(limit_s * 1000)}ms';", "SET application_name = 'es-rho';",
        "\\echo @@settings",
        f"SELECT current_user, current_setting('default_transaction_read_only'), "
        f"current_setting('max_parallel_workers_per_gather'), current_setting('statement_timeout') AS {MARK};",
        "\\echo @@end", "\\timing on",
    ]  # fmt: skip
    for st in statements:
        lines += ["BEGIN READ ONLY;", f"\\echo @@{st.tag}", st.sql.strip()]
        lines.append(("\\bind " + " ".join(_quote(p) for p in st.params) + " \\g") if st.params else "\\g")
        lines += ["\\echo @@end", "COMMIT;"]
    return "\n".join(lines) + "\n"


@dataclass
class Output:
    settings: list[str] = field(default_factory=list)
    rows: dict[str, list[list[str]]] = field(default_factory=dict)  # tag -> CSV rows
    ms: dict[str, float] = field(default_factory=dict)  # tag -> the statement's time
    unfinished: str | None = None  # the tag a cancel or an error ended


_TIME = re.compile(r"^Time: ([0-9.]+) ms")


def parse_session(stdout: str) -> Output:
    """The markers, rows and ``Time:`` lines of :func:`session_script`'s output."""
    import csv  # noqa: PLC0415

    out = Output()
    tag: str | None = None
    pending: list[str] = []
    for line in stdout.splitlines():
        if line.startswith("@@"):
            name = line[2:].strip()
            if name == "end" and tag is not None:
                rows = list(csv.reader(pending))
                if tag == "settings":
                    out.settings = rows[0] if rows else []
                else:
                    out.rows[tag] = rows
                tag, pending = None, []
            elif name != "end":
                tag, pending = name, []
            continue
        timed = _TIME.match(line)
        if timed:
            if tag is not None and tag != "settings":
                out.ms[tag] = float(timed.group(1))
            continue
        if tag is not None and line.strip():
            pending.append(line)
    out.unfinished = tag
    return out


def check_settings(settings: Sequence[str], limit_s: float) -> None:
    """Every session reads its own settings back before its first statement; anything else refuses the session."""
    want = ["es_api", "on", "0"]
    if list(settings[:3]) != want:
        raise Refused(f"rho-prod: the session is not R-1's ({settings[:3]} != {want})")


def lists_from_rows(rows: Iterable[Sequence[str]]) -> dict[int, list[str]]:
    """(qi, rank, document_id, url_key, cosine) rows as each query's ``url_key`` list in rank order; the ranks must be
    1..n and the cosines non-increasing (the statement's own order)."""
    by_q: dict[int, list[tuple[int, str, float]]] = {}
    for q, rk, _doc, key, cos in rows:
        by_q.setdefault(int(q), []).append((int(rk), key, float(cos)))
    out: dict[int, list[str]] = {}
    for qi, got in by_q.items():
        got.sort()
        if [r for r, _k, _c in got] != list(range(1, len(got) + 1)):
            raise ValueError(f"query {qi}: ranks are not 1..{len(got)}")
        if any(b[2] > a[2] + _EPS for a, b in itertools.pairwise(got)):
            raise ValueError(f"query {qi}: the rows are not in cosine order")
        out[qi] = [k for _r, k, _c in got]
    return out


def bound(rows: Sequence[Sequence[str]]) -> float | None:
    """A query's exact-scan bound from its shipped rows: the 200th row's distance, or None (no bound) below 200."""
    if len(rows) < LIST_LENGTH:
        return None
    return 1.0 - min(float(r[4]) for r in rows) + _EPS


# ---- R-1 ----------------------------------------------------------------------------------------------------------

# The dry run's estimate, from es-vm's first R-1 (2027-01-01T00:27Z, 532 queries in 1,238 s; M4c.7a's run ledger): a
# shipped statement, an exact pass's time for each query it holds, and one SSH session's set-up. Every pass is
# followed by an equal pause.
EST_SHIPPED_S = 0.3
EST_EXACT_PER_QUERY_S = 0.5
EST_SESSION_S = 5.0


def expected_s(n: int, size: int) -> float:
    """The dry run's expected wall time of R-1 over ``n`` queries in batches of ``size``, pauses included."""
    per_batch = [(EST_SHIPPED_S + EST_EXACT_PER_QUERY_S) * len(b.queries) + 2 * EST_SESSION_S for b in batches(n, size)]
    return 2 * sum(per_batch)


REMOTE_PSQL = (
    "C='sudo docker compose --project-directory /opt/es/current --file /opt/es/current/compose.prod.yaml "
    '--env-file /opt/es/current/release.env\'; test -f /etc/es/host.env && C="$C --env-file /etc/es/host.env"; '
    "$C exec -T -e PGAPPNAME=es-rho -e PGOPTIONS='-c default_transaction_read_only=on "
    "-c max_parallel_workers_per_gather=0 -c statement_timeout=60s' db psql -X -q -w -d es -U es_api"
)  # the runbook's `compose exec` (RB README § Conventions); es_api by the db container's local connection, no secret


@dataclass(frozen=True)
class Batch:
    number: int
    queries: tuple[int, ...]


def batches(n: int, size: int) -> list[Batch]:
    return [Batch(k, tuple(range(s, min(s + size, n)))) for k, s in enumerate(range(0, n, size))]


@dataclass
class Host:
    """How R-1 reaches es-vm: ``ssh`` is the operator's prefix (it ends with ``--command``; empty runs locally) and
    ``psql`` the command it runs there; ``health_url`` is ``/healthz`` by the public name."""

    ssh: str
    psql: str
    health_url: str
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    fetch: Callable[[str], tuple[int, float, dict[str, Any]]] | None = None

    def _argv(self, remote: str) -> list[str]:
        return [*shlex.split(self.ssh), remote] if self.ssh else ["bash", "-c", remote]

    def session(self, script: str, timeout_s: float) -> tuple[Output, float, str]:
        started = time.monotonic()
        done = self.run(self._argv(self.psql), input=script, capture_output=True, text=True, timeout=timeout_s,
                        check=False)  # fmt: skip
        err = "\n".join(line for line in done.stderr.splitlines() if "ERROR" in line or "FATAL" in line)
        return parse_session(done.stdout), time.monotonic() - started, err

    def uptime(self) -> str:
        done = self.run(self._argv("uptime"), capture_output=True, text=True, timeout=120, check=False)
        return " ".join(done.stdout.split())

    def health(self) -> tuple[int, float, dict[str, Any]]:
        if self.fetch is not None:
            return self.fetch(self.health_url)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(self.health_url, timeout=5) as r:  # noqa: S310 -- the public https name
                body = json.loads(r.read().decode("utf-8"))
                status = r.status
        except Exception:
            return 0, time.monotonic() - started, {}
        return status, time.monotonic() - started, {"reads": body.get("status"), "release": body.get("release")}


_STATE = f"""
SELECT (SELECT seq FROM ingest_clock) AS watermark, now() AS at, now() - (SELECT search_window()) AS lo,
       (extract(epoch FROM (SELECT search_window())) / 86400)::int AS span_days,
       (SELECT encode(digest, 'hex') FROM embedding_spaces WHERE status = 'active') AS digest,
       (SELECT space_id FROM embedding_spaces WHERE status = 'active') AS space,
       (SELECT coalesce(sum(heap_blks_hit), 0) || '/' || coalesce(sum(heap_blks_hit + heap_blks_read), 0)
          FROM pg_statio_user_tables WHERE relname = 'search_docs') AS search_docs_hits,
       (SELECT coalesce(sum(heap_blks_hit), 0) || '/' || coalesce(sum(heap_blks_hit + heap_blks_read), 0)
          FROM pg_statio_user_tables WHERE relname = 'search_text') AS {MARK}_search_text_hits"""  # noqa: S608

_STATEMENTS = f"""
SELECT s.queryid, s.calls, s.total_exec_time FROM pg_stat_statements s
 WHERE s.userid = (SELECT oid FROM pg_roles WHERE rolname = current_user) AND s.query NOT LIKE '%{MARK}%'
   AND s.query !~* '^\\s*(BEGIN|COMMIT|ROLLBACK|SET|SHOW|START)'"""  # noqa: S608 -- the mark only


def statements_mean(before: Mapping[str, tuple[int, float]], now: Mapping[str, tuple[int, float]]) -> tuple[int, float]:
    """The role's new statements since ``before``: their calls and mean time (ms), R-1's own left out."""
    calls = total = 0.0
    for qid, (c, t) in now.items():
        c0, t0 = before.get(qid, (0, 0.0))
        if c >= c0:
            calls, total = calls + c - c0, total + t - t0
    return int(calls), (total / calls if calls else 0.0)


def _as_statements(rows: Sequence[Sequence[str]]) -> dict[str, tuple[int, float]]:
    return {r[0]: (int(r[1]), float(r[2])) for r in rows}


def _mean_of(snapshot: Mapping[str, tuple[int, float]]) -> float:
    calls = sum(c for c, _t in snapshot.values())
    return sum(t for _c, t in snapshot.values()) / calls if calls else 0.0


@dataclass
class Record:
    """R-1's account: the pre- and post-state, the passes, the 10-minute reads and why it ended."""

    started: str = ""
    ended: str = ""
    pre: dict[str, Any] = field(default_factory=dict)
    post: dict[str, Any] = field(default_factory=dict)
    passes: list[dict[str, Any]] = field(default_factory=list)
    reads: list[dict[str, Any]] = field(default_factory=list)
    calibration_ms: list[float] = field(default_factory=list)
    limit_s: float | None = None
    stop: str = ""
    total_s: float = 0.0
    left_out: dict[str, str] = field(default_factory=dict)


class Stop(Exception):
    pass


def measure(  # noqa: PLR0912, PLR0915 -- R-1 is one bounded loop
    host: Host, prepared: Mapping[str, Any], *, c: int, batch_size: int, clock: Clock,
    sleep: Callable[[float], None] = time.sleep, cap_s: float = CAP_S, log: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], Record]:  # fmt: skip
    """R-1 over every prepared query: returns the ranked lists by query id and leg, the found hashes, and the record."""
    rec = Record(started=f"{clock.now():%Y-%m-%dT%H:%M:%SZ}")
    t0 = time.monotonic()
    queries = prepared["queries"]
    vectors = [halfvec_literal(q["vector"]) for q in queries]

    def state(tag: str) -> dict[str, Any]:
        status, seconds, body = host.health()
        out, _s, err = host.session(session_script(
            [Statement("state", _STATE), Statement("statements", _STATEMENTS)], 20.0), 300)  # fmt: skip
        if err or "state" not in out.rows:
            raise Stop(f"{tag}: the state read failed: {err or out.unfinished}")
        r = out.rows["state"][0]
        return {"healthz": {**body, "status": status, "seconds": round(seconds, 3)}, "uptime": host.uptime(),
                "watermark": int(r[0]), "at": r[1], "lo": r[2], "span_days": int(r[3]), "digest": r[4],
                "space": int(r[5]), "search_docs_hits": r[6], "search_text_hits": r[7],  # hits / reads
                "statements": _as_statements(out.rows.get("statements", []))}  # fmt: skip

    rec.pre = state("pre-state")
    if rec.pre["digest"] != prepared["s1_digest"]:
        raise Refused(f"rho-prod: production's space digest {rec.pre['digest']} is not S1's {prepared['s1_digest']}")
    refuse_after_window(clock.now().date(), date.fromisoformat(prepared["s1_first_day"]), rec.pre["span_days"])
    if rec.pre["healthz"]["status"] != 200 or rec.pre["healthz"]["seconds"] > HEALTH_S:
        raise Refused(f"rho-prod: /healthz {rec.pre['healthz']['status']} in {rec.pre['healthz']['seconds']} s")
    lo, hi = datetime.fromisoformat(rec.pre["lo"]), datetime.fromisoformat(rec.pre["at"])
    space = str(rec.pre["space"])
    pre_mean = _mean_of(rec.pre["statements"])
    rec.pre["statements_mean_ms"] = round(pre_mean, 3)
    shipped: dict[int, list[list[str]]] = {}
    exact: dict[int, list[str]] = {}
    cancels = 0
    last_read = time.monotonic()
    lo_s, hi_s = lo.isoformat(), hi.isoformat()

    def limit() -> float:
        return CALIBRATION_CAP_S if rec.limit_s is None else rec.limit_s

    def run_pass(kind: str, number: int, statements: list[Statement]) -> Output:
        nonlocal cancels
        if time.monotonic() - t0 > cap_s:
            raise Stop("the 3-hour cap")
        out, seconds, err = host.session(session_script(statements, limit()), limit() * len(statements) + 300)
        check_settings(out.settings, limit())
        cancelled = out.unfinished is not None or bool(err)
        rec.passes.append({"kind": kind, "batch": number, "statements": len(statements), "seconds": round(seconds, 2),
                           "statement_ms": sorted(out.ms.values())[-3:], "limit_s": limit(),
                           "cancelled": out.unfinished if cancelled else None, "error": err[:200] or None,
                           "pause_s": round(seconds, 2)})  # fmt: skip
        if log is not None:
            p = rec.passes[-1]
            slowest = max(out.ms.values(), default=0.0)
            log(
                f"{clock.now():%H:%M:%SZ} {kind} {number}: {p['seconds']} s, slowest {slowest:.0f} ms, "
                f"limit {limit()} s"
                f"{', CANCELLED ' + str(out.unfinished) if cancelled else ''}"
            )
        if cancelled:
            cancels += 1
            if cancels >= 2:
                raise Stop(f"two statements in a row were cancelled ({out.unfinished})")
        else:
            cancels = 0
        sleep(seconds)  # the pause: at least as long as the pass
        return out

    def ten_minute_read() -> None:
        nonlocal last_read
        if time.monotonic() - last_read < READ_EVERY_S:
            return
        last_read = time.monotonic()
        status, seconds, _body = host.health()
        out, _s, err = host.session(session_script([Statement("statements", _STATEMENTS)], 20.0), 300)
        calls, mean = statements_mean(rec.pre["statements"], _as_statements(out.rows.get("statements", [])))
        rec.reads.append({"at": f"{clock.now():%Y-%m-%dT%H:%M:%SZ}", "healthz": status, "seconds": round(seconds, 3),
                          "new_calls": calls, "mean_ms": round(mean, 3), "pre_mean_ms": round(pre_mean, 3),
                          "error": err[:200] or None})  # fmt: skip
        if status != 200 or seconds > HEALTH_S:
            raise Stop(f"/healthz {status} in {seconds:.2f} s")
        if calls >= MIN_CALLS and mean > MEAN_FACTOR * pre_mean:
            raise Stop(f"the role's new statements' mean {mean:.1f} ms > {MEAN_FACTOR} x {pre_mean:.1f} ms")

    try:
        for b in batches(len(queries), batch_size):
            ten_minute_read()
            out = run_pass("shipped", b.number, [
                Statement(f"s{qi}", shipped_statement(qi, lo, hi)[0], (vectors[qi], space, lo_s, hi_s, str(c)))
                for qi in b.queries])  # fmt: skip
            for qi in b.queries:
                if f"s{qi}" in out.rows and out.unfinished != f"s{qi}":
                    shipped[qi] = out.rows[f"s{qi}"]
                else:
                    rec.left_out[queries[qi]["id"]] = "the shipped statement did not finish"
            done = [qi for qi in b.queries if qi in shipped]
            if not done:
                continue
            ten_minute_read()
            bounds = [bound(shipped[qi]) for qi in done]
            t = ["Infinity" if x is None else repr(x) for x in bounds]
            params = (_array(str(qi) for qi in done), _array(vectors[qi] for qi in done), _array(t), space, lo_s, hi_s)
            out = run_pass("exact", b.number, [Statement(f"e{b.number}", exact_statement(lo, hi), params)])
            if f"e{b.number}" in out.rows and out.unfinished is None:
                exact.update(lists_from_rows(out.rows[f"e{b.number}"]))
                if len(rec.calibration_ms) < CALIBRATION_PASSES:
                    rec.calibration_ms.append(out.ms.get(f"e{b.number}", 0.0))
                    if len(rec.calibration_ms) == CALIBRATION_PASSES:
                        rec.limit_s = round(LIMIT_FACTOR * max(rec.calibration_ms) / 1000, 1)
            for qi in done:
                if qi not in exact:
                    rec.left_out[queries[qi]["id"]] = "the exact statement did not finish"
        hashes = sorted(prepared["relevant_hashes"])
        out = run_pass("found", 0, [Statement("f", found_statement(lo, hi), (_array(hashes), space, lo_s, hi_s))])
        found = sorted(r[0] for r in out.rows.get("f", []))
        rec.stop = "done"
    except Stop as stop:
        rec.stop = str(stop)
        found = []
    rec.post = state("post-state") if rec.stop == "done" or "cap" in rec.stop else {}
    rec.total_s = round(time.monotonic() - t0, 1)
    rec.ended = f"{clock.now():%Y-%m-%dT%H:%M:%SZ}"
    legs = {}
    for qi, q in enumerate(queries):
        if qi in shipped and qi in exact:
            legs[q["id"]] = {"set": q["set"], "shipped": lists_from_rows(shipped[qi])[qi], "exact": exact[qi]}
    pin = {"read_at": rec.pre["at"], "watermark": rec.pre["watermark"], "watermark_after": rec.post.get("watermark"),
           "lo": lo_s, "hi": hi_s, "space_digest": rec.pre["digest"], "c": c,
           "shipped_sha256": statement_hash(shipped_statement(0, lo, hi)[1]),
           "exact_sha256": statement_hash(exact_statement(lo, hi)),
           "span_days": rec.pre["span_days"], "s1_first_day": prepared["s1_first_day"]}  # fmt: skip
    return {"pin": pin, "lists": legs, "found_hashes": found, "complete": rec.stop == "done"}, rec


# ---- scoring ------------------------------------------------------------------------------------------------------


def _mean(values: Sequence[float | None]) -> float | None:
    return metrics.mean_defined(values)


def score(
    lists: Mapping[str, Mapping[str, Any]],
    *,
    gs_t: Sequence[Mapping[str, Any]],
    gs_k: Sequence[Mapping[str, Any]],
    grades: Mapping[str, Mapping[str, int]],
    denied: Mapping[str, Sequence[str] | set[str]],
    found: set[str],
) -> dict[str, Any]:
    """rho at the measured C as M1.9 scored S1 (``searchgates.rho_values``, ``metrics.rho``), per set with n; the
    carry-over coverage; and, when either set keeps a relevant document for fewer than :data:`COVERAGE_BAR` of its
    queries, the labelled figure over the queries that keep one, beside the label-free overlap (not §10.9's rho)."""
    targets = searchgates.gs_k_relevant(gs_k)
    t_ids = sorted(str(i["item_id"]) for i in gs_t if i["split"] in SPLITS and str(i["item_id"]) in lists)
    k_ids = sorted(str(i["item_id"]) for i in gs_k if i["split"] in SPLITS and str(i["item_id"]) in lists)

    def relevant(q: str) -> set[str]:
        if q in targets:
            return set(targets[q])
        return {k for k, g in grades.get(q, {}).items() if g >= metrics.RELEVANT_GRADE and k not in denied.get(q, ())}

    def present(q: str) -> set[str]:
        return {k for k in relevant(q) if url_key_hash(k).hex() in found}

    def values(ids: Sequence[str], tg: Mapping[str, Any]) -> tuple[list[float | None], list[float | None]]:
        return searchgates.rho_values({q: lists[q]["shipped"] for q in ids}, {q: lists[q]["exact"] for q in ids},
                                      grades, denied, tg)  # fmt: skip

    def figure(t: Sequence[str], k: Sequence[str]) -> dict[str, Any]:
        b_t, e_t = values(t, {})
        b_k, e_k = values(k, targets)
        by_set = {}
        for label, b, e in (("GS-T", b_t, e_t), ("GS-K", b_k, e_k)):
            n = sum(x is not None for x in e)
            by_set[label] = {"rho": metrics.rho(b, e) if n and _mean(e) else None, "queries": n,
                             "binary_recall": _mean(b), "exact_recall": _mean(e)}  # fmt: skip
        both_b, both_e = b_t + b_k, e_t + e_k
        return {"rho": metrics.rho(both_b, both_e), "queries": sum(x is not None for x in both_e),
                "passes": metrics.rho(both_b, both_e) >= metrics.RHO_THRESHOLD, "by_set": by_set}  # fmt: skip

    coverage = {}
    kept = {}
    for label, ids in (("GS-T", t_ids), ("GS-K", k_ids)):
        with_relevant = [q for q in ids if relevant(q)]
        kept[label] = [q for q in with_relevant if present(q)]
        docs = sum(len(relevant(q)) for q in with_relevant)
        coverage[label] = {
            "queries": len(with_relevant), "queries_keeping_one": len(kept[label]),
            "query_share": len(kept[label]) / len(with_relevant) if with_relevant else None,
            "relevant_documents": docs, "found": sum(len(present(q)) for q in with_relevant),
            "document_share": sum(len(present(q)) for q in with_relevant) / docs if docs else None,
        }  # fmt: skip
    low = [s for s, c in coverage.items() if c["query_share"] is None or c["query_share"] < COVERAGE_BAR]
    overlap = [len(set(lists[q]["shipped"][:100]) & set(lists[q]["exact"][:100])) / len(lists[q]["exact"][:100])
               for q in [*t_ids, *k_ids] if lists[q]["exact"]]  # fmt: skip
    out: dict[str, Any] = {
        "coverage": coverage, "coverage_bar": COVERAGE_BAR, "measure": "fallback" if low else "primary",
        "primary": figure(t_ids, k_ids) if not low else None,
        "fallback": None, "low_coverage_sets": low,
        "overlap_at_100": {"mean": _mean(list(overlap)), "queries": len(overlap),
                           "what": "the shipped leg's recall of the exact scan's top 100; label-free; not §10.9's rho"},
        "queries_read": {"GS-T": len(t_ids), "GS-K": len(k_ids)},
    }  # fmt: skip
    if low:
        out["fallback"] = {"label": "rho on the covered queries", **figure(kept["GS-T"], kept["GS-K"])}
        out["full_sets"] = figure(t_ids, k_ids)  # shown, never claimed as the gate's value
    return out


# ---- the steps ----------------------------------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]
REPORTS = REPO / "eval" / "reports"


def _write_private(path: Path, payload: Mapping[str, Any]) -> None:
    from es_eval import reference  # noqa: PLC0415

    reference._outside_git(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
    path.chmod(0o600)


def read_cache(paths: Sequence[Path]) -> dict[str, list[float]]:
    vectors: dict[str, list[float]] = {}
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("kind") == "embed":
                vectors[row["key"]] = row["vector"]
    return vectors


def vectors_for(
    queries: Sequence[tuple[str, str, str, str]], cache: Mapping[str, Sequence[float]]
) -> list[dict[str, Any]]:
    """Each (id, set, split, text) query's vector from the cache, keyed as the product sends it; a miss refuses."""
    if any(split not in SPLITS for _i, _s, split, _t in queries):
        raise Refused("rho-prod: the reserve is read at R6 only (§10.7)")
    out, missing = [], []
    for qid, set_name, split, text in queries:
        key = embed_key(MODEL, DIMENSION, INPUT_TYPE_QUERY, normalize_query(text))
        if key not in cache:
            missing.append(qid)
            continue
        out.append({"id": qid, "set": set_name, "split": split, "vector": list(cache[key])})
    if missing:
        raise CacheMissError(f"rho-prod: {len(missing)} query vector(s) not in M1.9's cache ({missing[:5]}): stop "
                             "and ask; no Voyage call is made")  # fmt: skip
    return out


def load_grades(opus: Sequence[Path], pools_path: Path) -> tuple[dict[str, dict[str, int]], dict[str, set[str]]]:
    """GS-T's gate grades as M1.9's ``gates`` step read them (the Opus labels with their copies) and the denied."""
    from es_eval.gaterun import _by_query, read_labels  # noqa: PLC0415

    found = json.loads(pools_path.read_text(encoding="utf-8"))
    pooled = {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                            denied=set(p["denied"]) | set(p.get("unreadable", [])))
              for q, p in found.items()}  # fmt: skip
    opus_rows = _by_query([row for path in opus for row in read_labels(path)])
    grades = {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in opus_rows.items()}
    return grades, {q: set(p.denied) for q, p in pooled.items()}


def add_commands(commands: Any) -> None:
    rho = commands.add_parser("rho-prod", help="rho on the production corpus (§10.9; GATE-G3 row 5; M4c.7a)")
    steps = rho.add_subparsers(dest="step", required=True)
    gs = REPO / "eval" / "golden"
    prep = steps.add_parser("prepare", help="the queries' vectors from M1.9's cache only, outside git (0600)")
    prep.add_argument("--gs-t", type=Path, default=gs / "gs-t.jsonl")
    prep.add_argument("--gs-k", type=Path, default=gs / "gs-k.jsonl")
    prep.add_argument("--manifest", type=Path, default=REPO / "eval" / "manifests" / "s1.jsonl")
    prep.add_argument("--dsn", required=True, help="S1 (GS-K's texts from its anchors; read only)")
    prep.add_argument("--ndoc", required=True, type=Path, help="S1's lexeme frequencies (`es-eval ndoc`)")
    prep.add_argument("--cache", required=True, nargs="+", type=Path, help="M1.9's query-vector caches")
    prep.add_argument("--opus", required=True, nargs="+", type=Path, help="the gate's labels (M1.9's `--opus`)")
    prep.add_argument("--pools", required=True, type=Path)
    prep.add_argument("--out", required=True, type=Path)
    run = steps.add_parser("run", help="R-1 on es-vm: the shipped leg and the exact scan (read only)")
    run.add_argument("--prepared", required=True, type=Path)
    run.add_argument("--c", type=int, default=None, help="C (default: the configured dense.candidates)")
    run.add_argument("--batch", type=int, default=24, help="queries a pass")
    run.add_argument("--ssh", default="", help="the operator's SSH prefix ending in --command (empty: local)")
    run.add_argument("--psql", default=REMOTE_PSQL, help="the psql command on es-vm (default: the runbook's)")
    run.add_argument("--health-url", default=None, help="default: /healthz by the public name")
    run.add_argument("--out", required=True, type=Path, help="the lists (outside git)")
    run.add_argument("--record", type=Path, default=None, help="R-1's account (default: beside --out)")
    run.add_argument("--dry-run", action="store_true", help="print the plan; touch nothing")
    res = steps.add_parser("rescore", help="score recorded lists (touches nothing)")
    res.add_argument("lists", type=Path)
    res.add_argument("--gs-t", type=Path, default=gs / "gs-t.jsonl")
    res.add_argument("--gs-k", type=Path, default=gs / "gs-k.jsonl")
    res.add_argument("--opus", required=True, nargs="+", type=Path)
    res.add_argument("--pools", required=True, type=Path)
    res.add_argument("--record", type=Path, default=None)
    res.add_argument("--report", type=Path, default=None, help="default: eval/reports/rho-prod-<read date>.json")


def command(args: argparse.Namespace, clock: Clock) -> int:
    return {"prepare": _prepare, "run": _run, "rescore": _rescore}[args.step](args, clock)


def _prepare(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: the operator's run
    import psycopg  # noqa: PLC0415

    from es.ingest.embed import SPACE_1  # noqa: PLC0415
    from es_eval import s1  # noqa: PLC0415
    from es_eval.gaterun import known_item_queries, variant_queries  # noqa: PLC0415

    header, _rows = s1.read_manifest(args.manifest)
    watermark, first_day = int(header["read_model_watermark"]), str(header["first_day"])
    gs_t = variant_queries(golden.read_golden_file(args.gs_t).items, SPLITS)
    gs_k = variant_queries(golden.read_golden_file(args.gs_k).items, SPLITS)
    ndoc = {str(k): int(v) for k, v in json.loads(args.ndoc.read_text(encoding="utf-8")).items()}
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        k_texts = dict(known_item_queries(conn, gs_k, ndoc, watermark))
        row = conn.execute("SELECT encode(digest, 'hex') FROM embedding_spaces WHERE status = 'active'").fetchone()
    s1_digest = row[0] if row else None
    if s1_digest != SPACE_1.digest.hex():
        raise Refused(f"rho-prod: S1's active space {s1_digest} is not space 1's digest")
    queries = [(str(i["item_id"]), "GS-T", str(i["split"]), str(i["text"])) for i in gs_t]
    queries += [(str(i["item_id"]), "GS-K", str(i["split"]), k_texts[str(i["item_id"])]) for i in gs_k]
    prepared = vectors_for(queries, read_cache(args.cache))
    grades, denied = load_grades(args.opus, args.pools)
    targets = searchgates.gs_k_relevant(gs_k)
    keys = {k for q in targets.values() for k in q}
    keys |= {k for q, g in grades.items() for k, x in g.items() if x >= metrics.RELEVANT_GRADE
             and k not in denied.get(q, ())}  # fmt: skip
    _write_private(args.out, {"queries": prepared, "s1_digest": s1_digest, "s1_first_day": first_day,
                              "relevant_hashes": sorted(url_key_hash(k).hex() for k in keys),
                              "prepared_at": f"{clock.now():%Y-%m-%dT%H:%M:%SZ}"})  # fmt: skip
    print(
        f"rho-prod prepare: {len(prepared)} vectors ({sum(q['set'] == 'GS-T' for q in prepared)} GS-T, "
        f"{sum(q['set'] == 'GS-K' for q in prepared)} GS-K), {len(keys)} relevant documents -> {args.out}"
    )
    return 0


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- R-1 on es-vm: the operator's run
    from es.config.brand import load_brand  # noqa: PLC0415
    from es.config.search import load_search_settings  # noqa: PLC0415

    prepared = json.loads(args.prepared.read_text(encoding="utf-8"))
    c = args.c if args.c is not None else load_search_settings().dense.candidates
    n, size = len(prepared["queries"]), max(1, args.batch)
    plan = batches(n, size)
    # 90 days is the window's largest length (0001's CHECK); the run re-checks against production's own (the pre-state)
    refuse_after_window(clock.now().date(), date.fromisoformat(prepared["s1_first_day"]), 90)
    if args.dry_run:
        print(
            f"rho-prod run (dry): {n} queries, C = {c}, {len(plan)} batches of <= {size}: per batch one shipped "
            f"pass ({size} statements) and one exact pass (one statement over doc_embeddings), each followed by an "
            f"equal pause; calibration {CALIBRATION_PASSES} exact passes at <= {CALIBRATION_CAP_S:.0f} s, then the "
            f"limit {LIMIT_FACTOR} x the slowest; cap {CAP_S / 3600:.0f} h; reads every {READ_EVERY_S / 60:.0f} min; "
            f"expected about {expected_s(n, size) / 60:.0f} min with the pauses"
        )
        return 0
    health = args.health_url or load_brand().public_base_url.rstrip("/") + "/healthz"
    host = Host(args.ssh, args.psql, health)
    result, rec = measure(
        host, prepared, c=c, batch_size=size, clock=clock, log=lambda line: print(line, file=sys.stderr, flush=True)
    )
    _write_private(args.out, result)
    record = args.record or args.out.with_name(args.out.stem + ".record.json")
    _write_private(record, rec.__dict__)
    print(
        f"rho-prod run: {rec.stop}; {len(result['lists'])} of {n} queries; {rec.total_s:.0f} s; limit "
        f"{rec.limit_s} s; {len(rec.reads)} reads; {len(rec.left_out)} left out -> {args.out}"
    )
    return 0 if result["complete"] else 1


def _rescore(args: argparse.Namespace, _clock: Clock) -> int:
    recorded = json.loads(args.lists.read_text(encoding="utf-8"))
    grades, denied = load_grades(args.opus, args.pools)
    gs_t = golden.read_golden_file(args.gs_t).items
    gs_k = golden.read_golden_file(args.gs_k).items
    scored = score(
        recorded["lists"], gs_t=gs_t, gs_k=gs_k, grades=grades, denied=denied, found=set(recorded["found_hashes"])
    )
    pin = recorded["pin"]
    record = json.loads(args.record.read_text(encoding="utf-8")) if args.record else None
    report = build_report(scored, pin, record, lists_sha256=searchruns.file_sha256(args.lists),
                          labels_sha256={p.name: searchruns.file_sha256(p) for p in args.opus},
                          pools_sha256=searchruns.file_sha256(args.pools))  # fmt: skip
    day = pin["read_at"][:10]
    path = args.report or REPORTS / f"rho-prod-{day}.json"
    path.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(render(report), encoding="utf-8")
    fig = report["primary"] or report["fallback"]
    print(f"rho-prod rescore: {report['measure']} rho {fig['rho']:.4f} over {fig['queries']} queries -> {path}")
    return 0


def build_report(
    scored: Mapping[str, Any], pin: Mapping[str, Any], record: Mapping[str, Any] | None, *, lists_sha256: str,
    labels_sha256: Mapping[str, str], pools_sha256: str,
) -> dict[str, Any]:  # fmt: skip
    """The committed report: the figures, the pin, R-1's timings and bounds, and the window's end; no list, no text."""
    fd = date.fromisoformat(str(pin["s1_first_day"]))
    r1 = None
    if record is not None:
        passes = record.get("passes", [])
        r1 = {"started": record.get("started"), "ended": record.get("ended"), "total_s": record.get("total_s"),
              "stop": record.get("stop"), "limit_s": record.get("limit_s"),
              "calibration_ms": record.get("calibration_ms"), "passes": len(passes),
              "longest_pass_s": max((p["seconds"] for p in passes), default=None),
              "cancelled": sum(1 for p in passes if p.get("cancelled")), "reads": len(record.get("reads", [])),
              "left_out": record.get("left_out", {}),
              "bounds": {"connections": 1, "parallel_workers": 0, "read_only": True,
                         "calibration_cap_s": CALIBRATION_CAP_S, "limit_factor": LIMIT_FACTOR, "cap_s": CAP_S,
                         "pause": "at least the pass's own time", "read_every_s": READ_EVERY_S,
                         "stop": f"/healthz not 200 or > {HEALTH_S} s; two cancels in a row; the role's new "
                         f"statements (>= {MIN_CALLS} calls) at > {MEAN_FACTOR} x the pre-state's mean"}}  # fmt: skip
    return {
        "banner": golden.BANNER, "what": "rho on the production corpus (Part 10 §10.9; GATE-G3 row 5; §11.11.1)",
        "measure": scored["measure"], "primary": scored["primary"], "fallback": scored["fallback"],
        "full_sets": scored.get("full_sets"), "coverage": scored["coverage"], "coverage_bar": scored["coverage_bar"],
        "low_coverage_sets": scored["low_coverage_sets"], "overlap_at_100": scored["overlap_at_100"],
        "queries_read": scored["queries_read"], "threshold": metrics.RHO_THRESHOLD, "pin": dict(pin), "r1": r1,
        "lists": "the two legs' own rows (200 each), not the pipeline's collapsed list (ADR-092)",
        "grades": "GS-T: the gate's labels (reference) with copies; GS-K: construction (S1's group and anchors)",
        "window_end": window_end(fd, int(pin["span_days"])).isoformat(),
        "s1_reference": "eval/reports/m1.9-search-gates.json rho.steps[0] (S1, the pipeline's lists)",
        "inputs_sha256": {"lists": lists_sha256, **labels_sha256, "pools": pools_sha256},
    }  # fmt: skip


def render(report: Mapping[str, Any]) -> str:
    fig = report["primary"] or report["fallback"]
    label = "rho" if report["primary"] else report["fallback"]["label"]
    lines = [f"# rho on the production corpus ({report['pin']['read_at'][:10]})", "", f"> {report['banner']}", "",
             f"- **{label}** at C = {report['pin']['c']}: **{fig['rho']:.4f}** over {fig['queries']} queries "
             f"(threshold {report['threshold']}; {'passes' if fig['passes'] else 'below'})"]  # fmt: skip
    for s, v in fig["by_set"].items():
        rho = "n/a" if v["rho"] is None else f"{v['rho']:.4f}"
        lines.append(f"  - {s}: {rho} (n {v['queries']}; binary {v['binary_recall']}, exact {v['exact_recall']})")
    for s, v in report["coverage"].items():
        lines.append(f"- coverage {s}: {v['queries_keeping_one']} of {v['queries']} queries keep a relevant document; "
                     f"{v['found']} of {v['relevant_documents']} relevant documents found by url_key")  # fmt: skip
    o = report["overlap_at_100"]
    lines.append(f"- overlap@100 (label-free, not §10.9's rho): {o['mean']} over {o['queries']} queries")
    p = report["pin"]
    lines.append(f"- pin: read {p['read_at']}, watermark {p['watermark']} (after: {p['watermark_after']}), window "
                 f"[{p['lo']}, {p['hi']}), space {p['space_digest'][:12]}, shipped {p['shipped_sha256'][:12]}, exact "
                 f"{p['exact_sha256'][:12]}")  # fmt: skip
    if report["r1"]:
        r = report["r1"]
        lines.append(
            f"- R-1: {r['started']} to {r['ended']}, {r['total_s']} s, {r['passes']} passes (longest "
            f"{r['longest_pass_s']} s), limit {r['limit_s']} s, {r['reads']} reads, stop: {r['stop']}"
        )
    lines.append(f"- the tool refuses from {report['window_end']} (S1's first day leaves production's window)")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":  # pragma: no cover
    sys.exit(1)
