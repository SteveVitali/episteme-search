"""rho on the production corpus (``es_eval.rhoprod``; spec Part 05 §5.3.5, REQ-C2-09; Part 10 §10.9's rho row,
REQ-D3-14's late clause; M4c.7a, ADR-092), offline under the socket guard: the statements are the product's and
``_EXACT``'s, R-1's session and bounds, the refusals, and the scoring with its coverage rule. Synthetic ids only."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from es_eval import cli, metrics, rhoprod, searchgates, searchruns
from es_eval.variants import embed_key

from es.clock import FakeClock
from es.ids import url_key_hash
from es.search.dense import scan_sql
from es.search.lexical import LIST_LENGTH, LexicalFilters
from es.search.query_embedding import normalize_query
from es.vendors.voyage import DIMENSION, INPUT_TYPE_QUERY, MODEL

LO, HI = datetime(2026, 10, 3, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)
DIGEST = "d" * 64


# ---- the statements -------------------------------------------------------------------------------------------------


def test_the_shipped_statement_is_rendered_from_es_search_dense_and_its_placeholders_are_binds() -> None:
    sql, inner = rhoprod.shipped_statement(7, LO, HI)
    f = LexicalFilters(window_start=LO, published_before=HI)
    assert inner == scan_sql(f)  # the product's own text, so a change M4c.7b makes is what the tool runs
    assert rhoprod.positional(scan_sql(f), ("qv", "space", "lo", "hi", "c")) in sql
    assert not re.search(r"%\(\w+\)s", sql) and {"$1", "$2", "$3", "$4", "$5"} <= set(re.findall(r"\$\d", sql))
    assert rhoprod.MARK in sql and sql.startswith("SELECT 7 AS qi")


def test_the_exact_statement_carries_exact_s_own_filters_and_every_leg_the_window() -> None:
    f = LexicalFilters(window_start=LO, published_before=HI)
    rendered = searchruns._EXACT.format(predicates=searchruns._qualified(f), length=LIST_LENGTH)
    where = next(line for line in rendered.splitlines() if line.startswith("WHERE "))[len("WHERE ") :]
    assert rhoprod.exact_where(LO, HI) == where
    exact = rhoprod.exact_statement(LO, HI)
    assert rhoprod.positional(where, ("space", "lo", "hi")).replace("$1", "$4").replace("$2", "$5").replace(
        "$3", "$6") in exact  # fmt: skip
    for sql in (exact, rhoprod.shipped_statement(0, LO, HI)[0], rhoprod.found_statement(LO, HI)):
        assert "listable" in sql and "space_id = $" in sql and "published_at >= $" in sql and "published_at < $" in sql
    assert f"rk <= {LIST_LENGTH}" in exact and "ORDER BY x.dist, s.document_id" in exact


def test_an_unbound_placeholder_refuses() -> None:
    with pytest.raises(ValueError, match="unbound"):
        rhoprod.positional("SELECT %(a)s, %(b)s", ("a",))


def test_the_exact_bound_is_the_shipped_200th_distance_widened_or_none_below_200() -> None:
    rows = [["1", str(r), "d", f"k{r}", str(1 - r / 1000)] for r in range(1, LIST_LENGTH + 1)]
    assert rhoprod.bound(rows) == pytest.approx(LIST_LENGTH / 1000 + 1e-9)
    assert rhoprod.bound(rows[:-1]) is None  # fewer than 200 rows: no bound, the scan is unbounded


def test_rows_become_lists_in_rank_order_and_a_broken_order_refuses() -> None:
    rows = [["3", "2", "d2", "b", "0.5"], ["3", "1", "d1", "a", "0.9"], ["4", "1", "d3", "c", "0.1"]]
    assert rhoprod.lists_from_rows(rows) == {3: ["a", "b"], 4: ["c"]}
    with pytest.raises(ValueError, match="ranks"):
        rhoprod.lists_from_rows([["1", "2", "d", "a", "0.5"]])
    with pytest.raises(ValueError, match="cosine order"):
        rhoprod.lists_from_rows([["1", "1", "d", "a", "0.1"], ["1", "2", "e", "b", "0.9"]])


# ---- the session ---------------------------------------------------------------------------------------------------


def test_every_statement_runs_alone_in_begin_read_only_after_the_sessions_own_settings() -> None:
    script = rhoprod.session_script([rhoprod.Statement("s1", "SELECT $1", ("[1,2]",)),
                                     rhoprod.Statement("e0", "SELECT 2")], 12.5)  # fmt: skip
    lines = script.splitlines()
    assert lines[:2] == ["\\set ON_ERROR_STOP 1", "\\pset format csv"]
    assert "SET default_transaction_read_only = on;" in lines and "SET max_parallel_workers_per_gather = 0;" in lines
    assert "SET statement_timeout = '12500ms';" in lines
    for tag in ("s1", "e0"):
        at = lines.index(f"\\echo @@{tag}")
        assert lines[at - 1] == "BEGIN READ ONLY;" and lines[at + 3 : at + 5] == ["\\echo @@end", "COMMIT;"]
    assert "\\bind '[1,2]' \\g" in lines
    with pytest.raises(ValueError, match="quote"):
        rhoprod.session_script([rhoprod.Statement("x", "SELECT $1", ("a'b",))], 1)


def test_the_session_output_is_read_by_marker_and_a_cancel_leaves_its_tag_unfinished() -> None:
    out = rhoprod.parse_session("@@settings\nes_api,on,0,1min\n@@end\n@@s1\n1,1,d,\"k,1\",0.9\nTime: 12.5 ms\n@@end\n"
                                "@@e0\n")  # fmt: skip
    assert out.settings == ["es_api", "on", "0", "1min"]
    assert out.rows["s1"] == [["1", "1", "d", "k,1", "0.9"]] and out.ms == {"s1": 12.5}
    assert out.unfinished == "e0"
    rhoprod.check_settings(out.settings, 60)
    with pytest.raises(rhoprod.Refused):
        rhoprod.check_settings(["es_owner", "on", "0"], 60)
    with pytest.raises(rhoprod.Refused):
        rhoprod.check_settings(["es_api", "off", "0"], 60)


# ---- the refusals --------------------------------------------------------------------------------------------------


def _query(text: str, qid: str = "q1", split: str = "dev") -> tuple[str, str, str, str]:
    return (qid, "GS-T", split, text)


def test_a_cache_miss_refuses_and_a_hit_is_keyed_as_the_product_sends_the_text() -> None:
    key = embed_key(MODEL, DIMENSION, INPUT_TYPE_QUERY, normalize_query("  flood  warning "))
    got = rhoprod.vectors_for([_query("  flood  warning ")], {key: [0.5] * DIMENSION})
    assert got == [{"id": "q1", "set": "GS-T", "split": "dev", "vector": [0.5] * DIMENSION}]
    with pytest.raises(rhoprod.CacheMissError, match="no Voyage call"):
        rhoprod.vectors_for([_query("flood warning"), _query("not cached", "q2")], {key: [0.5] * DIMENSION})


def test_a_reserve_item_is_refused() -> None:
    with pytest.raises(rhoprod.Refused, match="R6"):
        rhoprod.vectors_for([_query("x", split="reserve")], {})


def test_the_tool_refuses_from_the_day_s1_s_first_day_leaves_the_window() -> None:
    first = date(2026, 11, 10)
    assert rhoprod.window_end(first, 90) == date(2027, 2, 8)
    rhoprod.refuse_after_window(date(2027, 2, 7), first, 90)
    with pytest.raises(rhoprod.Refused, match="left production's window"):
        rhoprod.refuse_after_window(date(2027, 2, 8), first, 90)


# ---- R-1 with a fake host -------------------------------------------------------------------------------------------


@dataclass
class FakeHost(rhoprod.Host):
    """es-vm as psql would answer: each leg's rows from a fixed corpus ranking, timings and cancels on demand."""

    digest: str = DIGEST
    exact_ms: list[float] = field(default_factory=lambda: [1000.0, 3000.0, 2000.0, 500.0, 500.0, 500.0])
    cancel: set[str] = field(default_factory=set)
    health_s: list[float] = field(default_factory=list)
    means: list[tuple[int, float]] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    shipped_missing: int = 0  # the shipped leg misses this many of the exact top (rho < 1)

    def uptime(self) -> str:
        return "load average: 0.10"

    def health(self) -> tuple[int, float, dict[str, Any]]:
        return 200, (self.health_s.pop(0) if self.health_s else 0.1), {"release": "sha256:x"}

    def session(self, script: str, timeout_s: float) -> tuple[rhoprod.Output, float, str]:
        self.scripts.append(script)
        lines = ["@@settings", "es_api,on,0,60s", "@@end"]
        for tag in re.findall(r"^\\echo @@(\S+)$", script, flags=re.MULTILINE):
            if tag in ("settings", "end"):
                continue
            if tag in self.cancel:
                lines.append(f"@@{tag}")
                return rhoprod.parse_session("\n".join(lines)), 1.0, "ERROR:  canceling statement"
            lines += [f"@@{tag}", *self._rows(tag, script), "Time: 10.0 ms" if tag[0] != "e" else
                      f"Time: {self.exact_ms.pop(0) if self.exact_ms else 500.0} ms", "@@end"]  # fmt: skip
        return rhoprod.parse_session("\n".join(lines)), 2.0, ""

    def _rows(self, tag: str, script: str) -> list[str]:
        if tag == "state":
            return [f"100,2027-01-01 00:00:00+00,2026-10-03 00:00:00+00,90,{self.digest},1,10/10,5/10"]
        if tag == "statements":
            calls, total = self.means.pop(0) if self.means else (10, 100.0)
            return [f"1,{calls},{total}"]
        if tag == "f":
            return [url_key_hash("doc-0").hex()]
        if tag.startswith("s"):
            qi = int(tag[1:])
            keys = [f"doc-{r}" for r in range(self.shipped_missing, LIST_LENGTH + self.shipped_missing)]
            return [f"{qi},{r},d,{k},{1 - r / 1000}" for r, k in enumerate(keys, start=1)]
        qis = re.search(r"\\bind '\{([^}]*)\}'", script.split(f"@@{tag}")[1])
        assert qis is not None
        out = []
        for qi in [int(x.strip('"')) for x in qis.group(1).split(",")]:
            out += [f"{qi},{r},d,doc-{r - 1},{1 - (r - 1) / 1000}" for r in range(1, LIST_LENGTH + 1)]
        return out


