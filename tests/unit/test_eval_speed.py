"""The search-speed diagnosis tool (M4c.7b; ADR-093): its bind quoting, its output reading, the product's statements
it times, and R-1's stop rule in its runner (``es_eval.speed``). No database: a session is a function of its script."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from es_eval.speed import (
    Step,
    bind_arg,
    check_settings,
    dense_statement,
    level_statement,
    parse_output,
    positional,
    run_steps,
    script,
)

from es.search.dense import scan_sql
from es.search.lexical import LexicalFilters, level_sql

SETTINGS = "@@settings\nes_api,on,0,30s\n@@end\n"


def test_a_bind_argument_is_single_quoted_with_quotes_doubled_and_backslashes_escaped() -> None:
    assert bind_arg("o'brien") == "'o''brien'"
    assert bind_arg("back\\slash") == "'back\\\\slash'"
    with pytest.raises(ValueError, match="line break"):
        bind_arg("two\nlines")


def test_the_timed_statements_are_the_products_own_with_positional_parameters() -> None:
    filters = LexicalFilters(window_start=datetime(2000, 1, 1, tzinfo=UTC))
    assert level_statement(1) == level_sql(filters, exclude_level1=False).replace("%(tq)s", "$1").replace(
        "%(lo)s", "$2"
    )
    assert level_statement(2) == positional(level_sql(filters, exclude_level1=True), ("tq", "lo", "level1"))
    assert "$3" in level_statement(2) and "$3" not in level_statement(1)
    assert dense_statement() == positional(scan_sql(filters), ("qv", "space", "lo", "c"))
    with pytest.raises(ValueError, match="unbound placeholder"):
        positional("SELECT %(a)s, %(b)s", ("a",))


def test_the_script_is_read_only_binds_every_value_and_caps_its_pause_under_the_limit() -> None:
    text = script([Step("q 1", "SELECT $1", ("x'y",))], limit_s=30)
    assert "SET default_transaction_read_only = on;" in text and "\\set ON_ERROR_STOP 1" in text
    assert "SET max_parallel_workers_per_gather = 0;" in text
    assert "BEGIN READ ONLY;" in text and "\\bind 'x''y' \\g" in text
    assert "x'y" not in text.replace("x''y", "")  # the value appears only bound
    assert re.search(r"pg_sleep\(least\(.*, 27\.0\)\)", text)
    kept = script([Step("q 1", "SELECT 1")], limit_s=30, parallel=None, pause=False)
    assert "max_parallel_workers_per_gather =" not in kept and "pg_sleep" not in kept


def test_the_output_gives_rows_and_times_and_an_unclosed_marker_is_the_failed_statement() -> None:
    out = parse_output(
        SETTINGS
        + "@@q 1\na,1\nb,2\nTime: 12.5 ms\n!!status ok\n@@end\n"
        + '@@q 2\n"[{""Plan"":\n {}}]"\nTime: 3.0 ms\n!!status ok\n@@end\n'
        + "@@q 3\nTime: 30001.0 ms\nERROR:  canceling statement due to statement timeout\n"
    )
    assert out.settings == ["es_api", "on", "0", "30s"]
    assert out.rows["q 1"] == [["a", "1"], ["b", "2"]] and out.ms["q 1"] == 12.5
    assert out.rows["q 2"] == [['[{"Plan":\n {}}]']]  # a cell across lines (an EXPLAIN's JSON)
    assert out.failed == {"q 3": "stopped"} and "q 3" not in out.ms


def test_a_session_that_is_not_read_only_or_has_other_parallel_workers_is_refused() -> None:
    check_settings(["es_api", "on", "0", "30s"])
    check_settings(["es_api", "on", "1", "30s"], parallel=None)
    with pytest.raises(SystemExit):
        check_settings(["es_api", "off", "0", "30s"])
    with pytest.raises(SystemExit):
        check_settings(["es_api", "on", "1", "30s"])


class FakeSite:
    """psql on a database where the tagged steps in ``fail`` are cancelled; every other step takes 5 ms."""

    def __init__(self, fail: set[str], unhealthy_after: int | None = None) -> None:
        self.fail, self.unhealthy_after = fail, unhealthy_after
        self.sessions: list[list[str]] = []
        self.sleeps: list[float] = []

    def session(self, text: str) -> str:
        tags = re.findall(r"^\\echo @@(?!settings|end)(.+)$", text, flags=re.MULTILINE)
        self.sessions.append(tags)
        out = [SETTINGS]
        for tag in tags:
            if tag in self.fail:
                out.append(f"@@{tag}\nERROR:  canceling statement due to statement timeout\n")
                break  # ON_ERROR_STOP ends the session
            out.append(f"@@{tag}\n1\nTime: 5.0 ms\n!!status ok\n@@end\n")
        return "".join(out)

    def healthy(self) -> bool:
        return self.unhealthy_after is None or len(self.sessions) < self.unhealthy_after


def _steps(n: int) -> list[Step]:
    return [Step(f"q {i}", "SELECT 1") for i in range(n)]


def test_all_steps_run_in_one_session_when_none_fails() -> None:
    site = FakeSite(set())
    out, record = run_steps(_steps(4), site.session, limit_s=30, sleep=site.sleeps.append, healthy=site.healthy)
    assert len(site.sessions) == 1 and set(out.ms) == {f"q {i}" for i in range(4)}
    assert record.stop == "done" and site.sleeps == []


def test_a_failed_step_ends_its_session_and_the_run_resumes_after_it_following_a_pause_of_the_limit() -> None:
    site = FakeSite({"q 1", "q 3"})
    out, record = run_steps(_steps(5), site.session, limit_s=30, sleep=site.sleeps.append, healthy=site.healthy)
    assert site.sessions == [["q 0", "q 1", "q 2", "q 3", "q 4"], ["q 2", "q 3", "q 4"], ["q 4"]]
    assert site.sleeps == [30, 30]
    assert set(out.ms) == {"q 0", "q 2", "q 4"} and set(out.failed) == {"q 1", "q 3"}
    assert record.stop == "done"  # failures apart are not "in a row"


def test_two_failed_steps_in_a_row_stop_the_run() -> None:
    site = FakeSite({"q 1", "q 2"})
    out, record = run_steps(_steps(5), site.session, limit_s=30, sleep=site.sleeps.append, healthy=site.healthy)
    assert site.sessions == [["q 0", "q 1", "q 2", "q 3", "q 4"], ["q 2", "q 3", "q 4"]]
    assert record.stop == "two failed in a row (q 1, q 2)"
    assert "q 3" not in out.ms and site.sleeps == [30]


def test_an_unhealthy_site_stops_the_run_before_its_next_session() -> None:
    site = FakeSite({"q 1"}, unhealthy_after=1)
    _out, record = run_steps(_steps(5), site.session, limit_s=30, sleep=site.sleeps.append, healthy=site.healthy)
    assert len(site.sessions) == 1 and record.stop == "unhealthy"


def test_a_session_that_ends_early_without_an_error_is_reported_incomplete() -> None:
    def truncated(text: str) -> str:
        return SETTINGS + "@@q 0\n1\nTime: 5.0 ms\n!!status ok\n@@end\n"

    _out, record = run_steps(_steps(3), truncated, limit_s=30, sleep=lambda _s: None, healthy=lambda: True)
    assert record.stop == "incomplete after q 0"


def test_a_statement_longer_than_the_in_session_pause_gets_the_rest_after_its_session() -> None:
    def slow(text: str) -> str:
        return SETTINGS + "@@q 0\n1\nTime: 29000.0 ms\n!!status ok\n@@end\n"

    sleeps: list[float] = []
    run_steps(_steps(1), slow, limit_s=30, sleep=sleeps.append, healthy=lambda: True)
    assert sleeps == [pytest.approx(2.0)]  # 29 s, of which 27 s were paused in the session


def test_a_failure_on_the_last_step_ends_the_run_without_a_pause() -> None:
    site = FakeSite({"q 2"})
    _out, record = run_steps(_steps(3), site.session, limit_s=30, sleep=site.sleeps.append, healthy=site.healthy)
    assert site.sleeps == [] and record.failed == ["q 2"] and record.stop == "done"


def test_a_session_with_another_statement_limit_is_refused() -> None:
    check_settings(["es_api", "on", "0", "30s"], limit_s=30)
    check_settings(["es_api", "on", "0", "1min"], limit_s=60)
    with pytest.raises(SystemExit):
        check_settings(["es_api", "on", "0", "5s"], limit_s=30)


def test_the_marker_comes_before_the_transaction_and_tags_are_unique_words() -> None:
    text = script([Step("q 1", "SELECT 1", prelude=("SET LOCAL work_mem = '256MB'",))], limit_s=30)
    assert text.index("\\echo @@q 1") < text.index("BEGIN READ ONLY;") < text.index("SET LOCAL work_mem")
    assert "\\bind 'two  spaces' \\g" in script([Step("q 1", "SELECT $1", ("two  spaces",))], limit_s=30)  # verbatim
    for steps in ([Step("q 1"), Step("q 1")], [Step("q\n\\! ls")], [Step("end")]):
        with pytest.raises(ValueError, match="unique words"):
            script(steps, limit_s=30)
