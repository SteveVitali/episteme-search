"""The Anthropic key check (M4c.7d; Q-120; ADR-098; spec Part 09 §9.11's ``anthropic-key-refused``; §9.8 and
REQ-D1-15 unchanged; Part 06 §6.10, §6.11; REQ-C4-01). Tier 1: the door's statuses through FakeClaude's transport, the
suspended case, a tick and its single bridged line, and the key in no log. The owner row's claim is SQL:
``tests/db/test_key_check.py``."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest

from es.clock import FakeClock
from es.llm import client, key_check
from es.llm.builder import CountRequest, key_check_request
from es.llm.client import CLAUDE, Claude, KeyCheckResult, sdk_over
from es.llm.key_check import CHECK, KeyCheck
from es.llm.suspension import AlwaysAvailable, Suspension
from es.obs.ops_alert import AlertBridge
from es.vendors.pinned import pinned_async_client_v2
from tests.fakes.claude import COUNT, FakeClaude, Reply, failure
from tests.support.claude import SETTINGS

SENTINEL = "sentinel-key-" + "q" * 24  # no vendor's shape, so no key-shaped literal is committed
NOW = datetime(2027, 1, 2, 7, 0, tzinfo=UTC)
REQUEST = key_check_request(SETTINGS)


def _claude(fake: FakeClaude, sent: list[str | None] | None = None) -> Claude:
    async def answer(request: httpx2.Request) -> httpx2.Response:
        (sent if sent is not None else []).append(request.headers.get("authorization"))
        return await fake._answer(request)

    transport = httpx2.MockTransport(answer)
    claude = Claude(_no_database, lambda: sdk_over(pinned_async_client_v2(CLAUDE.pin, inner=transport), SENTINEL))
    claude.suspension = AlwaysAvailable()
    return claude


@asynccontextmanager
async def _no_database() -> AsyncIterator[Any]:
    raise OSError("no database in tier 1")
    yield  # pragma: no cover


def _check(*replies: Reply) -> KeyCheckResult:
    return asyncio.run(_claude(FakeClaude(count_replies=list(replies))).check_key(REQUEST))


def test_the_request_is_the_ask_route_one_fixed_word_and_no_document() -> None:
    request = REQUEST.request
    assert (request.route, request.model, request.documents, request.user_text) == ("ask", SETTINGS.model, (), "ping")
    fake = FakeClaude()
    assert asyncio.run(_claude(fake).check_key(REQUEST)) == KeyCheckResult("ok", 200)
    assert [b["messages"] for b in fake.bodies(COUNT)] == [[{"role": "user", "content": "ping"}]]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (failure(401, "authentication_error"), KeyCheckResult("refused", 401)),
        (failure(403, "permission_error"), KeyCheckResult("refused", 403)),
        *((failure(s, k), KeyCheckResult("unknown", s)) for s, k in [(400, "invalid_request_error"),
          (429, "rate_limit_error"), (500, "api_error"), (504, "timeout_error"), (529, "overloaded_error")]),
        (Reply(error=httpx2.ConnectError("synthetic")), KeyCheckResult("unknown")),
        (Reply(error=httpx2.ReadTimeout("synthetic")), KeyCheckResult("unknown")),
        # REQ-C4-22: the spend refusal keeps its own path (the block; unwritten here) and is not a key refusal
        (failure(429, "rate_limit_error", code="enforced_spend_limit_reached"), KeyCheckResult("unknown")),
    ],
)  # fmt: skip
def test_401_and_403_are_refused_and_every_other_outcome_is_unknown(reply: Reply, expected: KeyCheckResult) -> None:
    assert _check(reply) == expected


def test_the_check_gives_up_at_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.KEY_CHECK_TIMEOUT_S == 10.0 and client.COUNT_TIMEOUT_S == 2.0
    monkeypatch.setattr(client, "KEY_CHECK_TIMEOUT_S", 0.05)
    assert _check(Reply(hold=asyncio.Event())) == KeyCheckResult("unknown")


def test_no_call_while_the_ask_feature_is_suspended() -> None:
    class Suspended:
        async def state(self, feature: str) -> Suspension:
            return Suspension("suspended", NOW + timedelta(days=1))

    fake = FakeClaude()
    claude = _claude(fake)
    claude.suspension = Suspended()
    assert asyncio.run(claude.check_key(REQUEST)) == KeyCheckResult("suspended") and fake.calls == []


# ---- a tick: the claim won or lost, the alert line, the loop ------------------------------------------------------


class Tick(KeyCheck):
    """A process whose claims are ``wins``, in order; the row's state writes are kept in ``states``."""

    def __init__(self, checker: Any, wins: list[bool], **kwargs: Any) -> None:
        self.states: list[str] = []

        @asynccontextmanager
        async def connect() -> AsyncIterator[Any]:
            class Conn:
                async def execute(_self, sql: str, params: dict[str, Any]) -> None:
                    assert sql == key_check.STATE_SQL
                    self.states.append(params["state"])

            yield Conn()

        super().__init__(connect, checker, REQUEST, **kwargs)
        self.wins = wins

    async def claim(self) -> bool:
        return self.wins.pop(0)


class Checker:
    def __init__(self, *results: KeyCheckResult) -> None:
        self.results, self.calls = list(results), 0

    async def check_key(self, request: CountRequest) -> KeyCheckResult:
        self.calls += 1
        return self.results.pop(0)