def _prepared(n: int) -> dict[str, Any]:
    return {"queries": [{"id": f"q{i}", "set": "GS-K", "split": "dev", "vector": [0.01] * DIMENSION}
                        for i in range(n)], "s1_digest": DIGEST, "s1_first_day": "2026-11-10",
            "relevant_hashes": [url_key_hash("doc-0").hex(), url_key_hash("gone").hex()]}  # fmt: skip


def _measure(host: FakeHost, n: int = 10, **kw: Any) -> tuple[dict[str, Any], rhoprod.Record, list[float]]:
    slept: list[float] = []
    result, rec = rhoprod.measure(host, _prepared(n), c=200, batch_size=2, clock=FakeClock(HI),
                                  sleep=slept.append, **kw)  # fmt: skip
    return result, rec, slept


def _host(**kw: Any) -> FakeHost:
    return FakeHost(ssh="", psql="psql", health_url="https://example.test/healthz", **kw)


def test_r1_measures_every_query_calibrates_the_limit_and_pauses_as_long_as_each_pass() -> None:
    host = _host(shipped_missing=1)
    logged: list[str] = []
    result, rec, slept = _measure(host, log=logged.append)
    assert len(logged) == len(rec.passes) and "limit 60.0 s" in logged[0]  # one progress line a pass
    assert rec.stop == "done" and result["complete"] and len(result["lists"]) == 10
    assert rec.calibration_ms == [1000.0, 3000.0, 2000.0] and rec.limit_s == 12.0  # four times the slowest
    assert [p["limit_s"] for p in rec.passes][:6] == [60.0] * 6 and rec.passes[-1]["limit_s"] == 12.0
    assert slept == [p["seconds"] for p in rec.passes]  # a pause after each pass, as long as the pass
    assert result["found_hashes"] == [url_key_hash("doc-0").hex()]
    lists = result["lists"]["q0"]
    assert lists["exact"][0] == "doc-0" and lists["shipped"][0] == "doc-1"
    binds = re.findall(r"'([^']*)'", next(line for line in host.scripts[2].splitlines() if line.startswith("\\bind")))
    bounds = [float(t.strip('"')) for t in binds[2].strip("{}").split(",")]
    assert bounds == pytest.approx([0.2, 0.2])  # each query's shipped 200th row's distance
    assert result["pin"]["shipped_sha256"] == rhoprod.statement_hash(rhoprod.shipped_statement(0, *_window())[1])
    assert all("BEGIN READ ONLY;" in s for s in host.scripts if re.search(r"@@[se]\d", s))


