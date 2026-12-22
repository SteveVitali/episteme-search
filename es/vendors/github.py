"""The GitHub sign-in client (spec Part 08 §8.1, Part 09 §9.7, §9.8; REQ-C6-01, REQ-C6-02; I-8, I-16).

``GitHubClient`` makes the three calls of §8.1's callback and §8.4's public-key fetch, and nothing else:

1. ``exchange``: the code for a token at ``https://github.com/login/oauth/access_token``, with the client secret and the
   PKCE verifier (``Accept: application/json``, 10 s);
2. ``user``: one ``GET https://api.github.com/user`` with the token (``X-GitHub-Api-Version: 2022-11-28``, 10 s); only
   ``id``, ``login``, ``type`` and ``created_at`` are kept, in memory;
3. ``revoke``: ``DELETE https://api.github.com/applications/{client_id}/token`` with the client's basic credentials and
   the token in the body (10 s). The grant stays, so the next sign-in is one click.
4. ``secret_scanning_keys`` (M4b.4): one unauthenticated ``GET https://api.github.com/meta/public_keys/secret_scanning``
   (10 s): the secret-scanning public keys, by ``key_identifier`` (PEM text).

``authorize_url`` builds the browser's redirect to ``https://github.com/login/oauth/authorize`` (no request is made):
``client_id``, ``redirect_uri``, ``state``, ``code_challenge``, ``code_challenge_method=S256`` and
``allow_signup=false``, and no ``scope`` parameter.

The client is built on the vendor-client pattern (``es.vendors.client``; M1.5): the real-client rule, the
``es-github-oauth`` secret file through the one reader, and an HTTP client pinned to ``github.com`` and
``api.github.com`` (M0.5's primitive), so any other host is refused before a byte is sent, redirects included (none
is followed). The secret file holds a JSON object with exactly ``client_id`` and ``client_secret`` (ADR-067). Tests
build the client over FakeGitHub's transport (``GitHubClient.over``); no real client exists in ``test`` or ``drill``.

**Errors.** Every failure is a ``GitHubError`` naming the call that failed and its class (``timeout``, ``transport``,
``status <n>``, ``malformed``), never a response or request text: the token, the code and the client secret appear in
no message (REQ-C6-02). GitHub answers a refused code exchange with 200 and an ``error`` member, which is a failure
here too.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlencode

import httpx

from es.config.settings import Settings
from es.vendors.client import VendorSpec, vendor_key
from es.vendors.pinned import HostPin, pinned_async_client

__all__ = [
    "API_HOST",
    "API_VERSION",
    "AUTHORIZE_URL",
    "GITHUB",
    "SECRET_SCANNING_KEYS_URL",
    "TIMEOUT_S",
    "TOKEN_URL",
    "USER_URL",
    "WEB_HOST",
    "GitHubClient",
    "GitHubCredentials",
    "GitHubError",
    "GitHubUser",
    "github_client",
    "parse_credentials",
]

WEB_HOST: Final = "github.com"
API_HOST: Final = "api.github.com"
AUTHORIZE_URL: Final = f"https://{WEB_HOST}/login/oauth/authorize"
TOKEN_URL: Final = f"https://{WEB_HOST}/login/oauth/access_token"
USER_URL: Final = f"https://{API_HOST}/user"
SECRET_SCANNING_KEYS_URL: Final = f"https://{API_HOST}/meta/public_keys/secret_scanning"  # §8.4 step 2
API_VERSION: Final = "2022-11-28"  # §8.1 step 3's X-GitHub-Api-Version
TIMEOUT_S: Final = 10.0  # §8.1 steps 2 and 3; the revocation takes the same
GITHUB: Final = VendorSpec("github", HostPin.https("github", [WEB_HOST, API_HOST]), "es-github-oauth")
_API_HEADERS: Final = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}


class GitHubError(Exception):
    """A GitHub call failed. ``step`` is the call (``exchange``, ``user``, ``revoke``); the message names its class
    only."""

    def __init__(self, step: str, kind: str) -> None:
        super().__init__(f"github {step}: {kind}")
        self.step = step
        self.kind = kind


@dataclass(frozen=True, slots=True)
class GitHubCredentials:
    """The OAuth app's client id and secret (``es-github-oauth``). The ``repr`` leaves the secret out."""

    client_id: str
    client_secret: str

    def __repr__(self) -> str:
        return f"GitHubCredentials(client_id={self.client_id!r})"


