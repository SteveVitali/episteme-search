"""L1b and L2 in process, on a fake clock (spec Part 08 §8.5, Part 09 §9.6; REQ-F1-09, REQ-C6-17, REQ-F1-10; M1.2b AC-1,
AC-2). The zero-SQL legs run against Postgres in ``tests/db/test_limits_db.py``.

The application is ``fixture_app`` (an in-memory key store, a fixed fake clock, so no bucket refills unless a test moves
the clock) with test-only routes outside ``/v1`` for the classes whose routes come later (§8.5: anonymous pages,
``/auth/*``, public forms). Requests come from global addresses over ``https`` (a plain-HTTP request is refused by §9.6
before anything else; ``tests/db/test_leaks.py``). Addresses are from ordinary public ranges and name no one.
"""

from __future__ import annotations

import ipaddress
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from es.clock import FakeClock
from es.config.edge import EDGE_FILE, DeadlineSettings, EdgeConfigError, load_edge
from es.config.llm import LlmConfigError
from es.config.quotas import QUOTAS_FILE, QuotasError, load_quotas
from es.llm.limits import CallLimits, load_limits
from es.shell import limits
from es.shell.admission import AdmissionChain, AdmissionContext, Step
from es.shell.auth import AUTH, AuthOutcome
from es.shell.client_ip import ClientAddress
from es.shell.keys import secret_sha256
from es.shell.limits import (
    PER_IP,
    ApiRate,
    BoundedMap,
    PerIpLayer,
    RouteClasses,
    TokenBucket,
)
from tests.support.api import FIXTURE_KEY, NOW, assert_problem, fixture_app, fixture_key, fixture_keys
from tests.support.pins import REPO_ROOT

V4 = "81.2.69.160"
V4_OTHER = "81.2.69.161"
SHARED = "160.79.104.7"  # inside the seeded shared-egress range 160.79.104.0/21
DOC = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
EDGE = load_edge()