def _window() -> tuple[datetime, datetime]:
    return datetime(2026, 10, 3, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)


def test_a_digest_other_than_s1_s_refuses_before_any_statement() -> None:
    host = _host(digest="e" * 64)
    with pytest.raises(rhoprod.Refused, match="space digest"):
        _measure(host)
    assert not any(re.search(r"@@[se]\d", s) for s in host.scripts)


def test_two_cancels_in_a_row_stop_the_run_and_one_leaves_its_query_out() -> None:
    _result, rec, _ = _measure(_host(cancel={"s1"}), n=4)
    assert rec.stop == "done" and rec.left_out == {"q1": "the shipped statement did not finish"}
    result, rec, _ = _measure(_host(cancel={"e0", "s2"}), n=4)
    assert rec.stop.startswith("two statements in a row were cancelled") and not result["complete"]


def test_the_stop_rule_reads_healthz_and_the_roles_mean_every_ten_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rhoprod, "READ_EVERY_S", 0.0)  # a read before every pass
    _r, rec, _ = _measure(_host(health_s=[0.1, 0.2, 1.5]))
    assert rec.stop.startswith("/healthz 200 in 1.50 s") and len(rec.reads) == 2
    # pre-state: 10 calls, 10 ms mean; then 30 new calls at 25 ms mean: more than twice, over at least 20 calls
    _r, rec, _ = _measure(_host(means=[(10, 100.0), (20, 200.0), (40, 850.0)]))
    assert rec.stop.startswith("the role's new statements' mean 25.0 ms") and rec.reads[-1]["new_calls"] == 30
    _r, rec, _ = _measure(_host(means=[(10, 100.0), (25, 450.0)]))  # 15 new calls at 23 ms: fewer than 20
    assert rec.stop == "done"


