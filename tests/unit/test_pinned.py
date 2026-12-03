"""The host-pinned client and the CC-NEWS pin (spec Part 09 §9.7; I-16; M0.5 AC 9; REQ-C3-13's egress clause).

Every refusal happens in the transport, before a byte is sent: the inner transport is an ``httpx.MockTransport`` that
records what reaches it, and the socket guard would fail any real connection anyway.
"""

from __future__ import annotations

import httpx
import pytest

from es.config.settings import Settings, SettingsError
from es.sources.ccnews.client import (
    CCNEWS_HOST,
    PRODUCT,
    CcNewsClient,
    ClientDisabledError,
    client_from_settings,
    user_agent,
)
from es.vendors.pinned import HostNotPinnedError, HostPin, pinned_async_client, pinned_client

CONTACT = "https://contact.invalid/ccnews"


class Recorder:
    def __init__(self, response: httpx.Response | None = None) -> None:
        self.seen: list[httpx.Request] = []
        self.response = response or httpx.Response(200, content=b"ok")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return self.response

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def _production(recorder: Recorder) -> CcNewsClient:
    return CcNewsClient.production(CONTACT, inner=recorder.transport())


REFUSED = [
    "https://example.com/x",
    "https://data.commoncrawl.org.evil.example/crawl-data/x",
    "https://commoncrawl.org/x",
    "https://index.commoncrawl.org/x",
    "http://data.commoncrawl.org/crawl-data/x",  # the right host over plain http
    "https://data.commoncrawl.org:8443/crawl-data/x",  # the right host on another port
    "https://127.0.0.1/x",
    "http://127.0.0.1:8080/x",
    "https://169.254.169.254/computeMetadata/v1/",
    "https://storage.googleapis.com/x",
    "https://api.voyageai.com/v1/embeddings",
]


@pytest.mark.parametrize("url", REFUSED)
def test_the_production_client_refuses_every_other_origin_before_sending(url: str) -> None:
    recorder = Recorder()
    with _production(recorder) as client, pytest.raises(HostNotPinnedError):
        client.http.get(url)
    assert recorder.seen == []


@pytest.mark.parametrize("path", ["crawl-data/CC-NEWS/2026/01/warc.paths.gz", "/crawl-data/x", ""])
def test_the_production_client_reaches_data_commoncrawl_org_over_https(path: str) -> None:
    recorder = Recorder()
    with _production(recorder) as client:
        assert client.http.get(path).status_code == 200
    assert [(r.url.scheme, r.url.host, r.url.port) for r in recorder.seen] == [("https", CCNEWS_HOST, None)]
    assert recorder.seen[0].headers["User-Agent"] == f"{PRODUCT} (+{CONTACT})"


def test_a_redirect_to_another_host_is_refused_by_the_same_check() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == CCNEWS_HOST:
            return httpx.Response(302, headers={"Location": "https://example.com/elsewhere"})
        return httpx.Response(200)

    pin = HostPin.https("ccnews", [CCNEWS_HOST])
    with (
        pinned_client(pin, inner=httpx.MockTransport(answer), follow_redirects=True) as client,
        pytest.raises(HostNotPinnedError),
    ):
        client.get(f"https://{CCNEWS_HOST}/a")
    with _production(Recorder(httpx.Response(302, headers={"Location": "https://example.com/"}))) as ccnews:
        assert ccnews.http.get("a").status_code == 302  # the CC-NEWS client never follows a redirect


def test_test_mode_pins_one_loopback_origin_only() -> None:
    recorder = Recorder()
    with CcNewsClient.fixture("http://127.0.0.1:41234", inner=recorder.transport()) as client:
        assert client.http.get("crawl-data/x").status_code == 200
        for url in (f"https://{CCNEWS_HOST}/x", "http://127.0.0.1:41235/x", "http://localhost:41234/x"):
            with pytest.raises(HostNotPinnedError):
                client.http.get(url)
    assert [str(r.url) for r in recorder.seen] == ["http://127.0.0.1:41234/crawl-data/x"]