def _app(clock: FakeClock | None = None, **kwargs: Any) -> FastAPI:
    app = fixture_app(clock=clock or FakeClock(NOW), **kwargs)

    async def page(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    for path in ("/about", "/auth/github/start", "/keys/report-leak"):  # ahead of the console's routes (M4b.1)
        app.router.routes.insert(0, Route(path, page, methods=["GET", "POST"]))
    return app


def _client(app: FastAPI, address: str = V4) -> TestClient:
    return TestClient(app, client=(address, 40000), base_url="https://testserver", raise_server_exceptions=False)


def _auth(key: str = FIXTURE_KEY) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _first_refusal(responses: list[Any]) -> int | None:
    """The 1-based index of the first 429, or None."""
    return next((i + 1 for i, r in enumerate(responses) if r.status_code == 429), None)


# ---- token bucket and bounded map -----------------------------------------------------------------------------------


def test_a_token_bucket_holds_its_capacity_and_refills_at_its_rate() -> None:
    bucket = TokenBucket.full(3, 0.5, now=0.0)
    assert [bucket.take(0.0) for _ in range(4)] == [True, True, True, False]
    assert bucket.wait(0.0) == 2  # one token back after 2 s at 0.5 a second
    assert not bucket.take(1.9) and bucket.take(2.0)
    bucket.refill(1000.0)
    assert bucket.tokens == 3  # never above capacity


def test_a_bounded_map_drops_the_least_recently_seen() -> None:
    seen: BoundedMap[str, int] = BoundedMap(2)
    seen.put("a", 1)
    seen.put("b", 2)
    assert seen.get("a") == 1  # a is now the most recent
    seen.put("c", 3)
    assert "b" not in seen and list(seen) == ["a", "c"] and len(seen) == 2
    with pytest.raises(ValueError, match="at least one"):
        BoundedMap(0)


def test_every_l2_map_is_bounded_by_max_entries() -> None:
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    assert EDGE.l2.max_entries == 50_000  # §8.5's assumed bound, in configuration
    maps: list[BoundedMap[Any, Any]] = [layer._rate, layer._failed, layer._known, *layer._buckets.values()]
    assert {m.max_entries for m in maps} == {EDGE.l2.max_entries}
    small = PerIpLayer(EDGE.l1b, type(EDGE.l2)(EDGE.l2.throttles, 3, EDGE.l2.exemption_s), FakeClock(NOW))
    for n in range(5):
        ctx = _ctx(f"81.2.70.{n}", "/v1/versions")
        assert small.admit(ctx) is None
        small.finish(ctx, 200)
    assert len(small._rate) == 3 and len(small._buckets["unauthenticated"]) == 3


# ---- L1b ------------------------------------------------------------------------------------------------------------


def test_l1b_refuses_the_101st_request_in_10_seconds_with_retry_after() -> None:
    clock = FakeClock(NOW)
    with _client(_app(clock)) as client:
        responses = [client.get(DOC, headers=_auth()) for _ in range(101)]
        assert [r.status_code for r in responses[:100]] == [200] * 100
        body = assert_problem(responses[100], "rate-limited")
        assert "quota" not in body  # a per-IP throttle names no quota (§1.7)
        assert responses[100].headers["retry-after"] == str(body["retry_after"]) == "1"
        with _client(client.app, V4_OTHER) as other:  # type: ignore[arg-type]
            assert other.get(DOC, headers=_auth()).status_code == 200  # per address
        clock.advance(timedelta(seconds=1))  # 10 tokens a second come back
        assert [client.get(DOC, headers=_auth()).status_code for _ in range(11)] == [200] * 10 + [429]


def test_a_shared_egress_address_gets_four_times_l1b() -> None:
    assert ipaddress.ip_address(SHARED) in EDGE.l1b.shared_egress_cidrs[0]
    with _client(_app(), SHARED) as client:
        statuses = [client.get(DOC, headers=_auth()).status_code for _ in range(401)]
    assert statuses == [200] * 400 + [429]


def _ctx(address: str, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> AdmissionContext:
    ctx = AdmissionContext("r", method, path, b"", {k.lower(): v for k, v in (headers or {}).items()})  # as the app
    ctx.extras["client_ip"] = ClientAddress(ipaddress.ip_address(address))
    return ctx


def _knows(layer: PerIpLayer, *addresses: str, key: str = FIXTURE_KEY) -> None:
    """``key`` authenticated from each address just now (the exemption map), as after a client's first 200."""
    for address in addresses:
        layer._known.put((ClientAddress(ipaddress.ip_address(address)).group, secret_sha256(key)), NOW.timestamp())


def test_l1b_ip_inflight_holds_32_requests_and_a_shared_address_128() -> None:
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    _knows(layer, V4, SHARED)  # a known key: the failed-auth reservation does not apply
    held = [_ctx(V4, DOC, headers=_auth()) for _ in range(32)]
    assert all(layer.admit(c) is None for c in held)
    refused = _ctx(V4, DOC, headers=_auth())
    refusal = layer.admit(refused)
    assert refusal is not None and refusal.limit == "ip_inflight" and refusal.retry_after == 1
    layer.finish(refused, 429)
    assert layer.inflight(V4) == 32  # a refused request held no slot
    layer.finish(held[0], 200)
    assert layer.admit(_ctx(V4, DOC, headers=_auth())) is None
    shared = [_ctx(SHARED, DOC, headers=_auth()) for _ in range(129)]
    assert [layer.admit(c) is None for c in shared] == [True] * 128 + [False]
    for ctx in shared:
        layer.finish(ctx, None)  # a client gone before its response still releases the slot
    assert layer.inflight(SHARED) == 0


def test_a_non_global_caller_skips_every_per_ip_layer() -> None:
    with TestClient(_app(), client=("10.1.2.3", 40000), raise_server_exceptions=False) as client:
        assert [client.get("/v1/versions").status_code for _ in range(150)] == [200] * 150
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    ctx = AdmissionContext("r", "GET", "/v1/versions", b"", {})
    ctx.extras["client_ip"] = None
    assert layer.admit(ctx) is None and PER_IP not in ctx.extras


# ---- L2: the per-class thresholds (REQ-C6-17's acceptance) ----------------------------------------------------------


def test_the_61st_unauthenticated_v1_request_ep_16_included_is_refused() -> None:
    with _client(_app()) as client:
        responses = [client.get("/v1/versions") for _ in range(61)]
    assert _first_refusal(responses) == 61
    assert_problem(responses[60], "rate-limited")
    assert int(responses[60].headers["retry-after"]) >= 1


def test_an_unauthenticated_request_to_an_authenticated_endpoint_counts_too() -> None:
    with _client(_app()) as client:
        responses = [client.get(DOC) for _ in range(61)]  # each a 401 unauthenticated, without a credential
    assert [r.status_code for r in responses[:60]] == [401] * 60
    assert _first_refusal(responses) == 61


def test_the_61st_anonymous_page_is_refused_with_a_plain_page() -> None:
    with _client(_app()) as client:
        responses = [client.get("/about") for _ in range(61)]
        assert _first_refusal(responses) == 61
        refused = responses[60]
        assert refused.headers["content-type"].startswith("text/plain")
        assert int(refused.headers["retry-after"]) >= 1 and refused.headers["episteme-request-id"]
        session = {"Cookie": "__Host-es_session=abc"}  # a request with a session is not anonymous
        assert [client.get("/about", headers=session).status_code for _ in range(5)] == [200] * 5


def test_the_21st_auth_request_in_10_minutes_is_refused() -> None:
    clock = FakeClock(NOW)
    with _client(_app(clock)) as client:
        responses = [client.get("/auth/github/start") for _ in range(21)]
        assert _first_refusal(responses) == 21 and int(responses[20].headers["retry-after"]) == 30
        clock.advance(timedelta(seconds=30))  # 20 per 600 s: one back every 30 s
        assert [client.get("/auth/github/start").status_code for _ in range(2)] == [200, 429]


def test_the_6th_public_form_post_in_an_hour_is_refused() -> None:
    with _client(_app()) as client:
        posts = [client.post("/keys/report-leak") for _ in range(6)]
        assert _first_refusal(posts) == 6
        assert client.get("/keys/report-leak").status_code == 200  # the page is an anonymous page, not a form post


def test_the_121st_4xx_is_refused_and_l2_429s_do_not_count() -> None:
    with _client(_app(), SHARED) as client:  # 4 x L1b, so the 4xx throttle is reached first
        # 404s with a valid credential: in no arrival class, so only the 4xx throttle counts them
        responses = [client.get("/v1/nothing-here", headers=_auth()) for _ in range(121)]
        assert [r.status_code for r in responses[:120]] == [404] * 120
        assert_problem(responses[120], "rate-limited")
        assert all(client.get(DOC, headers=_auth()).status_code == 429 for _ in range(5))
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    for _ in range(60):  # spend the unauthenticated bucket (from a shared address: L1b stays out of the way)
        ctx = _ctx(SHARED, "/v1/versions")
        assert layer.admit(ctx) is None
        layer.finish(ctx, 200)
    for _ in range(200):  # 200 L2 429s
        ctx = _ctx(SHARED, "/v1/versions")
        refusal = layer.admit(ctx)
        assert refusal is not None and refusal.limit == "unauthenticated"
        layer.finish(ctx, 429)
    assert layer._bucket("client_errors", SHARED, NOW.timestamp()).tokens == 120
    ctx = _ctx(SHARED, DOC, headers=_auth())
    assert layer.admit(ctx) is None  # the 4xx throttle did not count them
    layer.finish(ctx, 429)  # an api_rate 429 (not L1b or L2) does count
    assert layer._bucket("client_errors", SHARED, NOW.timestamp()).tokens == 119


# ---- the failed-auth throttle and its exemption (REQ-C6-17, REQ-F1-10) ---------------------------------------------


def test_bad_keys_get_429_after_30_and_a_known_key_is_exempt() -> None:
    keys = fixture_keys()
    revoked_known = fixture_key(900)
    keys.add(revoked_known)
    app = _app(keys=keys)
    with _client(app) as client:
        assert client.get(DOC, headers=_auth()).status_code == 200  # FIXTURE_KEY is now known from this address
        assert client.get(DOC, headers=_auth(revoked_known)).status_code == 200
        del keys.records[secret_sha256(revoked_known)]  # revoked: the lookup no longer finds it
        lookups = keys.lookups
        bad = [client.get(DOC, headers=_auth(fixture_key(1000 + n))) for n in range(31)]
        assert [r.status_code for r in bad[:30]] == [401] * 30
        assert_problem(bad[30], "rate-limited")
        assert keys.lookups == lookups + 30  # the 31st reached no lookup
        assert client.get(DOC, headers=_auth()).status_code == 200  # a known key: exempt
        assert client.get(DOC, headers=_auth(fixture_key(5000))).status_code == 429  # an unknown key
        assert client.get(DOC, headers=_auth(revoked_known)).status_code == 401  # known, revoked: the lookup ran
        assert client.get(DOC, headers=_auth("esk_malformed")).status_code == 429  # a malformed key is never known
        assert client.get("/v1/versions").status_code == 200  # no credential: not the failed-auth throttle
        with _client(app, V4_OTHER) as other:  # another address is not blocked
            assert other.get(DOC, headers=_auth(fixture_key(6000))).status_code == 401


def test_the_failed_auth_block_lasts_60_seconds_and_the_exemption_10_minutes() -> None:
    clock = FakeClock(NOW)
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, clock)
    from es.shell.auth import AUTH, AuthOutcome

    def request(key: str, status: int, *, authenticated: bool = False) -> int | None:
        ctx = _ctx(V4, DOC, headers=_auth(key))
        refusal = layer.admit(ctx)
        if refusal is not None:
            layer.finish(ctx, 429)
            return refusal.retry_after
        ctx.extras[AUTH] = AuthOutcome(credential=True, key=object() if authenticated else None)  # type: ignore[arg-type]
        layer.finish(ctx, status)
        return None

    assert request(FIXTURE_KEY, 200, authenticated=True) is None
    assert all(request(fixture_key(n), 401) is None for n in range(30))
    assert request(fixture_key(99), 401) == 60
    clock.advance(timedelta(seconds=59))
    assert request(fixture_key(99), 401) == 1
    assert request(FIXTURE_KEY, 200, authenticated=True) is None  # exempt; and the success refreshes the entry
    clock.advance(timedelta(seconds=1))  # the block is over, and 60 s at 0.5 a second refilled the bucket
    assert request(fixture_key(98), 401) is None
    clock.advance(timedelta(seconds=601))
    for n in range(30):
        request(fixture_key(200 + n), 401)
    assert request(FIXTURE_KEY, 200, authenticated=True) is not None  # 10 minutes since its last success: not exempt


# ---- route classes and configuration --------------------------------------------------------------------------------


def test_route_classes() -> None:
    routes = RouteClasses()

    def name(path: str, method: str = "GET", *, credential: bool = False, cookie: str = "") -> str | None:
        ctx = AdmissionContext("r", method, path, b"", {"cookie": cookie} if cookie else {})
        return routes.classify(ctx, credential=credential)

    assert name("/v1/versions") == "unauthenticated" and name("/v1/documents/x", credential=True) is None
    assert name("/auth") == name("/auth/github/callback") == name("/auth/x", "POST") == "auth"
    assert name("/authors") == "anonymous_pages"  # not under /auth/
    assert name("/keys/report-leak", "POST") == "public_forms"
    assert name("/keys/report-leak") == name("/feed.xml") == name("/static/site.css") == "anonymous_pages"
    assert name("/docs", cookie="theme=dark; __Host-es_session=abc") is None
    assert name("/docs", cookie="__Host-es_session_x=abc") == "anonymous_pages"
    assert name("/signup/accept", "POST") is None  # a session form: bounded by its own GCRA classes (M4b.1)


def test_the_edge_file_holds_9_6_and_8_5_values() -> None:
    l1b, l2 = EDGE.l1b, EDGE.l2
    assert (l1b.ip_rate, l1b.ip_rate_window_s, l1b.ip_inflight, l1b.shared_egress_factor) == (100, 10, 32, 4)
    assert [str(n) for n in l1b.shared_egress_cidrs] == ["160.79.104.0/21", "153.61.208.0/20"]
    limits = {name: (t.limit, t.window_s, t.block_s) for name, t in l2.throttles.items()}
    assert limits == {
        "failed_auth": (30, 60, 60), "unauthenticated": (60, 60, 0), "anonymous_pages": (60, 60, 0),
        "auth": (20, 600, 0), "public_forms": (5, 3600, 0), "client_errors": (120, 60, 0),
    }  # fmt: skip
    assert (l2.max_entries, l2.exemption_s) == (50_000, 600)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("ip_rate = 100", "ip_rate = 0", "ip_rate is a positive integer"),
        ("ip_inflight = 32", "ip_inflight = true", "ip_inflight is a positive integer"),
        ('"153.61.208.0/20"', '"153.61.208.0/33"', "not a network"),
        ("shared_egress_factor = 4\n", "shared_egress_factor = 4\nextra = 1\n", r"\[l1b\] holds exactly"),
        ("block_s = 60", "blocks = 60", r"\[l2.failed_auth\] holds exactly"),
        ("[l2.client_errors]", "[l2.server_errors]", r"\[l2\] holds exactly"),
        ("proxy_write_s = 130", "proxy_write_s = 130.5", "proxy_write_s is a positive integer"),
        ("ask_deadline_s = 90\n", "", r"\[deadlines\] holds exactly"),
    ],
)
def test_a_malformed_throttle_table_is_refused(tmp_path: Path, old: str, new: str, message: str) -> None:
    text = EDGE_FILE.read_text()
    assert old in text
    path = tmp_path / "edge.toml"
    path.write_text(text.replace(old, new, 1))
    with pytest.raises(EdgeConfigError, match=message):
        load_edge(path)