def test_the_three_hour_cap_stops_the_run() -> None:
    _r, rec, _ = _measure(_host(), cap_s=0.0)
    assert rec.stop == "the 3-hour cap" and rec.post  # the post-state is still read


def test_the_dry_runs_estimate_counts_every_query_two_sessions_a_batch_and_the_pauses() -> None:
    per_query = rhoprod.EST_SHIPPED_S + rhoprod.EST_EXACT_PER_QUERY_S
    assert rhoprod.expected_s(5, 2) == pytest.approx(2 * (5 * per_query + 3 * 2 * rhoprod.EST_SESSION_S))


def test_the_roles_mean_counts_only_new_calls() -> None:
    assert rhoprod.statements_mean({"a": (10, 100.0)}, {"a": (30, 500.0), "b": (10, 100.0)}) == (30, 500.0 / 30)


# ---- scoring -------------------------------------------------------------------------------------------------------


def _gs_t(qid: str, split: str = "dev") -> dict[str, Any]:
    return {"item_id": qid, "split": split, "tags": []}


def _gs_k(qid: str, anchor: str, group: Sequence[str] = ()) -> dict[str, Any]:
    return {"item_id": qid, "split": "test", "tags": [], "anchors": [anchor], "labels": {"group": list(group)}}


def _fixture() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, int]],
                        dict[str, set[str]]]:  # fmt: skip
    filler = [f"f{i}" for i in range(120)]
    lists = {
        # GS-T: "u" is unjudged and sits above the relevant "r2": condensed, r2 is inside the top 100 on both legs
        "t1": {"set": "GS-T", "shipped": ["r1", *filler[:98], "u", "r2"], "exact": ["r1", "r2"]},
        "t2": {"set": "GS-T", "shipped": filler[:5], "exact": ["r3"]},
        # GS-K: served, not condensed: the anchor at 101 is out, its unjudged group member at 100 counts
        "k1": {"set": "GS-K", "shipped": [*filler[:99], "g1", "a1"], "exact": ["a1"]},
        "k2": {"set": "GS-K", "shipped": [*filler[:101], "a2"], "exact": ["a2"]},
    }
    gs_t = [_gs_t("t1"), _gs_t("t2"), _gs_t("t3", "reserve")]
    gs_k = [_gs_k("k1", "a1", ["g1"]), _gs_k("k2", "a2")]
    grades = {"t1": {"r1": 3, "r2": 2, **dict.fromkeys(filler, 0)}, "t2": {"r3": 2, **dict.fromkeys(filler, 0)}}
    return lists, gs_t, gs_k, grades, {"t1": set(), "t2": set()}


