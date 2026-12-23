"""``GET /healthz`` per state (Part 09 §9.9; Part 03 §3.11.2 "Serving"; REQ-D1-26), on a fake pool."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest

from es.config.settings import Settings, SettingsError
from es.ops.health import HealthCheck
from tests.support.api import client, fixture_app

RELEASE = "sha256:" + "a" * 64


class _Conn:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self.row = row

    async def execute(self, sql: str) -> _Conn:
        assert "instance_state" in sql and "schedules" in sql  # one statement on the api's pool
        return self

    async def fetchone(self) -> tuple[Any, ...]:
        return self.row


def _connect(row: tuple[Any, ...] | Exception) -> Any:
    @asynccontextmanager
    async def connect(timeout: float) -> AsyncIterator[_Conn]:
        assert timeout <= 2.0
        if isinstance(row, Exception):
            raise row
        yield _Conn(row)

    return connect


def _get(check: HealthCheck | None, address: str | None = None) -> Any:
    """A request through the proxy (https), from ``address`` (a global one is echoed) or Starlette's test peer."""
    return client(fixture_app(health=check), key=None, address=address, scheme="https").get("/healthz")


def _ready(row: tuple[Any, ...] | Exception) -> HealthCheck:
    check = HealthCheck(_connect(row), RELEASE)
    check.ready = True
    return check


def test_gate_open_with_postgres_answering_is_200_with_the_tables_fields_and_no_store() -> None:
    response = _get(_ready(({"state": "open", "reason": "", "at": "x"}, 42, 3600)), address="8.8.8.8")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert list(response.json()) == ["status", "release", "worker_heartbeat_age_s", "ingest_lag_s", "client_ip"]
    assert response.json() == {"status": "ok", "release": RELEASE, "worker_heartbeat_age_s": 42, "ingest_lag_s": 3600,
                               "client_ip": "8.8.8.8"}  # fmt: skip
    assert '"status":"ok"' in response.text  # what the uptime check matches


def test_a_stale_worker_or_late_ingest_does_not_change_the_status() -> None:
    response = _get(_ready(({"state": "open"}, 86400, None)))
    assert response.status_code == 200
    assert response.json()["worker_heartbeat_age_s"] == 86400 and response.json()["ingest_lag_s"] is None
    assert response.json()["client_ip"] is None  # Starlette's test peer is no address


@pytest.mark.parametrize(
    ("check", "state"),
    [
        (None, "starting"),  # an application built without the check
        (HealthCheck(_connect(({"state": "open"}, 1, 1)), RELEASE), "starting"),  # the pool is not open yet
        (_ready((None, None, None)), "starting"),  # the gate has not run on this database
        (_ready(({"state": "closed", "reason": "restore"}, 1, 1)), "gate closed"),
        (_ready(psycopg.OperationalError("connection refused")), "database unreachable"),
    ],
)
def test_every_other_state_is_the_503_problem_naming_it(check: HealthCheck | None, state: str) -> None:
    response = _get(check)
    assert response.status_code == 503
    body = response.json()
    assert body["type"].endswith("/service-unavailable") and body["detail"] == state
    assert response.headers["retry-after"] == str(body["retry_after"])
    assert "refused" not in response.text  # no error text of the database reaches the body


def test_no_body_holds_a_secret_and_the_route_is_outside_v1_and_openapi() -> None:
    app = fixture_app(health=_ready(({"state": "open"}, 1, 1)))
    assert "/healthz" not in app.openapi()["paths"]
    text = _get(_ready(({"state": "open"}, 1, 1))).text
    for marker in ("esk_", "Bearer", "password", "key"):
        assert marker not in text


def test_the_release_is_the_app_digest_compose_passes() -> None:
    assert Settings.from_env({"ES_DATABASE_URL": "postgresql://x@db/es", "ES_RELEASE": RELEASE}).release == RELEASE
    assert Settings.from_env({"ES_DATABASE_URL": "postgresql://x@db/es"}).release is None
    with pytest.raises(SettingsError):
        Settings.from_env({"ES_DATABASE_URL": "postgresql://x@db/es", "ES_RELEASE": "latest"})
    from tests.unit.test_compose import RELEASE_ENV, compose_config

    api = compose_config("compose.prod.yaml")["services"]["api"]
    assert api["environment"]["ES_RELEASE"] == RELEASE_ENV["ES_APP_DIGEST"]


def test_a_hung_database_answers_database_unreachable_within_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server that accepts and never answers: the whole read is bounded, so the uptime check (10 s) sees the 503."""
    import asyncio
    import time

    from es.ops import health

    monkeypatch.setattr(health, "DB_TIMEOUT_S", 0.2)

    @asynccontextmanager
    async def hangs(timeout: float) -> AsyncIterator[_Conn]:
        await asyncio.sleep(30)
        yield _Conn(())

    check = HealthCheck(hangs, RELEASE)
    check.ready = True
    started = time.monotonic()
    response = _get(check)
    assert response.status_code == 503 and response.json()["detail"] == "database unreachable"
    assert time.monotonic() - started < 5


def test_healthz_does_not_wait_on_the_console_status_line() -> None:
    """The console's status line reads the database on every page outside /v1; /healthz skips it (its own read is the
    bounded one)."""

    class Hanging:
        async def text(self) -> str:
            raise AssertionError("the status line was read for /healthz")

    response = client(fixture_app(health=_ready(({"state": "open"}, 1, 1)), status=Hanging()), key=None,
                      scheme="https").get("/healthz")  # fmt: skip
    assert response.status_code == 200