@pytest.mark.parametrize(
    ("ask", "proxy", "held"), [(90, 130, True), (91, 130, False), (90, 120, False), (80, 120, True), (90, 400, True)]
)
def test_the_ask_deadline_fits_under_the_proxys_write_timeout(  # noqa: PLR0917 -- fixtures and one table row
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ask: int, proxy: int,
    held: bool,
) -> None:  # fmt: skip
    """REQ-D1-13, REQ-F1-13 (§9.5): ``ask_deadline_s <= proxy_write_s - 40``, or the ``api`` does not start."""
    from es.api import __main__ as api_main

    path = tmp_path / "edge.toml"
    text = EDGE_FILE.read_text().replace("ask_deadline_s = 90", f"ask_deadline_s = {ask}")
    path.write_text(text.replace("proxy_write_s = 130", f"proxy_write_s = {proxy}"))
    if held:
        assert load_edge(path).deadlines == DeadlineSettings(proxy, ask)
        return
    monkeypatch.setattr(api_main, "load_edge", lambda: load_edge(path))
    monkeypatch.setattr("uvicorn.run", lambda *_a, **_k: pytest.fail("started"))
    assert api_main.main() == 2 and "would cut an Ask before its deadline" in capsys.readouterr().err


def test_the_shipped_deadlines_are_the_specs() -> None:
    """§9.5, and §6.7's numbers; the stream's silence stays under §9.5's 15 s with room for a late wake-up."""
    assert load_edge().deadlines == DeadlineSettings(proxy_write_s=130, ask_deadline_s=90)
    limits = load_limits()
    assert (limits.ask_deadline_s, limits.claude_slots, limits.keep_alive_s) == (90, 6, 10)
    assert limits.ask == CallLimits(whole_s=60, least_left_s=20, start_s=10, backoff_s=(1, 2))
    assert limits.summary == CallLimits(whole_s=30, least_left_s=10, start_s=10, backoff_s=(1, 2))
    assert (limits.ask_lease_s, limits.summary_lease_s, limits.slot_lease_s) == (100, 70, 70)


