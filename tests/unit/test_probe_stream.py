"""The probe stream (Part 09 §9.9 "Probe stream", check 6; REQ-D1-16): 100 s of SSE under ``probe_key`` with no gap
over 15 s; every other request the 404 of an unknown path; outside ``/v1``, OpenAPI, quotas and the usage ledger.

The 100 s run in real time is ``es-probe``'s check 6 against the ``tls internal`` Compose stack
(``tests/images/test_deploy_compose.py``); here a recorded sleep stands in for the clock.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from es.api.app import production_app
from es.config.secrets import SECRET_FILES, SecretFiles
from es.config.settings import Settings
from es.console.legal import INVENTED_VALUES
from es.ops.probe_stream import (
    DONE,
    DURATION_S,
    KEEP_ALIVE,
    KEEP_ALIVE_S,
    OPENING,
    PROBE_KEY_FILE,
    PROBE_PATH,
    probe_route,
)  # fmt: skip
from tests.support.api import client, fixture_app
from tests.support.documents import FIXTURE_DOCUMENT, wire

app_module = importlib.import_module("es.api.app")  # not `es.api.app`, the lazy application attribute

KEY = b"probe-" + b"k" * 58


def _instant(app: Any, key: bytes | None, sleeps: list[float] | None = None) -> Any:
    """``app`` with its probe route rebuilt on a sleep that records each pause and returns at once."""

    async def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    routes = app.router.routes
    (index,) = [i for i, r in enumerate(routes) if getattr(r, "path", None) == PROBE_PATH]
    routes[index] = probe_route(key, sleep)
    return app


def test_the_stream_runs_100_s_with_no_gap_over_15_s_and_ends_with_done() -> None:
    sleeps: list[float] = []
    app = _instant(fixture_app(probe_key=KEY), KEY, sleeps)
    response = client(app, key=None).get(PROBE_PATH, headers={"Authorization": f"Bearer {KEY.decode()}"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream"
    assert response.headers["cache-control"] == "no-store, no-transform"
    assert response.content == OPENING + KEEP_ALIVE * (DURATION_S // KEEP_ALIVE_S) + DONE
    assert sum(sleeps) == DURATION_S == 100  # the opening at 0 s, then a frame after each pause, done at 100 s
    assert max(sleeps) == KEEP_ALIVE_S <= 15


def _unknown(app: Any, method: str = "GET", path: str = "/internal/nothing-here", **headers: str) -> Any:
    return client(app, key=None).request(method, path, headers=headers)


@pytest.mark.parametrize(
    ("method", "headers"),
    [
        ("GET", {}),
        ("GET", {"Authorization": "Bearer wrong"}),
        ("GET", {"Authorization": f"Basic {KEY.decode()}"}),
        ("GET", {"Authorization": f"Bearer {KEY.decode()}x"}),
        ("POST", {"Authorization": f"Bearer {KEY.decode()}"}),
        ("HEAD", {"Authorization": f"Bearer {KEY.decode()}"}),
    ],
)
def test_any_other_request_gets_the_404_of_an_unknown_path(method: str, headers: dict[str, str]) -> None:
    app = fixture_app(probe_key=KEY)
    refused = _unknown(app, method, PROBE_PATH, **headers)
    unknown = _unknown(app, method, **headers)
    assert refused.status_code == unknown.status_code == 404
    assert refused.headers.get("content-type") == unknown.headers.get("content-type")
    assert "allow" not in refused.headers
    if method != "HEAD":
        strip = ("request_id", "instance")
        assert {k: v for k, v in refused.json().items() if k not in strip} == {
            k: v for k, v in unknown.json().items() if k not in strip
        }


def test_without_a_key_the_route_answers_only_404() -> None:
    app = fixture_app()  # no probe_key: an api started without it (the local stack)
    assert _unknown(app, "GET", PROBE_PATH, Authorization="Bearer ").status_code == 404
    assert _unknown(app, "GET", PROBE_PATH, Authorization=f"Bearer {KEY.decode()}").status_code == 404


def test_the_route_is_outside_v1_openapi_and_the_metered_chain() -> None:
    """No operation in the document, no registry entry, no quota step and no usage ledger row: a meter that records
    every call sees none for a full stream."""
    calls: list[str] = []

    class Meter:
        async def daily_quota(self, ctx: Any) -> None:
            calls.append("quota")

        async def settle(self, ctx: Any) -> None:
            calls.append("settle")

    app = _instant(fixture_app(probe_key=KEY, metering=Meter()), KEY)
    assert PROBE_PATH not in app.openapi()["paths"] and not PROBE_PATH.startswith("/v1")
    assert PROBE_PATH not in {entry.path for entry in app.state.es.registry}
    response = client(app, key=None).get(PROBE_PATH, headers={"Authorization": f"Bearer {KEY.decode()}"})
    assert response.status_code == 200 and response.content.endswith(DONE)
    assert calls == []
    assert client(app).get(f"/v1/documents/{wire(FIXTURE_DOCUMENT)}").status_code == 200
    assert calls == ["quota", "settle"]  # the same meter, live on a metered /v1 read


def test_production_reads_probe_key_through_the_secret_file_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``es-app-keys.probe_key`` from the path table (§9.8), read by the one reader for the api alone, and handed to
    the route; without the file the api still starts, with a route that is 404 only."""
    keys: list[bytes | None] = []
    original = app_module.probe_route

    def recording(key: bytes | None, *args: Any) -> Any:
        keys.append(key)
        return original(key, *args)

    monkeypatch.setattr(app_module, "probe_route", recording)
    settings = Settings(database_url="postgresql://es_api@127.0.0.1:1/es", mode="production")
    for name, value in {"es-app-keys.ip_key": b"k", "es-app-keys.webhook_master": b"m", "es-app-keys.cursor_key": b"c",
                        "es-app-keys.cookie_key": b"o", "es-app-keys.identity_key": b"i"}.items():  # fmt: skip
        (tmp_path / name).write_bytes(value * 32)
    (tmp_path / "es-legal").write_text(json.dumps(INVENTED_VALUES))
    production_app(settings, SecretFiles("production", tmp_path))
    (tmp_path / PROBE_KEY_FILE).write_bytes(KEY + b"\n")
    production_app(settings, SecretFiles("production", tmp_path))
    assert keys == [None, KEY]
    assert SECRET_FILES[PROBE_KEY_FILE].consumers == ("api",)


def test_no_frame_refusal_or_log_line_carries_the_key_or_a_secret(caplog: pytest.LogCaptureFixture) -> None:
    """The canary case of each method of the route (§11.5.2, `tests/canary/coverage.py`): the stream's frames are
    fixed bytes, a refusal is the unknown path's problem, and neither they nor a log line echo the bearer key."""
    caplog.set_level("DEBUG")
    app = _instant(fixture_app(probe_key=KEY), KEY)
    (route,) = [r for r in app.router.routes if getattr(r, "path", None) == PROBE_PATH]
    assert route.methods >= {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
    for method in sorted(route.methods):
        for token in (KEY.decode(), "esk_" + "c" * 40, f"{KEY.decode()}x"):
            text = _unknown(app, method, PROBE_PATH, Authorization=f"Bearer {token}").text
            for marker in (KEY.decode(), "esk_", "Bearer", "password"):
                assert marker not in text, (method, marker)
    assert KEY.decode() not in caplog.text and "esk_" not in caplog.text
