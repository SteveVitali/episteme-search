"""Google APIs from the VM as es-vm@, standard library only: the metadata server's token, Secret Manager's ``latest``
versions (Part 09 §9.8 "Delivery"), IAM Credentials' ``generateAccessToken`` for es-app@ (§9.1 "Storage from
containers") and Cloud Storage's objects for the user-state copies (§9.10; es-vm@ creates, lists and reads, never
deletes or overwrites: §9.1).

Four hosts besides the metadata server (I-16), each pinned below. No key is read or written; a token lives in memory
for one run. Errors name the API and the HTTP status, never a payload.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence

__all__ = ["IAMCREDENTIALS", "METADATA", "SECRETMANAGER", "STORAGE", "GoogleError", "Session"]

METADATA = "http://metadata.google.internal/computeMetadata/v1"
SECRETMANAGER = "https://secretmanager.googleapis.com/v1"
IAMCREDENTIALS = "https://iamcredentials.googleapis.com/v1"
STORAGE = "https://storage.googleapis.com"
_HOSTS = (METADATA + "/", SECRETMANAGER + "/", IAMCREDENTIALS + "/", STORAGE + "/")

# (method, url, headers, body) -> (status, body)
type Fetch = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a redirect would carry the token past the host pin: it is an error status instead


_OPENER = urllib.request.build_opener(_NoRedirect)


class GoogleError(RuntimeError):
    """A call failed. The message names the API and the status, never the payload."""


def _fetch(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:  # pragma: no cover
    if not url.startswith(_HOSTS):
        raise ValueError("host not allowed")
    request = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310  # pinned above
    try:
        with _OPENER.open(request, timeout=30) as response:
            return int(response.status), bytes(response.read())
    except urllib.error.HTTPError as error:
        return int(error.code), b""


class Session:
    """One run's calls: the project and es-vm@'s token from the metadata server, then the APIs."""

    def __init__(self, project: str, token: str, fetch: Fetch = _fetch) -> None:
        self.project = project
        self._auth = {"Authorization": f"Bearer {token}"}
        self._fetch = fetch

    @classmethod
    def from_metadata(cls, fetch: Fetch = _fetch) -> Session:
        flavor = {"Metadata-Flavor": "Google"}
        status, project = fetch("GET", f"{METADATA}/project/project-id", flavor, None)
        status2, grant = fetch("GET", f"{METADATA}/instance/service-accounts/default/token", flavor, None)
        if status != 200 or status2 != 200:
            raise GoogleError(f"metadata server: HTTP {status if status != 200 else status2}")
        return cls(project.decode("ascii").strip(), str(json.loads(grant)["access_token"]), fetch)

    def latest_secret(self, secret: str) -> bytes | None:
        """The payload of ``secret``'s ``latest`` version; None when the secret has no enabled version (404, or 400
        and 412 for a disabled or destroyed one)."""
        name = urllib.parse.quote(secret, safe="")
        url = f"{SECRETMANAGER}/projects/{self.project}/secrets/{name}/versions/latest:access"
        status, body = self._fetch("GET", url, self._auth, None)
        if status in (400, 404, 412):
            return None
        if status != 200:
            raise GoogleError(f"secretmanager {secret}: HTTP {status}")
        return base64.b64decode(json.loads(body)["payload"]["data"])

    def access_token(self, account: str, scopes: Sequence[str], lifetime_s: int) -> str:
        """A token for ``account`` (an email), minted by impersonation (es-vm@ holds the right for es-app@ only)."""
        url = (
            f"{IAMCREDENTIALS}/projects/-/serviceAccounts/{urllib.parse.quote(account, safe='@.')}:generateAccessToken"
        )
        body = json.dumps({"scope": list(scopes), "lifetime": f"{lifetime_s}s"}).encode()
        status, reply = self._fetch("POST", url, {**self._auth, "Content-Type": "application/json"}, body)
        if status != 200:
            raise GoogleError(f"iamcredentials generateAccessToken: HTTP {status}")
        return str(json.loads(reply)["accessToken"])

    def list_objects(self, bucket: str, prefix: str) -> list[str]:
        """Object names under ``prefix``, every page, sorted."""
        names: list[str] = []
        page = ""
        while True:
            query = {"prefix": prefix, "fields": "items(name),nextPageToken"} | ({"pageToken": page} if page else {})
            url = f"{STORAGE}/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o?{urllib.parse.urlencode(query)}"
            status, body = self._fetch("GET", url, self._auth, None)
            if status != 200:
                raise GoogleError(f"storage list: HTTP {status}")
            answer = json.loads(body)
            names += [str(item["name"]) for item in answer.get("items", [])]
            page = str(answer.get("nextPageToken", ""))
            if not page:
                return sorted(names)

    def get_object(self, bucket: str, name: str) -> bytes:
        url = f"{STORAGE}/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o/{urllib.parse.quote(name, safe='')}"
        status, body = self._fetch("GET", url + "?alt=media", self._auth, None)
        if status != 200:
            raise GoogleError(f"storage get: HTTP {status}")
        return body

    def put_object(self, bucket: str, name: str, body: bytes) -> None:
        """Create ``name``; never overwrite one (``ifGenerationMatch=0``: 412 when it exists)."""
        query = urllib.parse.urlencode({"uploadType": "media", "name": name, "ifGenerationMatch": "0"})
        url = f"{STORAGE}/upload/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o?{query}"
        headers = {**self._auth, "Content-Type": "application/octet-stream"}
        status, _ = self._fetch("POST", url, headers, body)
        if status != 200:
            raise GoogleError(f"storage put: HTTP {status}")