def _bridged(clock: FakeClock) -> tuple[io.StringIO, AlertBridge]:
    stream = io.StringIO()
    bridge = AlertBridge("api", stream, clock)
    logging.getLogger(key_check.__name__).addHandler(bridge)
    return stream, bridge


def test_a_refused_key_writes_one_ops_alert_line_a_second_within_the_hour_none_and_no_other_state_any() -> None:
    clock = FakeClock(NOW)
    stream, bridge = _bridged(clock)
    results = [KeyCheckResult("refused", 401), KeyCheckResult("refused", 401), KeyCheckResult("refused", 403)]
    quiet = [KeyCheckResult("ok", 200), KeyCheckResult("unknown", 529), KeyCheckResult("suspended")]
    tick = Tick(Checker(*quiet, *results), wins=[True] * 6)
    try:
        for _ in quiet:
            asyncio.run(tick.tick())
        assert stream.getvalue() == ""
        asyncio.run(tick.tick())
        clock.advance(timedelta(minutes=55))
        asyncio.run(tick.tick())
        assert [(json.loads(x)["check"], json.loads(x)["half"]) for x in stream.getvalue().splitlines()] == [
            (CHECK, "api")
        ]  # the second is throttled
        clock.advance(timedelta(minutes=70))
        asyncio.run(tick.tick())
        assert len(stream.getvalue().splitlines()) == 2  # ADR-096's doubling: the next after 1 h
    finally:
        logging.getLogger(key_check.__name__).removeHandler(bridge)
    assert tick.states == ["ok", "unknown", "suspended", "refused", "refused", "refused"]


def test_a_process_that_does_not_win_the_row_makes_no_call() -> None:
    checker = Checker(KeyCheckResult("ok", 200))
    tick = Tick(checker, wins=[False, True])
    assert asyncio.run(tick.tick()) is None and checker.calls == 0
    assert asyncio.run(tick.tick()) == KeyCheckResult("ok", 200) and checker.calls == 1


def test_a_failed_tick_is_a_warning_with_its_class_and_the_loop_goes_on(caplog: pytest.LogCaptureFixture) -> None:
    class Broken(Tick):
        async def claim(self) -> bool:
            if not self.wins.pop(0):
                raise asyncio.CancelledError
            raise OSError(SENTINEL)

    with caplog.at_level(logging.WARNING, logger=key_check.__name__), pytest.raises(asyncio.CancelledError):
        asyncio.run(Broken(Checker(), wins=[True, False], every_s=0).run())
    assert [r.getMessage() for r in caplog.records] == ["anthropic key check not run (OSError)"]


def test_may_check_follows_the_real_client_rule(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from es.config.secrets import SECRETS_DIR_ENV
    from es.config.settings import Settings

    monkeypatch.setenv(SECRETS_DIR_ENV, str(tmp_path))
    production = Settings("postgresql://es_api@127.0.0.1:1/es", mode="production")
    assert key_check.may_check(production) is False  # ES_MODE=test in the session's environment
    monkeypatch.setenv("ES_MODE", "production")
    assert key_check.may_check(production) is False  # no es-anthropic file
    (tmp_path / CLAUDE.secret).write_text("unread")
    assert key_check.may_check(production) is True
    assert not any(key_check.may_check(Settings(production.database_url, mode=m)) for m in ("test", "drill"))
    from es.api.app import _key_check  # the api's lifespan starts it only where the rule allows (ADR-098)

    pool: Any = Pool()
    assert isinstance(_key_check(production, pool, object()), KeyCheck)
    assert _key_check(production, pool, None) is None  # no Claude client
    monkeypatch.setenv("ES_MODE", "test")
    assert _key_check(production, pool, object()) is None


class Pool:
    def connection(self) -> Any:
        raise AssertionError("no connection at construction")


# ---- the key never reaches a log -----------------------------------------------------------------------------------


def test_a_sentinel_key_appears_in_no_log_record_alert_line_or_exception_text(caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock(NOW)
    stream, bridge = _bridged(clock)
    replies = [failure(401, "authentication_error", SENTINEL), failure(403, "permission_error", SENTINEL),
               failure(500, "api_error", SENTINEL), Reply(error=httpx2.ConnectError(SENTINEL))]  # fmt: skip
    sent: list[str | None] = []
    claude = _claude(FakeClaude(count_replies=replies), sent)
    results = []
    try:
        with caplog.at_level(logging.DEBUG):
            for _ in range(5):
                results.append(asyncio.run(Tick(claude, wins=[True]).tick()))
                clock.advance(timedelta(hours=3))
    finally:
        logging.getLogger(key_check.__name__).removeHandler(bridge)
    assert [r.state for r in results if r] == ["refused", "refused", "unknown", "unknown", "ok"]
    assert sent == [f"Bearer {SENTINEL}"] * 5  # the sentinel was the key sent
    texts = [r.getMessage() for r in caplog.records] + [r.exc_text or "" for r in caplog.records]
    texts += [str(r.args) for r in caplog.records] + [stream.getvalue()] + [repr(r) for r in results]
    assert not any(SENTINEL in text for text in texts) and len(stream.getvalue().splitlines()) == 2
    assert all(logging.getLogger(n).level == logging.WARNING for n in ("anthropic", "httpx2", "httpcore2"))  # §6.11
