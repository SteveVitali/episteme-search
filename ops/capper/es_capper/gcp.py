"""The capper's three calls, as ``es-capper@``, on the standard library (REQ-D1-03; I-16).

The token comes from the metadata server of Cloud Run, where the function runs as ``es-capper@``; no key exists. It is
read at the first call, so an ignored message costs none. Requests go to three pinned prefixes only, never through a
proxy, and a redirect is refused rather than followed:

- ``GET  compute/v1/projects/{p}/zones/{z}/instances/{i}?fields=status`` (``compute.instances.get``);
- ``POST compute/v1/projects/{p}/zones/{z}/instances/{i}/stop`` (``compute.instances.stop``; the operation is not
  awaited);
- ``POST upload/storage/v1/b/{bucket}/o?uploadType=media&name=control/gcp-budget.json``: a replacement, which needs
  ``storage.objects.create`` and ``storage.objects.delete`` on that one name.

No billing API is called or imported.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import IO

from es_capper.core import Target

__all__ = ["COMPUTE", "METADATA", "PINNED", "UPLOAD", "GcpRest"]

METADATA = "http://metadata.google.internal/computeMetadata/v1/"
COMPUTE = "https://compute.googleapis.com/compute/v1/"
UPLOAD = "https://storage.googleapis.com/upload/storage/v1/"
PINNED = (METADATA, COMPUTE, UPLOAD)
TIMEOUT_S = 10  # four calls at most, within the function's 60 s

type Fetch = Callable[[str, str, Mapping[str, str], bytes | None], bytes]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a 3xx then raises HTTPError: the pinned host is the only host


def _opener() -> urllib.request.OpenerDirector:
    """No proxy (the environment's ``HTTP(S)_PROXY`` would see the token) and no redirect."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


_OPENER = _opener()


def _fetch(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> bytes:
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))  # noqa: S310  # pinned
    response: IO[bytes]
    try:
        with _OPENER.open(request, timeout=TIMEOUT_S) as response:
            return response.read()
    except urllib.error.HTTPError as exc:  # a 4xx, 5xx or refused 3xx: its body is not read, its socket is closed
        exc.close()
        raise


def _q(part: str) -> str:
    return urllib.parse.quote(part, safe="")


class GcpRest:
    def __init__(self, token: str | None = None, fetch: Fetch = _fetch) -> None:
        self._token = token
        self._fetch = fetch

    @staticmethod
    def _call(fetch: Fetch, method: str, url: str, headers: Mapping[str, str], body: bytes | None = None) -> bytes:
        if not url.startswith(PINNED):
            raise ValueError("host not allowed")
        return fetch(method, url, headers, body)

    @classmethod
    def from_metadata(cls, fetch: Fetch = _fetch) -> GcpRest:
        """The function's own client: ``es-capper@``'s token, read from the metadata server at the first call."""
        return cls(None, fetch)

    def _auth(self) -> dict[str, str]:
        if self._token is None:
            url = METADATA + "instance/service-accounts/default/token"
            grant = json.loads(self._call(self._fetch, "GET", url, {"Metadata-Flavor": "Google"}))
            self._token = str(grant["access_token"])
        return {"Authorization": f"Bearer {self._token}"}

    def _instance(self, target: Target) -> str:
        return f"{COMPUTE}projects/{_q(target.project)}/zones/{_q(target.zone)}/instances/{_q(target.instance)}"

    def instance_status(self, target: Target) -> str:
        body = json.loads(self._call(self._fetch, "GET", self._instance(target) + "?fields=status", self._auth()))
        return str(body["status"])

    def stop_instance(self, target: Target) -> None:
        self._call(self._fetch, "POST", self._instance(target) + "/stop", self._auth(), b"")

    def write_object(self, bucket: str, name: str, body: bytes) -> None:
        query = urllib.parse.urlencode({"uploadType": "media", "name": name})
        url = f"{UPLOAD}b/{_q(bucket)}/o?{query}"
        headers = {**self._auth(), "Content-Type": "application/json"}
        self._call(self._fetch, "POST", url, headers, body)
