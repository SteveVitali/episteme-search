"""A search 503 names its step and its cause's class in the api log, never the cause's text (M4c.7b D-4; ADR-093)."""

from __future__ import annotations

import logging

import psycopg
import pytest
from psycopg_pool import PoolTimeout

import es.api.registry  # noqa: F401 -- the route module is imported through the registry (its import order)
from es.api.problems import ProblemError
from es.api.routes.search import _unavailable
from es.search.query_embedding import RetrievalUnavailableError


@pytest.mark.parametrize(
    ("step", "exc", "cls"),
    [
        ("retrieval", RetrievalUnavailableError("OperationalError"), "RetrievalUnavailableError"),
        ("freeze", psycopg.errors.QueryCanceled("a query's text"), "QueryCanceled"),
        ("later page", PoolTimeout("a query's text"), "PoolTimeout"),
    ],
)
def test_the_503_logs_its_step_and_class(
    step: str, exc: BaseException, cls: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="es.api"):
        problem = _unavailable(step, exc)
    assert isinstance(problem, ProblemError)
    assert [r.getMessage() for r in caplog.records] == [f"database unavailable on EP-01 {step}: {cls}"]
    assert "text" not in caplog.text


def test_a_retrieval_failure_logs_the_class_of_its_cause(caplog: pytest.LogCaptureFixture) -> None:
    try:
        raise RetrievalUnavailableError("OperationalError") from psycopg.errors.QueryCanceled("a query's text")
    except RetrievalUnavailableError as exc:
        with caplog.at_level(logging.ERROR, logger="es.api"):
            _unavailable("retrieval", exc)
    assert [r.getMessage() for r in caplog.records] == ["database unavailable on EP-01 retrieval: QueryCanceled"]