@pytest.mark.parametrize(
    "base", [f"https://{CCNEWS_HOST}", "http://example.com", "http://10.0.0.1:80", "ftp://127.0.0.1"]
)
def test_a_test_mode_client_cannot_be_pointed_at_a_public_host(base: str) -> None:
    with pytest.raises(HostNotPinnedError):
        CcNewsClient.fixture(base)


@pytest.mark.parametrize("option", ["transport", "mounts", "proxy", "trust_env", "verify"])
def test_a_pinned_client_refuses_options_that_would_bypass_or_widen_the_pin(option: str) -> None:
    with pytest.raises(TypeError, match=option):
        pinned_client(HostPin.https("x", ["example.org"]), **{option: None})


def test_the_environment_cannot_redirect_a_pinned_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    recorder = Recorder()
    with _production(recorder) as client:
        assert client.http._trust_env is False
        client.http.get("crawl-data/x")
    assert recorder.seen[0].url.host == CCNEWS_HOST


def test_the_async_form_pins_too() -> None:
    import asyncio

    async def body() -> None:
        async def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200)

        pin = HostPin.https("voyage-shape", ["api.example.org"])
        async with pinned_async_client(pin, inner=httpx.MockTransport(answer)) as client:
            assert (await client.get("https://api.example.org/v1")).status_code == 200
            with pytest.raises(HostNotPinnedError):
                await client.get("https://api.example.net/v1")

    asyncio.run(body())


def test_a_pin_needs_a_host() -> None:
    with pytest.raises(ValueError, match="no host"):
        HostPin.https("empty", [])


# ---- settings and the real-client guard ---------------------------------------------------------------------------

DSN = "postgresql://es_owner@127.0.0.1:5432/es"


def test_settings_read_the_mode_and_the_contact_url() -> None:
    settings = Settings.from_env({"ES_DATABASE_URL": DSN, "ES_MODE": "test", "ES_CCNEWS_CONTACT_URL": CONTACT})
    assert (settings.mode, settings.ccnews_contact_url) == ("test", CONTACT)
    assert Settings.from_env({"ES_DATABASE_URL": DSN}).mode == "production"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ES_MODE", "staging"),
        ("ES_CCNEWS_CONTACT_URL", "http://contact.invalid/"),
        ("ES_CCNEWS_CONTACT_URL", "https://user:pw@contact.invalid/"),
        ("ES_CCNEWS_CONTACT_URL", "https://contact.invalid/?key=1"),
        ("ES_CCNEWS_CONTACT_URL", "https://contact.invalid/a (b)"),
        ("ES_CCNEWS_CONTACT_URL", "mailto:someone"),
    ],
)
def test_settings_refuse_a_bad_mode_or_contact_url(name: str, value: str) -> None:
    with pytest.raises(SettingsError, match=name):
        Settings.from_env({"ES_DATABASE_URL": DSN, name: value})


@pytest.mark.parametrize(
    "settings",
    [
        Settings(DSN, mode="test", ccnews_contact_url=CONTACT),
        Settings(DSN, mode="drill", ccnews_contact_url=CONTACT),
        Settings(DSN, mode="production", ccnews_contact_url=None),
    ],
)
def test_no_real_client_in_test_or_drill_mode_or_without_a_contact_url(settings: Settings) -> None:
    with pytest.raises(ClientDisabledError):
        client_from_settings(settings)


def test_the_real_client_is_the_pinned_production_client(monkeypatch: pytest.MonkeyPatch) -> None:
    # The session runs in ES_MODE=test, which the real-client rule refuses (tests/unit/test_real_client_guard.py); this
    # one test lifts it, with an injected transport, to check the factory builds the pinned production client.
    monkeypatch.setenv("ES_MODE", "production")
    recorder = Recorder()
    client = client_from_settings(Settings(DSN, ccnews_contact_url=CONTACT), inner=recorder.transport())
    with client:
        client.http.get("crawl-data/x")
        with pytest.raises(HostNotPinnedError):
            client.http.get("https://example.com/")
    assert recorder.seen[0].headers["User-Agent"] == user_agent(CONTACT)
