"""FakeGitHub (spec §11.4.5; Part 08 §8.1; I-5): authorize, token, ``GET /user`` and revoke, every call recorded.

The fake is an ``httpx`` transport, so the product's own ``GitHubClient`` runs over it unchanged, behind its host pin
(``GitHubClient.over(CREDENTIALS, fake)``): a request to any host but ``github.com`` and ``api.github.com`` is refused
by the pin before it reaches the fake. The authorize step is the browser's: ``authorize(url)`` plays the person who
approves the app and returns the ``code`` and ``state`` GitHub would send back to the callback.

- **authorize** checks the URL as GitHub would read it and records its query: ``client_id``, ``redirect_uri``,
  ``state``, ``code_challenge`` with ``code_challenge_method=S256``, ``allow_signup``, and any ``scope``.
- **token** (``POST /login/oauth/access_token``) answers a token only for the app's id and secret, an unused code, the
  same ``redirect_uri`` and a verifier whose SHA-256 is the challenge; otherwise 200 with ``error``, as GitHub does.
- **user** (``GET /user``) answers ``user`` for a live token; the body carries more than sign-in keeps (name, email,
  avatar), so a test can see that none of it is stored.
- **revoke** (``DELETE /applications/{client_id}/token``) needs the app's basic credentials; it records and ends the
  token.

``next_token`` sets the next token issued (the canary suite issues a ``TOKEN`` canary); ``fail_next(step, kind)``
queues a fault (``timeout``, ``500``, ``decode``, ``refused``) for the next call of a step. Identities are invented: no
person's id or login.

**The secret-scanning sender** (M4b.4; §8.4, §11.4.5): the fake holds a test P-256 key pair under ``key_identifier``,
serves its public key at ``GET /meta/public_keys/secret_scanning`` (step ``secret_scanning_keys``), and
``delivery(tokens)`` builds what GitHub posts to a partner: the JSON array and the two signature headers. ``rotate()``
replaces the pair, as GitHub's key rotation does.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from es.vendors.github import API_VERSION, AUTHORIZE_URL, GitHubCredentials
from tests.fakes.recording import Recording

__all__ = ["CREDENTIALS", "FakeGitHub", "FakeUser"]

CREDENTIALS = GitHubCredentials("Iv1.fixtureclientid", "fixture-client-secret-not-a-secret")


@dataclass
class FakeUser:
    """The account GitHub reports. ``created_at`` is the GitHub account's creation time."""

    id: int
    login: str
    created_at: datetime
    type: str = "User"

    def body(self) -> dict[str, Any]:
        return {
            "id": self.id, "login": self.login, "type": self.type,
            "created_at": self.created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "name": "Fixture Person", "email": "person@fixture.invalid", "avatar_url": "https://avatars.invalid/1",
            "bio": "invented", "followers": 7,
        }  # fmt: skip


@dataclass
class _Grant:
    challenge: str
    redirect_uri: str
    used: bool = False