def parse_credentials(raw: bytes) -> GitHubCredentials:
    """``es-github-oauth``'s content: ``{"client_id": …, "client_secret": …}``. The error names no value."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, ValueError:
        raise ValueError("es-github-oauth is not a JSON object") from None
    if not isinstance(data, dict) or set(data) != {"client_id", "client_secret"}:
        raise ValueError("es-github-oauth holds exactly client_id and client_secret")
    client_id, secret = data["client_id"], data["client_secret"]
    if not (isinstance(client_id, str) and client_id.strip() and isinstance(secret, str) and secret.strip()):
        raise ValueError("es-github-oauth's client_id and client_secret are non-empty strings")
    if any(c in client_id for c in "/?#%"):  # it is a path segment of the revocation URL
        raise ValueError("es-github-oauth's client_id holds a URL delimiter")
    return GitHubCredentials(client_id, secret)


@dataclass(frozen=True, slots=True)
class GitHubUser:
    """The four members of ``GET /user`` that sign-in keeps, in memory only (§8.1 step 3)."""

    id: int
    login: str
    type: str
    created_at: datetime


def _user(body: Any) -> GitHubUser:
    if not isinstance(body, dict):
        raise GitHubError("user", "malformed")
    user_id, login, kind, created = body.get("id"), body.get("login"), body.get("type"), body.get("created_at")
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise GitHubError("user", "malformed")
    if not isinstance(login, str) or not login or not isinstance(kind, str) or not isinstance(created, str):
        raise GitHubError("user", "malformed")
    try:
        at = datetime.fromisoformat(created)
    except ValueError:
        raise GitHubError("user", "malformed") from None
    if at.tzinfo is None:
        raise GitHubError("user", "malformed")
    return GitHubUser(user_id, login, kind, at.astimezone(UTC))


class GitHubClient:
    """The three calls of §8.1 over one pinned ``httpx.AsyncClient``."""

    def __init__(self, credentials: GitHubCredentials, http: httpx.AsyncClient) -> None:
        self.credentials = credentials
        self._http = http

    @classmethod
    def over(cls, credentials: GitHubCredentials, inner: httpx.AsyncBaseTransport) -> GitHubClient:
        """A client whose pinned transport hands requests to ``inner`` (FakeGitHub's, in tests)."""
        return cls(credentials, _pinned(inner))

    def authorize_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        """§8.1 start step 4: the authorize URL, with no ``scope``."""
        query = {
            "client_id": self.credentials.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "allow_signup": "false",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    async def exchange(self, *, code: str, code_verifier: str, redirect_uri: str) -> str:
        """§8.1 callback step 2: the access token for ``code``."""
        form = {
            "client_id": self.credentials.client_id,
            "client_secret": self.credentials.client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        response = await self._send("exchange", "POST", TOKEN_URL, data=form, headers={"Accept": "application/json"})
        body = _json("exchange", response)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise GitHubError("exchange", "refused" if isinstance(body, dict) and "error" in body else "malformed")
        return token

    async def user(self, token: str) -> GitHubUser:
        """§8.1 callback step 3: one ``GET /user``."""
        headers = {**_API_HEADERS, "Authorization": f"Bearer {token}"}
        response = await self._send("user", "GET", USER_URL, headers=headers)
        return _user(_json("user", response))

    async def revoke(self, token: str) -> None:
        """§8.1 callback step 4: revoke the token (the app's grant stays)."""
        url = f"https://{API_HOST}/applications/{self.credentials.client_id}/token"
        auth = httpx.BasicAuth(self.credentials.client_id, self.credentials.client_secret)
        await self._send("revoke", "DELETE", url, json={"access_token": token}, headers=_API_HEADERS, auth=auth)

    async def secret_scanning_keys(self) -> dict[str, str]:
        """§8.4 step 2: GitHub's secret-scanning public keys, ``key_identifier`` → PEM."""
        body = _json("secret_scanning_keys", await self._send("secret_scanning_keys", "GET", SECRET_SCANNING_KEYS_URL,
                                                              headers=_API_HEADERS))  # fmt: skip
        keys = body.get("public_keys") if isinstance(body, dict) else None
        if not isinstance(keys, list):
            raise GitHubError("secret_scanning_keys", "malformed")
        found = {k.get("key_identifier"): k.get("key") for k in keys if isinstance(k, dict)}
        if not found or not all(isinstance(i, str) and i and isinstance(v, str) and v for i, v in found.items()):
            raise GitHubError("secret_scanning_keys", "malformed")
        return {str(i): str(v) for i, v in found.items()}

    async def _send(self, step: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, url, timeout=TIMEOUT_S, **kwargs)
        except httpx.TimeoutException:
            raise GitHubError(step, "timeout") from None
        except httpx.RequestError:  # a transport, protocol or decoding failure: no text of it is kept
            raise GitHubError(step, "transport") from None
        if not 200 <= response.status_code < 300:
            raise GitHubError(step, f"status {response.status_code}")
        return response

    async def aclose(self) -> None:
        await self._http.aclose()


def _json(step: str, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise GitHubError(step, "malformed") from None


def _pinned(inner: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return pinned_async_client(GITHUB.pin, inner=inner, timeout=httpx.Timeout(TIMEOUT_S), follow_redirects=False)


def github_client(settings: Settings) -> GitHubClient:
    """The production client, or a refusal: no real client in ``test`` or ``drill``, nor without ``es-github-oauth``
    (``RealClientRefusedError``); a malformed file is a ``ValueError`` naming no value."""
    return GitHubClient(parse_credentials(vendor_key(GITHUB, settings)), _pinned())
