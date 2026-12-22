"""The pure parts of GitHub sign-in (M4b.1; spec Part 08 §8.1, §8.2; REQ-C6-01 to REQ-C6-04): the PKCE derivation, the
state compare, the CSRF check's order, the pending-identity cookie, the decision table, the Terms version in force,
and the GitHub client's three calls over FakeGitHub behind its host pin.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from es.config.settings import Settings
from es.shell.accounts import (
    Ban,
    BanReason,
    Decision,
    PendingIdentity,
    decide,
    decode_pending,
    eligible_at,
    encode_pending,
    identity_hash,
    terms_in_force,
)
from es.shell.csrf import CsrfFailure, check_csrf, csrf_token
from es.shell.oauth import code_challenge, code_verifier, new_state, state_matches
from es.vendors.factory import RealClientRefusedError
from es.vendors.github import GITHUB, GitHubClient, GitHubError, github_client, parse_credentials
from es.vendors.pinned import HostNotPinnedError
from tests.fakes.github import CREDENTIALS, FakeGitHub, FakeUser

KEY = b"unit-cookie-key-not-a-secret-000"
ORIGIN = "https://search.example.org"  # any origin: check_csrf takes it as an argument
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)


# ---- PKCE and the state -------------------------------------------------------------------------------------------


def test_the_verifier_is_derived_from_the_state_with_cookie_key_and_the_challenge_is_s256() -> None:
    state = new_state()
    assert len(state) == 43 and "=" not in state
    verifier = code_verifier(KEY, state)
    mac = hmac.new(KEY, b"pkce|" + state.encode(), hashlib.sha256).digest()
    assert verifier == base64.urlsafe_b64encode(mac).rstrip(b"=").decode() and 43 <= len(verifier) <= 128
    assert code_verifier(KEY, state) == verifier  # derived again at the callback: nothing stored
    assert code_verifier(b"another-key", state) != verifier  # rotating cookie_key breaks only sign-ins in flight
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert code_challenge(verifier) == expected
    # RFC 7636 appendix B's example pair.
    rfc_verifier, rfc_challenge = (
        "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
        "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    )
    assert code_challenge(rfc_verifier) == rfc_challenge


@pytest.mark.parametrize(("parameter", "cookie", "ok"), [
    ("abc", "abc", True), ("abc", "abd", False), (None, "abc", False), ("abc", None, False), ("", "", False),
])  # fmt: skip
def test_the_state_must_equal_the_cookie(parameter: str | None, cookie: str | None, ok: bool) -> None:
    assert state_matches(parameter, cookie) is ok


# ---- CSRF ---------------------------------------------------------------------------------------------------------


def test_the_csrf_token_is_the_first_32_characters_of_the_mac_of_the_binding() -> None:
    binding = hashlib.sha256(b"session").digest()
    mac = hmac.new(KEY, b"csrf|" + binding, hashlib.sha256).digest()
    assert csrf_token(KEY, binding) == base64.urlsafe_b64encode(mac).rstrip(b"=").decode()[:32]


@pytest.mark.parametrize(("headers", "expected"), [
    ({"sec-fetch-site": "same-origin"}, None),
    ({"sec-fetch-site": "same-site", "origin": ORIGIN}, CsrfFailure.FETCH_SITE),  # present: it alone decides
    ({"origin": ORIGIN}, None),
    ({"origin": "https://example.org"}, CsrfFailure.ORIGIN),
    ({"origin": ORIGIN, "referer": "https://evil.example/"}, None),  # Origin decides when present
    ({"referer": ORIGIN + "/signin"}, None),
    ({"referer": ORIGIN}, CsrfFailure.REFERER),  # the origin followed by "/"
    ({"referer": ORIGIN + ".evil.example/"}, CsrfFailure.REFERER),
    ({}, CsrfFailure.NO_HEADER),
])  # fmt: skip
def test_the_csrf_header_checks_in_order(headers: dict[str, str], expected: CsrfFailure | None) -> None:
    binding = b"nonce"
    token = csrf_token(KEY, binding)
    assert check_csrf(headers, token, cookie_key=KEY, binding=binding, origin=ORIGIN) == expected


def test_the_csrf_field_must_match_its_binding() -> None:
    headers = {"sec-fetch-site": "same-origin"}
    token = csrf_token(KEY, b"nonce-a")
    assert check_csrf(headers, token, cookie_key=KEY, binding=b"nonce-b", origin=ORIGIN) is CsrfFailure.TOKEN
    assert check_csrf(headers, None, cookie_key=KEY, binding=b"nonce-a", origin=ORIGIN) is CsrfFailure.TOKEN
    assert check_csrf(headers, None, cookie_key=KEY, binding=None, origin=ORIGIN) is None  # report-leak's form


# ---- the pending identity ----------------------------------------------------------------------------------------


def test_the_pending_identity_round_trips_and_is_refused_once_altered_or_15_minutes_old() -> None:
    pending = PendingIdentity.issue(42, "fixture-login", NOW)
    value = encode_pending(KEY, pending)
    body, mac = value.split(".")
    payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    assert json.loads(payload) == {"github_id": 42, "login": "fixture-login", "issued_at": int(NOW.timestamp()),
                                   "nonce": pending.nonce}  # fmt: skip
    expected = hmac.new(KEY, b"signup|" + payload, hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(mac + "=" * (-len(mac) % 4)) == expected
    assert decode_pending(KEY, value, NOW + timedelta(minutes=14, seconds=59)) == pending
    assert decode_pending(KEY, value, NOW + timedelta(minutes=15)) is None
    assert decode_pending(b"another-key", value, NOW) is None
    forged = base64.urlsafe_b64encode(payload.replace(b"42", b"43")).rstrip(b"=").decode() + "." + mac
    assert decode_pending(KEY, forged, NOW) is None
    for broken in (None, "", "x", "a.b.c", "!!.??"):
        assert decode_pending(KEY, broken, NOW) is None
    assert decode_pending(KEY, value, NOW - timedelta(minutes=5)) is None  # issued in the future


# ---- the decision table, the age gate, the terms --------------------------------------------------------------------


def test_the_decision_table_in_its_order() -> None:
    abuse = Ban(BanReason.ABUSE, NOW)
    cooldown = Ban(BanReason.DELETION_COOLDOWN, NOW)
    assert decide("Organization", None, account_exists=True) is Decision.REFUSED_TYPE
    assert decide("Bot", abuse, account_exists=False) is Decision.REFUSED_TYPE
    assert decide("User", abuse, account_exists=True) is Decision.REFUSED_ABUSE
    assert decide("User", cooldown, account_exists=True) is Decision.SIGN_IN  # an account signs in over a cooldown
    assert decide("User", None, account_exists=True) is Decision.SIGN_IN
    assert decide("User", cooldown, account_exists=False) is Decision.REFUSED_COOLDOWN
    assert decide("User", None, account_exists=False) is Decision.SIGN_UP


def test_the_eligible_date_and_the_identity_hash() -> None:
    created = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
    assert eligible_at(created, 30) == datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
    key = b"identity"
    assert identity_hash(key, 583231) == hmac.new(key, b"gh:583231", hashlib.sha256).digest()
    with pytest.raises(ValueError, match="empty"):
        identity_hash(b"", 1)


def test_the_terms_version_in_force() -> None:
    value = {"current": "2026-12-01", "required": "2026-12-01", "next": "2027-02-01",
             "next_effective_at": "2027-02-01T00:00:00Z"}  # fmt: skip
    assert terms_in_force(value, NOW) == "2026-12-01"
    assert terms_in_force(value, datetime(2027, 2, 1, tzinfo=UTC)) == "2027-02-01"
    assert terms_in_force({"current": "2026-12-01", "next": None}, NOW) == "2026-12-01"
    assert terms_in_force(None, NOW) is None and terms_in_force({"current": ""}, NOW) is None


# ---- the GitHub client --------------------------------------------------------------------------------------------


def _client(fake: FakeGitHub) -> GitHubClient:
    return GitHubClient.over(CREDENTIALS, fake)


def test_the_client_makes_the_three_calls_with_their_headers() -> None:
    fake = FakeGitHub(user=FakeUser(77, "fixture-77", datetime(2019, 5, 6, 7, 8, 9, tzinfo=UTC)))
    client = _client(fake)
    state, verifier = "s" * 43, code_verifier(KEY, "s" * 43)
    url = client.authorize_url(state=state, code_challenge=code_challenge(verifier), redirect_uri="https://x/cb")
    assert "scope" not in url and "allow_signup=false" in url and "code_challenge_method=S256" in url
    code = fake.authorize(url)["code"]

    async def body() -> None:
        token = await client.exchange(code=code, code_verifier=verifier, redirect_uri="https://x/cb")
        user = await client.user(token)
        assert (user.id, user.login, user.type, user.created_at) == (
            77,
            "fixture-77",
            "User",
            datetime(2019, 5, 6, 7, 8, 9, tzinfo=UTC),
        )
        await client.revoke(token)
        assert fake.revoked == [token]
        with pytest.raises(GitHubError, match="exchange: refused"):  # a used code: 200 with an error member
            await client.exchange(code=code, code_verifier=verifier, redirect_uri="https://x/cb")
        await client.aclose()

    asyncio.run(body())
    token_call = fake.calls_to("token")[0]
    assert token_call.inputs["headers"]["accept"] == "application/json"
    assert token_call.inputs["form"]["client_secret"] == CREDENTIALS.client_secret
    [user_call] = fake.calls_to("user")
    assert user_call.inputs["headers"]["x-github-api-version"] == "2022-11-28"
    assert user_call.inputs["headers"]["accept"] == "application/vnd.github+json"


@pytest.mark.parametrize(("step", "kind", "message"), [
    ("token", "timeout", "github exchange: timeout"), ("token", "500", "github exchange: status 500"),
])  # fmt: skip
def test_a_failed_call_is_a_github_error_naming_only_its_step_and_class(step: str, kind: str, message: str) -> None:
    fake = FakeGitHub()
    client = _client(fake)
    url = client.authorize_url(state="s", code_challenge=code_challenge("v" * 43), redirect_uri="https://x/cb")
    code = fake.authorize(url)["code"]
    fake.fail_next(step, kind)

    async def body() -> None:
        with pytest.raises(GitHubError) as caught:
            await client.exchange(code=code, code_verifier="v" * 43, redirect_uri="https://x/cb")
        assert str(caught.value) == message
        assert code not in str(caught.value) and CREDENTIALS.client_secret not in str(caught.value)

    asyncio.run(body())


def test_the_client_is_pinned_to_github_and_follows_no_redirect() -> None:
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://example.org/"})

    client = GitHubClient.over(CREDENTIALS, httpx.MockTransport(answer))

    async def body() -> None:
        with pytest.raises(HostNotPinnedError):
            await client._http.get("https://example.org/user")
        with pytest.raises(HostNotPinnedError):
            await client._http.get("http://api.github.com/user")  # plain http: another origin
        with pytest.raises(GitHubError, match="status 302"):
            await client.user("token")

    asyncio.run(body())
    assert sent == ["https://api.github.com/user"]
    assert GITHUB.pin.describe() == "https://api.github.com:443, https://github.com:443"


def test_the_credentials_file_and_the_real_client_rule(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    good = parse_credentials(b'{"client_id": "Iv1.abc", "client_secret": "s3cr3t"}\n')
    assert (good.client_id, good.client_secret) == ("Iv1.abc", "s3cr3t") and "s3cr3t" not in repr(good)
    for bad in (b"not json hidden-value", b'{"client_id": "hidden-value"}', b'["hidden-value"]',
                b'{"client_id": "", "client_secret": "hidden-value"}',
                b'{"client_id": "a/b", "client_secret": "hidden-value"}'):  # fmt: skip
        with pytest.raises(ValueError, match=r"^es-github-oauth") as caught:
            parse_credentials(bad)
        assert "hidden-value" not in str(caught.value)  # an error names no value
    settings = Settings("postgresql://es_api@127.0.0.1/es", mode="production")
    with pytest.raises(RealClientRefusedError, match="ES_MODE=test"):
        github_client(settings)
    monkeypatch.setenv("ES_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("ES_MODE", "production")
    with pytest.raises(RealClientRefusedError, match="secret file"):
        github_client(settings)
    (tmp_path / "es-github-oauth").write_text('{"client_id": "Iv1.abc", "client_secret": "synthetic-not-a-secret"}\n')
    built = github_client(settings)  # built, never used: no socket opens
    assert built.credentials.client_id == "Iv1.abc"
    asyncio.run(built.aclose())