@dataclass
class FakeGitHub(httpx.AsyncBaseTransport, Recording):
    user: FakeUser = field(
        default_factory=lambda: FakeUser(5_000_001, "fixture-person", datetime(2020, 1, 1, tzinfo=UTC))
    )
    credentials: GitHubCredentials = CREDENTIALS
    next_token: str | None = None
    grants: dict[str, _Grant] = field(default_factory=dict)
    live_tokens: set[str] = field(default_factory=set)
    revoked: list[str] = field(default_factory=list)
    faults: dict[str, list[str]] = field(default_factory=dict)
    signing_key: ec.EllipticCurvePrivateKey = field(default_factory=lambda: ec.generate_private_key(ec.SECP256R1()))
    key_identifier: str = field(default_factory=lambda: "fixture-key-" + secrets.token_hex(8))

    # ---- the secret-scanning sender ----------------------------------------------------------------------------

    def public_pem(self) -> str:
        return (
            self.signing_key.public_key()
            .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            .decode("ascii")
        )

    def sign(self, body: bytes) -> dict[str, str]:
        signature = self.signing_key.sign(body, ec.ECDSA(hashes.SHA256()))
        return {"Github-Public-Key-Identifier": self.key_identifier,
                "Github-Public-Key-Signature": base64.b64encode(signature).decode("ascii")}  # fmt: skip

    def delivery(
        self, tokens: list[str], *, url: str = "https://gist.invalid/fixture", source: str = "gist"
    ) -> tuple[bytes, dict[str, str]]:
        """A partner delivery: the array GitHub posts (``token``, ``type``, ``url``, ``source``) and its headers."""
        items = [{"token": t, "type": "episteme_search_api_key", "url": url, "source": source} for t in tokens]
        body = json.dumps(items).encode("utf-8")
        return body, self.sign(body)

    def rotate(self) -> None:
        self.signing_key = ec.generate_private_key(ec.SECP256R1())
        self.key_identifier = "fixture-key-" + secrets.token_hex(8)

    # ---- the browser's step ------------------------------------------------------------------------------------

    def authorize(self, url: str) -> dict[str, str]:
        """Approve the app at ``url`` (the start route's ``Location``); the callback's query (``code``, ``state``)."""
        parts = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        self.record("authorize", url=url, query=query)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == AUTHORIZE_URL, url
        assert query["client_id"] == self.credentials.client_id
        assert query["code_challenge_method"] == "S256" and query["code_challenge"]
        code = "fakecode" + secrets.token_hex(8)
        self.grants[code] = _Grant(query["code_challenge"], query["redirect_uri"])
        return {"code": code, "state": query["state"]}

    def fail_next(self, step: str, kind: str) -> None:
        self.faults.setdefault(step, []).append(kind)

    # ---- the transport -----------------------------------------------------------------------------------------

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        host, path, method = request.url.host, request.url.path, request.method
        if (host, path, method) == ("github.com", "/login/oauth/access_token", "POST"):
            return self._token(request, body)
        if (host, path, method) == ("api.github.com", "/user", "GET"):
            return self._user(request)
        if host == "api.github.com" and method == "DELETE" and path.startswith("/applications/"):
            return self._revoke(request, body)
        if (host, path, method) == ("api.github.com", "/meta/public_keys/secret_scanning", "GET"):
            self.record("secret_scanning_keys", headers=dict(request.headers))
            if (fault := self._fault("secret_scanning_keys", request)) is not None:
                return fault
            keys = [{"key_identifier": self.key_identifier, "key": self.public_pem(), "is_current": True}]
            return httpx.Response(200, json={"public_keys": keys})
        self.record("unknown", method=method, url=str(request.url), headers=dict(request.headers), body=body)
        return httpx.Response(404, json={"message": "Not Found"})

    def _fault(self, step: str, request: httpx.Request) -> httpx.Response | None:
        queued = self.faults.get(step)
        if not queued:
            return None
        kind = queued.pop(0)
        if kind == "timeout":
            raise httpx.ReadTimeout("fake timeout", request=request)
        if kind == "500":
            return httpx.Response(500, json={"message": "Server Error"})
        if kind == "decode":  # a body the client cannot decode: an ``httpx.RequestError`` that is no transport error
            raise httpx.DecodingError("fake undecodable body", request=request)
        return httpx.Response(401, json={"message": "Bad credentials"})

    def _token(self, request: httpx.Request, body: bytes) -> httpx.Response:
        form = dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
        self.record("token", headers=dict(request.headers), form=form)
        fault = self._fault("token", request)
        if fault is not None:
            return fault
        grant = self.grants.get(form.get("code", ""))
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        ok = (
            form.get("client_id") == self.credentials.client_id
            and form.get("client_secret") == self.credentials.client_secret
            and grant is not None and not grant.used
            and grant.redirect_uri == form.get("redirect_uri")
            and grant.challenge == challenge
        )  # fmt: skip
        if not ok:
            return httpx.Response(200, json={"error": "bad_verification_code"})
        assert grant is not None
        grant.used = True
        token = self.next_token or "gho_fake" + secrets.token_hex(12)
        self.next_token = None
        self.live_tokens.add(token)
        return httpx.Response(200, json={"access_token": token, "token_type": "bearer", "scope": ""})

    def _user(self, request: httpx.Request) -> httpx.Response:
        self.record("user", headers=dict(request.headers))
        fault = self._fault("user", request)
        if fault is not None:
            return fault
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in self.live_tokens:
            return httpx.Response(401, json={"message": "Bad credentials"})
        assert request.headers.get("x-github-api-version") == API_VERSION
        return httpx.Response(200, json=self.user.body())

    def _revoke(self, request: httpx.Request, body: bytes) -> httpx.Response:
        payload = json.loads(body or b"{}")
        self.record("revoke", headers=dict(request.headers), path=request.url.path, body=payload)
        fault = self._fault("revoke", request)
        if fault is not None:
            return fault
        expected = "Basic " + base64.b64encode(
            f"{self.credentials.client_id}:{self.credentials.client_secret}".encode()
        ).decode("ascii")
        if request.headers.get("authorization") != expected:
            return httpx.Response(401, json={"message": "Bad credentials"})
        if request.url.path != f"/applications/{self.credentials.client_id}/token":
            return httpx.Response(404, json={"message": "Not Found"})
        token = payload.get("access_token")
        if token not in self.live_tokens:
            return httpx.Response(404, json={"message": "Not Found"})
        self.live_tokens.discard(token)
        self.revoked.append(token)
        return httpx.Response(204)