def _found(keys: Sequence[str]) -> set[str]:
    return {url_key_hash(k).hex() for k in keys}


def _score(lists: Any, gs_t: Any, gs_k: Any, grades: Any, denied: Any, keys: Sequence[str]) -> dict[str, Any]:  # noqa: PLR0917
    return rhoprod.score(lists, gs_t=gs_t, gs_k=gs_k, grades=grades, denied=denied, found=_found(keys))


def test_scoring_is_rho_values_and_rho_gs_t_condensed_and_gs_k_served() -> None:
    lists, gs_t, gs_k, grades, denied = _fixture()
    got = _score(lists, gs_t, gs_k, grades, denied, ["r1", "r2", "r3", "a1", "g1", "a2"])
    targets = searchgates.gs_k_relevant(gs_k)
    b_t, e_t = searchgates.rho_values({q: lists[q]["shipped"] for q in ("t1", "t2")},
                                      {q: lists[q]["exact"] for q in ("t1", "t2")}, grades, denied, {})  # fmt: skip
    shipped_k, exact_k = ({q: lists[q][leg] for q in ("k1", "k2")} for leg in ("shipped", "exact"))
    b_k, e_k = searchgates.rho_values(shipped_k, exact_k, grades, denied, targets)
    assert got["measure"] == "primary" and got["primary"]["rho"] == metrics.rho(b_t + b_k, e_t + e_k)
    assert b_t == [1.0, 0.0] and b_k == [1.0, 0.0]  # t1 condensed keeps r2; k1's group member at 100 counts
    assert got["primary"]["by_set"]["GS-T"]["queries"] == 2 and got["queries_read"] == {"GS-T": 2, "GS-K": 2}
    assert got["primary"]["rho"] == pytest.approx(0.5)