@pytest.mark.parametrize("key", ["ask_concurrent", "summary_concurrent"])
def test_a_concurrency_the_lease_row_cannot_hold_is_refused(tmp_path: Path, key: str) -> None:
    path = tmp_path / "quotas.toml"
    path.write_text(QUOTAS_FILE.read_text().replace(f"{key} = 1", f"{key} = 2"))
    with pytest.raises(LlmConfigError, match=f"{key} must be 1"):
        load_limits(load_quotas(path))


def test_the_api_refuses_such_a_plan_before_it_forks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Found only in the workers, it would restart them for ever."""
    from es.api import __main__ as api_main

    path = tmp_path / "quotas.toml"
    path.write_text(QUOTAS_FILE.read_text().replace("ask_concurrent = 1", "ask_concurrent = 2"))
    monkeypatch.setattr("es.llm.limits.load_quotas", lambda: load_quotas(path))
    monkeypatch.setattr("uvicorn.run", lambda *_a, **_k: pytest.fail("started"))
    assert api_main.main() == 2 and "ask_concurrent must be 1" in capsys.readouterr().err


def test_a_missing_throttle_table_is_refused(tmp_path: Path) -> None:
    text = EDGE_FILE.read_text()
    path = tmp_path / "edge.toml"
    path.write_text(text[: text.index("[l1b]")])
    with pytest.raises(EdgeConfigError, match="missing table"):
        load_edge(path)


# ---- concurrency, re-entry ------------------------------------------------------------------------------------------


def test_concurrent_bad_keys_reserve_failed_auth_tokens_at_arrival() -> None:
    """REQ-C6-17's "no SQL after the first 30" holds for a concurrent flood too: a request with a credential not
    exempt takes its failed-auth token when it arrives, so at most 30 lookups are ever in flight or done."""
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    held = [_ctx(V4, DOC, headers=_auth(fixture_key(2000 + n))) for n in range(31)]
    outcomes = [layer.admit(ctx) for ctx in held]  # all in flight at once: no 401 has come back yet
    assert outcomes[:30] == [None] * 30
    assert outcomes[30] is not None and (outcomes[30].limit, outcomes[30].retry_after) == ("failed_auth", 1)
    for ctx in held[:30]:
        layer.finish(ctx, 200)  # none failed: every reservation comes back, and nothing was blocked
    assert layer.admit(_ctx(V4, DOC, headers=_auth(fixture_key(3000)))) is None


def test_reserved_tokens_kept_by_401s_block_the_next_credential() -> None:
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    held = [_ctx(V4, DOC, headers=_auth(fixture_key(2000 + n))) for n in range(30)]
    assert all(layer.admit(ctx) is None for ctx in held)
    for ctx in held:
        ctx.extras[AUTH] = AuthOutcome(credential=True)
        layer.finish(ctx, 401)
    refusal = layer.admit(_ctx(V4, DOC, headers=_auth(fixture_key(3000))))
    assert refusal is not None and (refusal.limit, refusal.retry_after) == ("failed_auth", 60)


def test_a_second_admit_of_one_request_holds_no_second_slot() -> None:
    layer = PerIpLayer(EDGE.l1b, EDGE.l2, FakeClock(NOW))
    ctx = _ctx(V4, "/v1/versions")
    assert layer.admit(ctx) is None and layer.admit(ctx) is None  # e.g. the hook installed twice
    assert layer.inflight(V4) == 1
    layer.finish(ctx, 200)
    assert layer.inflight(V4) == 0


def test_a_per_ip_refusal_reaches_no_settlement() -> None:
    """REQ-C6-17: an L1b or L2 refusal writes nothing; step 13 (settlement, M3.1's refunds) never sees it."""
    settled: list[int] = []
    chain = AdmissionChain()

    async def settle(ctx: AdmissionContext) -> None:
        settled.append(1)

    chain.install(Step.SETTLEMENT, settle)
    with _client(_app(chain=chain)) as client:
        statuses = [client.get(DOC).status_code for _ in range(61)]  # no credential: the unauthenticated class
    assert statuses[-1] == 429 and len(settled) == 60  # the 60 unauthenticated 401s, not the 429


def test_api_rate_reads_the_quotas_file_through_the_one_loader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Production builds ``ApiRate(pool, ip_key)`` without quotas: the limit comes from ``load_quotas``."""
    shipped = (REPO_ROOT / "config" / "quotas.toml").read_text()
    path = tmp_path / "quotas.toml"
    path.write_text(shipped.replace("rate_burst = 10", "rate_burst = 4", 1))
    assert path.read_text() != shipped
    monkeypatch.setattr(limits, "load_quotas", lambda: load_quotas(path))
    rate = ApiRate(cast(Any, None), b"k" * 32)
    assert rate.limit_for("free").burst == 4 and rate.limit_for("free").period == timedelta(seconds=1)
    assert rate.limit_for("bench").burst == 200  # M3.1: by accounts.plan (bench's own rate_burst)
    with pytest.raises(QuotasError, match="no plan 'pro'"):
        rate.limit_for("pro")
