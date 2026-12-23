"""The Google client: Cloud Storage for the safety records (spec Part 09 §9.7's Google row, §9.1 "Storage from
containers"; Part 03 §3.11.1; REQ-C1-17, REQ-B2-27, REQ-D1-09; I-8, I-16; M4c.5a, ADR-078).

``GoogleStore`` is ``es.shell.safety.SafetyStore`` over the Cloud Storage JSON API, on the vendor-client pattern
(``es.vendors.client``): the real-client rule first (no client in ``test``, nor without its file; read only in
``drill``), and an HTTP client pinned to ``storage.googleapis.com`` (§9.7: ``*.googleapis.com``; M0.5's primitive),
so any other host is refused before a byte is sent, redirects included (none is followed). Its credential is not a
secret file: it is the one-hour ``es-app@`` token that ``es-gcp-token`` writes to ``/run/es/gcp/token`` every 20
minutes (§9.1, O1), read on every call, so a replaced file is used at once and a stale one makes the call fail (and
the restriction with it).

- ``put``: a media upload with ``ifGenerationMatch=0``, so an existing name is never overwritten (es-app@ has no
  overwrite right either). 412 means the name exists: the name carries the content's hash, so a retry has written it
  already, and that is success.
- ``list``: object names under a prefix, every page. ``get``: one object's bytes.

Errors are ``SafetyStoreError`` naming the call and its class (``timeout``, ``transport``, ``status <n>``,
``malformed``), never the token or a body. Tests build the store over a mock transport (``GoogleStore.over``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import httpx

from es.config.settings import Settings
from es.shell.safety import SafetyStoreError
from es.vendors.factory import require_real_client
from es.vendors.pinned import HostPin, pinned_async_client

__all__ = ["GOOGLE", "STORAGE_HOST", "TIMEOUT_S", "TOKEN_PATH", "GoogleStore", "google_store"]

STORAGE_HOST: Final = "storage.googleapis.com"
GOOGLE: Final = HostPin.https("google", [STORAGE_HOST])
TOKEN_PATH: Final = Path("/run/es/gcp/token")  # es_host.gcp_token.token_path() inside the containers' mount
TIMEOUT_S: Final = 10.0
_API: Final = f"https://{STORAGE_HOST}/storage/v1/b"
_UPLOAD: Final = f"https://{STORAGE_HOST}/upload/storage/v1/b"
_BUCKET: Final = re.compile(r"[a-z0-9][a-z0-9_.-]{1,220}[a-z0-9]")


class GoogleStore:
    def __init__(self, bucket: str, http: httpx.AsyncClient, token_path: Path = TOKEN_PATH) -> None:
        if not _BUCKET.fullmatch(bucket):
            raise ValueError("ES_BACKUP_BUCKET is not a bucket name")
        self.bucket, self._http, self._token_path = bucket, http, token_path

    @classmethod
    def over(cls, bucket: str, transport: httpx.AsyncBaseTransport, token_path: Path) -> GoogleStore:
        """The store over ``transport`` behind the same pin (tests)."""
        return cls(bucket, pinned_async_client(GOOGLE, inner=transport, timeout=TIMEOUT_S), token_path)

    def _headers(self, step: str) -> dict[str, str]:
        try:
            token = self._token_path.read_text(encoding="ascii").strip()
        except OSError, UnicodeError:
            raise SafetyStoreError(f"google {step}: no token") from None
        if not token:
            raise SafetyStoreError(f"google {step}: no token")
        return {"Authorization": f"Bearer {token}"}

    async def _send(self, step: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = self._headers(step) | kwargs.pop("headers", {})
        try:
            response = await self._http.request(method, url, headers=headers, **kwargs)
        except httpx.TimeoutException:
            raise SafetyStoreError(f"google {step}: timeout") from None
        except httpx.HTTPError:
            raise SafetyStoreError(f"google {step}: transport") from None
        if step == "put" and response.status_code == 412:
            return response
        if not 200 <= response.status_code < 300:
            raise SafetyStoreError(f"google {step}: status {response.status_code}")
        return response

    async def put(self, name: str, body: bytes) -> None:
        params = {"uploadType": "media", "name": name, "ifGenerationMatch": "0"}
        await self._send("put", "POST", f"{_UPLOAD}/{self.bucket}/o", params=params, content=body,
                         headers={"Content-Type": "application/json"})  # fmt: skip

    async def list(self, prefix: str) -> list[str]:
        names: list[str] = []
        params = {"prefix": prefix, "fields": "items(name),nextPageToken"}
        while True:
            response = await self._send("list", "GET", f"{_API}/{self.bucket}/o", params=params)
            try:
                answer = response.json()
                names += [str(item["name"]) for item in answer.get("items", [])]
            except ValueError, TypeError, KeyError, AttributeError:
                raise SafetyStoreError("google list: malformed") from None
            if not answer.get("nextPageToken"):
                return sorted(names)
            params = params | {"pageToken": str(answer["nextPageToken"])}

    async def get(self, name: str) -> bytes:
        url = f"{_API}/{self.bucket}/o/{quote(name, safe='')}"
        return (await self._send("get", "GET", url, params={"alt": "media"})).content


def google_store(bucket: str, *, environ: Mapping[str, str] | None = None) -> GoogleStore:
    """The production store, or the real-client rule's refusal (``RealClientRefusedError``). The rule's mode half
    applies here; its file half on every call, because the token comes and goes with ``es-gcp-token``. ``drill`` builds
    it too, because the drill's gate reads production's bucket (Part 09 §9.10); ``es.shell.safety.store_from_env``
    makes it read only there."""
    env = os.environ if environ is None else environ
    mode = env.get("ES_MODE", "").strip() or "production"
    if mode != "drill":
        require_real_client(Settings(database_url="", mode=mode), service="google", secret_file=None, environ=env)
    return GoogleStore(bucket, pinned_async_client(GOOGLE, timeout=TIMEOUT_S, follow_redirects=False))