def test_coverage_below_the_bar_reports_the_labelled_covered_figure_and_the_overlap() -> None:
    lists, gs_t, gs_k, grades, denied = _fixture()
    got = _score(lists, gs_t, gs_k, grades, denied, ["r1", "r2", "r3", "a1", "g1"])  # a2 gone
    assert got["coverage"]["GS-K"]["query_share"] == 0.5 and got["low_coverage_sets"] == ["GS-K"]
    assert got["measure"] == "fallback" and got["primary"] is None
    assert got["fallback"]["label"] == "rho on the covered queries"
    assert got["fallback"]["by_set"]["GS-K"]["queries"] == 1
    assert got["full_sets"]["queries"] == 4  # shown beside it, never as the gate's figure
    assert "not §10.9's rho" in got["overlap_at_100"]["what"]
    at_bar = _score(lists, gs_t, gs_k, grades, denied, ["r1", "r2", "r3", "a1", "a2"])
    assert at_bar["measure"] == "primary"  # k1 keeps its anchor: 2 of 2, at or above the bar


def test_rescore_reproduces_the_report_from_the_recorded_lists(tmp_path: Path) -> None:
    lists, _gs_t_items, _gs_k_items, grades, _denied = _fixture()
    golden_t = tmp_path / "gs-t.jsonl"
    golden_k = tmp_path / "gs-k.jsonl"
    src = Path(__file__).resolve().parents[2] / "eval" / "golden"
    golden_t.write_text(src.joinpath("gs-t.jsonl").read_text(encoding="utf-8").splitlines()[0] + "\n"
                        + "".join(json.dumps({**_gs_t(q), "text": "x", "set": "GS-T"}) + "\n" for q in ("t1", "t2")),
                        encoding="utf-8")  # fmt: skip
    golden_k.write_text(src.joinpath("gs-k.jsonl").read_text(encoding="utf-8").splitlines()[0] + "\n"
                        + json.dumps({**_gs_k("k1", "a1", ["g1"]), "set": "GS-K"}) + "\n"
                        + json.dumps({**_gs_k("k2", "a2"), "set": "GS-K"}) + "\n", encoding="utf-8")  # fmt: skip
    labels = tmp_path / "labels.jsonl"
    labels.write_text("".join(json.dumps({"query_id": q, "url_key": k, "grade": g}) + "\n"
                              for q, gr in grades.items() for k, g in gr.items()), encoding="utf-8")  # fmt: skip
    pools_file = tmp_path / "pools.json"
    pools_file.write_text(json.dumps({q: {"judge": [], "copies": {}, "denied": []} for q in grades}), encoding="utf-8")
    pin = {"read_at": "2027-01-01 00:00:00+00", "watermark": 1, "watermark_after": 2, "lo": "a", "hi": "b",
           "space_digest": DIGEST, "c": 200, "shipped_sha256": "s" * 64, "exact_sha256": "e" * 64, "span_days": 90,
           "s1_first_day": "2026-11-10"}  # fmt: skip
    recorded = tmp_path / "lists.json"
    recorded.write_text(json.dumps({"pin": pin, "lists": lists, "complete": True,
                                    "found_hashes": sorted(_found(["r1", "r2", "r3", "a1", "g1", "a2"]))}))  # fmt: skip
    args = ["rho-prod", "rescore", str(recorded), "--gs-t", str(golden_t), "--gs-k", str(golden_k), "--opus",
            str(labels), "--pools", str(pools_file)]  # fmt: skip
    reports = []
    for n in (1, 2):
        out = tmp_path / f"r{n}.json"
        assert cli.main([*args, "--report", str(out)]) == 0
        reports.append(json.loads(out.read_text(encoding="utf-8")))
    first, second = reports
    assert first == second and first["primary"]["rho"] == pytest.approx(0.5)
    assert first["window_end"] == "2027-02-08" and first["pin"]["c"] == 200
    assert "rho" in (tmp_path / "r1.md").read_text(encoding="utf-8")
    assert not any(f'"{k}"' in json.dumps(first) for k in ("r2", "a2", "g1", "f0"))  # no url_key in the report
